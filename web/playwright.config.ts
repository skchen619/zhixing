import { defineConfig, devices } from '@playwright/test'

const port = process.env.E2E_PORT ?? '8100'
const baseURL = process.env.E2E_BASE_URL ?? `http://127.0.0.1:${port}`
const python = process.env.E2E_PYTHON ?? 'python'
// 本机若已有 Chrome，可用 PLAYWRIGHT_CHANNEL=chrome 跳过浏览器下载；CI 仍用 Playwright chromium。
const channel = process.env.PLAYWRIGHT_CHANNEL as 'chrome' | 'msedge' | undefined

export default defineConfig({
  testDir: './e2e',
  timeout: 30_000,
  expect: { timeout: 10_000 },
  fullyParallel: false,
  workers: 1,
  reporter: process.env.CI ? 'dot' : 'list',
  use: {
    baseURL,
    trace: 'retain-on-failure',
    screenshot: 'only-on-failure',
    ...devices['Desktop Chrome'],
    ...(channel ? { channel } : {}),
  },
  webServer: process.env.E2E_BASE_URL
    ? undefined
    : {
        command: `"${python}" ../scripts/e2e_server.py`,
        url: `${baseURL}/health`,
        reuseExistingServer: false,
        timeout: 120_000,
        stdout: 'pipe',
        stderr: 'pipe',
      },
})
