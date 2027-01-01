"""Frozen semantic/order negatives; freshly valid chains, no process execution."""

import copy
import hashlib
import json
from pathlib import Path

import pytest

from quantum_workload_studio.execution.b1_journal import (
    accounting_consistent,
    approved_predecessor,
    assemble_report,
    canonical,
    evidence_report,
    samples_from_evidence,
)

BASE = Path(__file__).resolve().parents[1] / "fixtures/accounting-baseline"


def rewrite(path, streams):
    path.mkdir()
    (path / "attempt.json").write_bytes((BASE / "attempt.json").read_bytes())
    for actor, events in streams.items():
        previous = None
        with (path / f"{actor}.jsonl").open("w") as f:
            for sequence, event in enumerate(events):
                event = copy.deepcopy(event)
                event.pop("sha256", None)
                event["sequence"] = sequence
                event["previous_sha256"] = previous
                previous = hashlib.sha256(canonical(event)).hexdigest()
                event["sha256"] = previous
                f.write(canonical(event).decode() + "\n")


def fixture():
    return {
        actor: [json.loads(line) for line in (BASE / f"{actor}.jsonl").read_text().splitlines()]
        for actor in ["worker", "parent"]
    }


# Independently frozen expected trusted counts (received, delivered, decoded).
CASES = [
    ("A", (4, 4, 4), True),
    ("B", (4, 4, 0), False),
    ("C", (4, 0, 0), False),
    ("D", (4, 0, 0), False),
    ("E", (4, 4, 0), False),
    ("F", (4, 4, 0), False),
    ("G", (4, 4, 0), False),
    ("H", (4, 0, 0), False),
    ("I", (4, 0, 0), False),
    ("J", (4, 4, 0), False),
    ("K", (4, 4, 4), False),
    ("L", (4, 4, 4), False),
    ("M", (4, 0, 0), False),
    ("N", (4, 4, 0), False),
    ("O", (4, 0, 0), False),
]


@pytest.mark.parametrize("case,expected,complete", CASES)
def test_frozen_cases(tmp_path, case, expected, complete):
    streams = fixture()
    parent = streams["parent"]

    def find(kind):
        return next(e for e in parent if e["kind"] == kind)

    if case in {"B", "C", "D"}:
        removed = {
            "B": {"result_returned"},
            "C": {"raw_result"},
            "D": {"result_returned", "raw_result"},
        }[case]
        streams["parent"] = [e for e in parent if e["kind"] not in removed]
    if case in {"E", "F", "G"}:
        first, second = {
            "E": ("result_returned", "raw_result"),
            "F": ("raw_result", "validated"),
            "G": ("validated", "evaluation_completed"),
        }[case]
        a, b = parent.index(find(first)), parent.index(find(second))
        parent[a], parent[b] = parent[b], parent[a]
    if case == "H":
        find("raw_result")["data"]["raw_counts"] = {"0000": 4}
    if case == "I":
        find("raw_result")["data"]["logical_to_classical"] = [3, 2, 1, 0]
    if case == "J":
        parent.insert(parent.index(find("raw_result")), copy.deepcopy(find("raw_result")))
    if case == "K":
        terminal = find("attempt_completed")
        parent.remove(terminal)
        parent.insert(0, terminal)
    if case == "L":
        event = copy.deepcopy(streams["worker"][1])
        event["kind"] = "invocation_intent"
        event["data"] = {"evaluation": 1}
        streams["worker"].append(event)
    if case == "M":
        streams["parent"] = [
            e
            for e in parent
            if e["kind"]
            not in {"result_returned", "raw_result", "validated", "evaluation_completed"}
        ]
    if case == "N":
        streams["parent"] = [
            e for e in parent if e["kind"] not in {"validated", "evaluation_completed"}
        ]
    if case == "O":
        find("raw_result")["data"]["raw_counts"] = {"1001": "4"}
    path = tmp_path / "journal"
    rewrite(path, streams)
    report = evidence_report(path)
    assert (
        report["recorded_received_shots"],
        report["parent_delivered_shots"],
        report["decoded_shots"],
    ) == expected
    assert (report["evidence_completeness"] == "complete") == complete
    assert accounting_consistent(report)
    assert report["unvalidated_recorded_shots"] >= 0
    if expected[2] == 0:
        assert report["best_verified_feasible_across_trace"] is None
    else:
        assert report["best_verified_feasible_across_trace"]["original_objective"] == 1
    if not complete:
        assert not approved_predecessor(
            assemble_report({"execution_status": "completed", "failures": []}, report)
        )
    if case == "D":
        assert report["persisted_validation_claims"][0]["raw_shots"] == 4
        assert report["unresolved_evaluation_ids"] == [0]
    if case == "L":
        assert report["unresolved_evaluation_ids"] == [1]


@pytest.mark.parametrize(
    "change",
    [
        "negative",
        "decoded_above_delivery",
        "delivery_above_receipt",
        "bad_partition",
        "negative_unvalidated",
    ],
)
def test_P_impossible_counts(tmp_path, change):
    path = tmp_path / "journal"
    rewrite(path, fixture())
    e = evidence_report(path)
    key, value = {
        "negative": ("decoded_shots", -1),
        "decoded_above_delivery": ("decoded_shots", 5),
        "delivery_above_receipt": ("parent_delivered_shots", 5),
        "bad_partition": ("verified_feasible_shots", 9),
        "negative_unvalidated": ("unvalidated_recorded_shots", -1),
    }[change]
    e[key] = value
    assert not accounting_consistent(e)
    with pytest.raises(ValueError, match="accounting"):
        samples_from_evidence(e)
    assert not approved_predecessor({"evidence": e})


def test_separate_hash_corruption(tmp_path):
    path = tmp_path / "journal"
    rewrite(path, fixture())
    p = path / "parent.jsonl"
    p.write_bytes(p.read_bytes().replace(b'"requested"', b'"interrupted"', 1))
    e = evidence_report(path)
    assert e["failures"] and e["evidence_completeness"] != "complete"
