"""Pydantic v2 request and response schemas for REST API."""

from pydantic import BaseModel, Field


class SignupRequest(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=6, max_length=128)
    city: str = "Bengaluru"
    address_text: str = "Default Address"
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


class ProfileUpdateRequest(BaseModel):
    city: str | None = None
    address_text: str | None = None
    lat: float | None = None
    lng: float | None = None
    diet: str | None = None
    allergens: list[str] | None = None
    default_budget: int | None = None


class EvalTokenRequest(BaseModel):
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int | None = None


class EvalTokenResponse(BaseModel):
    token: str


class AddToCartRequest(BaseModel):
    dish_id: str
    quantity: int = 1
    mode: str = "add"
    replace_cart: bool = False
    exclude_allergens: list[str] | None = None
    budget_cap: int | None = None


class PreviewOrderRequest(BaseModel):
    acknowledge_high_value: bool = False


class PlaceOrderRequest(BaseModel):
    confirmation_id: str
