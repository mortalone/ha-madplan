"""Live weekly briefing builder for Madplan and REMA 1000."""

from __future__ import annotations

import asyncio
import datetime
import logging
from typing import Any

from homeassistant.core import HomeAssistant

from .buffer import get_buffer_manager
from .const import DOMAIN
from .cookbook import BASE_URL, async_get_cookbook, build_cookbook_index
from .freezer import CAPACITY_GUIDANCE, get_freezer_manager
from .recipes import async_get_stored_recipes, get_todays_recipe_from_data

_LOGGER = logging.getLogger(__name__)

_CACHED_BRIEFING: dict[str, Any] | None = None
_CACHE_TIMESTAMP: datetime.datetime | None = None
_CACHE_DAYS_AHEAD: int = 0
_CACHE_TTL = datetime.timedelta(minutes=2)
_FETCH_LOCK: asyncio.Lock | None = None


def invalidate_briefing_cache() -> None:
    """Invalidate cache when items are modified."""
    global _CACHE_TIMESTAMP, _CACHE_DAYS_AHEAD
    _CACHE_TIMESTAMP = None
    _CACHE_DAYS_AHEAD = 0


def compute_horizon_days(now: datetime.datetime, days_ahead: int = 28) -> int:
    """Return horizon length (clamped 7..60), extended through Sunday of the last week."""
    clamped = max(7, min(60, int(days_ahead)))
    end_dt = now + datetime.timedelta(days=clamped - 1)
    extra = 6 - end_dt.weekday()
    return min(60, clamped + extra)


def _find_coordinator(hass: HomeAssistant) -> Any | None:
    """Locate the MadplanCoordinator instance inside hass.data."""
    if DOMAIN in hass.data and isinstance(hass.data[DOMAIN], dict):
        for val in hass.data[DOMAIN].values():
            if hasattr(val, "data") and hasattr(val, "async_request_refresh"):
                return val
    return None

CALENDARS = [
    "calendar.webcal_app_quinyx_com_webcal_id_0522d9330dd20f48274897f77cad1c13",
    "calendar.webcal_app_quinyx_com_webcal_id_110e6dcba970bdf665a37998cd88b8cf",
    "calendar.fam_nyrup_hansen_dk",
    "calendar.dictes_kalender_events",
    "calendar.maltes_kalender_events",
    "calendar.siljes_kalender_events",
    "calendar.helligdage_i_danmark",
    "calendar.danmark",
]

FASTE_MAERKEDAGE = {
    "01-01": "Nytårsdag (Nem mad / burgere / pizza)",
    "02-14": "Valentinsdag",
    "06-05": "Grundlovsdag & Fars dag",
    "06-23": "Sankt Hans Aften (Grill / bålmad)",
    "10-31": "Halloween (Græskar / uhyggelig familiemad)",
    "11-10": "Mortensaften (Traditionelt and / andebryst med rødkål og brunede kartofler)",
    "12-23": "Lillejuleaften (Oplagt med risengrød)",
    "12-24": "Juleaften (And / flæskesteg / festmåltid)",
    "12-25": "1. Juledag",
    "12-26": "2. Juledag (Julefrokost)",
    "12-31": "Nytårsaften (Festmenu)",
}

WEEKDAYS_DA = [
    "Mandag",
    "Tirsdag",
    "Onsdag",
    "Torsdag",
    "Fredag",
    "Lørdag",
    "Søndag",
]


