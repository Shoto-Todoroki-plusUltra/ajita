"""Durable actor-specific execution evidence journal. No solver, sampler, or quantum imports.

Each actor has one writer and its own append-only stream. This is diagnostic
integrity, not authentication or a claim that a persisted intent executed.
"""

import hashlib
import json
import math
import os
import uuid
from pathlib import Path

VERSION = 1
KINDS = {
    "requested",
    "worker_admission_requested",
    "worker_observed",
    "invocation_intent",
    "result_returned",
    "raw_result",
    "validated",
    "evaluation_completed",
    "optimizer",
    "attempt_completed",
    "interrupted",
    "error",
    "circuit",
}


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class Journal:
    def __init__(self, path, actor="parent"):
        self.path = Path(path)
        if actor not in {"parent", "worker"}:
            raise ValueError("unsupported journal actor")
        self.actor = actor
        self.metadata = json.loads((self.path / "attempt.json").read_text())
        self.sequence = 0
        self.previous = None
        self.file = self.path / f"{actor}.jsonl"
        # An actor never resumes a partially used stream or silently retries.
        self.fd = os.open(self.file, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        self.closed = False

    @classmethod
    def create(cls, path, metadata):
        path = Path(path)
        path.mkdir(parents=True, exist_ok=False)
        document = {"schema_version": VERSION, "attempt_id": str(uuid.uuid4()), **metadata}
        data = canonical(document) + b"\n"
        with (path / "attempt.json").open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        # Persist newly created directory entries where supported; fail closed.
        fd = os.open(path, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        return cls(path)

    def append(self, kind, **data):
        if kind not in KINDS or self.closed:
            raise ValueError("unsupported event or closed journal")
        event = {
            "schema_version": VERSION,
            "attempt_id": self.metadata["attempt_id"],
            "actor": self.actor,
            "sequence": self.sequence,
            "previous_sha256": self.previous,
            "kind": kind,
            "data": data,
        }
        encoded = canonical(event)
        # Single actor/writer. A partial write is retained and must not be resumed.
        record = canonical({**event, "sha256": hashlib.sha256(encoded).hexdigest()}) + b"\n"
        view = memoryview(record)
        try:
            while view:
                count = os.write(self.fd, view)
                if count <= 0:
                    raise OSError("journal short write")
                view = view[count:]
            os.fsync(self.fd)
        except BaseException:
            self.close()
            raise
        self.sequence += 1
        self.previous = hashlib.sha256(encoded).hexdigest()
        return event

    def close(self):
        if not self.closed:
            os.close(self.fd)
            self.closed = True


def read_journal(path):
    """Read only complete, hash-valid prefixes. Retain diagnostics, never skip damage."""
    path = Path(path)
    metadata = json.loads((path / "attempt.json").read_text())
    if metadata.get("schema_version") != VERSION:
        raise ValueError("unknown journal version")
    events, errors = [], []
    for actor in ("worker", "parent"):
        file = path / f"{actor}.jsonl"
        if not file.exists():
            continue
        previous = None
        for sequence, line in enumerate(file.read_bytes().splitlines(keepends=True)):
            try:
                if not line.endswith(b"\n"):
                    raise ValueError("truncated final record")
                event = json.loads(line)
                if not isinstance(event, dict) or not isinstance(event.get("data"), dict):
                    raise ValueError("malformed event record")
                actual = event.pop("sha256")
                expected = hashlib.sha256(canonical(event)).hexdigest()
                if (
                    actual != expected
                    or event["schema_version"] != VERSION
                    or event["attempt_id"] != metadata["attempt_id"]
                    or event["actor"] != actor
                    or event["sequence"] != sequence
                    or event["previous_sha256"] != previous
                    or event["kind"] not in KINDS
                ):
                    raise ValueError("journal identity/order/hash mismatch")
                previous = actual
                events.append(event)
            except (ValueError, KeyError, TypeError) as exc:
                errors.append({"actor": actor, "sequence": sequence, "message": str(exc)})
                break
    return metadata, events, errors


def _legacy_evidence_report(path):
    """Reconcile every observed evaluation; persisted receipts are authoritative."""
    metadata, events, errors = read_journal(path)
    options = metadata.get("options", {})
    limit, shots = options.get("max_evaluations"), options.get("shots")
    if (
        type(limit) is not int
        or not 1 <= limit <= 4
        or type(shots) is not int
        or not 1 <= shots <= 64
    ):
        raise ValueError("unsupported journal budgets")
    mode = metadata.get("evidence_mode")
    if mode is None:
        mode = (
            "synthetic"
            if metadata.get("evidence_origin", "").startswith("SYNTHETIC")
            else "execution"
        )
    if mode not in {"synthetic", "execution"}:
        raise ValueError("unsupported evidence mode")
    entries, seen, failures, optimizer, terminal = {}, set(), list(errors), None, []
    evaluation_kinds = {
        "invocation_intent",
        "result_returned",
        "raw_result",
        "validated",
        "evaluation_completed",
    }

    def issue(message, evaluation=None):
        failures.append({"message": message, "evaluation": evaluation})

    for event in events:
        kind, data, actor = event["kind"], event["data"], event["actor"]
        evaluation = data.get("evaluation")
        if kind in evaluation_kinds:
            if type(evaluation) is not int or not 0 <= evaluation < limit:
                issue("invalid evaluation identity", repr(evaluation))
                continue
            identity = (actor, kind, evaluation)
            if identity in seen:
                issue("duplicate evaluation identity", evaluation)
                continue
            seen.add(identity)
            row = entries.setdefault(
                evaluation, {"flags": set(), "raw_by_actor": {}, "validation": None}
            )
            if kind == "invocation_intent":
                if actor != "worker":
                    if mode != "synthetic":
                        issue("nonworker invocation observation in execution record", evaluation)
                row["flags"].add("intent")
            elif kind == "result_returned":
                if actor == "worker" and "intent" not in row["flags"]:
                    issue("result before invocation intent", evaluation)
                row["flags"].add(actor + "_returned")
            elif kind == "raw_result":
                if actor == "worker" and "worker_returned" not in row["flags"]:
                    issue("raw result before returned marker", evaluation)
                counts = data.get("raw_counts")
                if (
                    not isinstance(counts, dict)
                    or not counts
                    or any(
                        not isinstance(k, str) or type(v) is not int or v < 1
                        for k, v in counts.items()
                    )
                ):
                    issue("malformed raw count record", evaluation)
                    continue
                row["raw_by_actor"][actor] = data
                other = "worker" if actor == "parent" else "parent"
                if other in row["raw_by_actor"] and canonical(data) != canonical(
                    row["raw_by_actor"][other]
                ):
                    issue("conflicting worker/parent raw result", evaluation)
                if sum(counts.values()) != shots:
                    issue("requested/received shot mismatch", evaluation)
            elif kind == "validated":
                raw = row["raw_by_actor"].get("worker", row["raw_by_actor"].get("parent"))
                if raw is None:
                    issue("validation without recorded raw result", evaluation)
                    continue
                result = data.get("validation")
                observed = sum(raw["raw_counts"].values())
                try:
                    if (
                        not isinstance(result, dict)
                        or any(
                            type(result[k]) is not int or result[k] < 0
                            for k in ["raw_shots", "feasible_shots", "invalid_shots"]
                        )
                        or result["raw_shots"] != observed
                        or result["feasible_shots"] + result["invalid_shots"] != observed
                        or not isinstance(result["decoded_rows"], list)
                    ):
                        raise ValueError("invalid totals")
                    decoded_rows = result["decoded_rows"]
                    for decoded in decoded_rows:
                        if (
                            not isinstance(decoded, dict)
                            or type(decoded["count"]) is not int
                            or decoded["count"] < 1
                            or type(decoded["validation"]["feasible"]) is not bool
                            or (
                                decoded["validation"]["feasible"]
                                and (
                                    type(decoded["original_objective"]) not in {int, float}
                                    or not math.isfinite(decoded["original_objective"])
                                )
                            )
                        ):
                            raise ValueError("invalid decoded row")
                    if (
                        sum(d["count"] for d in decoded_rows) != observed
                        or sum(d["count"] for d in decoded_rows if d["validation"]["feasible"])
                        != result["feasible_shots"]
                        or {d["raw_display"]: d["count"] for d in decoded_rows} != raw["raw_counts"]
                        or len(decoded_rows) != len(raw["raw_counts"])
                    ):
                        raise ValueError("row/count contradiction")
                except (KeyError, TypeError, ValueError) as exc:
                    issue("malformed/contradictory validation record: " + str(exc), evaluation)
                    continue
                row["validation"] = result
            elif kind == "evaluation_completed":
                if actor != "parent" or row["validation"] is None:
                    issue("completion before parent validation", evaluation)
                row["flags"].add("completed")
        elif kind == "optimizer":
            optimizer = data
        elif kind == "attempt_completed":
            terminal.append(data)
            if actor != "parent" or data.get("execution_status") != "completed":
                issue("contradictory terminal completion status")
        elif kind in {"error", "interrupted"}:
            failures.append({"kind": kind, **data})
    if len(terminal) > 1:
        issue("duplicate terminal completion")
    raw, validations, counts, gaps = {}, {}, {}, []
    delivered, unknown = 0, []
    for evaluation, row in sorted(entries.items()):
        receipts, flags = row["raw_by_actor"], row["flags"]
        receipt = receipts.get("worker", receipts.get("parent"))
        missing = []
        if mode == "execution" or "intent" in flags:
            if "intent" not in flags:
                missing.append("invocation_intent")
            if "worker_returned" not in flags and (
                mode == "execution" or "parent_returned" not in flags
            ):
                missing.append("worker_result_returned")
            if mode == "execution" and "worker" not in receipts:
                missing.append("worker_raw_receipt")
        if receipt is None:
            missing.append("raw_receipt")
            unknown.append(evaluation)
        else:
            raw[evaluation] = receipt
            for key, count in receipt["raw_counts"].items():
                counts[key] = counts.get(key, 0) + count
        if "parent" in receipts:
            delivered += sum(receipts["parent"]["raw_counts"].values())
        if row["validation"] is None:
            missing.append("validation")
        else:
            validations[evaluation] = row["validation"]
        if "completed" not in flags:
            missing.append("evaluation_completion")
        if missing:
            gaps.append({"evaluation": evaluation, "missing_evidence": missing})
    complete = bool(terminal) and bool(entries) and not failures and not gaps
    if terminal and not complete:
        issue("completion assertion lacks complete consistent evidence")
    decoded = sum(v["raw_shots"] for v in validations.values())
    feasible = sum(v["feasible_shots"] for v in validations.values())
    rows = [row for value in validations.values() for row in value["decoded_rows"]]
    best = min(
        (row for row in rows if row["validation"]["feasible"]),
        key=lambda row: row["original_objective"],
        default=None,
    )
    has_return = any(any(k.endswith("_returned") for k in e["flags"]) for e in entries.values())
    state = (
        "returned_result_observed_and_recorded"
        if raw
        else "result_returned_receipt_not_recorded"
        if has_return
        else "invocation_may_have_started_outcome_unknown"
        if entries
        else "no_sampler_invocation_established"
    )
    return {
        "schema_version": VERSION,
        "accounting_version": 2,
        "attempt": metadata,
        "evidence_mode": mode,
        "events": events,
        "sampling_evidence_state": state,
        "evidence_completeness": "complete" if complete else "partial" if events else "empty",
        "execution_authenticity": "not authenticated by this journal",
        "requested_shots_per_evaluation": shots,
        "maximum_requested_shots": shots * limit,
        "recorded_received_shots": sum(counts.values()),
        "parent_delivered_shots": delivered,
        "decoded_shots": decoded,
        "verified_feasible_shots": feasible,
        "verified_invalid_shots": decoded - feasible,
        "unvalidated_recorded_shots": sum(counts.values()) - decoded,
        "unresolved_evaluation_ids": [g["evaluation"] for g in gaps],
        "incomplete_evaluations": gaps,
        "unknown_receipt_evaluation_ids": unknown,
        "evaluation_lifecycle": {
            i: {
                "observed_stages": sorted(row["flags"]),
                "raw_receipt_actors": sorted(row["raw_by_actor"]),
            }
            for i, row in sorted(entries.items())
        },
        "raw_counts": counts,
        "raw_results": raw,
        "validations": validations,
        "best_verified_feasible_across_trace": best,
        "final_parameter_result": None,
        "final_parameter_note": "not separately evaluated or inferred from trace-best",
        "optimizer_reported": optimizer,
        "optimizer_convergence_verified": None,
        "failures": failures,
    }


def evidence_report(path):
    """Accounting v3: execution-mode trusted subsets require both actor receipts.

    Original events/claims remain intact. No cross-actor chronology is inferred.
    Explicit synthetic mode preserves supplied-readout semantics.
    """
    report = _legacy_evidence_report(path)
    report["accounting_version"] = 3
    if report["evidence_mode"] == "synthetic":
        report["accounting_scope"] = "explicit synthetic supplied-readout semantics"
        return report
    events = report["events"]
    requirements = {
        "worker": ["invocation_intent", "result_returned", "raw_result"],
        "parent": ["result_returned", "raw_result", "validated", "evaluation_completed"],
    }
    ids = set(report["evaluation_lifecycle"])
    raw, delivered, trusted, gaps = {}, 0, {}, {}
    extra_failures = []
    invalid = set()
    for evaluation in sorted(ids):
        by_actor = {}
        missing = []
        for actor, kinds in requirements.items():
            selected = {
                kind: [
                    e
                    for e in events
                    if e["actor"] == actor
                    and e["kind"] == kind
                    and type(e["data"].get("evaluation")) is int
                    and e["data"]["evaluation"] == evaluation
                ]
                for kind in kinds
            }
            by_actor[actor] = selected
            missing.extend(
                actor + ":" + kind for kind, records in selected.items() if len(records) != 1
            )
            present = [records[0]["sequence"] for records in selected.values() if len(records) == 1]
            if present != sorted(present):
                missing.append(actor + ":stage_order")
                invalid.add(evaluation)
        worker = by_actor["worker"]["raw_result"]
        parent = by_actor["parent"]["raw_result"]
        receipt = worker[0]["data"] if len(worker) == 1 else None

        def valid_counts(data):
            counts = data.get("raw_counts") if isinstance(data, dict) else None
            return (
                isinstance(counts, dict)
                and bool(counts)
                and all(isinstance(k, str) and type(v) is int and v > 0 for k, v in counts.items())
            )

        if valid_counts(receipt):
            raw[evaluation] = receipt
        else:
            missing.append("worker:valid_raw_result")
        matched = (
            bool(parent)
            and evaluation in raw
            and all(canonical(item["data"]) == canonical(raw[evaluation]) for item in parent)
        )
        # Matching payloads may still be in invalid actor order: retain counts as
        # delivered observations, but never trust downstream validation in that case.
        if matched:
            delivered += sum(receipt["raw_counts"].values())
        else:
            missing.append("parent:matching_raw_result")
        receipt_stages = missing.copy()
        # A missing completion alone does not erase valid prior decoding; validation
        # requires valid receipt stages and its own correct order, not completion.
        receipt_stages = [m for m in receipt_stages if m != "parent:evaluation_completed"]
        legacy_validation = report["validations"].get(evaluation)
        if legacy_validation is not None and not receipt_stages:
            trusted[evaluation] = legacy_validation
        elif legacy_validation is not None:
            missing.append("trusted_validation_excluded")
        if missing:
            gaps[evaluation] = sorted(set(missing))
    # Preserve old detected gaps (including missing completion/invalid counts).
    for gap in report["incomplete_evaluations"]:
        gaps.setdefault(gap["evaluation"], []).extend(gap["missing_evidence"])
    terminal = [e for e in events if e["kind"] == "attempt_completed"]
    if terminal:
        end = terminal[0]
        if any(
            e["actor"] == "parent"
            and e["kind"] in {"result_returned", "raw_result", "validated", "evaluation_completed"}
            and e["sequence"] > end["sequence"]
            for e in events
        ):
            extra_failures.append({"message": "premature terminal before parent evaluation stages"})
    for evaluation, reasons in gaps.items():
        extra_failures.append(
            {
                "evaluation": evaluation,
                "message": "execution receipt/stage contract incomplete",
                "missing_evidence": sorted(set(reasons)),
            }
        )
    counts = {}
    for data in raw.values():
        for display, count in data["raw_counts"].items():
            counts[display] = counts.get(display, 0) + count
    decoded = sum(value["raw_shots"] for value in trusted.values())
    feasible = sum(value["feasible_shots"] for value in trusted.values())
    rows = [row for value in trusted.values() for row in value["decoded_rows"]]
    best = min(
        (row for row in rows if row["validation"]["feasible"]),
        key=lambda row: row["original_objective"],
        default=None,
    )
    report.update(
        accounting_scope="trusted execution receipts and ordered validation",
        persisted_validation_claims=report["validations"],
        persisted_parent_receipt_claims=[
            e for e in events if e["actor"] == "parent" and e["kind"] == "raw_result"
        ],
        raw_results=raw,
        raw_counts=counts,
        recorded_received_shots=sum(counts.values()),
        parent_delivered_shots=delivered,
        decoded_shots=decoded,
        verified_feasible_shots=feasible,
        verified_invalid_shots=decoded - feasible,
        unvalidated_recorded_shots=sum(counts.values()) - decoded,
        validations=trusted,
        best_verified_feasible_across_trace=best,
        unresolved_evaluation_ids=sorted(gaps),
        incomplete_evaluations=[
            {"evaluation": i, "missing_evidence": sorted(set(reasons))}
            for i, reasons in sorted(gaps.items())
        ],
        unknown_receipt_evaluation_ids=sorted(ids - set(raw)),
        failures=[*report["failures"], *extra_failures],
    )
    if (
        report["failures"]
        or gaps
        or not (report["recorded_received_shots"] == delivered == decoded)
    ):
        report["evidence_completeness"] = "partial" if events else "empty"
    return report


def accounting_consistent(evidence):
    """Reject impossible summaries even if a caller asserts completeness."""
    try:
        received, delivered, decoded, feasible, invalid, unvalidated = (
            evidence[k]
            for k in [
                "recorded_received_shots",
                "parent_delivered_shots",
                "decoded_shots",
                "verified_feasible_shots",
                "verified_invalid_shots",
                "unvalidated_recorded_shots",
            ]
        )
        return (
            all(
                type(n) is int and n >= 0
                for n in [received, delivered, decoded, feasible, invalid, unvalidated]
            )
            and decoded <= delivered <= received
            and feasible + invalid == decoded
            and unvalidated == received - decoded
            and (
                evidence.get("evidence_completeness") != "complete"
                or received == delivered == decoded
            )
        )
    except (KeyError, TypeError):
        return False


def samples_from_evidence(evidence):
    """Same accounting for successful, interrupted and outer-exception reports."""
    if evidence.get("evidence_mode") == "execution" and not accounting_consistent(evidence):
        raise ValueError("inconsistent trusted execution accounting")
    total, decoded = evidence.get("recorded_received_shots"), evidence.get("decoded_shots")
    feasible, invalid = (
        evidence.get("verified_feasible_shots"),
        evidence.get("verified_invalid_shots"),
    )
    best = evidence.get("best_verified_feasible_across_trace")
    return {
        "raw_counts": evidence.get("raw_counts"),
        "raw_shots": total,
        "recorded_received_shots": total,
        "parent_delivered_shots": evidence.get("parent_delivered_shots"),
        "decoded_shots": decoded,
        "feasible_shots": feasible,
        "invalid_shots": invalid,
        "unvalidated_recorded_shots": evidence.get("unvalidated_recorded_shots"),
        "unknown_receipt_evaluation_ids": evidence.get("unknown_receipt_evaluation_ids"),
        "feasible_fraction": feasible / total if total and feasible is not None else None,
        "invalid_fraction": invalid / total if total and invalid is not None else None,
        "best_feasible": best,
        "candidate_outcome": "feasible"
        if best
        else "no_feasible_sample"
        if decoded == total and decoded
        else "no_verified_feasible_candidate",
        "accounting_note": "raw_shots means durable received shots; invalid covers decoded shots only; zero recorded shots does not prove zero actual sampling",
    }


def assemble_report(result, evidence):
    """Do not permit a clean supervisor exit to override incomplete evidence."""
    result = dict(result)
    samples = samples_from_evidence(evidence)
    reference = result.get("reference", {})
    if reference.get("proven_infeasible"):
        samples["candidate_outcome"] = "no_feasible_original_solution"
    result.update(evidence=evidence, samples=samples)
    result["failures"] = [*result.get("failures", []), *evidence.get("failures", [])]
    if (
        result.get("execution_status") == "completed"
        and evidence.get("evidence_completeness") != "complete"
    ):
        result["execution_status"] = "evidence_incomplete"
    best = samples["best_feasible"]
    result["absolute_optimality_gap"] = (
        best["original_objective"] - reference["objective"]
        if best and reference.get("proven_optimal")
        else None
    )
    result["accounting_version"] = evidence.get("accounting_version", 2)
    return result


def approved_predecessor(result):
    """Pure fail-closed B0 result check. The harness also re-reads its journal."""
    try:
        evidence, samples = result["evidence"], result["samples"]
        expected = samples_from_evidence(evidence)
        return bool(
            accounting_consistent(evidence)
            and result["execution_status"] == "completed"
            and not result.get("failures")
            and evidence["evidence_mode"] == "execution"
            and evidence["evidence_completeness"] == "complete"
            and not evidence["failures"]
            and not evidence["unresolved_evaluation_ids"]
            and evidence["recorded_received_shots"] > 0
            and all(samples[k] == expected[k] for k in expected)
            and samples["best_feasible"] is not None
            and evidence["final_parameter_result"] is None
            and result.get("worker_alive_after_cleanup") is False
            and result.get("worker_exitcode") == 0
            and result.get("forced_cleanup") is False
        )
    except (KeyError, TypeError, ValueError):
        return False


def persist_result(path, result):
    """Serialize first, then exclusively write. Failed writes never touch the journal."""
    encoded = json.dumps(result, indent=2, allow_nan=False).encode() + b"\n"
    with Path(path).open("xb") as stream:
        stream.write(encoded)
        stream.flush()
        os.fsync(stream.fileno())


def failure_report(path, error):
    """Outer reporting failures cannot erase a durable prefix or invent no sampling."""
    try:
        evidence = evidence_report(path)
    except (OSError, ValueError, KeyError, TypeError) as journal_error:
        evidence = {
            "sampling_evidence_state": "unknown_journal_unavailable",
            "evidence_completeness": "unknown",
            "recorded_received_shots": None,
            "journal_error": {"type": type(journal_error).__name__, "message": str(journal_error)},
        }
    return {
        "execution_status": "attempt_error",
        "evidence": evidence,
        "failures": [{"type": type(error).__name__, "message": str(error)}],
        "samples": samples_from_evidence(evidence),
    }


def receive_evaluation(
    journal, evaluation, seed, shots, parameters, wiring, invoke, counts_of, source
):
    """Narrow receipt boundary; callable injection is for synthetic tests only.

    Caller remains responsible for its unchanged budget and original validator.
    An intent persisted before invoking the callable conservatively means MAY run.
    """
    journal.append(
        "invocation_intent",
        evaluation=evaluation,
        seed=seed,
        requested_shots=shots,
        parameters_beta_gamma=parameters,
    )
    returned = invoke()
    journal.append("result_returned", evaluation=evaluation)
    raw = counts_of(returned)
    event = {
        "kind": "samples",
        "source": source,
        "evaluation": evaluation,
        "seed": seed,
        "parameters_beta_gamma": parameters,
        "logical_to_classical": wiring,
        "raw_counts": raw,
    }
    journal.append("raw_result", **{k: v for k, v in event.items() if k != "kind"})
    return event
