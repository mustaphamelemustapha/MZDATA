"""Sanitize upstream vendor errors before returning them to normal users."""

from __future__ import annotations

import re
from typing import Optional

_VENDOR_WORD_RE = re.compile(
    r"\b(?:smeplug|telecom_abode|telecom_abude|telecom abode|telecomabode|amigo|bbkdata|"
    r"clubkonnect|vtpass|boltnet|simplug|autosync|mzdata|b1datasub|switch|nellobytes|payvessel)\b",
    re.IGNORECASE,
)
_BRACKET_PREFIX_RE = re.compile(r"^\s*\[[^\]]{2,40}\]\s*")
_INTERNAL_ERROR_LEAK_RE = re.compile(
    r"(traceback|fatal:|file \"|http\s*[45]\d\d|status\s*[45]\d\d|api key is not configured|"
    r"not configured or inactive|provider reported failure|provider routing failed|"
    r"non-json|invalid json|remote protocol|connecterror|readerror|base_price|cost_price|"
    r"provider_plan_id|provider_raw|sqlalchemy|psycopg|"
    r"insufficient\s*(?:wallet\s*)?balance|insufficient[\s_-]*(?:fund|funds|credit|airtime|money)|"
    r"wallet\s*balance\s*(?:is\s*)?(?:low|not\s*enough|insufficient|empty)|"
    r"current\s*balance\s*is|add\s*funds\s*to|not\s*enough\s*(?:to\s*purchase|balance|funds)|"
    r"invalid\s*(?:developer\s*)?(?:api\s*key|token|credentials)|account\s*suspended|"
    r"pin\s*field\s*is\s*required|ip\s*(?:not\s*)?(?:whitelisted|allowed)|"
    r"no\s*healthy\s*upstream|active\s*sim\s*to\s*dispense|unauthenticated|unauthorized|forbidden)",
    re.IGNORECASE,
)


def sanitize_public_error(
    raw: Optional[str],
    fallback: str = "Service temporarily unavailable. Your wallet has been refunded.",
) -> str:
    """Return a safe user-facing error message without admin-only upstream wallet/auth details."""
    text = _BRACKET_PREFIX_RE.sub("", str(raw or "")).strip()
    if not text:
        return fallback
    if len(text) > 260 or "\n" in text or ("{" in text and "}" in text):
        return fallback
    if _VENDOR_WORD_RE.search(text) or _INTERNAL_ERROR_LEAK_RE.search(text):
        return fallback
    return text
