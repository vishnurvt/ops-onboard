"""Hold field matching to its measured quality, so a vocabulary change cannot quietly undo it."""
import pytest

from ops_onboard.evaluation import evaluate
from ops_onboard.matching import profile, propose, subject


@pytest.mark.parametrize("split,coverage", [("tuning", 0.85), ("held_out", 0.5)])
def test_prefilled_mappings_stay_correct_and_useful(split, coverage):
    result = evaluate(split)
    assert result["prefilled_precision"] == 1, result["mistakes"]
    assert result["prefilled_coverage"] >= coverage
    assert result["in_top_three"] >= 0.95


@pytest.mark.parametrize("name", ["flight_id", "flightNumber", "flt_nbr", "FLIGHT_NO", "fltKey"])
def test_naming_styles_reduce_to_the_same_subject(name):
    assert subject(name) == ("flight",)


def test_two_equally_likely_columns_are_left_to_the_engineer():
    rows = [{"flight_no": "AL100", "fltNum": "AL200", "gateCode": "A1"}]
    assert propose(profile(rows)) == {"gate": "gateCode"}


def test_saved_mappings_are_never_replaced_by_a_suggestion():
    rows = [{"flight_no": "AL100", "other": "x"}]
    assert propose(profile(rows), {"flight_id": "other"}) == {"flight_id": "other"}
