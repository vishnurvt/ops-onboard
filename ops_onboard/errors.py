"""Expected failures that callers can tell apart. All are ValueErrors, so existing handling holds."""
from __future__ import annotations


class NotFound(ValueError):
    """The airline, run or issue does not exist in the requested scope."""


class StaleVersion(ValueError):
    """The setup changed after the caller read it; reload before writing."""
