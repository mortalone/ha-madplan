"""Unit tests for Madplan v1.6.1: live Google Docs hash sync, year-boundary week parsing, and calendar horizon."""

from __future__ import annotations

import asyncio
import datetime
import hashlib
import importlib.util
import pathlib
import sys
import types
import unittest
from unittest.mock import AsyncMock


def _install_ha_stubs() -> None:
    """Install lightweight Home Assistant stubs so integration modules import cleanly."""
    if "homeassistant" in sys.modules:
        return

    ha = types.ModuleType("homeassistant")
    core = types.ModuleType("homeassistant.core")
    core.HomeAssistant = object

    helpers = types.ModuleType("homeassistant.helpers")
    aiohttp_client = types.ModuleType("homeassistant.helpers.aiohttp_client")
    aiohttp_client.async_get_clientsession = lambda hass: None
    event = types.ModuleType("homeassistant.helpers.event")
    event.async_track_time_change = lambda hass, cb, **kwargs: (lambda: None)
    storage = types.ModuleType("homeassistant.helpers.storage")

    class _DummyStore:
        def __init__(self, *args, **kwargs):
            pass

        async def async_load(self):
            return {}

        async def async_save(self, data):
            return None

    storage.Store = _DummyStore

    update_coord = types.ModuleType("homeassistant.helpers.update_coordinator")

    class _DummyCoordinator:
        def __class_getitem__(cls, item):
            return cls

        def __init__(self, hass, logger, *, name, update_interval=None):
            self.hass = hass
            self.logger = logger
            self.name = name
            self.update_interval = update_interval
            self.data = None

        async def async_refresh(self):
            return None

        async def async_request_refresh(self):
            return None

    class UpdateFailed(Exception):
        pass

    update_coord.DataUpdateCoordinator = _DummyCoordinator
    update_coord.UpdateFailed = UpdateFailed

    util = types.ModuleType("homeassistant.util")
    dt_mod = types.ModuleType("homeassistant.util.dt")
    dt_mod.now = lambda: datetime.datetime(2026, 12, 26, 19, 30, 0)
    util.dt = dt_mod

    aiohttp_mod = types.ModuleType("aiohttp")

    class ClientTimeout:
        def __init__(self, total=None):
            self.total = total

    aiohttp_mod.ClientTimeout = ClientTimeout

    sys.modules["homeassistant"] = ha
    sys.modules["homeassistant.core"] = core
    sys.modules["homeassistant.helpers"] = helpers
    sys.modules["homeassistant.helpers.aiohttp_client"] = aiohttp_client
    sys.modules["homeassistant.helpers.event"] = event
    sys.modules["homeassistant.helpers.storage"] = storage
    sys.modules["homeassistant.helpers.update_coordinator"] = update_coord
    sys.modules["homeassistant.util"] = util
    sys.modules["homeassistant.util.dt"] = dt_mod
    sys.modules["aiohttp"] = aiohttp_mod


def _load_madplan_package():
    """Load custom_components.madplan modules without running HA __init__."""
    _install_ha_stubs()
    repo_root = pathlib.Path(__file__).resolve().parents[1]
    pkg_dir = repo_root / "custom_components" / "madplan"

    pkg_name = "madplan_testpkg"
    if pkg_name not in sys.modules:
        pkg = types.ModuleType(pkg_name)
        pkg.__path__ = [str(pkg_dir)]
        sys.modules[pkg_name] = pkg

    def _load(mod_name: str):
        full = f"{pkg_name}.{mod_name}"
        if full in sys.modules:
            return sys.modules[full]
        spec = importlib.util.spec_from_file_location(full, pkg_dir / f"{mod_name}.py")
        mod = importlib.util.module_from_spec(spec)
        sys.modules[full] = mod
        assert spec.loader is not None
        spec.loader.exec_module(mod)
        return mod

    const = _load("const")
    cookbook = _load("cookbook")
    recipes = _load("recipes")
    buffer_mod = _load("buffer")
    freezer_mod = _load("freezer")
    coordinator = _load("coordinator")
    briefing = _load("briefing")
    return const, cookbook, recipes, buffer_mod, freezer_mod, coordinator, briefing


_, _, _, _, _, coord_mod, briefing_mod = _load_madplan_package()


