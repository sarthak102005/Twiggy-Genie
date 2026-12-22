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
