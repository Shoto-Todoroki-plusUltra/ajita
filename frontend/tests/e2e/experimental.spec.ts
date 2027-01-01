import { test, expect } from "@playwright/test";
import examples from "../fixtures/experimental.json" with { type: "json" };
import fixtures from "../../src/experimentalFixtures.json" with { type: "json" };
const output = process.env.QWS_EVIDENCE_DIR!;
const capability = (state = "restricted_test_mode") => ({
  state,
  genuine_execution_available: false,
  mode: "synthetic_test_only",
  supported_fixtures: ["B0", "B1"],
  unsupported_workload_state: "unsupported_workload",
  release_blocker: "parent_death_cleanup_unverified",
});

test("default classical timetable and unavailable experimental capability", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Classroom timetable" }).click();
  await expect(
    page.getByText(/Experimental execution is disabled/),
  ).toBeVisible();
  await expect(
    page.getByRole("button", { name: "Run synthetic integration test" }),
  ).toHaveCount(0);
  await page.screenshot({
    path: `${output}/default-classical.png`,
    fullPage: true,
  });
  await page.route("**/api/experimental/timetable/local/capability", (r) =>
    r.fulfill({ json: capability("genuine_execution_unavailable") }),
  );
  await page.reload();
  await page.getByRole("button", { name: "Classroom timetable" }).click();
  await expect(
    page.getByText(
      "Genuine execution is unavailable pending separate authorization.",
    ),
  ).toBeVisible();
  await page.screenshot({
    path: `${output}/experimental-unavailable.png`,
    fullPage: true,
  });
});

test("network-intercepted synthetic complete, timeout, contradiction and mobile", async ({
  page,
}) => {
  await page.route("**/api/experimental/timetable/local/capability", (r) =>
    r.fulfill({ json: capability() }),
  );
  let mode: "complete" | "worker_only" | "lying_objective" = "complete";
  const bodies: unknown[] = [];
  await page.route("**/api/experimental/timetable/local/attempt", (r) => {
    bodies.push(r.request().postDataJSON());
    return r.fulfill({ json: examples[mode] });
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Classroom timetable" }).click();
  const run = page.getByRole("button", {
    name: "Run synthetic integration test",
  });
  await run.click();
  const result = page.getByRole("region", {
    name: "Synthetic integration result",
  });
  await expect(
    result.getByText("SYNTHETIC TEST — NONQUANTUM DATA"),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "Validated synthetic timetable" }),
  ).toBeVisible();
  await expect(result.getByText("false / 3")).toBeVisible();
  await page.screenshot({
    path: `${output}/synthetic-complete.png`,
    fullPage: true,
  });
  mode = "worker_only";
  await run.click();
  await expect(result.getByText("timeout", { exact: true })).toBeVisible();
  await expect(result.getByText("partial", { exact: true })).toBeVisible();
  await expect(result.getByText("sealed", { exact: true })).toBeVisible();
  await expect(
    page.getByRole("table", { name: "Validated synthetic timetable" }),
  ).toHaveCount(0);
  await page.screenshot({
    path: `${output}/synthetic-partial-timeout.png`,
    fullPage: true,
  });
  mode = "lying_objective";
  await run.click();
  await expect(
    result.getByText("Reported issue: contradictory_evidence"),
  ).toBeVisible();
  await expect(
    result.getByText("None reported.", { exact: false }),
  ).toBeVisible();
  await page.screenshot({
    path: `${output}/synthetic-contradictory.png`,
    fullPage: true,
  });
  await page.setViewportSize({ width: 390, height: 844 });
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true);
  await page.screenshot({
    path: `${output}/experimental-mobile.png`,
    fullPage: true,
  });
  expect(bodies).toEqual([
    { fixture: "B0" },
    { fixture: "B0" },
    { fixture: "B0" },
  ]);
  await page.getByLabel("Frozen integration workload").selectOption("B1");
  await expect(result).toHaveCount(0);
  await expect(page.getByText(/2 room\(s\), each capacity 30/)).toBeVisible();
  await expect(
    page.getByText(/512 equally likely|nine-bit sampling/),
  ).toHaveCount(0);
});

test("B1 workload binding, busy and cancellation without resubmission", async ({
  page,
}) => {
  await page.route("**/api/experimental/timetable/local/capability", (r) =>
    r.fulfill({ json: capability() }),
  );
  let calls = 0;
  await page.route(
    "**/api/experimental/timetable/local/attempt",
    async (route) => {
      calls++;
      expect(route.request().postDataJSON()).toEqual({ fixture: "B1" });
      return route.fulfill({ status: 503, json: { error: { code: "busy" } } });
    },
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Classroom timetable" }).click();
  await page.getByLabel("Frozen integration workload").selectOption("B1");
  await page
    .getByRole("button", { name: "Run synthetic integration test" })
    .click();
  await expect(page.getByText(/Server unavailable or busy/)).toBeVisible();
  expect(calls).toBe(1);
  await page.unroute("**/api/experimental/timetable/local/attempt");
  await page.route(
    "**/api/experimental/timetable/local/attempt",
    () => new Promise(() => {}),
  );
  await page
    .getByRole("button", { name: "Run synthetic integration test" })
    .click();
  await page.getByRole("button", { name: "Cancel request" }).click();
  await expect(
    page.getByText(/Worker termination is not established/),
  ).toBeVisible();
  expect(fixtures.B1.instance.rooms.length).toBe(2);
});
