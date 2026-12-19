"""Message cleaning and noise-filtering contracts."""

import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_TRACKING_PARAM_NAMES = {
    "fbclid",
    "gclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "psc",
    "ref",
    "ref_",
    "smid",
    "source",
    "tag",
}

_INVISIBLE_CHARS_RE = re.compile(r"[\u200b\u200c\u200d\ufeff\u00ad]+")
_WHITESPACE_RE = re.compile(r"\s+")
_EMOJI_ONLY_RE = re.compile(
    r"^[\s\U0001F300-\U0001FAFF\u2600-\u27BF\uFE00-\uFE0F]+$",
    flags=re.UNICODE,
)
_PRICE_SIGNAL_RE = re.compile(r"R\$\s*\d+(?:[.,]\d+)*", re.IGNORECASE)
_COUPON_SIGNAL_RE = re.compile(r"\bcupom\s*:?\s*[A-Za-z0-9_-]{3,}", re.IGNORECASE)
_URL_SIGNAL_RE = re.compile(r"https?://\S+", re.IGNORECASE)


def clean_message_text(text: str) -> str:
    """Normalize noisy whitespace and invisible chars while keeping prices, coupons, and URLs."""
    without_invisible = _INVISIBLE_CHARS_RE.sub("", text)
    return _WHITESPACE_RE.sub(" ", without_invisible).strip()


def is_candidate_promo(text: str) -> bool:
    """Return True if the message appears to contain promotion/offer signals."""
    cleaned = clean_message_text(text)
    if not cleaned or _EMOJI_ONLY_RE.fullmatch(cleaned):
        return False

    return bool(
        _PRICE_SIGNAL_RE.search(cleaned)
        or _COUPON_SIGNAL_RE.search(cleaned)
        or _URL_SIGNAL_RE.search(cleaned)
    )


def normalize_offer_url(url: str) -> str:
    """Strip common tracking/affiliate query parameters and normalize host/path casing."""
    stripped = url.strip()
    if not stripped:
        return ""
    parts = urlsplit(stripped)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    path = parts.path.rstrip("/") or "/"
    kept_params = [
        (key, val)
        for key, val in parse_qsl(parts.query, keep_blank_values=False)
        if not (
            key.lower().startswith("utm_")
            or key.lower().startswith("aff_")
            or key.lower() in _TRACKING_PARAM_NAMES
        )
    ]
    query = urlencode(sorted(kept_params))
    return urlunsplit((scheme, netloc, path, query, ""))
