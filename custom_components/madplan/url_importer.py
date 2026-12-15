"""Recipe URL extractor for Facebook Reels, social links, JSON-LD Recipe pages, and plain web pages."""

from __future__ import annotations

import html
import json
import logging
import re
from typing import Any

import aiohttp

from .const import DEFAULT_AI_ENTITY
from .cookbook import (
    EGENSKAB_OPTIONS,
    PROTEIN_OPTIONS,
    RETTYPE_OPTIONS,
    SAESON_OPTIONS,
    async_add_or_update_recipe,
)

_LOGGER = logging.getLogger(__name__)

_DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "da-DK,da;q=0.9,en-US;q=0.8,en;q=0.7",
}

_RE_META = re.compile(
    r"""<meta\b[^>]*?(?:property|name)\s*=\s*["']([^"']+)["'][^>]*?content\s*=\s*["']([^"']*)["'][^>]*?>"""
    r"""|<meta\b[^>]*?content\s*=\s*["']([^"']*)["'][^>]*?(?:property|name)\s*=\s*["']([^"']+)["'][^>]*?>""",
    re.IGNORECASE | re.DOTALL,
)
_RE_OEMBED_LINK = re.compile(
    r"""<link\b[^>]*?type\s*=\s*["']application/json\+oembed["'][^>]*?title\s*=\s*["']([^"']*)["'][^>]*?>"""
    r"""|<link\b[^>]*?title\s*=\s*["']([^"']*)["'][^>]*?type\s*=\s*["']application/json\+oembed["'][^>]*?>""",
    re.IGNORECASE | re.DOTALL,
)
_RE_JSON_LD = re.compile(
    r"""<script\b[^>]*?type\s*=\s*["']application/ld\+json["'][^>]*?>(.*?)</script>""",
    re.IGNORECASE | re.DOTALL,
)
_RE_TITLE = re.compile(r"<title\b[^>]*>(.*?)</title>", re.IGNORECASE | re.DOTALL)


def _unescape(text: str | None) -> str:
    if not text:
        return ""
    return html.unescape(text).strip()


def _find_recipe_in_json_ld(data: Any) -> dict[str, Any] | None:
    if isinstance(data, list):
        for item in data:
            found = _find_recipe_in_json_ld(item)
            if found:
                return found
        return None
    if isinstance(data, dict):
        t = data.get("@type")
        if (isinstance(t, str) and t.lower() == "recipe") or (
            isinstance(t, list) and any(str(x).lower() == "recipe" for x in t)
        ):
            return data
        if "@graph" in data:
            return _find_recipe_in_json_ld(data["@graph"])
    return None


def _format_json_ld_recipe(rec: dict[str, Any]) -> str:
    parts: list[str] = []
    if rec.get("name"):
        parts.append(str(rec["name"]))
    if rec.get("description"):
        parts.append(str(rec["description"]))
    if rec.get("recipeYield"):
        parts.append(f"Portioner: {rec['recipeYield']}")
    if rec.get("totalTime"):
        parts.append(f"Tid: {rec['totalTime']}")
    ings = rec.get("recipeIngredient") or []
    if isinstance(ings, list) and ings:
        parts.append("Ingredienser:\n" + "\n".join(f"- {i}" for i in ings))
    inst = rec.get("recipeInstructions") or []
    if isinstance(inst, list) and inst:
        steps: list[str] = []
        for idx, st in enumerate(inst, 1):
            if isinstance(st, dict):
                txt = st.get("text") or st.get("name") or ""
            else:
                txt = str(st)
            if txt:
                steps.append(f"{idx}. {txt}")
        if steps:
            parts.append("Fremgangsmåde:\n" + "\n".join(steps))
    elif isinstance(inst, str) and inst:
        parts.append("Fremgangsmåde:\n" + inst)
    return "\n\n".join(parts).strip()


