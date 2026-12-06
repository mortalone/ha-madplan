"""Regression tests for REMA 1000 parsing, matching, and read-back verification."""

from __future__ import annotations

import asyncio
import importlib.util
from pathlib import Path
import sys
import unittest

_REMA_PATH = Path(__file__).resolve().parents[1] / "custom_components" / "madplan" / "rema.py"
_SPEC = importlib.util.spec_from_file_location("madplan_rema", _REMA_PATH)
assert _SPEC and _SPEC.loader
rema = importlib.util.module_from_spec(_SPEC)
sys.modules["madplan_rema"] = rema
_SPEC.loader.exec_module(rema)


class TestQuantityParser(unittest.TestCase):
    """Verify prefix, suffix, dash, and structured quantity parsing."""

    def test_bug_report_12_items(self) -> None:
        cases = [
            ("Beauvais Tomatketchup – 1 flaske", 1, None, "flaske", "Beauvais Tomatketchup"),
            ("Julemedister – 3 x 400 g", 3, 400.0, "g", "Julemedister"),
            ("Frosne ærter – 1 pose à 500 g", 1, 500.0, "g", "Frosne ærter"),
            ("Brun sovs – 1 liter", 1, 1.0, "l", "Brun sovs"),
            ("Flutes – 2 stk.", 2, None, "stk", "Flutes"),
            ("Tørrede Karl Johan-svampe – 2 x 30 g", 2, 30.0, "g", "Tørrede Karl Johan-svampe"),
            ("Champignon – 500 g", 1, 500.0, "g", "Champignon"),
            ("Piskefløde 36% – 3 x 500 ml", 3, 500.0, "ml", "Piskefløde 36%"),
            ("Løg – 1 pose à 500 g", 1, 500.0, "g", "Løg"),
            ("Hvidløg – 1 stk.", 1, None, "stk", "Hvidløg"),
            ("Grønlangkål – 1 kg", 1, 1.0, "kg", "Grønlangkål"),
            ("Glaskartofler – 2 x 500 g", 2, 500.0, "g", "Glaskartofler"),
        ]
        for raw, exp_qty, exp_size, exp_unit, exp_name in cases:
            with self.subTest(raw=raw):
                parsed = rema.parse_item_input(raw)
                self.assertEqual(parsed.quantity, exp_qty)
                self.assertEqual(parsed.package_size, exp_size)
                self.assertEqual(parsed.package_unit, exp_unit)
                self.assertEqual(parsed.search_query, exp_name)

    def test_prefix_multipliers_and_sizes(self) -> None:
        p1 = rema.parse_item_input("3 × Friland økologisk julemedister 400 g")
        self.assertEqual(p1.quantity, 3)
        self.assertEqual(p1.package_size, 400.0)
        self.assertEqual(p1.package_unit, "g")
        self.assertEqual(p1.search_query, "Friland økologisk julemedister")
        self.assertTrue(p1.organic_requested)

        p2 = rema.parse_item_input("2 × Brunede kartofler på glas 500 g")
        self.assertEqual(p2.quantity, 2)
        self.assertEqual(p2.package_size, 500.0)
        self.assertEqual(p2.package_unit, "g")
        self.assertEqual(p2.search_query, "Brunede kartofler på glas")

        p3 = rema.parse_item_input("500 g mel")
        self.assertEqual(p3.quantity, 1)

    def test_structured_dict_input(self) -> None:
        p = rema.parse_item_input({
            "name": "Julemedister",
            "brand": "Friland",
            "quantity": 3,
            "package_size": 400,
            "package_unit": "g",
        })
        self.assertEqual(p.quantity, 3)
        self.assertEqual(p.brand, "Friland")
        self.assertEqual(p.package_size, 400.0)
        self.assertEqual(p.package_unit, "g")
        self.assertEqual(p.search_query, "Friland Julemedister")


