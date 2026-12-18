/** The helpers' own rules, on a page made here: nothing touches the site under test. */
import { expect, test } from '@playwright/test';
import { assertElementContent, one, typeText } from '../support/steps';

test('one() waits for the visible match among hidden copies', async ({ page }) => {
  await page.setContent(`<button hidden>Go</button><button id="b" hidden>Go</button>
    <script>setTimeout(() => { b.hidden = false; }, 1000);</script>`);
  await expect(await one(page, '//button', 10_000)).toHaveId('b');
  await page.setContent('<button>Go</button><button>Go</button>');
  await expect(one(page, '//button', 600)).rejects.toThrow('Multiple elements found');
});

for (const type of ['text', 'email', 'password']) {
  test(`typeText replaces the selection, and a retry leaves no leftovers (${type})`, async ({ page }) => {
    await page.setContent(`<input type="${type}" value="old"><script>
      let wiped = false;
      document.querySelector('input').addEventListener('input', (e) => {
        if (!wiped && e.target.value.endsWith('ab')) { wiped = true; e.target.value = ''; }
      });</script>`);
    await page.locator('input').selectText();
    await typeText(page, '//input', 'abcd', 5_000);
    await expect(page.locator('input')).toHaveValue('abcd');
    await typeText(page, '//input', 'ef', 5_000); // no selection: it appends
    await expect(page.locator('input')).toHaveValue('abcdef');
  });
}

test('assertElementContent reads a field\'s value and any other element\'s text', async ({ page }) => {
  await page.setContent('<input value="hello"><p>two\n  words</p>');
  await assertElementContent(page, '//input', 'hello', 600);
  await assertElementContent(page, '//p', 'two words', 600);
  await expect(assertElementContent(page, '//p', 'three', 600)).rejects.toThrow('does not contain');
});
