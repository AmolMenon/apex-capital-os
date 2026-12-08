import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

/**
 * M1: the analyst attests, from the Financials tab, that a workbook states revenue net of GST.
 *
 * Needs a deal whose workbook has been ingested but NOT attested (GST_SESSION: a file outside the repository with
 * {email, password, deal_id}, for example one written by an older acceptance run). It changes that deal: it attests,
 * checks that growth and CM1 become available, then withdraws again. Skipped without GST_SESSION. Synthetic data only.
 */
const sessionFile = process.env.GST_SESSION;
const shots = process.env.GST_SHOTS;

test("analyst attests revenue GST treatment and the metrics become available", async ({ page }) => {
  test.skip(!sessionFile, "GST_SESSION not set");
  test.setTimeout(120_000);
  const s = JSON.parse(readFileSync(sessionFile!, "utf8")) as { email: string; password: string; deal_id: number };
  const shot = async (name: string) => { if (shots) await page.screenshot({ path: `${shots}/${name}.png` }); };

  await page.goto("/login");
  await page.getByLabel("Email").fill(s.email);
  await page.getByLabel("Password").fill(s.password);
  await page.getByRole("button", { name: /sign in|log in/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();
  await page.goto(`/dashboard/deals/${s.deal_id}`);
  await page.getByRole("tab", { name: "Financials" }).click();

  // Before: the workbook is listed as not stating its GST treatment; unavailable metrics say why (F4).
  const panel = page.locator("section", { has: page.getByRole("heading", { name: "Revenue GST treatment" }) });
  await expect(panel.getByText("GST treatment not stated")).toBeVisible({ timeout: 20_000 });
  await expect(page.getByText(/net revenue is not available for FY2025/).first()).toBeVisible();
  await shot("gst_01_before");

  // A reason is required.
  await panel.getByRole("button", { name: "Attest: stated net of GST" }).click();
  await expect(page.getByText(/State the reason/)).toBeVisible();

  await panel.getByLabel(/Reason for Brightleaf_financials/).fill("Synthetic: management confirms the P&L is net of GST");
  await panel.getByRole("button", { name: "Attest: stated net of GST" }).click();
  await expect(page.getByText(/Attestation recorded for Brightleaf_financials/)).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByText("attested net of GST")).toBeVisible();
  await expect(page.getByText(/net revenue is not available for FY2025/)).toHaveCount(0);
  await expect(page.getByText(/1,620,000|1620000/).first()).toBeVisible();
  await shot("gst_02_attested");

  // Withdraw: revenue becomes unavailable again.
  await panel.getByLabel(/Reason for Brightleaf_financials/).fill("Synthetic: withdrawn for the test");
  await panel.getByRole("button", { name: "Withdraw" }).click();
  await expect(page.getByText(/Attestation withdrawn/)).toBeVisible({ timeout: 30_000 });
  await expect(panel.getByText("GST treatment not stated")).toBeVisible();
  await expect(page.getByText(/net revenue is not available for FY2025/).first()).toBeVisible();
});
