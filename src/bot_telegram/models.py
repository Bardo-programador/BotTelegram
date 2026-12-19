"""Validated Pydantic v2 data schemas for the BotTelegram pipeline."""

from datetime import datetime
from decimal import Decimal

from pydantic import BaseModel, Field, field_validator


class RawPromoMessage(BaseModel):
    """Raw incoming message captured from a monitored Telegram promotion group."""

    chat_id: int
    message_id: int
    text: str
    received_at: datetime

    @property
    def trace_id(self) -> str:
        """Return a stable trace identifier combining chat_id and message_id."""
        return f"{self.chat_id}:{self.message_id}"


class ExtractedOffer(BaseModel):
    """Structured promotion offer extracted from a group message."""

    product: str = Field(min_length=1)
    price_cash: Decimal = Field(gt=0)
    price_installment: Decimal | None = Field(default=None, gt=0)
    installments_count: int | None = Field(default=None, ge=1)
    coupon: str | None = None
    store: str | None = None
    url: str = Field(min_length=1)
    source_chat_id: int | None = None
    source_message_id: int | None = None

    @field_validator("product")
    @classmethod
    def validate_product_not_blank(cls, value: str) -> str:
        """Strip whitespace and ensure product name is not empty."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("product must not be empty or whitespace")
        return stripped

    @field_validator("url")
    @classmethod
    def validate_http_url(cls, value: str) -> str:
        """Strip whitespace and ensure URL uses http or https."""
        stripped = value.strip()
        if not stripped.startswith(("http://", "https://")):
            raise ValueError("url must start with http:// or https://")
        return stripped


class OfferSearchQuery(BaseModel):
    """Structured query filters derived from a user search prompt."""

    product_keyword: str | None = None
    coupon_keyword: str | None = None
    store: str | None = None
    max_price: Decimal | None = Field(default=None, gt=0)
    only_with_coupon: bool = False


class PriceAlert(BaseModel):
    """User-defined price alert rule stored locally."""

    id: int | None = None
    user_id: int
    product_keyword: str = Field(min_length=1)
    target_price: Decimal | None = Field(default=None, gt=0)
    active: bool = True
    created_at: datetime | None = None

    @field_validator("product_keyword")
    @classmethod
    def validate_keyword_not_blank(cls, value: str) -> str:
        """Strip whitespace and ensure product_keyword is not empty."""
        stripped = value.strip()
        if not stripped:
            raise ValueError("product_keyword must not be empty or whitespace")
        return stripped
