"""The Madplan integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall

from .briefing import invalidate_briefing_cache
from .buffer import get_buffer_manager
from .const import DOMAIN
from .coordinator import MadplanCoordinator
from .cookbook import (
    async_add_or_update_recipe,
    async_build_cookbook_html,
    async_delete_recipe,
    async_rate_recipe,
)
from .freezer import get_freezer_manager
from .mcp import async_register_madplan_mcp, async_unregister_madplan_mcp
from .recipes import async_save_recipes

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.BUTTON, Platform.CALENDAR, Platform.SELECT]


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Madplan from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    await get_buffer_manager(hass).async_load()
    await get_freezer_manager(hass).async_load()

    config_data = {**entry.data, **entry.options}
    coordinator = MadplanCoordinator(hass, config_data)

    # Initial data fetch
    await coordinator.async_config_entry_first_refresh()

    hass.data[DOMAIN][entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Lyt efter opdateringer i options (når brugeren gemmer i UI)
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))

    # Registrer generel service til manuel opdatering
    async def handle_update(_: ServiceCall) -> None:
        """Handle manual update service call."""
        _LOGGER.info("Madplan service 'update' kaldt")
        await coordinator.async_request_refresh()

    if not hass.services.has_service(DOMAIN, "update"):
        hass.services.async_register(DOMAIN, "update", handle_update)

    # Registrer service til at gemme ugens opskrifter persistent
    async def handle_gem_opskrifter(call: ServiceCall) -> None:
        """Handle service call to save weekly recipes."""
        opskrifter = call.data.get("opskrifter", [])
        uge = call.data.get("uge")
        aar = call.data.get("aar")
        if isinstance(opskrifter, str):
            import json
            try:
                opskrifter = json.loads(opskrifter)
            except Exception:
                opskrifter = []
        _LOGGER.info("Gemmer %d opskrifter via madplan.gem_opskrifter service", len(opskrifter))
        await async_save_recipes(hass, opskrifter, uge=uge, aar=aar)
        invalidate_briefing_cache()
        await coordinator.async_request_refresh()

    if not hass.services.has_service(DOMAIN, "gem_opskrifter"):
        hass.services.async_register(DOMAIN, "gem_opskrifter", handle_gem_opskrifter)

    # Registrer service til at tilføje/opdatere opskrift i kogebogen
    async def handle_gem_i_kogebog(call: ServiceCall) -> dict[str, Any]:
        """Handle service call to save recipe in cookbook."""
        recipe_data = dict(call.data)
        if "opskrift" in call.data and isinstance(call.data["opskrift"], dict):
            recipe_data = call.data["opskrift"]
        _LOGGER.info("Gemmer opskrift i kogebog via service: %s", recipe_data.get("titel") or recipe_data.get("ret"))
        saved = await async_add_or_update_recipe(hass, recipe_data)
        invalidate_briefing_cache()
        await coordinator.async_request_refresh()
        return {
            "status": "success",
            "id": saved.get("id"),
            "titel": saved.get("titel"),
            "url": saved.get("url"),
            "message": f"'{saved.get('titel')}' er gemt i kogebogen! Se online: {saved.get('url')}",
        }

    for s_name in ["gem_i_kogebog", "gem_opskrift", "opdater_opskrift"]:
        if not hass.services.has_service(DOMAIN, s_name):
            hass.services.async_register(DOMAIN, s_name, handle_gem_i_kogebog)

    # Registrer service til at bedømme opskrift i kogebogen
    async def handle_rate_opskrift(call: ServiceCall) -> None:
        """Handle service call to rate a recipe."""
        identifier = call.data.get("id") or call.data.get("titel") or call.data.get("opskrift", "")
        rating = call.data.get("rating", 5)
        noter = call.data.get("noter") or call.data.get("bedommelse", "")
        _LOGGER.info("Bedømmer opskrift '%s' med %s stjerner", identifier, rating)
        await async_rate_recipe(hass, str(identifier), rating=rating, noter=str(noter))
        invalidate_briefing_cache()
        await coordinator.async_request_refresh()

    if not hass.services.has_service(DOMAIN, "rate_opskrift"):
        hass.services.async_register(DOMAIN, "rate_opskrift", handle_rate_opskrift)

    # Registrer service til at slette opskrift fra kogebogen
    async def handle_slet_fra_kogebog(call: ServiceCall) -> None:
        """Handle service call to delete a recipe from cookbook."""
        identifier = call.data.get("id") or call.data.get("titel") or ""
        _LOGGER.info("Sletter opskrift '%s' fra kogebog", identifier)
        await async_delete_recipe(hass, str(identifier))
        invalidate_briefing_cache()
        await coordinator.async_request_refresh()

    if not hass.services.has_service(DOMAIN, "slet_fra_kogebog"):
        hass.services.async_register(DOMAIN, "slet_fra_kogebog", handle_slet_fra_kogebog)

    # Byg og opdater HTML-opskriftssider i www/opskrifter/
    hass.async_create_task(async_build_cookbook_html(hass))

    # Registrer Madplan LLM API og MCP integration
    try:
        async_register_madplan_mcp(hass, entry)
    except Exception as err:
        _LOGGER.warning("Kunne ikke registrere Madplan MCP: %s", err)

    return True


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload config entry when options change."""
    coordinator: MadplanCoordinator = hass.data[DOMAIN][entry.entry_id]
    new_config = {**entry.data, **entry.options}
    coordinator.update_config(new_config)
    await coordinator.async_request_refresh()


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    async_unregister_madplan_mcp(hass)
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unload_ok:
        coordinator: MadplanCoordinator = hass.data[DOMAIN].pop(entry.entry_id)
        coordinator.async_unload()

    if not hass.data[DOMAIN]:
        for s in [
            "update",
            "gem_opskrifter",
            "gem_i_kogebog",
            "gem_opskrift",
            "opdater_opskrift",
            "rate_opskrift",
            "slet_fra_kogebog",
        ]:
            if hass.services.has_service(DOMAIN, s):
                hass.services.async_remove(DOMAIN, s)

    return unload_ok
