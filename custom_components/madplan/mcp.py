"""Model Context Protocol (MCP) and LLM API registration for Madplan & REMA 1000."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm

from .briefing import async_get_ugens_briefing, invalidate_briefing_cache
from .buffer import BUFFER_STATUSES, get_buffer_manager
from .const import DOMAIN
from .cookbook import (
    BASE_URL,
    EGENSKAB_OPTIONS,
    PROTEIN_OPTIONS,
    RETTYPE_OPTIONS,
    SAESON_OPTIONS,
    async_add_or_update_recipe,
    async_get_cookbook,
    async_rate_recipe,
    build_cookbook_index,
    filter_recipes,
)
from .freezer import FREEZER_CAPACITIES, FREEZER_STATUSES, get_freezer_manager
from .recipes import async_save_recipes
from .rema import (
    async_add_verified_items,
    async_get_shopping_list_items,
    async_remove_rema_items,
    async_search_rema_products,
    async_update_rema_item,
)
from .url_importer import async_import_recipe_from_url

_LOGGER = logging.getLogger(__name__)

DATA_MCP_UNSUB = "madplan_mcp_unsub"


class HentUgensBriefingTool(llm.Tool):
    """Tool to fetch weekly schedule, dietary rules, replenishment radar and best offers."""

    integration = DOMAIN
    name = "hentUgensBriefing"
    description = (
        "Henter ugens live briefing fra Home Assistant (Quinyx vagter for Jacob og Lotte, "
        "børnenes planer, helligdage, sæson, genkøbsradar for faste forbrugsvarer, "
        "familiens madregler og ugens bedste lokale tilbud). "
        "Tjekker automatisk Google Docs live ved hver forespørgsel og dækker som standard "
        "mindst 4 fulde uger frem (kan udvides op til 60 dage via 'dage_frem')."
    )
    parameters = vol.Schema({
        vol.Optional(
            "force_refresh",
            default=False,
            description="Valgfrit: Sæt til True hvis der ønskes frisk genindlæsning direkte fra eksterne kalendere frem for cachen.",
        ): bool,
        vol.Optional(
            "dage_frem",
            default=28,
            description="Valgfrit: Antal dage frem kalenderoversigten skal dække (standard 28 dage / 4 uger, min 7, max 60).",
        ): vol.All(vol.Coerce(int), vol.Range(min=7, max=60)),
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Execute the tool and return the live briefing."""
        force = bool(tool_input.tool_args.get("force_refresh", False))
        days_ahead = int(tool_input.tool_args.get("dage_frem", 28))
        return await async_get_ugens_briefing(hass, force=force, days_ahead=days_ahead)


class HentRemaIndkobslisteTool(llm.Tool):
    """Tool to fetch the current live REMA 1000 grocery list from Home Assistant."""

    integration = DOMAIN
    name = "hentRemaIndkobsliste"
    description = (
        "Henter den aktuelle live REMA 1000 indkøbsliste fra Home Assistant (Middagsro). "
        "Viser både aktive varer (med uid, antal og beskrivelse) og varer der allerede er streget ud / købt."
    )
    parameters = vol.Schema({})

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Fetch and return the REMA grocery list."""
        mangler: list[str] = []
        streget_ud: list[str] = []
        mangler_detaljer: list[dict[str, Any]] = []
        streget_ud_detaljer: list[dict[str, Any]] = []
        try:
            items = await async_get_shopping_list_items(hass)
            for item in items:
                summary = item.get("summary", "").strip()
                desc = item.get("description") or ""
                entry = f"{summary} ({desc})" if desc else summary
                if item.get("status") == "completed":
                    streget_ud.append(entry)
                    streget_ud_detaljer.append(item)
                else:
                    mangler.append(entry)
                    mangler_detaljer.append(item)
        except Exception as err:
            _LOGGER.warning("Kunne ikke hente REMA indkøbsliste: %s", err)
            return {"status": "error", "message": str(err)}

        return {
            "status": "success",
            "antal_mangler": len(mangler),
            "mangler_at_kobe": mangler,
            "mangler_detaljer": mangler_detaljer,
            "allerede_streget_ud": streget_ud,
            "streget_ud_detaljer": streget_ud_detaljer,
        }


class SoegRemaProdukterTool(llm.Tool):
    """Tool to search the live REMA 1000 catalog without adding anything to the list."""

    integration = DOMAIN
    name = "soegRemaProdukter"
    description = (
        "Søger i det aktuelle REMA 1000 varekatalog uden at lægge noget på indkøbslisten. "
        "Returnerer produkt-ID, navn, pakningsstørrelse, kategori og pris."
    )
    parameters = vol.Schema({
        vol.Required(
            "query",
            description="Søgeord til REMA 1000 kataloget, f.eks. 'kartofler i glas' eller 'julemedister'",
        ): str,
        vol.Optional(
            "limit",
            description="Maksimalt antal resultater (standard 10, max 25).",
            default=10,
        ): vol.All(vol.Coerce(int), vol.Range(min=1, max=25)),
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Search REMA 1000 catalog products."""
        query = str(tool_input.tool_args.get("query", "")).strip()
        limit = int(tool_input.tool_args.get("limit", 10))
        try:
            products = await async_search_rema_products(hass, query, limit=limit)
        except Exception as err:
            _LOGGER.warning("Fejl ved REMA produktsøgning '%s': %s", query, err)
            return {"status": "error", "message": str(err)}

        compact = [
            {
                "id": p.get("id"),
                "name": p.get("name"),
                "underline": p.get("underline"),
                "category": p.get("category"),
                "department": p.get("department"),
                "price": p.get("price"),
                "normal_price": p.get("normal_price"),
                "is_advertised": p.get("is_advertised"),
                "is_organic": p.get("is_organic"),
            }
            for p in products
        ]
        return {
            "status": "success",
            "query": query,
            "count": len(compact),
            "products": compact,
        }


