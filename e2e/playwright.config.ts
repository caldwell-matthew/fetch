import { defineConfig } from '@playwright/test';
import * as dotenv from 'dotenv';
import * as path from 'path';

// CI variables, else e2e/.env, else the repo-root .env (git-ignored): the first to hold a name wins.
dotenv.config({ path: path.join(__dirname, '.env') });
dotenv.config({ path: path.join(__dirname, '..', '.env') });

export const BASE_URL = process.env.BASE_URL;
if (!BASE_URL) throw new Error('BASE_URL is not set — add the site under test to .env');

/** Datadog's devices, kept identical so a converted test sees the same layout it was written for. */
export const DEVICES = {
  tablet: { width: 768, height: 1020 },
  mobile_small: { width: 320, height: 550 },
};

/**
 * Datadog RUM stays out of every test browser, so a test is never recorded, or billed, as a real user. The names
 * never resolve: a RUM script loaded from Datadog's CDN does not load. (An SDK bundled into the app still runs, but
 * cannot send.) These are the US1 site's hosts; add your own site's intake host if it differs.
 */
export const RUM_HOSTS = ['datadoghq-browser-agent.com', 'browser-intake-datadoghq.com'];
const NO_RUM = `--host-resolver-rules=${RUM_HOSTS.flatMap((h) => [`MAP ${h} ~NOTFOUND`, `MAP *.${h} ~NOTFOUND`]).join(', ')}`;

export default defineConfig({
  testDir: '.',
  testMatch: '**/*.spec.ts',
  // Tests usually share records on the site under test, so they never run side by side.
  workers: 1,
  fullyParallel: false,
  retries: 0,
  // Datadog's default step timeout is 60s; assertions inherit it.
  expect: { timeout: 60_000 },
  timeout: 20 * 60_000,
  reporter: [['list'], ['html', { open: 'never' }], ['junit', { outputFile: 'results/junit.xml' }],
    ['json', { outputFile: 'results/results.json' }]],
  outputDir: 'results/artifacts',
  use: {
    baseURL: BASE_URL,
    viewport: DEVICES.tablet,
    screenshot: 'only-on-failure',
    trace: 'retain-on-failure',
    video: 'off',
    actionTimeout: 60_000,
    navigationTimeout: 60_000,
    launchOptions: { args: [NO_RUM] },
  },
});
