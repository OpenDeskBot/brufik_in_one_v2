# 设备数据归属整改记录

日期：2026-11-18。范围：`service/` 云端服务；采用本项目既有 FastAPI、SQLite、SQLAlchemy Core、直接 SQL DAO 和启动迁移机制，工程约定沿用 HTTP 服务 SOP v0.4-draft。

## 规则与实现

账号只拥有设备；设备拥有记忆、提醒、人脸/声纹档案、对话、剧情运行状态、媒体、米家授权及设备目录中的人物记录。人物名字、`person_id` 和对话角色不等于账号所有权，不用它们跨设备找数据。默认模板、共享素材和模型进程属于服务公共资源。

- `devices` 允许所有者为空，以表达未绑定设备；首次连接或首次产生业务数据登记设备身份，不绑定虚构账号。
- 解绑保留设备行、配置、数据和文件；重新绑定原子更新所有者，竞争绑定只有一个账号成功。清除数据与解绑是两个独立操作。
- 7 张业务表强制引用 `devices.device_id`，消息引用设备会话；提醒只能关联同设备会话。每条服务数据库连接启用外键。删除账号只解除所有权；有业务数据时不能直接删除设备。
- 记忆、档案及提醒的读写必须传入设备范围；资源 ID 的 SQL 查询和修改同时限定 `device_id`，不能借同一账号持有两台设备而跨设备操作。
- 重置设备编号时，外键同步更新业务表，并迁移新旧设备文件目录；发生错误时回滚数据库及已移动目录。目录重名时拒绝覆盖。
- HTTP 每次请求按当前所有权鉴权。调试 WebSocket 每次发送前重查所有权和账号有效性，解绑/换绑后旧订阅停止发送。

## 旧库迁移与部署

启动迁移在开放业务前执行 `migrate_device_ownership()`。新库直接建带约束的表；已有库按需重建相关表，保留主键、内容、附加列、自定义索引和触发器，随后运行 `PRAGMA foreign_key_check`，重复启动不重复变更。

历史上已有设备业务数据、却缺少设备记录的情况，会补建所有者为空的设备身份，不推断原账号。提醒引用的会话已不存在时，只解除失效的会话引用，保留提醒内容和设备归属，并记录数量。空/非法设备编号、跨设备会话引用、孤儿消息或其他无效关联会中止本次归属迁移并回滚，不能把未知归属的数据随意分给账号。

本次按用户明确要求直接升级正式数据库，不另存旧库备份。先验证临时候选数据与应用，随后停止正式进程和调度器，在同一 SQLite 文件中事务迁移、替换旧表，再启动新版。迁移未通过时先核实错误中的表和归属，不能绕过外键继续运行；旧版解绑逻辑不兼容新版设备身份语义。

已于 2026-11-18 完成云端正式上线：安装 24 个源文件，正式数据库原地升级，未另留旧库备份。账号和所有已有业务记录完整保留；为历史数据补建 4 条未绑定设备身份。环境配置与凭证不变，服务重启与公网健康检查通过。正式接口完成 96 次所有权/匿名访问校验，实际数据库连接拒绝孤儿数据，启动未发现异常，已观察到 Flecket 设备重连。详情见 [正式上线验证记录](device-ownership-deployment-2026-11-18.json)。

## 验证

专项测试 `tests/test_device_ownership.py` 覆盖：缺少设备范围、同账号多设备隔离、直接 SQL 拒绝孤儿数据、跨设备提醒会话、解绑/重绑、删除账号保留设备、编号同步迁移、旧库数据保留/重复执行/失败回滚、调试订阅撤权、控制台换绑权限及并发绑定。

在 `service/` 执行：

```bash
.venv/bin/ruff check src
.venv/bin/pytest tests/test_device_ownership.py tests/test_memory_store.py tests/test_face_profiles_store.py tests/test_voiceprint_service.py tests/test_session_store.py tests/test_scheduled_task.py tests/test_auth.py tests/test_device_clear_data.py tests/test_quest_service.py tests/test_quest_db_migration.py tests/test_controller_auth.py tests/test_device_data.py tests/test_pb_and_camera.py -q
```

本地 `data/opendesk.db` 使用 SQLite 只读连接备份到临时库后，执行两次完整 `init_database()`：7 张业务表的记录数不变，外键检查无错误。副本中有 2 条提醒引用已删除会话，已按上述规则解除失效引用；原数据库不变。

扩大回归中发现既有 `test_published_settings_include_flecket_and_mutable_resources_are_not_cached` 仍要求已移除的 `local` 对话选项；HEAD 中的页面也没有该选项。这一页面旧断言与设备数据归属无关，保留原测试并单独记录，不将其误报为通过。

最终扩大回归：上述核心用例加设备顶栏/诊断、Agent 工具、Flecket、系统事件、上下文、人物记录、剧情、媒体、识别快照和 HTTP 权限，共 **383 项通过，1 项已知旧页面断言排除**。排除项即上一段记录的 `local` 选项旧断言，没有新增忽略标记。`ruff check src`、新增专项测试静态检查、Python 编译及 `git diff --check` 均通过。

回归时同步修正了旧测试准备：直接写业务表前先登记测试设备；提醒使用真实同设备会话；人脸删除测试使用互不相同的向量；移除过时的 PIN 路径参数；离线设备列表测试显式提供空的实时状态。测试替身不关闭数据库外键。
