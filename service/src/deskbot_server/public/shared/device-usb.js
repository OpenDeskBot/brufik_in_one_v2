/* One selected port for identification, signed operations and flashing. No server-side serial access. */
(() => {
  const device = '(brfk_[0-9a-f]{12})';
  const info = new RegExp('^DESKBOT_USB ' + device + ' (04[0-9a-f]{128}) ([0-9.]+) ([01])$');
  const digits = bytes => Array.from(bytes, x => x.toString(16).padStart(2,'0')).join('');
  const layouts = [[0,0x8000],[0x8000,0x9000],[0xe000,0x10000],[0x10000,0x700000]];
  const partitionHash = 'fa70da6fa131b6712338008a85ebc5a8815c3d3ad79d190a9939618182ffb1e8';
  async function imagesFor(version, manifest) {
    if (manifest.version !== version || !DeviceUSB.supports(version) || manifest.images?.length !== 4)
      throw Error('固件清单无效');
    return Promise.all(manifest.images.map(async (part, index) => {
      const [address, end] = layouts[index];
      if (part.offset !== address || !/^[\w.-]+\.bin$/.test(part.path) ||
          !Number.isSafeInteger(part.size) || part.size <= 0 || part.size % 4 ||
          address + Math.ceil(part.size / 4096) * 4096 > end || !/^[a-f0-9]{32}$/.test(part.md5) ||
          (index === 1 && part.sha256 !== partitionHash)) throw Error('固件分区不安全，已停止烧录');
      const r = await fetch('/static/rom/' + version + '/' + part.path, {cache:'no-store'});
      if (!r.ok) throw Error('固件文件下载失败');
      const bytes = new Uint8Array(await r.arrayBuffer());
      const hash = digits(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes)));
      if (bytes.length !== part.size || hash !== part.sha256) throw Error('固件校验失败，未写入');
      let data = '';
      for (let i=0; i<bytes.length; i+=8192) data += String.fromCharCode(...bytes.subarray(i,i+8192));
      return {address, data};
    }));
  }

  class DeviceUSB {
    static supports(version) {
      if (!/^\d+\.\d+\.\d+$/.test(version)) return false;
      const [major,minor,patch] = version.split('.').map(Number);
      return major > 0 || minor > 0 || patch >= 7;
    }
    constructor(port, lost) {
      this.port = port;
      this.lost = lost;
      this.reader = null;
      this.pending = null;
    }
    async open() {
      await this.port.open({baudRate:115200,bufferSize:16384});
      this.reader = this.port.readable.getReader();
      this.loop = this.read(this.reader);
    }
    async read(reader) {
      const decoder = new TextDecoder();
      let buffer = '';
      try {
        while (this.reader === reader) {
          const {value,done} = await reader.read();
          if (done) break;
          buffer += decoder.decode(value,{stream:true});
          const lines = buffer.split('\n');
          buffer = lines.pop().slice(-1024);
          for (const row of lines) {
            if (!this.pending) continue;
            const line = row.trim();
            if (line.startsWith('DESKBOT_USB_ERROR ')) this.pending.fail(Error('设备拒绝操作，请重新连接并重试'));
            else {
              const match = this.pending.pattern.exec(line);
              if (match) this.pending.ok(match);
            }
          }
        }
      } catch (_) {
        // USB CDC re-enumerates on restart. Never assume a disconnect means success.
      } finally {
        reader.releaseLock();
        if (this.reader === reader) {
          this.reader = null;
          this.pending?.fail(Error('USB 已断开，请重新连接'));
          this.lost();
        }
      }
    }
    async exchange(command, pattern, timeout=4000) {
      if (!this.reader || this.pending) throw Error('串口未连接或正忙');
      const writer = this.port.writable.getWriter();
      try {
        return await new Promise((resolve,reject) => {
          const end = (fn,value) => {
            if (this.pending?.fail !== fail) return;
            clearTimeout(timer);
            this.pending=null;
            fn(value);
          };
          const fail = err => end(reject,err);
          const timer = setTimeout(()=>fail(new DOMException('串口响应超时','TimeoutError')),timeout);
          this.pending = {pattern, ok:value=>end(resolve,value), fail};
          writer.write(new TextEncoder().encode(command+'\n')).catch(fail);
        });
      } finally { writer.releaseLock(); }
    }
    async identify() {
      let reply;
      try { reply = await this.exchange('usb_info',/^DESKBOT_USB .+$/,5500); }
      catch (err) {
        if (err.name === 'TimeoutError' && this.reader) return null;
        throw err;
      }
      const match = info.exec(reply[0]);
      if (!match || !DeviceUSB.supports(match[3])) throw Error('USB 维护需要 ROM 0.0.7 及以上版本和有效的设备 ID');
      return {device_id:match[1],public_key:match[2],version:match[3],pending:match[4]==='1'};
    }
    async proof(action,identity,nonce) {
      if (!/^[0-9a-f]{64}$/.test(nonce) || !['enroll','unbind','reset'].includes(action)) throw Error('维护请求无效');
      const row = await this.exchange('usb_proof '+action+' '+nonce,
        new RegExp('^DESKBOT_PROOF ' + device + ' ([0-9a-f]{64}) ([0-9a-f]{128})$'));
      if (row[1]!==identity.device_id || row[2]!==nonce) throw Error('设备已变化，请断开后重新连接');
      return row[3];
    }
    async reset(identity,nonce) {
      const row = await this.exchange('usb_reset '+nonce,new RegExp('^DESKBOT_RESET_QUEUED ' + device + '$'));
      if (row[1]!==identity.device_id) throw Error('重置回执不匹配');
    }
    async close() {
      const reader = this.reader;
      this.reader = null;
      this.pending?.fail(Error('串口连接已关闭'));
      if (reader) await reader.cancel().catch(()=>{});
      await this.loop;
      if (this.port.readable || this.port.writable) await this.port.close().catch(()=>{});
    }
    async flash(version,manifest,progress,deviceId) {
      const images = await imagesFor(version,manifest);
      const {Transport,ESPLoader,resetDevice} = await import('/static/vendor/esp-web-tools-10.1.1/install-dialog-CLL1RKXl.js');
      if (!this.reader) throw Error('USB 已断开');
      await this.close();
      const transport = new Transport(this.port);
      const loader = new ESPLoader({transport,baudrate:115200,romBaudrate:115200,enableTracing:false});
      let preflight=false;
      try {
        progress('正在连接引导程序',0);
        await loader.main();
        if (loader.chip.CHIP_NAME !== 'ESP32-S3') throw Error('请选择小歪 ESP32-S3 设备');
        preflight=true;
        if (deviceId) {
          const mac = (await loader.chip.readMac(loader)).replaceAll(':','').toLowerCase();
          if ('brfk_' + mac !== deviceId) throw Error('芯片与选中的设备不一致，已停止烧录');
        }
        // Refuse a different on-board layout before the first write. A blank
        // board needs the boot images too. Existing v2 boards normally need only app0.
        const table = manifest.images[1];
        const installed = await loader.flashMd5sum(table.offset,table.size);
        const blank = installed === '988a096f6bee866b744ec2be0247ba9e'; // MD5 of 3072 erased bytes
        if (!deviceId && !blank) throw Error('未识别当前 ROM，仅允许首次烧录空白板');
        if (!blank && installed !== table.md5) throw Error('设备分区布局不匹配，已停止烧录');
        const files = [];
        for (const [i,part] of manifest.images.entries()) {
          if (blank || i === 3 || await loader.flashMd5sum(part.offset,part.size) !== part.md5)
            files.push(images[i]);
        }
        const before = await loader.flashMd5sum(0x9000,0x5000);
        if (!/^[0-9a-f]{32}$/i.test(before)) throw Error('无法校验 NVS，已停止烧录');
        const total = files.reduce((n,f)=>n+f.data.length,0);
        preflight=false;
        await loader.writeFlash({
          fileArray:files,flashSize:'keep',flashMode:'keep',flashFreq:'keep',eraseAll:false,compress:true,
          reportProgress(index,written,length) {
            const done = files.slice(0,index).reduce((n,f)=>n+f.data.length,0);
            progress('正在烧录 ROM '+version,Math.floor(95*(done+files[index].data.length*written/length)/total));
          }
        });
        progress('正在校验固件和设备数据',96);
        for (const image of manifest.images) {
          const md5 = await loader.flashMd5sum(image.offset,image.size);
          if (md5.toLowerCase() !== image.md5) throw Error('烧录后校验失败，请重新烧录');
        }
        if (before !== await loader.flashMd5sum(0x9000,0x5000)) throw Error('设备 NVS 校验不一致');
        progress('固件和 NVS 校验通过',100);
        await resetDevice(transport);
      } finally {
        if (preflight) await resetDevice(transport).catch(()=>{});
        await transport.disconnect().catch(()=>{});
      }
    }
  }
  window.DeskbotUSB = DeviceUSB;
})();
