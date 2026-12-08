import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

/**
 * M6: the five specialist reports of a completed diligence run, through the analyst interface (synthetic data,
 * scripted model). Runs after backend/scripts/acceptance_e2e.py has built the acceptance case (ACCEPTANCE_SESSION);
 * skipped otherwise. Checks that every specialist is listed with status, confidence and open points, that a report
 * shows cited items with confidence reasons, that a review point is resolved with a reason and reopened, and that
 * the Investment Analyst's inherited points point back to where they were raised.
 */
const sessionFile = process.env.ACCEPTANCE_SESSION;
const shots = process.env.ACCEPTANCE_SHOTS;

test("specialists: reports, citations and review points", async ({ page }) => {
  test.skip(!sessionFile, "ACCEPTANCE_SESSION not set: run backend/scripts/acceptance_e2e.py first");
  test.setTimeout(180_000);
  const s = JSON.parse(readFileSync(sessionFile!, "utf8")) as { email: string; password: string; deal_id: number };

  await page.goto("/login");
  await page.getByLabel("Email").fill(s.email);
  await page.getByLabel("Password").fill(s.password);
  await page.getByRole("button", { name: /sign in|log in/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();

  await page.goto(`/dashboard/deals/${s.deal_id}`);
  await page.getByRole("tab", { name: /Diligence/ }).click();
  const panel = page.getByTestId("specialists");
  await expect(panel).toBeVisible({ timeout: 30_000 });
  for (const key of ["deal", "financial", "market", "consumer", "investment"]) {
    await expect(panel.getByTestId(`specialist-${key}`)).toBeVisible({ timeout: 15_000 });
  }

  // a specialist report: cited items with confidence reasons
  await panel.getByTestId("specialist-financial").getByRole("button", { name: "Open" }).click();
  const report = page.getByTestId("specialist-report");
  await expect(report.getByRole("heading", { name: "Financial specialist" })).toBeVisible();
  await expect(report.getByTestId("specialist-item").first()).toBeVisible();
  await expect(report.getByText(/^Confidence: /).first()).toBeVisible();
  await expect(report.locator("blockquote").first()).toBeVisible();

  // resolve an open point with a reason, then reopen it: both recorded
  const point = report.getByTestId("review-point").filter({ hasText: "State: open" }).first();
  const reasonBox = point.getByRole("textbox");
  const key = (await reasonBox.getAttribute("aria-label"))!.replace(/^Reason for /, "");
  const byKey = report.getByTestId("review-point").filter({ has: page.getByLabel(`Reason for ${key}`) });
  await expect(byKey.getByRole("button", { name: "Resolve" })).toBeDisabled();       // a reason is required
  await reasonBox.fill("Synthetic UI check: resolved");
  await byKey.getByRole("button", { name: "Resolve" }).click();
  await expect(byKey.getByTestId("review-point-state")).toContainText("State: resolved", { timeout: 15_000 });
  await byKey.getByRole("textbox").fill("Synthetic UI check: reopened");
  await byKey.getByRole("button", { name: "Reopen" }).click();
  await expect(byKey.getByTestId("review-point-state")).toContainText("State: open", { timeout: 15_000 });
  if (shots) {
    await page.setViewportSize({ width: 1280, height: 2400 });   // the app scrolls an inner container
    await panel.screenshot({ path: `${shots}/14_specialists.png` });
  }

  // the Investment Analyst: inputs synthesised, inherited points resolved at their source
  await panel.getByTestId("specialist-investment").getByRole("button", { name: "Open" }).click();
  await expect(report.getByRole("heading", { name: "Inputs synthesised" })).toBeVisible();
  const inherited = report.getByTestId("review-point").filter({ hasText: "raised by the" }).first();
  await expect(inherited).toBeVisible();
  await expect(inherited.getByText(/Resolve this point in the/)).toBeVisible();
  await expect(inherited.getByRole("button")).toHaveCount(0);
});
