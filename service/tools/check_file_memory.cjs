/* Against an isolated seeded app only. Never point this at a real device. */
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const assert = require('node:assert/strict');

(async () => {
  const base = process.env.DESKBOT_BROWSER_URL;
  assert(base && new URL(base).hostname === '127.0.0.1', 'Use a disposable local application');
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH || undefined});
  const page = await browser.newPage({viewport:{width:1280,height:1000}});
  const errors = [];
  page.setDefaultTimeout(8000);
  page.on("dialog", dialog=>dialog.accept());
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
    await fact.getByRole('button',{name:'编辑'}).click();
    await reader.locator('textarea').fill('分页资料54已纠正');
    await reader.getByRole('button',{name:'保存'}).click();
    await reader.getByText('分页资料54已纠正',{exact:false}).first().waitFor();
    assert.equal(await page.getByRole('button',{name:'每日记录'}).count(),0);
    await page.getByRole('button',{name:'公共记忆',exact:true}).click();
    await reader.getByRole('button',{name:/新增记忆/}).click();
    await reader.locator('textarea').fill('客厅有一只猫');
    await reader.getByRole('button',{name:'保存'}).click();
    await reader.locator('li').filter({hasText:'客厅有一只猫'}).waitFor();
    await reader.getByRole('button',{name:'删除'}).click();
    await reader.getByText('暂无可显示的记忆。').waitFor();
    await page.getByRole('button',{name:'人物记忆',exact:true}).click();
    await fact.waitFor();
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
