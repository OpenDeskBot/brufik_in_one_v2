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
    const reader=page.getByRole('article',{name:'记忆详情'});
    await page.getByRole('button',{name:/分页人物/}).click();
    const fact=reader.locator('li').filter({hasText:'分页资料54'}).first();
    await fact.waitFor();
    await fact.getByText('查看原话').click();
    await fact.locator('blockquote').filter({hasText:'管理者'}).waitFor();
    await fact.getByRole('button',{name:'纠正'}).click();
    await fact.locator('textarea').fill('分页资料54已纠正');
    await fact.getByRole('button',{name:'保存'}).click();
    await reader.getByText('分页资料54已纠正',{exact:false}).first().waitFor();
    await page.getByRole('button',{name:'每日记录',exact:true}).click();
    await reader.locator('li').filter({hasText:'分页资料54已纠正'}).first().waitFor();
    assert.equal(await reader.locator('pre').count(),0);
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
