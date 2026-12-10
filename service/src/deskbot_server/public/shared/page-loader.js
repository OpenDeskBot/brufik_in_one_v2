(function () {
  'use strict';
  const ui = window.DeskbotUI;
  const version = new URL(document.currentScript.src).searchParams.get('v') || '';
  const views = Object.create(null);
  let controller, serial = 0, pagePaths = new Set();
  let displayed = location.pathname + location.search + location.hash;

  async function templates(name, signal) {
    if (!Object.hasOwn(views, name)) {
      const response = await ui.nativeFetch('/static/views.json?v=' + version + '&page=' + encodeURIComponent(name), {signal});
      if (!response.ok) throw new Error('页面模板加载失败');
      Object.assign(views, await response.json());
    }
    return views;
  }

  async function navigate(raw, {device, replace = false, approved = false, initial = false, pop = false} = {}) {
    const url = new URL(raw, location.href);
    if (!initial && !approved && !ui.canLeave()) return false;
    const turn = ++serial;
    controller?.abort();
    const request = controller = new AbortController();
    const timeout = setTimeout(() => request.abort(), 25000);
    const timer = setTimeout(() => ui.notice('正在打开页面…'), 180);
    const valid = () => turn === serial && !request.signal.aborted;
    try {
      const headers = {Accept:'application/json'};
      if (!initial || device !== undefined) headers['X-Deskbot-Device'] = (device ?? ui.device) || '__none__';
      const response = await ui.nativeFetch('/api/pages' + url.pathname + url.search, {headers, credentials:'same-origin', signal:request.signal});
      if (!valid()) throw new Error();
      if (response.status === 401 && url.pathname !== '/login') {
        return navigate('/login?next=' + encodeURIComponent(url.pathname + url.search), {replace:true, initial:true, approved:true});
      }
      if (initial && response.status === 403 && device !== undefined) {
        try { sessionStorage.removeItem('deskbot.current-device'); } catch (_) {}
        return navigate(raw, {initial:true, replace:true, approved:true});
      }
      const payload = await response.json();
      if (!valid()) throw new Error();
      if (payload.redirect) return navigate(payload.redirect, {replace:true, initial, approved:true});
      if (!response.ok) throw new Error(payload.message || payload.error || '页面暂时无法加载');
      const bundle = await templates(payload.template, request.signal);
      if (!valid()) throw new Error();
      const html = DeskbotPages.render(bundle, payload);
      const target = url.pathname + url.search + url.hash;
      const scroll = pop ? history.state?.y || 0 : 0;
      await ui.render(html, payload, device, () => {
        if (!valid()) throw new Error();
        clearTimeout(timer);
        if (!pop) {
          if (!initial && !replace) history.replaceState({...history.state, y:window.scrollY}, '', displayed);
          history[initial || replace ? 'replaceState' : 'pushState']({deskbot:true}, '', target);
        }
        displayed = target;
        pagePaths = new Set(payload.page_paths);
        ui.notice('');
      }, request.signal);
      if (!valid()) return false;
      const heading = document.querySelector('main h1');
      heading?.setAttribute('tabindex', '-1');
      heading?.focus({preventScroll:true});
      const anchor = url.hash && document.getElementById(decodeURIComponent(url.hash.slice(1)));
      if (anchor) anchor.scrollIntoView(); else window.scrollTo(0, scroll);
      return true;
    } catch (error) {
      if (turn !== serial) return false;
      const text = request.signal.aborted ? '页面读取超时，请重试' : error.message || '连接失败，请重试';
      ui.notice(text, () => navigate(raw, {device, replace:replace || pop || displayed === url.pathname + url.search + url.hash, approved:true, initial}));
      const status = document.getElementById('page-status');
      if (status) status.textContent = '页面暂时无法加载，请点击重试';
      return false;
    } finally {
      clearTimeout(timeout);
      clearTimeout(timer);
    }
  }

  ui.navigate = navigate;
  document.addEventListener('click', event => {
    const a = event.target.closest?.('a[href]');
    if (!a || event.defaultPrevented || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || (a.target && a.target !== '_self') || a.hasAttribute('download')) return;
    const url = new URL(a.href, location.href);
    if (url.origin !== location.origin || !pagePaths.has(url.pathname) || (url.hash && url.pathname + url.search === location.pathname + location.search)) return;
    event.preventDefault();
    void navigate(url.href);
  });
  window.addEventListener('popstate', () => {
    const pending = navigate(location.href, {pop:true});
    const turn = serial;
    pending.then(ok => { if (!ok && turn === serial && displayed !== location.pathname + location.search + location.hash) history.pushState({deskbot:true}, '', displayed); });
  });

  let selected;
  try {
    if (/^\/(login|register)$/.test(location.pathname)) sessionStorage.removeItem('deskbot.current-device');
    else selected = sessionStorage.getItem('deskbot.current-device') ?? undefined;
  } catch (_) {}
  void navigate(location.href, {initial:true, approved:true, device:selected});
})();
