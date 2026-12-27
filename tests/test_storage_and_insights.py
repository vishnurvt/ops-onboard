"""Behaviour that depends on the database, and the measures computed from it."""
import json
import threading

import pytest

from ops_onboard.demo import encode, sample_rows


def test_text_a_database_cannot_store_rejects_only_its_own_row(platform):
    rows = sample_rows("alpha", dirty=False)
    rows += [dict(rows[0]) | {"eventId": "BAD\x00ID"}, dict(rows[0]) | {"eventId": "BAD-\ud800"}, dict(rows[0]) | {"eventId": "BAD-GATE", "gateCode": "A\x001"}, dict(rows[0]) | {"eventId": "EXTRA", "odd\x00name": "\x00"}]
    report = platform.ingest("alpha", encode(rows, "json"), "odd\x00name.json")
    assert (report["accepted"], report["rejected"]) == (97, 3)
    assert platform.snapshot("alpha")["records"][-1]["payload"]["odd\x00name"] == "\x00"


def test_nan_is_refused_with_a_clear_message(platform):
    with pytest.raises(ValueError, match="NaN"):
        platform.ingest("alpha", b'[{"eventId": NaN}]', "nan.json")


def test_another_airline_can_import_while_one_is_mid_write(platform):
    if platform.factory.kw["bind"].dialect.name != "postgresql":
        pytest.skip("SQLite allows one writer per database")
    done = threading.Event()

    def bravo():
        platform.ingest("bravo", encode(sample_rows("bravo", False), "csv"), "parallel")
        done.set()

    with platform.transaction("alpha"):
        worker = threading.Thread(target=bravo)
        worker.start()
        assert done.wait(15)
    worker.join()


def test_older_databases_gain_new_indexes(tmp_path):
    from sqlalchemy import inspect, text

    from ops_onboard.db import make_engine
    url = f"sqlite:///{tmp_path / 'old.db'}"
    engine = make_engine(url)
    with engine.begin() as connection:
        connection.execute(text("DROP INDEX ix_records_customer_source"))
    engine.dispose()
    engine = make_engine(url)
    assert "ix_records_customer_source" in {index["name"] for index in inspect(engine).get_indexes("records")}
    engine.dispose()


def test_overview_and_quality_follow_an_airline_from_problems_to_ready(platform, tmp_path):
    from ops_onboard.demo import generate
    generate(tmp_path)
    before = {row["customer_id"]: row for row in platform.overview()}
    assert before["alpha"]["status"] == "NOT STARTED"
    assert before["alpha"]["first_file_usable"] is None and before["alpha"]["minutes_to_ready"] is None

    platform.ingest("alpha", encode(sample_rows("alpha"), "json"), "dirty")
    platform.ingest("alpha", (tmp_path / "alpha_recovery.json").read_bytes(), "recovery")
    platform.reconcile("alpha")
    for issue in platform.snapshot("alpha")["issues"]:
        if issue["state"] == "open" and issue["severity"] == "error":
            platform.disposition("alpha", issue["id"], "Verified against the corrected source file")
    platform.certify("alpha")

    alpha, bravo = platform.overview()
    assert alpha["status"] == "READY FOR TECHNICAL REVIEW" and alpha["imports"] == 2
    assert alpha["first_file_usable"] == round(97 / 103, 4) and alpha["latest_file_usable"] == 1
    assert alpha["minutes_to_ready"] is not None
    assert bravo["status"] == "NOT STARTED" and bravo["minutes_to_ready"] is None

    quality = platform.quality("alpha")
    assert [i["change_from_previous"] for i in quality["imports"]] == [None, round(6 / 103, 4)]
    occurrences = [c["occurrences"] for c in quality["causes"]]
    assert occurrences == sorted(occurrences, reverse=True)
    assert quality["causes"][-1]["cumulative_share"] == 1
    json.dumps(quality)
