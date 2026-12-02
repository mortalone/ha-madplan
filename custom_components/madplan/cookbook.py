"""Persistent cookbook and recipe library for Madplan (v1.4.0 with structured facets)."""

from __future__ import annotations

import html
import logging
import os
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
import homeassistant.util.dt as dt_util

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "madplan_cookbook"
STORAGE_VERSION = 1
BASE_URL = "https://smart.e-cart.dk/local/opskrifter"

# Canonical controlled vocabularies for structured indexing
PROTEIN_OPTIONS: list[str] = [
    "Kylling",
    "Oksekød",
    "Svinekød",
    "Fisk",
    "Vegetar",
    "Andet",
]

RETTYPE_OPTIONS: list[str] = [
    "Pasta",
    "Ris & Wok",
    "Ovn & Fad",
    "Gryde & Simre",
    "Pande & Grill",
    "Wrap & Sandwich",
    "Salat",
    "Suppe",
    "Pizza & Burger",
    "Klassisk dansk",
]

SAESON_OPTIONS: list[str] = [
    "Helårs",
    "Forår",
    "Sommer",
    "Efterår",
    "Vinter",
]

EGENSKAB_OPTIONS: list[str] = [
    "Hurtig hverdag",
    "Slowcooker / Forberedelse",
    "Weekend / Hygge",
    "Restemad / 2 dage",
    "Børnefavorit",
]

_PROTEIN_ALIASES: dict[str, str] = {
    "kylling": "Kylling",
    "fjerkræ": "Kylling",
    "fjerkrae": "Kylling",
    "chicken": "Kylling",
    "kalkun": "Kylling",
    "and": "Kylling",
    "okse": "Oksekød",
    "oksekød": "Oksekød",
    "oksekoed": "Oksekød",
    "hakket oksekød": "Oksekød",
    "beef": "Oksekød",
    "kalv": "Oksekød",
    "svin": "Svinekød",
    "svinekød": "Svinekød",
    "svinekoed": "Svinekød",
    "gris": "Svinekød",
    "skinke": "Svinekød",
    "pork": "Svinekød",
    "medister": "Svinekød",
    "fisk": "Fisk",
    "laks": "Fisk",
    "torsk": "Fisk",
    "salmon": "Fisk",
    "skaldyr": "Fisk",
    "rejer": "Fisk",
    "vegetar": "Vegetar",
    "vegetarisk": "Vegetar",
    "kødfri": "Vegetar",
    "koedfri": "Vegetar",
    "vegansk": "Vegetar",
    "andet": "Andet",
}

_RETTYPE_ALIASES: dict[str, str] = {
    "pasta": "Pasta",
    "orzo": "Pasta",
    "spaghetti": "Pasta",
    "lasagne": "Pasta",
    "ris": "Ris & Wok",
    "wok": "Ris & Wok",
    "ris & wok": "Ris & Wok",
    "ovn": "Ovn & Fad",
    "fad": "Ovn & Fad",
    "ovn & fad": "Ovn & Fad",
    "ovnret": "Ovn & Fad",
    "tærte": "Ovn & Fad",
    "gryde": "Gryde & Simre",
    "gryderet": "Gryde & Simre",
    "simre": "Gryde & Simre",
    "simremad": "Gryde & Simre",
    "gryde & simre": "Gryde & Simre",
    "pande": "Pande & Grill",
    "panderet": "Pande & Grill",
    "grill": "Pande & Grill",
    "pande & grill": "Pande & Grill",
    "wrap": "Wrap & Sandwich",
    "wraps": "Wrap & Sandwich",
    "sandwich": "Wrap & Sandwich",
    "sandwiches": "Wrap & Sandwich",
    "burrito": "Wrap & Sandwich",
    "quesadilla": "Wrap & Sandwich",
    "fajita": "Wrap & Sandwich",
    "tacos": "Wrap & Sandwich",
    "wrap & sandwich": "Wrap & Sandwich",
    "salat": "Salat",
    "pastasalat": "Salat",
    "suppe": "Suppe",
    "pizza": "Pizza & Burger",
    "burger": "Pizza & Burger",
    "pizza & burger": "Pizza & Burger",
    "dansk": "Klassisk dansk",
    "klassisk": "Klassisk dansk",
    "klassisk dansk": "Klassisk dansk",
}

_SAESON_ALIASES: dict[str, str] = {
    "helårs": "Helårs",
    "helaars": "Helårs",
    "hele året": "Helårs",
    "alle": "Helårs",
    "forår": "Forår",
    "foraar": "Forår",
    "spring": "Forår",
    "sommer": "Sommer",
    "summer": "Sommer",
    "efterår": "Efterår",
    "efteraar": "Efterår",
    "autumn": "Efterår",
    "fall": "Efterår",
    "vinter": "Vinter",
    "winter": "Vinter",
}

_EGENSKAB_ALIASES: dict[str, str] = {
    "hurtig": "Hurtig hverdag",
    "hurtig hverdag": "Hurtig hverdag",
    "hverdag": "Hurtig hverdag",
    "hverdagsmad": "Hurtig hverdag",
    "slowcooker": "Slowcooker / Forberedelse",
    "crockpot": "Slowcooker / Forberedelse",
    "forberedelse": "Slowcooker / Forberedelse",
    "slowcooker / forberedelse": "Slowcooker / Forberedelse",
    "weekend": "Weekend / Hygge",
    "hygge": "Weekend / Hygge",
    "gæstemad": "Weekend / Hygge",
    "weekend / hygge": "Weekend / Hygge",
    "restemad": "Restemad / 2 dage",
    "2 dage": "Restemad / 2 dage",
    "rester": "Restemad / 2 dage",
    "restemad / 2 dage": "Restemad / 2 dage",
    "børnefavorit": "Børnefavorit",
    "boernefavorit": "Børnefavorit",
    "børnevenlig": "Børnefavorit",
}

_PROTEIN_EMOJI = {
    "Kylling": "🍗",
    "Oksekød": "🥩",
    "Svinekød": "🥓",
    "Fisk": "🐟",
    "Vegetar": "🥦",
    "Andet": "🍽️",
}

_SAESON_EMOJI = {
    "Helårs": "🌍",
    "Forår": "🌱",
    "Sommer": "☀️",
    "Efterår": "🍂",
    "Vinter": "❄️",
}

_EGENSKAB_EMOJI = {
    "Hurtig hverdag": "⚡",
    "Slowcooker / Forberedelse": "🥘",
    "Weekend / Hygge": "🎉",
    "Restemad / 2 dage": "🥡",
    "Børnefavorit": "🧒",
}


def _get_store(hass: HomeAssistant) -> Store:
    """Return storage instance."""
    return Store(hass, STORAGE_VERSION, STORAGE_KEY)


