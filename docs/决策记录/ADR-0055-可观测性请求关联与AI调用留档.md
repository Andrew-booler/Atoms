# ADR-0055 可观测性三件事：请求可关联、AI 调用留档只存摘要、运行日志不入库

- 用途：定 2.0 线上排障的关联口径（request_id）、AI 调用留档的存储边界与保留期、运行日志的仓库准入规则
- 状态：有效
- 更新日期：2026-12-28
- 维护者：项目负责人
- 主题：安全与运维、工程与流程
- 来源：用户定案（2026-12-28，2.0 可观测性批次）；承接 [ADR-0047](ADR-0047-AI用量按调用记账.md) 的调用级记账口径与 [开发规范](../工程规范/开发规范.md) 的日志脱敏约定
- 复核节点：下一批次（前端展示 request_id、留档检索界面）

## 当时约束

- 用户报障时只有中文文案，没有可对齐的请求标识：中间件没有 request_id，错误体只有 `code/message/details`，日志行只有时间、logger 与等级。
- 生成链路失败日志只写异常类型名（如 `RuntimeError`），无法从日志反查是哪个用户、哪个项目、哪个构建、第几次尝试失败。
- 一份运行日志 `app/backend/logs/app_20261029.log` 曾被提交入库；只读核查确认其中含 1 个真实个人邮箱（126.com，6 处明文）、平台 user_id `1651048` 与角色 `admin`，另含 54 行 httpcore 头部调试转储；不含 JWT、Bearer、`access_token`、密码或 API key 明文，也不含数据库连接串。
- AI 调用只有 token 用量与阶段耗时，没有任何输入/输出线索，无法判断某次生成失败是提示词问题还是模型返回问题。
- 仓库不允许改写历史，也不能动生产凭据；本批次只做代码与门禁，不改平台配置、不轮换凭据。

## 决定

### 一、运行日志不入库，并加仓库级门禁

- 删除已入库的 `app/backend/logs/app_20261029.log`；`.gitignore` 在既有 `*.log` 之外补 `logs/`，覆盖任意层的日志目录（`setup_logging` 会在 `app/backend/logs/` 下按日写 `app_YYYYMMDD.log`）。
- `tests/security/test_repo_secrets.py` 增加三条门禁：已跟踪文件不得命中 `*.log` 或任意 `logs/` 目录；未跟踪但未被忽略的日志同样判失败（否则下一次 `git add -A` 会再入库）；`.gitignore` 必须同时保留 `*.log` 与 `logs/`。安全门禁 CI 已运行 `tests/security`，无需新增 workflow。
- 因为不改写历史，该日志仍留在历史提交里；本批次只保证工作树与后续提交不再包含它。凭据方面未发现可用令牌，无需轮换；后续若确认邮箱属于真实用户，由平台侧按隐私流程处理，不在本仓库操作。

### 二、请求可关联：request_id 贯穿响应头、错误体与日志

- 新增 `core/request_id.py`：入站 `x-request-id` / `x-mgx-request-id` 逐字复用；仅有时取 `traceparent` 的 trace-id（32 位十六进制）；都没有则自造 `req_<32 位十六进制>`。入站值只接受 `[A-Za-z0-9._:-]` 且 ≤128 字符，非法值丢弃并改用自造 ID。
- 纯 ASGI 中间件（不是 `BaseHTTPMiddleware`）作为最外层装配，回写响应头 `X-Request-ID`（下游已显式写过则不覆盖），CORS `expose_headers` 增加该头；413/429 等提前返回也带该头。
- 异常路径不重置 ContextVar：兜底 500 由 `ServerErrorMiddleware` 在本中间件之外生成，保留 ID 才能让错误体与日志对上同一次请求；正常返回时复位，避免串到后续请求。
- 统一错误体固定为 `{"code", "message", "request_id", "details"?}`；`request_id` 与响应头同值，未装配中间件时取占位符 `-`。字段为增补，不改动既有 code/message/details 语义。
- 日志侧用 LogRecord 工厂给每条记录挂 `request_id`（无请求时为 `-`），生产日志格式串引用 `%(request_id)s`；不依赖 handler 过滤器，pytest 的 caplog 与 uvicorn 的 handler 都不必单独装配。
- 生成链路失败日志改走 `_log_stage_failure`，统一带 `project_id / build_id / user_id / stage / attempt`、异常类型名与脱敏截断后的短消息；全供应商失败额外补 `providers=` 列表。questions/plan/outline/artifact 的 stage 名与阶段口径一致（questions 端点因无构建上下文，stage 记为 `questions`，build_id 为 `-`）。

### 三、AI 调用留档：默认只存摘要，全文按 build 开关

