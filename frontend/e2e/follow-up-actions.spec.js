import { test, expect } from "./helpers/test.js";
import { currentDecision, recordedDecision, decisionResponse } from "./fixtures/decisionHistory.js";

/** @param {import('@playwright/test').Page} page @param {string} [role] */
async function workspace(page, role = "owner") {
  const decision = recordedDecision(1);
  /** @type {import('../src/services/followUpActionService').ActionDetail|null} */
  let detail = null;
  let writes = 0;
  let stale = false;
  const gate = { hold: false, release: () => {} };
  const lead = { id: 1, organization_id: 1, company: "Synthetic Action Lead", email: "synthetic@example.invalid", source: "fixture", status: "New", processing_status: "pending", current_analysis: null, created_at: currentDecision.generated_at };
  await page.addInitScript(() => localStorage.setItem("leadforge-workspace-1", "1"));
  await page.context().addCookies([{ name: "leadforge_csrf", value: "synthetic-follow-up", url: String(test.info().project.use.baseURL) }]);
  await page.route("**/api/**", async route => {
    const request = route.request(); const url = new URL(request.url()); const path = url.pathname;
    const simple = { "/api/auth/me": { id: 1, email: "synthetic@example.invalid", is_active: true }, "/api/organizations": [{ id: 1, name: "Synthetic workspace", slug: "synthetic", role }], "/api/leads/": { items: [lead], total: 1, page: 1, page_size: 20, pages: 1 }, "/api/leads/1": lead }[path];
    if (simple) return route.fulfill({ json: simple });
    expect(request.headers()["x-organization-id"]).toBe("1");
    if (path.endsWith("/opportunity-decision/change")) return route.fulfill({ json: decisionResponse([decision]) });
    if (path.includes("/follow-up-actions")) {
      if (request.method() === "GET") return route.fulfill({ json: path.endsWith("/follow-up-actions") ? detail ? [detail.action] : [] : detail });
      writes++;
      expect(request.headers()["x-csrf-token"]).toBe("synthetic-follow-up");
      if (path.endsWith("/execute") && gate.hold) await new Promise(/** @param {(value: void | PromiseLike<void>) => void} resolve */ resolve => { gate.release = resolve; });
      if (!detail) {
        detail = { action: { id: "00000000-0000-4000-8000-000000000010", decision_id: decision.id, lead_id: 1, action_type: "CREATE_INTERNAL_FOLLOW_UP_TASK", title: "Internal synthetic follow-up", status: "PREPARED", revision: 1, prepared_by: 1, prepared_at: currentDecision.generated_at }, result: null, history: [] };
      } else {
        if (stale) return route.fulfill({ status: 409, json: { detail: "State changed" } });
        expect(request.postDataJSON().expected_revision).toBe(detail.action.revision);
        detail.action.revision++;
        detail.action.status = path.endsWith("/approve") ? "APPROVED" : path.endsWith("/reject") ? "REJECTED" : "SUCCEEDED";
        if (detail.action.status === "SUCCEEDED") detail.result = { id: "synthetic-task", action_id: detail.action.id, lead_id: 1, title: detail.action.title, created_at: currentDecision.generated_at, created_by: 1 };
      }
      detail.history.push({ event_id: `synthetic-event-${writes}`, transition: detail.action.status, revision: detail.action.revision, actor_id: "1", authority_role: role, occurred_at: currentDecision.generated_at });
      return route.fulfill({ json: detail });
    }
    throw new Error(`Unexpected synthetic action request: ${path}`);
  });
  await page.goto("/leads");
  await page.getByRole("button", { name: "Open Synthetic Action Lead details", exact: true }).filter({ visible: true }).click();
  await page.getByText("Inspect recorded decision", { exact: true }).click();
  await page.getByText("Internal follow-up actions", { exact: true }).click();
  return { panel: page.getByRole("region", { name: "Internal follow-up actions", exact: true }), writes: () => writes, stale: () => { stale = true; }, gate };
}

