import { expect, test } from "@playwright/test";

/**
 * Deal workspace tabs against a real backend (APP_ENV=test, no model calls): data room, financials, market,
 * risk register (adopt a rule suggestion, add a risk), evidence-only IC report and the review workflow
 * (an Analyst can submit but not approve), and the cross-deal task page. Synthetic data only.
 */
const unique = Date.now();
const email = `ws-${unique}@example.com`;
const password = "Workspace-test-123";

test("deal workspace tabs: risks, market, IC report and review", async ({ page }) => {
  await page.goto("/register");
  await page.getByLabel("Full Name").fill("Workspace Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /sign up|create account|register/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();

  await page.goto("/onboarding");
  await page.getByLabel("Company name").fill(`Synthetic Glow ${unique}`);
  await page.getByRole("button", { name: "Continue" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /click to upload/i }).click();
  await (await chooser).setFiles({ name: "deck.txt", mimeType: "text/plain",
    buffer: Buffer.from("Synthetic Glow sells serums online.\n\nThe company claims a 30,000 crore market.\n") });
  await expect(page.getByText("Uploaded deck.txt.")).toBeVisible();
  await page.getByRole("button", { name: "Open deal" }).click();
  await expect(page.getByRole("tab", { name: "Overview" })).toHaveAttribute("data-state", "active");

  // Data room and financials: honest empty states, nothing fabricated.
  await page.getByRole("tab", { name: "Data room" }).click();
  await expect(page.getByRole("heading", { name: /Data room \(\d+\)/ })).toBeVisible();
  await page.getByRole("tab", { name: "Financials" }).click();
  await expect(page.getByText(/No analysis yet/)).toBeVisible();

  // Market: no estimate yet; add a competitor.
  await page.getByRole("tab", { name: "Market" }).click();
  await expect(page.getByText(/No independent market estimate yet/)).toBeVisible();
  await page.getByLabel("Add competitor").fill("Lumora Beauty (synthetic)");
  await page.getByRole("button", { name: "Add", exact: true }).click();
  await expect(page.getByRole("cell", { name: /Lumora Beauty \(synthetic\)/ })).toBeVisible();

  // Risks: adopt a rule suggestion and add an analyst risk.
  await page.getByRole("tab", { name: "Risks" }).click();
  await expect(page.getByText("Market size not independently estimated")).toBeVisible();
  const suggestion = page.locator("li", { hasText: "Market size not independently estimated" });
  await suggestion.getByRole("button", { name: "Adopt" }).click();
  await expect(page.getByRole("cell", { name: /Market size not independently estimated/ })).toBeVisible();
  await page.getByLabel("Title").fill("Founder concentration");
  await page.getByLabel("Category").selectOption("team");
  await page.getByLabel("Impact").selectOption("critical");
  await page.getByRole("button", { name: "Add risk" }).click();
  await expect(page.getByRole("cell", { name: /Founder concentration/ })).toBeVisible();
  await expect(page.getByText(/2 open/)).toBeVisible();

  // IC report (evidence only) and review: an Analyst can submit but not approve.
  await page.getByRole("tab", { name: /Diligence/ }).click();
  await page.getByRole("button", { name: /Generate IC Report \(evidence-only/ }).click();
  await expect(page.getByRole("heading", { name: /Review and decision/ })).toBeVisible({ timeout: 30_000 });
  await page.getByRole("button", { name: "Submit for review" }).click();
  await expect(page.getByText(/State: submitted/)).toBeVisible();
  await page.getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText(/Only a Partner or Admin/)).toBeVisible();

  // Cross-deal task inbox is reachable from the main navigation.
  await page.getByRole("link", { name: "Tasks" }).click();
  await expect(page.getByRole("heading", { name: "Tasks and information requests" })).toBeVisible();
});