def _slugify(text: str) -> str:
    """Convert title to clean ASCII URL slug (transliterating Danish æ/ø/å)."""
    s = str(text).lower().strip()
    replacements = {
        "æ": "ae",
        "ø": "oe",
        "å": "aa",
        "é": "e",
        "è": "e",
        "ê": "e",
        "ä": "ae",
        "ö": "oe",
        "ü": "u",
        "&": "og",
    }
    for src, dst in replacements.items():
        s = s.replace(src, dst)
    clean = re.sub(r"[^a-z0-9\s-]", "", s).strip()
    slug = re.sub(r"[-\s]+", "-", clean)
    return slug or "opskrift"


def _as_str_list(val: Any) -> list[str]:
    """Normalize string or list into list of non-empty stripped strings."""
    if not val:
        return []
    if isinstance(val, str):
        parts = [p.strip() for p in re.split(r"[,;|]", val) if p.strip()]
        return parts
    if isinstance(val, list):
        return [str(v).strip() for v in val if str(v).strip()]
    return []


def _normalize_protein(val: str | None) -> str | None:
    if not val:
        return None
    low = str(val).strip().lower()
    if low in _PROTEIN_ALIASES:
        return _PROTEIN_ALIASES[low]
    for opt in PROTEIN_OPTIONS:
        if opt.lower() == low:
            return opt
    return None


def _normalize_rettype(val: str | None) -> str | None:
    if not val:
        return None
    low = str(val).strip().lower()
    if low in _RETTYPE_ALIASES:
        return _RETTYPE_ALIASES[low]
    for opt in RETTYPE_OPTIONS:
        if opt.lower() == low:
            return opt
    return None


def _normalize_saeson(val: Any) -> list[str]:
    items = _as_str_list(val)
    out: list[str] = []
    for item in items:
        low = item.lower()
        mapped = _SAESON_ALIASES.get(low)
        if not mapped:
            for opt in SAESON_OPTIONS:
                if opt.lower() == low:
                    mapped = opt
                    break
        if mapped and mapped not in out:
            out.append(mapped)
    return out


def _normalize_egenskaber(val: Any) -> list[str]:
    items = _as_str_list(val)
    out: list[str] = []
    for item in items:
        low = item.lower()
        mapped = _EGENSKAB_ALIASES.get(low)
        if not mapped:
            for opt in EGENSKAB_OPTIONS:
                if opt.lower() == low:
                    mapped = opt
                    break
        if mapped and mapped not in out:
            out.append(mapped)
    return out


def _normalize_tags(val: Any) -> list[str]:
    items = _as_str_list(val)
    out: list[str] = []
    for item in items:
        clean = item.lstrip("#").strip().lower()
        if clean and clean not in out:
            out.append(clean)
    return out[:12]


def _infer_facets(recipe: dict[str, Any]) -> dict[str, Any]:
    """Deterministically infer missing facets from title, category, ingredients, notes and time."""
    titel = str(recipe.get("titel") or "")
    kategori = str(recipe.get("kategori") or "")
    noter = str(recipe.get("noter") or "")
    ingr_text = " ".join(str(i) for i in (recipe.get("ingredienser") or []))
    blob = f"{titel} {kategori} {noter} {ingr_text}".lower()
    title_cat = f"{titel} {kategori}".lower()

    # 1. Protein
    protein = _normalize_protein(recipe.get("protein")) or _normalize_protein(kategori)
    if not protein:
        if any(k in blob for k in ["laks", "salmon", "torsk", "fisk", "rejer", "tun"]):
            protein = "Fisk"
        elif any(k in blob for k in ["kylling", "chicken", "kalkun"]):
            protein = "Kylling"
        elif any(k in blob for k in ["oksekød", "okse", "hakket okse", "culotte", "beef", "kalv"]):
            protein = "Oksekød"
        elif any(k in blob for k in ["svinekød", "svinemørbrad", "skinke", "medister", "flæsk", "kotelet"]):
            protein = "Svinekød"
        elif "bacon" in blob and not any(k in title_cat for k in ["pastasalat", "salat"]):
            protein = "Svinekød"
        elif any(k in title_cat for k in ["vegetar", "kødfri", "grøntsags"]):
            protein = "Vegetar"
        else:
            protein = "Andet"

    # 2. Rettype
    rettype = _normalize_rettype(recipe.get("rettype")) or _normalize_rettype(kategori)
    if not rettype:
        if any(k in title_cat for k in ["pastasalat", "pasta salad", "salat", "salad"]):
            rettype = "Salat"
        elif any(k in title_cat for k in ["sandwich", "burrito", "quesadilla", "fajita", "wrap", "taco", "tortilla"]):
            rettype = "Wrap & Sandwich"
        elif any(k in title_cat for k in ["pasta", "spaghetti", "orzo", "penne", "lasagne", "tagliatelle"]):
            rettype = "Pasta"
        elif any(k in title_cat for k in ["suppe", "soup"]):
            rettype = "Suppe"
        elif any(k in title_cat for k in ["pizza", "burger"]):
            rettype = "Pizza & Burger"
        elif any(k in title_cat for k in ["wok", "fried rice", "risotto", "karry", "butterchicken", "ris"]):
            rettype = "Ris & Wok"
        elif any(k in title_cat for k in ["skinkestang", "tærte", "ovnbagt", "fad", "butterdej"]):
            rettype = "Ovn & Fad"
        elif any(k in title_cat for k in ["crockpot", "simre", "gryde", "chili con carne", "boller i karry"]):
            rettype = "Gryde & Simre"
        elif any(k in title_cat for k in ["frikadeller", "medister", "flæskesteg", "mørbrad"]):
            rettype = "Klassisk dansk"
        else:
            rettype = "Pande & Grill"

    # 3. Sæson
    saeson = _normalize_saeson(recipe.get("saeson"))
    if not saeson:
        if rettype == "Salat" or any(k in blob for k in ["server kold", "koldskål", "grill", "sommer"]):
            saeson = ["Forår", "Sommer"]
        elif any(k in blob for k in ["crockpot", "simre", "suppe", "skinkestang", "rodfrugter", "risengrød", "mortensaften"]):
            saeson = ["Efterår", "Vinter"]
        else:
            saeson = ["Helårs"]

    # 4. Egenskaber
    egenskaber = _normalize_egenskaber(recipe.get("egenskaber"))
    if not egenskaber:
        tid = recipe.get("tid_minutter") or 35
        try:
            tid_int = int(tid)
        except (ValueError, TypeError):
            tid_int = 35
        is_prep = any(k in blob for k in ["crockpot", "slowcooker", "på køl", "trækketid", "laves på forhånd"])
        if is_prep:
            egenskaber.append("Slowcooker / Forberedelse")
        if tid_int <= 35 and not is_prep:
            egenskaber.append("Hurtig hverdag")
        if any(k in blob for k in ["fredag", "weekend", "hygge", "burrito", "quesadilla", "fajita", "burger", "pizza"]):
            if "Weekend / Hygge" not in egenskaber:
                egenskaber.append("Weekend / Hygge")
        if any(k in blob for k in ["rester", "2–3 dage", "2-3 dage", "tilbehør", "pastasalat"]):
            if "Restemad / 2 dage" not in egenskaber:
                egenskaber.append("Restemad / 2 dage")
        if (recipe.get("rating") or 0) >= 5 or any(k in blob for k in ["ungerne elsker", "børnefavorit"]):
            if "Børnefavorit" not in egenskaber:
                egenskaber.append("Børnefavorit")

    # 5. Tags
    tags = _normalize_tags(recipe.get("tags"))
    if not tags:
        inferred_tags: list[str] = []
        keyword_tags = [
            ("one-pot", ["one pot", "one-pot", "1 gryde"]),
            ("crockpot", ["crockpot", "slowcooker"]),
            ("tex-mex", ["fajita", "quesadilla", "taco", "burrito", "chipotle"]),
            ("cremet", ["fløde", "flødeost", "boursin", "alfredo", "cremet", "cremefraiche"]),
            ("laks", ["laks", "salmon"]),
            ("bacon", ["bacon"]),
            ("pastasalat", ["pastasalat", "pasta salad"]),
            ("kold", ["server kold", "kold"]),
            ("ovnbagt", ["ovnbagt", "ovn", "butterdej"]),
            ("airfryer", ["airfryer"]),
            ("spicy", ["cajun", "chili", "chipotle", "spicy"]),
        ]
        for tag_name, triggers in keyword_tags:
            if any(t in blob for t in triggers):
                inferred_tags.append(tag_name)
        tags = inferred_tags[:8]

    return {
        "protein": protein,
        "rettype": rettype,
        "saeson": saeson,
        "egenskaber": egenskaber,
        "tags": tags,
    }