class TestProductMatching(unittest.TestCase):
    """Verify generic confidence scoring rejects semantic mismatches."""

    def test_never_match_julemedister_to_kodboller(self) -> None:
        kodboller = {
            "id": 1001,
            "name": "KØDBOLLER",
            "underline": "800 GR. / REMA 1000",
            "category": "Færdigretter",
            "department": "Køl",
            "price": 43.11,
            "is_organic": False,
        }
        for raw in ("Julemedister – 3 x 400 g", "3 × Friland økologisk julemedister 400 g"):
            parsed = rema.parse_item_input(raw)
            res = rema.score_product_match(parsed, kodboller)
            self.assertLess(res.score, rema.MIN_MATCH_CONFIDENCE)
            self.assertEqual(res.score, 0.0)

    def test_glaskartofler_rejects_plain_kartofler_and_matches_kartofler_i_glas(self) -> None:
        plain = {
            "id": 2001,
            "name": "ØKO. KARTOFLER",
            "underline": "1 KG. / REMA 1000",
            "category": "Kartofler",
            "department": "Frugt & Grønt",
            "is_organic": True,
        }
        glas = {
            "id": 2002,
            "name": "KARTOFLER I GLAS",
            "underline": "425 GR. / REMA 1000",
            "category": "Konserves",
            "department": "Kolonial",
            "is_organic": False,
        }
        for raw in ("Glaskartofler – 2 x 500 g", "2 × Brunede kartofler på glas 500 g"):
            parsed = rema.parse_item_input(raw)
            s_plain = rema.score_product_match(parsed, plain)
            s_glas = rema.score_product_match(parsed, glas)
            self.assertLess(s_plain.score, rema.MIN_MATCH_CONFIDENCE, msg=raw)
            self.assertGreaterEqual(s_glas.score, rema.MIN_MATCH_CONFIDENCE, msg=raw)
            self.assertIsNotNone(s_glas.package_note)

    def test_brand_mismatch_not_silently_accepted(self) -> None:
        generic_ketchup = {
            "id": 3001,
            "name": "TOMATKETCHUP",
            "underline": "520 G / REMA 1000",
            "category": "Ketchup",
            "department": "Kolonial",
            "is_organic": False,
        }
        parsed = rema.parse_item_input("Beauvais Tomatketchup – 1 flaske")
        res = rema.score_product_match(parsed, generic_ketchup)
        self.assertLess(res.score, rema.MIN_MATCH_CONFIDENCE)

    def test_champignon_package_size_note(self) -> None:
        champ = {
            "id": 4001,
            "name": "CHAMPIGNON",
            "underline": "400 G / REMA 1000",
            "category": "Svampe",
            "department": "Frugt & Grønt",
            "is_organic": False,
        }
        parsed = rema.parse_item_input("Champignon – 500 g")
        res = rema.score_product_match(parsed, champ)
        self.assertGreaterEqual(res.score, rema.MIN_MATCH_CONFIDENCE)
        self.assertIn("400 g", res.package_note or "")


