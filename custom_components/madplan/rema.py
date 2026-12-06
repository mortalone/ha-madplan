"""Generic REMA 1000 product matching, quantity parsing, and read-back verification.

Designed to work dynamically against Middagsro's live catalog search
(`middagsro.search_products`), explicit item addition (`middagsro.add_items`),
and `todo.middagsro_indkobsliste` without hardcoded product pairs or brands.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import logging
import re
from typing import Any

_LOGGER = logging.getLogger(__name__)

REMA_TODO_ENTITY = "todo.middagsro_indkobsliste"
MIDDAGSRO_DOMAIN = "middagsro"
MIN_MATCH_CONFIDENCE = 0.65

_UNIT_MAP: dict[str, str] = {
    "g": "g",
    "gr": "g",
    "gram": "g",
    "kg": "kg",
    "kilo": "kg",
    "ml": "ml",
    "cl": "cl",
    "dl": "dl",
    "l": "l",
    "liter": "l",
    "stk": "stk",
    "styk": "stk",
    "stykker": "stk",
    "pk": "pk",
    "pakke": "pk",
    "pakker": "pk",
    "pose": "pose",
    "poser": "pose",
    "flaske": "flaske",
    "flasker": "flaske",
    "dåse": "dåse",
    "dåser": "dåse",
    "daase": "dåse",
    "daaser": "dåse",
    "glas": "glas",
    "bæger": "bæger",
    "bægre": "bæger",
    "bakke": "bakke",
    "bakker": "bakke",
    "bundt": "bundt",
    "rulle": "rulle",
    "ruller": "rulle",
}

_SIZE_UNITS = "g|gr|gram|kg|kilo|ml|cl|dl|l|liter"
_COUNT_UNITS = (
    "stk|styk|stykker|pk|pakke|pakker|pose|poser|flaske|flasker|"
    "dåse|dåser|daase|daaser|glas|bæger|bægre|bakke|bakker|bundt|rulle|ruller"
)
_ALL_UNITS = f"{_SIZE_UNITS}|{_COUNT_UNITS}"

_DANISH_STOPWORDS = frozenset({
    "i", "på", "med", "af", "til", "fra", "og", "eller", "à", "a", "ca", "en", "et",
})

_ORGANIC_WORDS = frozenset({"øko", "økologisk", "økologiske", "oko", "okologisk", "okologiske"})

# Regex patterns for parsing free-text grocery items
_NUMBER_TOKEN = r"(\d+(?:[.,]\d+)?)"
_MULT_SEP = r"[x×*]"

# E.g. "3 x 400 g", "2 x 1,5 l", "3 x 500 ml"
_RE_MULT_WITH_SIZE = re.compile(
    rf"^\s*(\d+)\s*{_MULT_SEP}\s*{_NUMBER_TOKEN}\s*({_SIZE_UNITS})\b\.?\s*(.*)$",
    re.IGNORECASE,
)
# E.g. "3 x", "2 ×", "3x", "2 stk.", "1 pose à 500 g", "1 flaske"
_RE_PREFIX_MULT = re.compile(
    rf"^\s*(\d+)\s*(?:{_MULT_SEP}|(?:{_COUNT_UNITS})\.?(?:\s+[àa]\s*{_NUMBER_TOKEN}\s*({_SIZE_UNITS})\.?)?)\s+(.+)$",
    re.IGNORECASE,
)
# Glued prefix: "3xæg"
_RE_GLUED_MULT = re.compile(r"^\s*(\d+)\s*[x×*](\S.*)$", re.IGNORECASE)
# Plain leading count: "3 æg" (avoid matching "500 g mel" or "36% ...")
_RE_PLAIN_LEADING_COUNT = re.compile(r"^\s*(\d+)\s+(?![%.,])(\S.*)$")
# Suffix after separator: " – 3 x 400 g", " - 2 stk.", " – 1 pose à 500 g", " – 500 g"
# Require whitespace around ASCII '-' so hyphenated words like "Karl Johan-svampe" are not split.
_RE_TRAILING_SPEC_SEP = re.compile(
    r"^(.*?)(?:\s*[–—]\s*|\s+-\s+)(.+)$",
)
# Trailing size without dash: "Friland økologisk julemedister 400 g", "Brunede kartofler på glas 500 g"
_RE_TRAILING_SIZE = re.compile(
    rf"^(.*?)\s+{_NUMBER_TOKEN}\s*({_SIZE_UNITS})\.?\s*$",
    re.IGNORECASE,
)
# Trailing count without dash: "Flutes 2 stk."
_RE_TRAILING_COUNT = re.compile(
    rf"^(.*?)\s+(\d+)\s*({_COUNT_UNITS})\.?\s*$",
    re.IGNORECASE,
)
# Size expression anywhere in underline: "425 GR. / REMA 1000" -> (425.0, "g")
_RE_UNDERLINE_SIZE = re.compile(
    rf"\b{_NUMBER_TOKEN}\s*({_SIZE_UNITS})\b",
    re.IGNORECASE,
)
# Todo item summary prefix from middagsro/todo.py: "3 × KARTOFLER I GLAS"
_RE_TODO_SUMMARY = re.compile(r"^\s*(\d+)\s*[×x]\s*(.+)$")


@dataclass(slots=True)
class ParsedItem:
    """Normalized representation of a requested grocery item."""

    raw_input: Any
    name: str
    search_query: str
    quantity: int = 1
    brand: str | None = None
    package_size: float | None = None
    package_unit: str | None = None
    product_id: int | None = None
    force_free_text: bool = False
    organic_requested: bool = False


@dataclass(slots=True)
class CandidateScore:
    """Scoring breakdown for a single REMA catalog candidate."""

    product_id: int
    name: str
    underline: str | None
    category: str | None
    department: str | None
    price: float | None
    score: float
    matched_tokens: list[str] = field(default_factory=list)
    missing_tokens: list[str] = field(default_factory=list)
    brand_verified: bool | None = None
    package_note: str | None = None
    reason: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _norm_unit(unit: str | None) -> str | None:
    if not unit:
        return None
    return _UNIT_MAP.get(unit.strip().lower().rstrip("."), unit.strip().lower())


def _to_base_size(value: float | None, unit: str | None) -> tuple[float | None, str | None]:
    """Convert g/kg to grams and ml/cl/dl/l to milliliters for comparison."""
    if value is None or unit is None:
        return value, unit
    u = _norm_unit(unit)
    if u == "kg":
        return value * 1000.0, "g"
    if u == "g":
        return value, "g"
    if u == "l":
        return value * 1000.0, "ml"
    if u == "dl":
        return value * 100.0, "ml"
    if u == "cl":
        return value * 10.0, "ml"
    if u == "ml":
        return value, "ml"
    return value, u


def _parse_float(raw: str) -> float:
    return float(raw.replace(",", "."))


def _parse_spec_fragment(spec: str) -> tuple[int | None, float | None, str | None, bool]:
    """Parse a quantity/package spec fragment like '3 x 400 g', '1 pose à 500 g', '2 stk.', '500 g'.

    Returns (quantity, package_size, package_unit, matched_completely).
    """
    s = spec.strip()
    if not s:
        return None, None, None, False

    # 1. "3 x 400 g" / "2 x 1,5 l"
    m = _RE_MULT_WITH_SIZE.match(s)
    if m and not m.group(4).strip():
        return max(1, int(m.group(1))), _parse_float(m.group(2)), _norm_unit(m.group(3)), True

    # 2. "1 pose à 500 g" / "2 stk." / "1 flaske" / "1 liter"
    m_count_size = re.match(
        rf"^\s*(\d+)\s*(?:{_COUNT_UNITS})\.?(?:\s+[àa]\s*{_NUMBER_TOKEN}\s*({_SIZE_UNITS})\.?)?\s*$",
        s,
        re.IGNORECASE,
    )
    if m_count_size:
        qty = max(1, int(m_count_size.group(1)))
        if m_count_size.group(2) and m_count_size.group(3):
            return qty, _parse_float(m_count_size.group(2)), _norm_unit(m_count_size.group(3)), True
        unit_m = re.search(rf"({_COUNT_UNITS})", s, re.IGNORECASE)
        return qty, None, _norm_unit(unit_m.group(1)) if unit_m else "stk", True

    # 3. "1 liter" / "500 g" / "1 kg" (single package size, quantity = 1)
    m_size = re.match(rf"^\s*{_NUMBER_TOKEN}\s*({_SIZE_UNITS})\.?\s*$", s, re.IGNORECASE)
    if m_size:
        return 1, _parse_float(m_size.group(1)), _norm_unit(m_size.group(2)), True

    # 4. "3 x" / "3 stk"
    m_mult_only = re.match(rf"^\s*(\d+)\s*{_MULT_SEP}\s*$", s, re.IGNORECASE)
    if m_mult_only:
        return max(1, int(m_mult_only.group(1))), None, None, True

    return None, None, None, False


def parse_item_input(raw: Any) -> ParsedItem:
    """Parse either a structured dict or a free-text item string into ParsedItem."""
    if isinstance(raw, dict):
        name = str(raw.get("name") or raw.get("item") or "").strip()
        brand = str(raw.get("brand") or "").strip() or None
        qty = int(raw.get("quantity") or raw.get("amount") or 1)
        qty = max(1, qty)
        pkg_size_raw = raw.get("package_size")
        pkg_size = float(pkg_size_raw) if pkg_size_raw is not None else None
        pkg_unit = _norm_unit(str(raw.get("package_unit"))) if raw.get("package_unit") else None
        product_id_raw = raw.get("product_id")
        product_id = int(product_id_raw) if product_id_raw is not None else None
        force_free_text = bool(raw.get("force_free_text", False))

        search_parts = [p for p in (brand, name) if p]
        search_query = " ".join(search_parts).strip()
        tokens = _tokenize(search_query)
        organic_req = any(t in _ORGANIC_WORDS for t in tokens)
        return ParsedItem(
            raw_input=raw,
            name=name or search_query,
            search_query=search_query or name,
            quantity=qty,
            brand=brand,
            package_size=pkg_size,
            package_unit=pkg_unit,
            product_id=product_id,
            force_free_text=force_free_text,
            organic_requested=organic_req,
        )

    text = str(raw or "").strip()
    qty = 1
    pkg_size: float | None = None
    pkg_unit: str | None = None
    working = text

    # Step 1: Check trailing dash separator ("Julemedister – 3 x 400 g", "Flutes – 2 stk.")
    m_dash = _RE_TRAILING_SPEC_SEP.match(working)
    if m_dash:
        left, right = m_dash.group(1).strip(), m_dash.group(2).strip()
        p_qty, p_size, p_unit, ok = _parse_spec_fragment(right)
        if ok and left:
            working = left
            if p_qty is not None:
                qty = p_qty
            if p_size is not None:
                pkg_size = p_size
            if p_unit is not None:
                pkg_unit = p_unit

    # Step 2: Check prefix multiplier ("3 × Friland økologisk julemedister 400 g", "3 x mælk")
    m_mult_size = _RE_MULT_WITH_SIZE.match(working)
    if m_mult_size and m_mult_size.group(4).strip():
        qty = max(1, int(m_mult_size.group(1)))
        pkg_size = _parse_float(m_mult_size.group(2))
        pkg_unit = _norm_unit(m_mult_size.group(3))
        working = m_mult_size.group(4).strip()
    else:
        m_pref = _RE_PREFIX_MULT.match(working)
        if m_pref:
            qty = max(1, int(m_pref.group(1)))
            if m_pref.group(2) and m_pref.group(3):
                pkg_size = _parse_float(m_pref.group(2))
                pkg_unit = _norm_unit(m_pref.group(3))
            working = m_pref.group(4).strip()
        else:
            m_glued = _RE_GLUED_MULT.match(working)
            if m_glued:
                qty = max(1, int(m_glued.group(1)))
                working = m_glued.group(2).strip()
            else:
                m_plain = _RE_PLAIN_LEADING_COUNT.match(working)
                if m_plain:
                    rest = m_plain.group(2).strip()
                    # Ensure "500 g mel" is NOT treated as quantity=500
                    if not re.match(rf"^(?:{_SIZE_UNITS})\b", rest, re.IGNORECASE):
                        qty = max(1, int(m_plain.group(1)))
                        working = rest

    # Step 3: Check trailing package size / count without dash ("... 400 g", "... 2 stk.")
    m_tr_size = _RE_TRAILING_SIZE.match(working)
    if m_tr_size and m_tr_size.group(1).strip():
        working = m_tr_size.group(1).strip()
        if pkg_size is None:
            pkg_size = _parse_float(m_tr_size.group(2))
            pkg_unit = _norm_unit(m_tr_size.group(3))
    else:
        m_tr_cnt = _RE_TRAILING_COUNT.match(working)
        if m_tr_cnt and m_tr_cnt.group(1).strip():
            working = m_tr_cnt.group(1).strip()
            if qty == 1:
                qty = max(1, int(m_tr_cnt.group(2)))
            if pkg_unit is None:
                pkg_unit = _norm_unit(m_tr_cnt.group(3))

    clean_name = working.strip(" -–—,:.")
    if not clean_name:
        clean_name = text

    tokens = _tokenize(clean_name)
    organic_req = any(t in _ORGANIC_WORDS for t in tokens)

    return ParsedItem(
        raw_input=raw,
        name=clean_name,
        search_query=clean_name,
        quantity=qty,
        package_size=pkg_size,
        package_unit=pkg_unit,
        organic_requested=organic_req,
    )


def _normalize_dk(text: str) -> str:
    return (
        text.lower()
        .replace("æ", "ae")
        .replace("ø", "oe")
        .replace("å", "aa")
    )


def _tokenize(text: str) -> list[str]:
    cleaned = re.sub(r"[^\w%]+", " ", text.lower(), flags=re.UNICODE)
    tokens: list[str] = []
    for tok in cleaned.split():
        tok = tok.strip("._-")
        if not tok or tok in _DANISH_STOPWORDS:
            continue
        tokens.append(tok)
    return tokens


def _token_forms(tok: str) -> set[str]:
    """Return raw + ASCII-folded + simple Danish plural/singular stems."""
    forms = {tok, _normalize_dk(tok)}
    for base in list(forms):
        if len(base) > 4:
            if base.endswith("er"):
                forms.add(base[:-2])
                forms.add(base[:-1])
            elif base.endswith("e"):
                forms.add(base[:-1])
            elif base.endswith("s"):
                forms.add(base[:-1])
    return {f for f in forms if len(f) >= 2}


def _match_token_against_candidate(
    q_tok: str,
    cand_tokens: list[str],
    cand_full_norm: str,
) -> tuple[float, str | None]:
    """Match a single query token against candidate tokens.

    Returns (match_quality in [0.0, 1.0], note_if_partial_compound).
    Handles Danish compound words generically:
    - Exact / stem match -> 1.0
    - Query token is a substring of candidate token (e.g. 'medister' in 'julemedister') -> 0.9
    - Candidate token is a suffix/root of a compound query token (e.g. 'kartofler' in 'glaskartofler')
      ONLY gets full credit if the remaining prefix ('glas') also appears in the candidate!
      Otherwise penalized to 0.30 so 'glaskartofler' never matches plain 'kartofler'.
    """
    q_forms = _token_forms(q_tok)
    cand_forms_list = [_token_forms(ct) for ct in cand_tokens]

    # 1. Direct token or stem overlap
    for c_forms in cand_forms_list:
        if q_forms & c_forms:
            return 1.0, None

    # 2. Query token contained inside a candidate compound token (e.g. 'medister' in 'julemedister')
    q_norm = _normalize_dk(q_tok)
    if len(q_norm) >= 4:
        for ct in cand_tokens:
            c_norm = _normalize_dk(ct)
            if q_norm in c_norm:
                return 0.9, None

    # 3. Compound query token split against candidate tokens (e.g. 'glaskartofler' -> 'glas' + 'kartofler')
    if len(q_norm) >= 7:
        for ct in cand_tokens:
            c_norm = _normalize_dk(ct)
            if len(c_norm) >= 4 and c_norm in q_norm:
                remainder = q_norm.replace(c_norm, "", 1).strip("s-")
                if remainder and len(remainder) >= 3:
                    if remainder in cand_full_norm:
                        return 0.92, None
                    return (
                        0.30,
                        f"Kun delvist sammensat match ('{ct}'), mangler kvalificerende led ('{remainder}')",
                    )
                return 0.85, None

    return 0.0, None


def _extract_underline_size(underline: str | None) -> tuple[float | None, str | None]:
    if not underline:
        return None, None
    m = _RE_UNDERLINE_SIZE.search(underline)
    if not m:
        return None, None
    return _parse_float(m.group(1)), _norm_unit(m.group(2))


def score_product_match(parsed: ParsedItem, product: dict[str, Any]) -> CandidateScore:
    """Score a live REMA catalog product against ParsedItem without hardcoded product rules."""
    prod_id = int(product.get("id") or 0)
    prod_name = str(product.get("name") or "").strip()
    underline = product.get("underline")
    category = product.get("category")
    department = product.get("department")
    price = product.get("price")

    q_tokens = _tokenize(parsed.search_query)
    # Strip percentage tokens like "36%" from mandatory noun check if present, keep for bonus
    q_core_tokens = [t for t in q_tokens if not t.endswith("%")]
    if not q_core_tokens:
        q_core_tokens = q_tokens

    cand_name_tokens = _tokenize(prod_name)
    cand_extra_tokens = _tokenize(" ".join(str(x) for x in (underline, category) if x))
    cand_all_text_norm = _normalize_dk(f"{prod_name} {underline or ''} {category or ''}")

    matched: list[str] = []
    missing: list[str] = []
    partial_notes: list[str] = []
    token_scores: list[float] = []

    for qt in q_core_tokens:
        # Organic modifier can also be satisfied by product["is_organic"]
        if qt in _ORGANIC_WORDS and product.get("is_organic"):
            token_scores.append(1.0)
            matched.append(qt)
            continue

        # Score against product name first (authoritative), fallback to underline/category at discount
        s_name, note_name = _match_token_against_candidate(qt, cand_name_tokens, cand_all_text_norm)
        if s_name >= 0.85:
            token_scores.append(s_name)
            matched.append(qt)
        elif s_name > 0:
            token_scores.append(s_name)
            missing.append(qt)
            if note_name:
                partial_notes.append(note_name)
        else:
            s_extra, _ = _match_token_against_candidate(qt, cand_extra_tokens, cand_all_text_norm)
            if s_extra >= 0.85:
                token_scores.append(0.70)
                matched.append(qt)
            else:
                token_scores.append(0.0)
                missing.append(qt)

    if not token_scores:
        return CandidateScore(
            product_id=prod_id,
            name=prod_name,
            underline=underline,
            category=category,
            department=department,
            price=price,
            score=0.0,
            reason="Tom forespørgsel",
        )

    # Hard rejection: if ZERO tokens matched at >= 0.85 (e.g. Julemedister vs Kødboller)
    if not matched:
        return CandidateScore(
            product_id=prod_id,
            name=prod_name,
            underline=underline,
            category=category,
            department=department,
            price=price,
            score=0.0,
            matched_tokens=matched,
            missing_tokens=missing,
            reason=partial_notes[0] if partial_notes else f"Ingen ordoverlap med '{parsed.search_query}'",
        )

    # Head-noun check: in Danish, the last core token is usually the primary noun (e.g. 'tomatketchup', 'julemedister')
    head_score = token_scores[-1]
    if head_score < 0.5:
        capped = min(0.35, sum(token_scores) / len(token_scores))
        return CandidateScore(
            product_id=prod_id,
            name=prod_name,
            underline=underline,
            category=category,
            department=department,
            price=price,
            score=round(capped, 3),
            matched_tokens=matched,
            missing_tokens=missing,
            reason=partial_notes[0] if partial_notes else f"Primært produktord '{q_core_tokens[-1]}' mangler",
        )

    coverage = sum(token_scores) / len(token_scores)

    # Precision bonus: reward candidates without lots of unrelated extra words
    extra_cand_words = max(0, len(cand_name_tokens) - len(matched))
    precision_penalty = min(0.15, extra_cand_words * 0.04)

    # Brand verification
    brand_verified: bool | None = None
    if parsed.brand:
        b_norm = _normalize_dk(parsed.brand)
        brand_verified = b_norm in cand_all_text_norm
        if not brand_verified:
            coverage -= 0.15

    # Percentage / fat content check (e.g. "36%")
    pct_tokens = [t for t in q_tokens if t.endswith("%")]
    for pct in pct_tokens:
        if pct in prod_name.lower() or pct in (underline or "").lower():
            coverage += 0.05
        else:
            coverage -= 0.10

    # Package size check
    package_note: str | None = None
    if parsed.package_size is not None and parsed.package_unit is not None:
        cand_size, cand_unit = _extract_underline_size(underline)
        req_b_size, req_b_unit = _to_base_size(parsed.package_size, parsed.package_unit)
        cand_b_size, cand_b_unit = _to_base_size(cand_size, cand_unit)
        if req_b_size and cand_b_size and req_b_unit == cand_b_unit:
            ratio = min(req_b_size, cand_b_size) / max(req_b_size, cand_b_size)
            if ratio >= 0.95:
                coverage += 0.06
            elif ratio >= 0.70:
                package_note = (
                    f"Pakningsafvigelse: ønsket {parsed.package_size:g} {parsed.package_unit}, "
                    f"matchet {cand_size:g} {cand_unit}"
                )
            else:
                coverage -= 0.08
                package_note = (
                    f"Stor pakningsafvigelse: ønsket {parsed.package_size:g} {parsed.package_unit}, "
                    f"matchet {cand_size:g} {cand_unit}"
                )

    final_score = max(0.0, min(1.0, round(coverage - precision_penalty, 3)))
    reason_parts = [f"Matchede {len(matched)}/{len(q_core_tokens)} ord ({', '.join(matched)})"]
    if missing:
        reason_parts.append(f"mangler ({', '.join(missing)})")
    if partial_notes:
        reason_parts.append(partial_notes[0])
    if package_note:
        reason_parts.append(package_note)

    return CandidateScore(
        product_id=prod_id,
        name=prod_name,
        underline=underline,
        category=category,
        department=department,
        price=price,
        score=final_score,
        matched_tokens=matched,
        missing_tokens=missing,
        brand_verified=brand_verified,
        package_note=package_note,
        reason="; ".join(reason_parts),
    )


def build_fallback_queries(search_query: str) -> list[str]:
    """Generate narrower/broader search queries without hardcoding product names."""
    tokens = _tokenize(search_query)
    no_pct = [t for t in tokens if not t.endswith("%")]
    queries: list[str] = []

    if len(no_pct) >= 2:
        joined = " ".join(no_pct)
        if joined.lower() != search_query.lower():
            queries.append(joined)
        # Last 2 words (often adjective/container + head noun)
        if len(no_pct) > 2:
            queries.append(" ".join(no_pct[-2:]))
        # Head noun alone (e.g. "kartofler" for "Brunede kartofler på glas" or "tomatketchup")
        queries.append(no_pct[-1])
        # Compound split fallback for long single-word compounds (e.g. "glaskartofler" -> "kartofler glas")
    elif len(no_pct) == 1 and len(no_pct[0]) >= 8:
        word = no_pct[0]
        # Try tail substrings of long Danish compounds (min 5 chars) to surface e.g. "KARTOFLER I GLAS"
        for split_idx in range(3, len(word) - 4):
            tail = word[split_idx:]
            if len(tail) >= 5:
                queries.append(tail)

    # Deduplicate preserving order
    seen: set[str] = {search_query.lower()}
    unique: list[str] = []
    for q in queries:
        ql = q.lower()
        if ql and ql not in seen:
            seen.add(ql)
            unique.append(q)
    return unique


def parse_todo_item_summary(summary: str) -> tuple[int, str]:
    """Parse '3 × KARTOFLER I GLAS' -> (3, 'KARTOFLER I GLAS'), else (1, summary)."""
    s = (summary or "").strip()
    m = _RE_TODO_SUMMARY.match(s)
    if m:
        return max(1, int(m.group(1))), m.group(2).strip()
    return 1, s


async def async_get_shopping_list_items(hass: Any) -> list[dict[str, Any]]:
    """Fetch structured items with uid and parsed amount from todo.middagsro_indkobsliste."""
    todo_res = await hass.services.async_call(
        "todo",
        "get_items",
        {"status": ["needs_action", "completed"]},
        target={"entity_id": REMA_TODO_ENTITY},
        blocking=True,
        return_response=True,
    )
    if not isinstance(todo_res, dict):
        return []
    s_res = todo_res.get("service_response") or todo_res
    raw_items = s_res.get(REMA_TODO_ENTITY, {}).get("items", [])
    structured: list[dict[str, Any]] = []
    for item in raw_items:
        summary = str(item.get("summary") or "").strip()
        amount, clean_name = parse_todo_item_summary(summary)
        structured.append({
            "uid": str(item.get("uid") or ""),
            "summary": summary,
            "name": clean_name,
            "amount": amount,
            "status": item.get("status", "needs_action"),
            "description": item.get("description"),
        })
    return structured


async def async_search_rema_products(hass: Any, query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Search the live REMA 1000 catalog via Middagsro without modifying the list."""
    res = await hass.services.async_call(
        MIDDAGSRO_DOMAIN,
        "search_products",
        {"query": query, "limit": limit},
        blocking=True,
        return_response=True,
    )
    if not isinstance(res, dict):
        return []
    s_res = res.get("service_response") or res
    products = s_res.get("products")
    return products if isinstance(products, list) else []


