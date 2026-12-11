/* Run only against the disposable seeded browser test service. */
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || 'playwright-core');
const assert=require('node:assert/strict');
const image=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAFAAAAAoCAIAAADmAupWAAAAV0lEQVR4nOXOMQEAMAyAMIZ/z52L9iAK8oYWiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYiZEYrwPbPovGAU/teAiZAAAAAElFTkSuQmCC','base64');
const music=Buffer.alloc(44+6400);
music.write('RIFF',0);music.writeUInt32LE(music.length-8,4);music.write('WAVEfmt ',8);
music.writeUInt32LE(16,16);music.writeUInt16LE(1,20);music.writeUInt16LE(1,22);
music.writeUInt32LE(16000,24);music.writeUInt32LE(32000,28);music.writeUInt16LE(2,32);
music.writeUInt16LE(16,34);music.write('data',36);music.writeUInt32LE(6400,40);

(async()=>{
  const base=process.env.DESKBOT_BROWSER_URL;
  assert(base && new URL(base).hostname==='127.0.0.1');
  const browser=await chromium.launch({headless:true,executablePath:process.env.CHROME_PATH || undefined});
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const errors=[];page.on('pageerror',e=>errors.push(e.message));
  try{
    await page.request.post(base+'/login',{headers:{Accept:'application/json'},form:{email:'browser-ux@example.com',password:'browser-password-123'}});
    await page.goto(base+'/my/media');
    await page.waitForFunction(()=>!!window.DeskbotUI);
    await page.evaluate(()=>DeskbotUI.switchDevice('agent-browser-device'));
    await page.getByRole('heading',{name:'媒体库',exact:true}).waitFor();
    const table = page.getByRole('table', {name:'媒体资源'});
    assert.deepEqual(await table.getByRole('columnheader').allTextContents(), ['类型','名称','预览','操作']);
    async function chooseFile(file) {
      const chooser = page.waitForEvent('filechooser');
      await page.getByRole('button', {name:'上传音乐或图片'}).click();
      await (await chooser).setFiles(file);
    }
    await chooseFile({name:'large.wav',mimeType:'audio/wav',buffer:Buffer.alloc(5 * 1024 * 1024 + 1)});
    await page.getByText('单个文件不超过 5 MB', {exact:true}).waitFor();
    await chooseFile({name:'红色图片.png',mimeType:'image/png',buffer:image});
    await page.getByRole('button',{name:'上传到媒体库'}).click();
    const pictureRow = table.getByRole('row').filter({hasText:'红色图片'});
    await pictureRow.getByRole('button',{name:'查看图片'}).click();
    await page.waitForFunction(()=>document.querySelector('dialog[open] img')?.naturalWidth===284);
    await page.getByRole('button',{name:'关闭', exact:true}).click();
    await chooseFile({name:'测试音乐.wav',mimeType:'audio/wav',buffer:music});
    await page.getByRole('button',{name:'上传到媒体库'}).click();
    const musicRow = table.getByRole('row').filter({hasText:'测试音乐'});
    const audio = musicRow.locator('audio[controls]');
    await audio.evaluate(async element => {await element.play();element.pause();});
    assert(await musicRow.getByRole('button',{name:'下发预览'}).isDisabled());
    await page.screenshot({path:'/tmp/deskbot-agent-media-desktop.png',fullPage:true});
    await page.setViewportSize({width:390,height:844});
    assert(await page.evaluate(()=>document.documentElement.scrollWidth<=window.innerWidth));
    assert.equal(await page.locator('#mediaApp').count(),1);
    await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
    await page.screenshot({path:'/tmp/deskbot-agent-media-mobile.png'});
    await pictureRow.getByRole('button',{name:'删除'}).click();
    await pictureRow.waitFor({state:'detached'});
    await page.evaluate(()=>DeskbotUI.switchDevice('agent-browser-device-b'));
    await page.getByText('暂无媒体',{exact:true}).waitFor();
    assert.deepEqual(errors,[]);
    console.log('PASS media upload, preview, device isolation, deletion, disabled offline controls and mobile layout');
  }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
