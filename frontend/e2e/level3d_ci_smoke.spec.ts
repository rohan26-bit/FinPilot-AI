import { expect, test, type Page } from "@playwright/test";

const BASE_URL = process.env.VERIFY_FRONTEND_URL || "http://127.0.0.1:5175";

async function waitForLoadedDashboard(page: Page) {
  await expect(page.getByText(/Monthly Net Expenses/i).first()).toBeVisible({ timeout: 20_000 });
  await expect(page.locator(".animate-pulse")).toHaveCount(0, { timeout: 20_000 });
}

test.describe("Level 3D CI Smoke (No GPU / No Ollama Required)", () => {
  test("login, populated dashboard, manual tx approval, budget cancel, ops block, mobile overflow, zero CSP/console errors", async ({
    page,
    request,
  }) => {
    const consoleErrors: string[] = [];
    const cspErrors: string[] = [];
    const failed5xx: string[] = [];
    page.on("console", (msg) => {
      if (msg.type() === "error") {
        const txt = msg.text();
        if (txt.includes("favicon")) return;
        if (txt.toLowerCase().includes("content security policy")) {
          cspErrors.push(txt);
        }
        consoleErrors.push(txt);
      }
    });
    page.on("pageerror", (err) => consoleErrors.push(String(err)));
    page.on("response", (resp) => {
      if (resp.status() >= 500) failed5xx.push(`${resp.status()} ${resp.url()}`);
    });

    // Ops endpoint must be blocked at edge proxy
    const opsResp = await request.get(`${BASE_URL}/api/ops/status`);
    expect(opsResp.status()).toBe(403);

    const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`;
    const email = `ci-smoke-${unique}@verify.local`;
    const password = "CiSmokePass!2026";
    const regResp = await request.post(`${BASE_URL}/api/auth/register`, {
      data: { email, full_name: "CI Smoke User", password },
      headers: { Origin: BASE_URL },
    });
    expect(regResp.status()).toBe(201);

    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(BASE_URL, { waitUntil: "networkidle" });
    await page.getByLabel(/email/i).fill(email);
    await page.getByLabel(/^password$/i).fill(password);
    await page.locator("form").getByRole("button", { name: /sign in|log in/i }).click();
    await waitForLoadedDashboard(page);

    // Manual transaction proposal -> confirm -> executed
    await page.getByRole("button", { name: "Transactions" }).click();
    await expect(page.getByRole("heading", { name: /transactions/i }).first()).toBeVisible();
    await page.getByRole("button", { name: /add transaction/i }).click();
    await page.locator("#tx-amount").fill("275.50");
    await page.locator("#tx-merchant").fill("CI Smoke Cafe");
    await page.getByRole("button", { name: "Create Approval Request" }).click();
    const txCard = page.locator('[data-testid^="approval-card-"]').first();
    await expect(txCard).toBeVisible({ timeout: 15_000 });
    await expect(txCard).toContainText("275.50");
    await txCard.getByRole("button", { name: "Confirm & Execute" }).click();
    await expect(page.getByText("EXECUTED").first()).toBeVisible({ timeout: 15_000 });

    // Budget proposal -> cancel -> cancelled
    await page.getByRole("button", { name: "Budgets" }).click();
    await expect(page.getByRole("heading", { name: /budgets/i }).first()).toBeVisible();
    await page.getByRole("button", { name: /add budget|create budget|set budget/i }).first().click();
    await page.locator("#bud-lim").fill("4200");
    await page.getByRole("button", { name: "Create Approval Request" }).click();
    const budCard = page.locator('[data-testid^="approval-card-"]').first();
    await expect(budCard).toBeVisible({ timeout: 15_000 });
    await budCard.getByRole("button", { name: "Cancel" }).click();
    await expect(page.getByText("CANCELLED").first()).toBeVisible({ timeout: 15_000 });

    // Return to Overview and verify populated dashboard without skeletons
    await page.getByRole("button", { name: "Overview" }).click();
    await waitForLoadedDashboard(page);
    await expect(page.getByText(/₹275\.50/).first()).toBeVisible({ timeout: 15_000 });

    // Mobile overflow check
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto(BASE_URL, { waitUntil: "networkidle" });
    await waitForLoadedDashboard(page);
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth - window.innerWidth,
    );
    expect(overflow).toBeLessThanOrEqual(2);

    expect(cspErrors, `CSP errors: ${cspErrors.join(" | ")}`).toEqual([]);
    expect(consoleErrors, `Console errors: ${consoleErrors.join(" | ")}`).toEqual([]);
    expect(failed5xx, `5xx responses: ${failed5xx.join(" | ")}`).toEqual([]);
  });
});
