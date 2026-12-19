"""LLM-backed structured deal extraction contracts and BRL price safeguards."""

import json
import logging
import re
from decimal import Decimal, InvalidOperation
from typing import Protocol

from pydantic import ValidationError

from bot_telegram.models import ExtractedOffer, RawPromoMessage
from bot_telegram.observability import build_log_entry

logger = logging.getLogger(__name__)

_CODE_FENCE_RE = re.compile(
    r"^\s*```(?:json)?\s*(.*?)\s*```\s*$",
    re.DOTALL | re.IGNORECASE,
)

_BRL_AMOUNT_RE = re.compile(
    r"(R\$\s*)(\d{1,3}(?:\.\d{3})+(?:,\d{1,2})?|\d+,\d{1,2}|\d+(?:\.\d{1,2})?)",
    re.IGNORECASE,
)
_THOUSANDS_ONLY_RE = re.compile(r"^\d{1,3}(?:\.\d{3})+$")


class LLMClientProtocol(Protocol):
    """Protocol for an async LLM client returning JSON text."""

    async def complete_json(self, prompt: str) -> str:
        """Generate a JSON response for the given extraction prompt."""
        ...


def parse_brl_number(raw_number: str) -> Decimal | None:
    """Convert a Brazilian formatted number ('4.299,84', '363,84', '3.035') to Decimal."""
    token = raw_number.strip()
    if not token:
        return None
    if "," in token and "." in token:
        normalized = token.replace(".", "").replace(",", ".")
    elif "," in token:
        normalized = token.replace(",", ".")
    elif _THOUSANDS_ONLY_RE.fullmatch(token):
        normalized = token.replace(".", "")
    else:
        normalized = token

    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return None
    return value if value > 0 else None


def extract_brl_prices(text: str) -> list[Decimal]:
    """Return all positive BRL ('R$ ...') price values found in text."""
    prices: list[Decimal] = []
    for match in _BRL_AMOUNT_RE.finditer(text):
        parsed = parse_brl_number(match.group(2))
        if parsed is not None:
            prices.append(parsed)
    return prices


def normalize_brl_prices_for_llm(text: str) -> str:
    """Rewrite 'R$ 4.299,84' / 'R$ 363,84' into dot-decimal 'R$ 4299.84' / 'R$ 363.84' for LLMs."""

    def _replace(match: re.Match[str]) -> str:
        parsed = parse_brl_number(match.group(2))
        if parsed is None:
            return match.group(0)
        return f"R$ {parsed:.2f}"

    return _BRL_AMOUNT_RE.sub(_replace, text)


def reconcile_offer_prices(offer: ExtractedOffer, raw_text: str) -> ExtractedOffer:
    """Fix 100x decimal-comma LLM errors when the message explicitly contains the divided BRL price."""
    candidates = extract_brl_prices(raw_text)
    if not candidates:
        return offer

    updates: dict[str, Decimal] = {}

    if all(abs(offer.price_cash - c) > Decimal("0.01") for c in candidates):
        scaled_cash = (offer.price_cash / Decimal("100")).quantize(Decimal("0.01"))
        for cand in candidates:
            if abs(scaled_cash - cand) <= Decimal("0.01"):
                updates["price_cash"] = cand
                break

    if offer.price_installment is not None:
        inst_candidates = list(candidates)
        if offer.installments_count:
            inst_candidates.extend(
                (c * Decimal(offer.installments_count)).quantize(Decimal("0.01"))
                for c in candidates
            )
        if all(
            abs(offer.price_installment - c) > Decimal("0.02")
            for c in inst_candidates
        ):
            scaled_inst = (offer.price_installment / Decimal("100")).quantize(
                Decimal("0.01")
            )
            for cand in inst_candidates:
                if abs(scaled_inst - cand) <= Decimal("0.02"):
                    updates["price_installment"] = cand
                    break

    return offer.model_copy(update=updates) if updates else offer


def _strip_markdown_fences(raw_text: str) -> str:
    """Remove surrounding markdown code fences if present."""
    match = _CODE_FENCE_RE.match(raw_text.strip())
    if match:
        return match.group(1).strip()
    return raw_text.strip()


class OfferExtractor:
    """Extracts and validates an ExtractedOffer from a RawPromoMessage."""

    def __init__(self, llm_client: LLMClientProtocol) -> None:
        self.llm_client = llm_client

    async def extract(self, message: RawPromoMessage) -> ExtractedOffer | None:
        """Extract an offer from the message, returning None on invalid output or failure."""
        llm_ready_text = normalize_brl_prices_for_llm(message.text)
        try:
            prompt = f"Extract offer from message: {llm_ready_text}"
            raw_json = await self.llm_client.complete_json(prompt)
        except Exception as exc:
            logger.warning(
                json.dumps(
                    build_log_entry(
                        trace_id=message.trace_id,
                        level="WARNING",
                        component="extractor",
                        message=f"LLM request failed: {exc}",
                        latency_ms=0.0,
                    )
                )
            )
            return None

        cleaned_json = _strip_markdown_fences(raw_json)
        try:
            data = json.loads(cleaned_json)
        except (json.JSONDecodeError, TypeError, ValueError):
            return None

        if not isinstance(data, dict):
            return None

        try:
            offer = ExtractedOffer.model_validate(data)
        except ValidationError:
            return None

        offer = reconcile_offer_prices(offer, message.text)
        return offer.model_copy(
            update={
                "source_chat_id": message.chat_id,
                "source_message_id": message.message_id,
            }
        )
