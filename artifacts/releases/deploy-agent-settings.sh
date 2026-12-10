#!/usr/bin/env bash
set -euo pipefail
service=$(cd "$(dirname "$0")/../../service" && pwd)
target=${DESKBOT_DEPLOY_TARGET:?Set DESKBOT_DEPLOY_TARGET to the production SSH destination}
key=${DESKBOT_DEPLOY_KEY:?Set DESKBOT_DEPLOY_KEY to the SSH identity file}
login=(ssh -o BatchMode=yes -o IdentitiesOnly=yes -o ConnectTimeout=10 -i "$key" "$target")
pkg=src/deskbot_server
sources=(client/flecket_catalog.py client/flecket_live.py model/realtime.py dao/conversation_mapper.py service/conversation_service.py web/blueprints/robot_settings_bp.py public/admin/views/app2c/model_settings.html public/admin/views/app2c/robot_settings.html)
upload=$("${login[@]}" 'mktemp -d /tmp/xiaowai-agent.XXXXXXXX')
[[ "$upload" =~ ^/tmp/xiaowai-agent\.[[:alnum:]]{8}$ ]]
trap '"${login[@]}" "rm -rf -- $upload" >/dev/null || true' EXIT
COPYFILE_DISABLE=1 tar -C "$service/$pkg" -czf - "${sources[@]}" | "${login[@]}" "tar -C $upload -xzf -"
"${login[@]}" "bash -se -- $upload" <<'REMOTE'
set -euo pipefail
source_dir=$1
unit=deskbot-server.service
exec 9>/run/lock/xiaowai-speaker-deploy.lock
flock -w 30 9
systemctl is-active --quiet "$unit"
pid=$(systemctl show "$unit" -p MainPID --value)
cwd=$(readlink -f "/proc/$pid/cwd")
for root in "$cwd" "$cwd/service" /root/work/brufik_in_one_v2/service; do
  [[ -f "$root/tools/build_public.py" && -d "$root/src/deskbot_server" ]] && break
done
cd "$root"
pkg=src/deskbot_server
stage="$source_dir/candidate"
mkdir -p "$stage/tools"
cp -a src "$stage/src"
cp -p tools/build_public.py "$stage/tools/"
python3 - "$source_dir" "$stage/$pkg" <<'ASSEMBLE'
import ast
import sys
from pathlib import Path
source, candidate = map(Path, sys.argv[1:])
def node_text(text, name):
    node = next(n for n in ast.parse(text).body if getattr(n, 'name', None) == name)
    start = min([node.lineno] + [d.lineno for d in node.decorator_list])
    return ''.join(text.splitlines(True)[start-1:node.end_lineno])
def install_nodes(rel, names, *, before=None):
    path = candidate / rel
    old = path.read_text()
    new = (source / rel).read_text()
    for name in names:
        block = node_text(new, name)
        try:
            previous = node_text(old, name)
        except StopIteration:
            if before is None:
                old = old.rstrip() + '\n\n\n' + block
            else:
                assert old.count(before) == 1, rel
                old = old.replace(before, block + '\n\n' + before)
        else:
            old = old.replace(previous, block, 1)
    path.write_text(old)

install_nodes('dao/conversation_mapper.py', ['update_conversation'])
install_nodes('web/blueprints/robot_settings_bp.py', ['api_speaker_status', 'api_provider_key', 'api_flecket_models', 'api_flecket_usage'],
              before='@router.post("/api/robot-settings/face")')
routes = candidate / 'web/blueprints/robot_settings_bp.py'
text = routes.read_text()
if '    get_by_device_id,' not in text:
    text = text.replace('    get_auto_reply,', '    get_auto_reply,\n    get_by_device_id,')
if '\nfrom deskbot_server.service.device_ws_service import DeviceWsService' not in text:
    text = text.replace('from deskbot_server.service.robot_capability import', 'from deskbot_server.service.device_ws_service import DeviceWsService\nfrom deskbot_server.service.robot_capability import')
routes.write_text(text)
if 'async def api_flecket_catalog(' in text:
    routes.write_text(text.replace(node_text(text, 'api_flecket_catalog'), '', 1))
rel = 'client/flecket_live.py'
install_nodes(rel, ['realtime_url', 'is_cloud_endpoint'], before='@dataclass\nclass _Response')
path = candidate / rel
s = path.read_text()
for old, new in (
    ('from deskbot_server.model.realtime import FlecketConfig, RealtimeEvent',
     'from deskbot_server.model.realtime import FLECKET_CLOUD_URL, FlecketConfig, RealtimeEvent'),
    ('realtime_url(self.config.url),','realtime_url(self.config.url, voice=self.config.voice, device_id=self.config.device_id),'),
    ('if self.config.voice:', 'if self.config.voice and not is_cloud_endpoint(self.config.url):'),
):
    if new not in s:
        assert s.count(old) == 1, old
        s = s.replace(old, new)
