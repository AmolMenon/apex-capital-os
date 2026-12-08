import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

/**
 * Stage 6, step 10: review the whole synthetic acceptance case through the analyst interface.
 *
 * Runs only after backend/scripts/acceptance_e2e.py has built the case; it reads that run's login and deal from
 * ACCEPTANCE_SESSION (a file kept outside the repository) and is skipped otherwise. It walks every tab of the deal,
 * checks that what the API produced is visible, and saves one screenshot per tab to ACCEPTANCE_SHOTS.
 * Soft assertions: every tab is reviewed even when an earlier one fails. Synthetic data only.
 */
const sessionFile = process.env.ACCEPTANCE_SESSION;
const shots = process.env.ACCEPTANCE_SHOTS;

test("acceptance case: analyst review of every deal tab", async ({ page }) => {
  test.skip(!sessionFile, "ACCEPTANCE_SESSION not set: run backend/scripts/acceptance_e2e.py first");
  test.setTimeout(180_000);
  const s = JSON.parse(readFileSync(sessionFile!, "utf8")) as { email: string; password: string; deal_id: number };
  const shot = async (name: string) => {
    if (shots) await page.screenshot({ path: `${shots}/${name}.png`, fullPage: true });
  };

  await page.goto("/login");
  await page.getByLabel("Email").fill(s.email);
  await page.getByLabel("Password").fill(s.password);
  await page.getByRole("button", { name: /sign in|log in/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();

  await page.goto(`/dashboard/deals/${s.deal_id}`);
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute("data-state", "active");
  await expect.soft(page.getByText(/Brightleaf Oat Co/).first()).toBeVisible();
  await shot("01_overview");

  const tab = async (name: string | RegExp, file: string, checks: (string | RegExp)[]) => {
    await page.getByRole("tab", { name }).click();
    await page.waitForLoadState("networkidle");
    for (const c of checks) await expect.soft(page.getByText(c).first(), `${file}: ${c}`).toBeVisible({ timeout: 15_000 });
    await shot(file);
  };

  await tab("Profile & team", "02_profile", [/Deal profile/]);
  await tab("Data room", "03_data_room", [/Data room \(\d+\)/, /Brightleaf_financials_FY2024_FY2025\.xlsx/, /pitch_deck/i]);
  await tab("Financials", "04_financials", [/repeat_customer_rate|Repeat customer rate/i, /runway/i]);
  await tab("Model inputs", "05_model_inputs", [/example values|No models saved/i]);
  await tab("Market", "06_market", [/100,800,000|100\.8|tam_bottom_up|Bottom-up/i, /Competitor Alpha Oats \(synthetic\)/]);
  await tab("Risks", "07_risks", [/Claimed market size is not supported/, /Single co-packer dependency/]);
  await tab("Evidence", "08_evidence", [/management claim|Management claim/i]);
  await tab(/Diligence/, "09_diligence_ic", [/FURTHER DILIGENCE|Further diligence/i, /Submit for review|State: submitted/]);
  // F5: the diligence memo is rendered, not shown as raw Markdown
  const memo = page.getByTestId("diligence-memo");
  await expect.soft(memo, "memo rendered").toBeVisible();
  await expect.soft(memo, "no raw Markdown emphasis").not.toContainText("**");
  await expect.soft(memo.locator("strong").first(), "bold text rendered").toBeVisible();
  for (const [id, file] of [["ci-discovery", "09a_consumer_panel"], ["ic-report", "09b_ic_report_panel"]]) {
    const h = page.locator(`#${id}`);
    await expect.soft(h, id).toBeVisible();
    await h.scrollIntoViewIfNeeded();
    if (shots) await page.screenshot({ path: `${shots}/${file}.png` });
  }
  await expect.soft(page.getByText(/Brightleaf Oat Co.*(succeeded|partial)|succeeded/).first()).toBeVisible();

  // Review workflow: an Analyst can submit for review but cannot approve their own report.
  const submit = page.getByRole("button", { name: "Submit for review" });
  if (await submit.isVisible()) {
    await submit.click();
    await expect.soft(page.getByText(/State: submitted/)).toBeVisible();
    await page.getByRole("button", { name: "Approve" }).click();
    await expect.soft(page.getByText(/Only a Partner or Admin/)).toBeVisible();
    await shot("10_review_refused_for_analyst");
  }
});
