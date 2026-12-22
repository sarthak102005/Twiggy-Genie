"""Thin REST API adapters over the Twiggy Genie service layer."""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from sqlalchemy.orm import Session

from app.api.deps import extract_raw_token, get_current_profile, get_current_user
from app.api.schemas import (
    AddToCartRequest,
    EvalTokenRequest,
    EvalTokenResponse,
    LoginRequest,
    ProfileUpdateRequest,
    SignupRequest,
)
from app.core.constants import SESSION_COOKIE_NAME
from app.core.security import SlidingWindowRateLimiter
from app.db.models import Profile, User
from app.db.session import get_db
from app.services import auth_service, cart_service, catalog_service

router = APIRouter(prefix="/api")
_eval_limiter = SlidingWindowRateLimiter(max_requests=60, window_seconds=60)


def _set_session_cookie(response: Response, request: Request, token: str) -> None:
    is_https = request.url.scheme == "https" or (
        request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        secure=is_https,
        samesite="lax",
        max_age=7 * 24 * 3600,
        path="/",
    )


def _serialize_profile(user: User, profile: Profile) -> dict[str, Any]:
    return {
        "user_id": user.id,
        "email": user.email,
        "is_eval": user.is_eval,
        "city": profile.city,
        "address_text": profile.address_text,
        "lat": profile.lat,
        "lng": profile.lng,
        "diet": profile.diet,
        "allergens": list(profile.allergens or []),
        "default_budget": profile.default_budget,
    }


@router.post("/auth/signup", tags=["auth"], status_code=201)
def signup(
    payload: SignupRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user, profile, token = auth_service.signup(
        db,
        email=payload.email,
        password=payload.password,
        city=payload.city,
        address_text=payload.address_text,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.default_budget,
    )
    _set_session_cookie(response, request, token)
    return _serialize_profile(user, profile)


@router.post("/auth/login", tags=["auth"])
def login(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    user, token = auth_service.login(db, email=payload.email, password=payload.password)
    profile = auth_service.get_profile(db, user.id)
    _set_session_cookie(response, request, token)
    return _serialize_profile(user, profile)


@router.post("/auth/logout", tags=["auth"])
def logout(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> dict[str, str]:
    raw = extract_raw_token(request)
    if raw:
        auth_service.revoke_token(db, raw)
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"status": "ok"}


@router.get("/me/profile", tags=["profile"])
def get_my_profile(
    user: User = Depends(get_current_user),
    profile: Profile = Depends(get_current_profile),
) -> dict[str, Any]:
    return _serialize_profile(user, profile)


@router.put("/me/profile", tags=["profile"])
def update_my_profile(
    payload: ProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    profile = auth_service.update_profile(
        db,
        user.id,
        city=payload.city,
        address_text=payload.address_text,
        lat=payload.lat,
        lng=payload.lng,
        diet=payload.diet,
        allergens=payload.allergens,
        default_budget=payload.default_budget,
    )
    return _serialize_profile(user, profile)


@router.post("/me/mcp-token", tags=["profile"])
def issue_mcp_token(
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, str]:
    token = auth_service.create_mcp_token(db, user.id)
    return {"token": token}


@router.post("/eval/token", response_model=EvalTokenResponse, tags=["eval"])
def create_eval_token(
    payload: EvalTokenRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> EvalTokenResponse:
    client_ip = request.client.host if request.client else "unknown"
    if not _eval_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Rate limit exceeded (60/min/IP)")
    _, token = auth_service.create_eval_user_and_token(
        db,
        diet=payload.diet,
        allergens=payload.allergens,
        city=payload.city,
        budget=payload.budget,
    )
    return EvalTokenResponse(token=token)


@router.get("/restaurants", tags=["catalog"])
def list_restaurants(
    q: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float | None = None,
    max_eta: int | None = None,
    min_spice: int | None = None,
    exclude_allergens: list[str] | None = Query(default=None),
    limit: int = 10,
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    results = catalog_service.search_restaurants(
        db,
        profile,
        query=q,
        cuisine=cuisine,
        veg_only=veg_only,
        max_price=max_price,
        min_rating=min_rating,
        max_eta_min=max_eta,
        min_spice=min_spice,
        exclude_allergens=exclude_allergens,
        limit=limit,
    )
    return {"restaurants": results}


@router.get("/restaurants/{restaurant_id}/menu", tags=["catalog"])
def get_restaurant_menu(
    restaurant_id: str,
    exclude_allergens: list[str] | None = Query(default=None),
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return catalog_service.get_menu(
        db,
        profile,
        restaurant_id=restaurant_id,
        exclude_allergens=exclude_allergens,
    )


@router.get("/cart", tags=["cart"])
def get_cart(
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return cart_service.view_cart(db, profile)


@router.post("/cart", tags=["cart"])
def mutate_cart(
    payload: AddToCartRequest,
    profile: Profile = Depends(get_current_profile),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    return cart_service.add_to_cart(
        db,
        profile,
        dish_id=payload.dish_id,
        quantity=payload.quantity,
        mode=payload.mode,
        replace_cart=payload.replace_cart,
        exclude_allergens=payload.exclude_allergens,
        budget_cap=payload.budget_cap,
    )