path.write_text(s)
for rel in ('model/realtime.py','service/conversation_service.py','client/flecket_catalog.py',
            'public/admin/views/app2c/robot_settings.html'):
    (candidate / rel).write_bytes((source / rel).read_bytes())

# Retain the production developer form and replace its shared settings logic.
rel = 'public/admin/views/app2c/model_settings.html'
path = candidate / rel
old, new = path.read_text(), (source / rel).read_text()
marker = '{% block scripts %}'
assert old.count(marker) == new.count(marker) == 1
old = old.split(marker)[0] + marker + new.split(marker)[1]
if '.agent-provider-row{' not in old:
    css = new[new.index('.agent-provider-row{'):new.index('</style>', new.index('.agent-provider-row{'))]
    assert old.count('</style>') == 1
    old = old.replace('</style>', css + '</style>')
path.write_text(old)
ASSEMBLE

py="$root/.venv/bin/python"
[[ -x "$py" ]] || py=$(command -v python3)
base=http://127.0.0.1:9000
domain=https://www.xiaowaibot.com
health(){ curl -fsS --max-time 6 "$1/health" | python3 -c 'import json,sys;assert json.load(sys.stdin)["status"]=="ok"'; }
health "$base"
(
  cd "$stage"
  "$py" tools/build_public.py
  PYTHONPATH="$stage/src" "$py" - <<'VERIFY'
from pathlib import Path
from deskbot_server.web.blueprints.robot_settings_bp import router
from deskbot_server.service.conversation_service import flecket_config, flecket_usage
from deskbot_server.client.flecket_live import realtime_url
from deskbot_server.client.flecket_catalog import load_models
import sys
assert Path(sys.modules[flecket_usage.__module__].__file__).resolve().is_relative_to(Path.cwd())
assert {'/api/robot-settings/'+p for p in ('provider-key','flecket-models','flecket-usage','speaker')} <= {r.path for r in router.routes}
assert 'voice=v%2Bx&deviceId=d%26x' in realtime_url('https://flecket.cn',voice='v+x',device_id='d&x')
VERIFY
)
files=(client/flecket_catalog.py client/flecket_live.py model/realtime.py dao/conversation_mapper.py service/conversation_service.py web/blueprints/robot_settings_bp.py public/admin/views/app2c/model_settings.html public/admin/views/app2c/robot_settings.html public/shared/views.json public/admin/index.html public/site/index.html)
cd "$root/$pkg"
mkdir -p /var/backups
backup=$(mktemp -d /var/backups/xiaowai-agent-XXXXXXXX)
existing=()
added=()
for f in "${files[@]}"; do
  if [[ -e "$f" ]]; then existing+=("$f"); else added+=("$f"); fi
done
tar -cpf "$backup/files.tar" "${existing[@]}"
printf '%s\n' "${added[@]}" > "$backup/added.txt"
changed=0
on_exit(){
  code=$?
  trap - EXIT
  if ((code != 0 && changed)); then
    echo "发布校验失败，恢复 $backup" >&2
    tar -xpf "$backup/files.tar"
    for f in "${added[@]}"; do rm -f -- "$f"; done
    systemctl restart "$unit"
  fi
  exit "$code"
}
trap on_exit EXIT
for f in "${files[@]}"; do
  src="$stage/$pkg/$f"
  if ! cmp -s "$src" "$f"; then
    tmp=$(mktemp "$(dirname "$f")/.agent-XXXXXXXX")
    if [[ -f "$f" ]]; then cp -p "$f" "$tmp"; else chmod 0644 "$tmp"; fi
    cat "$src" > "$tmp"
    changed=1
    mv -f "$tmp" "$f"
  fi
done
if ((changed)); then systemctl restart "$unit"; fi
for i in {1..45}; do health "$base" 2>/dev/null && break; sleep 1; done
for url in "$base" "$domain"; do
  health "$url"
  for path in flecket-models flecket-usage; do
    [[ $(curl -sS --max-time 10 -w '%{http_code}' -o /dev/null "$url/api/robot-settings/$path") == 401 ]]
  done
  [[ $(curl -sS --max-time 10 -X PUT -w '%{http_code}' -o /dev/null "$url/api/robot-settings/provider-key") == 401 ]]
  curl -fsS --max-time 15 "$url/static/views.json?page=app2c%2Frobot_settings.html" | python3 -c 'import sys,json;v=json.load(sys.stdin);assert "agent-provider" in v["app2c/robot_settings.html"] and "flecket-models" in v["app2c/model_settings.html"]'
done
if PYTHONPATH="$root/src" "$py" -c 'import asyncio;from deskbot_server.client.flecket_catalog import load_models;print("公开模型数",len(asyncio.run(load_models())))'; then :; else echo 'Flecket 公共模型查询失败，需检查上游网络。' >&2; fi
echo "Agent 设置已上线。备份 $backup"
REMOTE
