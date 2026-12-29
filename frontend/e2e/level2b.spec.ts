import { expect, test } from '@playwright/test'
import path from 'node:path'

const TRANSPORT_MODE = process.env.FINPILOT_EXPECTED_TRANSPORT || 'stdio'

test(`Level 2B browser workflow (${TRANSPORT_MODE}): receipts, duplicate warning, alerts, recurring, unusual, category suggest, and mobile`, async ({ page }) => {
  const consoleErrors: string[] = []
  const failedRequests: string[] = []

  page.on('console', (msg) => {
    if (msg.type() === 'error') consoleErrors.push(msg.text())
  })
  page.on('response', (res) => {
    if (res.status() >= 500) failedRequests.push(`${res.status()} ${res.url()}`)
  })

  // 1. Register isolated disposable account
  const uniqueEmail = `e2e-l2b-${TRANSPORT_MODE}-${Date.now()}@test.local`
  await page.setViewportSize({ width: 1280, height: 860 })
  await page.goto('/')
  await page.getByRole('button', { name: 'Create Account' }).click()
  await page.getByLabel('Full Name').fill(`Level 2B ${TRANSPORT_MODE}`)
  await page.getByLabel('Email Address').fill(uniqueEmail)
  await page.getByLabel('Password', { exact: true }).fill('SafePass!2026')
  await page.locator('form button[type="submit"]').click()
  await expect(page.getByRole('heading', { name: 'Financial Overview' })).toBeVisible({ timeout: 15000 })

  // 2. Receipt Upload -> OCR -> Review -> Approval -> Confirm
  await page.getByRole('button', { name: 'Receipts' }).click()
  await expect(page.getByRole('heading', { name: /Receipts & Bills/i, level: 2 })).toBeVisible()
  const receiptFile = path.resolve(process.cwd(), '..', 'tests', 'evaluation', 'receipts', 'files', 'rx_01_swiggy_food.png')
  await page.locator('input[type="file"]').setInputFiles(receiptFile)
  await expect(page.getByText(/Review Extracted Draft/i)).toBeVisible({ timeout: 30000 })
  await expect(page.getByText('reliable').first()).toBeVisible()
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_receipt_review_${TRANSPORT_MODE}.png`, fullPage: true })

  await page.getByRole('button', { name: /Propose Transaction/i }).click()
  await expect(page.getByText(/Approval Required/i)).toBeVisible()
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_receipt_approval_${TRANSPORT_MODE}.png`, fullPage: true })
  await page.getByRole('button', { name: /^Confirm/i }).click()
  await expect(page.getByText(/confirmed and saved/i).first()).toBeVisible({ timeout: 15000 })

  // 3. Reupload exact same receipt -> verify Duplicate blocked warning rendered
  await page.locator('input[type="file"]').setInputFiles(receiptFile)
  await expect(page.getByText(/Exact duplicate blocked/i)).toBeVisible({ timeout: 30000 })
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_receipt_duplicate_${TRANSPORT_MODE}.png`, fullPage: true })

  // 4. Transactions view: verify Receipt badge & Category Suggest button
  await page.getByRole('button', { name: 'Transactions' }).click()
  await expect(page.getByText('Receipt', { exact: true }).first()).toBeVisible({ timeout: 10000 })
  await page.getByRole('button', { name: /Add Transaction/i }).click()
  await page.getByPlaceholder('Swiggy / BigBasket').fill('Apollo Pharmacy')
  await page.getByRole('button', { name: 'Suggest' }).click()
  await expect(page.getByText(/merchant_rule/i)).toBeVisible({ timeout: 10000 })
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_category_suggest_${TRANSPORT_MODE}.png`, fullPage: true })

    // 5. Budget Alerts / Notifications view — WAIT for actual loaded alerts/empty-state (NO loading skeletons!)
  await page.getByRole('button', { name: 'Notifications' }).first().click()
  await expect(page.getByRole('heading', { name: /Notifications & Budget Alerts/i })).toBeVisible()
  await expect(page.getByText(/No budget alerts triggered|Spent ₹/i)).toBeVisible({ timeout: 15000 })
  await expect(page.locator('.animate-pulse')).toHaveCount(0)
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_alerts_${TRANSPORT_MODE}.png`, fullPage: true })
  // Threshold preferences now live exclusively in Settings (single source of truth)
  await page.getByRole('button', { name: 'Alert Settings' }).click()
  await expect(page.getByRole('heading', { name: 'Settings', level: 2 })).toBeVisible()
  await page.getByRole('button', { name: 'Save Alert Preferences' }).click()
  await expect(page.getByText(/preferences saved/i)).toBeVisible({ timeout: 10000 })

  // 6. Recurring Expenses view — WAIT for real KPI cards & content (NO loading skeletons!)
  await page.getByRole('button', { name: 'Recurring' }).click()
  await expect(page.getByRole('heading', { name: /Recurring Expenses/i })).toBeVisible()
  await expect(page.getByText('Est. Monthly Recurring Total')).toBeVisible({ timeout: 15000 })
  await expect(page.locator('.animate-pulse')).toHaveCount(0)
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_recurring_${TRANSPORT_MODE}.png`, fullPage: true })

  // 7. Unusual Spending view — WAIT for real content (NO loading skeletons!)
  await page.getByRole('button', { name: 'Unusual Spending' }).click()
  await expect(page.getByRole('heading', { name: 'Unusual Spending Review' })).toBeVisible()
  await expect(page.getByText(/How FinPilot detects this/i)).toBeVisible({ timeout: 15000 })
  await expect(page.locator('.animate-pulse')).toHaveCount(0)
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_unusual_${TRANSPORT_MODE}.png`, fullPage: true })

  // 8. Desktop & Mobile overflow check
  const desktopOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(desktopOverflow).toBe(false)

  await page.setViewportSize({ width: 390, height: 844 })
  await expect(page.getByText(/How FinPilot detects this/i)).toBeVisible()
  const mobileOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth)
  expect(mobileOverflow).toBe(false)
  await page.screenshot({ path: `../docs/verification/screenshots/l2b_mobile_${TRANSPORT_MODE}.png`, fullPage: true })

  // Also keep canonical l2b_recurring.png / l2b_unusual.png / l2b_alerts.png / l2b_mobile.png updated on stdio run
  if (TRANSPORT_MODE === 'stdio') {
    await page.setViewportSize({ width: 1280, height: 860 })
    await page.getByRole('button', { name: 'Recurring' }).click()
    await expect(page.getByText('Est. Monthly Recurring Total')).toBeVisible({ timeout: 15000 })
    await expect(page.locator('.animate-pulse')).toHaveCount(0)
    await page.screenshot({ path: '../docs/verification/screenshots/l2b_recurring.png', fullPage: true })

    await page.getByRole('button', { name: 'Unusual Spending' }).click()
    await expect(page.getByText(/How FinPilot detects this/i)).toBeVisible({ timeout: 15000 })
    await expect(page.locator('.animate-pulse')).toHaveCount(0)
    await page.screenshot({ path: '../docs/verification/screenshots/l2b_unusual.png', fullPage: true })

    await page.getByRole('button', { name: 'Notifications' }).first().click()
    await expect(page.getByText(/No budget alerts triggered|Spent ₹/i)).toBeVisible({ timeout: 15000 })
    await expect(page.locator('.animate-pulse')).toHaveCount(0)
    await page.screenshot({ path: '../docs/verification/screenshots/l2b_alerts.png', fullPage: true })
  }

  expect(consoleErrors, `Console errors: ${consoleErrors.join('; ')}`).toEqual([])
  expect(failedRequests, `5xx requests: ${failedRequests.join('; ')}`).toEqual([])
})
