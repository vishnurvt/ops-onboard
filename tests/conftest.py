import os

import pytest
from sqlalchemy import create_engine, text

from ops_onboard.service import Platform

POSTGRES = os.environ.get("OPS_ONBOARD_TEST_POSTGRES_URL")


@pytest.fixture
def database_url(tmp_path, request):
    """An empty database per test: a SQLite file, or a PostgreSQL schema when a server is given."""
    if not POSTGRES:
        yield f"sqlite:///{tmp_path / 'test.db'}"
        return
    schema = f"test_{os.getpid()}_{abs(hash(request.node.nodeid))}"
    admin = create_engine(POSTGRES, isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        connection.execute(text(f'CREATE SCHEMA "{schema}"'))
    yield f"{POSTGRES}?options=-csearch_path%3D{schema}"
    with admin.connect() as connection:
        connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
    admin.dispose()


@pytest.fixture
def platform(database_url):
    service = Platform(database_url)
    service.initialize()
    yield service
    service.factory.kw["bind"].dispose()
