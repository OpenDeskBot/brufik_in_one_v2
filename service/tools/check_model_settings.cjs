/* Use only the disposable database created by run_sop_browser.py. */
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const assert = require('node:assert/strict');

(async () => {
  const base = process.env.DESKBOT_BROWSER_URL;
  assert(base && new URL(base).hostname === '127.0.0.1');
  const browser = await chromium.launch({headless:true, executablePath:process.env.CHROME_PATH || undefined});
  const page = await browser.newPage({viewport:{width:1440,height:1000}});
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const headers = {'X-Deskbot-Device':'agent-browser-device'};
  try {
    await page.request.post(base+'/login', {headers:{Accept:'application/json'}, form:{email:'browser-ux@example.com',password:'browser-password-123'}});
    await page.goto(base+'/robot-settings');
    await page.waitForFunction(() => !!window.DeskbotUI);
    await page.evaluate(() => DeskbotUI.switchDevice('agent-browser-device'));
    await page.locator('#agent-provider').waitFor();
    const follow=page.getByLabel('人脸跟随',{exact:true});
    const idle=page.getByLabel('待机动作',{exact:true});
    const auto=page.getByLabel('自动回复',{exact:true});
    await follow.selectOption('follow');
    await page.getByText('人脸跟随已保存',{exact:true}).waitFor();
    for(const mode of ['follow_frontal','gaze']){
      await follow.selectOption(mode);
      await page.waitForFunction(mode=>document.querySelector('#follow-mode').value===mode,mode);
    }
    await idle.selectOption('face');
    await page.getByText('待机动作已保存',{exact:true}).waitFor();
    await page.reload();
    await page.waitForFunction(()=>document.querySelector('#idle-mode')?.disabled===false);
    assert.equal(await follow.inputValue(),'gaze');
    assert.equal(await idle.inputValue(),'face');
    await auto.uncheck();
    await page.waitForFunction(()=>document.querySelector('#follow-mode').disabled);
    assert.equal(await follow.inputValue(),'');
    await idle.selectOption('off');
    await page.getByText('待机动作已保存',{exact:true}).waitFor();
    assert.equal(await idle.inputValue(),'off');
    await idle.selectOption('full');
    await page.waitForFunction(()=>document.querySelector('#idle-mode').value==='full' && !document.querySelector('#idle-mode').disabled);
    await auto.check();
    await page.waitForFunction(()=>!document.querySelector('#follow-mode').disabled);
    for (const selector of ['#flecket-agent','#flecket-url','#realtime-key']) {
      assert.equal(await page.locator('#robotApp '+selector).count(), 0);
    }
    assert(!/ws:\/\/|Base URL/.test(await page.locator('#robotApp').innerText()));
    const provider = page.getByRole('combobox',{name:'Provider',exact:true});
    assert.deepEqual(await page.locator('#robotApp legend').allTextContents(), ['模型配置','系统设定','工具设置','主动交互']);
    assert.equal(await page.getByLabel('当前时间',{exact:true}).count(), 0);
    await page.getByLabel('人设',{exact:true}).fill('你是测试机器人。');
    await page.getByRole('button',{name:'保存系统设定'}).click();
    await page.getByText('系统设定已保存，机器人将自动重连',{exact:true}).waitFor();
    const addedTools=['定时提醒','人脸查询与登记','声纹查询与登记','动作与表情','扬声器音量控制','媒体播放与展示'];
    for(const name of addedTools){
      const toggle=page.getByRole('checkbox',{name,exact:true});
      assert(await toggle.isChecked());
      await toggle.uncheck();
    }
    await page.getByLabel('记忆',{exact:true}).uncheck();
    await page.getByLabel('米家',{exact:true}).check();
    await page.getByRole('button',{name:'保存工具设置'}).click();
    await page.getByText('工具设置已保存，机器人将自动重连',{exact:true}).waitFor();
    await page.reload();
    await page.locator('#agent-persona').waitFor();
    await page.waitForFunction(()=>document.querySelector('#agent-persona')?.value==='你是测试机器人。');
    assert(!await page.getByLabel('记忆',{exact:true}).isChecked());
    assert(await page.getByLabel('米家',{exact:true}).isChecked());
    for(const name of addedTools) assert(!await page.getByRole('checkbox',{name,exact:true}).isChecked());
    await provider.selectOption('moss-live');
    assert(await page.locator('#realtime-voice option').count() > 0);
    await provider.selectOption('flecket');
    await page.locator('#robot-agent').selectOption('agent_B');
    await page.getByLabel('API Key', {exact:true}).fill('browser-replacement-key');
    await page.getByRole('button',{name:'应用',exact:true}).click();
    await page.getByText('API Key 已保存',{exact:true}).waitFor();
    assert.equal(await page.locator('#provider-key').inputValue(), '');
    assert.equal(await page.locator('#provider-key').getAttribute('placeholder'), '••••••••');
    assert.equal(await page.locator('#robot-agent').inputValue(), 'agent_B');
    await page.locator('#realtime-voice').selectOption('v2');
    const pending = page.waitForRequest(r => r.url().endsWith('/api/robot-settings/conversation') && r.method()==='POST');
    await page.getByRole('button',{name:'保存模型配置',exact:true}).click();
    const payload = (await pending).postDataJSON();
    assert(!('url' in payload) && !('api_key' in payload));
    await page.getByText('模型选择已保存，机器人将自动重连',{exact:true}).waitFor();
    const status = await (await page.request.get(base+'/api/robot-settings',{headers})).json();
    assert(!('prompt' in status.conversation));
    assert.equal(status.conversation.url,'wss://flecket.cn/v1/realtime?model=agent_B');
    assert(status.conversation.configured);
    assert.equal(status.conversation.voice,'v2');
    assert(!JSON.stringify(status).includes('browser-replacement-key'));

    assert.deepEqual(await provider.locator('option').evaluateAll(items=>items.map(x=>x.value)), ['moss-live','flecket']);
    assert.equal(await page.locator('#selected-asr,#selected-llm,#selected-tts,#selected-decision').count(),0);
    const retired=await page.request.post(base+'/api/robot-settings/conversation',{headers,data:{provider:'local'}});
    assert.equal(retired.status(),400);
    assert(!('local' in status.conversation.profiles));
    await page.screenshot({path:'/tmp/deskbot-model-selection.png',fullPage:true});
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth));
    await page.setViewportSize({width:1440,height:1000});

    assert.equal(await page.getByRole('link',{name:'连接设置',exact:true}).count(),0);
    assert.equal((await page.request.get(base+'/model-settings')).status(),404);
    assert.deepEqual(errors,[]);
    console.log('PASS external-only model selection, preserved credentials, removed connection settings and mobile layout');
  } finally { await browser.close(); }
})().catch(e => {console.error(e);process.exit(1);});
