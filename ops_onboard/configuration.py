# YAML files seed customer adapters; persisted versions become the runtime source of truth.
# Configuration is validated through the same Pydantic contract regardless of whether it arrives
# from a form or the API.

from __future__ import annotations

from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from ops_onboard.db import ROOT, ConfigVersion, Customer
from ops_onboard.domain import CustomerConfig
from ops_onboard.errors import NotFound, StaleVersion


# safe_load reads configuration data without constructing arbitrary Python objects. Parsing and
# structural failures become readable errors; CustomerConfig checks the adapter semantics.
def parse_config(text: str) -> CustomerConfig:
    try:
        return CustomerConfig.model_validate(yaml.safe_load(text))
    except (yaml.YAMLError, KeyError, TypeError) as exc:
        raise ValueError(f"Invalid customer configuration: {exc}") from exc


# Resolve the customer first, then read exactly its active version. This prevents accidentally
# applying another customer's adapter or choosing a historical setup by insertion order.
def get_config(session: Session, customer_id: str) -> tuple[CustomerConfig, int]:
    customer = session.get(Customer, customer_id)
    if not customer:
        raise NotFound(f"Unknown customer: {customer_id}")
    row = session.scalar(select(ConfigVersion).where(ConfigVersion.customer_id == customer_id, ConfigVersion.version == customer.active_version))
    return CustomerConfig.model_validate(row.config), row.version


# Use optimistic version checking to reject stale edits, then append a complete version instead
# of updating old history. The caller owns commit/rollback, allowing setup creation and
# ingestion to succeed atomically.
def save_config(session: Session, config: CustomerConfig, expected_version: int | None = None) -> int:
    customer = session.get(Customer, config.customer_id)
    if customer:
        if expected_version is None or customer.active_version != expected_version:
            raise StaleVersion("Configuration changed or version was omitted; reload before saving")
        customer.active_version += 1
        customer.name = config.name
    else:
        if expected_version not in (None, 0):
            raise ValueError("New customers must start at version 0")
        customer = Customer(id=config.customer_id, name=config.name, active_version=1)
        session.add(customer)
        session.flush()
    session.add(ConfigVersion(customer_id=config.customer_id, version=customer.active_version, config=config.model_dump(mode="json")))
    session.flush()
    return customer.active_version


# Seed only customers that do not exist. Repeated initialization must preserve approved setup
# edits and operational history rather than restoring demo defaults.
def seed_configs(session: Session, directory: Path | None = None) -> None:
    for path in sorted((directory or ROOT / "configs").glob("*.yaml")):
        config = parse_config(path.read_text(encoding="utf-8"))
        if session.get(Customer, config.customer_id) is None:
            save_config(session, config)
