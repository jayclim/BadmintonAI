// Optional integration check. Serve web/out via scripts/serve_web.py.
// PLAYWRIGHT_MODULE=/path/to/playwright-core node web/tests/recovery-navigation.cjs
const assert = require('node:assert/strict');
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const benchmark = require('../public/data/benchmark.json');

const base = new URL(process.env.BASE_URL || 'http://127.0.0.1:8080');
const india = 'india_open_2022_final';
const lab = `/m/${india}/ai/lab/`;

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1440, height: 960 } });
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.route('**/*', route => new URL(route.request().url()).origin === base.origin
      ? route.continue() : route.abort());
    const goto = path => page.goto(new URL(path, base).href);
    const filter = page.getByRole('combobox', { name: 'Filter by match' });
    const homeLink = page.getByRole('link', { name: /Explore shot recovery/i }).first();

    // Match URL values after decoding. Both Next Link and URLSearchParams can emit these links.
    async function recoveryLink(match, shot) {
      const href = await page.waitForFunction(({ match, shot }) => {
        for (const link of document.querySelectorAll('a[href]')) {
          const url = new URL(link.href);
          if (url.pathname === '/validation/' && url.searchParams.get('match') === match
            && url.searchParams.get('shot') === shot) return link.getAttribute('href');
        }
        return null;
      }, { match, shot });
      return page.locator(`a[href=${JSON.stringify(await href.jsonValue())}]`).first();
    }

    async function checkExplorer(match, shot) {
      const total = match === india ? '743 of 1,071 correct' : '2,803 of 3,907 correct';
      await page.getByText(total, { exact: true }).waitFor();
      await page.getByRole('button', { name: new RegExp('^' + shot + ',', 'i'), pressed: true }).waitFor();
      assert.equal(await filter.inputValue(), match || '');
    }

    await goto('/');
    await homeLink.click();
    await page.waitForURL(url => url.pathname === '/validation/' && !url.search);
    await checkExplorer(null, 'push');
    await page.goBack();
    await homeLink.waitFor();
    await (await recoveryLink(null, 'short serve')).click();
    await checkExplorer(null, 'short serve');
    await filter.selectOption(india);
    await page.waitForURL(url => url.searchParams.get('match') === india
      && url.searchParams.get('shot') === 'short serve');
    await checkExplorer(india, 'short serve');
    await page.goBack();
    await checkExplorer(null, 'short serve');
    assert.equal(new URL(page.url()).searchParams.get('match'), null);
    console.log('PASS home links and match filter history preserve the chosen shot');

    await goto(lab);
    await (await recoveryLink(india, null)).click();
    await checkExplorer(india, 'push');
    await page.goBack();
    await page.waitForURL(url => url.pathname === lab);
    await (await recoveryLink(india, 'push')).click();
    await page.waitForURL(url => url.searchParams.get('match') === india && url.searchParams.get('shot') === 'push');
    await checkExplorer(india, 'push');
    await goto('/validation/?shot=short%20serve&match=does-not-exist');
    await checkExplorer(null, 'short serve');
    await goto(`/validation/?shot=does-not-exist&match=${india}`);
    await checkExplorer(india, 'push');
    console.log('PASS Validation summary and shot links, unknown match and unknown shot');

    for (const theme of ['night', 'shiro']) {
      await goto('/');
      await homeLink.waitFor();
      if (await page.locator('html').getAttribute('data-theme') !== theme) {
        await page.getByRole('button', { name: /SHIRO/i }).click();
        await page.locator(`html[data-theme="${theme}"]`).waitFor();
      }
      for (const width of [1440, 390]) {
        await page.setViewportSize({ width, height: 920 });
        for (const path of ['/', lab, '/validation/']) {
          await goto(path);
          if (path === '/') await homeLink.waitFor();
          else if (path === lab) await (await recoveryLink(india, 'push')).waitFor();
          else await checkExplorer(null, 'push');
          await page.evaluate(() => document.fonts.ready);
          const layout = await page.evaluate(() => ({
            theme: document.documentElement.dataset.theme,
            overflow: document.documentElement.scrollWidth - innerWidth,
          }));
          assert.equal(layout.theme, theme);
          assert.ok(layout.overflow <= 1, `${path} ${theme} ${width}px overflowed by ${layout.overflow}px`);
        }
      }
    }
    console.log('PASS 12 desktop and phone layouts in night and shiro with no page errors');
    for (const match of benchmark.matches) {
      await goto('/validation/');
      await checkExplorer(null, 'push');
      assert.equal(await filter.locator('option[value="' + match.id + '"]').count(), 0);
      const url = '/m/' + match.id + '/ai/lab/';
      await page.locator('a[href="' + url + '"]').click();
      await page.waitForURL(u => u.pathname === url);
      await page.getByRole('heading', { name: 'Shot recovery on a new match' }).waitFor();
      await page.getByText(match.correct + ' of ' + match.labels, { exact: true }).waitFor();
      await page.locator('summary', { hasText: 'Shot recovery by type' }).click();
      const firstShot = match.shots[0];
      await page.getByText(firstShot.correct + '/' + firstShot.labeled, { exact: true }).first().waitFor();
      assert.equal(match.shots.reduce((n, s) => n + s.labeled, match.unknown), match.labels);
      assert.equal(match.shots.reduce((n, s) => n + s.correct, 0), match.correct);
      assert.equal(match.correct + match.missed + match.wrongType + match.unknownMatched, match.labels);
      assert.equal(await page.getByRole('link', { name: 'GROUND TRUTH' }).count(), 0);
      assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
      await goto('/m/' + match.id + '/ai/film/');
      await page.locator('[data-playback="video"]').waitFor();
      console.log('PASS separate benchmark, AI-only navigation and film for', match.id);
    }
    await page.setViewportSize({ width: 320, height: 760 });
    await goto(lab);
    const nav = page.getByRole('navigation', { name: 'Match navigation' });
    const views = nav.getByRole('button', { name: /Validation/ });
    await nav.getByRole('link', { name: 'GROUND TRUTH' }).waitFor();
    assert.ok(await nav.evaluate(n => n.scrollWidth <= n.clientWidth));
    await views.press('Enter');
    const points = nav.getByRole('link', { name: 'Points' });
    await points.focus();
    await page.keyboard.press('Escape');
    assert.equal(await views.getAttribute('aria-expanded'), 'false');
    assert.ok(await views.evaluate(el => document.activeElement === el));
    await views.click();
    await points.click();
    await page.waitForURL('**/ai/points/');
    await nav.getByRole('link', { name: 'GROUND TRUTH' }).click();
    await page.waitForURL('**/labels/points/');
    console.log('PASS narrow phone navigation, Escape focus and source switch');

    await page.emulateMedia({ reducedMotion: 'reduce' });
    await goto('/');
    const play = page.getByRole('button', { name: 'Play demo' });
    await page.waitForFunction(() => document.querySelector('video')?.readyState >= 1);
    assert.ok(await page.locator('video').evaluate(video => video.paused));
    await play.click();
    await page.getByRole('button', { name: 'Pause demo' }).click();
    await play.waitFor();
    assert.ok(await page.locator('video').evaluate(video => video.paused));
    console.log('PASS reduced motion and manual demo playback');
    assert.deepEqual(errors, []);
  } finally {
    await browser.close();
  }
})().catch(error => { console.error(error); process.exitCode = 1; });
