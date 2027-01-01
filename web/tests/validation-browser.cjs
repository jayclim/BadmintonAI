// Optional browser integration test, served via scripts/serve_web.py.
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const assert = require('node:assert/strict');
const path = require('node:path');
const os = require('node:os');

(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.CHROME_BIN || '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    headless: true,
  });
  try {
    const page = await browser.newPage({ viewport: { width: 1360, height: 920 } });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    const base = process.env.BASE_URL || 'http://127.0.0.1:8080';
    await page.route('**/*', r => r.request().url().startsWith(base) ? r.continue() : r.abort());
    await page.goto(base + '/validation/');
    const waitForContact = () => page.waitForFunction(() => {
      const v = document.querySelector('video');
      return v && !v.seeking && v.readyState >= 2 && Math.abs(v.currentTime - Number(v.dataset.contactTime)) < 0.02;
    });
    await waitForContact();
    const button = name => page.getByRole('button', { name });
    const select = name => page.getByRole('combobox', { name });
    const snapshot = async name => {
      const width = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
      assert.ok(width <= 1, name + ' horizontal overflow ' + width);
      await page.screenshot({ path: path.join(os.tmpdir(), 'courtside-' + name + '.png'), fullPage: true });
    };
    assert.ok(await page.getByText('2,803 of 3,907 correct').isVisible());
    assert.equal(await button(/^Push,/).getAttribute('aria-pressed'), 'true');
    assert.equal(await select('AI prediction').inputValue(), 'lift');
    await snapshot('validation-dark');
    const first = await page.locator('video').getAttribute('src');
    const clipId = src => src.split('/')[2];
    await button('Next example').click();
    await page.waitForURL(url => url.searchParams.get('prediction') === 'lift' && url.searchParams.has('example'));
    await waitForContact();
    const second = await page.locator('video').getAttribute('src');
    assert.notEqual(second, first);
    assert.equal(new URL(page.url()).searchParams.get('example'), clipId(second));
    await page.reload();
    await waitForContact();
    assert.equal(await page.locator('video').getAttribute('src'), second);
    await button('Previous example').click();
    await page.waitForURL(url => url.searchParams.get('example') === clipId(first));
    await waitForContact();
    assert.equal(await page.locator('video').getAttribute('src'), first);
    await page.goBack();
    await page.waitForURL(url => url.searchParams.get('example') === clipId(second));
    await waitForContact();
    assert.equal(await page.locator('video').getAttribute('src'), second);
    await page.goto(base + '/validation/?shot=push&prediction=unknown&example=missing');
    await waitForContact();
    assert.equal(await select('AI prediction').inputValue(), 'lift');
    assert.equal(await page.locator('video').getAttribute('src'), first);
    await button(/Replay contact/).click();
    await page.waitForFunction(() => {
      const v = document.querySelector('video');
      return v && !v.paused && v.playbackRate === 0.65;
    });
    await page.waitForFunction(() => {
      const v = document.querySelector('video');
      return v && v.paused && !v.ended && v.playbackRate === 1;
    }, null, { timeout: 6000 });
    await select('AI prediction').selectOption('');
    await page.waitForURL(url => url.searchParams.get('prediction') === 'missed' && !url.searchParams.has('example'));
    await page.reload();
    await waitForContact();
    assert.equal(await select('AI prediction').inputValue(), '');
    assert.match(await page.locator('video').getAttribute('aria-label'), /missed contact/);
    assert.match(await page.getByRole('link', {name:'Full rally'}).getAttribute('href'), /\/labels\/film\//);
    await select('Filter by match').selectOption('india_open_2022_final');
    await page.getByText('743 of 1,071 correct').waitFor();
    assert.equal(new URL(page.url()).searchParams.has('prediction'), false);
    await button(/^Short serve,/i).press('Enter');
    await page.getByRole('button', {name: /^Short serve,/i, pressed: true}).waitFor();
    await select('AI prediction').selectOption({index: 1});
    await page.waitForURL(url => url.searchParams.has('prediction'));
    const scoped = new URL(page.url()).searchParams;
    assert.equal(scoped.get('match'), 'india_open_2022_final');
    assert.equal(scoped.get('shot'), 'short serve');
    assert.equal(scoped.get('prediction'), await select('AI prediction').inputValue() || 'missed');
    await select('Filter by match').selectOption('');
    await page.getByText('2,803 of 3,907 correct').waitFor();
    console.log('PASS shareable prediction, missed contact, match-keyed example, reload, Back and invalid filters');
    await button(/SHIRO/i).click();
    for (const width of [768, 390, 320]) {
      await page.setViewportSize({ width, height: 860 });
      await button(/^Push,/).click();
      await waitForContact();
      await page.waitForTimeout(500);
      await snapshot('validation-light-' + width);
      assert.ok(await page.getByRole('link', { name: 'Back to shot types' }).isVisible());
    }
    const target = await page.getByRole('link', {name:'Full rally'}).getAttribute('href');
    assert.match(target, /\/ai\/film\/\?r=\d+-\d+&contact=(\d+)&through=\1$/);
    await page.getByRole('link', {name:'Full rally'}).click();
    await page.waitForURL(base + target);
    await page.locator('[data-playback="video"]').waitFor();
    assert.deepEqual(errors, []);
    console.log('PASS pooled counts, match scope, keyboard filters, clip selection, slowed replay, responsive layout and rally link');
  } finally { await browser.close(); }
})().catch(e => { console.error(e); process.exitCode = 1; });
