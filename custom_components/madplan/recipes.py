"""Persistent recipe storage and retrieval for Madplan."""

from __future__ import annotations

import datetime
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
import homeassistant.util.dt as dt_util

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "madplan_recipes"
STORAGE_VERSION = 1

DANISH_WEEKDAYS = [
    "Mandag",
    "Tirsdag",
    "Onsdag",
    "Torsdag",
    "Fredag",
    "Lørdag",
    "Søndag",
]


def _get_store(hass: HomeAssistant) -> Store:
    """Return the storage instance."""
    return Store(hass, STORAGE_VERSION, STORAGE_KEY)


async def async_get_stored_recipes(hass: HomeAssistant) -> dict[str, Any]:
    """Load stored recipes from disk."""
    store = _get_store(hass)
    data = await store.async_load()
    if not isinstance(data, dict):
        return {"current_week": {}, "history": {}}
    return data


async def async_save_recipes(
    hass: HomeAssistant,
    opskrifter: list[dict[str, Any]],
    uge: int | None = None,
    aar: int | None = None,
) -> dict[str, Any]:
    """Save weekly recipes persistently."""
    store = _get_store(hass)
    existing = await async_get_stored_recipes(hass)

    now = dt_util.now()
    cur_year, cur_week, _ = now.isocalendar()
    target_week = int(uge) if uge is not None else cur_week
    target_year = int(aar) if aar is not None else cur_year

    week_key = f"{target_year}-W{target_week:02d}"

    cleaned_opskrifter = []
    for item in opskrifter:
        if not isinstance(item, dict):
            continue
        cleaned = {
            "dag": item.get("dag", "").capitalize(),
            "dato": item.get("dato", ""),
            "ret": item.get("ret", "").strip(),
            "kok": item.get("kok", "Far / Mor"),
            "personer": item.get("personer", 5),
            "ingredienser": item.get("ingredienser", []),
            "find_frem": item.get("find_frem", []),
            "guide": item.get("guide", []),
            "note": item.get("note", ""),
            "reminder": item.get("reminder", ""),
        }
        cleaned_opskrifter.append(cleaned)

    week_payload = {
        "uge": target_week,
        "aar": target_year,
        "sidst_opdateret": now.isoformat(),
        "opskrifter": cleaned_opskrifter,
    }

    # Opdater current_week hvis det er den aktuelle eller kommende uge
    existing["current_week"] = week_payload
    existing.setdefault("history", {})[week_key] = week_payload

    await store.async_save(existing)
    _LOGGER.info(
        "Gemte %d opskrifter for uge %d i persistent lagring",
        len(cleaned_opskrifter),
        target_week,
    )
    return week_payload


def get_todays_recipe_from_data(
    recipes_data: dict[str, Any],
    today_dt: datetime.datetime | None = None,
    dish_name_hint: str | None = None,
) -> dict[str, Any] | None:
    """Find today's recipe based on weekday, date, or dish name match."""
    if not recipes_data:
        return None

    cur_week_data = recipes_data.get("current_week", {})
    opskrifter = cur_week_data.get("opskrifter", [])
    if not opskrifter:
        return None

    if today_dt is None:
        today_dt = dt_util.now()

    today_weekday = DANISH_WEEKDAYS[today_dt.weekday()].lower()
    today_date_str = today_dt.strftime("%Y-%m-%d")
    today_date_short = today_dt.strftime("%d/%m")

    # 1. Prioritet: Match på eksakt dato
    for op in opskrifter:
        d = str(op.get("dato", "")).strip()
        if d and (d == today_date_str or d == today_date_short):
            return op

    # 2. Prioritet: Match på ugedag
    for op in opskrifter:
        d_name = str(op.get("dag", "")).strip().lower()
        if d_name == today_weekday:
            return op

    # 3. Prioritet: Match på rettens navn hvis angivet
    if dish_name_hint:
        hint_clean = dish_name_hint.lower()
        for op in opskrifter:
            r_name = str(op.get("ret", "")).strip().lower()
            if r_name and (r_name in hint_clean or hint_clean in r_name):
                return op

    return None
