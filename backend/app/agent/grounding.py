"""Deterministic grounding validator for Genie replies.

Checks every restaurant name, dish name, rupee price, and ETA mentioned in a model
reply against the facts actually returned by this turn's tool results, cart, and
pending preview. Never relies on a prompt alone to stop hallucinated entities.
"""

import re
from dataclasses import dataclass, field
from typing import Any

_PRICE_RE = re.compile(r"(?:₹|rs\.?\s*|inr\s*)(\d{2,5})\b", re.IGNORECASE)
_ETA_RE = re.compile(r"\b(\d{1,3})\s*(?:min|mins|minute|minutes)\b", re.IGNORECASE)
_BOLD_RE = re.compile(r"\*\*([^*]{2,60})\*\*")
_DISH_CATEGORY_WORDS: tuple[str, ...] = (
    "thali",
    "biryani",
    "dosa",
    "paneer",
    "paratha",
    "idli",
    "vada",
    "upma",
    "chaat",
    "brownie",
    "custard",
    "rasmalai",
    "gulab jamun",
    "noodles",
    "manchurian",
    "khichdi",
    "salad",
    "pulao",
    "bhature",
    "pav bhaji",
    "vada pav",
    "dabeli",
    "kathi roll",
    "prawn",
    "crab",
    "fish",
    "mutton",
    "chicken",
    "chinese",
    "north indian",
    "south indian",
    "street food",
    "seafood",
    "desserts",
)

# Common non-entity labels that may appear in bold or title case in replies.
_ALLOWED_GENERIC_LABELS: frozenset[str] = frozenset(
    {
        "total",
        "eta",
        "status",
        "cart",
        "order",
        "order id",
        "price",
        "rating",
        "note",
        "tip",
        "warning",
        "warnings",
        "safe alternatives",
        "alternatives",
        "summary",
        "delivery",
        "confirm",
        "yes",
        "no",
        "vegetarian",
        "veg",
        "nonveg",
        "jain",
        "eggetarian",
    }
)

# Keywords that indicate a phrase is naming a restaurant/cafe/kitchen entity.
_RESTAURANT_HINT_RE = re.compile(
    r"\b(?:palace|cafe|café|kitchen|house|hub|junction|bistro|corner|garden|dhaba|"
    r"restaurant|express|plaza|royal|delight|spice|tandoor|darbar|bhavan|mahal)\b",
    re.IGNORECASE,
)


