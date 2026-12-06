"""Regression tests for ShoppingBufferManager and FreezerManager."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
import types
import unittest

# Allow importing madplan modules as a package without Home Assistant installed
_ROOT = Path(__file__).resolve().parents[1]
_PKG_DIR = _ROOT / "custom_components" / "madplan"
if "custom_components" not in sys.modules:
    pkg_cc = types.ModuleType("custom_components")
    pkg_cc.__path__ = [str(_ROOT / "custom_components")]
    sys.modules["custom_components"] = pkg_cc
if "custom_components.madplan" not in sys.modules:
    pkg_mp = types.ModuleType("custom_components.madplan")
    pkg_mp.__path__ = [str(_PKG_DIR)]
    sys.modules["custom_components.madplan"] = pkg_mp

from custom_components.madplan.buffer import ShoppingBufferManager  # noqa: E402
from custom_components.madplan.freezer import FreezerManager  # noqa: E402
from tests.test_rema import _FakeHass  # noqa: E402


class TestShoppingBuffer(unittest.TestCase):
    """Verify shopping buffer deduplication, deferred activation, and REMA sync."""

    def test_upsert_deduplicates_and_preserves_metadata(self) -> None:
        mgr = ShoppingBufferManager(None)
        item1, created1 = asyncio.run(mgr.async_upsert_item({
            "name": "Flæskesteg",
            "quantity": 1,
            "package_size": 1500,
            "unit": "g",
            "status": "deferred",
            "reason": "Begrænset frysekapacitet",
            "purchase_from": "2026-12-11",
            "purchase_by": "2026-12-12",
            "meal": "Flæskesteg med grønlangkål",
            "meal_date": "2026-12-12",
        }))
        self.assertTrue(created1)
        self.assertEqual(item1["status"], "deferred")

        # Upserting same item for same meal updates instead of duplicating
        item2, created2 = asyncio.run(mgr.async_upsert_item({
            "name": "Flæskesteg",
            "quantity": 2,
            "meal": "Flæskesteg med grønlangkål",
            "meal_date": "2026-12-12",
            "status": "deferred",
        }))
        self.assertFalse(created2)
        self.assertEqual(item1["id"], item2["id"])
        self.assertEqual(item2["quantity"], 2)
        self.assertEqual(item2["reason"], "Begrænset frysekapacitet")
        self.assertEqual(len(mgr.items), 1)

    def test_activate_deferred_verifies_on_rema(self) -> None:
        hass = _FakeHass()
        mgr = ShoppingBufferManager(hass)
        # Add one matchable item (KARTOFLER I GLAS) and one unmatchable (Julemedister)
        asyncio.run(mgr.async_upsert_item({
            "name": "Glaskartofler",
            "quantity": 2,
            "status": "deferred",
            "purchase_from": "2026-12-06",
            "meal": "Brunede kartofler",
        }))
        asyncio.run(mgr.async_upsert_item({
            "name": "Julemedister",
            "quantity": 3,
            "status": "deferred",
            "purchase_from": "2026-12-06",
            "meal": "Julemedister",
        }))
        asyncio.run(mgr.async_upsert_item({
            "name": "Flæskesteg",
            "quantity": 1,
            "status": "deferred",
            "purchase_from": "2099-12-31",
        }))

        res = asyncio.run(mgr.async_activate_deferred(up_to_date="2026-12-07"))
        self.assertEqual(res["activated_count"], 1)
        self.assertEqual(res["unmatched_count"], 1)
        self.assertEqual(len(mgr.list_items(status="active")), 1)
        self.assertEqual(len(mgr.list_items(status="unmatched")), 1)
        self.assertEqual(len(mgr.list_items(status="deferred")), 1)

    def test_sync_does_not_assume_missing_item_is_purchased(self) -> None:
        hass = _FakeHass()
        mgr = ShoppingBufferManager(hass)
        asyncio.run(mgr.async_upsert_item({
            "name": "FLUTES",
            "quantity": 2,
            "status": "active",
            "rema_uid": "999",
        }))
        # Item is NOT on live REMA list -> must become 'unavailable', NOT 'purchased'
        sync = asyncio.run(mgr.async_sync_with_rema_list())
        self.assertEqual(sync["missing_not_purchased"], 1)
        self.assertEqual(sync["purchased"], 0)
        self.assertEqual(mgr.list_items(status="unavailable")[0]["name"], "FLUTES")


class TestFreezerManager(unittest.TestCase):
    """Verify freezer capacity, reservation locking, and partial consumption."""

    def test_capacity_reservation_and_partial_consumption(self) -> None:
        mgr = FreezerManager(None)
        cap = asyncio.run(mgr.async_set_capacity("limited"))
        self.assertEqual(cap["capacity"], "limited")
        self.assertEqual(mgr.capacity, "limited")

        item = asyncio.run(mgr.async_create_item({
            "name": "Boller i karry (hjemmelavet)",
            "quantity": 1200,
            "unit": "g",
            "portions": 4,
            "best_before": "2027-02-01",
        }))

        reserved = asyncio.run(mgr.async_reserve_item(
            item["id"],
            meal="Torsdag middag",
            planned_use_date="2026-12-10",
        ))
        self.assertEqual(reserved["status"], "reserved")
        self.assertEqual(reserved["planned_thaw_date"], "2026-12-09")

        # Double-booking for a different meal must raise ValueError
        with self.assertRaises(ValueError):
            asyncio.run(mgr.async_reserve_item(item["id"], meal="Fredag middag"))

        # Partial consumption of 2 portions out of 4
        part = asyncio.run(mgr.async_register_consumption(item["id"], consumed_portions=2))
        self.assertEqual(part["status"], "partially_consumed")
        self.assertEqual(part["portions"], 2)
        self.assertEqual(part["quantity"], 600.0)

        # Full remaining consumption
        done = asyncio.run(mgr.async_register_consumption(item["id"]))
        self.assertEqual(done["status"], "consumed")
        self.assertEqual(done["quantity"], 0.0)


if __name__ == "__main__":
    unittest.main()
