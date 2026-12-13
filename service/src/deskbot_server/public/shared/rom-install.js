(() => {
  if (customElements.get('deskbot-rom-install')) return;

  class RomInstall extends HTMLElement {
    async connectedCallback() {
      if (this.shadowRoot) return;
      const root = this.attachShadow({mode: 'open'});
      let releases;
      try {
        const response = await fetch('/static/rom/index.json', {cache: 'no-cache'});
        if (!response.ok) throw new Error();
        releases = await response.json();
        if (!Array.isArray(releases)) throw new Error();
        if (!releases.length) {
          root.textContent = '暂无已发布的固件。';
          return;
        }
      } catch {
        root.textContent = '固件目录加载失败，请刷新重试。';
        return;
      }
      const catalog = this.hasAttribute('catalog');
      root.innerHTML = `
        <style>
          :host {display:block;margin:20px 0;color:var(--ink);text-align:left}
          h2 {font:inherit;font-weight:700;font-size:18px;margin:0 0 6px}
          p {font-size:14px;line-height:1.6;color:var(--dim);margin:0 0 10px}
          select {font:inherit;max-width:100%;padding:5px 8px}
          .actions {display:flex;gap:10px;align-items:center;flex-wrap:wrap}
          button,a {display:inline-flex;align-items:center;box-sizing:border-box;min-height:40px;
            border:2px solid var(--line);border-radius:var(--rs,6px);padding:8px 14px;
            font:inherit;font-size:14px;font-weight:700;text-decoration:none;cursor:pointer}
          button {background:var(--accent);color:var(--accent-ink)}
          button:disabled {opacity:.6;cursor:default}
          a {background:var(--panel);color:var(--ink)}
          :focus-visible {outline:3px solid var(--accent);outline-offset:3px}
        </style>
        <section aria-label="小歪固件">
          <h2>小歪固件</h2>
          <p><label>Deskbot v2 固件版本 <select></select></label></p>
          <p role="status">用 USB 数据线连接机器人。保留 Wi-Fi、服务器地址和设备密钥时，请保持“Erase device（擦除设备）”未勾选。</p>
          <p>从 0.0.6 或更早版本升级到 0.0.7 及以上版本后，设备 ID 将去掉末尾四位数字。请重新登记和绑定，旧数据和模型授权不会迁移。</p>
          <div class="actions">
            <esp-web-install-button>
              <button slot="activate" type="button" disabled>通过 USB 烧录</button>
            </esp-web-install-button>
            <a download>下载 ROM</a>
          </div>
        </section>`;
      const select = root.querySelector('select');
      const install = root.querySelector('esp-web-install-button');
      const download = root.querySelector('a[download]');
      for (const [index, release] of releases.entries()) {
        select.add(new Option(release.version + (index === 0 ? '（最新）' : ''), release.version));
      }
      function selectRelease() {
        const release = releases[select.selectedIndex];
        const filename = encodeURIComponent(release.filename);
        const base = '/static/rom/' + encodeURIComponent(release.directory) + '/';
        install.setAttribute('manifest', base + (catalog ? 'catalog.json' : 'manifest.json'));
        download.href = catalog ? '/api/flash/roms/release:' + filename + '/download' : base + filename;
        download.download = release.filename;
      }
      select.addEventListener('change', selectRelease);
      selectRelease();
      const button = root.querySelector('button');
      const status = root.querySelector('[role=status]');
      if (!window.isSecureContext || !navigator.serial) {
        status.textContent = '在线烧录请使用桌面版 Chrome 或 Edge，通过 HTTPS 或 localhost 打开此页。';
        return;
      }
      import('/static/vendor/esp-web-tools-10.1.1/install-button.js')
        .then(() => { button.disabled = false; })
        .catch(() => { status.textContent = '烧录工具加载失败，请刷新重试。仍可下载 ROM。'; });
    }
  }
  customElements.define('deskbot-rom-install', RomInstall);
})();
