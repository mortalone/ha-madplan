"""Persistent freezer inventory, reservations, consumption, and freezer capacity for Madplan."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from typing import Any
import uuid

from .rema import _normalize_dk

try:
    from homeassistant.helpers.storage import Store
except ImportError:  # pragma: no cover - allows standalone unit testing
    Store = None  # type: ignore[assignment]

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = "madplan_freezer"
STORAGE_VERSION = 1

FREEZER_CAPACITIES = ("available", "limited", "full")
FREEZER_STATUSES = ("available", "reserved", "partially_consumed", "consumed")

CAPACITY_GUIDANCE = {
    "available": "Normal frysekapacitet: Dobbeltportioner, frostvarer og fersk kød til hele ugen kan frit planlægges.",
    "limited": "Begrænset frysekapacitet: Prioritér eksisterende frostvarer fra fryseren og planlæg fersk kød sent på ugen som udskudte suppleringsindkøb.",
    "full": "Fuld fryser: Brug eksisterende frostvarer først! Undgå nye frostvarer og store kødpakker til nedfrysning; brug udskudt indkøb tæt på maddagen.",
}


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _clean_date(value: Any) -> str | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    return date.fromisoformat(text[:10]).isoformat()


class FreezerManager:
    """Authoritative persistent store for freezer items and capacity."""

    def __init__(self, hass: Any, data: dict[str, Any] | None = None) -> None:
        self._hass = hass
        self._store = Store(hass, STORAGE_VERSION, STORAGE_KEY) if (Store and hass is not None) else None
        self._data: dict[str, Any] = data if data is not None else {
            "capacity": "available",
            "items": [],
        }
        self._lock = asyncio.Lock()

    async def async_load(self) -> None:
        if self._store is not None:
            loaded = await self._store.async_load()
            if isinstance(loaded, dict):
                cap = loaded.get("capacity", "available")
                if cap not in FREEZER_CAPACITIES:
                    cap = "available"
                items = loaded.get("items") if isinstance(loaded.get("items"), list) else []
                self._data = {"capacity": cap, "items": items}

    async def _async_save(self) -> None:
        if self._store is not None:
            await self._store.async_save(self._data)

    @property
    def capacity(self) -> str:
        cap = str(self._data.get("capacity") or "available")
        return cap if cap in FREEZER_CAPACITIES else "available"

    @property
    def items(self) -> list[dict[str, Any]]:
        return [dict(it) for it in self._data.get("items", [])]

    async def async_set_capacity(self, capacity: str) -> dict[str, Any]:
        cap = str(capacity or "").strip().lower()
        if cap not in FREEZER_CAPACITIES:
            raise ValueError(f"Ugyldig frysekapacitet '{cap}'. Tilladte: {', '.join(FREEZER_CAPACITIES)}")
        async with self._lock:
            self._data["capacity"] = cap
            await self._async_save()
        return {"capacity": cap, "guidance": CAPACITY_GUIDANCE[cap]}

    def list_items(self, status: str | list[str] | None = None, include_consumed: bool = False) -> list[dict[str, Any]]:
        statuses: set[str] | None = None
        if status:
            statuses = {status} if isinstance(status, str) else set(status)
        out: list[dict[str, Any]] = []
        for it in self._data.get("items", []):
            st = it.get("status", "available")
            if statuses is not None:
                if st not in statuses:
                    continue
            elif not include_consumed and st == "consumed":
                continue
            out.append(dict(it))
        # Earliest best_before / planned_thaw_date first
        out.sort(key=lambda x: (x.get("best_before") or "9999-12-31", x.get("name") or ""))
        return out

    def get_upcoming_thaw_tasks(self, days_ahead: int = 7) -> list[dict[str, Any]]:
        today = date.today()
        cutoff = (today + timedelta(days=days_ahead)).isoformat()
        tasks: list[dict[str, Any]] = []
        for it in self.list_items():
            thaw = it.get("planned_thaw_date")
            use = it.get("planned_use_date")
            ref_date = thaw or use
            if ref_date and ref_date <= cutoff:
                tasks.append({
                    "id": it["id"],
                    "name": it["name"],
                    "quantity": it["quantity"],
                    "unit": it["unit"],
                    "portions": it.get("portions"),
                    "reserved_for": it.get("reserved_for"),
                    "planned_thaw_date": thaw,
                    "planned_use_date": use,
                    "due_today_or_overdue": ref_date <= today.isoformat(),
                })
        tasks.sort(key=lambda x: x.get("planned_thaw_date") or x.get("planned_use_date") or "9999-12-31")
        return tasks

    async def async_create_item(self, payload: dict[str, Any]) -> dict[str, Any]:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("Varenavn ('name') er påkrævet.")
        quantity = float(payload.get("quantity") or 1)
        if quantity <= 0:
            raise ValueError("Mængde ('quantity') skal være > 0.")
        unit = str(payload.get("unit") or "stk").strip()
        portions_raw = payload.get("portions")
        portions = int(portions_raw) if portions_raw is not None else None
        status = str(payload.get("status") or "available").strip().lower()
        if status not in FREEZER_STATUSES:
            raise ValueError(f"Ugyldig status '{status}'.")

        now = _now_iso()
        new_item: dict[str, Any] = {
            "id": str(payload.get("id") or "").strip() or uuid.uuid4().hex[:12],
            "name": name,
            "quantity": round(quantity, 3),
            "unit": unit,
            "portions": portions,
            "frozen_date": _clean_date(payload.get("frozen_date")) or date.today().isoformat(),
            "best_before": _clean_date(payload.get("best_before")),
            "status": status,
            "reserved_for": str(payload.get("reserved_for") or "").strip() or None,
            "planned_use_date": _clean_date(payload.get("planned_use_date")),
            "planned_thaw_date": _clean_date(payload.get("planned_thaw_date")),
            "notes": str(payload.get("notes") or "").strip() or None,
            "created_at": now,
            "updated_at": now,
        }
        async with self._lock:
            self._data.setdefault("items", []).append(new_item)
            await self._async_save()
        return dict(new_item)

    async def async_update_item(self, item_id: str, updates: dict[str, Any]) -> dict[str, Any] | None:
        async with self._lock:
            target = next((x for x in self._data.get("items", []) if x.get("id") == item_id), None)
            if target is None:
                return None
            if "status" in updates and updates["status"] is not None:
                st = str(updates["status"]).strip().lower()
                if st not in FREEZER_STATUSES:
                    raise ValueError(f"Ugyldig status '{st}'.")
                target["status"] = st
            for field in ("name", "unit", "reserved_for", "notes"):
                if field in updates:
                    val = updates[field]
                    target[field] = str(val).strip() if val not in (None, "") else None
            if "quantity" in updates and updates["quantity"] is not None:
                target["quantity"] = round(max(0.0, float(updates["quantity"])), 3)
            if "portions" in updates:
                target["portions"] = int(updates["portions"]) if updates["portions"] is not None else None
            for date_field in ("frozen_date", "best_before", "planned_use_date", "planned_thaw_date"):
                if date_field in updates:
                    target[date_field] = _clean_date(updates[date_field])
            target["updated_at"] = _now_iso()
            await self._async_save()
            return dict(target)

    async def async_reserve_item(
        self,
        item_id: str,
        meal: str,
        planned_use_date: str | None = None,
        planned_thaw_date: str | None = None,
    ) -> dict[str, Any]:
        """Reserve a freezer item for a specific meal; prevents double-booking."""
        async with self._lock:
            target = next((x for x in self._data.get("items", []) if x.get("id") == item_id), None)
            if target is None:
                raise ValueError(f"Fryservare '{item_id}' ikke fundet.")
            st = target.get("status", "available")
            if st == "consumed":
                raise ValueError(f"'{target['name']}' er allerede opbrugt.")
            if st == "reserved" and _normalize_dk(str(target.get("reserved_for") or "")) != _normalize_dk(meal):
                raise ValueError(
                    f"'{target['name']}' er allerede reserveret til '{target.get('reserved_for')}' "
                    f"({target.get('planned_use_date') or 'ukendt dato'}). Frigiv reservationen først."
                )

            use_d = _clean_date(planned_use_date)
            thaw_d = _clean_date(planned_thaw_date)
            if use_d and not thaw_d:
                thaw_d = (date.fromisoformat(use_d) - timedelta(days=1)).isoformat()

            target["status"] = "reserved"
            target["reserved_for"] = meal.strip()
            target["planned_use_date"] = use_d
            target["planned_thaw_date"] = thaw_d
            target["updated_at"] = _now_iso()
            await self._async_save()
            return dict(target)

    async def async_register_consumption(
        self,
        item_id: str,
        consumed_quantity: float | None = None,
        consumed_portions: int | None = None,
    ) -> dict[str, Any]:
        """Deduct confirmed consumption; supports partial consumption."""
        async with self._lock:
            target = next((x for x in self._data.get("items", []) if x.get("id") == item_id), None)
            if target is None:
                raise ValueError(f"Fryservare '{item_id}' ikke fundet.")

            cur_qty = float(target.get("quantity") or 0.0)
            cur_portions = target.get("portions")

            if consumed_quantity is None and consumed_portions is None:
                # Full consumption confirmed
                new_qty = 0.0
                new_portions = 0 if cur_portions is not None else None
            else:
                if consumed_quantity is not None:
                    new_qty = max(0.0, round(cur_qty - float(consumed_quantity), 3))
                else:
                    new_qty = cur_qty
                if cur_portions is not None and consumed_portions is not None:
                    new_portions = max(0, int(cur_portions) - int(consumed_portions))
                    if consumed_quantity is None and cur_portions > 0:
                        # Scale quantity proportionally when only portions were specified
                        ratio = new_portions / cur_portions
                        new_qty = round(cur_qty * ratio, 3)
                else:
                    new_portions = cur_portions

            target["quantity"] = new_qty
            target["portions"] = new_portions
            if new_qty <= 0 or (new_portions is not None and new_portions <= 0):
                target["quantity"] = 0.0
                target["status"] = "consumed"
                target["reserved_for"] = None
                target["planned_use_date"] = None
                target["planned_thaw_date"] = None
            else:
                target["status"] = "partially_consumed"
                # Keep or clear reservation? If partially consumed, clear active meal lock so remainder is free
                target["reserved_for"] = None
                target["planned_use_date"] = None
                target["planned_thaw_date"] = None

            target["updated_at"] = _now_iso()
            await self._async_save()
            return dict(target)


def get_freezer_manager(hass: Any) -> FreezerManager:
    """Get or lazily create the FreezerManager attached to hass.data."""
    domain_data = hass.data.setdefault("madplan", {})
    mgr = domain_data.get("freezer_manager")
    if mgr is None:
        mgr = FreezerManager(hass)
        domain_data["freezer_manager"] = mgr
    return mgr
