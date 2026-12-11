#!/usr/bin/env bash
set -euo pipefail
ssh -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10 -i "$HOME/.ssh/gns_ssh_shanghai.pem" root@118.31.45.44 'bash -se' <<'REMOTE_SPEAKER'
set -euo pipefail
umask 077
exec 9>/run/lock/xiaowai-speaker-deploy.lock
flock -n 9
unit=deskbot-server.service
systemctl is-active --quiet "$unit"
pid=$(systemctl show "$unit" -p MainPID --value)
cwd=$(readlink -f "/proc/$pid/cwd")
for root in "$cwd" "$cwd/service" /root/work/brufik_in_one_v2/service; do
  if [[ -f "$root/tools/build_public.py" && -f "$root/src/deskbot_server/web/blueprints/robot_settings_bp.py" ]]; then break; fi
done
cd "$root"
base=http://127.0.0.1:9000
domain=https://www.xiaowaibot.com
health(){ curl -fsS --max-time 4 "$1/health" | python3 -c 'import json,sys; assert json.load(sys.stdin)["status"]=="ok"'; }
health "$base"
health "$domain"
(umask 022; mkdir -p /var/backups)
backup=$(mktemp -d /var/backups/xiaowai-speaker-XXXXXXXX)
stage=$(mktemp -d)
changed=0
finish(){
  code=$?
  trap - EXIT
  if ((code != 0 && changed)); then
    echo "发布未通过，正在恢复 $backup" >&2
    tar -xpf "$backup/files.tar" && systemctl restart "$unit" || echo "恢复异常，请检查 $backup/files.tar" >&2
  fi
  rm -rf "$stage"
  exit "$code"
}
trap finish EXIT
pub=src/deskbot_server/public
bp=src/deskbot_server/web/blueprints/robot_settings_bp.py
files=("$bp" "$pub/admin/views/app2c/media.html" "$pub/admin/views/app2c/model_settings.html" "$pub/admin/views/app2c/robot_settings.html" "$pub/shared/views.json" "$pub/admin/index.html" "$pub/site/index.html")
tar -cpf "$backup/files.tar" "${files[@]}"
mkdir -p "$stage/$(dirname "$bp")" "$stage/tools"
cp -a "$pub" "$stage/src/deskbot_server/"
cp -p "$bp" "$stage/$bp"
cp -p tools/build_public.py "$stage/tools/"
cat > "$stage/change.patch" <<'PATCH_SPEAKER'
--- a/src/deskbot_server/public/admin/views/app2c/media.html
+++ b/src/deskbot_server/public/admin/views/app2c/media.html
@@ -38,12 +38,5 @@
   <section class="media-panel" aria-label="设备播放控制">
     <div class="media-row"><b>[[ online ? '设备在线' : '设备离线' ]]</b><span>[[ stateLabel ]] [[ playback.title ]]</span><button class="btn ghost" :disabled="!online || controlling" @click="control('stop_media',{})">停止播放</button></div>
-    <details class="console-details"><summary>扬声器音量</summary>
-    <div class="media-row" style="margin-top:16px">
-      <label>扬声器音量<input aria-label="扬声器音量" type="range" min="0" max="100" v-model.number="volume" :disabled="!romReady || controlling"></label>
-      <span>[[ volume ]]%</span><button class="btn ghost" :disabled="!romReady || controlling" @click="control('rom_volume',{action:'set',value:volume})">应用音量</button>
-      <button class="btn ghost" :disabled="!romReady || controlling" @click="control('rom_volume',{action:'get'})">读取设备音量</button>
-    </div>
-    </details>
-    <p v-if="online && !romReady" class="media-note">图片展示和音量控制需要升级设备固件。音乐可使用已有的流式播放能力。</p>
+    <p v-if="online && !romReady" class="media-note">图片展示需要升级设备固件。音乐可使用已有的流式播放能力。</p>
     <p class="media-note">播放时插话由「机器人设置」控制。未开启时，可以在这里停止音乐。</p>
   </section>
