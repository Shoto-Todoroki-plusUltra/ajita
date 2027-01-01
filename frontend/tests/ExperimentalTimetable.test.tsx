import {
  act,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, expect, it, vi } from "vitest";
import { ExperimentalTimetable } from "../src/ExperimentalTimetable";
import fixtures from "../src/experimentalFixtures.json" with { type: "json" };
import examples from "./fixtures/experimental.json" with { type: "json" };

const capability = (state = "restricted_test_mode") => ({
  state,
  genuine_execution_available: false,
  mode: "synthetic_test_only",
  supported_fixtures: ["B0", "B1"],
  unsupported_workload_state: "unsupported_workload",
  release_blocker: "parent_death_cleanup_unverified",
});
const response = (data: unknown, ok = true, status = 200) => ({
  ok,
  status,
  json: async () => data,
});
function mock(
  data: unknown = examples.complete,
  state = "restricted_test_mode",
) {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response(capability(state)))
    .mockResolvedValue(response(data));
  vi.stubGlobal("fetch", fetch);
  return fetch;
}
afterEach(() => vi.unstubAllGlobals());

it.each([
  "disabled",
  "dependencies_unavailable",
  "genuine_execution_unavailable",
])("unavailable capability %s never exposes a run button", async (state) => {
  mock(undefined, state);
  render(<ExperimentalTimetable />);
  await waitFor(() =>
    expect(screen.queryByText(/Loading experimental/)).not.toBeInTheDocument(),
  );
  expect(
    screen.queryByRole("button", { name: "Run synthetic integration test" }),
  ).not.toBeInTheDocument();
});
it.each([{}, { ...capability(), genuine_execution_available: true }])(
  "incompatible capability fails closed",
  async (value) => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(response(value)));
    render(<ExperimentalTimetable />);
    expect(
      await screen.findByText(/Capability request failed/),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  },
);
it("request failure stays unavailable", async () => {
  vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new Error("network")));
  render(<ExperimentalTimetable />);
  expect(
    await screen.findByText(/Capability request failed/),
  ).toBeInTheDocument();
});
it("sends only frozen fixture, displays separate dimensions and no TSP rates", async () => {
  const fetch = mock();
  render(<ExperimentalTimetable />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: "Run synthetic integration test",
    }),
  );
  const result = await screen.findByRole("region", {
    name: "Synthetic integration result",
  });
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ fixture: "B0" });
  expect(
    within(result).getByText("SYNTHETIC TEST — NONQUANTUM DATA"),
  ).toBeVisible();
  expect(within(result).getByText("false / 3")).toBeVisible();
  expect(
    within(result).getByRole("table", {
      name: "Validated synthetic timetable",
    }),
  ).toBeVisible();
  expect(
    screen.queryByText(/512 equally likely|1.171875%|nine-bit/),
  ).not.toBeInTheDocument();
});
it.each(["worker_only", "lying_objective"] as const)(
  "shows partial %s without a trusted timetable",
  async (mode) => {
    mock(examples[mode]);
    render(<ExperimentalTimetable />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Run synthetic integration test",
      }),
    );
    const result = await screen.findByRole("region", {
      name: "Synthetic integration result",
    });
    expect(within(result).getByText("partial")).toBeVisible();
    expect(within(result).getByText("sealed")).toBeVisible();
    expect(
      screen.queryByRole("table", { name: "Validated synthetic timetable" }),
    ).not.toBeInTheDocument();
    if (mode === "lying_objective")
      expect(
        within(result).getByText(/Reported issue: contradictory_evidence/),
      ).toBeVisible();
  },
);
it.each(["no_feasible", "unknown", "write_failure"])(
  "handles %s without invented values",
  async (mode) => {
    const data = structuredClone(examples.complete);
    data.assignment = null as never;
    data.best_original_objective_across_trace = null as never;
    data.absolute_gap = null as never;
    if (mode === "unknown") {
      for (const key of [
        "received_shots",
        "delivered_shots",
        "decoded_shots",
        "feasible_shots",
        "invalid_shots",
        "unvalidated_shots",
      ] as const)
        data[key] = null as never;
      data.evidence_completeness = "unknown";
      data.exact_reference = null as never;
    } else {
      data.feasible_shots = 0;
      data.invalid_shots = 4;
    }
    if (mode === "write_failure") {
      data.result_persistence = "failed";
      data.seal_status = "failed";
      data.result_sha256 = null as never;
      data.issue = "finalization_failed";
    }
    mock(data);
    render(<ExperimentalTimetable />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Run synthetic integration test",
      }),
    );
    const result = await screen.findByRole("region", {
      name: "Synthetic integration result",
    });
    expect(within(result).getByText(/No trusted feasible/)).toBeVisible();
    expect(
      screen.queryByRole("table", { name: "Validated synthetic timetable" }),
    ).not.toBeInTheDocument();
    if (mode === "unknown")
      expect(
        within(result).getByText(/Evidence proportions unavailable/),
      ).toBeVisible();
    if (mode === "write_failure")
      expect(
        within(result).getByText(/Reported issue: finalization_failed/),
      ).toBeVisible();
  },
);
it("busy is reported without retry", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response(capability()))
    .mockResolvedValue(response({}, false, 503));
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentalTimetable />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: "Run synthetic integration test",
    }),
  );
  expect(await screen.findByText(/Server unavailable or busy/)).toBeVisible();
  expect(fetch).toHaveBeenCalledTimes(2);
});
it("prevents duplicates and rejects stale responses after fixture change", async () => {
  let resolve!: (value: unknown) => void;
  const pending = new Promise((r) => {
    resolve = r;
  });
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response(capability()))
    .mockReturnValueOnce(pending)
    .mockResolvedValue(response(examples.complete));
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentalTimetable />);
  const run = await screen.findByRole("button", {
    name: "Run synthetic integration test",
  });
  fireEvent.click(run);
  fireEvent.click(run);
  expect(fetch).toHaveBeenCalledTimes(2);
  const signal = fetch.mock.calls[1][1].signal as AbortSignal;
  fireEvent.change(screen.getByLabelText("Frozen integration workload"), {
    target: { value: "B1" },
  });
  expect(signal.aborted).toBe(true);
  await act(async () => resolve(response(examples.complete)));
  expect(
    screen.queryByRole("region", { name: "Synthetic integration result" }),
  ).not.toBeInTheDocument();
  await userEvent.click(run);
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ fixture: "B1" });
  expect(
    await screen.findByText(/Incompatible or mismatched result rejected/),
  ).toBeVisible();
});
it("cancel aborts browser ownership without claiming worker termination", async () => {
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response(capability()))
    .mockImplementation(() => new Promise(() => {}));
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentalTimetable />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: "Run synthetic integration test",
    }),
  );
  const signal = fetch.mock.calls[1][1].signal as AbortSignal;
  await userEvent.click(screen.getByRole("button", { name: "Cancel request" }));
  expect(signal.aborted).toBe(true);
  expect(
    screen.getByText(/Worker termination is not established/),
  ).toBeVisible();
});
it("metadata is bound to authoritative fixture identity", () => {
  expect(fixtures.B0.fixtureSha256).toBe(
    "6288adbab65a00fd091344e71d80a25a1a326aa7ec21813ba2e0bc6e068a63e2",
  );
  expect(fixtures.B1.instance.rooms).toHaveLength(2);
});