- 新表 `ai_call_records`（迁移 `d5e6f7a8b9c0`）：时间、`user_id`、`project_id`、`build_id`、`iteration_id`、`stage`、`provider`、`model`、`duration_ms`、`prompt/completion/total_tokens`、`error_code`、输入与输出各自的摘要 + sha256 + 原始长度、`tool_name` 与参数摘要、`full_text` 标志与 `input_full/output_full`。
- 默认只存摘要：摘要为脱敏后截断的 200 字，sha256 与长度按**原文**计算，便于判断两次调用输入是否一致；供应商未返回用量时 token 列留 NULL，不写 0。
- 全文开关按 build 粒度：`APP_AI_CALL_FULL_TEXT_BUILDS` 取 `*` 或逗号分隔的 build_id；未配置时一律关闭。打开时落库前仍复用 `core.log_redaction` 的既有规则，不因开关绕过脱敏。全文长度受 `redact_sensitive_text` 的 4000 字上限约束，这是刻意的降级而非遗漏。
- 保留期：`APP_AI_CALL_RETENTION_DAYS` 默认 30 天，非正值表示不自动清理；启动自检时按 `created_at` 删除过期行，失败只告警、不阻断启动。
- 采集沿用 `services/ai_usage` 的 ContextVar 形态：`_BuildStage` 进入时开采集、退出时一次性落库；调用点（`studio_ai._chat_turn` 与 mock provider）只提交原始文本与用量，摘要/哈希在采集时算完，不在内存里长期保留全文。留档失败只记 warning 并回滚，不影响生成主流程。

## 理由

- 只加 request_id 不够：用户报障说“刚才失败了”，没有 ID 就无法在一堆日志里定位；只加日志字段也不够，错误体里拿不到 ID 同样对不上。
- 生成失败日志缺 user/build 时，线上只能靠时间戳猜；补上定位字段后可直接按用户或构建过滤。
- 留档默认只存摘要，是把“能不能复核”与“会不会把用户内容长期堆在库里”分开：摘要+哈希足以判断是否同一输入、是否同一输出，全文只在明确排障的构建上短期打开。
- 保留期与启动清理让表有明确上界，避免可观测性表变成新的存储黑洞。

## 放弃的替代方案

- 让错误体只带 code、靠前端拼 request_id：前端本批次不展示，字段缺失就无法消费。
- 用 `BaseHTTPMiddleware` 承载 request_id：下游任务上下文传播依赖实现细节，异常路径更难保证一致。
- 留档默认存全文、靠后续清理兜底：用户需求文本与产物长期落库，隐私面与容量都不可控。
- 留档只存 token 用量（复用 `ai_usage_records`）：无法回答“这次为什么失败”，等于没留档。
- 为日志文件单独写一个 CI job：现有安全门禁已运行 `tests/security`，加测试即可覆盖，不必新增流水线。

## 影响与代价

- 错误体多一个必填字段，所有精确比对错误体全集的测试需要同步（已改为断言字段集合与 request_id 一致性，未放宽 code/message 断言）。
- 日志格式串变化，历史日志与新日志的格式不同；按行 grep 需同时兼容有无 `[request_id]` 段。
- 每次阶段结束多一次留档写入与提交；`ai_call_records` 需要按保留期清理，运维需关注表大小。
- mock provider 没有真实用量与全文，留档行 token/全文为空是预期行为，不是漏采。

## 验收方式

- 单元：`tests/unit/core/test_request_id.py`（解析优先级、非法值、回写头、ContextVar 复位、日志注入、错误体与响应头同值）；`tests/unit/services/test_ai_call_archive.py`（摘要截断/哈希/长度、脱敏、全文开关、保留期解析、token 留 NULL）；`tests/unit/routers/test_studio.py`（失败日志定位字段、留档/用量落库失败降级）；`tests/unit/models/test_ai_call_records.py`（表结构契约）。
- 集成（真实 PostgreSQL，AI 边界为 mock provider）：`tests/integration/test_error_contract.py`、`tests/integration/test_ai_call_archive.py`（默认不存全文、开关开启存脱敏全文、保留期清理、清理关闭）。
- 迁移：`alembic upgrade head` / `downgrade c3e4f5a6b7d8` / 再 `upgrade head` 在临时库通过。
- 仓库门禁：`tests/security/test_repo_secrets.py` 新增三条日志用例通过；`python scripts/check_docs.py --strict` 通过。
- 具体执行结果与原始输出见验证记录。

## 替代与作废

- 细化 [ADR-0047](ADR-0047-AI用量按调用记账.md)：在阶段级用量之外增加调用级留档（摘要/哈希/工具参数），不改其“按调用记账、模拟不伪造数字”的结论。
- 与 [ADR-0050](ADR-0050-2.0不接受旧产物与启动隔离.md) 无冲突：启动清理只删除过期留档行，不触碰旧产物与启动隔离。
- 无作废条目。