def enrich_recipe_facets(recipe: dict[str, Any]) -> dict[str, Any]:
    """Ensure a recipe has clean ASCII id, URL, and all 4 structured facets + tags."""
    r_id = recipe.get("id")
    if not r_id or any(ord(ch) > 127 for ch in str(r_id)):
        r_id = _slugify(recipe.get("titel", "opskrift"))
    recipe["id"] = r_id
    recipe["url"] = f"{BASE_URL}/{r_id}.html"

    facets = _infer_facets(recipe)
    recipe["protein"] = facets["protein"]
    recipe["rettype"] = facets["rettype"]
    recipe["saeson"] = facets["saeson"]
    recipe["egenskaber"] = facets["egenskaber"]
    recipe["tags"] = facets["tags"]

    # Keep kategori coherent for legacy callers
    if not recipe.get("kategori") or recipe.get("kategori") == "Hverdagsmad":
        recipe["kategori"] = facets["protein"] if facets["protein"] != "Andet" else facets["rettype"]

    return recipe


def build_cookbook_index(recipes: list[dict[str, Any]]) -> dict[str, Any]:
    """Build compact facet count summary for scalable AI & sensor indexing."""
    by_protein: dict[str, int] = {}
    by_rettype: dict[str, int] = {}
    by_saeson: dict[str, int] = {}
    by_egenskab: dict[str, int] = {}

    for r in recipes:
        p = r.get("protein") or "Andet"
        by_protein[p] = by_protein.get(p, 0) + 1

        rt = r.get("rettype") or "Pande & Grill"
        by_rettype[rt] = by_rettype.get(rt, 0) + 1

        for s in (r.get("saeson") or ["Helårs"]):
            by_saeson[s] = by_saeson.get(s, 0) + 1

        for eg in (r.get("egenskaber") or []):
            by_egenskab[eg] = by_egenskab.get(eg, 0) + 1

    return {
        "total": len(recipes),
        "protein": by_protein,
        "rettype": by_rettype,
        "saeson": by_saeson,
        "egenskaber": by_egenskab,
    }


def filter_recipes(
    recipes: list[dict[str, Any]],
    *,
    protein: str | None = None,
    rettype: str | None = None,
    saeson: str | None = None,
    egenskab: str | None = None,
    tag: str | None = None,
    sogning: str | None = None,
    kategori: str | None = None,
    kok: str | None = None,
    max_tid: int | None = None,
    kun_nye: bool = False,
    kun_favoritter: bool = False,
) -> list[dict[str, Any]]:
    """Filter cookbook recipes across all structured facets and free-text search."""
    result = list(recipes)

    if protein:
        norm_p = (_normalize_protein(protein) or protein).lower()
        result = [r for r in result if norm_p in str(r.get("protein", "")).lower()]

    if rettype:
        norm_rt = (_normalize_rettype(rettype) or rettype).lower()
        result = [r for r in result if norm_rt in str(r.get("rettype", "")).lower()]

    if saeson:
        norm_s_list = _normalize_saeson(saeson)
        target_s = (norm_s_list[0] if norm_s_list else str(saeson)).lower()
        # Match requested season OR year-round ('Helårs'), placing exact matches first
        exact = [
            r for r in result
            if any(s.lower() == target_s for s in (r.get("saeson") or []))
        ]
        if target_s != "helårs":
            year_round = [
                r for r in result
                if r not in exact
                and any(s.lower() == "helårs" for s in (r.get("saeson") or []))
            ]
            result = exact + year_round
        else:
            result = exact

    if egenskab:
        norm_e_list = _normalize_egenskaber(egenskab)
        target_e = (norm_e_list[0] if norm_e_list else str(egenskab)).lower()
        result = [
            r for r in result
            if any(target_e in e.lower() for e in (r.get("egenskaber") or []))
        ]

    if tag:
        t_low = str(tag).lstrip("#").strip().lower()
        result = [
            r for r in result
            if any(t_low in t.lower() for t in (r.get("tags") or []))
            or t_low in str(r.get("titel", "")).lower()
        ]

    if kategori:
        cat_low = str(kategori).strip().lower()
        result = [
            r for r in result
            if cat_low in str(r.get("kategori", "")).lower()
            or cat_low in str(r.get("protein", "")).lower()
            or cat_low in str(r.get("rettype", "")).lower()
        ]

    if kok:
        kok_low = str(kok).strip().lower()
        result = [r for r in result if kok_low in str(r.get("kok", "")).lower()]

    if max_tid is not None:
        try:
            max_t = int(max_tid)
            result = [
                r for r in result
                if (r.get("tid_minutter") is None or int(r.get("tid_minutter")) <= max_t)
            ]
        except (ValueError, TypeError):
            pass

    if kun_nye:
        result = [r for r in result if r.get("status") == "skal_proeves"]

    if kun_favoritter:
        result = [r for r in result if (r.get("rating") or 0) >= 4]

    if sogning:
        q = str(sogning).strip().lower()
        filtered = []
        for r in result:
            searchable = " ".join([
                str(r.get("titel") or ""),
                str(r.get("protein") or ""),
                str(r.get("rettype") or ""),
                " ".join(r.get("saeson") or []),
                " ".join(r.get("egenskaber") or []),
                " ".join(r.get("tags") or []),
                str(r.get("noter") or ""),
                " ".join(str(i) for i in (r.get("ingredienser") or [])),
            ]).lower()
            if q in searchable:
                filtered.append(r)
        result = filtered

    return result


