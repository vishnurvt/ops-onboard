"""API keys. A key is scoped to one airline, or to '*' for the operators who run onboarding.

An airline's key can send that airline's events and read its own results. It cannot change the
setup, review an issue or run the acceptance checks: a customer does not sign off its own
integration.
"""
from __future__ import annotations

import hmac
import os
from dataclasses import dataclass

from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

OPERATOR = "*"
MIN_KEY_LENGTH = 16


@dataclass(frozen=True)
class ApiKeys:
    entries: tuple[tuple[str, str], ...] = ()

    @classmethod
    def from_env(cls) -> ApiKeys:
        keys = cls.parse(os.environ.get("OPS_ONBOARD_API_KEYS", ""))
        if not keys.entries and os.environ.get("OPS_ONBOARD_REQUIRE_AUTH", "0") == "1":
            raise RuntimeError("OPS_ONBOARD_REQUIRE_AUTH is set but OPS_ONBOARD_API_KEYS is empty")
        return keys

    @classmethod
    def parse(cls, text: str) -> ApiKeys:
        """Read 'scope=key' pairs separated by commas, e.g. '*=<operator key>,alpha=<alpha key>'."""
        entries = []
        for item in filter(None, (part.strip() for part in text.split(","))):
            scope, separator, key = item.partition("=")
            if not separator or not scope.strip() or len(key.strip()) < MIN_KEY_LENGTH:
                raise RuntimeError(f"OPS_ONBOARD_API_KEYS entries must be scope=key with a key of at least {MIN_KEY_LENGTH} characters")
            entries.append((scope.strip(), key.strip()))
        return cls(tuple(entries))

    def scope_of(self, presented: str) -> str | None:
        found = None
        # Compare against every key so timing does not reveal which one came close.
        for scope, key in self.entries:
            if hmac.compare_digest(key.encode(), presented.encode()):
                found = scope
        return found


bearer = HTTPBearer(auto_error=False, description="Only needed when the server sets OPS_ONBOARD_API_KEYS.")


def caller_scope(request: Request, credentials: HTTPAuthorizationCredentials | None = Depends(bearer)) -> str:
    keys: ApiKeys = request.app.state.keys
    if not keys.entries:
        return OPERATOR
    scope = keys.scope_of(credentials.credentials) if credentials else None
    if scope is None:
        raise HTTPException(401, "Provide a valid API key as a bearer token", headers={"WWW-Authenticate": "Bearer"})
    return scope


def require_operator(scope: str = Depends(caller_scope)) -> None:
    if scope != OPERATOR:
        raise HTTPException(403, "This action needs an operator key")


def require_airline(customer_id: str, scope: str = Depends(caller_scope)) -> None:
    if scope not in (OPERATOR, customer_id):
        raise HTTPException(403, "This key belongs to a different airline")
