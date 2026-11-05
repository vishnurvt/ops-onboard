import pytest

from airportops.service import Platform


# Give each test a real temporary SQLite database and seeded adapters, then dispose its engine.
# This verifies persistence behavior while isolating tests from user history.
@pytest.fixture
def platform(tmp_path):
    service = Platform(f"sqlite:///{tmp_path / 'test.db'}")
    service.initialize()
    yield service
    service.factory.kw["bind"].dispose()
