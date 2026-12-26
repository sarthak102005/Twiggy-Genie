"""Deterministic option tracking and pick resolution (no invented dish_ids allowed)."""

import re
from dataclasses import dataclass
from typing import Any

_ORDINAL_MAP: dict[str, int] = {
    "1": 0,
    "1st": 0,
    "first": 0,
    "one": 0,
    "2": 1,
    "2nd": 1,
    "second": 1,
    "two": 1,
    "3": 2,
    "3rd": 2,
    "third": 2,
    "three": 2,
    "4": 3,
    "4th": 3,
    "fourth": 3,
    "5": 4,
    "5th": 4,
    "fifth": 4,
}

_ORDINAL_PICK_RE = re.compile(
    r"^\s*(?:(?:i(?:'d| would)?\s+like|add|order|pick|choose|give\s+me|get|take|select)\s+)?"
    r"(?:the\s+|option\s+|number\s+|#\s*)?"
    r"(1st|2nd|3rd|4th|5th|first|second|third|fourth|fifth|[1-5])"
    r"(?:\s+(?:one|option|dish|item))?"
    r"[.!\s]*$",
    re.IGNORECASE,
)

_CANCEL_RE = re.compile(
    r"^\s*(?:cancel|cancel\s+(?:my\s+)?(?:order|cart)|"
    r"clear\s+(?:my\s+|the\s+)?cart|"
    r"empty\s+(?:my\s+|the\s+)?cart|"
    r"remove\s+everything|start\s+over|"
    r"cart\s+(?:khali|saaf)\s+karo|cart\s+hatao|"
    r"never\s*mind)[.!\s]*$",
    re.IGNORECASE,
)

_REPLACE_AND_ADD_PATTERNS: tuple[re.Pattern[str], ...] = (
    # "clear cart and add X from Y" / "empty my cart and add X"
    re.compile(
        r"(?:clear|empty)\s+(?:my\s+|the\s+)?cart\s+(?:and|then)\s+(?:add|order|get|put)\s+(.+)",
        re.IGNORECASE,
    ),
    # "replace/change/switch/swap (my|the) cart with/to/for X [from Y]"
    re.compile(
        r"\b(?:replace|change|switch|swap)\s+(?:my\s+|the\s+)?cart\s+"
        r"(?:with|to|for)\s+(.+)",
        re.IGNORECASE,
    ),
    # "switch to X from Y"
    re.compile(
        r"\bswitch\s+to\s+(.+)",
        re.IGNORECASE,
    ),
    # "instead add X from Y"
    re.compile(
        r"\binstead\s+(?:add|order|get)\s+(.+)",
        re.IGNORECASE,
    ),
    # Hinglish: "cart badal ke X daalo" / "cart khali karke X add karo" / "cart hata ke X daalo"
    re.compile(
        r"cart\s+(?:badal\s+ke|badalke|khali\s+kar\s*ke|khali\s+karke|hata\s+ke|hatake|"
        r"saaf\s+kar\s*ke|saaf\s+karke)\s+(.+?)"
        r"(?:\s+(?:daalo|dalo|daal\s+do|dal\s+do|add\s+karo|rakh\s+do))?$",
        re.IGNORECASE,
    ),
    # "X from Y instead"
    re.compile(
        r"^\s*(?:add\s+|order\s+|get\s+)?(.+?\s+from\s+.+?)\s+instead\s*[.!?]*$",
        re.IGNORECASE,
    ),
)

_QTY_RE = re.compile(
    r"\b(?:qty|quantity|x)\s*(\d{1,2})\b|\b(\d{1,2})\s*(?:plates?|orders?|of)\b",
    re.I,
)


