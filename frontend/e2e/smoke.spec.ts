import { expect, test } from "@playwright/test";

const unique = Date.now();
const email = `smoke-${unique}@example.com`;
const password = "Smoke-test-123";

test("register → create deal → upload → extract claims → record IC decision", async ({ page }) => {
  // Register (logs in automatically) and land on the briefing page.
  await page.goto("/register");
  await page.getByLabel("Full Name").fill("Smoke Tester");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: /sign up|create account|register/i }).click();
  await expect(page.getByRole("heading", { name: "Briefing" })).toBeVisible();
  await expect(page.getByText(email)).toBeVisible(); // real identity from /auth/me, not a demo user

  // Create a deal and upload a document through onboarding.
  await page.goto("/onboarding");
  await page.getByLabel("Company name").fill(`Smoke Co ${unique}`);
  await page.getByRole("button", { name: "Continue" }).click();
  const chooser = page.waitForEvent("filechooser");
  await page.getByRole("button", { name: /click to upload/i }).click();
  await (await chooser).setFiles({
    name: "deck.txt",
    mimeType: "text/plain",
    buffer: Buffer.from("Smoke Co has 2M ARR.\n\nNet revenue retention is 140 percent.\n"),
  });
  await expect(page.getByText("Uploaded deck.txt.")).toBeVisible();
  await expect(page.getByText(/Extracted \d+ claims/)).toBeVisible();
  await page.getByRole("button", { name: "Open deal" }).click();

  // Deal workspace shows this deal's real data — no fabricated "Nova AI" content.
  await expect(page.getByRole("heading", { level: 1 })).toHaveText(`Investment in Smoke Co ${unique}`);
  await expect(page.getByText("Nova AI")).toHaveCount(0);
  await expect(page.getByText("deck.txt")).toBeVisible();
  await expect(page.getByRole("heading", { name: /Extracted claims \([1-9]\d*\)/ })).toBeVisible();

  // Record, then revise, an IC decision.
  await page.getByLabel("Decision", { exact: true }).selectOption("PASS");
  await page.getByLabel("Rationale").fill("Too early.");
  await page.getByRole("button", { name: "Record decision" }).click();
  await expect(page.getByText(/Current: PASS/)).toBeVisible();
  await page.getByLabel("Decision", { exact: true }).selectOption("INVEST");
  await page.getByLabel("Rationale").fill("Strong retention evidence.");
  await page.getByRole("button", { name: "Revise decision" }).click();
  await expect(page.getByText(/Current: INVEST/)).toBeVisible();

  // Pipeline lists the deal; sign out returns to login.
  await page.getByRole("link", { name: "Deals" }).click();
  await expect(page.getByRole("link", { name: `Investment in Smoke Co ${unique}` })).toBeVisible();
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login$/);
});

test("dashboard requires authentication", async ({ page }) => {
  await page.goto("/dashboard");
  await expect(page).toHaveURL(/\/login$/);
});
