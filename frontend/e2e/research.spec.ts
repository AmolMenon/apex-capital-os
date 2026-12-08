import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

/**
 * M5: governed research through the analyst interface (synthetic data, offline connector only).
 *
 * Runs after backend/scripts/acceptance_e2e.py has built the acceptance case (ACCEPTANCE_SESSION) and a synthetic
 * research run has been made on it (one source rejected); skipped otherwise. Checks that the connector catalogue is
 * honest, that sources show provenance, quality, staleness and review state, that a rejected source's document is
 * excluded in the data room, and that every visible action works.
 */
const sessionFile = process.env.ACCEPTANCE_SESSION;
const shots = process.env.ACCEPTANCE_SHOTS;

test("research tab: sources, review state, exclusion and a new run", async ({ page }) => {
  test.skip(!sessionFile, "ACCEPTANCE_SESSION not set: run backend/scripts/acceptance_e2e.py first");
  test.setTimeout(180_000);
  const s = JSON.parse(readFileSync(sessionFile!, "utf8")) as { email: string; password: string; deal_id: number };
  page.on("dialog", (d) => void d.accept("Synthetic review reason for the UI check"));

  await page.goto("/login");
  await page.getByLabel("Email").fill(s.email);
  await page.getByLabel("Password").fill(s.password);
  await page.getByRole("button", { name: /sign in|log in/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();

  await page.goto(`/dashboard/deals/${s.deal_id}`);
  await page.getByRole("tab", { name: "Research" }).click();
  const tab = page.getByTestId("research-tab");
  await expect(tab.getByRole("heading", { name: "Connectors" })).toBeVisible();
  await expect(tab.getByText("not implemented").first()).toBeVisible();
  await expect(tab.getByText("delegated").first()).toBeVisible();
  await expect(page.getByTestId("research-source").first()).toBeVisible({ timeout: 15_000 });
  await expect(tab.getByText("company narrative").first()).toBeVisible();
  await expect(tab.getByText("third party").first()).toBeVisible();
  await expect(tab.getByText("document excluded").first()).toBeVisible();
  await expect(tab.getByText("synthetic test content").first()).toBeVisible();
  await expect(tab.getByText("stale").first()).toBeVisible();
  await expect(tab.getByText(/review: rejected/).first()).toBeVisible();

  // record claims left pending (if any)
  const record = tab.getByRole("button", { name: "Record claims" });
  if (await record.count()) {
    const before = await record.count();
    await record.first().click();
    await expect(record).toHaveCount(before - 1, { timeout: 15_000 });
  }

  // accept a source: the review is shown, the claims stay unverified (asserted by the API tests)
  const accept = tab.getByRole("button", { name: "Accept" }).first();
  await accept.click();
  await expect(tab.getByText(/review: accepted/).first()).toBeVisible({ timeout: 15_000 });

  // a new offline run from the form: everything is a duplicate of what was already collected
  const runs = page.getByTestId("research-run");
  const n = await runs.count();
  await tab.getByRole("button", { name: "Run", exact: true }).click();
  await expect(runs).toHaveCount(n + 1, { timeout: 30_000 });
  await expect(runs.first()).toContainText("duplicates");
  // the new run's collection log opens by itself
  await expect(runs.first().getByRole("button", { name: "Hide log" })).toBeVisible();
  await expect(runs.first()).toContainText("finished");
  if (shots) await page.screenshot({ path: `${shots}/12_research.png`, fullPage: true });

  // the rejected source's document is marked excluded in the data room
  await page.getByRole("tab", { name: "Data room" }).click();
  await expect(page.getByTestId("doc-excluded").first()).toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("button", { name: "Restore" }).first()).toBeVisible();
  if (shots) await page.screenshot({ path: `${shots}/13_dataroom_exclusion.png`, fullPage: true });
});
