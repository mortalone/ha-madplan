"""Persistent shopping buffer for Madplan (pending, active, deferred, unavailable, unmatched, purchased, cancelled)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from typing import Any
import uuid

from .rema import (
    _normalize_dk,
    async_add_verified_items,
    async_get_shopping_list_items,
)

try:
    from homeassistant.helpers.storage import Store
except ImportError:  # pragma: no cover - allows standalone unit testing without HA installed
    Store = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "madplan_shopping_buffer"
STORAGE_VERSION = 1

BUFFER_STATUSES = (
    "pending",
    "active",
    "deferred",
    "unavailable",
    "unmatched",
    "purchased",
    "cancelled",
)

# Statuses considered "still open / relevant" for deduplication and briefings
OPEN_STATUSES = ("pending", "active", "deferred", "unavailable", "unmatched")


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean_date(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    return date.fromisoformat(text[:10]).isoformat()


class ShoppingBufferManager:
    """Authoritative persistent store for shopping buffer items."""

    def __init__(self, hass: Any, data: dict[str, Any] | None = None) -> None:
        self._hass = hass
        self._store = Store(hass, STORAGE_VERSION, STORAGE_KEY) if (Store and hass is not None) else None
        self._data: dict[str, Any] = data if data is not None else {"items": []}
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        if self._store is not None:
            loaded = await self._store.async_load()
            if isinstance(loaded, dict) and isinstance(loaded.get("items"), list):
                self._data = loaded

    async def _async_save(self) -> None:
        if self._store is not None:
            await self._store.async_save(self._data)

    @property
    def items(self) -> list[dict[str, Any]]:
        return [dict(it) for it in self._data.get("items", [])]

    def list_items(
        self,
        status: str | list[str] | None = None,
        week: str | None = None,
        store: str | None = None,
        open_only: bool = False,
    ) -> list[dict[str, Any]]:
        statuses: set[str] | None = None
        if status:
            statuses = {status} if isinstance(status, str) else set(status)
        elif open_only:
            statuses = set(OPEN_STATUSES)

        out: list[dict[str, Any]] = []
        for it in self._data.get("items", []):
            if statuses is not None and it.get("status") not in statuses:
                continue
            if week and str(it.get("week") or "") != str(week):
                continue
            if store and _normalize_dk(str(it.get("store") or "")) != _normalize_dk(store):
                continue
            out.append(dict(it))
        return out

    async def async_upsert_item(self, payload: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        """Create or update a buffer item without creating duplicates.

        Returns (item_dict, created_bool).
        """
        async with self._lock:
            items: list[dict[str, Any]] = self._data.setdefault("items", [])
            item_id = str(payload.get("id") or "").strip()
            name = str(payload.get("name") or "").strip()
            if not name and not item_id:
                raise ValueError("Varenavn ('name') er påkrævet.")

            status = str(payload.get("status") or "pending").strip().lower()
            if status not in BUFFER_STATUSES:
                raise ValueError(f"Ugyldig status '{status}'. Tilladte: {', '.join(BUFFER_STATUSES)}")

            # Deduplicate by id first, then by normalized (name, meal, meal_date) among open items
            existing = None
            if item_id:
                existing = next((x for x in items if x.get("id") == item_id), None)
            if existing is None and name:
                norm_name = _normalize_dk(name)
                norm_meal = _normalize_dk(str(payload.get("meal") or ""))
                m_date = _clean_date(payload.get("meal_date"))
                for x in items:
                    if x.get("status") not in OPEN_STATUSES:
                        continue
                    if _normalize_dk(str(x.get("name") or "")) == norm_name:
                        if (
                            _normalize_dk(str(x.get("meal") or "")) == norm_meal
                            and x.get("meal_date") == m_date
                        ):
                            existing = x
                            break

            now = _now_iso()
            if existing is not None:
                for field in (
                    "name", "brand", "unit", "store", "reason", "meal", "week", "storage_type", "rema_uid"
                ):
                    if field in payload and payload[field] is not None:
                        existing[field] = str(payload[field]).strip() or None
                for num_field in ("quantity", "package_size", "product_id"):
                    if num_field in payload and payload[num_field] is not None:
                        existing[num_field] = payload[num_field]
                for date_field in ("purchase_from", "purchase_by", "meal_date"):
                    if date_field in payload:
                        existing[date_field] = _clean_date(payload[date_field])
                if "status" in payload and payload["status"] is not None:
                    existing["status"] = status
                existing["updated_at"] = now
                await self._async_save()
                return dict(existing), False

            new_item: dict[str, Any] = {
                "id": item_id or uuid.uuid4().hex[:12],
                "name": name,
                "brand": str(payload.get("brand") or "").strip() or None,
                "quantity": max(1, int(payload.get("quantity") or 1)),
                "package_size": float(payload["package_size"]) if payload.get("package_size") is not None else None,
                "unit": str(payload.get("unit") or "").strip() or None,
                "store": str(payload.get("store") or "REMA 1000").strip(),
                "product_id": int(payload["product_id"]) if payload.get("product_id") is not None else None,
                "status": status,
                "reason": str(payload.get("reason") or "").strip() or None,
                "purchase_from": _clean_date(payload.get("purchase_from")),
                "purchase_by": _clean_date(payload.get("purchase_by")),
                "meal": str(payload.get("meal") or "").strip() or None,
                "meal_date": _clean_date(payload.get("meal_date")),
                "week": str(payload.get("week") or "").strip() or None,
                "storage_type": str(payload.get("storage_type") or "").strip() or None,
                "rema_uid": str(payload.get("rema_uid") or "").strip() or None,
                "created_at": now,
                "updated_at": now,
            }
            items.append(new_item)
            await self._async_save()
            return dict(new_item), True

    async def async_update_item(self, item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        async with self._lock:
            items: list[dict[str, Any]] = self._data.setdefault("items", [])
            target = next((x for x in items if x.get("id") == item_id), None)
            if target is None:
                return None
            if "status" in updates and updates["status"] is not None:
                st = str(updates["status"]).strip().lower()
                if st not in BUFFER_STATUSES:
                    raise ValueError(f"Ugyldig status '{st}'.")
                target["status"] = st
            for field in (
                "name", "brand", "unit", "store", "reason", "meal", "week", "storage_type", "rema_uid"
            ):
                if field in updates:
                    val = updates[field]
                    target[field] = str(val).strip() if val not in (None, "") else None
            if "quantity" in updates and updates["quantity"] is not None:
                target["quantity"] = max(1, int(updates["quantity"]))
            if "package_size" in updates:
                target["package_size"] = float(updates["package_size"]) if updates["package_size"] is not None else None
            if "product_id" in updates:
                target["product_id"] = int(updates["product_id"]) if updates["product_id"] is not None else None
            for date_field in ("purchase_from", "purchase_by", "meal_date"):
                if date_field in updates:
                    target[date_field] = _clean_date(updates[date_field])
            target["updated_at"] = _now_iso()
            await self._async_save()
            return dict(target)

    async def async_remove_item(self, item_id: str) -> bool:
        async with self._lock:
            items: list[dict[str, Any]] = self._data.setdefault("items", [])
            before = len(items)
            self._data["items"] = [x for x in items if x.get("id") != item_id]
            if len(self._data["items"]) < before:
                await self._async_save()
                return True
            return False

    async def async_record_rema_results(self, results: list[dict[str, Any]]) -> None:
        """Persist outcomes from tilfojVarerTilRema into the shopping buffer."""
        for r in results:
            status = r.get("status")
            req_name = str(r.get("parsed_name") or r.get("matched_product") or r.get("requested") or "").strip()
            if not req_name:
                continue
            if status in ("verified", "added_free_text"):
                await self.async_upsert_item({
                    "name": r.get("matched_product") or req_name,
                    "quantity": int(r.get("requested_quantity") or 1),
                    "product_id": r.get("matched_product_id"),
                    "status": "active",
                    "rema_uid": r.get("uid"),
                    "reason": r.get("package_note") or r.get("reason"),
                })
            elif status == "unmatched":
                await self.async_upsert_item({
                    "name": req_name,
                    "quantity": int(r.get("requested_quantity") or 1),
                    "status": "unmatched",
                    "reason": r.get("reason") or "Ingen tilstrækkeligt sikkert produktmatch",
                })

    async def async_sync_with_rema_list(self) -> dict[str, int]:
        """Reconcile active buffer items against live todo.middagsro_indkobsliste.

        Items marked 'completed' on REMA become 'purchased'.
        Items that vanished without being marked 'completed' are NOT assumed purchased;
        they move to 'unavailable' with an explicit note so nothing is silently lost.
        """
        live_items = await async_get_shopping_list_items(self._hass)
        by_uid = {str(it["uid"]): it for it in live_items if it.get("uid")}
        by_name = {_normalize_dk(str(it.get("name") or "")): it for it in live_items}

        purchased_count = 0
        missing_count = 0
        for buf in self.list_items(status="active"):
            match = by_uid.get(str(buf.get("rema_uid") or "")) or by_name.get(_normalize_dk(buf["name"]))
            if match is None:
                await self.async_update_item(
                    buf["id"],
                    {
                        "status": "unavailable",
                        "reason": buf.get("reason") or "Fjernet fra aktiv REMA-liste uden bekræftet køb",
                    },
                )
                missing_count += 1
            elif match.get("status") == "completed":
                await self.async_update_item(
                    buf["id"],
                    {"status": "purchased", "reason": "Bekræftet afkrydset på REMA-liste"},
                )
                purchased_count += 1

        return {"purchased": purchased_count, "missing_not_purchased": missing_count}

    async def async_activate_deferred(
        self,
        up_to_date: str | None = None,
        item_ids: list[str] | None = None,
        on_unmatched: str = "skip",
    ) -> dict[str, Any]:
        """Activate deferred purchases whose purchase_from <= up_to_date and verify on REMA."""
        cutoff = _clean_date(up_to_date) or (date.today() + timedelta(days=1)).isoformat()
        deferred = self.list_items(status="deferred")
        selected: list[dict[str, Any]] = []
        for it in deferred:
            if item_ids and it["id"] not in item_ids:
                continue
            p_from = it.get("purchase_from")
            if item_ids or not p_from or p_from <= cutoff:
                selected.append(it)

        if not selected:
            return {
                "status": "success",
                "cutoff_date": cutoff,
                "activated_count": 0,
                "unmatched_count": 0,
                "results": [],
                "message": "Ingen udskudte varer klar til aktivering.",
            }

        rema_payloads = [
            {
                "name": it["name"],
                "brand": it.get("brand"),
                "quantity": it.get("quantity", 1),
                "package_size": it.get("package_size"),
                "package_unit": it.get("unit"),
                "product_id": it.get("product_id"),
            }
            for it in selected
        ]

        rema_res = await async_add_verified_items(self._hass, rema_payloads, on_unmatched=on_unmatched)
        activated = 0
        unmatched = 0
        for buf_item, r_res in zip(selected, rema_res.get("results", []), strict=False):
            st = r_res.get("status")
            if st in ("verified", "added_free_text"):
                await self.async_update_item(
                    buf_item["id"],
                    {
                        "status": "active",
                        "rema_uid": r_res.get("uid"),
                        "product_id": r_res.get("matched_product_id") or buf_item.get("product_id"),
                        "reason": f"Aktiveret fra udskudt indkøb ({cutoff})",
                    },
                )
                activated += 1
            else:
                await self.async_update_item(
                    buf_item["id"],
                    {
                        "status": "unmatched",
                        "reason": r_res.get("reason") or "Fejlet match ved aktivering af udskudt indkøb",
                    },
                )
                unmatched += 1

        return {
            "status": "success" if unmatched == 0 else ("partial_success" if activated > 0 else "error"),
            "cutoff_date": cutoff,
            "activated_count": activated,
            "unmatched_count": unmatched,
            "results": rema_res.get("results", []),
        }


def get_buffer_manager(hass: Any) -> ShoppingBufferManager:
    """Get or lazily create the ShoppingBufferManager attached to hass.data."""
    domain_data = hass.data.setdefault("madplan", {})
    mgr = domain_data.get("buffer_manager")
    if mgr is None:
        mgr = ShoppingBufferManager(hass)
        domain_data["buffer_manager"] = mgr
    return mgr
