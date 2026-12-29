import { test, expect } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const UI_URL = process.env.FINPILOT_UI_URL || 'http://127.0.0.1:5173'
const OUT_DIR = path.resolve(process.cwd(), '..', 'docs', 'verification', 'level3b1_evidence')

test.describe('Level 3B Local Operations Dashboard Verification', () => {
  test.beforeAll(() => {
    fs.mkdirSync(OUT_DIR, { recursive: true })
  })

  test('renders live ops dashboard, dark mode, degraded dependency state, and mobile layout without customer data', async ({ page }) => {
    await page.setViewportSize({ width: 1366, height: 840 })
    await page.goto(`${UI_URL}/ops`, { waitUntil: 'networkidle' })

    await expect(page.getByRole('heading', { name: 'FinPilot Local Operations' })).toBeVisible()
    await expect(page.getByText('PostgreSQL')).toBeVisible()
    await expect(page.getByText('Local Ollama')).toBeVisible()
    await expect(page.getByText('OCR Worker')).toBeVisible()
    await expect(page.getByText('MCP Servers & Active Transports')).toBeVisible()
    await expect(page.getByText('Recent Sanitized Operational Events')).toBeVisible()
    // Must NOT expose customer auth forms or customer sidebar navigation
    await expect(page.getByRole('button', { name: 'Sign In' })).toHaveCount(0)
    await expect(page.getByText(/Pooled P95 est\./i)).toBeVisible()
    await expect(page.getByText(/Showing all \d+ observed tool/i)).toBeVisible()

    // Save matching API snapshots from the exact same measurement state as screenshots
    const [statusSnap, metricsSnap] = await Promise.all([
      page.request.get(`${UI_URL}/api/ops/status`).then((r) => r.json()),
      page.request.get(`${UI_URL}/api/ops/metrics`).then((r) => r.json()),
    ])
    fs.writeFileSync(
      path.join(OUT_DIR, 'ops_status_matching_light.json'),
      JSON.stringify(statusSnap, null, 2),
      'utf-8'
    )
    fs.writeFileSync(
      path.join(OUT_DIR, 'ops_metrics_matching_light.json'),
      JSON.stringify(metricsSnap, null, 2),
      'utf-8'
    )

    await page.screenshot({ path: path.join(OUT_DIR, '01_ops_dashboard_light.png'), fullPage: true })

    // Dark theme capture
    await page.getByRole('button', { name: 'Toggle theme' }).click()
    await page.waitForTimeout(200)
    await page.screenshot({ path: path.join(OUT_DIR, '02_ops_dashboard_dark.png'), fullPage: true })
    await page.getByRole('button', { name: 'Toggle theme' }).click()

    // Controlled degraded dependency state evidence (UI reflects backend degraded status accurately)
    await page.route('**/api/ops/status', async (route) => {
      const resp = await route.fetch()
      const data = await resp.json()
      data.status = 'degraded'
      data.dependencies.ollama = {
        available: false,
        model: data.dependencies.ollama?.model || 'llama3.2:3b',
        error_class: 'ConnectError',
      }
      data.dependencies.mcp.analytics = {
        ...(data.dependencies.mcp.analytics || { transport: 'stdio' }),
        available: false,
        last_error_class: 'TimeoutError',
      }
      await route.fulfill({ json: data })
    })
    await page.getByRole('button', { name: 'Refresh' }).click()
    await expect(page.getByText('degraded', { exact: true })).toBeVisible()
    await expect(page.getByText('Degraded', { exact: true })).toBeVisible()
    await expect(page.getByText('Last error: TimeoutError')).toBeVisible()
    await page.screenshot({ path: path.join(OUT_DIR, '03_ops_dashboard_degraded.png'), fullPage: true })

    await page.unroute('**/api/ops/status')

    // Mobile responsive check (zero horizontal overflow)
    await page.setViewportSize({ width: 390, height: 844 })
    await page.getByRole('button', { name: 'Refresh' }).click()
    await page.waitForTimeout(250)
    const overflow = await page.evaluate(
      () => document.documentElement.scrollWidth > document.documentElement.clientWidth
    )
    expect(overflow).toBe(false)
    await page.screenshot({ path: path.join(OUT_DIR, '04_ops_dashboard_mobile.png'), fullPage: true })
  })
})