class TestYearBoundaryWeekParsing(unittest.TestCase):
    def test_dec_week_52_found_when_week_1_is_at_top(self):
        doc = (
            "Uge 1\n"
            "1. Lasagne\n"
            "2. Wok\n"
            "Uge 53\n"
            "1. Nytår\n"
            "Uge 52\n"
            "1. Flæskesteg\n"
            "2. Julefrokost\n"
        )
        w52 = coord_mod.get_week_plan(doc, 52)
        self.assertIsNotNone(w52)
        self.assertEqual(w52[0]["ret"], "Flæskesteg")

        w53 = coord_mod.get_week_plan(doc, 53)
        self.assertIsNotNone(w53)
        self.assertEqual(w53[0]["ret"], "Nytår")

        w1 = coord_mod.get_week_plan(doc, 1)
        self.assertIsNotNone(w1)
        self.assertEqual(w1[0]["ret"], "Lasagne")

    def test_mid_year_does_not_leak_previous_year_week(self):
        doc = (
            "Uge 25\n"
            "1. Sommerpasta\n"
            "Uge 1\n"
            "1. Vintergryde\n"
            "Uge 52\n"
            "1. Sidste års and\n"
            "Uge 26\n"
            "1. Sidste års grill\n"
        )
        # First week is 25 (> 6), so jumping from 1 to 52 must break and NOT return last year's week 26
        w26 = coord_mod.get_week_plan(doc, 26)
        self.assertIsNone(w26)

        w25 = coord_mod.get_week_plan(doc, 25)
        self.assertIsNotNone(w25)
        self.assertEqual(w25[0]["ret"], "Sommerpasta")


class TestHorizonComputation(unittest.TestCase):
    def test_saturday_default_extends_through_sunday(self):
        # Saturday 2026-12-26 + 28 days ends Fri 2027-01-22 -> +2 days -> Sun 2027-01-24 (30 days)
        sat = datetime.datetime(2026, 12, 26, 19, 30)
        self.assertEqual(briefing_mod.compute_horizon_days(sat, 28), 30)

    def test_clamps_min_and_max(self):
        sat = datetime.datetime(2026, 12, 26, 19, 30)
        # Min clamped to 7 -> ends Fri 2027-01-01 -> +2 -> 9 days through Sun 2027-01-03
        self.assertEqual(briefing_mod.compute_horizon_days(sat, 2), 9)
        # Max capped at 60
        self.assertEqual(briefing_mod.compute_horizon_days(sat, 90), 60)


class TestCoordinatorDocHashFastPath(unittest.TestCase):
    def test_unchanged_doc_skips_refresh_and_changed_doc_triggers_refresh(self):
        coord = coord_mod.MadplanCoordinator(hass=object(), entry_data={})
        self.assertEqual(coord.update_interval, datetime.timedelta(minutes=15))

        doc_v1 = "Uge 52\n1. Flæskesteg\n"
        doc_v2 = "Uge 52\n1. Andesteg\n"

        coord.data = {"dagens_ret": "Flæskesteg"}
        coord._last_doc_hash = hashlib.sha256(doc_v1.encode("utf-8")).hexdigest()
        coord._last_doc_date = "2026-12-26"
        coord.async_refresh = AsyncMock()

        # Unchanged content -> returns False, no refresh
        coord._async_fetch_google_doc_text = AsyncMock(return_value=doc_v1)
        changed = asyncio.run(coord.async_refresh_google_doc(reason="briefing_request"))
        self.assertFalse(changed)
        coord.async_refresh.assert_not_awaited()
        self.assertEqual(coord.data["google_doc_status"], "unchanged")
        self.assertEqual(coord.data["refresh_reason"], "briefing_request")

        # Changed content -> returns True, triggers refresh
        coord._async_fetch_google_doc_text = AsyncMock(return_value=doc_v2)
        changed = asyncio.run(coord.async_refresh_google_doc(reason="briefing_request"))
        self.assertTrue(changed)
        coord.async_refresh.assert_awaited_once()
        self.assertEqual(coord._prefetched_doc_text, doc_v2)
        self.assertEqual(coord._last_doc_status, "updated")


if __name__ == "__main__":
    unittest.main()