async def async_get_ugens_briefing(
    hass: HomeAssistant, force: bool = False, days_ahead: int = 28
) -> dict[str, Any]:
    """Fetch calendar events, todo items, rules, offers and live Google Doc with caching."""
    global _CACHED_BRIEFING, _CACHE_TIMESTAMP, _CACHE_DAYS_AHEAD, _FETCH_LOCK
    now = datetime.datetime.now()
    effective_days = compute_horizon_days(now, days_ahead)

    coordinator = _find_coordinator(hass)
    if coordinator and hasattr(coordinator, "async_refresh_google_doc"):
        try:
            doc_changed = await coordinator.async_refresh_google_doc(
                reason="briefing_force" if force else "briefing_request"
            )
            if doc_changed:
                force = True
        except Exception as doc_err:
            _LOGGER.warning("Kunne ikke tjekke Google Docs live ved briefing: %s", doc_err)

    def _build_cache_response() -> dict[str, Any]:
        res = dict(_CACHED_BRIEFING or {})
        res["cached"] = True
        if _CACHE_TIMESTAMP is not None:
            res["sidst_opdateret"] = _CACHE_TIMESTAMP.strftime("%H:%M:%S")
        cached_days = res.get("uge_oversigt") or []
        if len(cached_days) > effective_days:
            sliced = cached_days[:effective_days]
            res["uge_oversigt"] = sliced
            res["horisont_dage"] = len(sliced)
            if sliced:
                res["horisont_fra_dato"] = sliced[0].get("dato")
                res["horisont_til_dato"] = sliced[-1].get("dato")
        if coordinator and getattr(coordinator, "data", None):
            gd = dict(res.get("google_docs_madplan") or {})
            gd["google_doc_sidst_hentet"] = coordinator.data.get("google_doc_sidst_hentet")
            gd["google_doc_aendret_sidst"] = coordinator.data.get("google_doc_aendret_sidst")
            gd["google_doc_status"] = coordinator.data.get("google_doc_status")
            res["google_docs_madplan"] = gd
        return res

    if (
        not force
        and _CACHED_BRIEFING is not None
        and _CACHE_TIMESTAMP is not None
        and _CACHE_DAYS_AHEAD >= effective_days
    ):
        if datetime.datetime.now() - _CACHE_TIMESTAMP < _CACHE_TTL:
            return _build_cache_response()

    if _FETCH_LOCK is None:
        _FETCH_LOCK = asyncio.Lock()

    async with _FETCH_LOCK:
        if (
            not force
            and _CACHED_BRIEFING is not None
            and _CACHE_TIMESTAMP is not None
            and _CACHE_DAYS_AHEAD >= effective_days
        ):
            if datetime.datetime.now() - _CACHE_TIMESTAMP < _CACHE_TTL:
                return _build_cache_response()

        _LOGGER.info(
            "Opdaterer Madplan ugebriefing (%d dage frem) fra kalendere og REMA...",
            effective_days,
        )
        briefing = await _build_ugens_briefing(hass, days_ahead=effective_days)
        _CACHED_BRIEFING = briefing
        _CACHE_TIMESTAMP = datetime.datetime.now()
        _CACHE_DAYS_AHEAD = effective_days
        briefing["sidst_opdateret"] = _CACHE_TIMESTAMP.strftime("%H:%M:%S")
        return briefing


