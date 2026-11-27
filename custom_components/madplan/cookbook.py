"""Persistent cookbook and recipe library for Madplan."""

from __future__ import annotations

import datetime
import logging
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
import homeassistant.util.dt as dt_util

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "madplan_cookbook"
STORAGE_VERSION = 1


def _get_store(hass: HomeAssistant) -> Store:
    """Return storage instance."""
    return Store(hass, STORAGE_VERSION, STORAGE_KEY)


def _slugify(text: str) -> str:
    """Convert title to slug id."""
    clean = re.sub(r"[^\w\s-]", "", text.lower()).strip()
    return re.sub(r"[-\s]+", "-", clean)


async def async_get_cookbook(hass: HomeAssistant) -> dict[str, Any]:
    """Load cookbook from disk."""
    store = _get_store(hass)
    data = await store.async_load()
    if not isinstance(data, dict):
        return {"opskrifter": [], "sidst_opdateret": None}
    if "opskrifter" not in data or not isinstance(data["opskrifter"], list):
        data["opskrifter"] = []
    return data


async def async_save_cookbook(hass: HomeAssistant, data: dict[str, Any]) -> None:
    """Save cookbook to disk."""
    store = _get_store(hass)
    data["sidst_opdateret"] = dt_util.now().isoformat()
    await store.async_save(data)


async def async_add_or_update_recipe(
    hass: HomeAssistant, recipe: dict[str, Any]
) -> dict[str, Any]:
    """Add new recipe or update existing one in cookbook."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])

    now = dt_util.now()
    titel = str(recipe.get("titel") or recipe.get("ret") or "").strip()
    if not titel:
        raise ValueError("Opskriften skal have en titel")

    recipe_id = recipe.get("id") or _slugify(titel)

    # Check for existing
    existing_idx = -1
    for idx, item in enumerate(opskrifter):
        if item.get("id") == recipe_id or item.get("titel", "").lower() == titel.lower():
            existing_idx = idx
            break

    # Clean rating
    rating = recipe.get("rating")
    if rating is not None:
        try:
            rating = max(1, min(5, int(rating)))
        except (ValueError, TypeError):
            rating = None

    status = recipe.get("status", "skal_proeves" if rating is None else "afproevet")

    cleaned_recipe = {
        "id": recipe_id,
        "titel": titel,
        "kategori": recipe.get("kategori", "Hverdagsmad"),
        "kok": recipe.get("kok", "Jacob"),
        "personer": recipe.get("personer", 5),
        "tid_minutter": recipe.get("tid_minutter", 35),
        "kilde": recipe.get("kilde", "Sociale medier"),
        "kilde_url": recipe.get("kilde_url", ""),
        "status": status,
        "rating": rating,
        "noter": recipe.get("noter", ""),
        "ingredienser": recipe.get("ingredienser", []),
        "find_frem": recipe.get("find_frem", []),
        "guide": recipe.get("guide", []),
        "oprettet_dato": recipe.get("oprettet_dato", now.strftime("%Y-%m-%d")),
        "sidst_aendret": now.isoformat(),
    }

    if existing_idx >= 0:
        # Preserve original creation date if already set
        cleaned_recipe["oprettet_dato"] = opskrifter[existing_idx].get(
            "oprettet_dato", cleaned_recipe["oprettet_dato"]
        )
        opskrifter[existing_idx] = cleaned_recipe
        _LOGGER.info("Opdaterede opskrift '%s' i kogebogen", titel)
    else:
        opskrifter.append(cleaned_recipe)
        _LOGGER.info("Tilføjede ny opskrift '%s' til kogebogen", titel)

    data["opskrifter"] = opskrifter
    await async_save_cookbook(hass, data)
    return cleaned_recipe


async def async_rate_recipe(
    hass: HomeAssistant, identifier: str, rating: int, noter: str = ""
) -> dict[str, Any] | None:
    """Rate an existing recipe and optionally add notes."""
    data = await async_get_cookbook(hass)
    opskrifter: list[dict[str, Any]] = data.get("opskrifter", [])

    clean_id = identifier.lower().strip()
    target_recipe: dict[str, Any] | None = None

    for item in opskrifter:
        if (
            item.get("id", "").lower() == clean_id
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
    if noter:
        existing_notes = target_recipe.get("noter", "")
        if existing_notes:
            target_recipe["noter"] = f"{existing_notes} | {noter}"
        else:
            target_recipe["noter"] = noter

    target_recipe["sidst_aendret"] = dt_util.now().isoformat()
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

    initial_len = len(opskrifter)
    opskrifter = [
        item
        for item in opskrifter
        if item.get("id", "").lower() != clean_id
        and item.get("titel", "").lower() != clean_id
    ]

    if len(opskrifter) < initial_len:
        data["opskrifter"] = opskrifter
        await async_save_cookbook(hass, data)
        _LOGGER.info("Slettede opskrift '%s' fra kogebogen", identifier)
        return True

    return False
