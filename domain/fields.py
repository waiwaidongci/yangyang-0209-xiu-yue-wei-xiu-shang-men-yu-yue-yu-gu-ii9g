"""Validation for typed commands and explicit replay clocks."""
from datetime import datetime, timezone
from math import isfinite

from runtime.errors import BusinessError


def text(body, key, *, default=None, maximum=180):
    value = body.get(key, default)
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= maximum:
        raise BusinessError(f"{key} must be text between 1 and {maximum} characters", 400, code="invalid_field")
    return value.strip()


def integer(body, key, *, minimum=0, maximum=2**31-1, default=None):
    value = body.get(key, default)
    if type(value) is not int or not minimum <= value <= maximum:
        raise BusinessError(f"{key} must be an integer between {minimum} and {maximum}", 400, code="invalid_field")
    return value


def number(body, key, *, minimum=0, maximum=1, default=None):
    value = body.get(key, default)
    if type(value) not in (int, float) or not minimum <= value <= maximum or not isfinite(value):
        raise BusinessError(f"{key} must be a finite number between {minimum} and {maximum}", 400, code="invalid_field")
    return float(value)


def one_of(body, key, choices, *, default=None):
    value = text(body, key, default=default)
    if value not in choices:
        raise BusinessError(f"{key} must be one of {', '.join(choices)}", 400, code="invalid_field")
    return value


def stamp(body, key="at"):
    return integer(body, key, maximum=4_102_444_800, default=int(datetime.now(timezone.utc).timestamp()))


def found(row, message):
    if row is None:
        raise BusinessError(message, 404, code="not_found")
    return row


def require(condition, message, *, code="business_rule", status=409):
    if not condition:
        raise BusinessError(message, status, code=code)
