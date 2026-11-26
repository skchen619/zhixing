import { readFileSync } from 'node:fs'

import { expect, test, type Page } from '@playwright/test'

const fixturePdf = readFileSync(new URL('./fixtures/report.pdf', import.meta.url))
const demoPassword = process.env.E2E_DEMO_PASSWORD ?? 'zhixing-demo-2026'

async function login(page: Page, email = 'manager@example.com') {
  await page.goto('/login')
  await page.locator('input[type="email"]').fill(email)
  await page.locator('input[type="password"]').fill(demoPassword)
  await page.getByRole('button', { name: '登录', exact: true }).click()
  await expect(page).toHaveURL('/')
}

test('unauthenticated visit redirects to login', async ({ page }) => {
  await page.goto('/')
  await expect(page).toHaveURL(/\/login/)
  await expect(page.locator('input[type="email"]')).toBeVisible()
})

test('dashboard renders brand and all nav items', async ({ page }) => {
  await login(page)
  await page.goto('/')

  await expect(page.locator('.brand-text strong')).toHaveText('智行')
  await expect(page.locator('.shell-menu .el-menu-item')).toHaveCount(5)
  await expect(page.locator('.shell-title')).toHaveText('工作台')
})

test('core routes render without a page-level error', async ({ page }) => {
  await login(page)
  const routes = [
    { path: '/reports', heading: '体检报告' },
    { path: '/search', heading: '检索调试台' },
    { path: '/plans', heading: '干预方案' },
    { path: '/guidelines', heading: '指南库' },
  ]
  for (const route of routes) {
    await page.goto(route.path)
    await expect(page.getByRole('heading', { name: route.heading, exact: true })).toBeVisible()
    await expect(page.locator('.alert.danger')).toHaveCount(0)
  }
})

test('upload report, open detail and render the original PDF', async ({ page }) => {
  await login(page)
  const upload = await page.request.post('/api/v1/intake/reports', {
    multipart: {
      file: {
        name: 'e2e-report.pdf',
        mimeType: 'application/pdf',
        buffer: fixturePdf,
      },
    },
  })
  expect(upload.ok()).toBeTruthy()
  const reportId = (await upload.json()).report_id as string
  expect(reportId).toBeTruthy()

  await page.goto(`/reports/${reportId}`)
  await expect(page.locator('.review-pane')).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.metric-table tbody tr').first()).toBeVisible()
  await page.getByRole('button', { name: '查看原件', exact: true }).click()
  const canvas = page.locator('.pdf-stage canvas')
  await expect(canvas).toBeVisible({ timeout: 20_000 })
  await expect(page.locator('.pdf-error')).toHaveCount(0)
  await expect.poll(() => canvas.evaluate((el: HTMLCanvasElement) => el.width)).toBeGreaterThan(0)
})

test('login as reviewer updates the role badge', async ({ page }) => {
  await login(page, 'reviewer@example.com')
  await expect(page.locator('.role-badge')).toHaveText('审核')
})
