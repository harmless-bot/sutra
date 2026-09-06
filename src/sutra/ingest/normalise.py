"""Value-level normalisation shared by every parser.

Cross-domain correlation at minute resolution is only possible if a phone
number, an amount, and a timestamp mean the same thing regardless of which
institution supplied them. All the fiddly, unglamorous work of getting there
lives here so that parsers stay thin and the rules never see a raw string.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import phonenumbers
from dateutil import parser as dateparser

IST = timedelta(hours=5, minutes=30)
DEFAULT_REGION = "IN"

_DIGITS = re.compile(r"\D+")


def msisdn(value: str | None, region: str = DEFAULT_REGION) -> str | None:
    """Normalise any Indian mobile rendering to E.164 (+91XXXXXXXXXX).

    Operators variously supply 9876543210, 09876543210, 919876543210,
    +91-98765 43210 and 0091 9876543210 — sometimes several within one file.
    Without this, the same subscriber appears as five distinct entities and the
    entire link analysis silently fragments.
    """
    if not value:
        return None
    raw = str(value).strip()
    if not raw:
        return None
    try:
        parsed = phonenumbers.parse(raw, region)
        if phonenumbers.is_valid_number(parsed):
            return phonenumbers.format_number(parsed, phonenumbers.PhoneNumberFormat.E164)
    except phonenumbers.NumberParseException:
        pass

    # Fall back to digit surgery for synthetic/test ranges that libphonenumber
    # correctly rejects as not-really-allocated.
    digits = _DIGITS.sub("", raw)
    for prefix in ("0091", "91", "0"):
        if digits.startswith(prefix) and len(digits) > 10:
            digits = digits[len(prefix):]
            break
    if len(digits) == 10:
        return f"+91{digits}"
    return f"+{digits}" if digits else None


def amount(value: str | float | None) -> float | None:
    """Parse an amount written in any Indian statement convention.

    Handles '1,25,000.00' (Indian grouping), '1,250.00' (western), '1250.00 Cr',
    '(1,250.00)' for negatives, and stray currency symbols or NBSPs.
    """
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(" ", " ")  # noqa: RUF001  (NBSP is deliberate: banks emit it)
    negative = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    s = re.sub(r"(?i)\b(inr|rs\.?|cr|dr)\b", "", s)
    s = s.replace("₹", "").replace(",", "").strip()
    if not s:
        return None
    try:
        parsed = float(s)
    except ValueError:
        return None
    return -parsed if negative else parsed


def to_utc(value, *, assume_ist: bool = True, dayfirst: bool = True) -> datetime | None:
    """Parse any supplied timestamp into timezone-aware UTC.

    `assume_ist` matters more than it looks: bank and operator exports routinely
    omit an offset entirely. Treating a naive '14/08/2026 10:07' as UTC would
    shift every Indian record by 5h30m and destroy exactly the minute-level
    coupling the product exists to find.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)) or (
        isinstance(value, str) and value.strip().isdigit() and len(value.strip()) >= 9
    ):
        epoch = float(value)
        if epoch > 1e11:  # milliseconds
            epoch /= 1000.0
        return datetime.fromtimestamp(epoch, tz=UTC)
    else:
        try:
            dt = dateparser.parse(str(value).strip(), dayfirst=dayfirst)
        except (ValueError, OverflowError, TypeError):
            return None
        if dt is None:
            return None
    if dt.tzinfo is None:
        return (dt - IST).replace(tzinfo=UTC) if assume_ist else dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def duration_seconds(value) -> int:
    """Accept 45, '45', '00:45', '01:23:45' or '02:33' (mm:ss) alike."""
    if value is None or value == "":
        return 0
    s = str(value).strip()
    if s.isdigit():
        return int(s)
    parts = s.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return 0
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    return 0


def imei(value: str | None) -> str | None:
    """Strip formatting and any software-version suffix (IMEISV is 16 digits)."""
    if not value:
        return None
    digits = _DIGITS.sub("", str(value))
    if len(digits) >= 15:
        return digits[:15]
    return digits or None


def clean(value) -> str:
    """Collapse whitespace in free-text fields like statement narration."""
    return re.sub(r"\s+", " ", str(value or "")).strip()