def extract_recipe_text_from_html(raw_html: str, source_url: str = "") -> dict[str, Any]:
    """Extract recipe text from HTML via JSON-LD, oEmbed link title, OpenGraph, or body text."""
    # 1. JSON-LD Recipe schema (best for recipe blogs/sites)
    for m in _RE_JSON_LD.finditer(raw_html):
        try:
            parsed = json.loads(m.group(1).strip())
        except Exception:
            continue
        rec = _find_recipe_in_json_ld(parsed)
        if rec:
            text = _format_json_ld_recipe(rec)
            return {
                "source_type": "json_ld",
                "title": str(rec.get("name") or "").strip(),
                "extracted_text": text,
                "canonical_url": source_url,
            }

    # 2. Collect meta tags + oEmbed link title (Facebook Reels put full caption here!)
    meta: dict[str, str] = {}
    for m in _RE_META.finditer(raw_html):
        key = (m.group(1) or m.group(4) or "").strip().lower()
        val = _unescape(m.group(2) if m.group(1) else m.group(3))
        if key and val and key not in meta:
            meta[key] = val

    oembed_title = ""
    om = _RE_OEMBED_LINK.search(raw_html)
    if om:
        oembed_title = _unescape(om.group(1) or om.group(2))

    og_title = meta.get("og:title", "")
    og_desc = meta.get("og:description", "") or meta.get("description", "")
    canonical = meta.get("og:url", "") or source_url

    # Pick the richest text candidate (Facebook's oEmbed title or og:title often holds the full recipe)
    candidates = [c for c in (oembed_title, og_title, og_desc) if c]
    best_text = max(candidates, key=len) if candidates else ""

    # Clean leading Facebook view/reaction prefix like "53K views · 136 reactions | "
    best_text = re.sub(r"^\s*[\d.,]+[KMB]?\s+views\s*[·|]\s*[^|]+\|\s*", "", best_text, flags=re.IGNORECASE)

    if len(best_text) >= 80:
        first_line = next((ln.strip() for ln in best_text.splitlines() if ln.strip()), "")
        return {
            "source_type": "social_meta",
            "title": first_line[:120],
            "extracted_text": best_text,
            "canonical_url": canonical,
        }

    # 3. Fallback: strip tags from HTML body
    body = re.sub(r"<(script|style|noscript)[^>]*>.*?</\1>", " ", raw_html, flags=re.IGNORECASE | re.DOTALL)
    body = re.sub(r"<[^>]+>", "\n", body)
    lines = [re.sub(r"\s+", " ", ln).strip() for ln in html.unescape(body).splitlines()]
    clean_lines = [ln for ln in lines if len(ln) > 2]
    page_title = ""
    tm = _RE_TITLE.search(raw_html)
    if tm:
        page_title = _unescape(tm.group(1))

    fallback_text = "\n".join(clean_lines[:200])[:12000]
    if best_text and best_text not in fallback_text:
        fallback_text = f"{best_text}\n\n{fallback_text}".strip()

    return {
        "source_type": "html_text",
        "title": page_title or og_title,
        "extracted_text": fallback_text,
        "canonical_url": canonical,
    }


async def async_fetch_url_recipe_text(url: str, timeout_seconds: int = 20) -> dict[str, Any]:
    """Fetch a URL asynchronously and extract recipe text."""
    clean_url = str(url or "").strip()
    if not clean_url.startswith(("http://", "https://")):
        raise ValueError("URL skal starte med http:// eller https://")

    timeout = aiohttp.ClientTimeout(total=timeout_seconds)
    async with aiohttp.ClientSession(timeout=timeout, headers=_DEFAULT_HEADERS) as session:
        async with session.get(clean_url, allow_redirects=True) as resp:
            if resp.status >= 400:
                raise RuntimeError(f"HTTP {resp.status} ved hentning af {clean_url}")
            raw_html = await resp.text(errors="replace")
            final_url = str(resp.url)

    extracted = extract_recipe_text_from_html(raw_html, source_url=final_url)
    extracted["fetched_url"] = final_url
    return extracted


_RE_URL = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_SOCIAL_HOSTS = (
    "facebook.com",
    "fb.com",
    "fb.watch",
    "fbcdn.net",
    "instagram.com",
    "tiktok.com",
    "youtube.com",
    "youtu.be",
)


def find_external_recipe_urls(text: str) -> list[str]:
    """Extract non-social external URLs mentioned inside a post/caption."""
    found: list[str] = []
    for m in _RE_URL.finditer(text or ""):
        u = m.group(0).rstrip(".,;:!?")
        lower = u.lower()
        if any(host in lower for host in _SOCIAL_HOSTS):
            continue
        if u not in found:
            found.append(u)
    return found


def _looks_complete(text: str) -> bool:
    has_ingredients_hint = any(
        k in text.lower()
        for k in ("ingredienser", "ingredients", "tbsp", "tsp", "cups", "gram", " g ", " ml ", " spsk", " tsk")
    )
    return bool(len(text) >= 180 and has_ingredients_hint)


