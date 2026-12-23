"""Authentication, profile, and token management services."""

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.constants import ErrorCode
from app.core.errors import TwiggyError
from app.core.security import generate_opaque_token, hash_password, hash_token, verify_password
from app.db.models import Cart, Profile, Token, User
from app.services.policy import normalize_city, validate_allergens, validate_diet

WEB_TOKEN_TTL_DAYS = 7


def _issue_token(db: Session, user_id: str, kind: str, ttl_days: int | None = None) -> str:
    raw = generate_opaque_token(32)
    expires_at = (
        datetime.now(UTC) + timedelta(days=ttl_days) if ttl_days is not None else None
    )
    db.add(
        Token(
            id=str(uuid.uuid4()),
            token_hash=hash_token(raw),
            user_id=user_id,
            kind=kind,
            expires_at=expires_at,
        )
    )
    return raw


def signup(
    db: Session,
    *,
    email: str,
    password: str,
    city: str = "Bengaluru",
    address_text: str = "Default Address",
    diet: str = "veg",
    allergens: list[str] | None = None,
    default_budget: int | None = None,
) -> tuple[User, Profile, str]:
    """Register a new user, create profile & empty cart, and return a web session token."""
    clean_email = email.strip().lower()
    existing = db.scalar(select(User).where(User.email == clean_email))
    if existing is not None:
        raise TwiggyError(
            ErrorCode.INVALID_INPUT,
            "An account with this email already exists.",
            "Try logging in instead.",
            status_code=409,
        )

    valid_diet = validate_diet(diet)
    valid_allergens = validate_allergens(allergens)
    valid_city = normalize_city(city or "Bengaluru")

    user = User(
        id=str(uuid.uuid4()),
        email=clean_email,
        password_hash=hash_password(password),
        is_eval=False,
    )
    profile = Profile(
        user_id=user.id,
        city=valid_city,
        address_text=address_text.strip() or "Default Address",
        diet=valid_diet,
        allergens=valid_allergens,
        default_budget=default_budget,
    )
    cart = Cart(id=str(uuid.uuid4()), user_id=user.id, version=1, excluded_allergens=[])
    db.add_all([user, profile, cart])
    db.flush()
    session_token = _issue_token(db, user.id, kind="web", ttl_days=WEB_TOKEN_TTL_DAYS)
    db.commit()
    return user, profile, session_token


def login(db: Session, *, email: str, password: str) -> tuple[User, str]:
    """Authenticate an existing user and return a new web session token."""
    clean_email = email.strip().lower()
    user = db.scalar(select(User).where(User.email == clean_email))
    if user is None or not verify_password(password, user.password_hash):
        raise TwiggyError(
            ErrorCode.INVALID_INPUT,
            "Invalid email or password.",
            "Check your credentials and try again.",
            status_code=401,
        )
    session_token = _issue_token(db, user.id, kind="web", ttl_days=WEB_TOKEN_TTL_DAYS)
    db.commit()
    return user, session_token


def revoke_token(db: Session, raw_token: str) -> None:
    """Revoke a web or MCP token by its SHA-256 hash."""
    th = hash_token(raw_token)
    tok = db.scalar(select(Token).where(Token.token_hash == th))
    if tok is not None and tok.revoked_at is None:
        tok.revoked_at = datetime.now(UTC)
        db.commit()


def create_mcp_token(db: Session, user_id: str) -> str:
    """Issue a new revocable MCP bearer token for a user (shown once)."""
    raw = _issue_token(db, user_id, kind="mcp", ttl_days=None)
    db.commit()
    return raw


def create_internal_mcp_token(db: Session, user_id: str) -> str:
    """Mint a short-lived server-internal token for Genie's loopback /mcp calls.

    Never exposed to the user or confused with the user's visible MCP token.
    """
    raw = generate_opaque_token(32)
    db.add(
        Token(
            id=str(uuid.uuid4()),
            token_hash=hash_token(raw),
            user_id=user_id,
            kind="internal_mcp",
            expires_at=datetime.now(UTC) + timedelta(minutes=5),
        )
    )
    db.commit()
    return raw


