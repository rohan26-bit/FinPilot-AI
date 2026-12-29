import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const TRANSPORT_MODE = process.env.FINPILOT_EXPECTED_TRANSPORT || 'stdio'
const TRANSPORT_LABEL = TRANSPORT_MODE === 'streamable_http' ? 'Streamable HTTP' : 'STDIO'
const SCREENSHOT_DIR = path.resolve(process.cwd(), '..', 'docs', 'verification', 'screenshots')

function ensureDir(dir: string) {
  fs.mkdirSync(dir, { recursive: true })
}

test.describe(`Level 2A Dual-Transport E2E (${TRANSPORT_MODE})`, () => {
  test('verifies advanced filters, dual-transport MCP details, multi-turn context, and zero mobile overflow', async ({
    page,
  }) => {
    ensureDir(SCREENSHOT_DIR)
    const consoleErrors: string[] = []
    const serverErrors: string[] = []
    page.on('console', (msg) => {
      if (msg.type() === 'error') consoleErrors.push(msg.text())
    })
    page.on('pageerror', (err) => consoleErrors.push(String(err)))
    page.on('response', (res) => {
      if (res.status() >= 500) serverErrors.push(`${res.status()} ${res.url()}`)
    })

    const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`
    const email = `l2a-${TRANSPORT_MODE}-${unique}@test.local`
    const currentMonth =
      (process.env.FINPILOT_SYNTHETIC_CLOCK || '').trim().slice(0, 7) ||
      new Date().toISOString().slice(0, 7)

    await page.setViewportSize({ width: 1280, height: 860 })
    await page.goto('/')

    // 1. Register isolated test user
    await page.getByRole('button', { name: 'Create Account' }).click()
    await page.getByLabel('Full Name').fill(`Level2A ${TRANSPORT_MODE}`)
    await page.getByLabel('Email Address').fill(email)
    await page.getByLabel('Password', { exact: true }).fill('Level2APass!2026')
    await page.locator('form button[type="submit"]').click()

    await expect(page.getByText('Financial Overview')).toBeVisible({ timeout: 15000 })

    // 2. Create a Groceries budget of ₹10,000 via Budgets page
    await page.getByRole('button', { name: 'Budgets', exact: true }).click()
    await page.locator('input[type="month"]').first().fill(currentMonth)
    await page.getByRole('button', { name: 'Create Budget' }).click()
    await page.locator('form select').first().selectOption('groceries')
    await page.locator('form input[placeholder="8000.00"]').fill('10000')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    await expect(page.getByText('Human Approval Required')).toBeVisible()
    await page.getByRole('button', { name: /Confirm & Execute/i }).click()
    await expect(page.getByText('EXECUTED', { exact: true }).first()).toBeVisible({ timeout: 10000 })

    // 3. Add a ₹6,500 Travel expense via Transactions page, then verify Advanced Filters + Sorting
    await page.getByRole('button', { name: 'Transactions', exact: true }).click()
    await page.getByRole('button', { name: 'Add Transaction' }).click()
    await page.locator('form input[placeholder="1500.00"]').fill('6500.00')
    await page.locator('form select').nth(1).selectOption('travel')
    await page.locator('form input[placeholder*="Swiggy"]').fill('Indigo Airlines')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    await page.getByRole('button', { name: /Confirm & Execute/i }).click()
    await expect(page.getByText('EXECUTED', { exact: true }).first()).toBeVisible({ timeout: 10000 })

    // Apply Advanced Filters: Travel & Food categories, Strict > 500, Sort by Highest ₹
    await page.getByRole('button', { name: 'Travel & Commute', exact: true }).click()
    await page.getByRole('button', { name: 'Food & Dining', exact: true }).click()
    await page.getByLabel('Amount bound mode').selectOption('strict')
    await page.getByLabel('Minimum or greater-than amount INR').fill('500')
    await page.getByLabel('Sort transactions').selectOption('amount_paise:desc')
    await page.getByRole('button', { name: 'Apply Filters' }).click()
    await expect(page.getByText('Indigo Airlines').first()).toBeVisible({ timeout: 10000 })
    await expect(page.getByText('Active:')).toBeVisible()
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, `l2a_transactions_filters_${TRANSPORT_MODE}.png`),
      fullPage: true,
    })

    // Reset filters cleanly
    await page.getByRole('button', { name: 'Reset', exact: true }).click()
    await expect(page.getByText('Active:')).toHaveCount(0)

    // 4. AI Finance Assistant: ₹450.50 cancel + confirm, Workflow 5 3-server report, and multi-turn budget follow-up
    await page.getByRole('button', { name: 'AI Assistant', exact: true }).click()
    const chatBox = page.getByPlaceholder(/Ask about your finances/i)
    const sendBtn = page.getByRole('button', { name: 'Send', exact: true })

    // 4a. ₹450.50 exact canonical INR check -> cancel first, then confirm
    await chatBox.fill('Add ₹450.50 as a food expense for today')
    await sendBtn.click()
    const firstCard = page.locator('[data-testid^="approval-card-"]').last()
    await expect(firstCard).toBeVisible({ timeout: 45000 })
    await expect(firstCard.locator('text=/₹450\\.50/').first()).toBeVisible()
    await expect(firstCard.getByText('45050')).toHaveCount(0)
    await firstCard.getByRole('button', { name: 'Cancel' }).click()
    await expect(page.getByText('Cancelled: no change was made.').last()).toBeVisible()

    await chatBox.fill('Add ₹450.50 as a food expense for today')
    await sendBtn.click()
    const secondCard = page.locator('[data-testid^="approval-card-"]').last()
    await expect(secondCard.getByRole('button', { name: /Confirm & Execute/i })).toBeVisible({ timeout: 45000 })
    await secondCard.getByRole('button', { name: /Confirm & Execute/i }).click()
    await expect(secondCard.getByText('EXECUTED', { exact: true })).toBeVisible({ timeout: 15000 })

    // 4b. Multi-server Workflow 5 -> inspect MCP Execution Details for transport badge & multi-step order
    await chatBox.fill('Prepare my monthly financial report.')
    await sendBtn.click()
    await expect(page.getByText(/Monthly Financial Report \(/i).last()).toBeVisible({ timeout: 45000 })
    await page.getByText(/MCP Execution Details/i).last().click()
    await expect(page.getByText(TRANSPORT_LABEL).last()).toBeVisible()
    await expect(page.getByText(/#1 \[/).last()).toBeVisible()
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, `l2a_assistant_mcp_details_${TRANSPORT_MODE}.png`),
      fullPage: true,
    })

    // 4c. Multi-turn conversation context: "Show my grocery budget." -> "Increase it to ₹12,000."
    await chatBox.fill('Show my grocery budget.')
    await sendBtn.click()
    await expect(page.locator('text=/10,000/').last()).toBeVisible({ timeout: 45000 })

    await chatBox.fill('Increase it to ₹12,000.')
    await sendBtn.click()
    const budgetCard = page.locator('[data-testid^="approval-card-"]').last()
    await expect(budgetCard.getByRole('button', { name: /Confirm & Execute/i })).toBeVisible({ timeout: 25000 })
    await expect(budgetCard.locator('text=/12,000\\.00/').first()).toBeVisible()
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, `l2a_budgets_followup_${TRANSPORT_MODE}.png`),
      fullPage: true,
    })
    await budgetCard.getByRole('button', { name: 'Cancel' }).click()

    // Verify desktop overflow
    const desktopNoOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth
    )
    expect(desktopNoOverflow).toBe(true)

    // 5. Verify mobile layout (390x844) across all screens strictly obeys scrollWidth <= innerWidth
    await page.setViewportSize({ width: 390, height: 844 })
    for (const tab of ['Overview', 'Transactions', 'Budgets', 'Reports', 'AI Assistant']) {
      const toggleBtn = page.getByRole('button', { name: 'Open navigation' })
      if (await toggleBtn.isVisible()) {
        await toggleBtn.click()
      }
      const drawer = page.getByRole('dialog', { name: 'Navigation menu' })
      if (await drawer.isVisible()) {
        await drawer.getByRole('button', { name: tab, exact: true }).click()
      } else {
        await page.getByRole('button', { name: tab, exact: true }).click()
      }
      await page.waitForTimeout(350)
      const mobileNoOverflow = await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth
      )
      expect(mobileNoOverflow, `Mobile horizontal overflow detected on tab ${tab}`).toBe(true)
    }
    await page.screenshot({
      path: path.join(SCREENSHOT_DIR, `l2a_mobile_responsive_${TRANSPORT_MODE}.png`),
      fullPage: true,
    })

    expect(consoleErrors).toEqual([])
    expect(serverErrors).toEqual([])
  })
})