for (const width of [1440, 768, 390]) {
  test(`internal action preparation approval execution and result at ${width}px`, async ({ page }, info) => {
    await page.setViewportSize({ width, height: 900 });
    const { panel, writes } = await workspace(page);
    await expect(panel.getByText("No prepared action on this page.")).toBeVisible();
    await panel.getByRole("button", { name: "Prepare internal follow-up", exact: true }).click();
    await expect(panel.getByRole("button", { name: "Prepare internal follow-up", exact: true })).toBeDisabled();
    await expect(panel.getByRole("button", { name: "Execute approved internal task" })).toHaveCount(0);
    await panel.getByRole("button", { name: "Approve this revision" }).click();
    await panel.getByRole("button", { name: "Execute approved internal task" }).click();
    await expect(panel.getByText(/Durable internal task synthetic-task/)).toBeVisible();
    await expect(panel.getByRole("button", { name: "Execute approved internal task" })).toHaveCount(0);
    expect(writes()).toBe(3);
    await expect(panel.getByRole("heading", { name: "Immutable lifecycle history" })).toBeVisible();
    await expect(panel.locator("ol > li")).toHaveCount(3);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBeTruthy();
    await panel.getByRole("button", { name: "Refresh internal actions" }).focus();
    await expect(panel.getByRole("button", { name: "Refresh internal actions" })).toBeFocused();
    await page.screenshot({ path: info.outputPath("layout.png"), fullPage: true });
  });
}

test("member may prepare but cannot approve reject or execute", async ({ page }) => {
  const { panel } = await workspace(page, "member");
  await panel.getByRole("button", { name: "Prepare internal follow-up", exact: true }).click();
  await expect(panel.getByRole("button", { name: "Approve this revision" })).toBeDisabled();
  await expect(panel.getByRole("button", { name: "Reject this action" })).toBeDisabled();
});

test("rejection is terminal and offers fresh preparation", async ({ page }) => {
  const { panel } = await workspace(page);
  await panel.getByRole("button", { name: "Prepare internal follow-up", exact: true }).click();
  await panel.getByRole("button", { name: "Reject this action" }).click();
  await expect(panel.getByText(/Rejected actions cannot execute/)).toBeVisible();
  await expect(panel.getByRole("button", { name: "Prepare internal follow-up", exact: true })).toBeEnabled();
});

test("stale request blocks further writes until authoritative refresh", async ({ page }, info) => {
  info.annotations.push({ type: "expected-http", description: "409 /api/leads/1/follow-up-actions" });
  info.annotations.push({ type: "expected-browser-error", description: "Failed to load resource: the server responded with a status of 409" });
  const { panel, stale, writes } = await workspace(page);
  await panel.getByRole("button", { name: "Prepare internal follow-up", exact: true }).click();
  stale();
  await panel.getByRole("button", { name: "Approve this revision" }).click();
  await expect(panel.getByRole("alert")).toContainText("Request not confirmed");
  await expect(panel.getByRole("button", { name: "Approve this revision" })).toBeDisabled();
  expect(writes()).toBe(2);
  await panel.getByRole("button", { name: "Refresh internal actions" }).click();
  await expect(panel.getByRole("button", { name: "Approve this revision" })).toBeEnabled();
});

test("slow execution disables duplicate clicks until the server confirms its result", async ({ page }) => {
  const { panel, writes, gate } = await workspace(page);
  await panel.getByRole("button", { name: "Prepare internal follow-up", exact: true }).click();
  await panel.getByRole("button", { name: "Approve this revision" }).click();
  gate.hold = true;
  const execute = panel.getByRole("button", { name: "Execute approved internal task" });
  await execute.click();
  await expect(execute).toBeDisabled();
  await expect(panel.getByRole("status")).toContainText("Loading internal action state");
  expect(writes()).toBe(3);
  await execute.evaluate(button => { if (button instanceof HTMLButtonElement) button.click(); });
  expect(writes()).toBe(3);
  gate.release();
  await expect(panel.getByText(/Durable internal task synthetic-task/)).toBeVisible();
});
