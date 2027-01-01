"""Fixed NONQUANTUM substitute for guarded-session verification only."""

import importlib.abc
import json
import os
import sys


class DenyNumericalSDK(importlib.abc.MetaPathFinder):
    def __init__(self, log_path):
        self.log_path = log_path

    def find_spec(self, fullname, path=None, target=None):
        if fullname.split(".")[0] in {"numpy", "scipy", "qiskit", "qiskit_aer"}:
            with self.log_path.open("a") as f:
                f.write(json.dumps({"pid": os.getpid(), "forbidden": fullname}) + "\n")
            raise AssertionError("nonquantum worker forbids numerical/quantum SDK import")
        return None


def worker(send, payload):
    from pathlib import Path

    sys.meta_path.insert(
        0, DenyNumericalSDK(Path(payload["session_barrier"]["state"]) / "forbidden.jsonl")
    )
    from quantum_workload_studio.execution.b1_journal import Journal
    from quantum_workload_studio.execution.session_channel import worker_barrier

    journal = Journal(payload["journal_path"], "worker")
    try:
        journal.append("worker_observed", pid=os.getpid(), source="SYNTHETIC NONQUANTUM")
        provenance = worker_barrier(payload["session_barrier"], entry_module=__name__)
        journal.append("worker_observed", pre_sdk_barrier=provenance, source="SYNTHETIC NONQUANTUM")
        n = len(payload["research"]["artifact"]["variables"])
        counts = {"1001": 16, "0000": 48} if n == 4 else {"00100001": 16, "00000000": 48}
        receipt = {
            "evaluation": 0,
            "raw_counts": counts,
            "logical_to_classical": list(range(n)),
            "seed": 900001,
            "source": "SYNTHETIC GUARDED TEST, NO SAMPLER",
        }
        send.send({"kind": "circuit", "logical_to_classical": list(range(n))})
        journal.append("invocation_intent", evaluation=0, source="SYNTHETIC NONQUANTUM")
        journal.append("result_returned", evaluation=0)
        journal.append("raw_result", **receipt)
        send.send({"kind": "samples", **receipt})
        send.send(
            {
                "kind": "evaluation_loss",
                "evaluation": 0,
                "normalized_loss": 0,
                "penalized_mean_unscaled": 0,
                "source": "SYNTHETIC TEST",
            }
        )
        send.send(
            {
                "kind": "completed",
                "optimizer": {
                    "success": False,
                    "status": 3,
                    "nfev": 1,
                    "message": "NONQUANTUM fixture; no optimizer executed",
                },
            }
        )
    except BaseException as error:
        journal.append("error", type=type(error).__name__, message=str(error))
        send.send(
            {
                "kind": "error",
                "type": type(error).__name__,
                "message": "nonquantum worker readiness or fixture failed",
            }
        )
    finally:
        journal.close()
        send.close()