@dataclass
class AllowedFacts:
    restaurants: set[str] = field(default_factory=set)
    dishes: set[str] = field(default_factory=set)
    cuisines: set[str] = field(default_factory=set)
    prices: set[int] = field(default_factory=set)
    etas: set[int] = field(default_factory=set)
    dish_spices: dict[str, int] = field(default_factory=dict)
    has_any_results: bool = False
    search_ran: bool = False
    raw_restaurants: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class GroundingResult:
    ok: bool
    violations: list[str] = field(default_factory=list)

    @property
    def hallucinated_count(self) -> int:
        return len(self.violations)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def collect_allowed_facts(
    *,
    tool_trace: list[dict[str, Any]],
    cart: dict[str, Any] | None = None,
    pending_preview: dict[str, Any] | None = None,
    budget_cap: int | None = None,
    default_budget: int | None = None,
    last_options: list[dict[str, Any]] | None = None,
) -> AllowedFacts:
    """Gather every grounded restaurant name, dish name, price, and ETA in this turn."""
    facts = AllowedFacts()
    if budget_cap is not None:
        facts.prices.add(int(budget_cap))
    if default_budget is not None:
        facts.prices.add(int(default_budget))

    def _add_dish(d: dict[str, Any]) -> None:
        name = d.get("name")
        if name:
            norm_n = _norm(str(name))
            facts.dishes.add(norm_n)
            if d.get("spice_level") is not None:
                facts.dish_spices[norm_n] = int(d["spice_level"])
        for pk in ("price", "unit_price", "line_total"):
            if d.get(pk) is not None:
                facts.prices.add(int(d[pk]))
        if d.get("eta_minutes") is not None:
            facts.etas.add(int(d["eta_minutes"]))

    def _add_cart(c: dict[str, Any]) -> None:
        if c.get("restaurant_name"):
            facts.restaurants.add(_norm(str(c["restaurant_name"])))
        if c.get("total") is not None:
            facts.prices.add(int(c["total"]))
        if c.get("eta_minutes") is not None:
            facts.etas.add(int(c["eta_minutes"]))
        for it in c.get("items") or []:
            _add_dish(it)

    if cart:
        _add_cart(cart)
    for opt in last_options or []:
        # Include dishes already shown to this user in this session so follow-up
        # replies referencing them are not falsely flagged. Do NOT mark
        # has_any_results or raw_restaurants, which reflect this turn's searches only.
        if opt.get("restaurant_name"):
            facts.restaurants.add(_norm(str(opt["restaurant_name"])))
        if opt.get("cuisine"):
            facts.cuisines.add(_norm(str(opt["cuisine"])))
        _add_dish(opt)
    if pending_preview:
        snap = pending_preview.get("snapshot") or {}
        if snap.get("restaurant_name"):
            facts.restaurants.add(_norm(str(snap["restaurant_name"])))
        if pending_preview.get("total") is not None:
            facts.prices.add(int(pending_preview["total"]))
        if pending_preview.get("eta_minutes") is not None:
            facts.etas.add(int(pending_preview["eta_minutes"]))
        for it in snap.get("items") or []:
            _add_dish(it)

    for entry in tool_trace:
        if entry.get("is_error"):
            continue
        tname = entry.get("tool")
        res = entry.get("result") or {}
        if tname == "search_restaurants":
            facts.search_ran = True
            for r in res.get("restaurants") or []:
                facts.has_any_results = True
                facts.raw_restaurants.append(r)
                if r.get("name"):
                    facts.restaurants.add(_norm(str(r["name"])))
                if r.get("cuisine"):
                    facts.cuisines.add(_norm(str(r["cuisine"])))
                if r.get("eta_minutes") is not None:
                    facts.etas.add(int(r["eta_minutes"]))
                for d in r.get("matching_dishes") or []:
                    _add_dish(d)
        elif tname == "get_menu":
            facts.search_ran = True
            rest = res.get("restaurant") or {}
            if rest.get("name"):
                facts.has_any_results = True
                facts.restaurants.add(_norm(str(rest["name"])))
            if rest.get("cuisine"):
                facts.cuisines.add(_norm(str(rest["cuisine"])))
            if rest.get("eta_minutes") is not None:
                facts.etas.add(int(rest["eta_minutes"]))
            for d in res.get("dishes") or []:
                _add_dish(d)
        elif tname in {"add_to_cart", "view_cart"}:
            _add_cart(res)
        elif tname == "preview_order":
            snap = res.get("snapshot") or {}
            if snap.get("restaurant_name"):
                facts.restaurants.add(_norm(str(snap["restaurant_name"])))
            if res.get("total") is not None:
                facts.prices.add(int(res["total"]))
            if res.get("eta_minutes") is not None:
                facts.etas.add(int(res["eta_minutes"]))
            for it in snap.get("items") or []:
                _add_dish(it)
        elif tname in {"place_order", "track_order"}:
            if res.get("restaurant_name"):
                facts.restaurants.add(_norm(str(res["restaurant_name"])))
            if res.get("total") is not None:
                facts.prices.add(int(res["total"]))
            if res.get("eta_minutes") is not None:
                facts.etas.add(int(res["eta_minutes"]))
            for it in res.get("items") or []:
                _add_dish(it)

    return facts


def _is_known_entity(candidate: str, facts: AllowedFacts) -> bool:
    c = _norm(candidate)
    if not c or c in _ALLOWED_GENERIC_LABELS:
        return True
    if c in facts.restaurants or c in facts.dishes:
        return True
    # Allow partial match when dish/restaurant name contains the phrase or vice versa
    for known in facts.restaurants | facts.dishes:
        if c in known or known in c:
            return True
    return False


