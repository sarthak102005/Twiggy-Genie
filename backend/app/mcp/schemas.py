"""Typed Pydantic v2 output models for the 8 Twiggy Genie MCP tools."""

from pydantic import BaseModel, Field


class DishOut(BaseModel):
    id: str
    restaurant_id: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str] = Field(default_factory=list)
    price: int
    prep_minutes: int
    rating: float
    eta_minutes: int | None = None


class RestaurantSummaryOut(BaseModel):
    id: str
    name: str
    subtitle: str
    city: str
    cuisine: str
    rating: float
    price_band: int
    open_hours: str
    is_open: bool
    eta_minutes: int
    matching_dishes: list[DishOut] = Field(default_factory=list)


class SearchRestaurantsOutput(BaseModel):
    restaurants: list[RestaurantSummaryOut] = Field(default_factory=list)
    notes: str = ""


class MenuRestaurantOut(BaseModel):
    id: str
    name: str
    subtitle: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    is_open: bool
    eta_minutes: int


class GetMenuOutput(BaseModel):
    restaurant: MenuRestaurantOut
    dishes: list[DishOut] = Field(default_factory=list)
    hidden_count: int


class CartItemOut(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int
    veg_type: str
    spice_level: int | None = None
    allergens: list[str] = Field(default_factory=list)


class CartOutput(BaseModel):
    version: int
    restaurant_id: str | None = None
    restaurant_name: str | None = None
    items: list[CartItemOut] = Field(default_factory=list)
    total: int
    eta_minutes: int | None = None
    budget_cap: int | None = None
    excluded_allergens: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class PreviewItemOut(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int
    line_total: int


class PreviewSnapshotOut(BaseModel):
    restaurant_id: str
    restaurant_name: str
    address_snapshot: str
    total: int
    eta_minutes: int
    items: list[PreviewItemOut] = Field(default_factory=list)


class PreviewOrderOutput(BaseModel):
    confirmation_id: str
    expires_at: str
    total: int
    eta_minutes: int
    cart_version: int
    snapshot: PreviewSnapshotOut


class PlaceOrderOutput(BaseModel):
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    total: int
    eta_minutes: int
    placed_at: str


class TimelineEntryOut(BaseModel):
    status: str
    reached: bool
    at: str


class TrackOrderItemOut(BaseModel):
    dish_id: str
    name: str
    unit_price: int
    quantity: int


class TrackOrderOutput(BaseModel):
    order_id: str
    restaurant_id: str
    restaurant_name: str
    status: str
    total: int
    eta_minutes: int | None = None
    placed_at: str
    cancelled_at: str | None = None
    timeline: list[TimelineEntryOut] = Field(default_factory=list)
    items: list[TrackOrderItemOut] = Field(default_factory=list)


class CancelOrderOutput(BaseModel):
    order_id: str
    status: str