async def _build_ugens_briefing(
    hass: HomeAssistant, days_ahead: int = 28
) -> dict[str, Any]:
    """Fetch calendar events, todo items, rules and offers, then build briefing."""
    now = datetime.datetime.now()
    effective_days = compute_horizon_days(now, days_ahead)
    cur_m = now.month

    if cur_m in [12, 1, 2]:
        cur_season = "Vinter"
        cur_season_guide = (
            "Varm og mættende mad: simremad, fyldige supper, rodfrugter, gryderetter. "
            "I december: oplagt med risengrød og traditionel julehyggemad."
        )
    elif cur_m in [3, 4, 5]:
        cur_season = "Forår"
        cur_season_guide = (
            "Friske forårsgrøntsager, asparges, kylling, fisk og lettere retter."
        )
    elif cur_m in [6, 7, 8]:
        cur_season = "Sommer"
        cur_season_guide = (
            "Lette, friske retter der ikke er for tunge i varmen: grill, salater, koldskål, hurtig pasta."
        )
    else:
        cur_season = "Efterår"
        cur_season_guide = (
            "Efterårsvarme og råvarer i sæson: rodfrugter, kål, svampe, simreretter og supper. "
            "Husk faste efterårstraditioner som Mortensaften (and)."
        )

    # 1. Fetch calendar events covering the requested horizon (default 4 full weeks)
    cal_events_dict: dict[str, Any] = {}
    try:
        cal_res = await hass.services.async_call(
            "calendar",
            "get_events",
            {"duration": {"days": effective_days + 1}},
            target={"entity_id": CALENDARS},
            blocking=True,
            return_response=True,
        )
        if isinstance(cal_res, dict):
            cal_events_dict = cal_res.get("service_response") or cal_res
    except Exception as err:
        _LOGGER.warning("Kunne ikke hente kalenderbegivenheder til briefing: %s", err)

    # 2. Fetch REMA 1000 todo list items
    todo_items: list[dict[str, Any]] = []
    try:
        todo_res = await hass.services.async_call(
            "todo",
            "get_items",
            {"status": ["needs_action"]},
            target={"entity_id": "todo.middagsro_indkobsliste"},
            blocking=True,
            return_response=True,
        )
        if isinstance(todo_res, dict):
            s_res = todo_res.get("service_response") or todo_res
            todo_items = (
                s_res.get("todo.middagsro_indkobsliste", {}).get("items", [])
            )
    except Exception as err:
        _LOGGER.warning("Kunne ikke hente to-do varer til briefing: %s", err)

    # 3. Read custom rules from todo.familiens_madregler
    todo_rules: list[str] = []
    try:
        rules_res = await hass.services.async_call(
            "todo",
            "get_items",
            {"status": ["needs_action"]},
            target={"entity_id": "todo.familiens_madregler"},
            blocking=True,
            return_response=True,
        )
        if isinstance(rules_res, dict):
            s_res = rules_res.get("service_response") or rules_res
            items = (
                s_res.get("todo.familiens_madregler", {}).get("items", [])
                if isinstance(s_res, dict)
                else []
            )
            todo_rules = [i.get("summary") for i in items if i.get("summary")]
    except Exception as err:
        _LOGGER.warning("Kunne ikke hente regler fra todo.familiens_madregler: %s", err)

    def _get_helper(entity_id: str, default: str) -> str:
        state = hass.states.get(entity_id)
        if state and state.state not in ["unknown", "unavailable", ""]:
            return state.state
        return default

    regler = {
        "brugerens_aktive_regler": todo_rules,
        "jacob_kok": _get_helper(
            "input_text.regel_jacob_kok", "Enkle hverdagsretter, max 30-40 minutter"
        ),
        "lotte_kok": _get_helper(
            "input_text.regel_lotte_kok", "Frie kulinariske tøjler"
        ),
        "ungerne_alene": _get_helper(
            "input_text.regel_ungerne_alene",
            "Nem mad (f.eks. færdige pizzabunde) eller forskudt restemad",
        ),
        "weekend_fredag": _get_helper(
            "input_text.regel_weekendmad",
            "Fredag hyggemad (pizza/burger/tacos), lør/søn god steg eller simremad",
        ),
        "weekend_loerdag_soendag": _get_helper(
            "input_text.regel_weekendmad",
            "Fredag hyggemad (pizza/burger/tacos), lør/søn god steg eller simremad",
        ),
        "tilbud_inspiration": "Kig efter ugens tilbud og lad dem inspirere ugens kød og råvarer, men lad ikke planen være 100% dikteret af tilbud.",
        "butiksprioritering_tilbud": "Lokale butikker prioriteres ALTID først (REMA 1000 altid nr. 1, derefter Netto og SuperBrugsen). Herefter baseret på afstand: Meny (Maribo), Føtex, Kvickly og til sidst SPAR. Hvis lokale butikker har varen på tilbud, skal tilbud fra fjernere butikker IKKE foreslås.",
        "inspiration_google_doc": "Hent gerne inspiration i alle de retter, der er skrevet i Google Docs dokumentet gennem årene (familiens gennemprøvede livretter).",
        "nye_spaendende_retter": "Foreslå også meget gerne nye, spændende retter udefra, som er varierede og passer til familiens smag, sæson og køkkenniveau.",
        "ingen_gentagelser_paa_ugen": "Ingen to ens retter på en uge, MEDMINDRE der planlægges store portioner, som kan spises dagen efter eller forskudt med en dag imellem (f.eks. til dage hvor ungerne er alene hjemme).",
        "holdbarhed_og_koedsekvens": (
            "INTELLIGENT KØD- OG HOLDBARHEDSRÆKKEFØLGE: Fersk kød med kort holdbarhed (hakket oksekød, hakket svinekød, fersk kylling, fersk fisk og sart grønt) SKAL som udgangspunkt placeres på ugens første dage (f.eks. man-tirs-ons efter indkøb). "
            "Retter mod slutningen af ugen (tors-søn) skal som standard baseres på råvarer med lang holdbarhed (røget/saltet kød som pølser/bacon, simremad, æggekage, tærte, dåse/tørvarer, frostvarer) eller restedage. "
            "HYBRID OVERRULE: Hvis familien ønsker fersk kød/fisk torsdag-søndag, skal assistenten acceptere det, men SKAL give en venlig advarsel i chatten: "
            "'⚠️ Bemærk: [Kød] til [Ugedag] udløber inden da, hvis I handler alt ind i starten af ugen. Anbefaling: Læg det i fryseren ved hjemkomst, ELLER tag et lille 5-minutters supplerings-indkøb torsdag/fredag.' "
            "REMA 1000 LISTE: Varenavne sendt til REMA 1000 appen må ALDRIG indeholde advarsler eller dato-tekst, da det ødelægger REMA's katalogmatch og Scan Selv. Varenavne i REMA skal være rene; råd om frys/supplering gives i chatten."
        ),
        "rotation_uger": 4,
    }

    favoritter = {
        "aeg": "Skrabeæg 10 stk (str. M/L)",
        "floedekartofler": "Hjemmelavede med rigtige kartofler og piskefløde 36%",
        "maelk": "Arla Økologisk Skummetmælk 0,1%",
        "paalaeg": "Pålækker (rullepølse, hamburgerryg)",
        "ris": "Langk. Øko Jasminris",
        "rugbroed": "Mørkt solsikkerugbrød eller Schulstad Barbaras",
        "smoer": "Lurpak Saltet Smør",
        "tomater": "REMA 1000 Økologiske Hakkede Tomater (gerne 3 dåser til kødsovs)",
    }

    genkoeb_radar = {
        "husholdning_3_5_uger": _get_helper(
            "input_text.radar_husholdning_3_5_uger",
            "Opvasketabs, bagepapir, fryseposer (3L/4L), stanniol, køkkenrulle, toiletpapir",
        ),
        "pleje_3_5_uger": _get_helper(
            "input_text.radar_pleje_3_5_uger",
            "Tandstikker m/tandtråd, tandpasta, trusseindlæg/bind, håndsæbe, shampoo",
        ),
        "drikkevarer": _get_helper(
            "input_text.radar_drikkevarer",
            "1664 Blanc, Pepsi Max",
        ),
        "ugentlig_basis": "Skummetmælk, rugbrød, smør, pålæg, æg, frugt/gnavegrønt",
    }

    # 4. Read best offers from sensors (split into active now and upcoming)
    def _store_rank(store_name: str) -> int:
        s = (store_name or "").lower().strip()
        if "rema" in s:
            return 1
        if "netto" in s:
            return 2
        if "superbrugsen" in s or "super brugsen" in s or "brugsen" in s:
            return 3
        if "meny" in s:
            return 4
        if "føtex" in s or "fotex" in s:
            return 5
        if "kvickly" in s:
            return 6
        if "spar" in s:
            return 7
        return 99

    def _pick_best_by_store_priority(offers_list: list[dict[str, Any]]) -> dict[str, Any] | None:
        if not offers_list:
            return None
        # Tier 1: Local (REMA 1000, Netto, SuperBrugsen)
        # Tier 2: Meny Maribo
        # Tier 3: Føtex, Kvickly, SPAR and others
        tier1 = [o for o in offers_list if _store_rank(o.get("store", "")) <= 3]
        tier2 = [o for o in offers_list if _store_rank(o.get("store", "")) == 4]
        tier3 = [o for o in offers_list if _store_rank(o.get("store", "")) > 4]

        candidates = tier1 if tier1 else (tier2 if tier2 else tier3)
        return min(candidates, key=lambda x: (_store_rank(x.get("store", "")), x.get("price", 9999)))

    def _get_best_offer(sensor_id: str) -> dict[str, Any] | None:
        state = hass.states.get(sensor_id)
        if not state:
            return None
        offers = state.attributes.get("offers") or []
        now_dt = datetime.datetime.now(datetime.timezone.utc)
        active_list = []
        upcoming_list = []
        for o in offers:
            rf = o.get("run_from")
            rt = o.get("run_till")
            try:
                f_dt = datetime.datetime.fromisoformat(rf.replace("Z", "+00:00")) if rf else None
                t_dt = datetime.datetime.fromisoformat(rt.replace("Z", "+00:00")) if rt else None
            except Exception:
                f_dt, t_dt = None, None
            if f_dt and t_dt:
                if f_dt <= now_dt <= t_dt:
                    active_list.append(o)
                elif f_dt > now_dt:
                    upcoming_list.append(o)

        best_act = _pick_best_by_store_priority(active_list)
        best_up = _pick_best_by_store_priority(upcoming_list)

        result: dict[str, Any] = {}
        if best_act:
            result["aktivt_nu"] = {
                "butik": best_act.get("store"),
                "navn": best_act.get("heading"),
                "pris": best_act.get("price"),
                "enhed": best_act.get("description"),
                "udlober": best_act.get("run_till", "")[:10] if best_act.get("run_till") else "",
            }
        if best_up:
            result["kommende"] = {
                "butik": best_up.get("store"),
                "navn": best_up.get("heading"),
                "pris": best_up.get("price"),
                "enhed": best_up.get("description"),
                "gaelder_fra": best_up.get("run_from", "")[:10] if best_up.get("run_from") else "",
                "udlober": best_up.get("run_till", "")[:10] if best_up.get("run_till") else "",
            }
        if not result and state.attributes.get("best_offer"):
            result["best_offer"] = state.attributes.get("best_offer")
        return result

    ugens_bedste_tilbud = {
        "lurpak": _get_best_offer("sensor.tilbud_lurpak"),
        "hakket_oksekod": _get_best_offer("sensor.tilbud_hakket_oksekod"),
        "kyllingebryst": _get_best_offer("sensor.tilbud_kyllingebryst"),
        "pepsi_max": _get_best_offer("sensor.tilbud_pepsi_max"),
        "blanc_1664": _get_best_offer("sensor.tilbud_1664_blanc"),
    }

    # 5. Extract events for individual calendars
    lotte_cal = "calendar.webcal_app_quinyx_com_webcal_id_0522d9330dd20f48274897f77cad1c13"
    jacob_cal = "calendar.webcal_app_quinyx_com_webcal_id_110e6dcba970bdf665a37998cd88b8cf"
    fam_cal = "calendar.fam_nyrup_hansen_dk"
    dicte_cal = "calendar.dictes_kalender_events"
    malte_cal = "calendar.maltes_kalender_events"
    silje_cal = "calendar.siljes_kalender_events"
    hol_cal = "calendar.helligdage_i_danmark"
    dnk_cal = "calendar.danmark"

    l_events = cal_events_dict.get(lotte_cal, {}).get("events", [])
    j_events = cal_events_dict.get(jacob_cal, {}).get("events", [])
    f_events = cal_events_dict.get(fam_cal, {}).get("events", [])
    d_events = cal_events_dict.get(dicte_cal, {}).get("events", [])
    m_events = cal_events_dict.get(malte_cal, {}).get("events", [])
    s_events = cal_events_dict.get(silje_cal, {}).get("events", [])
    h_events = cal_events_dict.get(hol_cal, {}).get("events", []) + cal_events_dict.get(dnk_cal, {}).get("events", [])

    # 6. Build day-by-day overview for today, tomorrow, and entire upcoming week (through Sunday)
    def _extract_dt(raw: Any) -> tuple[str, str, datetime.datetime | None, bool]:
        if isinstance(raw, dict):
            raw_str = str(raw.get("dateTime") or raw.get("date") or "").strip()
        else:
            raw_str = str(raw or "").strip()
        if not raw_str:
            return "", "", None, False
        if len(raw_str) == 10 and "T" not in raw_str:
            return raw_str, "", None, True
        try:
            dt_val = datetime.datetime.fromisoformat(raw_str)
            if dt_val.tzinfo is not None:
                dt_val = dt_val.astimezone().replace(tzinfo=None)
            return dt_val.strftime("%Y-%m-%d"), dt_val.strftime("%H:%M"), dt_val, False
        except ValueError:
            return raw_str[:10], raw_str[11:16] if len(raw_str) >= 16 else "", None, False

    def _event_matches_date(ev: dict[str, Any], target_date: str) -> tuple[bool, str, str, bool]:
        s_date, s_time, s_dt, s_all_day = _extract_dt(ev.get("start"))
        e_date, e_time, e_dt, _ = _extract_dt(ev.get("end"))
        if not s_date:
            return False, "", "", False
        if s_all_day:
            if e_date and e_date > s_date:
                matched = s_date <= target_date < e_date
            else:
                matched = s_date == target_date
            return matched, "Heldag", "Heldag", True

        if s_dt and e_dt:
            day_start = datetime.datetime.strptime(target_date, "%Y-%m-%d")
            day_end = day_start + datetime.timedelta(days=1)
            if not (s_dt < day_end and e_dt > day_start):
                return False, "", "", False
            # Overnight event ending early morning (e.g. Quinyx Fridøgn 08:00-08:00) belongs to start day
            if s_date < target_date and e_date == target_date and e_time <= "09:00":
                return False, "", "", False
            eff_start = s_time if s_date == target_date else "00:00"
            eff_end = e_time if e_date == target_date else "23:59"
            return True, eff_start, eff_end, False

        matched = s_date <= target_date <= (e_date or s_date)
        return matched, s_time, e_time, False

    def _analyze_parent_shift(
        events: list[dict[str, Any]], target_date: str, default_loc: str
    ) -> tuple[bool, str, str]:
        shifts: list[tuple[bool, str, str, str]] = []
        has_fridogn = False
        for ev in events:
            matched, s_time, e_time, is_all_day = _event_matches_date(ev, target_date)
            if not matched:
                continue
            summary = str(ev.get("summary", "")).lower()
            desc = str(ev.get("description", "")).lower()
            if "fridøgn" in summary or "fridøgn" in desc:
                has_fridogn = True
                continue
            loc = ev.get("location") or default_loc
            time_span = "heldag" if is_all_day else f"{s_time}-{e_time}"
            if is_all_day or e_time > "19:00":
                shifts.append((True, e_time or "23:59", f"Arbejde {time_span} ({loc}) – spiser på arbejde", "spiser_paa_arbejde"))
            elif e_time > "16:30":
                shifts.append((True, e_time, f"Arbejde {time_span} ({loc}) – kommer sent hjem til aftensmad", "sen_hjemkomst"))
            else:
                shifts.append((False, e_time, f"Arbejde/møde {time_span} ({loc}) – hjemme til aften", "hjemme_til_aften"))

        if shifts:
            shifts.sort(key=lambda x: (x[0], x[1]), reverse=True)
            top = shifts[0]
            return top[0], " / ".join(s[2] for s in shifts), top[3]
        if has_fridogn:
            return False, "Planlagt fridøgn (hjemme)", "hjemme"
        return False, "Fri / hjemme", "hjemme"

    days: list[dict[str, Any]] = []
    for i in range(0, effective_days):
        target_dt = now + datetime.timedelta(days=i)
        target_date = target_dt.strftime("%Y-%m-%d")
        target_md = target_dt.strftime("%m-%d")
        day_name = WEEKDAYS_DA[target_dt.weekday()]
        day_week = target_dt.isocalendar().week

        ns_l_work, ns_l_desc, l_status = _analyze_parent_shift(l_events, target_date, "Toreby")
        ns_j_work, ns_j_desc, j_status = _analyze_parent_shift(j_events, target_date, "Sølyst")

        # Kids & family events (with timestamps, owner, location & dinner-overlap flag)
        seen_ev: dict[tuple[str, str, str], dict[str, Any]] = {}
        named_cals = [
            ("Fælles", f_events),
            ("Dicte", d_events),
            ("Malte", m_events),
            ("Silje", s_events),
        ]
        for owner, ev_list in named_cals:
            for ev in ev_list:
                matched, s_time, e_time, is_all_day = _event_matches_date(ev, target_date)
                if not matched:
                    continue
                summary = str(ev.get("summary") or "").strip()
                if not summary:
                    continue
                loc = str(ev.get("location") or "").strip()
                key = (summary.lower(), s_time, e_time)
                overlaps_dinner = is_all_day or (e_time >= "16:30" and s_time <= "21:30")
                entry = {
                    "hvem": owner,
                    "titel": summary,
                    "start": s_time,
                    "slut": e_time,
                    "heldag": is_all_day,
                    "sted": loc or None,
                    "paavirker_aftensmad": overlaps_dinner,
                }
                # Prefer specific child owner over generic 'Fælles' when mirrored
                if key not in seen_ev or (seen_ev[key]["hvem"] == "Fælles" and owner != "Fælles"):
                    seen_ev[key] = entry

        aftaler_detaljer = sorted(
            seen_ev.values(),
            key=lambda x: ("00:00" if x["heldag"] else x["start"], x["titel"]),
        )
        kids_events: list[str] = []
        dinner_impact_count = 0
        for item in aftaler_detaljer:
            t_label = "Heldag" if item["heldag"] else f"{item['start']}-{item['slut']}"
            parts = [f"{t_label} | {item['titel']}"]
            if item["sted"]:
                parts.append(f"({item['sted']})")
            if item["hvem"] != "Fælles" and item["hvem"].lower() not in item["titel"].lower():
                parts.append(f"[{item['hvem']}]")
            if item["paavirker_aftensmad"]:
                dinner_impact_count += 1
                parts.append("⚠️ Overlapper spisetid/aften")
            kids_events.append(" ".join(parts))

        # Holidays & special occasions
        hol_name = FASTE_MAERKEDAGE.get(target_md)
        if not hol_name:
            for ev in h_events:
                matched, _, _, _ = _event_matches_date(ev, target_date)
                if matched:
                    hol_name = ev.get("summary")
                    break
        if target_dt.month == 12 and not hol_name and target_dt.weekday() in [4, 5, 6]:
            hol_name = "December julehygge (oplagt til risengrød)"

        # Cook logic
        if ns_l_work and ns_j_work:
            cook = "Ungerne alene / Færdigret"
            guideline = regler["ungerne_alene"]
        elif ns_l_work and not ns_j_work:
            cook = "Jacob"
            guideline = regler["jacob_kok"]
        elif not ns_l_work and ns_j_work:
            cook = "Lotte"
            guideline = regler["lotte_kok"]
        else:
            cook = "Lotte eller Jacob (begge hjemme)"
            if target_dt.weekday() == 4:
                guideline = regler["weekend_fredag"]
            elif target_dt.weekday() in [5, 6]:
                guideline = regler["weekend_loerdag_soendag"]
            else:
                guideline = "Begge er hjemme. Frie tøjler eller hyggelig familiemad."

        if hol_name:
            guideline += f" [MÆRKEDAG]: {hol_name}"

        # Estimate home-for-dinner summary note
        status_notes: list[str] = []
        if l_status == "spiser_paa_arbejde":
            status_notes.append("Lotte på arbejde (spiser ude)")
        elif l_status == "sen_hjemkomst":
            status_notes.append("Lotte kommer sent hjem fra arbejde")
        if j_status == "spiser_paa_arbejde":
            status_notes.append("Jacob på arbejde (spiser ude)")
        elif j_status == "sen_hjemkomst":
            status_notes.append("Jacob kommer sent hjem fra arbejde")
        if dinner_impact_count > 0:
            status_notes.append(f"{dinner_impact_count} aftale(r) overlapper spisetid/aften (tjek om nogen spiser ude eller kommer sent hjem)")
        spisende_note = (
            "; ".join(status_notes)
            if status_notes
            else "Alle 5 forventes hjemme til normal spisetid (ca. kl. 18:00)"
        )

        days.append({
            "dato": target_date,
            "uge": day_week,
            "ugedag": day_name,
            "lotte": ns_l_desc,
            "jacob": ns_j_desc,
            "boern_og_faelles": kids_events if kids_events else "Ingen særlige planer",
            "aftaler_detaljer": aftaler_detaljer,
            "spisende_status": spisende_note,
            "maerkedag": hol_name,
            "kok": cook,
            "anbefaling": guideline,
        })

    mangler = [i.get("summary") for i in todo_items if i.get("summary")]

    # 7. Fetch Google Docs meal plan & full history from coordinator / sensor
    doc_state = hass.states.get("sensor.madplan_dagens_ret")
    coordinator = _find_coordinator(hass)

    history_preview = ""
    persistent_history = {}
    doc_last_fetched = None
    doc_last_changed = None
    doc_status = None
    if coordinator and coordinator.data:
        history_preview = coordinator.data.get("raw_text_preview", "")
        persistent_history = coordinator.data.get("persistent_history", {})
        doc_last_fetched = coordinator.data.get("google_doc_sidst_hentet")
        doc_last_changed = coordinator.data.get("google_doc_aendret_sidst")
        doc_status = coordinator.data.get("google_doc_status")
    elif doc_state:
        history_preview = doc_state.attributes.get("preview", "")
        persistent_history = doc_state.attributes.get("persistent_history", {})
        doc_last_fetched = doc_state.attributes.get("google_doc_sidst_hentet")
        doc_last_changed = doc_state.attributes.get("google_doc_aendret_sidst")
        doc_status = doc_state.attributes.get("google_doc_status")

    google_doc_data: dict[str, Any] = {}
    if doc_state:
        attrs = doc_state.attributes
        google_doc_data = {
            "dagens_ret": doc_state.state,
            "dagens_kok": attrs.get("dagens_kok"),
            "dagens_note": attrs.get("dagens_note"),
            "aktuel_uge_nummer": attrs.get("uge"),
            "ugens_madplan": attrs.get("ugens_madplan", []),
            "naeste_uge_nummer": attrs.get("naeste_uge_nummer"),
            "naeste_uges_madplan": attrs.get("naeste_uges_madplan", []),
            "google_doc_url": attrs.get("google_doc_url"),
            "google_doc_sidst_hentet": doc_last_fetched,
            "google_doc_aendret_sidst": doc_last_changed,
            "google_doc_status": doc_status,
            "google_doc_raat_indhold": history_preview,
            "persistent_madhistorik": persistent_history,
        }

    # 8. Fetch stored weekly recipes & today's recipe
    ugens_opskrifter: list[dict[str, Any]] = []
    dagens_opskrift: dict[str, Any] | None = None
    try:
        recipes_data = await async_get_stored_recipes(hass)
        ugens_opskrifter = recipes_data.get("current_week", {}).get("opskrifter", [])
        dagens_opskrift = get_todays_recipe_from_data(
            recipes_data, today_dt=now, dish_name_hint=doc_state.state if doc_state else None
        )
    except Exception as r_err:
        _LOGGER.debug("Kunne ikke hente gemte opskrifter i briefing: %s", r_err)

    # 9. Fetch cookbook inspiration (season-smart faceted index)
    kogebog_nye: list[dict[str, Any]] = []
    kogebog_favoritter: list[dict[str, Any]] = []
    kogebog_indeks: dict[str, Any] = {}
    uden_for_saeson_antal = 0
    try:
        cb_data = await async_get_cookbook(hass)
        all_cb = cb_data.get("opskrifter", [])
        kogebog_indeks = build_cookbook_index(all_cb)

        def _compact_cb(r: dict[str, Any]) -> dict[str, Any]:
            item: dict[str, Any] = {
                "id": r.get("id"),
                "titel": r.get("titel"),
                "protein": r.get("protein"),
                "rettype": r.get("rettype"),
                "saeson": r.get("saeson", ["Helårs"]),
                "egenskaber": r.get("egenskaber", []),
                "tid_minutter": r.get("tid_minutter"),
                "kok": r.get("kok"),
                "url": r.get("url"),
            }
            if r.get("rating") is not None:
                item["rating"] = r.get("rating")
            if r.get("noter"):
                item["noter"] = str(r.get("noter"))[:160]
            return item

        def _matches_season(r: dict[str, Any]) -> bool:
            saes = [s.lower() for s in (r.get("saeson") or ["Helårs"])]
            return cur_season.lower() in saes or "helårs" in saes

        in_season = [r for r in all_cb if _matches_season(r)]
        uden_for_saeson_antal = len(all_cb) - len(in_season)

        # Put exact season matches (e.g. 'Vinter') ahead of 'Helårs'
        in_season.sort(
            key=lambda r: (
                0 if cur_season.lower() in [s.lower() for s in (r.get("saeson") or [])] else 1,
                -(r.get("rating") or 0),
                str(r.get("titel") or "").lower(),
            )
        )

        kogebog_nye = [
            _compact_cb(r)
            for r in in_season
            if r.get("status") == "skal_proeves"
        ][:20]
        kogebog_favoritter = [
            _compact_cb(r)
            for r in in_season
            if r.get("status") == "afproevet" and (r.get("rating") or 0) >= 4
        ][:20]
    except Exception as cb_err:
        _LOGGER.debug("Kunne ikke hente kogebog i briefing: %s", cb_err)

    return {
        "status": "success",
        "standard_personer": 5,
        "saeson": cur_season,
        "saeson_retningslinjer": cur_season_guide,
        "regler": regler,
        "familie_favoritter": favoritter,
        "genkoeb_radar": genkoeb_radar,
        "dagens_opskrift": dagens_opskrift,
        "ugens_opskrifter": ugens_opskrifter,
        "kogebog_inspiration": {
            "kogebog_url": f"{BASE_URL}/index.html",
            "aktuel_saeson": cur_season,
            "indeks": kogebog_indeks,
            "nye_til_afprovning": kogebog_nye,
            "top_favoritter": kogebog_favoritter,
            "uden_for_saeson_antal": uden_for_saeson_antal,
            "tip": (
                f"Listen ovenfor er automatisk prioriteret til {cur_season} + Helårs. "
                "Brug 'hentKogebog' med filtre (protein, rettype, saeson, egenskab, tag, sogning, max_tid) "
                "hvis familien ønsker særlige retter eller vil se opskrifter uden for sæsonen."
            ),
        },
        "aktuel_rema_indkobsliste": {
            "mangler_at_kobe": mangler,
            "antal_mangler": len(mangler),
        },
        "indkoebsbuffer": {
            "udskudte_indkoeb": get_buffer_manager(hass).list_items(status="deferred"),
            "manglende_indkoeb": get_buffer_manager(hass).list_items(status="unavailable"),
            "fejlede_produktmatches": get_buffer_manager(hass).list_items(status="unmatched"),
            "afventende": get_buffer_manager(hass).list_items(status="pending"),
        },
        "fryserlager": {
            "beholdning": get_freezer_manager(hass).list_items(),
            "reserverede_frostvarer": get_freezer_manager(hass).list_items(status="reserved"),
            "kommende_optoeningsopgaver": get_freezer_manager(hass).get_upcoming_thaw_tasks(),
        },
        "frysekapacitet": {
            "niveau": get_freezer_manager(hass).capacity,
            "vejledning": CAPACITY_GUIDANCE.get(get_freezer_manager(hass).capacity, ""),
        },
        "ugens_bedste_tilbud": ugens_bedste_tilbud,
        "butiks_strategi": {
            "primaer": "REMA 1000",
            "lokale_alternativer": ["Netto", "MENY (Meny Rønnede)", "Lidl"],
            "princip": (
                "Saml det primære indkøb i REMA. Hvis der er markante besparelser eller specialvarer "
                "i lokale butikker (f.eks. smørtilbud eller pizzabunde i Netto, fersk fisk/suppe i Meny), "
                "fremhæv det i chatten og tilføj varen til REMA-listen som en uspecificeret note med butiksnavn."
            ),
        },
        "google_docs_madplan": google_doc_data,
        "historik_seneste_fire_uger": history_preview,
        "madplan_historik_og_dokument": history_preview,
        "horisont_dage": len(days),
        "horisont_fra_dato": days[0]["dato"] if days else None,
        "horisont_til_dato": days[-1]["dato"] if days else None,
        "uge_oversigt": days,
    }
