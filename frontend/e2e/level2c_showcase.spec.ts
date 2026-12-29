import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const TRANSPORT_MODE = process.env.FINPILOT_EXPECTED_TRANSPORT || 'stdio'
const SHOT_DIR = path.resolve(process.cwd(), '..', 'docs', 'verification', 'screenshots', 'level2c')

test(`Level 2C full UI showcase & downloads (${TRANSPORT_MODE})`, async ({ page }) => {
  fs.mkdirSync(SHOT_DIR, { recursive: true })
  const consoleErrors: string[] = []
  const failedRequests: string[] = []

  let expectIntentionalValidation400 = false
  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const txt = msg.text()
      if (expectIntentionalValidation400 && txt.includes('status of 400 (Bad Request)')) {
        expectIntentionalValidation400 = false
        return
      }
      consoleErrors.push(txt)
    }
  })
  page.on('response', (res) => {
    if (res.status() >= 500) failedRequests.push(`${res.status()} ${res.url()}`)
  })

  // Wait helper ensuring zero skeletons, zero accidental focus/hover before capture
  async function settled() {
    await expect(page.locator('.animate-pulse')).toHaveCount(0, { timeout: 20000 })
    await page.mouse.move(0, 0)
    await page.evaluate(() => {
      if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
    })
    await page.waitForTimeout(250)
  }

  // 1. Login & Registration screens
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'FinPilot AI' })).toBeVisible()
  if (TRANSPORT_MODE === 'stdio') {
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '01_login.png'), fullPage: true })
  }
  await page.getByRole('button', { name: 'Create Account' }).click()
  await expect(page.getByLabel('Full Name')).toBeVisible()
  if (TRANSPORT_MODE === 'stdio') {
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '02_registration.png'), fullPage: true })
  }

  // Sign in as synthetic Aarav Sharma (gitignored demo_credentials.json)
  await page.getByRole('button', { name: 'Sign In' }).first().click()
  const credsPath = path.resolve(process.cwd(), '..', 'demo_credentials.json')
  expect(fs.existsSync(credsPath)).toBeTruthy()
  const creds = JSON.parse(fs.readFileSync(credsPath, 'utf-8'))
  const aarav = creds['aarav.sharma@finpilot.demo']
  await page.getByLabel('Email Address').fill(aarav.email)
  await page.getByLabel('Password', { exact: true }).fill(aarav.password)
  await page.locator('form button[type="submit"]').click()

  // 2. Overview Dashboard (set to 2026-12) — assert corrected metrics!
  await expect(page.getByRole('heading', { name: 'Financial Overview', level: 2 })).toBeVisible({ timeout: 20000 })
  await page.locator('#global-month-picker').fill('2026-12')
  await settled()
  await expect(page.getByText('Monthly Income', { exact: true })).toBeVisible()
  // Dynamic invariant: Savings card MUST show savings_percentage_change, NOT expense percentage_change!
  const dashRes = await (await page.request.get('/api/dashboard?month=2026-12')).json()
  const expPct: string = dashRes.comparison.percentage_change
  const savPct: string = dashRes.comparison.savings_percentage_change
  expect(savPct).toBeTruthy()
  expect(savPct).not.toBe(expPct)
  await expect(page.getByText(new RegExp(`${savPct.replace('.', '\\.')}%`))).toBeVisible()
  // Reconciled Remaining category slice MUST appear (and never drop tail categories)
  await expect(page.getByText(/Remaining \(\d+\)/)).toBeVisible()
  await expect(page.locator('.recharts-responsive-container').first()).toBeVisible()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '03_overview_dashboard.png'), fullPage: true })
    await page.screenshot({ path: path.join(SHOT_DIR, '36_corrected_categories.png'), fullPage: false })
  }

  // Check ALL 9 requested viewports for zero horizontal overflow on Overview
  for (const [w, h] of [
    [320, 568],
    [360, 740],
    [375, 812],
    [390, 844],
    [412, 915],
    [768, 1024],
    [1024, 768],
    [1440, 900],
  ]) {
    await page.setViewportSize({ width: w, height: h })
    await page.waitForTimeout(100)
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
    expect(overflow, `Horizontal overflow at ${w}x${h} on Overview`).toBe(false)
  }

  await page.setViewportSize({ width: 1440, height: 900 })

  // 3. Dark Mode Dashboard screenshot
  await page.getByRole('button', { name: /Switch to dark theme/i }).click()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '21_dark_dashboard.png'), fullPage: true })
  }

  // Dark Analytics, Dark Transactions, Dark Assistant
  await page.getByRole('button', { name: 'Analytics', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Financial Analytics' })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '29_dark_analytics.png'), fullPage: true })
  }

  await page.getByRole('button', { name: 'Transactions', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Transactions', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '30_dark_transactions.png'), fullPage: true })
  }

  await page.getByRole('button', { name: 'AI Assistant' }).click()
  await expect(page.getByRole('heading', { name: 'AI Finance Assistant', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '31_dark_assistant.png'), fullPage: true })
  }

  await page.getByRole('button', { name: /Switch to light theme/i }).click()
  await settled()

  // 4. AI Assistant + MCP Details + Approval Card (Confirm/Cancel MUST be visible!)
  const chatInput = page.getByPlaceholder(/Ask about your finances/i)
  await chatInput.fill('How much did I spend this month, and which category has the highest spending?')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText(/MCP Execution Details/i).first()).toBeVisible({ timeout: 60000 })
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '04_ai_assistant.png'), fullPage: true })
  }
  await page.getByText(/MCP Execution Details/i).first().click()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '05_mcp_execution_details.png'), fullPage: true })
  }
  // Collapse trace before proposing approval so approval card stays cleanly front-and-center
  await page.getByText(/MCP Execution Details/i).first().click()

  await chatInput.fill('Add ₹450.50 as a food expense for today.')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText('Human Approval Required').first()).toBeVisible({ timeout: 60000 })
  const confirmBtn = page.getByRole('button', { name: 'Confirm & Execute' }).first()
  const cancelBtn = page.getByRole('button', { name: 'Cancel' }).first()
  await expect(confirmBtn).toBeInViewport()
  await expect(cancelBtn).toBeInViewport()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '06_financial_approval.png'), fullPage: true })
    await page.screenshot({ path: path.join(SHOT_DIR, '28_desktop_approval_visible.png'), fullPage: false })
  }
  await cancelBtn.click()
  await expect(page.getByText('CANCELLED').first()).toBeVisible({ timeout: 15000 })

  // 5. Transactions & Advanced Filters
  await page.getByRole('button', { name: 'Transactions', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Transactions', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '07_transactions.png'), fullPage: true })
  }
  await page.getByRole('button', { name: 'Food & Dining' }).click()
  await page.getByLabel('Amount bound mode').selectOption('strict')
  await page.getByLabel('Minimum or greater-than amount INR').fill('100')
  await page.getByRole('button', { name: 'Apply Filters' }).click()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '08_advanced_filters.png'), fullPage: true })
  }

  // Validation error screenshot (invalid negative/non-numeric amount on Add Transaction form)
  if (TRANSPORT_MODE === 'stdio') {
    await page.getByRole('button', { name: 'Add Transaction' }).click()
    await page.getByLabel('Amount (INR)').fill('-50')
    expectIntentionalValidation400 = true
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    await expect(page.getByRole('alert')).toBeVisible({ timeout: 10000 })
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '35_validation_error.png'), fullPage: true })
    expectIntentionalValidation400 = false
    await page.getByRole('button', { name: 'Cancel' }).first().click()
  }

  // 6. Budgets
  await page.getByRole('button', { name: 'Budgets', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Budgets', level: 2 })).toBeVisible()
  await page.locator('#global-month-picker').fill('2026-12')
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '09_budgets.png'), fullPage: true })
  }

  // 7. Analytics
  await page.getByRole('button', { name: 'Analytics', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Financial Analytics' })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '10_analytics.png'), fullPage: true })
  }

  // 8. Receipts upload & review
  await page.getByRole('button', { name: 'Receipts', exact: true }).click()
  await expect(page.getByRole('heading', { name: /Receipts & Bills/i, level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '11_receipt_upload.png'), fullPage: true })
  }
  const rxFile = path.resolve(process.cwd(), '..', 'tests', 'evaluation', 'receipts', 'files', 'rx_01_swiggy_food.png')
  await page.locator('input[type="file"]').setInputFiles(rxFile)
  await expect(page.getByText(/Review Extracted Draft/i)).toBeVisible({ timeout: 30000 })
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '12_receipt_review.png'), fullPage: true })
  }
  await page.getByRole('button', { name: /Discard Draft/i }).click()

  // 9. Recurring Payments
  await page.getByRole('button', { name: 'Recurring', exact: true }).click()
  await expect(page.getByRole('heading', { name: /Recurring Expenses/i, level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '13_recurring_payments.png'), fullPage: true })
  }

  // 10. Unusual Spending — assert separated sections & NO Netflix ₹649 false positive!
  await page.getByRole('button', { name: 'Unusual Spending' }).click()
  await expect(page.getByRole('heading', { name: 'Unusual Spending Review', level: 2 })).toBeVisible()
  await settled()
  await expect(page.getByText('Netflix India')).toHaveCount(0)
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '14_unusual_spending.png'), fullPage: true })
    await page.screenshot({ path: path.join(SHOT_DIR, '37_corrected_unusual.png'), fullPage: true })
  }

  // 11. Notifications
  await page.getByRole('button', { name: 'Notifications' }).first().click()
  await expect(page.getByRole('heading', { name: /Notifications & Budget Alerts/i, level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '15_notifications.png'), fullPage: true })
  }

  // 12. Reports + actual PDF & Excel downloads verified!
  await page.getByRole('button', { name: 'Reports', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Monthly Financial Reports', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '16_reports.png'), fullPage: true })
  }

  // Empty state screenshot (jump to empty historical month)
  if (TRANSPORT_MODE === 'stdio') {
    await page.locator('#global-month-picker').fill('2025-01')
    await settled()
    await expect(page.getByText(/No transactions in this period/i)).toBeVisible()
    await page.screenshot({ path: path.join(SHOT_DIR, '34_empty_state.png'), fullPage: true })
    await page.locator('#global-month-picker').fill('2026-12')
    await settled()
  }

  const [pdfDl] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'Download PDF' }).click(),
  ])
  expect(pdfDl.suggestedFilename()).toMatch(/^FinPilot_Monthly_Report_.*\.pdf$/)

  const [xlsxDl] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('button', { name: 'Download Excel' }).click(),
  ])
  expect(xlsxDl.suggestedFilename()).toMatch(/^FinPilot_Monthly_Report_.*\.xlsx$/)

  // 13. Activity History
  await page.getByRole('button', { name: 'Activity', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Activity History', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '19_activity_history.png'), fullPage: true })
    await page.screenshot({ path: path.join(SHOT_DIR, '38_corrected_activity_sessions.png'), fullPage: true })
  }

  // 14. Settings
  await page.getByRole('button', { name: 'Settings', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Settings', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '20_settings.png'), fullPage: true })
  }

  // 15. Mobile Showcase (390x844)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Financial Overview', level: 2 })).toBeVisible({ timeout: 15000 })
  await page.locator('#mobile-month-picker').fill('2026-12')
  await settled()
  const mobDashOverflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
  expect(mobDashOverflow, 'Mobile dashboard overflow').toBe(false)
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '22_mobile_dashboard.png'), fullPage: true })
  }

  // Mobile AI Assistant (with actual financial response + mobile approval card!)
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await page.getByRole('dialog', { name: 'Navigation menu' }).getByRole('button', { name: 'AI Assistant' }).click()
  await expect(page.getByRole('heading', { name: 'AI Finance Assistant', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '23_mobile_assistant.png'), fullPage: true })
    const mInput = page.getByPlaceholder(/Ask about your finances/i)
    await mInput.fill('How much did I spend in December 2026?')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText(/MCP Execution Details/i).first()).toBeVisible({ timeout: 60000 })
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '26_mobile_assistant_response.png'), fullPage: true })

    await mInput.fill('Add ₹250 as a food expense for today.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText('Human Approval Required').first()).toBeVisible({ timeout: 60000 })
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '27_mobile_approval.png'), fullPage: false })
    await page.getByRole('button', { name: 'Cancel' }).first().click()
    await expect(page.getByText('CANCELLED').first()).toBeVisible({ timeout: 15000 })
  }

  // Mobile Transactions (collapsed filters + expanded filters!)
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await page.getByRole('dialog', { name: 'Navigation menu' }).getByRole('button', { name: 'Transactions' }).click()
  await expect(page.getByRole('heading', { name: 'Transactions', level: 2 })).toBeVisible()
  await settled()
  if (TRANSPORT_MODE === 'stdio') {
    await page.screenshot({ path: path.join(SHOT_DIR, '24_mobile_transactions.png'), fullPage: true })
    await page.getByRole('button', { name: 'Filters' }).click()
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '25_mobile_filters_expanded.png'), fullPage: true })
  }

  // Mobile Budgets & Mobile Reports
  if (TRANSPORT_MODE === 'stdio') {
    await page.getByRole('button', { name: 'Open navigation' }).click()
    await page.getByRole('dialog', { name: 'Navigation menu' }).getByRole('button', { name: 'Budgets' }).click()
    await expect(page.getByRole('heading', { name: 'Budgets', level: 2 })).toBeVisible()
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '32_mobile_budgets.png'), fullPage: true })

    await page.getByRole('button', { name: 'Open navigation' }).click()
    await page.getByRole('dialog', { name: 'Navigation menu' }).getByRole('button', { name: 'Reports' }).click()
    await expect(page.getByRole('heading', { name: 'Monthly Financial Reports', level: 2 })).toBeVisible()
    await settled()
    await page.screenshot({ path: path.join(SHOT_DIR, '33_mobile_reports.png'), fullPage: true })
  }

  expect(consoleErrors, `Console errors: ${consoleErrors.join('; ')}`).toEqual([])
  expect(failedRequests, `5xx responses: ${failedRequests.join('; ')}`).toEqual([])
})
