// Run with node service/tools/check_device_usb.cjs. Uses real release images and a simulated USB port.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const folder=path.resolve(__dirname,'../../hardware/releases/deskbot-v2/0.0.7');
const dir=path.resolve(__dirname,'../src/deskbot_server/public/shared');
const source=fs.readFileSync(path.join(dir,'device-usb.js'),'utf8');
const bundle=source.match(/await import\('\/static\/([^']+)'\)/)[1];
const loaderSource=fs.readFileSync(path.join(dir,bundle),'utf8');
assert.match(loaderSource,/as Transport, .*as ESPLoader, .*as resetDevice/);
const manifest=JSON.parse(fs.readFileSync(path.join(folder,'manifest.json'),'utf8'));
const data=new Map();
const hash=(kind,b)=>crypto.createHash(kind).update(b).digest('hex');
const images=manifest.builds[0].parts.map(p=>{
  const bytes=fs.readFileSync(path.join(folder,p.path));
  data.set('/static/rom/0.0.7/'+p.path,bytes);
  return {...p,size:bytes.length,sha256:hash('sha256',bytes),md5:hash('md5',bytes)};
});
let did='brfk_0123456789ab', version='0.0.7', controller;
const key='04'+'a'.repeat(128), nonce='b'.repeat(64), signature='c'.repeat(128);
const port={
  open(){
    this.readable=new ReadableStream({start(c){controller=c;}});
    this.writable=new WritableStream({write(value){
      const cmd=new TextDecoder().decode(value).trim();
      const line={'usb_info':'DESKBOT_USB '+did+' '+key+' '+version+' 0',
        ['usb_proof reset '+nonce]:'DESKBOT_PROOF '+did+' '+nonce+' '+signature,
        ['usb_reset '+nonce]:'DESKBOT_RESET_QUEUED '+did}[cmd];
      assert.ok(line);
      controller.enqueue(new TextEncoder().encode('noise\n'+line.slice(0,9)));
      controller.enqueue(new TextEncoder().encode(line.slice(9)+'\r\n'));
    }});
  },
  async close(){this.readable=this.writable=null;}
};
let nvsChecks=0, written=false, reset=false, board='installed';
class ESPLoader {
  async main(){this.chip={CHIP_NAME:'ESP32-S3',readMac:async()=> '01:23:45:67:89:ab'};}
  async flashMd5sum(offset,size){
    if(offset===0x8000 && !written && board!=='installed')
      return board==='blank'?hash('md5',Buffer.alloc(size,255)):'0'.repeat(32);
    if(offset===0x9000){assert.equal(size,0x5000);nvsChecks++;return 'a'.repeat(32);}
    return images.find(i=>i.offset===offset && i.size===size).md5;
  }
  async writeFlash(opts){
    assert.equal(opts.eraseAll,false);
    assert.equal(opts.fileArray.length,board==='blank'?4:1);
    opts.fileArray.forEach(({address,data},i)=>{
      const expected=images[board==='blank'?i:3];
      assert.equal(address,expected.offset);
      assert.equal(hash('sha256',Buffer.from(data,'latin1')),expected.sha256);
      opts.reportProgress(i,data.length,data.length);
    });
    written=true;
  }
}
class Transport {constructor(selected){assert.equal(selected,port);}async disconnect(){}}
const window={};
const fetch=async url=>({ok:true,arrayBuffer:async()=>Uint8Array.from(data.get(url)).buffer});
new Function('window','fetch','crypto','bundle',source.replace(/await import\([^)]+\)/,'bundle'))(
  window,fetch,crypto.webcrypto,{ESPLoader,Transport,resetDevice:async()=>{reset=true;}});
(async()=>{
  const link=new window.DeskbotUSB(port,()=>assert.fail('unexpected disconnect'));
  await link.open();
  const id=await link.identify();
  assert.deepEqual(id,{device_id:did,public_key:key,version:'0.0.7',pending:false});
  assert.equal(await link.proof('reset',id,nonce),signature);
  await link.reset(id,nonce);
  did='brfk_0123456789ab5678';
  await assert.rejects(link.identify(),/USB 维护需要/);
  did=id.device_id;
  version='0.0.6';
  await assert.rejects(link.identify(),/USB 维护需要/);
  version='0.0.7';
  await assert.rejects(link.flash('0.0.6',{version:'0.0.6',images}),/固件清单无效/);
  did='brfk_ff23456789ab';
  await assert.rejects(link.proof('reset',id,nonce),/设备已变化/);
  const invalid=structuredClone(images);
  invalid[2].offset=0x9000;
  await assert.rejects(link.flash('0.0.7',{version:'0.0.7',images:invalid}),/分区不安全/);
  assert.equal(written,false);
  const progress=[];
  const burn=(device=id.device_id)=>link.flash('0.0.7',{version:'0.0.7',images},(_,p)=>progress.push(p),device);
  await assert.rejects(burn('brfk_ff23456789ab'),/芯片与选中的设备不一致/);
  assert.equal(written,false);
  await link.open();
  await assert.rejects(burn(''),/仅允许首次烧录空白板/);
  assert.equal(written,false);
  await link.open();
  board='other';
  await assert.rejects(burn(),/分区布局不匹配/);
  assert.equal(written,false);
  board='installed';
  await link.open();
  await burn();
  assert.equal(progress.at(-1),100);
  assert.ok(written && reset);
  assert.equal(nvsChecks,2);
  board='blank';written=false;reset=false;
  await link.open();
  await burn('');
  assert.ok(written && reset);
  assert.equal(nvsChecks,4);
  console.log('USB serial, identity matching, image validation and no-erase flash passed');
})().catch(e=>{console.error(e);process.exitCode=1;});