it("loading and unmount retain explicit AbortController ownership", () => {
  const fetch = vi.fn().mockImplementation(() => new Promise(() => {}));
  vi.stubGlobal("fetch", fetch);
  const view = render(<ExperimentalTimetable />);
  expect(screen.getByText(/Loading experimental capability/)).toBeVisible();
  expect(screen.queryByRole("button")).not.toBeInTheDocument();
  const signal = fetch.mock.calls[0][1].signal as AbortSignal;
  view.unmount();
  expect(signal.aborted).toBe(true);
});
it("B1 valid result uses its own frozen rooms and identity", async () => {
  const value = structuredClone(examples.complete);
  value.fixture = "B1";
  value.instance_hash = fixtures.B1.instanceHash;
  const fetch = mock(value);
  render(<ExperimentalTimetable />);
  fireEvent.change(
    await screen.findByLabelText("Frozen integration workload"),
    { target: { value: "B1" } },
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Run synthetic integration test" }),
  );
  const grid = await screen.findByRole("table", {
    name: "Validated synthetic timetable",
  });
  expect(within(grid).getByRole("columnheader", { name: "R2" })).toBeVisible();
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ fixture: "B1" });
});
it("failed seal is independent of persisted partial evidence", async () => {
  const value = structuredClone(examples.worker_only);
  value.seal_status = "failed";
  value.issue = "finalization_failed";
  mock(value);
  render(<ExperimentalTimetable />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: "Run synthetic integration test",
    }),
  );
  const result = await screen.findByRole("region", {
    name: "Synthetic integration result",
  });
  expect(within(result).getByText("persisted")).toBeVisible();
  expect(within(result).getByText("failed")).toBeVisible();
  expect(within(result).getByText("partial")).toBeVisible();
  expect(
    within(result).getByText(/Reported issue: finalization_failed/),
  ).toBeVisible();
});

it.each(["impossible_partition", "zero_feasible_assignment", "changed_budget"])(
  "rejects incompatible %s response",
  async (mode) => {
    const value = structuredClone(examples.complete);
    if (mode === "impossible_partition") value.decoded_shots = 99;
    if (mode === "zero_feasible_assignment") {
      value.feasible_shots = 0;
      value.invalid_shots = 4;
    }
    if (mode === "changed_budget") value.maximum_requested_shots = 256;
    mock(value);
    render(<ExperimentalTimetable />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: "Run synthetic integration test",
      }),
    );
    expect(
      await screen.findByText(/Incompatible or mismatched result rejected/),
    ).toBeVisible();
    expect(
      screen.queryByRole("table", { name: "Validated synthetic timetable" }),
    ).not.toBeInTheDocument();
  },
);