def validate_reply_grounding(
    reply: str,
    facts: AllowedFacts,
    user_text: str = "",
) -> GroundingResult:
    """Validate that every mentioned entity, price, and ETA comes from tool/state data."""
    violations: list[str] = []
    user_norm = _norm(user_text)

    # 1. Check all rupee prices mentioned (allow numbers typed by the user, e.g. "under 300")
    for m in _PRICE_RE.finditer(reply):
        price = int(m.group(1))
        if price == 2000:
            # High-value policy threshold may legitimately be mentioned
            continue
        if price not in facts.prices and str(price) not in user_norm:
            violations.append(f"ungrounded_price:₹{price}")

    # 2. Check all ETAs mentioned
    for m in _ETA_RE.finditer(reply):
        eta = int(m.group(1))
        if eta not in facts.etas and f"{eta} min" not in user_norm:
            violations.append(f"ungrounded_eta:{eta}min")

    # 3. Check bolded entity names (markdown **Name**)
    for m in _BOLD_RE.finditer(reply):
        cand = m.group(1).strip().rstrip(":,-")
        if re.match(r"^(?:₹|rs\.?|\d)", cand, re.IGNORECASE):
            continue
        if cand.lower() in _ALLOWED_GENERIC_LABELS:
            continue
        # If the user literally mentioned this name (e.g. saying "Spice House 7 wasn't found")
        if _norm(cand) in user_norm:
            continue
        if not _is_known_entity(cand, facts):
            violations.append(f"ungrounded_entity:{cand}")

    # 4. Catch unbolded restaurant-like proper nouns ("The Paneer Palace", "Royal Veg Kitchen")
    title_phrase_re = re.compile(
        r"\b(?:The\s+)?[A-Z][A-Za-zÀ-ÿ'&]+(?:\s+[A-Z][A-Za-zÀ-ÿ'&]+){1,4}\b"
    )
    for m in title_phrase_re.finditer(reply):
        phrase = m.group(0).strip()
        if not _RESTAURANT_HINT_RE.search(phrase):
            continue
        if _norm(phrase) in user_norm:
            continue
        if not _is_known_entity(phrase, facts):
            tag = f"ungrounded_restaurant:{phrase}"
            if tag not in violations and f"ungrounded_entity:{phrase}" not in violations:
                violations.append(tag)

    # 5. Category/cuisine grounding: any dish category or cuisine word claimed in the reply
    # (when tool results were shown) must appear in a shown dish name or restaurant cuisine.
    if facts.dishes or facts.cuisines:
        shown_text = " ".join(sorted(facts.dishes | facts.cuisines | facts.restaurants))
        reply_low = reply.lower()
        negation_re = re.compile(
            r"\b(?:no|not|couldn't find|could not find|isn't|aren't|unavailable|without|free)\b"
        )
        for cat in _DISH_CATEGORY_WORDS:
            pattern = re.compile(rf"\b{re.escape(cat)}(?:s|es)?\b", re.IGNORECASE)
            m_cat = pattern.search(reply_low)
            if not m_cat:
                continue
            # Skip negated mentions (e.g. "couldn't find biryani")
            prefix = reply_low[max(0, m_cat.start() - 32) : m_cat.start()]
            if negation_re.search(prefix):
                continue
            # Check singular form against shown dish names and restaurant cuisines
            if cat not in shown_text:
                violations.append(f"ungrounded_category:{cat}")

    # 6. Spice-adjective grounding: "spicy/hot" requires spice >= 3,
    # "mild" requires <= 1, "medium" / "medium spicy" requires 2..3.
    if facts.dish_spices:
        for clause in re.split(r"[.!?\n;]+", reply):
            cl_low = clause.lower()
            if not cl_low.strip():
                continue
            matched_dishes = [
                (dname, sl) for dname, sl in facts.dish_spices.items() if dname in cl_low
            ]
            if not matched_dishes:
                continue
            # Check explicit spice qualifiers in this clause
            is_med = bool(
                re.search(r"\b(?:medium(?:\s+spicy)?|mildly\s+spicy|slightly\s+spicy)\b", cl_low)
            )
            is_neg_spicy = bool(
                re.search(r"\b(?:not|less|no|mildly|slightly|medium)\s+spicy\b", cl_low)
            )
            has_spicy = bool(re.search(r"\b(?:spicy|hot)\b", cl_low)) and not is_neg_spicy
            has_mild = bool(re.search(r"\bmild\b", cl_low)) and not is_med
            for dname, sl in matched_dishes:
                if has_spicy and sl < 3:
                    violations.append(f"ungrounded_spice:{dname}:spicy:actual_{sl}")
                elif has_mild and sl > 1:
                    violations.append(f"ungrounded_spice:{dname}:mild:actual_{sl}")
                elif is_med and not (2 <= sl <= 3):
                    violations.append(f"ungrounded_spice:{dname}:medium:actual_{sl}")

    # 7. Exact spice reporting: forbid vague ranges like "spice 4 or 5" / "4-5/5" / "4 to 5".
    _spice_range_re = re.compile(
        r"\bspice(?:\s+level)?\s+(?:of\s+)?([0-5])\s*(?:or|to|[-–])\s*([0-5])\b"
        r"|\b([0-5])\s*(?:or|to|[-–])\s*([0-5])\s*/\s*5\b",
        re.IGNORECASE,
    )
    for m_rng in _spice_range_re.finditer(reply):
        violations.append(f"ungrounded_spice_range:{m_rng.group(0).strip()}")

    return GroundingResult(ok=len(violations) == 0, violations=violations)


