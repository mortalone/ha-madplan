"""Select entity for Madplan freezer capacity."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .briefing import invalidate_briefing_cache
from .const import DOMAIN
from .freezer import FREEZER_CAPACITIES, get_freezer_manager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Madplan select entities."""
    async_add_entities([MadplanFreezerCapacitySelect(hass, entry)])


class MadplanFreezerCapacitySelect(SelectEntity):
    """Persistent user setting for freezer capacity (available / limited / full)."""

    _attr_has_entity_name = True
    _attr_name = "Frysekapacitet"
    _attr_icon = "mdi:fridge-industrial"
    _attr_entity_category = EntityCategory.CONFIG
    _attr_options = list(FREEZER_CAPACITIES)

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry) -> None:
        self._hass = hass
        self._attr_unique_id = f"{entry.entry_id}_frysekapacitet"

    @property
    def current_option(self) -> str:
        return get_freezer_manager(self._hass).capacity

    async def async_select_option(self, option: str) -> None:
        await get_freezer_manager(self._hass).async_set_capacity(option)
        invalidate_briefing_cache()
        self.async_write_ha_state()
