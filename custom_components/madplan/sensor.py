"""Sensor platform for Madplan."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .buffer import get_buffer_manager
from .const import DOMAIN, NAME
from .coordinator import MadplanCoordinator
from .freezer import get_freezer_manager


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Madplan sensor from config entry."""
    coordinator: MadplanCoordinator = hass.data[DOMAIN][entry.entry_id]
    async_add_entities([
        MadplanDishSensor(coordinator, entry),
        MadplanCookbookSensor(coordinator, entry),
        MadplanBufferSensor(hass, coordinator, entry),
        MadplanFreezerSensor(hass, coordinator, entry),
    ])


class MadplanDishSensor(CoordinatorEntity[MadplanCoordinator], SensorEntity):
    """Sensor showing today's dinner."""

    _attr_has_entity_name = True
    _attr_translation_key = "dagens_ret"
    _attr_icon = "mdi:food-fork-drink"

    def __init__(self, coordinator: MadplanCoordinator, entry: ConfigEntry) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_dagens_ret"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Familien Hansen",
            model="Google Docs AI Parser",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> str | None:
        """Return today's dinner."""
        if not self.coordinator.data:
            return None
        return self.coordinator.data.get("dagens_ret")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return additional state attributes."""
        if not self.coordinator.data:
            return {}
        return {
            "uge": self.coordinator.data.get("uge"),
            "ugedag": self.coordinator.data.get("ugedag"),
            "dato": self.coordinator.data.get("dato"),
            "dagens_kok": self.coordinator.data.get("dagens_kok"),
            "dagens_note": self.coordinator.data.get("dagens_note"),
            "dagens_reminder": self.coordinator.data.get("dagens_reminder"),
            "dagens_opskrift": self.coordinator.data.get("dagens_opskrift"),
            "ugens_opskrifter": self.coordinator.data.get("ugens_opskrifter", []),
            "ugens_madplan": self.coordinator.data.get("ugens_madplan"),
            "naeste_uges_madplan": self.coordinator.data.get("naeste_uges_madplan"),
            "naeste_uge_nummer": self.coordinator.data.get("naeste_uge_nummer"),
            "sidst_opdateret": self.coordinator.data.get("sidst_opdateret"),
            "google_doc_sidst_hentet": self.coordinator.data.get("google_doc_sidst_hentet"),
            "google_doc_aendret_sidst": self.coordinator.data.get("google_doc_aendret_sidst"),
            "google_doc_status": self.coordinator.data.get("google_doc_status"),
            "refresh_reason": self.coordinator.data.get("refresh_reason"),
            "google_doc_url": self.coordinator.data.get("google_doc_url"),
            "preview": (self.coordinator.data.get("raw_text_preview") or "")[:200],
        }


class MadplanCookbookSensor(CoordinatorEntity[MadplanCoordinator], SensorEntity):
    """Sensor showing family cookbook stats and recipe catalog."""

    _attr_has_entity_name = True
    _attr_translation_key = "kogebog"
    _attr_icon = "mdi:book-open-page-variant"

    def __init__(self, coordinator: MadplanCoordinator, entry: ConfigEntry) -> None:
        """Initialize cookbook sensor."""
        super().__init__(coordinator)
        self._attr_unique_id = f"{entry.entry_id}_kogebog"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Familien Hansen",
            model="Google Docs AI Parser",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int:
        """Return count of recipes in cookbook."""
        if not self.coordinator.data:
            return 0
        kogebog = self.coordinator.data.get("kogebog", [])
        return len(kogebog)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return full recipe catalog and statistics."""
        if not self.coordinator.data:
            return {}
        kogebog = self.coordinator.data.get("kogebog", [])
        skal_proeves = [r for r in kogebog if r.get("status") == "skal_proeves"]
        afproevede = [r for r in kogebog if r.get("status") == "afproevet"]
        top_favoritter = [
            r for r in afproevede if (r.get("rating") or 0) >= 4
        ]
        kategorier = sorted(list({r.get("kategori", "Hverdagsmad") for r in kogebog if r.get("kategori")}))
        fordeling_protein: dict[str, int] = {}
        fordeling_rettype: dict[str, int] = {}
        fordeling_saeson: dict[str, int] = {}
        for r in kogebog:
            p = r.get("protein") or "Andet"
            fordeling_protein[p] = fordeling_protein.get(p, 0) + 1
            rt = r.get("rettype") or "Pande & Grill"
            fordeling_rettype[rt] = fordeling_rettype.get(rt, 0) + 1
            for s in (r.get("saeson") or ["Helårs"]):
                fordeling_saeson[s] = fordeling_saeson.get(s, 0) + 1

        def _compact(r: dict[str, Any]) -> dict[str, Any]:
            return {
                "id": r.get("id"),
                "titel": r.get("titel"),
                "kategori": r.get("kategori"),
                "protein": r.get("protein"),
                "rettype": r.get("rettype"),
                "saeson": r.get("saeson", ["Helårs"]),
                "egenskaber": r.get("egenskaber", []),
                "tags": r.get("tags", []),
                "kok": r.get("kok"),
                "tid_minutter": r.get("tid_minutter"),
                "status": r.get("status"),
                "rating": r.get("rating"),
                "url": r.get("url"),
            }

        compact_all = [_compact(r) for r in kogebog]
        compact_fav = [_compact(r) for r in top_favoritter]

        return {
            "opskrifter": compact_all,
            "antal_opskrifter": len(kogebog),
            "antal_skal_proeves": len(skal_proeves),
            "antal_afproevede": len(afproevede),
            "top_favoritter": compact_fav,
            "kategorier": kategorier,
            "fordeling_protein": fordeling_protein,
            "fordeling_rettype": fordeling_rettype,
            "fordeling_saeson": fordeling_saeson,
            "kogebog_url": "https://smart.e-cart.dk/local/opskrifter/index.html",
            "nye_opskrifter_forslag": [r.get("titel") for r in skal_proeves],
            "sidst_opdateret": self.coordinator.data.get("sidst_opdateret"),
        }