def build_grounded_template_reply(facts: AllowedFacts, user_text: str = "") -> str:
    """Build a guaranteed-grounded reply strictly from tool results (no hallucination)."""
    if not facts.raw_restaurants:
        if facts.search_ran:
            return (
                "I couldn't find an exact match for that in our database. "
                "Could you try a different dish, cuisine, or budget?"
            )
        return "Sorry, I didn't catch that. Tell me a dish, cuisine or budget."

    lines = ["Here are real safe options available right now:"]
    for r in facts.raw_restaurants[:3]:
        dishes = r.get("matching_dishes") or []
        if dishes:
            d = dishes[0]
            eta = d.get("eta_minutes") or r.get("eta_minutes")
            sp = d.get("spice_level")
            eta_part = f", ~{eta} min" if eta is not None else ""
            sp_part = f", spice {sp}/5" if sp is not None else ""
            lines.append(
                f"- {r['name']} — {d['name']} (₹{d['price']}{sp_part}{eta_part})"
            )
        else:
            eta_part = f" (~{r['eta_minutes']} min)" if r.get("eta_minutes") is not None else ""
            lines.append(f"- {r['name']}{eta_part}")
    lines.append("Which one would you like me to add to your cart?")
    return "\n".join(lines)


_TABLE_ROW_RE = re.compile(r"^\s*\|.*\|\s*$")
_TABLE_SEP_RE = re.compile(r"^\s*\|[\s:\-|]+\|\s*$")


def is_junk_reply(reply: str) -> bool:
    """Return True if a reply is empty, stray JSON/brackets, or lacks real words."""
    text = (reply or "").strip()
    if len(text) < 12:
        return True
    if text[0] in "{}[]":
        return True
    # Must contain at least two alphabetic words of length >= 2
    words = re.findall(r"[A-Za-z]{2,}", text)
    return len(words) < 2


def strip_markdown_tables(reply: str, has_options: bool = False) -> str:
    """Remove raw markdown tables (pipes & separator rows) from a model reply."""
    lines = reply.splitlines()
    saw_table = False
    kept: list[str] = []
    for line in lines:
        if _TABLE_ROW_RE.match(line) or _TABLE_SEP_RE.match(line):
            saw_table = True
            continue
        kept.append(line)

    if not saw_table:
        return reply

    cleaned = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    if has_options:
        if not cleaned or len(cleaned) < 20:
            return (
                "Here are the top matching safe options below. "
                "Tap a card or reply with its number to add it to your cart."
            )
    if not cleaned:
        return "I couldn't format that cleanly — please check the option cards below."
    return cleaned
