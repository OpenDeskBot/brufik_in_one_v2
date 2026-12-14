/* Page lifecycle, device binding and requests shared by console pages. */
(function(){
'use strict';
if(window.DeskbotUI)return;
const nativeFetch=window.fetch.bind(window),assets=new Map(),apps=[],changed=new Map(),pending=new Map();
let scope=null,shellController=null,navigator=null,writes=0,switching=false,deviceCache=null;
function notice(message,retry){
 let box=document.getElementById('ui-notice');
 if(!box){box=document.createElement('div');box.id='ui-notice';box.setAttribute('role','status');Object.assign(box.style,{position:'fixed',bottom:'18px',right:'18px',zIndex:1000,maxWidth:'min(460px,90vw)',padding:'12px 16px',background:'#fff',color:'#222',border:'1px solid #555',borderRadius:'8px'});document.body.appendChild(box);}
 box.replaceChildren(document.createTextNode(message));box.hidden=!message;
 if(retry){const b=document.createElement('button');b.textContent='重试';b.onclick=retry;box.appendChild(b);}
}
const field=el=>['checkbox','radio'].includes(el.type)?el.checked:el.value;
const dirty=()=>[...changed].some(([el,value])=>el.isConnected&&field(el)!==value);
function canLeave(){if(writes){notice('操作正在处理中，请完成后再切换');return false;}return !dirty()||confirm('有未保存的修改，确定放弃并离开？');}
window.fetch=function(input,options={}){
 const url=new URL(input instanceof Request ? input.url : input,location.href);
 if(url.origin!==location.origin||!/^\/(?:app\/api|api)\//.test(url.pathname))return nativeFetch(input,options);
 const owner=scope,method=(options.method||input.method||'GET').toUpperCase(),mutation=!['GET','HEAD'].includes(method);
 const headers=new Headers(options.headers||input.headers);
 if(owner&&!url.pathname.startsWith('/api/pages/'))headers.set('X-Deskbot-Device',owner.device||'__none__');
 const key=method+' '+url+' '+(typeof options.body==='string'?options.body:'');
 if(mutation&&typeof options.body!=='object'&&pending.has(key))return pending.get(key).then(r=>r.clone());
 if(!mutation&&url.pathname==='/app/api/devices'&&deviceCache&&deviceCache.device===owner?.device&&Date.now()-deviceCache.time<3000)return deviceCache.promise.then(r=>r.clone());
 if(mutation){writes++;deviceCache=null;notice('');}
 const controller=new AbortController(),abort=()=>controller.abort();
 owner?.controller.signal.addEventListener('abort',abort,{once:true});
 if(options.signal){if(options.signal.aborted)abort();else options.signal.addEventListener('abort',abort,{once:true});}
 const timer=setTimeout(abort,mutation?90000:20000);
 const promise=(async()=>{
  try{
   const r=await nativeFetch(input,{...options,headers,signal:controller.signal});let d={};
   if(r.headers.get('content-type')?.includes('application/json'))d=await r.clone().json();
   if(!r.ok||d.ok===false){
    const text=r.status===401?'登录已过期，请重新登录':r.status===403?'没有权限执行这项操作':r.status>=500?'服务暂时不可用，请稍后重试':d.message||d.error||'操作失败，请重试';
    const error=new Error(text);error.status=r.status;throw error;
   }
   if(mutation&&owner)owner.success++;return r;
  }catch(error){
   deviceCache=null;if(owner?.controller.signal.aborted)throw error;
   const failure=new Error(error.name==='AbortError'?'请求超时，请重试；输入内容已保留':error.status?error.message:'连接失败，请检查网络后重试');failure.status=error.status;
   notice(failure.message,error.status===401?()=>location.assign('/login?next='+encodeURIComponent(location.pathname+location.search)):null);throw failure;
  }finally{clearTimeout(timer);owner?.controller.signal.removeEventListener('abort',abort);options.signal?.removeEventListener('abort',abort);if(mutation){writes--;pending.delete(key);}}
 })();
 if(mutation)pending.set(key,promise);
 if(!mutation&&url.pathname==='/app/api/devices')deviceCache={device:owner?.device,time:Date.now(),promise};
 return promise.then(r=>r.clone());
};
function patchVue(){
 if(!window.Vue||Vue.__deskbotPatched)return;Vue.__deskbotPatched=true;const create=Vue.createApp;
 Vue.createApp=function(options,...args){
  const data=options.data, owner=scope;
  options.data=function(){return {busyAction:'',loading:!!options.methods?.load,loadError:'',...(data?data.call(this):{})};};
  for(const [name,fn] of Object.entries(options.methods||{})){
   if(fn.constructor.name!=='AsyncFunction'||(name!=='load'&&!/^(add|del|bind|unbind|select|save|apply|clear|changePassword)/.test(name)))continue;
   const mutation=name!=='load';
   options.methods[name]=async function(...values){
    if(mutation&&this.busyAction)return;
    if(mutation){this.busyAction=name;if('msg'in this)this.msg='';if('err'in this)this.err='';}else{this.loading=true;this.loadError='';if('msg'in this)this.msg='';notice('');}
    const before=owner?.success;
    try{const result=await fn.apply(this,values);if(mutation&&owner===scope&&owner.success>before&&/^(add|save|bind|changePassword)/.test(name))changed.clear();return result;}
    catch(error){if(owner?.controller.signal.aborted)return;if('msg'in this)this.msg=error.message;if('err'in this)this.err=error.message;if(!mutation)this.loadError=error.message;notice(error.message,!mutation?()=>this.load():null);}
    finally{if(mutation)this.busyAction='';else this.loading=false;}
   };
  }
  const app=create(options,...args),mount=app.mount;app.mount=function(...values){apps.push(app);return mount.apply(app,values);};
  app.config.errorHandler=error=>{
   if (!owner?.controller.signal.aborted) notice(error.message||'操作失败，请重试');
  };
  return app;
 };
}
// Download dependencies while the current view is still mounted. A new page
// becomes visible only after its local CSS and executable dependencies are ready.
const styles = new Map();
const buildVersion = new URL(document.currentScript.src).searchParams.get('v');
function assetUrl(node, stylesheet) {
 const url = new URL(node.getAttribute(stylesheet ? 'href' : 'src'), location.href);
 if (buildVersion && url.origin === location.origin && !url.pathname.startsWith('/static/vendor/') && !url.search) {
  url.searchParams.set('v', buildVersion);
 }
 return url.href;
}
function loadAsset(node, stylesheet) {
 const url = assetUrl(node, stylesheet);
 const cache = stylesheet ? styles : assets;
 if (!cache.has(url)) {
  const el = document.createElement(stylesheet ? 'link' : 'script');
  if (stylesheet) { el.fetchPriority = 'high'; el.rel = 'stylesheet'; el.media = 'not all'; el.href = url; }
  else { el.async = false; el.src = url; }
  const ready = new Promise((resolve, reject) => {
   const fail = () => {
    clearTimeout(timer); el.onload = el.onerror = null; cache.delete(url); el.remove();
    reject(new Error('页面资源加载失败，请重试'));
   };
   const timer = setTimeout(fail, 25000);
   el.onload = () => { clearTimeout(timer); resolve(el); };
   el.onerror = fail;
  });
  cache.set(url, {el, ready});
  document.head.appendChild(el);
 }
 return cache.get(url).ready;
}
function runInline(node) {
 const el = document.createElement('script');
 el.textContent = '(function(){\n' + node.textContent + '\n})();';
 document.head.appendChild(el);
 el.remove();
}
async function render(html, payload, device, commit = () => {}, signal) {
 const doc = new DOMParser().parseFromString(html, 'text/html');
 const localStyles = [...doc.head.querySelectorAll('link[rel="stylesheet"]')].filter(link => new URL(link.href, location.href).origin === location.origin);
 const scripts = [...doc.querySelectorAll('script[src]')];
 const ready = Promise.all([...localStyles.map(link => loadAsset(link, true)), ...scripts.map(node => loadAsset(node, false))]);
 let abort;
 try {
  if (signal?.aborted) throw new Error();
  if (signal) await Promise.race([ready, new Promise((_, reject) => {
   abort = () => reject(new Error());
   signal.addEventListener('abort', abort, {once:true});
  })]);
  else await ready;
 } finally { if (abort) signal.removeEventListener('abort', abort); }
 const nextMain = doc.querySelector('.shell .app>main');
 const oldMain = document.querySelector('.shell .app>main');
 const reuse = !!nextMain && !!oldMain;
 const bodyScripts = [...doc.body.querySelectorAll('script:not([src])')];
 commit();
 scope?.controller.abort();
 for (const app of apps.splice(0)) app.unmount();
 if (!reuse) {
  shellController?.abort();
  shellController = new AbortController();
 }
 changed.clear();
 scope = {controller:new AbortController(), device:device ?? payload.context.nav_current_device_id ?? '', success:0};
 deviceCache = null;
 if (payload.context.nav_user_email) {
  try { sessionStorage.setItem('deskbot.current-device', scope.device); } catch (_) {}
 }
 patchVue();
 document.title = doc.title;
 const activeStyles = new Set(localStyles.map(link => assetUrl(link, true)));
 for (const [url, {el}] of styles) el.media = activeStyles.has(url) ? 'all' : 'not all';
 document.querySelectorAll('[data-page-head]').forEach(el => el.remove());
 for (const node of doc.head.children) {
  if (node.tagName === 'STYLE') {
   const el = node.cloneNode(true); el.dataset.pageHead = ''; document.head.appendChild(el);
  } else if (node.tagName === 'LINK' && !localStyles.includes(node) &&
             ![...document.head.querySelectorAll('link[href]')].some(el => el.href === node.href)) {
   document.head.appendChild(node.cloneNode(true));
  } else if (node.tagName === 'SCRIPT' && !node.src) runInline(node);
 }
 if (reuse) {
  oldMain.replaceWith(nextMain);
  document.querySelector('.shell .side').innerHTML = doc.querySelector('.shell .side').innerHTML;
 } else {
  document.body.className = doc.body.className;
  document.body.style.cssText = doc.body.style.cssText;
  document.body.replaceChildren(...doc.body.childNodes);
 }
 for (const node of bodyScripts) if (!reuse || !node.hasAttribute('data-shell')) runInline(node);
 if (reuse) window.dispatchEvent(new CustomEvent('deskbot:device-changed', {detail:{deviceId:scope.device}}));
 return true;
}
document.addEventListener('focusin',event=>{const el=event.target;if(!el.hasAttribute('data-transient')&&el.matches('.shell main input,.shell main textarea,.shell main select')&&!changed.has(el))changed.set(el,field(el));});
window.addEventListener('beforeunload',event=>{if(dirty()||writes){event.preventDefault();event.returnValue='';}});
window.DeskbotUI={nativeFetch,render,notice,canLeave,patchVue,
 async duringWrite(fn){writes++;try{return await fn();}finally{writes--;}},
 clean:()=>changed.clear(),get shellSignal(){return shellController?.signal;},get device(){return scope?.device||'';},reloadDevice:id=>navigator(location.href,{device:id,replace:true,approved:true}),get navigate(){return navigator;},set navigate(fn){navigator=fn;},
 async switchDevice(id){if(switching||!canLeave())return false;switching=true;try{await fetch('/app/api/devices/select',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({device_id:id})});return await navigator(location.href,{device:id,replace:true,approved:true});}catch(error){notice(error.message);return false;}finally{switching=false;}}
};
})();