async def async_get_cookbook(hass: HomeAssistant) -> dict[str, Any]:
    """Load cookbook from disk and ensure all recipes carry clean URLs and facets."""
    store = _get_store(hass)
    data = await store.async_load()
    if not isinstance(data, dict):
        return {"opskrifter": [], "sidst_opdateret": None}
    if "opskrifter" not in data or not isinstance(data["opskrifter"], list):
        data["opskrifter"] = []

    for r in data["opskrifter"]:
        enrich_recipe_facets(r)

    return data


def _generate_recipe_html(recipe: dict[str, Any]) -> str:
    """Generate a clean, responsive, mobile-first HTML document for a recipe."""
    enrich_recipe_facets(recipe)

    titel = html.escape(str(recipe.get("titel") or "Opskrift"))
    protein = str(recipe.get("protein") or "Andet")
    rettype = str(recipe.get("rettype") or "Pande & Grill")
    saesoner = recipe.get("saeson") or ["Helårs"]
    egenskaber = recipe.get("egenskaber") or []
    tags = recipe.get("tags") or []

    kok = html.escape(str(recipe.get("kok") or "Jacob"))
    personer = recipe.get("personer", 5)
    tid = recipe.get("tid_minutter", 30)
    kilde = html.escape(str(recipe.get("kilde") or ""))
    kilde_url = html.escape(str(recipe.get("kilde_url") or ""))
    status = recipe.get("status", "skal_proeves")
    rating = recipe.get("rating")
    noter = html.escape(str(recipe.get("noter") or ""))

    stars_str = ""
    if rating:
        try:
            r_int = int(rating)
            stars_str = "★" * r_int + "☆" * (5 - r_int)
        except (ValueError, TypeError):
            stars_str = ""

    status_label = "Ny – til afprøvning" if status == "skal_proeves" else "Afprøvet favorit"
    status_cls = "badge-new" if status == "skal_proeves" else "badge-proven"

    p_emoji = _PROTEIN_EMOJI.get(protein, "🍽️")
    facet_badges = [
        f'<span class="badge badge-protein">{p_emoji} {html.escape(protein)}</span>',
        f'<span class="badge badge-rettype">🍴 {html.escape(rettype)}</span>',
    ]
    for s in saesoner:
        s_emoji = _SAESON_EMOJI.get(s, "🌍")
        facet_badges.append(f'<span class="badge badge-saeson">{s_emoji} {html.escape(s)}</span>')
    for eg in egenskaber:
        e_emoji = _EGENSKAB_EMOJI.get(eg, "✨")
        facet_badges.append(f'<span class="badge badge-egenskab">{e_emoji} {html.escape(eg)}</span>')
    facet_badges.append(f'<span class="badge {status_cls}">{status_label}</span>')

    tags_html = ""
    if tags:
        tag_spans = " ".join(f'<span class="tag-chip">#{html.escape(t)}</span>' for t in tags)
        tags_html = f'<div class="tag-row">{tag_spans}</div>'

    # Find frem
    find_frem = recipe.get("find_frem") or []
    find_frem_html = ""
    if find_frem:
        items_html = "\n".join(
            f'        <label class="checklist-item"><input type="checkbox"><span>{html.escape(str(item))}</span></label>'
            for item in find_frem
        )
        find_frem_html = f"""
    <section class="card">
      <h2>🛒 Find frem på bordet inden start</h2>
      <div class="checklist">
{items_html}
      </div>
    </section>
"""

    # Ingredienser
    ingredienser = recipe.get("ingredienser") or []
    ingr_html = ""
    if ingredienser:
        items_html = "\n".join(
            f"        <li>{html.escape(str(item))}</li>" for item in ingredienser
        )
        ingr_html = f"""
    <section class="card">
      <h2>📋 Ingredienser ({personer} personer)</h2>
      <ul class="ingredients-list">
{items_html}
      </ul>
    </section>
"""

    # Guide
    guide = recipe.get("guide") or []
    guide_html = ""
    if guide:
        steps_html = []
        for step in guide:
            if isinstance(step, dict):
                s_tid = html.escape(str(step.get("tid") or ""))
                s_trin = html.escape(str(step.get("trin") or ""))
            else:
                s_tid = ""
                s_trin = html.escape(str(step))
            steps_html.append(
                f"""        <div class="step-card">
          <div class="step-time">{s_tid}</div>
          <div class="step-text">{s_trin}</div>
        </div>"""
            )
        guide_html = f"""
    <section class="card">
      <h2>⏱️ Trin-for-trin guide mod spisetid</h2>
      <div class="timeline">
{"\n".join(steps_html)}
      </div>
    </section>
"""

    noter_html = ""
    if noter:
        noter_html = f"""
    <div class="note-box">
      <strong>Familiens noter:</strong> {noter}
    </div>
"""

    source_html = ""
    if kilde_url:
        kilde_label = f"Kilde: {kilde}" if kilde else "Åbn oprindelig kilde"
        source_html = f"""
    <a href="{kilde_url}" target="_blank" rel="noopener noreferrer" class="btn-source">
      🔗 {html.escape(kilde_label)}
    </a>
"""

    stars_html = f'<div class="stars">{stars_str}</div>' if stars_str else ""

    return f"""<!DOCTYPE html>
<html lang="da">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{titel} – Familiens Kogebog</title>
  <style>
    :root {{
      --bg: #f8fafc;
      --card-bg: #ffffff;
      --text: #0f172a;
      --text-muted: #64748b;
      --primary: #ea580c;
      --primary-light: #ffedd5;
      --border: #e2e8f0;
      --accent: #10b981;
      --star: #f59e0b;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0f172a;
        --card-bg: #1e293b;
        --text: #f8fafc;
        --text-muted: #94a3b8;
        --primary: #f97316;
        --primary-light: #431407;
        --border: #334155;
        --accent: #34d399;
        --star: #fbbf24;
      }}
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.55;
      padding: 16px 12px 40px;
    }}
    .container {{ max-width: 680px; margin: 0 auto; }}
    .top-nav {{ margin-bottom: 14px; }}
    .back-link {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      color: var(--primary);
      text-decoration: none;
      font-weight: 600;
      font-size: 14px;
    }}
    header {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 20px;
      margin-bottom: 16px;
      box-shadow: 0 2px 6px rgba(0,0,0,0.03);
    }}
    .badges {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-bottom: 12px;
    }}
    .badge {{
      font-size: 12px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 9999px;
      background: var(--primary-light);
      color: var(--primary);
    }}
    .badge-rettype {{ background: #f1f5f9; color: #334155; }}
    .badge-saeson {{ background: #fef3c7; color: #92400e; }}
    .badge-egenskab {{ background: #ede9fe; color: #6d28d9; }}
    .badge-new {{ background: #e0f2fe; color: #0284c7; }}
    .badge-proven {{ background: #dcfce7; color: #166534; }}
    @media (prefers-color-scheme: dark) {{
      .badge-rettype {{ background: #334155; color: #e2e8f0; }}
      .badge-saeson {{ background: #451a03; color: #fcd34d; }}
      .badge-egenskab {{ background: #2e1065; color: #c4b5fd; }}
      .badge-new {{ background: #082f49; color: #38bdf8; }}
      .badge-proven {{ background: #052e16; color: #4ade80; }}
    }}
    h1 {{ font-size: 24px; font-weight: 800; line-height: 1.25; margin-bottom: 10px; }}
    .meta-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 14px;
      font-size: 14px;
      color: var(--text-muted);
      margin-bottom: 8px;
    }}
    .stars {{ color: var(--star); font-size: 20px; letter-spacing: 2px; margin-top: 6px; }}
    .tag-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      margin-top: 10px;
    }}
    .tag-chip {{
      font-size: 12px;
      color: var(--text-muted);
      background: var(--bg);
      border: 1px solid var(--border);
      padding: 2px 8px;
      border-radius: 8px;
    }}
    .note-box {{
      background: var(--primary-light);
      border-left: 4px solid var(--primary);
      padding: 12px 14px;
      border-radius: 10px;
      font-size: 14px;
      margin-bottom: 16px;
    }}
    .card {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 18px;
      margin-bottom: 16px;
      box-shadow: 0 2px 6px rgba(0,0,0,0.03);
    }}
    .card h2 {{
      font-size: 17px;
      font-weight: 700;
      margin-bottom: 12px;
      padding-bottom: 8px;
      border-bottom: 1px solid var(--border);
    }}
    .checklist {{ display: flex; flex-direction: column; gap: 10px; }}
    .checklist-item {{
      display: flex;
      align-items: flex-start;
      gap: 10px;
      font-size: 15px;
      cursor: pointer;
    }}
    .checklist-item input[type="checkbox"] {{
      width: 20px;
      height: 20px;
      margin-top: 2px;
      accent-color: var(--primary);
      flex-shrink: 0;
    }}
    .checklist-item input:checked + span {{
      text-decoration: line-through;
      color: var(--text-muted);
    }}
    .ingredients-list {{
      list-style: none;
      display: flex;
      flex-direction: column;
      gap: 8px;
      font-size: 15px;
    }}
    .ingredients-list li {{
      padding-left: 16px;
      position: relative;
    }}
    .ingredients-list li::before {{
      content: "•";
      color: var(--primary);
      font-weight: 800;
      position: absolute;
      left: 0;
    }}
    .timeline {{ display: flex; flex-direction: column; gap: 12px; }}
    .step-card {{
      border-left: 3px solid var(--primary);
      padding: 8px 12px;
      background: var(--bg);
      border-radius: 0 12px 12px 0;
    }}
    .step-time {{
      font-size: 13px;
      font-weight: 800;
      color: var(--primary);
      margin-bottom: 4px;
    }}
    .step-text {{ font-size: 15px; }}
    .btn-source {{
      display: inline-block;
      margin-top: 4px;
      padding: 10px 16px;
      border-radius: 12px;
      background: var(--card-bg);
      border: 1px solid var(--border);
      color: var(--text);
      text-decoration: none;
      font-size: 14px;
      font-weight: 600;
    }}
  </style>
</head>
<body>
  <div class="container">
    <nav class="top-nav">
      <a href="index.html" class="back-link">← Alle opskrifter i kogebogen</a>
    </nav>

    <header>
      <div class="badges">
        {" ".join(facet_badges)}
      </div>
      <h1>{titel}</h1>
      <div class="meta-row">
        <span>👨‍🍳 Kok: <strong>{kok}</strong></span>
        <span>👥 {personer} personer</span>
        <span>⏱️ {tid} min</span>
      </div>
      {stars_html}
      {tags_html}
    </header>
{noter_html}{find_frem_html}{ingr_html}{guide_html}{source_html}
  </div>
</body>
</html>
"""


