"""Shape check for the Infoblox API key before it goes into an Authorization header.

Observed 2026-12-14: a pasted key with one stray character made every portal endpoint answer HTTP 500
(not 401), which looked like an outage. So the key is cleaned and checked once, in one place:

* surrounding whitespace is removed (a paste often adds a newline or a space);
* any other character outside printable ASCII is refused, naming only its position;
* a key that is not 64 hex characters is accepted but produces a hint, because Portal user API keys are
  usually 64 hex characters while that format is not documented as guaranteed.

Nothing here prints or logs the key itself.
"""
from __future__ import annotations

import string

USUAL_LENGTH = 64


class ApiKeyError(ValueError):
    """The key cannot be sent as is (a character that does not belong in a header)."""


def clean_api_key(key: str) -> str:
    """Return the key without surrounding whitespace, or raise ApiKeyError naming the bad position."""
    k = (key or "").strip()
    for i, ch in enumerate(k):
        if not 33 <= ord(ch) <= 126:
            raise ApiKeyError(
                f"the Infoblox API key looks malformed: unexpected character at position {i + 1} of {len(k)} "
                "(often a stray character from pasting). Enter the key again.")
    return k


def key_hint(key: str) -> str:
    """'' for a key of the usual shape, else a short hint (length and count of non-hex characters only)."""
    k = (key or "").strip()
    bad = sum(ch not in string.hexdigits for ch in k)
    if len(k) == USUAL_LENGTH and not bad:
        return ""
    extra = f" with {bad} non-hex character(s)" if bad else ""
    return (f"Note: the API key is {len(k)} characters{extra}; Portal API keys are usually {USUAL_LENGTH} hex "
            "characters. A mistyped or badly pasted key can make the portal answer HTTP 500 instead of 401: "
            "enter it again.")