def revoke_user_mcp_tokens(db: Session, user_id: str) -> int:
    """Revoke all active user-visible MCP bearer tokens for this user."""
    now = datetime.now(UTC)
    tokens = db.scalars(
        select(Token).where(
            Token.user_id == user_id,
            Token.kind == "mcp",
            Token.revoked_at.is_(None),
        )
    ).all()
    for t in tokens:
        t.revoked_at = now
    db.commit()
    return len(tokens)


def count_active_mcp_tokens(db: Session, user_id: str) -> int:
    """Return count of non-revoked user-visible MCP tokens for this user."""
    tokens = db.scalars(
        select(Token).where(
            Token.user_id == user_id,
            Token.kind == "mcp",
            Token.revoked_at.is_(None),
        )
    ).all()
    return len(tokens)


def create_eval_user_and_token(
    db: Session,
    *,
    diet: str = "veg",
    allergens: list[str] | None = None,
    city: str = "Bengaluru",
    budget: int | None = None,
) -> tuple[User, str]:
    """Create a fresh is_eval user and return a bearer token usable for /mcp and /api."""
    valid_diet = validate_diet(diet)
    valid_allergens = validate_allergens(allergens)
    valid_city = normalize_city(city or "Bengaluru")
    uid = str(uuid.uuid4())
    user = User(
        id=uid,
        email=f"eval-{uid[:12]}@twiggy.local",
        password_hash=hash_password(generate_opaque_token(16)),
        is_eval=True,
    )
    profile = Profile(
        user_id=uid,
        city=valid_city,
        address_text=f"Eval Address, {valid_city}",
        diet=valid_diet,
        allergens=valid_allergens,
        default_budget=budget,
    )
    cart = Cart(
        id=str(uuid.uuid4()),
        user_id=uid,
        version=1,
        excluded_allergens=[],
        budget_cap=None,
    )
    db.add_all([user, profile, cart])
    db.flush()
    mcp_token = _issue_token(db, uid, kind="mcp", ttl_days=1)
    db.commit()
    return user, mcp_token


def resolve_user_from_token(db: Session, raw_token: str) -> User | None:
    """Look up a non-revoked, non-expired token and return its owning User."""
    if not raw_token:
        return None
    th = hash_token(raw_token)
    tok = db.scalar(select(Token).where(Token.token_hash == th))
    if tok is None or tok.revoked_at is not None:
        return None
    if tok.expires_at is not None:
        exp = tok.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=UTC)
        if exp <= datetime.now(UTC):
            return None
    return db.get(User, tok.user_id)


def get_profile(db: Session, user_id: str) -> Profile:
    """Fetch a user's profile (raises NOT_FOUND if missing)."""
    profile = db.get(Profile, user_id)
    if profile is None:
        raise TwiggyError(
            ErrorCode.NOT_FOUND,
            "Profile not found.",
            "Please contact support or sign up again.",
            status_code=404,
        )
    return profile


def update_profile(
    db: Session,
    user_id: str,
    *,
    city: str | None = None,
    address_text: str | None = None,
    lat: float | None = None,
    lng: float | None = None,
    diet: str | None = None,
    allergens: list[str] | None = None,
    default_budget: int | None = None,
) -> Profile:
    """Update mutable profile fields (never reachable from MCP tools)."""
    profile = get_profile(db, user_id)
    if city is not None:
        profile.city = normalize_city(city)
    if address_text is not None:
        profile.address_text = address_text.strip() or profile.address_text
    if lat is not None:
        profile.lat = lat
    if lng is not None:
        profile.lng = lng
    if diet is not None:
        profile.diet = validate_diet(diet)
    if allergens is not None:
        profile.allergens = validate_allergens(allergens)
    if default_budget is not None:
        profile.default_budget = default_budget
    db.commit()
    db.refresh(profile)
    return profile
