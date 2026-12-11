(() => {
  if (customElements.get('deskbot-rom-install')) return;

  const filename = 'deskbot-854d9a5-c0f6bb57.bin';
  const base = '/static/rom/854d9a5/';
  class RomInstall extends HTMLElement {
    get romId() { return 'release:' + filename; }

    connectedCallback() {
      if (this.shadowRoot) return;
      const catalog = this.hasAttribute('catalog');
      const manifest = base + (catalog ? 'catalog.json' : 'manifest.json');
      const download = catalog ? '/api/flash/roms/release:' + filename + '/download' : base + filename;
      const root = this.attachShadow({mode: 'open'});
      root.innerHTML = `
        <style>
          :host {display:block;margin:20px 0;color:var(--ink);text-align:left}
          h2 {font:inherit;font-weight:700;font-size:18px;margin:0 0 6px}
          p {font-size:14px;line-height:1.6;color:var(--dim);margin:0 0 10px}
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
          <p>Deskbot v2 · ESP32-S3 · 854d9a5</p>
          <p role="status">用 USB 数据线将机器人连接到这台电脑，选择串口后确认安装。</p>
          <div class="actions">
            <esp-web-install-button manifest="${manifest}">
              <button slot="activate" type="button" disabled>通过 USB 烧录</button>
            </esp-web-install-button>
            <a href="${download}" download>下载 ROM</a>
          </div>
        </section>`;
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
