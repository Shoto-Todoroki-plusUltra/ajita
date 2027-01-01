"""Generate deterministic SYNTHETIC execution-shaped accounting records; no worker or SDK."""

import json
import tempfile
from pathlib import Path

from quantum_workload_studio.execution.b1_journal import Journal, canonical
from quantum_workload_studio.execution.local_b1 import Trace, smoke_options
from quantum_workload_studio.execution.research_mapping import B1ResearchInput, artifact_digest
from quantum_workload_studio.models.timetable import TimetableInstance
from quantum_workload_studio.qubo.timetable import compile_qubo


def generate(root, destination):
    instance = TimetableInstance.model_validate_json(
        (root / "examples/research_mapping/B0.json").read_text()
    )
    artifact = compile_qubo(instance, penalty=6, scale=1)
    research = B1ResearchInput(
        schema_version=1,
        artifact=artifact,
        artifact_sha256=artifact_digest(artifact),
        normalization="ising_l1",
    )
    options = smoke_options().model_copy(update={"shots": 4})
    with tempfile.TemporaryDirectory() as scratch:
        parent = Journal.create(
            Path(scratch) / "journal",
            {
                "evidence_mode": "execution",
                "evidence_origin": "SYNTHETIC UNIT FIXTURE; NO PROCESSES OR SAMPLING",
                "instance_sha256": instance.instance_hash(),
                "artifact_sha256": research.artifact_sha256,
                "options": options.model_dump(),
            },
        )
        worker = Journal(parent.path, "worker")
        parent.append("requested")
        trace = Trace(instance, research, options, parent)
        trace.on_event({"kind": "circuit", "logical_to_classical": [0, 1, 2, 3]})
        receipt = {
            "evaluation": 0,
            "seed": 900001,
            "logical_to_classical": [0, 1, 2, 3],
            "raw_counts": {"1001": 1, "0000": 3},
            "source": "SYNTHETIC UNIT FIXTURE",
        }
        worker.append("invocation_intent", evaluation=0)
        worker.append("result_returned", evaluation=0)
        worker.append("raw_result", **receipt)
        trace.on_event({"kind": "samples", **receipt})
        trace.on_event(
            {
                "kind": "evaluation_loss",
                "evaluation": 0,
                "penalized_mean_unscaled": 9.25,
                "normalized_loss": 37 / 72,
            }
        )
        parent.append("attempt_completed", execution_status="completed")
        worker.close()
        parent.close()
        meta = json.loads((parent.path / "attempt.json").read_text())
        meta["attempt_id"] = "00000000-0000-4000-8000-000000000001"
        destination.mkdir(parents=True, exist_ok=True)
        (destination / "attempt.json").write_bytes(canonical(meta) + b"\n")
        for actor in ["worker", "parent"]:
            previous = None
            events = [
                json.loads(x) for x in (parent.path / f"{actor}.jsonl").read_text().splitlines()
            ]
            with (destination / f"{actor}.jsonl").open("wb") as output:
                import hashlib

                for event in events:
                    event.pop("sha256")
                    event["attempt_id"] = meta["attempt_id"]
                    event["previous_sha256"] = previous
                    previous = hashlib.sha256(canonical(event)).hexdigest()
                    event["sha256"] = previous
                    output.write(canonical(event) + b"\n")