def _snapshot_by_name(items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Index active (needs_action) items by normalized name for delta verification."""
    index: dict[str, dict[str, Any]] = {}
    for it in items:
        if it.get("status") != "needs_action":
            continue
        key = _normalize_dk(str(it.get("name") or "").strip())
        if key:
            index[key] = it
    return index


async def async_add_verified_items(
    hass: Any,
    raw_items: list[Any],
    on_unmatched: str = "skip",
    min_confidence: float = MIN_MATCH_CONFIDENCE,
) -> dict[str, Any]:
    """Parse, match against live catalog, add via middagsro.add_items, and verify via read-back."""
    before_items = await async_get_shopping_list_items(hass)
    before_map = _snapshot_by_name(before_items)

    results: list[dict[str, Any]] = []
    debug_entries: list[dict[str, Any]] = []
    items_to_add: list[dict[str, Any]] = []
    pending_records: list[dict[str, Any]] = []

    for raw in raw_items:
        if isinstance(raw, str) and not raw.strip():
            continue
        parsed = parse_item_input(raw)

        # Case A: Explicit product_id provided
        if parsed.product_id is not None:
            items_to_add.append({"product_id": parsed.product_id, "amount": parsed.quantity})
            rec = {
                "requested": parsed.raw_input,
                "parsed_name": parsed.name,
                "requested_quantity": parsed.quantity,
                "mode": "explicit_product_id",
                "selected_product_id": parsed.product_id,
                "matched_product": parsed.name,
                "expected_name_key": _normalize_dk(parsed.name),
            }
            pending_records.append(rec)
            continue

        # Case B: Explicit free-text requested
        if parsed.force_free_text:
            items_to_add.append({"name": parsed.name, "amount": parsed.quantity})
            rec = {
                "requested": parsed.raw_input,
                "parsed_name": parsed.name,
                "requested_quantity": parsed.quantity,
                "mode": "explicit_free_text",
                "selected_product_id": None,
                "matched_product": parsed.name,
                "expected_name_key": _normalize_dk(parsed.name),
            }
            pending_records.append(rec)
            continue

        # Case C: Dynamic live catalog search & confidence scoring
        candidates_raw = await async_search_rema_products(hass, parsed.search_query, limit=15)
        if not candidates_raw:
            for fb_query in build_fallback_queries(parsed.search_query):
                candidates_raw = await async_search_rema_products(hass, fb_query, limit=15)
                if candidates_raw:
                    break

        scored = [score_product_match(parsed, p) for p in candidates_raw]
        scored.sort(key=lambda c: c.score, reverse=True)
        best = scored[0] if scored else None

        debug_entry = {
            "original_input": parsed.raw_input,
            "normalized_query": parsed.search_query,
            "parsed_quantity": parsed.quantity,
            "parsed_package_size": parsed.package_size,
            "parsed_package_unit": parsed.package_unit,
            "candidates": [c.as_dict() for c in scored[:5]],
        }

        if best and best.score >= min_confidence:
            items_to_add.append({"product_id": best.product_id, "amount": parsed.quantity})
            debug_entry["decision"] = "matched"
            debug_entry["selected_product_id"] = best.product_id
            debug_entry["selected_product_name"] = best.name
            debug_entry["reason"] = best.reason
            _LOGGER.debug("REMA match OK: %s -> %s (%s)", parsed.raw_input, best.name, best.score)

            pending_records.append({
                "requested": parsed.raw_input,
                "parsed_name": parsed.name,
                "requested_quantity": parsed.quantity,
                "requested_package_size": parsed.package_size,
                "requested_package_unit": parsed.package_unit,
                "mode": "catalog_match",
                "selected_product_id": best.product_id,
                "matched_product": best.name,
                "matched_underline": best.underline,
                "confidence": best.score,
                "brand_verified": best.brand_verified,
                "package_note": best.package_note,
                "reason": best.reason,
                "expected_name_key": _normalize_dk(best.name),
            })
        elif on_unmatched == "free_text":
            items_to_add.append({"name": parsed.name, "amount": parsed.quantity})
            debug_entry["decision"] = "fallback_free_text"
            debug_entry["reason"] = best.reason if best else "Ingen katalogresultater"
            _LOGGER.info("REMA unmatched -> free_text: %s (%s)", parsed.raw_input, debug_entry["reason"])

            pending_records.append({
                "requested": parsed.raw_input,
                "parsed_name": parsed.name,
                "requested_quantity": parsed.quantity,
                "mode": "fallback_free_text",
                "selected_product_id": None,
                "matched_product": parsed.name,
                "reason": debug_entry["reason"],
                "top_rejected": [c.as_dict() for c in scored[:3]],
                "expected_name_key": _normalize_dk(parsed.name),
            })
        else:
            debug_entry["decision"] = "unmatched"
            debug_entry["reason"] = best.reason if best else "Ingen katalogresultater"
            _LOGGER.warning("REMA unmatched (skipped): %s (%s)", parsed.raw_input, debug_entry["reason"])
            results.append({
                "requested": parsed.raw_input,
                "parsed_name": parsed.name,
                "requested_quantity": parsed.quantity,
                "status": "unmatched",
                "reason": debug_entry["reason"],
                "top_candidates": [
                    {"id": c.product_id, "name": c.name, "underline": c.underline, "score": c.score, "reason": c.reason}
                    for c in scored[:3]
                ],
            })

        debug_entries.append(debug_entry)

    # Execute batch add via middagsro.add_items (never uses broken async_quick_add)
    if items_to_add:
        await hass.services.async_call(
            MIDDAGSRO_DOMAIN,
            "add_items",
            {"items": items_to_add},
            blocking=True,
        )

    # Read-back verification
    after_items = await async_get_shopping_list_items(hass) if items_to_add else before_items
    after_map = _snapshot_by_name(after_items)

    verified_count = 0
    failed_count = sum(1 for r in results if r["status"] == "unmatched")

    for rec in pending_records:
        key = rec["expected_name_key"]
        before_entry = before_map.get(key)
        after_entry = after_map.get(key)

        # For explicit product_id where caller didn't know exact catalog name, try matching by delta
        prev_qty = int(before_entry["amount"]) if before_entry else 0
        actual_qty = int(after_entry["amount"]) if after_entry else 0
        delta = actual_qty - prev_qty

        if after_entry and delta >= rec["requested_quantity"]:
            item_status = "added_free_text" if "free_text" in rec["mode"] else "verified"
            verified_count += 1
        elif after_entry and actual_qty >= rec["requested_quantity"]:
            item_status = "added_free_text" if "free_text" in rec["mode"] else "verified"
            verified_count += 1
        elif rec["mode"] == "explicit_product_id" and after_items != before_items:
            item_status = "verified"
            verified_count += 1
        else:
            item_status = "warning"
            failed_count += 1

        res_item: dict[str, Any] = {
            "requested": rec["requested"],
            "parsed_name": rec["parsed_name"],
            "requested_quantity": rec["requested_quantity"],
            "status": item_status,
            "uid": after_entry.get("uid") if after_entry else None,
            "matched_product_id": rec.get("selected_product_id"),
            "matched_product": after_entry.get("name") if after_entry else rec.get("matched_product"),
            "matched_underline": rec.get("matched_underline"),
            "previous_quantity": prev_qty,
            "verified_quantity": actual_qty,
            "delta_quantity": delta,
        }
        if rec.get("confidence") is not None:
            res_item["confidence"] = rec["confidence"]
        if rec.get("brand_verified") is False:
            res_item["brand_verified"] = False
        if rec.get("package_note"):
            res_item["package_note"] = rec["package_note"]
        if rec.get("reason"):
            res_item["reason"] = rec["reason"]
        results.append(res_item)

    if failed_count == 0 and verified_count > 0:
        overall_status = "success"
    elif verified_count > 0:
        overall_status = "partial_success"
    elif len(results) == 0:
        overall_status = "success"
    else:
        overall_status = "error"

    return {
        "status": overall_status,
        "requested_count": len(results),
        "verified_count": verified_count,
        "failed_count": failed_count,
        "results": results,
        "debug": debug_entries,
    }


async def async_update_rema_item(
    hass: Any,
    uid: str | None = None,
    match_name: str | None = None,
    amount: int | None = None,
    status: str | None = None,
    rename: str | None = None,
) -> dict[str, Any]:
    """Update quantity, status, or name on an existing REMA shopping list line with read-back."""
    items = await async_get_shopping_list_items(hass)
    target = _find_todo_item(items, uid=uid, match_name=match_name)
    if not target:
        return {"status": "error", "message": "Varelinje ikke fundet på indkøbslisten."}

    if amount is not None and amount <= 0:
        return await async_remove_rema_items(hass, uids=[target["uid"]])

    service_data: dict[str, Any] = {"item": target["uid"]}
    if status in ("needs_action", "completed"):
        service_data["status"] = status

    if amount is not None or rename:
        new_name = (rename or target["name"]).strip()
        new_amount = amount if amount is not None else target["amount"]
        service_data["rename"] = f"{new_amount} × {new_name}" if new_amount > 1 else new_name

    await hass.services.async_call(
        "todo",
        "update_item",
        service_data,
        target={"entity_id": REMA_TODO_ENTITY},
        blocking=True,
    )

    after_items = await async_get_shopping_list_items(hass)
    updated = _find_todo_item(after_items, uid=target["uid"])
    return {
        "status": "success" if updated else "warning",
        "before": target,
        "after": updated,
    }


async def async_remove_rema_items(
    hass: Any,
    uids: list[str] | None = None,
    names: list[str] | None = None,
) -> dict[str, Any]:
    """Remove specific lines from todo.middagsro_indkobsliste by uid or name and verify."""
    items = await async_get_shopping_list_items(hass)
    target_uids: list[str] = []
    removed_preview: list[dict[str, Any]] = []

    for u in uids or []:
        found = _find_todo_item(items, uid=str(u))
        if found and found["uid"] not in target_uids:
            target_uids.append(found["uid"])
            removed_preview.append(found)

    for n in names or []:
        found = _find_todo_item(items, match_name=str(n))
        if found and found["uid"] not in target_uids:
            target_uids.append(found["uid"])
            removed_preview.append(found)

    if not target_uids:
        return {
            "status": "error",
            "removed_count": 0,
            "message": "Ingen matchende varelinjer fundet til sletning.",
        }

    await hass.services.async_call(
        "todo",
        "remove_item",
        {"item": target_uids},
        target={"entity_id": REMA_TODO_ENTITY},
        blocking=True,
    )

    after_items = await async_get_shopping_list_items(hass)
    remaining_uids = {it["uid"] for it in after_items}
    actually_removed = [r for r in removed_preview if r["uid"] not in remaining_uids]
    return {
        "status": "success" if len(actually_removed) == len(target_uids) else "partial_success",
        "removed_count": len(actually_removed),
        "removed": actually_removed,
    }


def _find_todo_item(
    items: list[dict[str, Any]],
    uid: str | None = None,
    match_name: str | None = None,
) -> dict[str, Any] | None:
    if uid:
        for it in items:
            if it.get("uid") == str(uid):
                return it
    if match_name:
        norm_target = _normalize_dk(match_name.strip())
        for it in items:
            if _normalize_dk(str(it.get("name") or "")) == norm_target:
                return it
            if _normalize_dk(str(it.get("summary") or "")) == norm_target:
                return it
    return None
