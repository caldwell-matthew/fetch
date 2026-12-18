import { test } from '@playwright/test';
import { assertElementPresent } from '../support/steps';

test('the site under test loads', async ({ page }) => {
  await page.goto('');
  await assertElementPresent(page, '//body');
});