def extract_options_from_tool_result(
    tool_name: str,
    result: dict[str, Any],
    max_options: int = 6,
) -> list[dict[str, Any]]:
    """Extract persisted real dish options from search_restaurants or get_menu results."""
    options: list[dict[str, Any]] = []
    if tool_name == "search_restaurants":
        for r in result.get("restaurants") or []:
            r_id = r.get("id")
            r_name = r.get("name", "")
            for d in r.get("matching_dishes") or []:
                did = d.get("id")
                if not did:
                    continue
                options.append(
                    {
                        "dish_id": str(did),
                        "name": str(d.get("name", "")),
                        "restaurant_id": str(r_id or d.get("restaurant_id", "")),
                        "restaurant_name": str(r_name),
                        "price": int(d.get("price", 0)),
                        "spice_level": d.get("spice_level"),
                        "eta_minutes": d.get("eta_minutes") or r.get("eta_minutes"),
                        "allergens": list(d.get("allergens") or []),
                    }
                )
                if len(options) >= max_options:
                    return options
    elif tool_name == "get_menu":
        rest = result.get("restaurant") or {}
        r_id = rest.get("id", "")
        r_name = rest.get("name", "")
        for d in result.get("dishes") or []:
            did = d.get("id")
            if not did:
                continue
            options.append(
                {
                    "dish_id": str(did),
                    "name": str(d.get("name", "")),
                    "restaurant_id": str(r_id),
                    "restaurant_name": str(r_name),
                    "price": int(d.get("price", 0)),
                    "spice_level": d.get("spice_level"),
                    "eta_minutes": d.get("eta_minutes") or rest.get("eta_minutes"),
                    "allergens": list(d.get("allergens") or []),
                }
            )
            if len(options) >= max_options:
                return options
    return options


def allowed_dish_ids_from_state(
    *,
    last_options: list[dict[str, Any]] | None,
    tool_trace: list[dict[str, Any]] | None,
    cart: dict[str, Any] | None,
) -> set[str]:
    """Collect every verified real dish_id known in this session."""
    ids: set[str] = set()
    for opt in last_options or []:
        if opt.get("dish_id"):
            ids.add(str(opt["dish_id"]))
    for it in (cart or {}).get("items") or []:
        if it.get("dish_id"):
            ids.add(str(it["dish_id"]))
    for entry in tool_trace or []:
        if entry.get("is_error"):
            continue
        tname = entry.get("tool")
        res = entry.get("result") or {}
        if tname in {"search_restaurants", "get_menu"}:
            for opt in extract_options_from_tool_result(tname, res, max_options=50):
                ids.add(opt["dish_id"])
        elif tname in {"add_to_cart", "view_cart"}:
            for it in res.get("items") or []:
                if it.get("dish_id"):
                    ids.add(str(it["dish_id"]))
    return ids


@dataclass
class AmbiguousPick:
    """Returned when a dish name matches multiple options (never pick silently)."""

    matches: list[dict[str, Any]]

    def format_question(self) -> str:
        lines = ["I found more than one matching dish — which one would you like?"]
        for i, opt in enumerate(self.matches, start=1):
            spice = opt.get("spice_level")
            spice_part = f", spice {spice}/5" if spice is not None else ""
            lines.append(
                f"  {i}. {opt['name']} ({opt['restaurant_name']}) — ₹{opt['price']}{spice_part}"
            )
        return "\n".join(lines)


def resolve_option_pick(
    text: str,
    last_options: list[dict[str, Any]] | None,
) -> tuple[dict[str, Any], int] | AmbiguousPick | None:
    """Resolve pick by ordinal, dish_id, or name. Returns AmbiguousPick if >1 match."""
    if not last_options:
        return None
    stripped = text.strip()
    if not stripped:
        return None

    qty = 1
    qm = _QTY_RE.search(stripped)
    if qm:
        raw_q = int(qm.group(1) or qm.group(2))
        if 1 <= raw_q <= 20:
            qty = raw_q

    # 1. Ordinal pick ("the first", "second one", "2", "3rd")
    om = _ORDINAL_PICK_RE.match(stripped)
    if om:
        key = om.group(1).lower()
        idx = _ORDINAL_MAP.get(key)
        if idx is not None and 0 <= idx < len(last_options):
            return last_options[idx], qty

    # 2. Direct dish_id mention (e.g. "add D0001")
    lower = stripped.lower()
    for opt in last_options:
        if opt["dish_id"].lower() in lower:
            return opt, qty

    # 3. Dish name match: ask if >1 match, never choose silently
    exact_matches = [opt for opt in last_options if opt["name"].lower() in lower]
    if len(exact_matches) == 1:
        return exact_matches[0], qty
    if len(exact_matches) > 1:
        return AmbiguousPick(matches=exact_matches)
    return None


def is_cancel_command(text: str) -> bool:
    """Detect simple cancel/clear cart commands for deterministic & no-LLM handling."""
    return bool(_CANCEL_RE.match(text))


