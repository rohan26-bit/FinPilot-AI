import { expect, test, type Page } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const OUT_DIR = path.resolve(process.cwd(), '../docs/verification/level3d1_evidence')
const BASE_URL = process.env.CONTAINER_BASE_URL || 'http://127.0.0.1:5175'
const TARGET_DATE =
  (process.env.FINPILOT_SYNTHETIC_CLOCK || '').trim().slice(0, 10) ||
  new Date().toLocaleDateString('en-CA', { timeZone: 'Asia/Kolkata' })
const TARGET_MONTH = TARGET_DATE.slice(0, 7)
const TARGET_MONTH_LABEL = new Date(`${TARGET_MONTH}-01T12:00:00Z`).toLocaleString('en-US', {
  month: 'long',
  year: 'numeric',
  timeZone: 'UTC',
})

async function waitLoaded(page: Page) {
  await expect(page.locator('.animate-pulse')).toHaveCount(0, { timeout: 25_000 })
}

test.describe('Level 3D Containerized Stack Verification (Nginx + 2-Worker Backend + Redis + 3 Private HTTP MCP Servers + Host Ollama)', () => {
  test.setTimeout(300_000)

  test('capture 13 verified screenshots: login, loaded dashboard, approval/confirm, cancel, AI MCP details, unavailable/timeout/recovery, mobile', async ({ page }) => {
    fs.mkdirSync(OUT_DIR, { recursive: true })
    const consoleErrors: string[] = []
    const pageErrors: string[] = []
    const failed5xx: string[] = []

    page.on('console', (msg) => {
      if (msg.type() === 'error') {
        const text = msg.text()
        if (!text.includes('favicon')) consoleErrors.push(text)
      }
    })
    page.on('pageerror', (err) => pageErrors.push(String(err)))
    page.on('response', (resp) => {
      if (resp.status() >= 500) failed5xx.push(`${resp.status()} ${resp.url()}`)
    })

    // 1. Login screen rendered through Nginx reverse proxy with strict CSP
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto(BASE_URL, { waitUntil: 'networkidle' })
    await expect(page.getByText('FinPilot AI').first()).toBeVisible({ timeout: 20_000 })
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '01_login.png'), fullPage: true })

    // Register a fresh synthetic user inside isolated finpilot_verify DB
    const email = `l3d1-e2e-${Date.now()}@verify.local`
    const password = 'ContainerUser!2026'
    await page.getByRole('button', { name: /create account|register/i }).click()
    await page.getByLabel(/full name/i).fill('Container E2E User')
    await page.getByLabel(/email/i).fill(email)
    await page.getByLabel(/^password$/i).fill(password)
    await page.getByRole('button', { name: /create account/i }).last().click()

    await expect(page.getByText(/Monthly Net Expenses|Overview/i).first()).toBeVisible({ timeout: 25_000 })
    await waitLoaded(page)

    // 2. Transactions screen: propose ₹450.50 manual expense & capture pending approval card (NO skeletons)
    await page.getByRole('button', { name: 'Transactions' }).click()
    await expect(page.getByRole('heading', { name: /transactions/i }).first()).toBeVisible({ timeout: 15_000 })
    await waitLoaded(page)
    await page.getByRole('button', { name: /add transaction/i }).click()
    await page.locator('#tx-amount').fill('450.50')
    const txDateInput = page.locator('#tx-date')
    if (await txDateInput.isVisible().catch(() => false)) {
      await txDateInput.fill(TARGET_DATE)
    }
    await page.locator('#tx-merchant').fill('Verify Cafe')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    const txApprovalCard = page.locator('[data-testid^="approval-card-"]').first()
    await expect(txApprovalCard).toBeVisible({ timeout: 15_000 })
    await expect(txApprovalCard).toContainText('₹450.50')
    await expect(txApprovalCard).toContainText('Verify Cafe')
    await expect(txApprovalCard.getByRole('button', { name: 'Confirm & Execute' })).toBeVisible()
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '03_pending_manual_approval.png'), fullPage: true })

    // 3. Confirm mutation through 2-worker backend + private HTTP transactions MCP server
    await txApprovalCard.getByRole('button', { name: 'Confirm & Execute' }).click()
    await expect(txApprovalCard).toContainText('EXECUTED', { timeout: 15_000 })
    await expect(page.getByText('Verify Cafe').first()).toBeVisible({ timeout: 15_000 })
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '04_executed_transaction.png'), fullPage: true })

    // 4. Return to Overview AFTER confirming transaction so dashboard is populated with real data (no skeletons!)
    await page.getByRole('button', { name: 'Overview' }).click()
    await expect(page.getByText(/₹450\.50/).first()).toBeVisible({ timeout: 20_000 })
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '02_dashboard_loaded.png'), fullPage: true })

    // 5. Budgets screen: propose a food budget then CANCEL (verify CANCELLED state + zero write)
    await page.getByRole('button', { name: 'Budgets' }).click()
    await expect(page.getByRole('heading', { name: /budgets/i }).first()).toBeVisible({ timeout: 15_000 })
    await waitLoaded(page)
    await page.getByRole('button', { name: /add budget|create budget|set budget/i }).first().click()
    await page.locator('#bud-lim').fill('6000')
    await page.getByRole('button', { name: 'Create Approval Request' }).click()
    const budCard = page.locator('[data-testid^="approval-card-"]').first()
    await expect(budCard).toBeVisible({ timeout: 15_000 })
    await expect(budCard).toContainText('₹6,000.00')
    await budCard.getByRole('button', { name: 'Cancel' }).click()
    await expect(budCard).toContainText('CANCELLED', { timeout: 15_000 })
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '05_cancelled_budget.png'), fullPage: true })

    // 6. AI Assistant calling host Ollama via host.docker.internal + private HTTP MCP server
    await page.getByRole('button', { name: 'AI Assistant' }).click()
    const input = page.locator('#assistant-input')
    await expect(input).toBeVisible({ timeout: 15_000 })
    await waitLoaded(page)
    await input.fill('Add ₹250 as a food expense for today')
    await input.press('Enter')
    const aiProposalCard = page.locator('[data-testid^="approval-card-"]').first()
    await expect(aiProposalCard).toBeVisible({ timeout: 60_000 })
    await expect(aiProposalCard).toContainText('₹250.00')
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '06_ai_assistant_proposal.png'), fullPage: true })

    // 7. Cancel AI proposal cleanly & capture explicit CANCELLED confirmation
    await aiProposalCard.getByRole('button', { name: 'Cancel' }).click()
    await expect(aiProposalCard).toContainText('CANCELLED', { timeout: 15_000 })
    await waitLoaded(page)
    await page.screenshot({ path: path.join(OUT_DIR, '08_ai_cancelled.png'), fullPage: true })

    // 8. Live MCP read query + expand MCP Execution Details panel
    await input.fill(`What is my total ${TARGET_MONTH_LABEL} spending?`)
    await input.press('Enter')
    const detailsBtn = page.getByRole('button', { name: /MCP Execution Details/i }).first()
    await expect(detailsBtn).toBeVisible({ timeout: 60_000 })
    await expect(page.getByText(/₹450\.50/).first()).toBeVisible({ timeout: 30_000 })
    await detailsBtn.click()
    const tracePanel = page.getByText(/analytics|streamable_http|get_monthly_expenses/i).first()
    await expect(tracePanel).toBeVisible({ timeout: 10_000 })
    await tracePanel.scrollIntoViewIfNeeded()
    await page.waitForTimeout(300)
    await page.screenshot({ path: path.join(OUT_DIR, '07_mcp_execution_details.png'), fullPage: true })

    // 9. Simulated UI state for dependency unavailable (matching backend JSON contract; real outage tested in Phase 6 script)
    await page.route('**/api/assistant/chat', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          reply: 'The local AI model (Ollama) is currently unavailable. Please verify Ollama is running on the host and retry; no financial changes were made.',
          status: 'unavailable',
          proposals: [],
          tool_traces: [],
          fallback_used: false,
          fallback_reason: 'ollama_unavailable',
          timeout_stage: null,
        }),
      })
    })
    await input.fill('Check spending while Ollama is unavailable')
    await input.press('Enter')
    const unavailMsg = page.getByText(/currently unavailable/i).first()
    await expect(unavailMsg).toBeVisible({ timeout: 15_000 })
    await unavailMsg.scrollIntoViewIfNeeded()
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(OUT_DIR, '09_dependency_unavailable.png'), fullPage: true })
    await page.unroute('**/api/assistant/chat')

    // 10. Simulated UI state for AI timeout (matching backend timeout_stage JSON contract)
    await page.route('**/api/assistant/chat', async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          reply: 'The AI assistant timed out waiting for the local model (stage: ollama_inference). No financial changes were made; please retry.',
          status: 'timeout',
          proposals: [],
          tool_traces: [],
          fallback_used: false,
          fallback_reason: 'llm_timeout',
          timeout_stage: 'ollama_inference',
        }),
      })
    })
    await input.fill('Check spending during model timeout')
    await input.press('Enter')
    const timeoutMsg = page.getByText(/timed out/i).first()
    await expect(timeoutMsg).toBeVisible({ timeout: 15_000 })
    await timeoutMsg.scrollIntoViewIfNeeded()
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(OUT_DIR, '10_ai_timeout.png'), fullPage: true })
    await page.unroute('**/api/assistant/chat')

    // 11. Live recovery check after unrouting (genuine round-trip to host Ollama + HTTP MCP stack)
    await input.fill(`Show my ${TARGET_MONTH_LABEL} net expenses again`)
    await input.press('Enter')
    await expect(page.getByText(/MCP Execution Details/i)).toHaveCount(2, { timeout: 60_000 })
    const recoveredMsg = page.getByText(/Gross expenses|gross expenses/i).last()
    await expect(recoveredMsg).toBeVisible({ timeout: 20_000 })
    await expect(page.getByText(/₹450\.50/).last()).toBeVisible({ timeout: 20_000 })
    await recoveredMsg.scrollIntoViewIfNeeded()
    await waitLoaded(page)
    await page.waitForTimeout(400)
    await page.screenshot({ path: path.join(OUT_DIR, '11_service_recovered.png'), fullPage: true })

    // 12. Mobile responsive AI assistant (390x844)
    await page.setViewportSize({ width: 390, height: 844 })
    await recoveredMsg.scrollIntoViewIfNeeded()
    await waitLoaded(page)
    await page.waitForTimeout(400)
    const assistantOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(assistantOverflow).toBeLessThanOrEqual(2)
    await page.screenshot({ path: path.join(OUT_DIR, '13_mobile_assistant.png'), fullPage: true })

    // 13. Mobile responsive dashboard (390x844) populated with ₹450.50
    await page.goto(BASE_URL, { waitUntil: 'networkidle' })
    await expect(page.getByText(/₹450\.50/).first()).toBeVisible({ timeout: 20_000 })
    await waitLoaded(page)
    const dashOverflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
    expect(dashOverflow).toBeLessThanOrEqual(2)
    await page.screenshot({ path: path.join(OUT_DIR, '12_mobile_dashboard.png'), fullPage: true })

    expect(consoleErrors, `Console errors: ${consoleErrors.join('; ')}`).toEqual([])
    expect(pageErrors, `Page errors: ${pageErrors.join('; ')}`).toEqual([])
    expect(failed5xx, `5xx responses: ${failed5xx.join('; ')}`).toEqual([])
  })
})