@@ -55,5 +48,5 @@
 Vue.createApp({
   delimiters:['[[',']]'],
-  data(){return{assets:[],deviceId:'',online:false,capabilities:[],playback:{state:'idle'},kind:'image',file:null,title:'',volume:80,busy:false,controlling:false,error:'',message:'',timer:null};},
+  data(){return{assets:[],deviceId:'',online:false,capabilities:[],playback:{state:'idle'},kind:'image',file:null,title:'',busy:false,controlling:false,error:'',message:'',timer:null};},
   computed:{romReady(){return this.online && this.capabilities.includes('rom_tools_v1');},stateLabel(){return {idle:'尚未播放',starting:'正在准备音乐',playing:'正在播放音乐',completed:'播放完成',stopped:'已停止',failed:'播放失败'}[this.playback.state] || this.playback.state;}},
   methods:{
@@ -63,5 +56,5 @@
     async upload(){this.busy=true;this.error='';this.message='';try{const body=new FormData();body.append('file',this.file);body.append('kind',this.kind);body.append('title',this.title);await this.api('/api/device-media',{method:'POST',body});this.message='已保存到媒体库';await this.load();}catch(e){this.error=e.message;}finally{this.busy=false;}},
     fileUrl(asset){return '/api/device-media/'+encodeURIComponent(asset.id)+'/file?device_id='+encodeURIComponent(this.deviceId);},
-    async control(tool,args){this.controlling=true;this.error='';this.message='';try{const d=await this.api('/api/device-media/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tool,arguments:args})});if(typeof d.volume==='number')this.volume=d.volume;this.message=tool==='rom_volume'?'设备音量：'+d.volume+'%':(tool==='show_image'?'图片已在设备展示':(tool==='stop_media'?'播放已停止':'设备已开始播放'));await this.load();}catch(e){this.error=e.message;}finally{this.controlling=false;}},
+    async control(tool,args){this.controlling=true;this.error='';this.message='';try{await this.api('/api/device-media/control',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({tool,arguments:args})});this.message=tool==='show_image'?'图片已在设备展示':(tool==='stop_media'?'播放已停止':'设备已开始播放');await this.load();}catch(e){this.error=e.message;}finally{this.controlling=false;}},
     async remove(asset){this.error='';this.message='';try{await this.api('/api/device-media/'+encodeURIComponent(asset.id),{method:'DELETE'});this.message='资料已删除';await this.load();}catch(e){this.error=e.message;}},
   },
--- a/src/deskbot_server/public/admin/views/app2c/model_settings.html
+++ b/src/deskbot_server/public/admin/views/app2c/model_settings.html
@@ -160,4 +160,5 @@
       conversationLoaded:false, conversationBusy:false,
       selected:{face:null,voiceprint:null}, perceptionBusy:false, behaviorBusy:false,
+      speaker:null, volume:null, volumeBusy:false, speakerTimer:null,
       err:'',msg:'',
     };
@@ -173,4 +174,11 @@
     },
     noDevice(){ return !this.status?.device_id; },
+    speakerReady(){ return !!this.speaker?.ready; },
+    speakerHint(){
+      if(this.noDevice) return '请先在顶栏选择设备。';
+      if(!this.speaker) return '正在获取设备状态…';
+      if(!this.speaker.online) return '设备离线，连接后可调节音量。';
+      return this.speakerReady ? '' : '请升级设备固件以调节音量。';
+    },
     behavior(){ return this.status?.behavior || {auto_reply:true}; },
     autoReplyOn(){ return !!this.behavior.auto_reply; },
@@ -188,4 +196,5 @@
       try{
         this.status=await this.api('/api/robot-settings');
+        if(!this.isModelConfiguration) await this.refreshSpeaker();
         if(!this.conversationLoaded){
           this.resetConversationDraft();
@@ -197,4 +206,24 @@
       }catch(e){ this.err='加载失败：'+e.message; }
     },
+    async refreshSpeaker(){
+      if(this.noDevice) return;
+      try{
+        const state=await this.api('/api/robot-settings/speaker');
+        this.speaker=state;
+        if(this.volume===null) this.volume=state.volume;
+      }catch(e){ this.speaker=null; this.err=e.message; }
+    },
+    async controlVolume(action){
+      if(!this.speakerReady || this.volumeBusy) return;
+      this.volumeBusy=true; this.err=''; this.msg='';
+      try{
+        const args=action==='set' ? {action,value:this.volume} : {action};
+        const result=await this.api('/api/device-media/control',{method:'POST',
+          headers:{'Content-Type':'application/json'},body:JSON.stringify({tool:'rom_volume',arguments:args})});
+        this.volume=result.volume;
+        this.msg='设备音量：'+result.volume+'%';
+      }catch(e){ this.err=e.message; }
+      finally{ this.volumeBusy=false; }
+    },
     selectAgent(model){
       if(!model) return;
@@ -254,5 +283,9 @@
     },
   },
-  mounted(){ this.load(); },
+  mounted(){
+    this.load();
+    if(!this.isModelConfiguration) this.speakerTimer=setInterval(()=>this.refreshSpeaker(),4000);
+  },
+  beforeUnmount(){ clearInterval(this.speakerTimer); },
 }).mount('#robotApp');
 </script>
--- a/src/deskbot_server/public/admin/views/app2c/robot_settings.html
+++ b/src/deskbot_server/public/admin/views/app2c/robot_settings.html
@@ -30,4 +30,17 @@
   <div v-if="msg" class="cap-warn" role="status">[[ msg ]]</div>
 
