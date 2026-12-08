import { expect, test } from "@playwright/test";

/**
 * The three analyst screens against a real backend, synthetic data only:
 * 1. Profile & team: edit and save the deal profile (versioned), add a founder.
 * 2. Model inputs: example template is flagged, saving needs a stated basis, a saved scenario model shows its
 *    calculation outputs with formulas.
 * 3. Evidence: a statement recorded from a (synthetic) reference call is verified as disputed and corrected; the
 *    original version stays in the history and the audit trail records both actions.
 */
const unique = Date.now();
const email = `screens-${unique}@example.com`;
const password = "Screens-test-123";
const API = process.env.E2E_API_URL ?? "http://127.0.0.1:8000";

test("deal profile, model inputs and evidence explorer", async ({ page }) => {
  test.setTimeout(120_000);
  await page.goto("/register");
  await page.getByLabel("Full Name").fill("Screens Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /sign up|create account|register/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();

  await page.goto("/onboarding");
  await page.getByLabel("Company name").fill(`Synthetic Oat ${unique}`);
  await page.getByRole("button", { name: "Continue" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /click to upload/i }).click();
  await (await chooser).setFiles({ name: "deck.txt", mimeType: "text/plain",
    buffer: Buffer.from("Synthetic Oat sells oat milk online.\n") });
  await expect(page.getByText("Uploaded deck.txt.")).toBeVisible();
  await page.getByRole("button", { name: "Open deal" }).click();
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute("data-state", "active");
  const dealId = page.url().split("/").pop()!;

  // 1. Profile & team
  await page.getByRole("tab", { name: "Profile & team" }).click();
  await expect(page.getByRole("heading", { name: "Deal profile" })).toBeVisible();
  await page.getByLabel("Sector", { exact: true }).fill("Food & beverage");
  await page.getByLabel("Round size").fill("60000000");
  await page.getByRole("button", { name: "Save 2 change(s)" }).click();
  await expect(page.getByText(/Saved 2 field\(s\)\. Profile version \d+/)).toBeVisible();
  await expect(page.getByRole("button", { name: "No changes" })).toBeDisabled();
  await page.getByRole("button", { name: "Add person" }).click();
  await page.getByLabel("Name", { exact: true }).fill("Founder 1 (synthetic)");
  await page.getByLabel("Title", { exact: true }).fill("CEO");
  await page.getByLabel("Equity (%)").fill("45");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByText(/Founder 1 \(synthetic\), CEO · founder/)).toBeVisible();
  await expect(page.getByText(/Equity 45% · basis: management claim/)).toBeVisible();
  await expect(page.getByRole("heading", { name: /Deal team \(\d+\)/ })).toBeVisible();

  // 2. Model inputs
  await page.getByRole("tab", { name: "Model inputs" }).click();
  await expect(page.getByText("No models saved for this deal.")).toBeVisible();
  await expect(page.getByRole("note")).toContainText("example values");
  await page.getByLabel("scenarios.base.monthly_growth").fill("0.05");
  await page.getByRole("button", { name: "Preview (not stored)" }).click();
  await expect(page.getByText(/Preview, not stored/)).toBeVisible();
  await page.getByRole("button", { name: "Save new version" }).click();
  await expect(page.getByText(/State where these assumptions come from/)).toBeVisible();
  await page.getByLabel(/Source of these assumptions/).fill("Synthetic e2e case: base and bear assumptions");
  await page.getByRole("button", { name: "Save new version" }).click();
  await expect(page.getByText(/Saved as v1; run/)).toBeVisible();
  await expect(page.getByRole("cell", { name: "Synthetic e2e case: base and bear assumptions" })).toBeVisible();
  await page.locator("summary", { hasText: "breakeven_month:base" }).click();
  await expect(page.locator("details[open]").getByText("Formula")).toBeVisible();
  await expect(page.locator("summary", { hasText: "funding_requirement:base" })).toContainText("INR");
  // the bear case never breaks even: no funding requirement, only a labelled lower bound
  await expect(page.locator("summary", { hasText: "funding_requirement:bear" })).toContainText("unavailable");
  await page.locator("summary", { hasText: "funding_requirement:bear" }).click();
  await expect(page.locator("details[open]").getByText(/no EBITDA break-even within 36 months/)).toBeVisible();
  await page.locator("summary", { hasText: "funding_shortfall_within_horizon:bear" }).click();
  await expect(page.locator("details[open]").getByText(/LOWER BOUND, not a funding requirement/)).toBeVisible();
  // reopening the saved model lists the assumptions in the order they were entered
  await page.getByRole("button", { name: "Open", exact: true }).click();
  await expect(page.getByText(/Stored run for v1/)).toBeVisible();
  const rows = page.getByRole("table", { name: "Assumptions" }).getByRole("rowheader");
  await expect(rows.nth(0)).toHaveText("currency");
  await expect(rows.nth(1)).toHaveText("buffer_months");
  await expect(rows.nth(2)).toHaveText("scenarios.base.start_monthly_revenue");
  await expect(rows.nth(3)).toHaveText("scenarios.base.monthly_growth");
  // invalid JSON is caught before it reaches the engine
  await page.getByLabel(/Inputs \(JSON\)/).fill("{ not json");
  await expect(page.getByRole("alert").filter({ hasText: "JSON" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Save new version" })).toBeDisabled();

  // 3. Evidence: record a statement from a synthetic reference call through the API, then work it in the UI
  const token = await page.evaluate(() => localStorage.getItem("apex_access_token"));
  const r = await page.request.post(`${API}/api/v2/decisions/${dealId}/statements`, {
    headers: { Authorization: `Bearer ${token}` },
    data: { kind: "figure", module: "financial", metric: "repeat_rate", period: "2025-09",
      text: "Management says 42% of customers reorder within 90 days", classification: "management_claim",
      value: 0.42, unit: "ratio", source: { kind: "reference_call", title: "Synthetic reference call 1" },
      reason: "Recorded from a synthetic reference call" },
  });
  expect(r.status(), await r.text()).toBe(201);

  await page.getByRole("tab", { name: "Evidence" }).click();
  await expect(page.getByRole("heading", { name: /Evidence register \(\d+\)/ })).toBeVisible();
  await page.getByLabel("Search statements").fill("reorder within 90");
  await page.getByRole("button", { name: /reorder within 90 days/ }).click();
  const detail = page.getByRole("article", { name: "Statement detail" });
  await expect(detail.getByText("Synthetic reference call 1")).toBeVisible();

  await detail.getByRole("button", { name: "Verify / dispute" }).click();
  await detail.getByLabel("Verification").selectOption("disputed");
  await detail.getByLabel(/Reason/).fill("Cohort file shows lower reorder rate");
  await detail.getByRole("button", { name: "Save" }).click();
  await expect(detail.getByText(/Saved\. The previous version is kept/)).toBeVisible();

  await detail.getByRole("button", { name: "Correct" }).click();
  await detail.getByLabel("Value", { exact: true }).fill("0.31");
  await detail.getByLabel(/Reason/).fill("Recomputed from the synthetic cohort workbook");
  // the sentence still says 42%: warned in the form, and the server refuses a value-only correction
  await expect(detail.getByRole("alert")).toContainText("The text still states the old value (0.42)");
  await detail.getByRole("button", { name: "Save" }).click();
  await expect(detail.getByText(/Not saved: .*text still states the old value/)).toBeVisible();
  await detail.getByRole("button", { name: "Replace the number in the text" }).click();
  await expect(detail.getByLabel("Text", { exact: true })).toHaveValue("Management says 31% of customers reorder within 90 days");
  await expect(detail.getByRole("alert")).toHaveCount(0);
  await detail.getByRole("button", { name: "Save" }).click();
  await expect(detail.getByText(/Saved\. The previous version is kept/)).toBeVisible();
  await expect(detail.locator("header p.font-medium")).toHaveText("Management says 31% of customers reorder within 90 days");

  const history = detail.locator("section[aria-label='Version history']");
  await expect(history.getByText(/\[0\.42 ratio, 2025-09\]/)).toHaveCount(2);        // original v1 and the dispute v2
  await expect(history.getByText(/31% of customers.*\[0\.31 ratio, 2025-09\]/)).toBeVisible();   // text and value agree
  await expect(history.getByText(/analyst corrected text, value: Recomputed/)).toBeVisible();
  const trail = detail.locator("section[aria-label='Audit trail']");
  await expect(trail.getByText(/corrected by/)).toBeVisible();
  await expect(trail.getByText(/Cohort file shows lower reorder rate/)).toBeVisible();
  await page.getByRole("combobox", { name: "Any flag" }).selectOption("corrected");
  await expect(page.getByRole("button", { name: /reorder within 90 days/ })).toContainText("corrected");
});
