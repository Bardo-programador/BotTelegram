"""Deterministic Information Extraction (IE) parser for user offer search queries."""

import re
from decimal import Decimal, InvalidOperation

from bot_telegram.models import OfferSearchQuery

_MAX_PRICE_RE = re.compile(
    r"\b(?:por\s+at[eé]|at[eé]|abaixo\s+de|menos\s+de|no\s+m[aá]ximo|menor\s+que)\s*"
    r"(?:r\$\s*)?(\d{1,3}(?:\.\d{3})*(?:,\d{1,2})?|\d+(?:[.,]\d{1,2})?)"
    r"(?:\s*(?:reais|real|conto|contos|pila|pilas|r\$))?\b",
    re.IGNORECASE,
)

_COUPON_NON_CODES = {
    "para",
    "ativo",
    "ativos",
    "valido",
    "válido",
    "desconto",
    "disponivel",
    "disponível",
    "hoje",
    "agora",
    "algum",
    "alguma",
    "kabum",
    "amazon",
    "aliexpress",
    "shopee",
    "pichau",
    "terabyte",
    "magalu",
}

_SPECIFIC_COUPON_RE = re.compile(
    r"\b(?:com\s+)?cupom\s*:?\s+([A-Za-z0-9_-]{4,})\b",
    re.IGNORECASE,
)

_GENERIC_COUPON_RE = re.compile(
    r"\b(?:com\s+cupom(?:\s+de\s+desconto)?|tem\s+cupom)\b",
    re.IGNORECASE,
)

_KNOWN_STORES: list[tuple[re.Pattern[str], str]] = [
    (
        re.compile(r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?kabum\b", re.IGNORECASE),
        "Kabum",
    ),
    (
        re.compile(r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?amazon\b", re.IGNORECASE),
        "Amazon",
    ),
    (
        re.compile(
            r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?ali\s*express\b", re.IGNORECASE
        ),
        "AliExpress",
    ),
    (
        re.compile(r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?shopee\b", re.IGNORECASE),
        "Shopee",
    ),
    (
        re.compile(
            r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?mercado\s*livre\b", re.IGNORECASE
        ),
        "Mercado Livre",
    ),
    (
        re.compile(r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?pichau\b", re.IGNORECASE),
        "Pichau",
    ),
    (
        re.compile(
            r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?terabyte(?:shop)?\b", re.IGNORECASE
        ),
        "Terabyte",
    ),
    (
        re.compile(
            r"\b(?:na|no|da|do|em)?\s*(?:loja\s+)?(?:magalu|magazine\s+luiza)\b",
            re.IGNORECASE,
        ),
        "Magalu",
    ),
]

_LEADING_FILLER_RE = re.compile(
    r"^(?:ol[aá]|oi|bom\s+dia|boa\s+tarde|boa\s+noite|por\s+favor|"
    r"voc[eê]\s+tem|vc\s+tem|teria|tem|algum|alguma|alguns|algumas|"
    r"me\s+mostra|mostra|quero|procuro|busco|estou\s+procurando|"
    r"ofertas?\s+de|promo[cç][oõaã](?:es|o)?\s+de)\b[\s,:-]*",
    re.IGNORECASE,
)

_TRAILING_FILLER_RE = re.compile(
    r"[\s,:-]*\b(?:em\s+promo[cç][aã]o|na\s+promo[cç][aã]o|em\s+oferta|"
    r"com\s+desconto|barat[oa]s?|hoje|agora|a[ií])\s*$",
    re.IGNORECASE,
)


def _parse_price_value(raw: str) -> Decimal | None:
    cleaned = raw.strip()
    if "," in cleaned and "." in cleaned:
        normalized = cleaned.replace(".", "").replace(",", ".")
    elif "," in cleaned:
        normalized = cleaned.replace(",", ".")
    else:
        normalized = cleaned
    try:
        value = Decimal(normalized)
    except InvalidOperation:
        return None
    return value if value > 0 else None


def extract_search_query_ie(user_text: str) -> OfferSearchQuery:
    """Deterministically extract price, coupon, store, and clean product query from PT text."""
    working = user_text.strip()
    if not working:
        return OfferSearchQuery()

    max_price: Decimal | None = None
    price_match = _MAX_PRICE_RE.search(working)
    if price_match:
        max_price = _parse_price_value(price_match.group(1))
        working = f"{working[:price_match.start()]} {working[price_match.end():]}"

    coupon_keyword: str | None = None
    only_with_coupon = False

    specific_coupon_match = _SPECIFIC_COUPON_RE.search(working)
    if specific_coupon_match:
        candidate_code = specific_coupon_match.group(1).strip()
        if candidate_code.lower() not in _COUPON_NON_CODES:
            coupon_keyword = candidate_code
            working = (
                f"{working[:specific_coupon_match.start()]} "
                f"{working[specific_coupon_match.end():]}"
            )

    generic_coupon_match = _GENERIC_COUPON_RE.search(working)
    if generic_coupon_match:
        only_with_coupon = True
        working = (
            f"{working[:generic_coupon_match.start()]} "
            f"{working[generic_coupon_match.end():]}"
        )

    store: str | None = None
    for pattern, canonical_store in _KNOWN_STORES:
        store_match = pattern.search(working)
        if store_match:
            store = canonical_store
            working = f"{working[:store_match.start()]} {working[store_match.end():]}"
            break

    working = working.strip(" ?!.,;:-")
    while True:
        updated = _LEADING_FILLER_RE.sub("", working).strip(" ?!.,;:-")
        if updated == working:
            break
        working = updated

    while True:
        updated = _TRAILING_FILLER_RE.sub("", working).strip(" ?!.,;:-")
        if updated == working:
            break
        working = updated

    cleaned_product = re.sub(r"\s+", " ", working).strip()
    return OfferSearchQuery(
        product_keyword=cleaned_product or None,
        coupon_keyword=coupon_keyword,
        store=store,
        max_price=max_price,
        only_with_coupon=only_with_coupon,
    )


class DeterministicQueryIntentParser:
    """Implements QueryIntentParserProtocol using fast deterministic IE rules."""

    async def parse_query(self, user_text: str) -> OfferSearchQuery:
        """Extract OfferSearchQuery filters without calling a generative LLM."""
        return extract_search_query_ie(user_text)