it("shows genuine action only for authorized capability and labels local CPU result", async () => {
  const cap = {
    ...capability(),
    state: "authorized_local_session",
    genuine_execution_available: true,
    mode: "local_cpu_quantum",
    reserved_fixture: "B0",
  };
  const result = {
    ...examples.complete,
    execution_mode: "local_cpu_quantum",
    backend: "statevector_cpu",
    genuine_execution: true,
    requested_shots_per_evaluation: 64,
    maximum_requested_shots: 256,
  };
  const fetch = vi
    .fn()
    .mockResolvedValueOnce(response(cap))
    .mockResolvedValue(response(result));
  vi.stubGlobal("fetch", fetch);
  render(<ExperimentalTimetable />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Run local quantum simulation" }),
  );
  expect(
    await screen.findByRole("region", { name: "Local CPU simulation result" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByText("SYNTHETIC TEST — NONQUANTUM DATA"),
  ).not.toBeInTheDocument();
  expect(fetch.mock.calls[1][1].body).toBe(JSON.stringify({ fixture: "B0" }));
});

it("rejects synthetic data returned for an authorized genuine request", async () => {
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(
        response({
          ...capability(),
          state: "authorized_local_session",
          genuine_execution_available: true,
          mode: "local_cpu_quantum",
          reserved_fixture: "B0",
        }),
      )
      .mockResolvedValue(response(examples.complete)),
  );
  render(<ExperimentalTimetable />);
  fireEvent.click(
    await screen.findByRole("button", { name: "Run local quantum simulation" }),
  );
  expect(
    await screen.findByText(/Incompatible or mismatched result/),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("table", {
      name: "Validated local simulation timetable",
    }),
  ).not.toBeInTheDocument();
});

it("keeps guarded nonquantum session visibly synthetic", async () => {
  const cap = {
    ...capability(),
    state: "restricted_guarded_test_mode",
    genuine_execution_available: false,
    mode: "guarded_nonquantum_test",
    reserved_fixture: "B0",
  };
  const result = {
    ...examples.complete,
    execution_mode: "guarded_nonquantum_test",
    backend: "guarded_nonquantum_executor",
    genuine_execution: false,
    requested_shots_per_evaluation: 64,
    maximum_requested_shots: 256,
  };
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(response(cap))
      .mockResolvedValue(response(result)),
  );
  render(<ExperimentalTimetable />);
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Run synthetic integration test",
    }),
  );
  expect(
    await screen.findByRole("region", { name: "Synthetic integration result" }),
  ).toBeInTheDocument();
  expect(
    screen.queryByRole("button", { name: "Run local quantum simulation" }),
  ).not.toBeInTheDocument();
});

it.each(["local_cpu_quantum", "guarded_nonquantum_test"])(
  "pending controls use mode-neutral wording in %s",
  async (mode) => {
    const genuine = mode === "local_cpu_quantum";
    const cap = {
      ...capability(),
      state: genuine
        ? "authorized_local_session"
        : "restricted_guarded_test_mode",
      mode,
      reserved_fixture: "B0",
      genuine_execution_available: genuine,
    };
    const fetch = vi
      .fn()
      .mockResolvedValueOnce(response(cap))
      .mockImplementation(() => new Promise(() => {}));
    vi.stubGlobal("fetch", fetch);
    render(<ExperimentalTimetable />);
    await userEvent.click(
      await screen.findByRole("button", {
        name: genuine
          ? "Run local quantum simulation"
          : "Run synthetic integration test",
      }),
    );
    expect(screen.getByText(/Waiting for the response/)).toBeVisible();
    expect(
      screen.queryByText(/Waiting for the synthetic response/),
    ).not.toBeInTheDocument();
    const signal = fetch.mock.calls[1][1].signal as AbortSignal;
    await userEvent.click(
      screen.getByRole("button", { name: "Cancel request" }),
    );
    expect(signal.aborted).toBe(true);
  },
);

it("guarded nonquantum cleanup wording distinguishes process observations from intercepted data", async () => {
  const cap = {
    ...capability(),
    state: "restricted_guarded_test_mode",
    mode: "guarded_nonquantum_test",
    reserved_fixture: "B0",
    genuine_execution_available: false,
  };
  const result = {
    ...examples.complete,
    execution_mode: "guarded_nonquantum_test",
    backend: "guarded_nonquantum_executor",
    genuine_execution: false,
    requested_shots_per_evaluation: 64,
    maximum_requested_shots: 256,
  };
  vi.stubGlobal(
    "fetch",
    vi
      .fn()
      .mockResolvedValueOnce(response(cap))
      .mockResolvedValue(response(result)),
  );
  render(<ExperimentalTimetable />);
  await userEvent.click(
    await screen.findByRole("button", {
      name: "Run synthetic integration test",
    }),
  );
  const region = await screen.findByRole("region", {
    name: "Synthetic integration result",
  });
  await userEvent.click(
    within(region).getByText("Timing, resources and integrity details"),
  );
  expect(
    within(region).getByText(/Guarded nonquantum execution metadata/),
  ).toBeVisible();
  expect(
    within(region).queryByText(/Synthetic adapter metadata/),
  ).not.toBeInTheDocument();
});
