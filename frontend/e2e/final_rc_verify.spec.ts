import { expect, test } from '@playwright/test'
import fs from 'node:fs'
import path from 'node:path'

const OUT_DIR = path.resolve(process.cwd(), '..', 'docs', 'verification', 'final_evidence')

test('Final RC visibility, mobile report cards, empty comparisons, and focused evidence', async ({ page }) => {
  fs.mkdirSync(OUT_DIR, { recursive: true })
  const consoleErrors: string[] = []
  const failed5xx: string[] = []
  let allowOneValidation400 = false

  page.on('console', (msg) => {
    if (msg.type() === 'error') {
      const t = msg.text()
      if (allowOneValidation400 && t.includes('400 (Bad Request)')) {
        allowOneValidation400 = false
        return
      }
      consoleErrors.push(t)
    }
  })
  page.on('response', (res) => {
    if (res.status() >= 500) failed5xx.push(`${res.status()} ${res.url()}`)
  })

  async function settled() {
    await expect(page.locator('.animate-pulse')).toHaveCount(0, { timeout: 20000 })
    await page.mouse.move(0, 0)
    await page.evaluate(() => {
      if (document.activeElement instanceof HTMLElement) document.activeElement.blur()
    })
    await page.waitForTimeout(250)
  }

  // 08 Login & 09 Registration
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'FinPilot AI' })).toBeVisible()
  await expect(page.getByText(/Argon2id|deterministic analytics|paid APIs/i)).toHaveCount(0)
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '08_login.png'), fullPage: true })

  await page.getByRole('button', { name: 'Create Account' }).click()
  await expect(page.getByLabel('Full Name')).toBeVisible()
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '09_registration.png'), fullPage: true })

  // Sign in using local gitignored demo_credentials.json
  await page.getByRole('button', { name: 'Sign In' }).first().click()
  const creds = JSON.parse(fs.readFileSync(path.resolve(process.cwd(), '..', 'demo_credentials.json'), 'utf-8'))
  const aarav = creds['aarav.sharma@finpilot.demo']
  await page.getByLabel('Email Address').fill(aarav.email)
  await page.getByLabel('Password', { exact: true }).fill(aarav.password)
  await page.locator('form button[type="submit"]').click()

  // 01 Desktop Dashboard & untruncated Monthly Net Expenses subtitle check
  await expect(page.getByRole('heading', { name: 'Financial Overview', level: 2 })).toBeVisible({ timeout: 20000 })
  await page.locator('#global-month-picker').fill('2026-12')
  await settled()

  const subtitleClipped = await page.evaluate(() => {
    const cards = Array.from(document.querySelectorAll('p'))
    return cards
      .filter((p) => (p.textContent || '').includes('Net spend'))
      .some((p) => p.scrollWidth > p.clientWidth + 1 || getComputedStyle(p).textOverflow === 'ellipsis')
  })
  expect(subtitleClipped, 'Monthly Net Expenses subtitle must not be truncated with ellipsis').toBe(false)
  await page.screenshot({ path: path.join(OUT_DIR, '01_desktop_dashboard.png'), fullPage: true })

  // 02 Dark Dashboard
  await page.getByRole('button', { name: /Switch to dark theme/i }).click()
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '02_dark_dashboard.png'), fullPage: true })
  await page.getByRole('button', { name: /Switch to light theme/i }).click()
  await settled()

  // 03 Mobile Dashboard
  await page.setViewportSize({ width: 390, height: 844 })
  await page.locator('#mobile-month-picker').fill('2026-12')
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '03_mobile_dashboard.png'), fullPage: true })

  // 04 Mobile Reports (390px) & 05 Mobile Reports (320px) + bounding-box visibility checks across ALL 8 widths!
  await page.getByRole('button', { name: 'Open navigation' }).click()
  await page.getByRole('dialog', { name: 'Navigation menu' }).getByRole('button', { name: 'Reports' }).click()
  await expect(page.getByRole('heading', { name: 'Monthly Financial Reports', level: 2 })).toBeVisible()
  await settled()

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
    await page.waitForTimeout(120)
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > window.innerWidth + 1)
    expect(overflow, `Horizontal overflow on Reports at ${w}x${h}`).toBe(false)

    if (w < 640) {
      // Actual element bounding-box check inside mobile transaction preview card!
      const card = page.getByTestId('mobile-report-tx-card').first()
      await expect(card).toBeVisible()
      const cardBox = await card.boundingBox()
      expect(cardBox).not.toBeNull()
      expect(cardBox!.x + cardBox!.width).toBeLessThanOrEqual(w + 1)
      const txt = (await card.innerText()).trim()
      expect(txt).toMatch(/₹[0-9,]+\.[0-9]{2}/)
      expect(txt).toMatch(/Dec 2026/)
      expect(txt).toMatch(/expense|income|refund/i)
    }
    if (w === 390) {
      await settled()
      await page.screenshot({ path: path.join(OUT_DIR, '04_mobile_reports_390.png'), fullPage: true })
    }
    if (w === 320) {
      await settled()
      await page.screenshot({ path: path.join(OUT_DIR, '05_mobile_reports_320.png'), fullPage: true })
    }
  }

  // 06 Empty-period report (must show No comparison available, NEVER 0.00% vs!)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.locator('#global-month-picker').fill('2025-01')
  await settled()
  await expect(page.getByText('No comparison available').first()).toBeVisible()
  await expect(page.getByText(/0\.00% vs/i)).toHaveCount(0)
  await page.screenshot({ path: path.join(OUT_DIR, '06_empty_period_report.png'), fullPage: true })

  // 07 Corrected friendly validation error (no amount_inr leak!)
  await page.getByRole('button', { name: 'Transactions', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Transactions', level: 2 })).toBeVisible()
  await page.getByRole('button', { name: 'Add Transaction' }).click()
  await page.getByLabel('Amount (INR)').fill('-50')
  allowOneValidation400 = true
  await page.getByRole('button', { name: 'Create Approval Request' }).click()
  const alertEl = page.getByRole('alert')
  await expect(alertEl).toBeVisible({ timeout: 10000 })
  await expect(alertEl).toContainText('Enter a valid positive amount.')
  await expect(alertEl).not.toContainText('amount_inr')
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '07_validation_error.png'), fullPage: true })
  allowOneValidation400 = false
  await page.getByRole('button', { name: 'Cancel' }).first().click()

  // 10 AI Assistant combined question response
  await page.getByRole('button', { name: 'AI Assistant' }).click()
  await expect(page.getByRole('heading', { name: 'AI Finance Assistant', level: 2 })).toBeVisible()
  await page.getByPlaceholder(/Ask about your finances/i).fill('How much did I spend in December 2026, and which category has the highest spending?')
  await page.getByRole('button', { name: 'Send' }).click()
  await expect(page.getByText(/MCP Execution Details/i).first()).toBeVisible({ timeout: 60000 })
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '10_assistant_combined.png'), fullPage: true })

  // 11 Receipt review (discard afterwards -> zero writes)
  await page.getByRole('button', { name: 'Receipts', exact: true }).click()
  await expect(page.getByRole('heading', { name: /Receipts & Bills/i, level: 2 })).toBeVisible()
  const rxFile = path.resolve(process.cwd(), '..', 'tests', 'evaluation', 'receipts', 'files', 'rx_01_swiggy_food.png')
  await page.locator('input[type="file"]').setInputFiles(rxFile)
  await expect(page.getByText(/Review Extracted Draft/i)).toBeVisible({ timeout: 30000 })
  await settled()
  await page.screenshot({ path: path.join(OUT_DIR, '11_receipt_review.png'), fullPage: true })
  await page.getByRole('button', { name: /Discard Draft/i }).click()

  expect(consoleErrors, `Console errors: ${consoleErrors.join('; ')}`).toEqual([])
  expect(failed5xx, `5xx errors: ${failed5xx.join('; ')}`).toEqual([])
})
