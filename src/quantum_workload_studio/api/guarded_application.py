"""Fixed loopback foreground entrypoint; only launched by private guardian CLI."""

# Keep module imports numerical/SDK-free: spawn workers re-import this module.
import json
import sys
from pathlib import Path


def fixed_app(session, root):
    """Serve the built UI from the same loopback origin as its guarded API."""
    from fastapi.staticfiles import StaticFiles

    from quantum_workload_studio.api.app import create_app

    app = create_app(
        enable_quantum=False,
        experimental_enabled=True,
        experimental_session=session,
        browser_origins={"http://127.0.0.1:8765"},
    )
    app.mount(
        "/", StaticFiles(directory=Path(root) / "frontend/dist", html=True), name="guarded-ui"
    )
    return app


def main(config_path):
    import asyncio

    import uvicorn

    from quantum_workload_studio.api.guarded_session import GuardedSession, NonquantumSession
    from quantum_workload_studio.execution.one_use_authorization import private_directory

    path = Path(config_path)
    private_directory(path.parent)
    config = json.loads(path.read_text())
    if config["verification"]:
        import importlib.abc
        import importlib.machinery
        import os

        from quantum_workload_studio.execution import local, local_b1

        def denied(*args, **kwargs):
            with (Path(config["state"]) / "forbidden.jsonl").open("a") as f:
                f.write(
                    json.dumps({"pid": os.getpid(), "forbidden": "quantum dispatch or SDK import"})
                    + "\n"
                )
            raise AssertionError("guarded nonquantum session forbids genuine execution")

        class Loader(importlib.abc.Loader):
            def create_module(self, spec):
                return None

            def exec_module(self, module):
                denied()

        class Guard(importlib.abc.MetaPathFinder):
            def find_spec(self, fullname, path=None, target=None):
                if fullname.split(".")[0] in {"qiskit", "qiskit_aer"}:
                    return importlib.machinery.ModuleSpec(fullname, Loader())

        sys.meta_path.insert(0, Guard())
        local._qaoa_worker = denied
        local_b1.b1_worker = denied
        local_b1.run_b1 = denied
    if config["verification"]:
        from quantum_workload_studio.execution.session_channel import atomic_record

        atomic_record(
            Path(config["state"]) / "verification-guards.json",
            {
                "parent_guards_active": True,
                "denied": ["run_b1", "b1_worker", "TSP default worker", "quantum SDK imports"],
            },
        )
    session = NonquantumSession(config) if config["verification"] else GuardedSession(config)
    app = fixed_app(session, config["root"])

    class FixedServer(uvicorn.Server):
        async def startup(self, sockets=None):
            await super().startup(sockets=sockets)
            if not self.started:
                raise RuntimeError("loopback server failed to start")
            session.rpc("server_ready")

            async def close_after_attempt():
                import time

                from quantum_workload_studio.execution.foreground_session import (
                    ProcessIdentity,
                    same_process,
                )

                guardian = ProcessIdentity(**config["guardian"])
                while not session.done.is_set():
                    if time.time() >= config["expires_at"] or not same_process(guardian):
                        if app.state.active_cancel is not None:
                            app.state.active_cancel.set()
                        break
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.25)
                self.should_exit = True

            self._close_task = asyncio.create_task(close_after_attempt())

    server = FixedServer(
        uvicorn.Config(
            app,
            host="127.0.0.1",
            port=8765,
            workers=1,
            reload=False,
            timeout_keep_alive=1,
            timeout_graceful_shutdown=1,
            access_log=False,
        )
    )
    server.run()


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("guardian-owned config required")
    main(sys.argv[1])