def _generate_index_html(recipes: list[dict[str, Any]]) -> str:
    """Generate the searchable, multi-facet filterable web cookbook index.html."""
    for r in recipes:
        enrich_recipe_facets(r)

    total = len(recipes)
    skal_proeves = sum(1 for r in recipes if r.get("status") == "skal_proeves")
    favoritter = sum(
        1 for r in recipes if r.get("status") == "afproevet" and (r.get("rating") or 0) >= 4
    )

    idx = build_cookbook_index(recipes)

    # Sort: favorites (by rating desc) first, then untried newest first
    sorted_recipes = sorted(
        recipes,
        key=lambda r: (
            0 if r.get("status") == "afproevet" else 1,
            -(r.get("rating") or 0),
            str(r.get("titel") or "").lower(),
        ),
    )

    cards_html: list[str] = []
    for r in sorted_recipes:
        r_id = r.get("id") or _slugify(r.get("titel", "opskrift"))
        titel = html.escape(str(r.get("titel") or "Opskrift"))
        protein = str(r.get("protein") or "Andet")
        rettype = str(r.get("rettype") or "Pande & Grill")
        saesoner = r.get("saeson") or ["Helårs"]
        egenskaber = r.get("egenskaber") or []
        tags = r.get("tags") or []
        kok = html.escape(str(r.get("kok") or "Jacob"))
        tid = r.get("tid_minutter", 30)
        status = r.get("status", "skal_proeves")
        rating = r.get("rating") or 0

        stars_str = ""
        if rating:
            try:
                r_int = int(rating)
                stars_str = "★" * r_int + "☆" * (5 - r_int)
            except (ValueError, TypeError):
                stars_str = ""

        status_badge = (
            '<span class="badge badge-new">Ny</span>'
            if status == "skal_proeves"
            else '<span class="badge badge-proven">Afprøvet</span>'
        )

        p_emoji = _PROTEIN_EMOJI.get(protein, "🍽️")
        saeson_badges = "".join(
            f'<span class="badge badge-saeson">{_SAESON_EMOJI.get(s, "🌍")} {html.escape(s)}</span>'
            for s in saesoner
        )
        eg_badges = "".join(
            f'<span class="badge badge-egenskab">{_EGENSKAB_EMOJI.get(e, "✨")} {html.escape(e)}</span>'
            for e in egenskaber[:2]
        )
        tag_str = " ".join(f"#{html.escape(t)}" for t in tags[:5])
        tags_div = f'<div class="card-tags">{tag_str}</div>' if tag_str else ""

        ingr_keywords = html.escape(
            " ".join(str(i) for i in (r.get("ingredienser") or []))
        ).lower()
        search_blob = html.escape(
            " ".join([
                str(r.get("titel") or ""),
                protein,
                rettype,
                " ".join(saesoner),
                " ".join(egenskaber),
                " ".join(tags),
                str(r.get("kok") or ""),
                str(r.get("noter") or ""),
            ])
        ).lower() + " " + ingr_keywords

        saeson_attr = html.escape("|".join(s.lower() for s in saesoner))
        eg_attr = html.escape("|".join(e.lower() for e in egenskaber))

        cards_html.append(
            f"""      <a href="{r_id}.html" class="recipe-card"
         data-protein="{html.escape(protein.lower())}"
         data-rettype="{html.escape(rettype.lower())}"
         data-saeson="{saeson_attr}"
         data-egenskab="{eg_attr}"
         data-status="{html.escape(status)}"
         data-fav="{'1' if rating >= 4 else '0'}"
         data-search="{search_blob}">
        <div class="card-badges">
          <span class="badge badge-protein">{p_emoji} {html.escape(protein)}</span>
          <span class="badge badge-rettype">{html.escape(rettype)}</span>
          {saeson_badges}
          {eg_badges}
          {status_badge}
        </div>
        <div class="card-title">{titel}</div>
        {tags_div}
        <div class="card-footer">
          <span>👨‍🍳 {kok} • ⏱️ {tid} min</span>
          <span class="card-stars">{stars_str}</span>
        </div>
      </a>"""
        )

    # Build filter pill rows (only non-empty values for clean UI, ordered canonically)
    protein_pills = ['<button class="pill active" data-group="protein" data-val="all">Alle</button>']
    for p in PROTEIN_OPTIONS:
        cnt = idx["protein"].get(p, 0)
        if cnt > 0:
            em = _PROTEIN_EMOJI.get(p, "🍽️")
            protein_pills.append(
                f'<button class="pill" data-group="protein" data-val="{html.escape(p.lower())}">{em} {html.escape(p)} <span class="cnt">{cnt}</span></button>'
            )

    rettype_pills = ['<button class="pill active" data-group="rettype" data-val="all">Alle</button>']
    for rt in RETTYPE_OPTIONS:
        cnt = idx["rettype"].get(rt, 0)
        if cnt > 0:
            rettype_pills.append(
                f'<button class="pill" data-group="rettype" data-val="{html.escape(rt.lower())}">{html.escape(rt)} <span class="cnt">{cnt}</span></button>'
            )

    saeson_pills = ['<button class="pill active" data-group="saeson" data-val="all">Alle</button>']
    for s in SAESON_OPTIONS:
        cnt = idx["saeson"].get(s, 0)
        if cnt > 0:
            em = _SAESON_EMOJI.get(s, "🌍")
            saeson_pills.append(
                f'<button class="pill" data-group="saeson" data-val="{html.escape(s.lower())}">{em} {html.escape(s)} <span class="cnt">{cnt}</span></button>'
            )

    quick_pills = [
        '<button class="pill active" data-group="quick" data-val="all">Alle</button>',
        f'<button class="pill" data-group="quick" data-val="new">🆕 Skal prøves <span class="cnt">{skal_proeves}</span></button>',
        f'<button class="pill" data-group="quick" data-val="fav">⭐ Favoritter <span class="cnt">{favoritter}</span></button>',
    ]
    for eg in EGENSKAB_OPTIONS:
        cnt = idx["egenskaber"].get(eg, 0)
        if cnt > 0:
            em = _EGENSKAB_EMOJI.get(eg, "✨")
            quick_pills.append(
                f'<button class="pill" data-group="quick" data-val="eg:{html.escape(eg.lower())}">{em} {html.escape(eg)} <span class="cnt">{cnt}</span></button>'
            )

    return f"""<!DOCTYPE html>
<html lang="da">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>Familiens Kogebog 📖</title>
  <style>
    :root {{
      --bg: #f8fafc;
      --card-bg: #ffffff;
      --text: #0f172a;
      --text-muted: #64748b;
      --primary: #ea580c;
      --primary-light: #ffedd5;
      --border: #e2e8f0;
      --accent: #10b981;
      --star: #f59e0b;
    }}
    @media (prefers-color-scheme: dark) {{
      :root {{
        --bg: #0f172a;
        --card-bg: #1e293b;
        --text: #f8fafc;
        --text-muted: #94a3b8;
        --primary: #f97316;
        --primary-light: #431407;
        --border: #334155;
        --accent: #34d399;
        --star: #fbbf24;
      }}
    }}
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    body {{
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif;
      background: var(--bg);
      color: var(--text);
      line-height: 1.5;
      padding: 16px 12px 40px;
    }}
    .container {{ max-width: 720px; margin: 0 auto; }}
    header {{ margin-bottom: 16px; text-align: center; }}
    h1 {{ font-size: 26px; font-weight: 800; margin-bottom: 4px; }}
    .subtitle {{ font-size: 14px; color: var(--text-muted); }}
    .search-box {{ margin-bottom: 12px; }}
    .search-box input {{
      width: 100%;
      padding: 12px 16px;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--card-bg);
      color: var(--text);
      font-size: 15px;
      outline: none;
    }}
    .search-box input:focus {{ border-color: var(--primary); }}
    .filters-panel {{
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 12px 12px 6px;
      margin-bottom: 14px;
    }}
    .filter-row {{ margin-bottom: 8px; }}
    .filter-label {{
      font-size: 11px;
      font-weight: 700;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-muted);
      margin-bottom: 5px;
    }}
    .filter-pills {{
      display: flex;
      gap: 6px;
      overflow-x: auto;
      padding-bottom: 4px;
      scrollbar-width: none;
    }}
    .filter-pills::-webkit-scrollbar {{ display: none; }}
    .pill {{
      padding: 5px 11px;
      border-radius: 9999px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: var(--text);
      font-size: 12.5px;
      font-weight: 600;
      cursor: pointer;
      white-space: nowrap;
      display: inline-flex;
      align-items: center;
      gap: 4px;
    }}
    .pill .cnt {{
      font-size: 11px;
      opacity: 0.7;
    }}
    .pill.active {{
      background: var(--primary);
      color: #ffffff;
      border-color: var(--primary);
    }}
    .pill.active .cnt {{ opacity: 0.9; }}
    .results-bar {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 13px;
      color: var(--text-muted);
      margin-bottom: 10px;
      padding: 0 2px;
    }}
    .reset-btn {{
      background: none;
      border: none;
      color: var(--primary);
      font-size: 13px;
      font-weight: 700;
      cursor: pointer;
      display: none;
    }}
    .grid {{ display: flex; flex-direction: column; gap: 12px; }}
    .recipe-card {{
      display: block;
      background: var(--card-bg);
      border: 1px solid var(--border);
      border-radius: 16px;
      padding: 15px;
      text-decoration: none;
      color: inherit;
      box-shadow: 0 2px 4px rgba(0,0,0,0.02);
      transition: transform 0.1s ease, border-color 0.1s ease;
    }}
    .recipe-card:active {{ transform: scale(0.99); border-color: var(--primary); }}
    .card-badges {{
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
      margin-bottom: 8px;
    }}
    .badge {{
      font-size: 11px;
      font-weight: 600;
      padding: 3px 8px;
      border-radius: 9999px;
      background: var(--primary-light);
      color: var(--primary);
    }}
    .badge-rettype {{ background: #f1f5f9; color: #334155; }}
    .badge-saeson {{ background: #fef3c7; color: #92400e; }}
    .badge-egenskab {{ background: #ede9fe; color: #6d28d9; }}
    .badge-new {{ background: #e0f2fe; color: #0284c7; }}
    .badge-proven {{ background: #dcfce7; color: #166534; }}
    @media (prefers-color-scheme: dark) {{
      .badge-rettype {{ background: #334155; color: #e2e8f0; }}
      .badge-saeson {{ background: #451a03; color: #fcd34d; }}
      .badge-egenskab {{ background: #2e1065; color: #c4b5fd; }}
      .badge-new {{ background: #082f49; color: #38bdf8; }}
      .badge-proven {{ background: #052e16; color: #4ade80; }}
    }}
    .card-title {{
      font-size: 17px;
      font-weight: 700;
      margin-bottom: 5px;
      line-height: 1.3;
    }}
    .card-tags {{
      font-size: 12px;
      color: var(--text-muted);
      margin-bottom: 8px;
    }}
    .card-footer {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 13px;
      color: var(--text-muted);
      border-top: 1px solid var(--border);
      padding-top: 9px;
    }}
    .card-stars {{ color: var(--star); font-weight: 700; letter-spacing: 1px; }}
    .empty-state {{
      text-align: center;
      padding: 40px 20px;
      color: var(--text-muted);
      font-size: 15px;
      display: none;
    }}
  </style>
</head>
<body>
  <div class="container">
    <header>
      <h1>📖 Familiens Kogebog</h1>
      <div class="subtitle">{total} opskrifter • {skal_proeves} til afprøvning • {favoritter} favoritter</div>
    </header>

    <div class="search-box">
      <input type="text" id="searchInput" placeholder="Søg i opskrifter, råvarer, #tags...">
    </div>

    <div class="filters-panel">
      <div class="filter-row">
        <div class="filter-label">Hurtigvalg</div>
        <div class="filter-pills">
          {"".join(quick_pills)}
        </div>
      </div>
      <div class="filter-row">
        <div class="filter-label">Hovedråvare</div>
        <div class="filter-pills">
          {"".join(protein_pills)}
        </div>
      </div>
      <div class="filter-row">
        <div class="filter-label">Rettype</div>
        <div class="filter-pills">
          {"".join(rettype_pills)}
        </div>
      </div>
      <div class="filter-row">
        <div class="filter-label">Årstid</div>
        <div class="filter-pills">
          {"".join(saeson_pills)}
        </div>
      </div>
    </div>

    <div class="results-bar">
      <span id="resultsCount">Viser {total} af {total} opskrifter</span>
      <button id="resetBtn" class="reset-btn">✕ Nulstil filtre</button>
    </div>

    <div class="grid" id="recipeGrid">
{"\n".join(cards_html)}
    </div>

    <div class="empty-state" id="emptyState">
      Ingen opskrifter matchede den kombination af filtre.
    </div>
  </div>

  <script>
    const searchInput = document.getElementById('searchInput');
    const pills = document.querySelectorAll('.pill');
    const cards = document.querySelectorAll('.recipe-card');
    const emptyState = document.getElementById('emptyState');
    const resultsCount = document.getElementById('resultsCount');
    const resetBtn = document.getElementById('resetBtn');
    const totalCount = cards.length;

    const state = {{
      quick: 'all',
      protein: 'all',
      rettype: 'all',
      saeson: 'all',
    }};

    function filterRecipes() {{
      const query = searchInput.value.toLowerCase().trim();
      let visibleCount = 0;

      cards.forEach(card => {{
        const p = card.getAttribute('data-protein') || '';
        const rt = card.getAttribute('data-rettype') || '';
        const saesoner = (card.getAttribute('data-saeson') || '').split('|');
        const eg = (card.getAttribute('data-egenskab') || '').split('|');
        const status = card.getAttribute('data-status') || '';
        const fav = card.getAttribute('data-fav') === '1';
        const search = card.getAttribute('data-search') || '';

        let matchQuick = true;
        if (state.quick === 'new') matchQuick = (status === 'skal_proeves');
        else if (state.quick === 'fav') matchQuick = fav;
        else if (state.quick.startsWith('eg:')) matchQuick = eg.includes(state.quick.slice(3));

        const matchProtein = (state.protein === 'all' || p === state.protein);
        const matchRettype = (state.rettype === 'all' || rt === state.rettype);
        const matchSaeson = (state.saeson === 'all' || saesoner.includes(state.saeson));
        const matchQuery = !query || search.includes(query);

        if (matchQuick && matchProtein && matchRettype && matchSaeson && matchQuery) {{
          card.style.display = 'block';
          visibleCount++;
        }} else {{
          card.style.display = 'none';
        }}
      }});

      resultsCount.textContent = `Viser ${{visibleCount}} af ${{totalCount}} opskrifter`;
      emptyState.style.display = visibleCount === 0 ? 'block' : 'none';

      const isFiltered = query !== '' || Object.values(state).some(v => v !== 'all');
      resetBtn.style.display = isFiltered ? 'inline-block' : 'none';
    }}

    searchInput.addEventListener('input', filterRecipes);

    pills.forEach(pill => {{
      pill.addEventListener('click', () => {{
        const group = pill.getAttribute('data-group');
        const val = pill.getAttribute('data-val');
        document.querySelectorAll(`.pill[data-group="${{group}}"]`).forEach(p => p.classList.remove('active'));
        pill.classList.add('active');
        state[group] = val;
        filterRecipes();
      }});
    }});

    resetBtn.addEventListener('click', () => {{
      searchInput.value = '';
      Object.keys(state).forEach(k => state[k] = 'all');
      pills.forEach(p => p.classList.toggle('active', p.getAttribute('data-val') === 'all'));
      filterRecipes();
    }});
  </script>
</body>
</html>
"""


