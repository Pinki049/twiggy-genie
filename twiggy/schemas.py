"""Typed outputs of the MCP tools (published as each tool's outputSchema)."""
from pydantic import BaseModel


class Dish(BaseModel):
    id: str
    name: str
    price: int
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    prep_minutes: int
    rating: float
    eta_minutes: int | None = None


class Restaurant(BaseModel):
    id: str
    name: str
    cuisine: str
    city: str
    rating: float
    price_band: int
    open_now: bool
    open_hours: str
    travel_minutes: int
    description: str
    eta_minutes: int | None = None
    matching_dishes: list[Dish] = []


class SearchResult(BaseModel):
    restaurants: list[Restaurant]
    total_matches: int
    note: str


class BlockedDish(BaseModel):
    id: str
    name: str
    reasons: list[str]


class Menu(BaseModel):
    restaurant: Restaurant
    deliverable: bool
    dishes: list[Dish]
    hidden_count: int
    blocked: list[BlockedDish]


class CartLine(BaseModel):
    dish_id: str
    name: str
    quantity: int
    unit_price: int
    line_total: int
    veg_type: str
    spice_level: int
    allergens: list[str]


class Cart(BaseModel):
    restaurant_id: str | None
    restaurant_name: str | None
    items: list[CartLine]
    total: int
    eta_minutes: int | None
    delivery_address: str
    max_total: int | None
    warnings: list[str]


class Preview(BaseModel):
    status: str
    cart: Cart
    confirmation_id: str | None
    expires_in_seconds: int | None
    message: str


class Order(BaseModel):
    order_id: str
    status: str
    restaurant_id: str
    restaurant_name: str
    items: list[CartLine]
    total: int
    delivery_address: str
    eta_minutes: int
    placed_at: float
    cancellable: bool
