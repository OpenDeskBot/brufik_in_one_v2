# Security

请勿在公开 Issue 报告漏洞；请私信维护者并说明影响与复现步骤。

## 密钥与敏感文件

- 勿提交 `.env`、`data/.free_api_key`、`data/.builtin_password`
- `data/opendesk.db` 含用户账号与设备绑定信息，勿提交生产库
- `data/{device_id}/`（及历史 `data/device/`、`data/{device_id}_{pin}/`）含设备 session、记忆等人数据，已加入 `.gitignore`，勿提交
- 勿将 `hardware/firmware/deskbot_config.h` 中的真实 WiFi 密码 / 内网 IP 提交到公开仓库

## 网络暴露

- 默认绑定 `0.0.0.0`（`:9000` 设备链路与控制台）：公网暴露前请加防火墙、反向代理与 TLS
- 实时服务使用设备保存的上游密钥，或回退到服务端配置的 `FLECKET_API_KEY` / `MOSS_API_KEY`。环境变量中的密钥可能供多台设备使用。将其保存在服务端环境中，避免写入版本库和日志。

## 认证与隔离

- Web 控制台（`:9000`）：邮箱 + 密码注册登录；无默认账号、无邮件找回密码
- 生产请设置随机长字符串 `DESKBOT_WEB_SECRET_KEY`
- 启动发现、版本化表情包和官网固件下载对设备及浏览器公开。
- 普通模式允许未登记的新设备接入，首次连接保留密钥指纹。只适用于可信网络。公网开放前设置 `DESKBOT_DEVICE_AUTH=strict`，使用 HTTPS/WSS 并[预先登记设备公钥](docs/esp32_pb_protocol.md#3-设备登记与升级)。登记令牌仅限可信管理环境。转赠时持有实物且能读取确认码的人可以触发云端私人数据清除，请保管好设备。
- **Web / HTTP / 调试订阅**（受保护的设备 API、`/camera_view`、`/device_pipeline` 订阅侧）：须控制台登录会话或 `debug_token`（`/api/debug/ws_token` 签发）
- 本地联调脚本可读取 `data/.free_api_key`（若存在），不用于任何服务端鉴权
- 设备操作、定时任务、记忆、人脸数据按账号绑定的 `device_id` 隔离（`data/{device_id}/`）

## 自托管建议

- 定期轮换凭据（`DESKBOT_WEB_SECRET_KEY`、LLM Key）；限制 `:9000` 仅内网可达
- 备份 `data/opendesk.db` 与 `data/{device_id}/`（若需保留用户数据）