async def async_import_recipe_from_url(
    hass: Any,
    url: str,
    auto_save: bool = False,
    ai_entity: str = DEFAULT_AI_ENTITY,
) -> dict[str, Any]:
    """Extract recipe text from URL; follows external recipe links in captions if incomplete."""
    extracted = await async_fetch_url_recipe_text(url)
    text = extracted.get("extracted_text", "")
    referred_from: str | None = None

    if not _looks_complete(text):
        for ext_url in find_external_recipe_urls(text)[:2]:
            try:
                ext_extracted = await async_fetch_url_recipe_text(ext_url)
                ext_text = ext_extracted.get("extracted_text", "")
                if _looks_complete(ext_text) or len(ext_text) > len(text):
                    referred_from = extracted.get("canonical_url") or url
                    extracted = ext_extracted
                    text = ext_text
                    break
            except Exception as err:
                _LOGGER.debug("Kunne ikke følge eksternt opskriftslink %s: %s", ext_url, err)

    result: dict[str, Any] = {
        "status": "success",
        "source_type": extracted.get("source_type"),
        "title": extracted.get("title"),
        "canonical_url": extracted.get("canonical_url"),
        "extracted_text": text,
        "looks_complete": _looks_complete(text),
    }
    if referred_from:
        result["referred_from"] = referred_from

    if not result["looks_complete"]:
        result["note"] = (
            "Teksten ser kort eller afkortet ud (Facebook-kommentarer kræver login og kan ikke læses automatisk). "
            "Hvis opskriften ligger i kommentarsporet eller kun vises i videoen, så kopiér kommentaren eller linket derfra."
        )

    if auto_save and text:
        prompt = (
            "Udtræk og oversæt denne opskrift til dansk med danske måleenheder (g, kg, ml, dl, spsk, tsk, stk, °C). "
            "Returner et komplet dansk opskriftsobjekt til familiens kogebog.\n\n"
            f"Kilde-URL: {extracted.get('canonical_url')}\n"
            f"Rå tekst:\n{text[:10000]}"
        )
        structure = {
            "titel": {"description": "Dansk titel på retten", "selector": {"text": None}},
            "protein": {"description": f"Vælg én af: {', '.join(PROTEIN_OPTIONS)}", "selector": {"text": None}},
            "rettype": {"description": f"Vælg én af: {', '.join(RETTYPE_OPTIONS)}", "selector": {"text": None}},
            "saeson": {"description": f"Kommasepareret fra: {', '.join(SAESON_OPTIONS)}", "selector": {"text": None}},
            "egenskaber": {"description": f"Kommasepareret fra: {', '.join(EGENSKAB_OPTIONS)}", "selector": {"text": None}},
            "tags": {"description": "Kommaseparerede søgetags på dansk", "selector": {"text": None}},
            "portioner": {"description": "Antal portioner (heltal)", "selector": {"number": {"min": 1, "max": 20}}},
            "tid_minutter": {"description": "Samlet tilberedningstid i minutter", "selector": {"number": {"min": 1, "max": 600}}},
            "ingredienser": {"description": "Én ingrediens pr. linje med danske mål", "selector": {"text": {"multiline": True}}},
            "fremgangsmaade": {"description": "Trin-for-trin fremgangsmåde på dansk, ét trin pr. linje", "selector": {"text": {"multiline": True}}},
        }
        ai_res = await hass.services.async_call(
            "ai_task",
            "generate_data",
            {
                "entity_id": ai_entity,
                "task_name": "Udtræk opskrift fra URL",
                "instructions": prompt,
                "structure": structure,
            },
            blocking=True,
            return_response=True,
        )
        data = ai_res.get("data") if isinstance(ai_res, dict) else {}
        if isinstance(data, dict) and data.get("titel"):
            recipe_payload = {
                "titel": data["titel"],
                "protein": data.get("protein"),
                "rettype": data.get("rettype"),
                "saeson": [s.strip() for s in str(data.get("saeson") or "Helårs").split(",") if s.strip()],
                "egenskaber": [e.strip() for e in str(data.get("egenskaber") or "").split(",") if e.strip()],
                "tags": [t.strip() for t in str(data.get("tags") or "").split(",") if t.strip()],
                "portioner": int(data.get("portioner") or 4),
                "tid_minutter": int(data.get("tid_minutter") or 30),
                "kilde": extracted.get("canonical_url") or url,
                "status": "Ny – til afprøvning",
                "ingredienser": [ln.strip("- •").strip() for ln in str(data.get("ingredienser") or "").splitlines() if ln.strip()],
                "fremgangsmaade": [ln.strip() for ln in str(data.get("fremgangsmaade") or "").splitlines() if ln.strip()],
            }
            saved = await async_add_or_update_recipe(hass, recipe_payload)
            result["saved_recipe"] = {
                "id": saved.get("id"),
                "titel": saved.get("titel"),
                "url": saved.get("url"),
            }

    return result
