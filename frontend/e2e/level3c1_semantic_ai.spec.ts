import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const TRANSPORT_MODE = process.env.FINPILOT_EXPECTED_TRANSPORT || 'stdio'
const OUT_DIR = path.resolve(process.cwd(), '..', 'docs', 'verification', 'level3c1_evidence')

test.describe(`Level 3C.1 Customer AI Semantic Screenshots (${TRANSPORT_MODE})`, () => {
  test.beforeAll(() => {
    fs.mkdirSync(OUT_DIR, { recursive: true })
  })

  test('captures all 10 semantic AI scenarios including budget sign, context switch, filters, ranking, gross/net, cancel, timeout, and mobile', async ({
    page,
  }) => {
    // Only capture screenshots once (stdio run) to keep evidence crisp, while asserting behavior on both transports!
    const shouldSave = TRANSPORT_MODE === 'stdio'
    const unique = `${Date.now()}-${Math.floor(Math.random() * 10000)}`
    const email = `l3c1-ui-${TRANSPORT_MODE}-${unique}@test.local`
    const pw = 'Level3C1UiPass!2026'

    await page.setViewportSize({ width: 1280, height: 860 })
    await page.goto('/')
    await page.getByRole('button', { name: 'Create Account' }).click()
    await page.getByLabel('Full Name').fill(`L3C1 UI ${TRANSPORT_MODE}`)
    await page.getByLabel('Email Address').fill(email)
    await page.getByLabel('Password', { exact: true }).fill(pw)
    await page.locator('form button[type="submit"]').click()
    await expect(page.getByText('Financial Overview')).toBeVisible({ timeout: 15000 })

    // Retrieve CSRF token from session endpoint using authenticated browser context cookies
    const ses = await page.request.get('/api/auth/session').then((r) => r.json())
    const csrf = ses.csrf_token as string
    const headers = { 'X-CSRF-Token': csrf }

    // Seed synthetic November & December 2026 fixture through genuine approval-enforced MCP API!
    const seedTxs = [
      { tx_type: 'income', amount_inr: '100000.00', category_slug: 'salary', occurred_on: '2026-11-01', merchant: 'Acme Tech', description: 'Nov salary' },
      { tx_type: 'expense', amount_inr: '20000.00', category_slug: 'rent', occurred_on: '2026-11-02', merchant: 'Skyline Homes', description: 'Nov rent' },
      { tx_type: 'expense', amount_inr: '4500.00', category_slug: 'food', occurred_on: '2026-11-05', merchant: 'Swiggy', description: 'Nov meals' },
      { tx_type: 'expense', amount_inr: '6000.00', category_slug: 'groceries', occurred_on: '2026-11-10', merchant: 'DMart', description: 'Nov groceries' },
      { tx_type: 'expense', amount_inr: '3500.00', category_slug: 'shopping', occurred_on: '2026-11-14', merchant: 'Amazon India', description: 'Desk lamp' },
      { tx_type: 'refund', amount_inr: '1000.00', category_slug: 'shopping', occurred_on: '2026-11-18', merchant: 'Amazon India', description: 'Partial refund' },
      { tx_type: 'income', amount_inr: '100000.00', category_slug: 'salary', occurred_on: '2026-12-01', merchant: 'Acme Tech', description: 'Dec salary' },
      { tx_type: 'expense', amount_inr: '20000.00', category_slug: 'rent', occurred_on: '2026-12-02', merchant: 'Skyline Homes', description: 'Dec rent' },
      { tx_type: 'expense', amount_inr: '4200.00', category_slug: 'food', occurred_on: '2026-12-04', merchant: 'Zomato', description: 'Dinner' },
      { tx_type: 'expense', amount_inr: '3300.00', category_slug: 'food', occurred_on: '2026-12-11', merchant: 'Swiggy', description: 'Lunch' },
      { tx_type: 'expense', amount_inr: '5000.00', category_slug: 'groceries', occurred_on: '2026-12-08', merchant: 'BigBasket', description: 'Groceries' },
      { tx_type: 'expense', amount_inr: '9000.00', category_slug: 'travel', occurred_on: '2026-12-15', merchant: 'IRCTC', description: 'Tickets' },
      { tx_type: 'refund', amount_inr: '1500.00', category_slug: 'travel', occurred_on: '2026-12-17', merchant: 'IRCTC', description: 'Cancellation refund' },
    ]
    for (const tx of seedTxs) {
      const p = await page.request.post('/api/transactions/propose', { data: tx, headers }).then((r) => r.json())
      await page.request.post(`/api/approvals/${p.approval.approval_id}/confirm`, { data: {}, headers })
    }
    const bp = await page.request.post('/api/budgets/propose', {
      data: { category_slug: 'food', month: '2026-12', limit_inr: '6000.00', notes: 'Food cap' },
      headers,
    }).then((r) => r.json())
    await page.request.post(`/api/approvals/${bp.approval.approval_id}/confirm`, { data: {}, headers })

    await page.getByRole('button', { name: 'AI Assistant', exact: true }).click()
    const chatBox = page.getByPlaceholder(/Ask about your finances/i)
    const sendBtn = page.getByRole('button', { name: 'Send', exact: true })

    async function ask(msg: string) {
      await chatBox.fill(msg)
      await sendBtn.click()
    }

    // 1. Over-budget explanation (MUST show -₹1,500.00, ₹0.00 available, over budget!)
    await ask('Am I over my food budget for December 2026?')
    await expect(page.getByText(/Remaining balance: -₹1,500\.00/i).last()).toBeVisible({ timeout: 45000 })
    await expect(page.getByText(/available spending allowance: ₹0\.00/i).last()).toBeVisible()
    await expect(page.getByText(/have ₹1,500\.00 remaining/i)).toHaveCount(0)
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '01_over_budget.png'), fullPage: true })

    // 2. Remaining budget follow-up
    await ask('How much is remaining?')
    await expect(page.getByText(/Remaining balance: -₹1,500\.00/i)).toHaveCount(2, { timeout: 25000 })
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '02_remaining_followup.png'), fullPage: true })

    // 3. Switch from category context to aggregate total spending
    await ask('What is my total spending this month?')
    await expect(page.getByText(/₹40,000\.00/).last()).toBeVisible({ timeout: 45000 })
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '03_switch_category_to_total.png'), fullPage: true })

    // 4. Merchant-specific filtering (Swiggy only, excludes Zomato!)
    await ask('Show all transactions at Swiggy in December 2026.')
    await expect(page.getByText(/Found 1 matching transaction/i).last()).toBeVisible({ timeout: 45000 })
    await expect(page.getByText(/Swiggy.*3,300\.00/i).last()).toBeVisible()
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '04_merchant_swiggy.png'), fullPage: true })

    // 5. Under-amount filtering (< ₹4,000)
    await ask('Show December 2026 transactions under ₹4,000.')
    await expect(page.getByText(/Found 2 matching transaction/i).last()).toBeVisible({ timeout: 45000 })
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '05_under_4000.png'), fullPage: true })

    // 6. Top-2 largest expenses (excludes salary!)
    await ask('Show my 2 largest expenses in November 2026.')
    await expect(page.getByText(/Showing (?:top )?2 matching transaction/i).last()).toBeVisible({ timeout: 45000 })
    await expect(page.getByText(/Skyline Homes.*20,000\.00/i).last()).toBeVisible()
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '06_top2_expenses.png'), fullPage: true })

    // 7. Gross vs net spending
    await ask('What was my December 2026 salary income and gross spending before refunds?')
    await expect(page.getByText(/gross expenses ₹41,500\.00/i).last()).toBeVisible({ timeout: 45000 })
    await expect(page.getByText(/Salary income: ₹1,00,000\.00/i).last()).toBeVisible()
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '07_gross_vs_net.png'), fullPage: true })

    // 8. Approval proposal & cancellation
    await ask('Add ₹450.50 as a food expense for today.')
    const propCard = page.locator('[data-testid^="approval-card-"]').last()
    await expect(propCard).toBeVisible({ timeout: 45000 })
    await propCard.getByRole('button', { name: 'Cancel' }).click()
    await expect(page.getByText('Cancelled: no change was made.').last()).toBeVisible()
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '08_approval_cancel.png'), fullPage: true })

    // 9. Safe timeout / unavailable model response (intercepted cleanly in UI without modifying live backend!)
    await page.route('**/api/assistant/chat', async (route) => {
      await route.fulfill({
        status: 200,
        json: {
          reply: 'The AI request timed out after 45.0s during ollama_round_1. No new financial actions were executed. You can retry or use Dashboard, Transactions, and Budgets directly.',
          status: 'llm_timeout',
          timeout_stage: 'ollama_round_1',
          error_class: 'AssistantTimeoutError',
          proposals: [],
          tool_traces: [],
        },
      })
    })
    await ask('Summarize my spending right now.')
    const timeoutMsg = page.getByText(/timed out after 45\.0s/i).last()
    await expect(timeoutMsg).toBeVisible({ timeout: 10000 })
    await timeoutMsg.scrollIntoViewIfNeeded()
    await page.waitForTimeout(450)
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '09_timeout_unavailable.png'), fullPage: true })
    await page.unroute('**/api/assistant/chat')

    // 10. Mobile assistant layout (390x844)
    await page.setViewportSize({ width: 390, height: 844 })
    await timeoutMsg.scrollIntoViewIfNeeded()
    await page.waitForTimeout(400)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > window.innerWidth
    )
    expect(overflow).toBe(false)
    if (shouldSave) await page.screenshot({ path: path.join(OUT_DIR, '10_mobile_assistant.png'), fullPage: true })
  })
})
