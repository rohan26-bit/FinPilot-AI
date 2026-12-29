import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const __dirname = path.dirname(fileURLToPath(import.meta.url))
const SCREENSHOT_DIR = path.resolve(__dirname, '../../docs/verification/screenshots')

test.describe('FinPilot AI Browser Verification', () => {
  test('full end-to-end UI, workflows 1-5, CRUD approvals, isolation, and mobile layout', async ({ page }) => {
    fs.mkdirSync(SCREENSHOT_DIR, { recursive: true })
    const consoleErrors: string[] = []
    const serverErrors: string[] = []
    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        consoleErrors.push(msg.text())
      }
    })
    page.on('response', (resp) => {
      if (resp.url().includes('/api/') && resp.status() >= 500) {
        serverErrors.push(`${resp.status()} ${resp.url()}`)
      }
    })

    // 1. Login screen
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'FinPilot AI' })).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '01_login.png'), fullPage: true })

    // Log in as synthetic user Aarav Sharma (from local gitignored demo_credentials.json)
    const todayIst =
      (process.env.FINPILOT_SYNTHETIC_CLOCK || '').trim().slice(0, 10) ||
      new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
    const credsPath = path.resolve(__dirname, '../../demo_credentials.json')
    expect(fs.existsSync(credsPath)).toBeTruthy()
    const creds = JSON.parse(fs.readFileSync(credsPath, 'utf-8'))
    const aarav = creds['aarav.sharma@finpilot.demo']
    await page.getByLabel('Email Address').fill(aarav.email)
    await page.getByLabel('Password', { exact: true }).fill(aarav.password)
    await page.locator('form button[type="submit"]').click()

    // 2. Dashboard screen (anchor month to 2026-12)
    await expect(page.getByRole('heading', { name: 'Financial Overview' })).toBeVisible({ timeout: 20_000 })
    await page.locator('#global-month-picker').fill('2026-12')
    await expect(page.getByText('Monthly Income', { exact: true })).toBeVisible()
    await expect(page.getByText('Monthly Net Expenses', { exact: true })).toBeVisible()
    await expect(page.getByText(/Budget Utilization \(\d+\)/)).toBeVisible()
    await expect(page.locator('.recharts-responsive-container').first()).toBeVisible()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '02_dashboard.png'), fullPage: true })

    // 3. AI Assistant: Workflows 1, 2, 3, 4 (Cancel + Confirm), 5
    await page.getByRole('button', { name: 'AI Assistant' }).click()
    await expect(page.getByRole('heading', { name: 'AI Finance Assistant' })).toBeVisible()
    const chatInput = page.getByPlaceholder(/Ask about your finances/i)

    // Workflow 1
    await chatInput.fill('How much did I spend this month, and which category has the highest spending?')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText(/MCP Execution Details/i).first()).toBeVisible({ timeout: 60_000 })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '03_assistant_response.png'), fullPage: true })

    await page.getByText(/MCP Execution Details/i).first().click()
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '04_mcp_execution_details.png'), fullPage: true })

    // Workflow 2 & Workflow 3
    await chatInput.fill('Am I exceeding my food budget this month?')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText(/MCP Execution Details/i).nth(1)).toBeVisible({ timeout: 60_000 })

    await chatInput.fill('Compare my expenses for November and December.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText(/MCP Execution Details/i).nth(2)).toBeVisible({ timeout: 60_000 })

    // Workflow 4 (Cancel first, then Confirm)
    await chatInput.fill('Add ₹1,500 as a food expense for today.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText('Human Approval Required').first()).toBeVisible({ timeout: 60_000 })
    await page.getByRole('button', { name: 'Cancel' }).first().click()
    await expect(page.getByText('CANCELLED').first()).toBeVisible({ timeout: 15_000 })

    await chatInput.fill('Add ₹1,500 as a food expense for today.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByRole('button', { name: /Confirm & Execute/i }).first()).toBeVisible({ timeout: 60_000 })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '05_transaction_approval.png'), fullPage: true })
    await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
    await expect(page.getByText('EXECUTED').first()).toBeVisible({ timeout: 20_000 })

    // Live browser check for ₹450.50 monetary accuracy -> exact ₹450.50 display & 45050 integer paise persisted
    const before450 = await page.request.get('/api/transactions?month=2026-12&page_size=100')
    expect(before450.status()).toBe(200)
    const before450Count = (await before450.json()).total_count

    await chatInput.fill('Add ₹450.50 as a food expense for today.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText(/₹450\.50/).first()).toBeVisible({ timeout: 60_000 })
    // Verify 0 writes before explicit confirmation
    const mid450 = await (await page.request.get('/api/transactions?month=2026-12&page_size=100')).json()
    expect(mid450.total_count).toBe(before450Count)

    // Test cancellation -> 0 writes
    await page.getByRole('button', { name: 'Cancel' }).first().click()
    await expect(page.getByText('CANCELLED').nth(1)).toBeVisible({ timeout: 15_000 })
    const afterCancel450 = await (await page.request.get('/api/transactions?month=2026-12&page_size=100')).json()
    expect(afterCancel450.total_count).toBe(before450Count)

    // Re-propose and confirm -> exactly 1 persisted transaction with 45050 paise
    await chatInput.fill('Add ₹450.50 as a food expense for today.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByRole('button', { name: /Confirm & Execute/i }).first()).toBeVisible({ timeout: 60_000 })
    await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
    await expect(page.getByText('EXECUTED').nth(1)).toBeVisible({ timeout: 20_000 })

    const afterConfirm450 = await (await page.request.get('/api/transactions?month=2026-12&page_size=100')).json()
    expect(afterConfirm450.total_count).toBe(before450Count + 1)
    const persisted450 = afterConfirm450.items.find(
      (it: { amount_paise: number; occurred_on: string }) => it.amount_paise === 45050 && it.occurred_on === todayIst
    )
    expect(persisted450).toBeTruthy()
    expect(persisted450.amount_inr_formatted).toBe('₹450.50')

    // Workflow 5
    await chatInput.fill('Prepare my monthly financial report.')
    await page.getByRole('button', { name: 'Send' }).click()
    await expect(page.getByText(/MCP Execution Details/i).nth(3)).toBeVisible({ timeout: 60_000 })

    // 4. Transactions screen: filtering, pagination, manual add -> edit -> delete with approvals
    await page.getByRole('button', { name: 'Transactions', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Transactions', exact: true })).toBeVisible()
    await expect(page.getByText('Loading transactions…')).toBeHidden({ timeout: 15_000 })
    await expect(page.locator('tbody tr').first()).toContainText('₹', { timeout: 15_000 })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '06_transactions.png'), fullPage: true })

    // Test pagination Next if available
    const nextBtn = page.getByRole('button', { name: 'Next' })
    if (await nextBtn.isVisible() && await nextBtn.isEnabled()) {
      await nextBtn.click()
      await expect(page.getByText(/Page 2 of/)).toBeVisible()
      await page.getByRole('button', { name: 'Previous' }).click()
      await expect(page.getByText(/Page 1 of/)).toBeVisible()
    }

    // Manual add -> edit -> delete cleanup on Transactions page
    await page.getByRole('button', { name: 'Add Transaction' }).click()
    await page.getByPlaceholder('1500.00').fill('425.00')
    await page.getByPlaceholder('Swiggy / BigBasket').fill('Playwright Test Bistro')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
    await expect(page.getByText('EXECUTED').first()).toBeVisible({ timeout: 20_000 })
    await expect(page.getByText('Playwright Test Bistro').first()).toBeVisible({ timeout: 15_000 })

    // Edit the just-created transaction
    const pwRow = page.locator('tbody tr', { hasText: 'Playwright Test Bistro' }).first()
    await pwRow.getByLabel(/Edit /i).click()
    await page.getByPlaceholder('1500.00').fill('475.00')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
    await expect(page.getByText('EXECUTED').first()).toBeVisible({ timeout: 15_000 })
    await expect(
      page.locator('tbody tr', { hasText: 'Playwright Test Bistro' }).first()
    ).toContainText('₹475.00', { timeout: 15_000 })

    // Clean up any Playwright Test Bistro & Workflow 4 ₹1,500.00 rows so demo seed stays pristine
    while ((await page.locator('tbody tr', { hasText: 'Playwright Test Bistro' }).count()) > 0) {
      const rowDel = page.locator('tbody tr', { hasText: 'Playwright Test Bistro' }).first()
      await rowDel.getByLabel(/Delete /i).click()
      await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
      await expect(page.getByText('EXECUTED').first()).toBeVisible({ timeout: 15_000 })
      await page.waitForTimeout(400)
    }

    while ((await page.locator('tbody tr', { hasText: todayIst }).filter({ hasText: '₹1,500.00' }).count()) > 0) {
      const wf4Row = page.locator('tbody tr', { hasText: todayIst }).filter({ hasText: '₹1,500.00' }).first()
      await wf4Row.getByLabel(/Delete /i).click()
      await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
      await expect(page.getByText('EXECUTED').first()).toBeVisible({ timeout: 15_000 })
      await page.waitForTimeout(400)
    }

    while ((await page.locator('tbody tr', { hasText: todayIst }).filter({ hasText: '₹450.50' }).count()) > 0) {
      const row450 = page.locator('tbody tr', { hasText: todayIst }).filter({ hasText: '₹450.50' }).first()
      await row450.getByLabel(/Delete /i).click()
      await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
      await expect(page.getByText('EXECUTED').first()).toBeVisible({ timeout: 15_000 })
      await page.waitForTimeout(400)
    }

    // 5. Budgets screen
    await page.getByRole('button', { name: 'Budgets', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Budgets' })).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('Food & Dining').first()).toBeVisible({ timeout: 15_000 })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '07_budgets.png'), fullPage: true })

    // 6. Financial Report screen
    await page.getByRole('button', { name: 'Reports', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Monthly Financial Reports' })).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('Category Breakdown').first()).toBeVisible({ timeout: 15_000 })
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '08_financial_report.png'), fullPage: true })

    // 7. Mobile viewport responsiveness & horizontal overflow check
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('button', { name: 'Open navigation' }).click()
    await page.getByRole('dialog', { name: 'Navigation menu' }).getByRole('button', { name: 'Overview', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'Financial Overview' })).toBeVisible()
    const hasOverflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    )
    expect(hasOverflow).toBe(false)
    await page.waitForTimeout(800)
    await page.screenshot({ path: path.join(SCREENSHOT_DIR, '09_mobile_layout.png'), fullPage: true })

    // 8. Sign out & Register new isolated user -> empty state + budget creation + isolation check
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.getByRole('button', { name: 'Sign Out', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Create Account', exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Create Account', exact: true }).click()
    await page.getByLabel('Full Name').fill('Isolated Second User')
    await page.getByLabel('Email Address').fill(`iso-${Date.now()}@test.local`)
    await page.getByLabel('Password', { exact: true }).fill('IsolatedPass!2026')
    await page.locator('form button[type="submit"]').click()
    await expect(page.getByText(/No transactions recorded/i).first()).toBeVisible({ timeout: 20_000 })

    // Create & update a budget for this isolated user
    await page.getByRole('button', { name: 'Budgets', exact: true }).click()
    await page.getByRole('button', { name: 'Create Budget', exact: true }).click()
    await page.getByPlaceholder('8000.00').fill('8000')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    await page.getByRole('button', { name: /Confirm & Execute/i }).first().click()
    await expect(page.getByText('On Track').first()).toBeVisible({ timeout: 15_000 })
    await expect(page.getByText('₹8,000.00').first()).toBeVisible({ timeout: 15_000 })
    await expect(page.locator('.animate-pulse')).toHaveCount(0, { timeout: 10_000 })
    await page.waitForTimeout(250)

    // Sign out cleanly so isolated session & its MCP subprocesses terminate cleanly
    await page.getByRole('button', { name: 'Sign Out', exact: true }).click()
    await expect(page.getByRole('heading', { name: 'FinPilot AI' })).toBeVisible()

    expect(consoleErrors).toEqual([])
    expect(serverErrors).toEqual([])
  })
})
