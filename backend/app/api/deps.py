"""FastAPI authentication dependencies."""

from fastapi import Depends, HTTPException, Request
from sqlalchemy.orm import Session

from app.core.constants import SESSION_COOKIE_NAME
from app.db.models import Profile, User
from app.db.session import get_db
from app.services.auth_service import get_profile, resolve_user_from_token


def extract_raw_token(request: Request) -> str | None:
    """Extract bearer token from Authorization header or httpOnly session cookie."""
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    cookie_tok = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_tok:
        return cookie_tok.strip()
    return None


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """Authenticate caller from Bearer token or httpOnly session cookie."""
    raw = extract_raw_token(request)
    if not raw:
        raise HTTPException(status_code=401, detail="Authentication required")
    user = resolve_user_from_token(db, raw)
    if user is None:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    return user


def get_current_profile(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Profile:
    """Return the authenticated caller's profile."""
    return get_profile(db, user.id)
