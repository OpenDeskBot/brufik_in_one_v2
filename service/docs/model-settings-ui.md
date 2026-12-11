# 模型选择与开发者配置

- 用户在「机器人设置」选择 Flecket 或 MOSS Live，配置设备的 API Key、模型、音色、插话、摄像头和行为开关。
- 独立的「连接设置」页已移除。下方验证和部署记录对应当时的版本。
- 升级时会删除设备角色和两个实时服务的本地人设。设备继续使用已保存的连接和音色，Flecket 的基础指令由上游 Agent 提供。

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
