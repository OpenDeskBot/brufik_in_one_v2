# 模型选择与开发者配置

2026-11-17，按 HTTP 服务工程 SOP v0.4-draft 的实现需求路径调整后台配置页面。

- `/robot-settings` 保留行为开关，将对话方式改为“模型选择”。本地组合展开 ASR、LLM、音色和动作识别设置；实时模型展开声音、人设、插话和摄像头设置。页面不展示 Agent 预设、服务器地址、API Key 或技术连接参数。
- `/model-settings` 在“开发者选项 → 模型配置”中提供 Agent 预设、地址、密钥和原有 ASR / LLM / TTS 配置与测试。页面上下文使用开发者权限，普通用户直接访问会返回首页。
- 两页共用原有设备配置接口和页面脚本；普通页面保存时只提交使用参数，保留连接信息。未调整数据库结构、设备协议或模型服务。

验证：

```bash
python3 tools/build_public.py
.venv/bin/pytest tests/test_conversation_settings.py tests/test_robot_settings.py tests/test_robot_settings_llm_cfg.py tests/test_robot_settings_tts_cfg.py tests/test_robot_settings_asr_cfg.py tests/test_app2c_pages.py -q -k 'not test_2c_home_embeds_live_camera_view_under_stage and not test_2c_home_integrates_robot_motion_preview'
.venv/bin/python tools/run_sop_browser.py
```

216 项配置及页面测试通过。隔离浏览器检查覆盖选择展开、连接字段隐藏、保存载荷过滤、已有地址和密钥保留、开发者入口、窄屏宽度及原有设备切换和导航行为；测试未调用真实模型服务或硬件。浏览器运行时通过 `PLAYWRIGHT_MODULE` 和 `CHROME_PATH` 指定本机已安装的浏览器依赖。

未改动的首页存在两项已有断言失败：`test_2c_home_embeds_live_camera_view_under_stage`（`CAMERA · LIVE` 文案）和 `test_2c_home_integrates_robot_motion_preview`（`.home-deck-actions` 样式），本次相关回归排除这两项。本地验证阶段未重启服务器。

随后经用户确认部署到既有云端服务：只更新本次 4 个页面与路由源文件，在服务器独立副本重建 3 个页面资源文件。切换前备份旧文件与 SQLite 数据库，候选应用检查通过后重启正式服务；健康检查与文件哈希验证通过，`.env`、`config.yaml` 保持不变。

公网复核：`/health` 返回 `{"status":"ok"}`，新页面静态壳可访问；新旧页面上下文接口匿名访问均返回 401。公网视图包确认普通页无地址和密钥输入，开发者页保留相应配置字段及新导航入口。未使用真实用户登录执行线上交互操作。