def _write_cookbook_html_sync(www_dir: str, recipes: list[dict[str, Any]]) -> None:
    """Synchronous file writing for HTML files + cleanup of stale recipe pages."""
    opskrifter_dir = os.path.join(www_dir, "opskrifter")
    os.makedirs(opskrifter_dir, exist_ok=True)

    active_files = {"index.html"}
    for r in recipes:
        enrich_recipe_facets(r)
        r_id = r["id"]
        fname = f"{r_id}.html"
        active_files.add(fname)
        file_path = os.path.join(opskrifter_dir, fname)
        html_content = _generate_recipe_html(r)
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(html_content)

    index_path = os.path.join(opskrifter_dir, "index.html")
    index_html = _generate_index_html(recipes)
    with open(index_path, "w", encoding="utf-8") as f:
        f.write(index_html)

    # Remove stale orphan HTML files (e.g. old non-ASCII slugs or deleted recipes)
    for existing in os.listdir(opskrifter_dir):
        if existing.endswith(".html") and existing not in active_files:
            try:
                os.remove(os.path.join(opskrifter_dir, existing))
                _LOGGER.info("Fjernede forældet kogebogsfil: %s", existing)
            except OSError as err:
                _LOGGER.debug("Kunne ikke fjerne gammel HTML-fil %s: %s", existing, err)

    _LOGGER.info(
        "Kogebog HTML opdateret i %s: %d opskrifter + index.html genereret",
        opskrifter_dir,
        len(recipes),
    )