class _FakeServices:
    """In-memory mock for Home Assistant services (middagsro + todo)."""

    def __init__(self) -> None:
        self.catalog = [
            {"id": 1001, "name": "KØDBOLLER", "underline": "800 GR. / REMA 1000", "is_organic": False},
            {"id": 2001, "name": "ØKO. KARTOFLER", "underline": "1 KG / REMA 1000", "is_organic": True},
            {"id": 2002, "name": "KARTOFLER I GLAS", "underline": "425 GR. / REMA 1000", "is_organic": False},
            {"id": 5001, "name": "PISKEFLØDE 36%", "underline": "500 ML / REMA 1000", "is_organic": False},
            {"id": 6001, "name": "FLUTES", "underline": "2 STK / REMA 1000", "is_organic": False},
        ]
        self.list_items: list[dict] = []
        self._next_uid = 100

    async def async_call(self, domain: str, service: str, data: dict, target=None, blocking=True, return_response=False):
        if domain == "middagsro" and service == "search_products":
            q = rema._normalize_dk(data["query"])
            hits = [p for p in self.catalog if any(tok in rema._normalize_dk(p["name"]) for tok in q.split())]
            if not hits and "julemedister" in q:
                hits = [self.catalog[0]]  # Simulate REMA returning KØDBOLLER as bad fuzzy hit
            return {"products": hits}

        if domain == "middagsro" and service == "add_items":
            for it in data["items"]:
                amt = int(it.get("amount", 1))
                if "product_id" in it:
                    prod = next(p for p in self.catalog if p["id"] == it["product_id"])
                    name = prod["name"]
                else:
                    name = it["name"]
                existing = next((x for x in self.list_items if x["name"] == name and x["status"] == "needs_action"), None)
                if existing:
                    existing["amount"] += amt
                else:
                    self._next_uid += 1
                    self.list_items.append({
                        "uid": str(self._next_uid),
                        "name": name,
                        "amount": amt,
                        "status": "needs_action",
                        "description": None,
                    })
            return None

        if domain == "todo" and service == "get_items":
            todo_out = []
            for x in self.list_items:
                summary = f"{x['amount']} × {x['name']}" if x["amount"] > 1 else x["name"]
                todo_out.append({"uid": x["uid"], "summary": summary, "status": x["status"], "description": x["description"]})
            return {rema.REMA_TODO_ENTITY: {"items": todo_out}}

        if domain == "todo" and service == "update_item":
            uid = data["item"]
            row = next(x for x in self.list_items if x["uid"] == uid)
            if "status" in data:
                row["status"] = data["status"]
            if "rename" in data:
                amt, nm = rema.parse_todo_item_summary(data["rename"])
                row["amount"] = amt
                row["name"] = nm
            return None

        if domain == "todo" and service == "remove_item":
            uids = set(data["item"])
            self.list_items = [x for x in self.list_items if x["uid"] not in uids]
            return None

        raise AssertionError(f"Unexpected service call: {domain}.{service}")


class _FakeHass:
    def __init__(self) -> None:
        self.services = _FakeServices()


class TestVerifiedFlow(unittest.TestCase):
    """End-to-end verification of add, read-back, update, and remove."""

    def test_add_verified_items_skips_bad_match_and_preserves_quantities(self) -> None:
        hass = _FakeHass()
        res = asyncio.run(
            rema.async_add_verified_items(
                hass,
                [
                    "Julemedister – 3 x 400 g",
                    "Glaskartofler – 2 x 500 g",
                    "Piskefløde 36% – 3 x 500 ml",
                ],
            )
        )
        self.assertEqual(res["status"], "partial_success")
        self.assertEqual(res["verified_count"], 2)
        self.assertEqual(res["failed_count"], 1)

        by_req = {r["requested"]: r for r in res["results"]}
        self.assertEqual(by_req["Julemedister – 3 x 400 g"]["status"], "unmatched")
        self.assertEqual(by_req["Glaskartofler – 2 x 500 g"]["status"], "verified")
        self.assertEqual(by_req["Glaskartofler – 2 x 500 g"]["verified_quantity"], 2)
        self.assertEqual(by_req["Piskefløde 36% – 3 x 500 ml"]["status"], "verified")
        self.assertEqual(by_req["Piskefløde 36% – 3 x 500 ml"]["verified_quantity"], 3)

        # Ensure KØDBOLLER was NEVER added
        names_on_list = [x["name"] for x in hass.services.list_items]
        self.assertNotIn("KØDBOLLER", names_on_list)

        # Test update & remove
        gl_uid = by_req["Glaskartofler – 2 x 500 g"]["uid"]
        upd = asyncio.run(rema.async_update_rema_item(hass, uid=gl_uid, amount=4))
        self.assertEqual(upd["status"], "success")
        self.assertEqual(upd["after"]["amount"], 4)

        rem = asyncio.run(rema.async_remove_rema_items(hass, uids=[gl_uid]))
        self.assertEqual(rem["status"], "success")
        self.assertEqual(rem["removed_count"], 1)


if __name__ == "__main__":
    unittest.main()
