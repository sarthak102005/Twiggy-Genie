"""Domain exceptions with stable {code, message, hint} shape."""

from app.core.constants import ErrorCode


class TwiggyError(Exception):
    """Structured error shared by services, REST routes, and MCP tools."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        hint: str,
        status_code: int = 400,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.hint = hint
        self.status_code = status_code

    def to_payload(self) -> dict[str, str]:
        return {
            "code": self.code.value,
            "message": self.message,
            "hint": self.hint,
        }


# Plain customer-facing copy — NEVER mention MCP tool names or developer hints.
CUSTOMER_ERROR_MESSAGES: dict[str, str] = {
    ErrorCode.ALLERGEN_BLOCKED.value: "That item contains an allergen you avoid.",
    ErrorCode.DIET_BLOCKED.value: "That item doesn't match your dietary preference.",
    ErrorCode.OVER_BUDGET_CAP.value: "That total is above your budget limit.",
    ErrorCode.RESTAURANT_CLOSED.value: "That restaurant is currently closed.",
    ErrorCode.DIFFERENT_RESTAURANT.value: (
        "Your cart has items from another restaurant. "
        "Say 'replace cart with <dish> from <restaurant>' to switch, "
        "or 'clear cart' to start over."
    ),
    ErrorCode.EMPTY_CART.value: "Your cart is empty right now.",
    ErrorCode.HIGH_VALUE_ACK_REQUIRED.value: (
        "This order is above ₹2,000. Please confirm the amount first."
    ),
    ErrorCode.CONFIRMATION_INVALID.value: (
        "That order summary is no longer valid. Please review the updated total and confirm again."
    ),
    ErrorCode.CONFIRMATION_EXPIRED.value: (
        "That order summary expired. Please review the updated total and confirm again."
    ),
    ErrorCode.CART_CHANGED.value: "Your cart changed, please review the new total.",
    ErrorCode.NOT_CANCELLABLE.value: (
        "This order is already being prepared and can no longer be cancelled."
    ),
    ErrorCode.NOT_FOUND.value: "We couldn't find that item or order.",
    ErrorCode.OUT_OF_DELIVERY_AREA.value: (
        "That restaurant is outside your delivery area."
    ),
    ErrorCode.INVALID_INPUT.value: "Please check your selection and try again.",
}


def customer_message_for_code(code: str, fallback: str = "") -> str:
    """Map an error code to plain customer language (no tool names or dev hints)."""
    if code in CUSTOMER_ERROR_MESSAGES:
        return CUSTOMER_ERROR_MESSAGES[code]
    if fallback and "preview_order" not in fallback and "add_to_cart" not in fallback:
        return fallback
    return "Something went wrong. Please review your cart and try again."