async def async_build_cookbook_html(hass: HomeAssistant) -> None:
    """Build or rebuild all HTML files in www/opskrifter/."""
    try:
        data = await async_get_cookbook(hass)
        opskrifter = data.get("opskrifter", [])
        www_dir = hass.config.path("www")
        await hass.async_add_executor_job(_write_cookbook_html_sync, www_dir, opskrifter)
    except Exception as err:
        _LOGGER.warning("Kunne ikke generere kogebog HTML filer: %s", err)


async def async_save_cookbook(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Save cookbook to disk and rebuild HTML pages."""
    store = _get_store(hass)
    data["sidst_opdateret"] = dt_util.now().isoformat()
    await store.async_save(data)
    await async_build_cookbook_html(hass)


async def async_add_or_update_recipe(
    hass: HomeAssistant, recipe: dict[str, Any]
) -> dict[str, Any]:
    """Add new recipe or update existing one in cookbook with structured facets."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])

    now = dt_util.now()
    titel = str(recipe.get("titel") or recipe.get("ret") or "").strip()
    if not titel:
        raise ValueError("Opskriften skal have en titel")

    recipe_id = _slugify(recipe.get("id") or titel)

    # Check for existing (match by clean slug, old id, or case-insensitive title)
    existing_idx = -1
    for idx, item in enumerate(opskrifter):
        if (
            item.get("id") == recipe_id
            or _slugify(item.get("titel", "")) == recipe_id
            or item.get("titel", "").lower() == titel.lower()
        ):
            existing_idx = idx
            break

    existing = opskrifter[existing_idx] if existing_idx >= 0 else {}

    # Clean rating (preserve existing if not passed on update)
    rating = recipe.get("rating", existing.get("rating"))
    if rating is not None:
        try:
            rating = max(1, min(5, int(rating)))
        except (ValueError, TypeError):
            rating = None

    status = recipe.get(
        "status",
        existing.get("status") or ("skal_proeves" if rating is None else "afproevet"),
    )

    merged_recipe: dict[str, Any] = {
        "id": recipe_id,
        "titel": titel,
        "kategori": recipe.get("kategori") or existing.get("kategori") or "",
        "protein": recipe.get("protein") or existing.get("protein"),
        "rettype": recipe.get("rettype") or existing.get("rettype"),
        "saeson": recipe.get("saeson") if recipe.get("saeson") else existing.get("saeson"),
        "egenskaber": recipe.get("egenskaber") if recipe.get("egenskaber") else existing.get("egenskaber"),
        "tags": recipe.get("tags") if recipe.get("tags") else existing.get("tags"),
        "kok": recipe.get("kok") or existing.get("kok") or "Jacob",
        "personer": recipe.get("personer", existing.get("personer", 5)),
        "tid_minutter": recipe.get("tid_minutter", existing.get("tid_minutter", 35)),
        "kilde": recipe.get("kilde", existing.get("kilde", "Sociale medier")),
        "kilde_url": recipe.get("kilde_url", existing.get("kilde_url", "")),
        "status": status,
        "rating": rating,
        "noter": recipe.get("noter", existing.get("noter", "")),
        "ingredienser": recipe.get("ingredienser") if recipe.get("ingredienser") is not None else existing.get("ingredienser", []),
        "find_frem": recipe.get("find_frem") if recipe.get("find_frem") is not None else existing.get("find_frem", []),
        "guide": recipe.get("guide") if recipe.get("guide") is not None else existing.get("guide", []),
        "oprettet_dato": existing.get("oprettet_dato") or recipe.get("oprettet_dato", now.strftime("%Y-%m-%d")),
        "sidst_aendret": now.isoformat(),
        "url": f"{BASE_URL}/{recipe_id}.html",
    }

    enrich_recipe_facets(merged_recipe)

    if existing_idx >= 0:
        opskrifter[existing_idx] = merged_recipe
        _LOGGER.info("Opdaterede opskrift '%s' i kogebogen", titel)
    else:
        opskrifter.append(merged_recipe)
        _LOGGER.info("Tilføjede ny opskrift '%s' til kogebogen", titel)

    data["opskrifter"] = opskrifter
    await async_save_cookbook(hass, data)
    return merged_recipe


async def async_rate_recipe(
    hass: HomeAssistant, identifier: str, rating: int, noter: str = ""
) -> dict[str, Any] | None:
    """Rate an existing recipe and optionally add notes."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])

    clean_id = identifier.lower().strip()
    clean_slug = _slugify(identifier)
    target_recipe: dict[str, Any] | None = None

    for item in opskrifter:
        if (
            item.get("id", "").lower() in (clean_id, clean_slug)
            or item.get("titel", "").lower() == clean_id
            or clean_id in item.get("titel", "").lower()
        ):
            target_recipe = item
            break

    if not target_recipe:
        _LOGGER.warning("Kunne ikke finde opskrift '%s' til bedømmelse", identifier)
        return None

    try:
        r_val = max(1, min(5, int(rating)))
    except (ValueError, TypeError):
        r_val = 5

    target_recipe["rating"] = r_val
    target_recipe["status"] = "afproevet"
    if r_val >= 5:
        eg = list(target_recipe.get("egenskaber") or [])
        if "Børnefavorit" not in eg:
            eg.append("Børnefavorit")
            target_recipe["egenskaber"] = eg

    if noter:
        existing_notes = target_recipe.get("noter", "")
        if existing_notes:
            target_recipe["noter"] = f"{existing_notes} | {noter}"
        else:
            target_recipe["noter"] = noter

    target_recipe["sidst_aendret"] = dt_util.now().isoformat()
    enrich_recipe_facets(target_recipe)
    await async_save_cookbook(hass, data)
    _LOGGER.info(
        "Gav opskrift '%s' %d stjerner: %s", target_recipe["titel"], r_val, noter
    )
    return target_recipe


async def async_delete_recipe(hass: HomeAssistant, identifier: str) -> bool:
    """Delete a recipe from the cookbook."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])
    clean_id = identifier.lower().strip()
    clean_slug = _slugify(identifier)

    initial_len = len(opskrifter)
    opskrifter = [
        item
        for item in opskrifter
        if item.get("id", "").lower() not in (clean_id, clean_slug)
        and item.get("titel", "").lower() != clean_id
    ]

    if len(opskrifter) < initial_len:
        data["opskrifter"] = opskrifter
        await async_save_cookbook(hass, data)
        _LOGGER.info("Slettede opskrift '%s' fra kogebogen", identifier)
        return True

    return False
