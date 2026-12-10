/* Against an isolated seeded app only. Never point this at a real device. */
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const assert = require('node:assert/strict');

(async () => {
  const base = process.env.DESKBOT_BROWSER_URL;
  assert(base && new URL(base).hostname === '127.0.0.1', 'Use a disposable local application');
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH || undefined});
  const page = await browser.newPage({viewport:{width:1280,height:1000}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(base+'/login');
    await page.locator('#email').fill('browser-memory@example.com');
    await page.locator('#password').fill('browser-password-123');
    await page.locator('button[type=submit]').click();
    await page.waitForURL('**/home');
    await page.evaluate(() => DeskbotUI.switchDevice('memory-browser-device'));
    await page.goto(base+'/my/memories');
    const reader=page.getByRole('article',{name:'记忆原文'});
    const person=page.getByRole('button',{name:/分页人物/});
    await person.click();
    await reader.locator('pre').filter({hasText:'分页资料54'}).waitFor();
    const people=(await (await page.request.get(base+'/app/api/memory/documents/people')).json()).items;
    const expected=await (await page.request.get(base+'/app/api/memory/documents/people?key='+people[0].id)).json();
    assert.equal(await reader.locator('pre').textContent(),expected.text);
    await page.getByRole('button',{name:'每日记录',exact:true}).click();
    const days=(await (await page.request.get(base+'/app/api/memory/documents/daily')).json()).items;
    await page.getByRole('button',{name:days[0].label}).click();
    await reader.locator('pre').filter({hasText:'分页资料'}).waitFor();
    const day=await (await page.request.get(base+'/app/api/memory/documents/daily?key='+days[0].id)).json();
    assert.equal(await reader.locator('pre').textContent(),day.text);
    assert.equal(await page.locator('#memoryApp input,#memoryApp textarea,#memoryApp [contenteditable]').count(),0);
    await page.screenshot({path:'/tmp/deskbot-file-memory-desktop.png',fullPage:true});
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth+2));
    await page.screenshot({path:'/tmp/deskbot-file-memory-mobile.png',fullPage:true});
    assert.deepEqual(errors,[]);
    console.log('PASS desktop/mobile layout and zero page script errors');
  } catch(error) {
    console.log((await page.locator('body').innerText()).slice(-2500));
    throw error;
  } finally { await browser.close(); }
})().catch(error=>{console.error(error);process.exit(1);});
