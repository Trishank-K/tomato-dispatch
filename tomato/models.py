from typing import Annotated, Literal

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, model_validator

Id = Annotated[str, Field(min_length=1, max_length=128)]
Money = Annotated[int, Field(strict=True, gt=0, le=10**10)]
Count = Annotated[int, Field(strict=True, ge=0, le=1000)]
Status = Literal["PLACED", "ACCEPTED", "READY", "PICKED_UP", "DELIVERED", "CANCELLED"]


class Model(BaseModel):
    model_config = ConfigDict(
        extra="forbid", str_strip_whitespace=True, allow_inf_nan=False
    )


class Point(Model):
    lat: float = Field(ge=-90, le=90, strict=True)
    lng: float = Field(ge=-180, le=180, strict=True)


class LocationPing(Point):
    seq: int | None = Field(
        default=None,
        strict=True,
        ge=0,
        le=2**63 - 1,
        description="Optional increasing rider sequence. Once used, all later pings need a higher value.",
        validation_alias=AliasChoices("seq", "sequence"),
    )
    timestamp: float | None = Field(
        default=None,
        strict=True,
        ge=0,
        description="Optional device time. Freshness uses server receipt time.",
    )


class Seed(Model):
    model_config = ConfigDict(
        json_schema_extra={
            "examples": [
                {
                    "riders": 2,
                    "restaurants": 1,
                    "customers": 1,
                    "near": {"lat": 12.97, "lng": 77.59},
                    "rider_capacity": 2,
                }
            ]
        }
    )
    riders: Count = 0
    restaurants: Count = 0
    customers: Count = 0
    near: Point
    rider_capacity: int = Field(default=2, ge=1, le=10, strict=True)


class Item(Model):
    name: Id
    quantity: int = Field(
        ge=1, le=1000, strict=True, validation_alias=AliasChoices("quantity", "qty")
    )
    price: Money | None = Field(
        default=None, validation_alias=AliasChoices("price", "unit_price")
    )


class Menu(Model):
    prices: dict[Id, Money] = Field(min_length=1, max_length=500)


class Create(Model):
    model_config = ConfigDict(
        json_schema_extra={
            "anyOf": [
                {"required": ["items"], "properties": {"items": {"minItems": 1}}},
                {"required": ["total"], "properties": {"total": {"type": "integer"}}},
            ],
            "examples": [
                {"restaurant_id": "restaurant-id", "total": 25000},
                {
                    "restaurant_id": "restaurant-id",
                    "items": [{"name": "Dosa", "quantity": 2}],
                },
            ],
        }
    )
    restaurant_id: Id
    total: Money | None = None
    items: list[Item] = Field(default_factory=list, max_length=100)
    dropoff: Point | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "dropoff", "delivery_location", "delivery_address"
        ),
    )

    @model_validator(mode="after")
    def check_amount(self):
        if self.items and any(i.price is None for i in self.items):
            return self
        subtotal = sum(i.quantity * i.price for i in self.items)
        if self.items and self.total is not None and self.total != subtotal:
            raise ValueError("total must equal the item subtotal")
        if self.total is None and not 0 < subtotal <= 10**10:
            raise ValueError("Provide total or items with a valid subtotal")
        self.total = self.total or subtotal
        return self


class Change(Model):
    status: Status


class PaymentData(Model):
    order_id: Id
    amount: Money


class Payment(Model):
    id: Id
    type: Literal["payment.succeeded"]
    data: PaymentData


class Ask(Model):
    order_id: Id
    question: str = Field(
        min_length=1,
        max_length=500,
        validation_alias=AliasChoices("question", "message"),
    )


class OrderView(BaseModel):
    id: str
    status: Status
    total: int
    restaurant_id: str
    rider_id: str | None
    paid: bool
    dropoff: Point
    created_at: float
    updated_at: float
    assigned_at: float | None
    items: list[Item]


class Offer(BaseModel):
    offer_id: str
    order_id: str


class TimedOffer(Offer):
    offered_at: float
    expires_at: float


class Offers(BaseModel):
    offers: list[Offer]


class TimedOffers(BaseModel):
    offers: list[TimedOffer]


class Actor(BaseModel):
    id: str
    token: str


class Rider(Actor):
    capacity: int


class Actors(BaseModel):
    customers: list[Actor]
    riders: list[Rider]
    restaurants: list[Actor]


class Error(BaseModel):
    code: str
    message: str


class Failure(BaseModel):
    error: Error


class LocationReceipt(BaseModel):
    seen_at: float


class PaymentReceipt(BaseModel):
    received: bool


class RefundResolution(Model):
    reference: Id


class Fix(Point):
    seen_at: float


class Tracking(BaseModel):
    order_id: str
    status: Status
    paid: bool
    rider_id: str | None
    location: Fix | None
    online: bool | None
    eta_seconds: int | None


class StreamEvent(Tracking):
    replay: bool = False
    occurred_at: float | None = None


class Answer(Tracking):
    answer: str
    planner: Literal["local", "ollama", "fallback"]
    intent: Literal["location", "delay", "both", "unknown"]
    tools: list[str]
    delay_reason: str | None


class Delay(BaseModel):
    order_id: str
    reason: str


class Report(BaseModel):
    counts: dict[str, int]
    orders: list[Delay]


class Stop(Point):
    order_id: str
    action: Literal["pickup", "dropoff"]
    eta_seconds: int


class Route(BaseModel):
    stops: list[Stop]