+  <section class="cap-card" aria-labelledby="speaker-label">
+    <div class="cap-head"><b><label id="speaker-label" for="speaker-volume">扬声器音量</label></b></div>
+    <div class="ctl-btns">
+      <input id="speaker-volume" type="range" min="0" max="100" v-model.number="volume" :disabled="!speakerReady || volumeBusy">
+      <output for="speaker-volume">[[ volume == null ? '—' : volume + '%' ]]</output>
+    </div>
+    <div class="ctl-btns">
+      <button type="button" class="btn" :disabled="!speakerReady || volumeBusy" @click="controlVolume('set')">应用音量</button>
+      <button type="button" class="btn ghost" :disabled="!speakerReady || volumeBusy" @click="controlVolume('get')">读取设备音量</button>
+    </div>
+    <small v-if="speakerHint" class="cap-hint">[[ speakerHint ]]</small>
+  </section>
+
   <section class="cap-card" aria-label="模型选择" style="margin:16px 0">
     <div class="cap-head"><div><b>对话偏好</b><small>当前设备</small></div></div>
--- a/src/deskbot_server/web/blueprints/robot_settings_bp.py
+++ b/src/deskbot_server/web/blueprints/robot_settings_bp.py
@@ -9,4 +9,5 @@
 from deskbot_server.dao.device_mapper import (
     get_auto_reply,
+    get_by_device_id,
     get_camera_servo_auto_mode,
     normalize_camera_servo_auto_mode,
@@ -15,4 +16,5 @@
 )
 from deskbot_server.service.agent_roles import RoleConflict, change_role, role_list
+from deskbot_server.service.device_ws_service import DeviceWsService
 from deskbot_server.service.robot_capability import CapabilityError, RobotCapabilityService
 from deskbot_server.web.deps import RequireUser
@@ -108,4 +110,19 @@
     except Exception as exc:
         return jsonify({"ok": False, "error": str(exc)}), 500
+
+
+@router.get("/api/robot-settings/speaker")
+@access('user')
+def api_speaker_status(request: Request, user: RequireUser):
+    device_id = get_current_device_id(request)
+    device = get_by_device_id(device_id) if device_id else None
+    hub = DeviceWsService.instance()
+    entry = hub._devices.get(device_id) if hub and device else None
+    online = bool(entry and entry.ws is not None and not entry.stopped)
+    return jsonify({
+        "online": online,
+        "ready": online and "rom_tools_v1" in entry.capabilities,
+        "volume": device.volume if device else None,
+    })
 
 
@@ -135,5 +152,4 @@
             # Same reconnect boundary as provider switching; disabled means no
             # upstream microphone or automatically generated MOSS audio.
-            from deskbot_server.service.device_ws_service import DeviceWsService
             hub = DeviceWsService.instance()
             if hub and (ws := hub._get_ws(device_id)):
PATCH_SPEAKER
(
  cd "$stage"
  if patch -p1 --forward --fuzz=0 --batch --dry-run <change.patch >/dev/null; then
    patch -p1 --forward --fuzz=0 --batch <change.patch
  else
    patch -R -p1 --fuzz=0 --batch --dry-run <change.patch >/dev/null || { echo "线上源码与补丁不匹配，停止发布" >&2; exit 1; }
  fi
  python3 -m py_compile "$bp"
  python3 tools/build_public.py
  python3 - "$pub/shared/views.json" <<'VERIFY_BUNDLE'
import json,sys
v=json.load(open(sys.argv[1]))
assert 'id="speaker-volume"' in v['app2c/robot_settings.html']
assert 'rom_volume' in v['app2c/model_settings.html']
assert '扬声器音量' not in v['app2c/media.html']
VERIFY_BUNDLE
)
for f in "${files[@]}"; do
  if ! cmp -s "$f" "$stage/$f"; then
    changed=1
    temp=$(mktemp "$(dirname "$f")/.speaker-XXXXXXXX")
    cp --preserve=mode,ownership "$f" "$temp"
    cat "$stage/$f" > "$temp"
    mv -f "$temp" "$f"
  fi
done
if ((changed)); then systemctl restart "$unit"; fi
for attempt in {1..40}; do
  if health "$base" 2>/dev/null; then break; fi
  sleep 1
done
for url in "$base" "$domain"; do
  health "$url"
  test "$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$url/api/robot-settings/speaker")" = 401
  curl -fsS --max-time 15 "$url/static/views.json?page=app2c%2Frobot_settings.html" | python3 -c 'import json,sys; v=json.load(sys.stdin); assert "speaker-volume" in v["app2c/robot_settings.html"] and "rom_volume" in v["app2c/model_settings.html"]'
  curl -fsS --max-time 15 "$url/static/views.json?page=app2c%2Fmedia.html" | python3 -c 'import json,sys; v=json.load(sys.stdin)["app2c/media.html"]; assert "扬声器音量" not in v and "停止播放" in v'
done
echo "扬声器音量已上线，公网模板和接口已验证。备份 $backup"
REMOTE_SPEAKER
