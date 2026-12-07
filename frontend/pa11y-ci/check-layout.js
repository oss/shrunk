const assert = require('node:assert/strict');
const puppeteer = require('puppeteer');

async function checkLayout() {
  assert.ok(
    process.env.PA11Y_URL,
    'Set PA11Y_URL to the disposable test frontend',
  );
  const browser = await puppeteer.launch({
    headless: true,
    args: [
      '--no-sandbox',
      '--force-prefers-reduced-motion',
      process.env.PA11Y_THEME === 'dark'
        ? '--force-dark-mode'
        : '--force-light-mode',
    ],
  });
  let page;
  try {
    page = await browser.newPage();
    await page.setViewport({ width: 390, height: 844 });
    const origin = `http://${process.env.PA11Y_URL}`;
    await page.goto(`${origin}/app/login`);
    const title = await page.evaluate(async () => {
      async function post(path, body) {
        const response = await fetch(`/api/core/${path}`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: body ? JSON.stringify(body) : undefined,
        });
        if (!response.ok) throw new Error(`${path}: ${response.status}`);
        return response.json();
      }
      await post('devlogins/admin');
      const organization = await post('org', {
        name: `LayoutOrganization${'LongName'.repeat(15)}${Date.now()}`,
      });
      const title = `LayoutTitle${'LongTitle'.repeat(14)}`;
      await post('link', {
        org_id: organization.id,
        title,
        long_url: `https://example.com/${'long-path-'.repeat(60)}`,
      });
      return title;
    });
    await page.goto(`${origin}/app/dash`);
    await page.waitForSelector('button[aria-label="Open dashboard filters"]', {
      visible: true,
    });
    await page.click('button[aria-label="Open dashboard filters"]');
    const allLinks =
      '[role="dialog"] [role="checkbox"][aria-label="All Links"]';
    await page.waitForFunction(
      (selector) => {
        const box = document.querySelector(selector)?.getBoundingClientRect();
        return box && box.width > 0 && box.left >= 0 && box.right <= innerWidth;
      },
      {},
      allLinks,
    );
    await page.click(allLinks);
    await page.keyboard.press('Escape');
    await page.waitForSelector('[role="dialog"]', { hidden: true });
    await page.waitForFunction(
      (title) =>
        Array.from(document.querySelectorAll('a[aria-label]')).some(
          (link) => link.getAttribute('aria-label') === `Edit ${title}`,
        ),
      {},
      title,
    );
    await page.evaluate(() => document.fonts.ready);
    for (const width of [390, 768, 1440]) {
      await page.setViewport({ width, height: 844 });
      const layout = await page.evaluate(() => {
        const clipped = [];
        for (const edit of document.querySelectorAll(
          'a[aria-label^="Edit "]',
        )) {
          let card = edit.parentElement;
          while (card && !card.querySelector('dl')) card = card.parentElement;
          if (!card) throw new Error('Link card metadata is missing');
          const bounds = card.getBoundingClientRect();
          for (const control of card.querySelectorAll(
            'button, button svg, a[aria-label], a[aria-label] svg, dd a',
          )) {
            const box = control.getBoundingClientRect();
            if (
              box.width > 0 &&
              (box.left < bounds.left - 1 || box.right > bounds.right + 1)
            ) {
              clipped.push(
                (
                  control.getAttribute('aria-label') ||
                  control.textContent ||
                  control.tagName
                ).slice(0, 100),
              );
            }
          }
        }
        return {
          viewport: innerWidth,
          document: document.documentElement.scrollWidth,
          clipped,
        };
      });
      assert.ok(layout.document <= layout.viewport, JSON.stringify(layout));
      assert.deepEqual(layout.clipped, [], JSON.stringify(layout));
      console.log(
        `Layout ${width}px: no page overflow or clipped card controls`,
      );
    }
  } catch (error) {
    if (page)
      await page.screenshot({
        path: `workspace/layout-${process.env.PA11Y_THEME}-failure.png`,
        fullPage: true,
      });
    throw error;
  } finally {
    await browser.close();
  }
}

checkLayout().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