class MadplanBufferSensor(CoordinatorEntity[MadplanCoordinator], SensorEntity):
    """Sensor exposing the persistent shopping buffer (active, deferred, missing, unmatched)."""

    _attr_has_entity_name = True
    _attr_name = "Indkøbsbuffer"
    _attr_icon = "mdi:cart-arrow-down"

    def __init__(self, hass: HomeAssistant, coordinator: MadplanCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._hass = hass
        self._attr_unique_id = f"{entry.entry_id}_indkoebsbuffer"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Familien Hansen",
            model="Google Docs AI Parser",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int:
        return len(get_buffer_manager(self._hass).list_items(open_only=True))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        mgr = get_buffer_manager(self._hass)
        return {
            "aktiv_indkoebsliste": mgr.list_items(status="active"),
            "koebes_senere": mgr.list_items(status="deferred"),
            "manglende_varer": mgr.list_items(status="unavailable"),
            "fejlede_matches": mgr.list_items(status="unmatched"),
            "afventende": mgr.list_items(status="pending"),
        }


class MadplanFreezerSensor(CoordinatorEntity[MadplanCoordinator], SensorEntity):
    """Sensor exposing the persistent freezer inventory, reservations, thaw tasks, and capacity."""

    _attr_has_entity_name = True
    _attr_name = "Fryserlager"
    _attr_icon = "mdi:snowflake"

    def __init__(self, hass: HomeAssistant, coordinator: MadplanCoordinator, entry: ConfigEntry) -> None:
        super().__init__(coordinator)
        self._hass = hass
        self._attr_unique_id = f"{entry.entry_id}_fryserlager"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=NAME,
            manufacturer="Familien Hansen",
            model="Google Docs AI Parser",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def native_value(self) -> int:
        return len(get_freezer_manager(self._hass).list_items())

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        mgr = get_freezer_manager(self._hass)
        return {
            "frysekapacitet": mgr.capacity,
            "fryserlager": mgr.list_items(),
            "reserverede_frostvarer": mgr.list_items(status="reserved"),
            "skal_tages_op": mgr.get_upcoming_thaw_tasks(),
        }


