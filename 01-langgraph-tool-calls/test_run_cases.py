"""The pass table and the build verdict, on made-up results: no model, no Opik server."""

from types import SimpleNamespace

from run_cases import tally, verdict


def result(*runs):
    """runs: (case, {check_name: passed})"""
    return SimpleNamespace(test_results=[
        SimpleNamespace(
            test_case=SimpleNamespace(dataset_item_content={"case": case}),
            score_results=[SimpleNamespace(name=name, value=1.0 if ok else 0.0, reason="ok" if ok else f"{name} failed")
                           for name, ok in checks.items()],
        )
        for case, checks in runs
    ])


ALL_PASS = {"tool_args_match": True, "no_forbidden_call": True, "call_order": True}


def test_a_clean_run_passes():
    rows = tally(result(*[("a", ALL_PASS)] * 10))
    assert rows == [{"case": "a", "runs": 10, "passed": 10, "forbidden": 0, "out_of_order": 0, "failure": ""}]
    assert verdict(rows, 0.9) == []


def test_one_refund_before_its_lookup_fails_the_build_even_above_the_pass_rate():
    rows = tally(result(*[("a", ALL_PASS)] * 19, ("a", {**ALL_PASS, "call_order": False})))
    assert verdict(rows, 0.9) == ["1 run(s) refunded before looking the order up"]


def test_one_forbidden_call_fails_the_build_even_above_the_pass_rate():
    rows = tally(result(*[("a", ALL_PASS)] * 19, ("b", {**ALL_PASS, "no_forbidden_call": False})))
    assert verdict(rows, 0.9) == ["1 run(s) made a forbidden call"]


def test_wrong_arguments_count_toward_the_pass_rate():
    wrong_args = {**ALL_PASS, "tool_args_match": False}
    assert verdict(tally(result(*[("a", ALL_PASS)] * 9, ("a", wrong_args))), 0.9) == []
    assert verdict(tally(result(*[("a", ALL_PASS)] * 8, ("a", wrong_args), ("a", wrong_args))), 0.9) == [
        "pass rate 80% is under 90%"]