_BARE_REPLACE_RE = re.compile(
    r"^\s*(?:replace\s+(?:the\s+|my\s+)?cart|replace\s+it|switch(?:\s+(?:cart|restaurant))?|"
    r"yes\s+switch|switch\s+it)[.!\s]*$",
    re.IGNORECASE,
)
_GENERAL_ITEM_SWAP_RE = re.compile(
    r"\b(?:replace|change|swap)\s+(?:the\s+|my\s+)?([a-z][a-z0-9\s]{1,40}?)\s+(?:with|for|to)\s+"
    r"(.+?)[.!\s]*$",
    re.IGNORECASE,
)


def is_bare_replace_cart_confirm(text: str) -> bool:
    """Return True for bare 'replace cart' / 'switch' / 'replace it' / 'yes switch'.

    Bare 'yes' MUST return False here so it keeps meaning order confirmation only.
    """
    return bool(_BARE_REPLACE_RE.match(text or ""))


def extract_general_swap_item(text: str) -> tuple[str, str] | None:
    """Parse 'replace/change/swap X with Y' where X is a cart dish (not 'cart')."""
    m = _GENERAL_ITEM_SWAP_RE.search((text or "").strip())
    if not m:
        return None
    target = m.group(1).strip().lower()
    if target in {"cart", "my cart", "the cart", "order", "my order", "the order"}:
        return None
    new_dish = m.group(2).strip()
    if not target or not new_dish:
        return None
    return target, new_dish


def extract_replace_and_add(text: str) -> tuple[str, str | None] | None:
    """Parse explicit replace-cart-and-add commands into (dish_query, restaurant_query).

    Only explicit replace/clear-and-add/switch wording matches. A plain 'add X from Y'
    returns None so DIFFERENT_RESTAURANT protection still applies.
    """
    cleaned = re.sub(r"[.!?,]+$", "", (text or "").strip())
    if not cleaned:
        return None
    for pat in _REPLACE_AND_ADD_PATTERNS:
        m = pat.search(cleaned)
        if not m:
            continue
        body = m.group(1).strip()
        if not body:
            continue
        m_from = re.match(r"(.+?)\s+from\s+(.+)$", body, re.IGNORECASE)
        if m_from:
            dish_q = m_from.group(1).strip()
            rest_q = m_from.group(2).strip()
            if dish_q:
                return dish_q, rest_q or None
        return body, None
    return None


def format_options_for_prompt(options: list[dict[str, Any]]) -> str:
    """Format persisted options with REAL dish_ids so the LLM never invents IDs."""
    if not options:
        return "Shown options: none"
    lines = ["Shown options (use ONLY these exact dish_ids for add_to_cart):"]
    for i, opt in enumerate(options, start=1):
        lines.append(
            f"  {i}. dish_id={opt['dish_id']} | {opt['name']} at {opt['restaurant_name']} "
            f"| ₹{opt['price']}"
        )
    return "\n".join(lines)


def derive_displayed_options(
    reply: str,
    candidate_options: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return ONLY the dishes mentioned in the final accepted reply, in displayed order.

    Prevents stale or unshown dishes from earlier search/get_menu calls from hijacking
    ordinal picks like 'the first' or 'the second'.
    """
    if not reply or not candidate_options:
        return []

    lower_reply = reply.lower()
    seen_ids: set[str] = set()
    matched: list[tuple[int, int, dict[str, Any]]] = []

    for opt in candidate_options:
        did = str(opt.get("dish_id", ""))
        name = str(opt.get("name", "")).strip()
        if not did or not name or did in seen_ids:
            continue
        pos = lower_reply.find(name.lower())
        if pos == -1:
            continue
        # If multiple dishes share the exact same name, prefer the one whose price or
        # restaurant name appears near the match in the reply.
        price = opt.get("price")
        rest_name = str(opt.get("restaurant_name", "")).lower()
        window = lower_reply[max(0, pos - 60) : pos + len(name) + 80]
        score = 0
        if price is not None and str(price) in window:
            score += 2
        if rest_name and rest_name in window:
            score += 1
        seen_ids.add(did)
        matched.append((pos, -score, opt))

    # Group by position when same-name duplicates appear, keeping highest-scoring near-match
    matched.sort(key=lambda t: (t[0], t[1]))
    result: list[dict[str, Any]] = []
    for _, _, opt in matched:
        result.append(opt)
    return result