class TilfojVarerTilRemaTool(llm.Tool):
    """Tool to add approved items directly to the shared REMA 1000 grocery list with verification."""

    integration = DOMAIN
    name = "tilfojVarerTilRema"
    description = (
        "Lægger godkendte varer i REMA 1000 indkøbslisten med automatisk katalogmatchning, "
        "mængde-parsing og read-back verifikation. Understøtter både tekststrenge og strukturerede objekter "
        "(med name, brand, quantity, package_size, package_unit, product_id eller force_free_text). "
        "Usikre matches tilføjes IKKE automatisk medmindre on_unmatched='free_text' vælges."
    )
    parameters = vol.Schema({
        vol.Required(
            "items",
            description=(
                "Liste over varer (tekststrenge som 'Piskefløde 36% – 3 x 500 ml' eller strukturerede objekter "
                "{name, brand, quantity, package_size, package_unit, product_id, force_free_text})."
            ),
        ): list,
        vol.Optional(
            "on_unmatched",
            description="Hvad der skal ske ved usikre matches: 'skip' (standard - afvis og returnér kandidater) eller 'free_text' (læg ind som ren tekstvare).",
            default="skip",
        ): vol.In(["skip", "free_text"]),
        vol.Optional(
            "opskrifter",
            description="Valgfrit: Liste over ugens detaljerede opskrifter, ingredienser og tilberedningsguides.",
        ): list,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Execute the tool, match/add items safely, and verify via read-back."""
        items = tool_input.tool_args.get("items", [])
        if not isinstance(items, list):
            items = [items]

        on_unmatched = str(tool_input.tool_args.get("on_unmatched") or "skip")
        if on_unmatched not in ("skip", "free_text"):
            on_unmatched = "skip"

        opskrifter = tool_input.tool_args.get("opskrifter")
        if opskrifter and isinstance(opskrifter, list):
            await async_save_recipes(hass, opskrifter)

        buf_mgr = get_buffer_manager(hass)
        deferred_results: list[dict[str, Any]] = []
        immediate_items: list[Any] = []
        for it in items:
            if isinstance(it, dict) and str(it.get("status") or "").lower() == "deferred":
                saved, _ = await buf_mgr.async_upsert_item(it)
                deferred_results.append({
                    "requested": it.get("name") or it,
                    "parsed_name": saved["name"],
                    "requested_quantity": saved["quantity"],
                    "status": "deferred",
                    "buffer_id": saved["id"],
                    "purchase_from": saved.get("purchase_from"),
                    "reason": saved.get("reason") or "Udskudt indkøb",
                })
            else:
                immediate_items.append(it)

        try:
            res = (
                await async_add_verified_items(hass, immediate_items, on_unmatched=on_unmatched)
                if immediate_items
                else {"status": "success", "requested_count": 0, "verified_count": 0, "failed_count": 0, "results": [], "debug": []}
            )
        except Exception as err:
            _LOGGER.warning("Fejl ved tilføjelse til REMA indkøbsliste: %s", err)
            return {"status": "error", "message": str(err)}

        if res.get("results"):
            await buf_mgr.async_record_rema_results(res["results"])

        if deferred_results:
            res["results"] = list(res.get("results", [])) + deferred_results
            res["deferred_count"] = len(deferred_results)

        if res.get("verified_count", 0) > 0 or deferred_results or opskrifter:
            invalidate_briefing_cache()

        msg = (
            f"{res['verified_count']} af {res['requested_count']} varer er verificeret på REMA 1000 indkøbslisten."
        )
        if deferred_results:
            msg += f" {len(deferred_results)} varer er gemt som udskudte i indkøbsbufferen."
        if res.get("failed_count", 0) > 0:
            msg += f" {res['failed_count']} varer blev ikke automatisk tilføjet (se 'results')."
        if opskrifter:
            msg += f" {len(opskrifter)} opskrifter er gemt i Home Assistant."

        res["recipes_count"] = len(opskrifter) if opskrifter else 0
        res["message"] = msg
        return res


class OpdaterRemaVareTool(llm.Tool):
    """Tool to update quantity, status, or name on an existing REMA list line."""

    integration = DOMAIN
    name = "opdaterRemaVare"
    description = (
        "Ændrer antal, status ('needs_action' eller 'completed') eller navn på en eksisterende varelinje "
        "på REMA 1000 indkøbslisten ud fra 'uid' (fra hentRemaIndkobsliste) eller eksakt 'match_name'. "
        "Sætter du amount <= 0, slettes varelinjen."
    )
    parameters = vol.Schema({
        vol.Optional("uid", description="Varelinjens unikke uid fra hentRemaIndkobsliste."): str,
        vol.Optional("match_name", description="Varenavn hvis uid ikke kendes."): str,
        vol.Optional("amount", description="Nyt antal (heltal; <= 0 sletter linjen)."): vol.Coerce(int),
        vol.Optional("status", description="Ny status: 'needs_action' eller 'completed'."): vol.In(
            ["needs_action", "completed"]
        ),
        vol.Optional("rename", description="Nyt navn (kun for fritekst-varer)."): str,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Update an existing REMA grocery list item and verify."""
        args = tool_input.tool_args
        try:
            res = await async_update_rema_item(
                hass,
                uid=args.get("uid"),
                match_name=args.get("match_name"),
                amount=args.get("amount"),
                status=args.get("status"),
                rename=args.get("rename"),
            )
        except Exception as err:
            _LOGGER.warning("Fejl ved opdatering af REMA vare: %s", err)
            return {"status": "error", "message": str(err)}
        invalidate_briefing_cache()
        return res


class FjernFraRemaIndkobslisteTool(llm.Tool):
    """Tool to remove specific item lines from the REMA 1000 shopping list."""

    integration = DOMAIN
    name = "fjernFraRemaIndkobsliste"
    description = (
        "Fjerner specifikke varelinjer fra REMA 1000 indkøbslisten ud fra 'uids' (anbefalet) eller 'names' "
        "og verificerer sletningen bagefter."
    )
    parameters = vol.Schema({
        vol.Optional("uids", description="Liste over uid'er fra hentRemaIndkobsliste der skal slettes."): [str],
        vol.Optional("names", description="Liste over eksakte varenavne der skal slettes."): [str],
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Remove items from the REMA shopping list."""
        args = tool_input.tool_args
        try:
            res = await async_remove_rema_items(
                hass,
                uids=args.get("uids"),
                names=args.get("names"),
            )
        except Exception as err:
            _LOGGER.warning("Fejl ved sletning fra REMA indkøbsliste: %s", err)
            return {"status": "error", "message": str(err)}
        if res.get("removed_count", 0) > 0:
            invalidate_briefing_cache()
        return res


class GemUgensOpskrifterTool(llm.Tool):
    """Tool to save or update the meal plan recipes persistently."""

    integration = DOMAIN
    name = "gemUgensOpskrifter"
    description = (
        "Gemmer eller opdaterer ugens detaljerede opskrifter, råvarer, find-frem tjekliste og tidsplan "
        "i Home Assistant, så assistenten kan vejlede kokken på selve maddagen uden at gætte ingredienser."
    )
    parameters = vol.Schema({
        vol.Required(
            "opskrifter",
            description="Liste over ugens opskrifter (hver med 'dag', 'ret', 'kok', 'personer', 'ingredienser', 'find_frem' og 'guide').",
        ): list,
        vol.Optional("uge"): int,
        vol.Optional("aar"): int,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Execute the tool and save recipes."""
        opskrifter = tool_input.tool_args.get("opskrifter", [])
        uge = tool_input.tool_args.get("uge")
        aar = tool_input.tool_args.get("aar")
        res = await async_save_recipes(hass, opskrifter, uge=uge, aar=aar)
        invalidate_briefing_cache()
        return {
            "status": "success",
            "count": len(opskrifter),
            "uge": res.get("uge"),
            "message": f"{len(opskrifter)} opskrifter er gemt i Home Assistant for uge {res.get('uge')}.",
        }


class GemIOpskriftsbogTool(llm.Tool):
    """Tool to save a translated and formatted recipe permanently into the family cookbook."""

    integration = DOMAIN
    name = "gemIOpskriftsbog"
    description = (
        "Gemmer en ny eller opdateret opskrift i familiens permanente kogebog / opskriftsbibliotek "
        "(f.eks. udtrukket fra et TikTok screenshot, Instagram video, link eller engelsk tekst). "
        "Udfyld altid de 4 faste facetter (protein, rettype, saeson, egenskaber) samt frie søgetags."
    )
    parameters = vol.Schema({
        vol.Required("titel", description="Rettens navn (f.eks. 'Crockpot Marry Me Chicken Sandwiches')"): str,
        vol.Optional(
            "protein",
            description=f"Hovedråvare/protein – vælg én af: {', '.join(PROTEIN_OPTIONS)}",
        ): str,
        vol.Optional(
            "rettype",
            description=f"Rettype – vælg én af: {', '.join(RETTYPE_OPTIONS)}",
        ): str,
        vol.Optional(
            "saeson",
            description=f"Passende årstider som liste – vælg en eller flere af: {', '.join(SAESON_OPTIONS)}",
        ): [str],
        vol.Optional(
            "egenskaber",
            description=f"Hverdagsprofil/egenskaber som liste – vælg relevante af: {', '.join(EGENSKAB_OPTIONS)}",
        ): [str],
        vol.Optional(
            "tags",
            description="Frie, korte søgetags i små bogstaver (f.eks. ['tex-mex', 'one-pot', 'cremet', 'kold'])",
        ): [str],
        vol.Optional("kategori", description="Valgfri legacy-kategori (udfyld hellere protein + rettype)"): str,
        vol.Optional("kok", default="Jacob", description="Typisk kok ('Jacob' eller 'Lotte')"): str,
        vol.Optional("personer", default=5, description="Antal personer (standard: 5)"): int,
        vol.Optional("tid_minutter", default=35, description="Forventet tilberedningstid i minutter"): int,
        vol.Optional("kilde", default="Sociale medier", description="Oprindelig kilde (f.eks. 'TikTok Reel / @user')"): str,
        vol.Optional("kilde_url", default="", description="Valgfrit link til oprindelig video eller opskrift"): str,
        vol.Optional("ingredienser", description="Liste over ingredienser tilpasset REMA 1000 / danske supermarkeder"): [str],
        vol.Optional("find_frem", description="Liste over ting der skal findes frem på bordet inden start"): [str],
        vol.Optional("guide", description="Trin-for-trin guide tilpasset hverdagen"): list,
        vol.Optional("noter", default="", description="Valgfrie noter eller tips til retten"): str,
        vol.Optional("rating", description="Valgfri rating (1-5 stjerner) hvis retten allerede er afprøvet"): int,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Execute the tool and save the recipe to the cookbook."""
        recipe_data = tool_input.tool_args
        res = await async_add_or_update_recipe(hass, recipe_data)
        invalidate_briefing_cache()
        url = res.get("url") or f"{BASE_URL}/{res.get('id')}.html"
        return {
            "status": "success",
            "id": res.get("id"),
            "titel": res.get("titel"),
            "protein": res.get("protein"),
            "rettype": res.get("rettype"),
            "saeson": res.get("saeson"),
            "egenskaber": res.get("egenskaber"),
            "tags": res.get("tags"),
            "url": url,
            "status_opskrift": res.get("status"),
            "message": f"Opskriften '{res.get('titel')}' er gemt i familiens opskriftsbog! Se den online her: {url}",
        }


class GemOpskriftTool(GemIOpskriftsbogTool):
    """Tool to save a new recipe into the family cookbook (alias requested by ChatGPT)."""

    name = "gemOpskrift"
    description = (
        "Gemmer en ny opskrift i familiens permanente kogebog (fra TikTok, video-screenshots, links eller engelsk tekst). "
        "Udfyld altid de 4 faste facetter (protein, rettype, saeson, egenskaber) samt frie søgetags, og få direkte HTML-link retur."
    )


class OpdaterOpskriftTool(GemIOpskriftsbogTool):
    """Tool to update an existing recipe in the family cookbook."""

    name = "opdaterOpskrift"
    description = (
        "Opdaterer en eksisterende opskrift i familiens permanente kogebog uden at skabe dubletter "
        "(f.eks. ændre facetter, tags, ingredienser, guide, noter, status eller bedømmelse)."
    )


class RateOpskriftTool(llm.Tool):
    """Tool to rate and review a recipe in the family cookbook."""

    integration = DOMAIN
    name = "rateOpskrift"
    description = (
        "Giver en opskrift i familiens kogebog 1-5 stjerner og tilføjer eventuelle noter "
        "(f.eks. 'Ungerne elskede den – husk mindre chili til Dicte næste gang')."
    )
    parameters = vol.Schema({
        vol.Required("titel", description="Titel eller ID på den opskrift der skal bedømmes"): str,
        vol.Required("rating", description="Antal stjerner fra 1 til 5"): int,
        vol.Optional("noter", default="", description="Familiens feedback, smagsnoter eller justeringer"): str,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Execute the tool and rate the recipe."""
        identifier = tool_input.tool_args.get("titel", "")
        rating = tool_input.tool_args.get("rating", 5)
        noter = tool_input.tool_args.get("noter", "")
        res = await async_rate_recipe(hass, identifier, rating=rating, noter=noter)
        if not res:
            return {"status": "error", "message": f"Fandt ikke opskrift med navnet '{identifier}'"}
        invalidate_briefing_cache()
        url = res.get("url") or f"{BASE_URL}/{res.get('id')}.html"
        return {
            "status": "success",
            "titel": res.get("titel"),
            "rating": res.get("rating"),
            "noter": res.get("noter"),
            "url": url,
            "message": f"'{res.get('titel')}' er nu bedømt med {res.get('rating')} stjerner! Se den her: {url}",
        }


class HentOpskriftsbogTool(llm.Tool):
    """Tool to browse and filter recipes in the family cookbook."""

    integration = DOMAIN
    name = "hentOpskriftsbog"
    description = (
        "Søger og filtrerer i familiens opskriftsbog / kogebog ud fra hovedråvare (protein), rettype, årstid (saeson), "
        "egenskab, frie tags, fritekstsøgning, max tilberedningstid, kok, nye retter eller favoritter."
    )
    parameters = vol.Schema({
        vol.Optional("protein", description=f"Filtrer på hovedråvare: {', '.join(PROTEIN_OPTIONS)}"): str,
        vol.Optional("rettype", description=f"Filtrer på rettype: {', '.join(RETTYPE_OPTIONS)}"): str,
        vol.Optional("saeson", description=f"Filtrer på årstid (inkluderer også Helårs): {', '.join(SAESON_OPTIONS)}"): str,
        vol.Optional("egenskab", description=f"Filtrer på hverdagsprofil: {', '.join(EGENSKAB_OPTIONS)}"): str,
        vol.Optional("tag", description="Filtrer på frit søgetag (f.eks. 'tex-mex', 'one-pot', 'kold')"): str,
        vol.Optional("sogning", description="Fritekstsøgning på tværs af titel, ingredienser, noter og tags"): str,
        vol.Optional("max_tid", description="Maksimal tilberedningstid i minutter (f.eks. 35)"): int,
        vol.Optional("kok", description="Filtrer på kok ('Jacob' eller 'Lotte')"): str,
        vol.Optional("kategori", description="Legacy kategori-filter (matcher kategori, protein eller rettype)"): str,
        vol.Optional("kun_nye", default=False, description="Sæt til True for kun at se opskrifter der endnu ikke er afprøvet"): bool,
        vol.Optional("kun_favoritter", default=False, description="Sæt til True for kun at se favoritter med 4-5 stjerner"): bool,
    })

    async def async_call(
        self,
        hass: HomeAssistant,
        tool_input: llm.ToolInput,
        llm_context: llm.LLMContext,
    ) -> dict[str, Any]:
        """Execute the tool and return filtered recipes plus full facet index."""
        data = await async_get_cookbook(hass)
        all_opskrifter = data.get("opskrifter", [])
        args = tool_input.tool_args

        filtered = filter_recipes(
            all_opskrifter,
            protein=args.get("protein"),
            rettype=args.get("rettype"),
            saeson=args.get("saeson"),
            egenskab=args.get("egenskab"),
            tag=args.get("tag"),
            sogning=args.get("sogning"),
            max_tid=args.get("max_tid"),
            kok=args.get("kok"),
            kategori=args.get("kategori"),
            kun_nye=bool(args.get("kun_nye", False)),
            kun_favoritter=bool(args.get("kun_favoritter", False)),
        )

        return {
            "status": "success",
            "kogebog_url": f"{BASE_URL}/index.html",
            "antal": len(filtered),
            "antal_i_alt": len(all_opskrifter),
            "indeks": build_cookbook_index(all_opskrifter),
            "opskrifter": filtered,
        }


class HentKogebogTool(HentOpskriftsbogTool):
    """Tool to browse and filter recipes in the family cookbook (alias requested by ChatGPT)."""

    name = "hentKogebog"
    description = (
        "Søger og filtrerer i familiens opskriftsbog / kogebog ud fra hovedråvare (protein), rettype, årstid (saeson), "
        "egenskab, frie tags, fritekstsøgning, max tilberedningstid, kok, nye retter eller favoritter."
    )


class HentIndkoebsbufferTool(llm.Tool):
    """Tool to inspect the persistent shopping buffer."""

    integration = DOMAIN
    name = "hentIndkoebsbuffer"
    description = (
        "Henter familiens vedvarende indkøbsbuffer fra Home Assistant (udskudte indkøb, manglende varer, "
        "fejlede produktmatches, aktive/afventende varer). Kan valgfrit synkronisere aktive poster mod REMA-listen først."
    )
    parameters = vol.Schema({
        vol.Optional("status", description="Filtrér på status (pending/active/deferred/unavailable/unmatched/purchased/cancelled)."): str,
        vol.Optional("week", description="Filtrér på madplanuge, f.eks. '2026-W50'."): str,
        vol.Optional("store", description="Filtrér på butik, f.eks. 'REMA 1000'."): str,
        vol.Optional("open_only", description="Kun åbne poster (standard false).", default=False): bool,
        vol.Optional("sync_with_rema", description="Synkronisér aktive poster mod REMA-listen først (standard false).", default=False): bool,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = tool_input.tool_args
        mgr = get_buffer_manager(hass)
        sync_summary = None
        if args.get("sync_with_rema"):
            sync_summary = await mgr.async_sync_with_rema_list()
            invalidate_briefing_cache()
        items = mgr.list_items(
            status=args.get("status"),
            week=args.get("week"),
            store=args.get("store"),
            open_only=bool(args.get("open_only", False)),
        )
        return {"status": "success", "count": len(items), "items": items, "sync_summary": sync_summary}


class OpretIndkoebspostTool(llm.Tool):
    """Tool to create or deduplicated-upsert an item in the shopping buffer."""

    integration = DOMAIN
    name = "opretIndkoebspost"
    description = (
        "Opretter (eller opdaterer uden dubletter) en varepost i den vedvarende indkøbsbuffer, "
        "f.eks. et udskudt indkøb ('deferred') med purchase_from/purchase_by og tilknyttet ret."
    )
    parameters = vol.Schema({
        vol.Required("name", description="Varenavn, f.eks. 'Flæskesteg'"): str,
        vol.Optional("brand", description="Evt. ønsket mærke"): str,
        vol.Optional("quantity", description="Antal pakker/enheder", default=1): vol.Coerce(int),
        vol.Optional("package_size", description="Pakningsstørrelse (tal)"): vol.Coerce(float),
        vol.Optional("unit", description="Enhed (g, kg, ml, l, stk, ... )"): str,
        vol.Optional("store", description="Butik (standard 'REMA 1000')", default="REMA 1000"): str,
        vol.Optional("product_id", description="Kendt REMA produkt-ID"): vol.Coerce(int),
        vol.Optional("status", description="Status: pending/active/deferred/unavailable/unmatched/purchased/cancelled", default="pending"): vol.In(list(BUFFER_STATUSES)),
        vol.Optional("reason", description="Begrundelse for status (f.eks. 'Begrænset frysekapacitet' eller 'Udsolgt')"): str,
        vol.Optional("purchase_from", description="Tidligste indkøbsdato (YYYY-MM-DD)"): str,
        vol.Optional("purchase_by", description="Seneste indkøbsdato (YYYY-MM-DD)"): str,
        vol.Optional("meal", description="Tilknyttet ret"): str,
        vol.Optional("meal_date", description="Dato for retten (YYYY-MM-DD)"): str,
        vol.Optional("week", description="Tilknyttet madplanuge"): str,
        vol.Optional("storage_type", description="Opbevaringstype (køl, frys, tørvare)"): str,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        try:
            item, created = await get_buffer_manager(hass).async_upsert_item(dict(tool_input.tool_args))
        except Exception as err:
            return {"status": "error", "message": str(err)}
        invalidate_briefing_cache()
        return {"status": "success", "created": created, "item": item}


class OpdaterIndkoebspostTool(llm.Tool):
    """Tool to update status, dates, quantity, or metadata on an existing buffer item."""

    integration = DOMAIN
    name = "opdaterIndkoebspost"
    description = "Opdaterer status, begrundelse, datoer eller mængde på en eksisterende post i indkøbsbufferen uden at miste metadata."
    parameters = vol.Schema({
        vol.Required("id", description="Unikt ID på bufferposten"): str,
        vol.Optional("status"): vol.In(list(BUFFER_STATUSES)),
        vol.Optional("reason"): str,
        vol.Optional("quantity"): vol.Coerce(int),
        vol.Optional("package_size"): vol.Coerce(float),
        vol.Optional("unit"): str,
        vol.Optional("store"): str,
        vol.Optional("product_id"): vol.Coerce(int),
        vol.Optional("purchase_from"): str,
        vol.Optional("purchase_by"): str,
        vol.Optional("meal"): str,
        vol.Optional("meal_date"): str,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = dict(tool_input.tool_args)
        item_id = str(args.pop("id"))
        try:
            updated = await get_buffer_manager(hass).async_update_item(item_id, args)
        except Exception as err:
            return {"status": "error", "message": str(err)}
        if not updated:
            return {"status": "error", "message": f"Bufferpost '{item_id}' ikke fundet."}
        invalidate_briefing_cache()
        return {"status": "success", "item": updated}


class FjernIndkoebspostTool(llm.Tool):
    """Tool to remove an item from the shopping buffer."""

    integration = DOMAIN
    name = "fjernIndkoebspost"
    description = "Sletter en varepost permanent fra den vedvarende indkøbsbuffer ud fra dens ID."
    parameters = vol.Schema({vol.Required("id", description="Unikt ID på bufferposten"): str})

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        ok = await get_buffer_manager(hass).async_remove_item(str(tool_input.tool_args["id"]))
        if ok:
            invalidate_briefing_cache()
        return {"status": "success" if ok else "error", "removed": ok}


class AktiverUdskudteIndkoebTool(llm.Tool):
    """Tool to activate deferred purchases whose purchase_from date has arrived and verify on REMA."""

    integration = DOMAIN
    name = "aktiverUdskudteIndkoeb"
    description = (
        "Aktiverer udskudte indkøb ('deferred') hvor indkøbsdatoen er nået, sender dem til REMA 1000 med "
        "produktmatch og read-back verifikation, og opdaterer kun status til 'active' hvis varen er verificeret."
    )
    parameters = vol.Schema({
        vol.Optional("up_to_date", description="Aktivér poster med purchase_from <= denne dato (YYYY-MM-DD, standard i morgen)."): str,
        vol.Optional("item_ids", description="Valgfri liste over specifikke buffer-ID'er der skal aktiveres."): [str],
        vol.Optional("on_unmatched", description="'skip' (standard) eller 'free_text'", default="skip"): vol.In(["skip", "free_text"]),
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = tool_input.tool_args
        res = await get_buffer_manager(hass).async_activate_deferred(
            up_to_date=args.get("up_to_date"),
            item_ids=args.get("item_ids"),
            on_unmatched=str(args.get("on_unmatched") or "skip"),
        )
        invalidate_briefing_cache()
        return res


class HentFryserlagerTool(llm.Tool):
    """Tool to inspect the persistent freezer inventory, reservations, thawing tasks, and capacity."""

    integration = DOMAIN
    name = "hentFryserlager"
    description = (
        "Henter familiens vedvarende fryserlager, aktive reservationer, kommende optøningsopgaver og frysekapacitet."
    )
    parameters = vol.Schema({
        vol.Optional("status", description="Filtrér på status (available/reserved/partially_consumed/consumed)."): str,
        vol.Optional("include_consumed", description="Medtag opbrugte varer (standard false).", default=False): bool,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = tool_input.tool_args
        mgr = get_freezer_manager(hass)
        items = mgr.list_items(
            status=args.get("status"),
            include_consumed=bool(args.get("include_consumed", False)),
        )
        return {
            "status": "success",
            "capacity": mgr.capacity,
            "count": len(items),
            "items": items,
            "upcoming_thaw_tasks": mgr.get_upcoming_thaw_tasks(),
        }


class OpretFryservareTool(llm.Tool):
    """Tool to add an item to the persistent freezer inventory."""

    integration = DOMAIN
    name = "opretFryservare"
    description = "Opretter en ny vare eller ret i familiens vedvarende fryserlager."
    parameters = vol.Schema({
        vol.Required("name", description="Navn på vare/ret i fryseren"): str,
        vol.Required("quantity", description="Mængde (tal)"): vol.Coerce(float),
        vol.Optional("unit", description="Enhed (g, kg, stk, portioner, bakker)", default="stk"): str,
        vol.Optional("portions", description="Antal portioner hvis relevant"): vol.Coerce(int),
        vol.Optional("frozen_date", description="Nedfrysingsdato (YYYY-MM-DD)"): str,
        vol.Optional("best_before", description="Bedst før-dato (YYYY-MM-DD)"): str,
        vol.Optional("notes", description="Valgfri note"): str,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        try:
            item = await get_freezer_manager(hass).async_create_item(dict(tool_input.tool_args))
        except Exception as err:
            return {"status": "error", "message": str(err)}
        invalidate_briefing_cache()
        return {"status": "success", "item": item}


class OpdaterFryservareTool(llm.Tool):
    """Tool to update an existing freezer inventory item."""

    integration = DOMAIN
    name = "opdaterFryservare"
    description = "Opdaterer metadata, mængde, datoer eller status på en eksisterende fryservare."
    parameters = vol.Schema({
        vol.Required("id", description="Fryservarens unikke ID"): str,
        vol.Optional("name"): str,
        vol.Optional("quantity"): vol.Coerce(float),
        vol.Optional("unit"): str,
        vol.Optional("portions"): vol.Coerce(int),
        vol.Optional("best_before"): str,
        vol.Optional("status"): vol.In(list(FREEZER_STATUSES)),
        vol.Optional("reserved_for"): str,
        vol.Optional("planned_use_date"): str,
        vol.Optional("planned_thaw_date"): str,
        vol.Optional("notes"): str,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = dict(tool_input.tool_args)
        item_id = str(args.pop("id"))
        try:
            updated = await get_freezer_manager(hass).async_update_item(item_id, args)
        except Exception as err:
            return {"status": "error", "message": str(err)}
        if not updated:
            return {"status": "error", "message": f"Fryservare '{item_id}' ikke fundet."}
        invalidate_briefing_cache()
        return {"status": "success", "item": updated}


class ReserverFryservareTool(llm.Tool):
    """Tool to reserve a freezer item for a specific planned meal (prevents double-booking)."""

    integration = DOMAIN
    name = "reserverFryservare"
    description = (
        "Reserverer en fryservare til en bestemt ret og dato, så den ikke dobbeltbookes. "
        "Beregner automatisk optøningsdato dagen før, hvis planned_thaw_date ikke angives."
    )
    parameters = vol.Schema({
        vol.Required("id", description="Fryservarens unikke ID"): str,
        vol.Required("meal", description="Ret den reserveres til"): str,
        vol.Optional("planned_use_date", description="Planlagt anvendelsesdato (YYYY-MM-DD)"): str,
        vol.Optional("planned_thaw_date", description="Planlagt optøningsdato (YYYY-MM-DD)"): str,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = tool_input.tool_args
        try:
            item = await get_freezer_manager(hass).async_reserve_item(
                str(args["id"]),
                str(args["meal"]),
                planned_use_date=args.get("planned_use_date"),
                planned_thaw_date=args.get("planned_thaw_date"),
            )
        except Exception as err:
            return {"status": "error", "message": str(err)}
        invalidate_briefing_cache()
        return {"status": "success", "item": item}


class RegistrerForbrugTool(llm.Tool):
    """Tool to deduct confirmed consumption from freezer stock (supports partial consumption)."""

    integration = DOMAIN
    name = "registrerForbrug"
    description = (
        "Nedskriver fryserlageret efter bekræftet forbrug (understøtter delvist forbrug via consumed_quantity eller consumed_portions)."
    )
    parameters = vol.Schema({
        vol.Required("id", description="Fryservarens unikke ID"): str,
        vol.Optional("consumed_quantity", description="Forbrugt mængde (udelad for fuldt forbrug)"): vol.Coerce(float),
        vol.Optional("consumed_portions", description="Forbrugte portioner"): vol.Coerce(int),
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        args = tool_input.tool_args
        try:
            item = await get_freezer_manager(hass).async_register_consumption(
                str(args["id"]),
                consumed_quantity=args.get("consumed_quantity"),
                consumed_portions=args.get("consumed_portions"),
            )
        except Exception as err:
            return {"status": "error", "message": str(err)}
        invalidate_briefing_cache()
        return {"status": "success", "item": item}


class SaetFrysekapacitetTool(llm.Tool):
    """Tool to set the household freezer capacity level."""

    integration = DOMAIN
    name = "saetFrysekapacitet"
    description = "Sætter familiens aktuelle frysekapacitet: 'available', 'limited' eller 'full'."
    parameters = vol.Schema({
        vol.Required("capacity", description="Kapacitetsniveau"): vol.In(list(FREEZER_CAPACITIES)),
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        try:
            res = await get_freezer_manager(hass).async_set_capacity(str(tool_input.tool_args["capacity"]))
        except Exception as err:
            return {"status": "error", "message": str(err)}
        invalidate_briefing_cache()
        return {"status": "success", **res}


class ImporterOpskriftFraUrlTool(llm.Tool):
    """Tool to extract a recipe from a Facebook Reel, social post, or recipe webpage URL."""

    integration = DOMAIN
    name = "importerOpskriftFraUrl"
    description = (
        "Henter og udtrækker opskriftstekst automatisk fra en URL (f.eks. Facebook Reel/Short, "
        "opskriftsside med JSON-LD eller madblog), så brugeren slipper for at tage mange screenshots. "
        "Returnerer udtrukket titel, ingredienser og fremgangsmåde (eller gemmer automatisk hvis auto_save=true)."
    )
    parameters = vol.Schema({
        vol.Required("url", description="Link til opskriften, f.eks. https://www.facebook.com/reel/..."): str,
        vol.Optional("auto_save", description="Hvis true, oversættes og gemmes opskriften automatisk i kogebogen via HA AI Task.", default=False): bool,
    })

    async def async_call(self, hass: HomeAssistant, tool_input: llm.ToolInput, llm_context: llm.LLMContext) -> dict[str, Any]:
        url = str(tool_input.tool_args.get("url") or "").strip()
        auto_save = bool(tool_input.tool_args.get("auto_save", False))
        try:
            res = await async_import_recipe_from_url(hass, url, auto_save=auto_save)
        except Exception as err:
            _LOGGER.warning("Fejl ved URL-opskriftsudtræk (%s): %s", url, err)
            return {"status": "error", "url": url, "message": str(err)}
        if res.get("saved_recipe"):
            invalidate_briefing_cache()
        return res


class MadplanLlmApi(llm.API):
    """LLM API exposing only the family's Madplan & REMA 1000 toolset."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the Madplan LLM API."""
        super().__init__(
            hass=hass,
            id="madplan",
            name="Madplan & REMA 1000",
        )
        self.requires_admin = False

    async def async_get_api_instance(
        self, llm_context: llm.LLMContext
    ) -> llm.APIInstance:
        """Return the API instance with all Madplan and Cookbook tools."""
        prompt = (
            "Du er familiens personlige madplan-, indkøbs-, fryser- og kogebogsassistent. "
            "Brug 'hentUgensBriefing' til at hente kalendervagter, favoritter, sæson, radar, tilbud, indkøbsbuffer, fryserlager, frysekapacitet og kogebogsinspiration. "
            "Brug 'hentRemaIndkobsliste', 'soegRemaProdukter', 'tilfojVarerTilRema', 'opdaterRemaVare' og 'fjernFraRemaIndkobsliste' til sikker REMA-styring med read-back verifikation. "
            "Brug 'hentIndkoebsbuffer', 'opretIndkoebspost', 'opdaterIndkoebspost', 'fjernIndkoebspost' og 'aktiverUdskudteIndkoeb' til udskudte, manglende og fejlede varer. "
            "Brug 'hentFryserlager', 'opretFryservare', 'opdaterFryservare', 'reserverFryservare', 'registrerForbrug' og 'saetFrysekapacitet' til fryserstyring og reservationer. "
            "Brug 'importerOpskriftFraUrl' når brugeren sender et link (f.eks. Facebook Reel/Short eller opskriftsside), og 'gemOpskrift', 'opdaterOpskrift', 'rateOpskrift', 'hentKogebog' til familiens kogebog. "
            f"Facetter: protein ({', '.join(PROTEIN_OPTIONS)}), rettype ({', '.join(RETTYPE_OPTIONS)}), saeson ({', '.join(SAESON_OPTIONS)}), egenskaber ({', '.join(EGENSKAB_OPTIONS)}). "
            "Husk altid at give brugeren det direkte HTML-link ('url') når en opskrift gemmes eller planlægges!"
        )
        tools = [
            HentUgensBriefingTool(),
            HentRemaIndkobslisteTool(),
            SoegRemaProdukterTool(),
            TilfojVarerTilRemaTool(),
            OpdaterRemaVareTool(),
            FjernFraRemaIndkobslisteTool(),
            HentIndkoebsbufferTool(),
            OpretIndkoebspostTool(),
            OpdaterIndkoebspostTool(),
            FjernIndkoebspostTool(),
            AktiverUdskudteIndkoebTool(),
            HentFryserlagerTool(),
            OpretFryservareTool(),
            OpdaterFryservareTool(),
            ReserverFryservareTool(),
            RegistrerForbrugTool(),
            SaetFrysekapacitetTool(),
            ImporterOpskriftFraUrlTool(),
            GemUgensOpskrifterTool(),
            GemIOpskriftsbogTool(),
            GemOpskriftTool(),
            OpdaterOpskriftTool(),
            RateOpskriftTool(),
            HentOpskriftsbogTool(),
            HentKogebogTool(),
        ]
        return llm.APIInstance(self, prompt, llm_context, tools)


def async_register_madplan_mcp(
    hass: HomeAssistant, entry: ConfigEntry
) -> None:
    """Register the Madplan LLM API so Home Assistant's official MCP server exposes it."""
    # Unregister any existing registration first
    async_unregister_madplan_mcp(hass)

    api = MadplanLlmApi(hass=hass)

    unsub = llm.async_register_api(hass, api)
    hass.data.setdefault(DOMAIN, {})[DATA_MCP_UNSUB] = unsub

    _LOGGER.info(
        "Madplan LLM API registreret! Eksponeret via Home Assistant MCP på /api/mcp/madplan"
    )

    # Forvarm cachen i baggrunden, så briefing altid svarer prompte (<0.1s)
    hass.async_create_task(async_get_ugens_briefing(hass, force=True))


def async_unregister_madplan_mcp(hass: HomeAssistant) -> None:
    """Unregister the Madplan LLM API."""
    unsub = hass.data.get(DOMAIN, {}).pop(DATA_MCP_UNSUB, None)
    if unsub:
        try:
            unsub()
            _LOGGER.info("Madplan LLM API afregistreret.")
        except (KeyError, Exception) as err:
            _LOGGER.debug("Fejl ved afregistrering af Madplan LLM API ignoreret: %s", err)
