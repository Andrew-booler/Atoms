 # Atoms Studio 后续路线图

> 本路线图记录执行与隔离层（Phase 1）落地之后的分阶段方向。各阶段为用户认可的演进方向，未承诺排期；当前 Phase 1–4、10、13、16、17 已完成，Phase 6、7、11、12 完成首期，Phase 5 已完成（仅本地验证；真实模型端到端未验证，角色/多 Agent/checkpoint 开关默认关闭），Phase 8/9/14/15 未实施或暂缓，Phase 18 已完成（范围 1–8）。Phase 17 仅完成本地验证，未部署生产。Phase 19（行为验收与版本门禁）与 Phase 20（运行修复回路与代码级编辑）于 2026-12-16 追加，均**未开始**，Phase 19 为下一轮首位；Phase 5 代码已完成但生产未启用，生产启用排在 Phase 19/20 之后。Phase 21（产物工作区与版本快照）于 2026-12-25 追加，**仅完成设计、未实施**，方向为“工作区目录树是唯一事实来源、版本是不可变快照、数据库只存目录与审计、Git 只做可导出审计副本”。同日产品决策把当前版本定格为 **release 1.x**，后续直接开发 **Atoms 2.0（不向后兼容、不迁移旧数据）**，新增 Phase 22；Phase 21 的 M0–M5/B1/B2/B4 仅保留给 1.x 维护线，2.0 走 Phase 22 的 N0–N5。实施过程、验证结果与遗留风险见 [2026 年第 51 周实施记录](实施记录/2026-W51.md)。
>
> 参考来源：Atoms 官网 atomsai.com 与帮助中心 help.atoms.dev 的 Agent 协作、集成、代码编辑、发布等文档。

## 阶段总览

> Point 估算采用 Fibonacci 敏捷故事点，基于 1 名开发者、无重大阻塞的假设。时间为粗略区间，仅供量级参考，不构成承诺。
> Point 对照：1(<1天) 2(1-2天) 3(2-3天) 5(约1周) 8(1-2周) 13(2-3周) 21(3-5周) 34(5周+)。

| Phase | 名称 | 核心目标（2-3 句） | Point | 粗略时间 | 依赖 | 状态 |
|---|---|---|---|---|---|---|
| 1 | 执行与隔离层 | 把 Provider 产出的 HTML 放进 Docker 沙箱实际运行，返回 `preview_url` 替代 iframe srcDoc。建立端口分配、容器生命周期、超时回收的执行服务。 | 13 | 2-3 周 | 无 | ✅ 已完成 |
| 2 | 多轮迭代回路 | 让用户基于已有产物提修改意见，系统把当前 artifact_html 连同意见一起发给 Provider 生成新版本。建立"看产物→提意见→出新版本"的迭代闭环。 | 5 | 约 1 周 | Phase 1 | ✅ 已完成 |
| 3 | 代码编辑器 | 前端嵌入 Monaco/CodeMirror，允许直接编辑 artifact 源码，保存后重跑预览。支持文件树、编辑会话、Diff 对比。 | 8 | 1-2 周 | Phase 1 | ✅ 已完成 |
| 4 | 真实 AI Provider | 替换 MockOutputProvider，接入真实大模型生成 Plan/Outline/HTML。保持响应契约不变，确保上层流程不受影响。 | 8 | 1-2 周 | Phase 2 或 Phase 3 | ✅ 已完成 |
| 5 | 多 Agent 协作 | 引入角色体系（Team Leader/PM/Architect/Engineer 等）和 Team Mode，实现 Agent 间交接、提问卡、计划卡审批。把单轮生成升级为团队协作。 | 21 | 3-5 周 | Phase 4 | 已完成（仅本地验证；真实模型端到端未验证） |
| 6 | 工具与集成框架 | 建立工具注册表，支持内置工具、MCP、外部连接器三种来源，Agent 可发现并调用工具。定义统一的执行与权限模型。 | 21 | 3-5 周 | Phase 4（或 Phase 5） | 进行中（首期 + function-calling 只读闭环 + 用户级开关已完成） |
| 7 | 安全扫描与质量门禁 | 作为内置工具实现安全扫描，构建后/发布前自动检测密钥泄漏、XSS、权限风险，出报告并支持阻断或带风险发布。 | 8 | 1-2 周 | Phase 1, Phase 6 | 已完成首期 |
| 8 | 生产预览通道 | 通过反向代理/子域名把沙箱端口安全暴露给远程用户，解决 127.0.0.1 仅本机可访问的问题。 | 8 | 1-2 周 | Phase 1 | 暂缓（跳过） |
| 9 | 发布与部署 | 一键发布到公开 URL，支持自定义域名、暂停/下线、版本回滚、自托管导出。把预览产物变成可对外的正式站点。 | 13 | 2-3 周 | Phase 8, Phase 7 | 暂缓（连带于 Phase 8） |
| 10 | 构建终端与实时反馈 | 预览区旁实时展示构建 stdout/stderr、文件创建、错误日志，让用户看到 Agent 实际在做什么。 | 5 | 约 1 周 | Phase 1 | 已完成 |
| 11 | 知识库与工作区上下文 | 工作区级持久 system prompt + 知识库（RAG）+ 文件引用，所有对话继承上下文，提升生成质量与一致性。 | 13 | 2-3 周 | Phase 4 | 已完成首期 |
| 12 | 消息队列与任务编排 | Agent 工作中用户可排队后续指令，支持重排、编辑、暂停/恢复，不打断当前任务。 | 5 | 约 1 周 | Phase 5（或 Phase 4） | 已完成首期 |
| 13 | 用户自选 AI API（能力扩展） | 用户/工作区级配置自己的 base_url + key + model，预设主流 OpenAI 兼容厂商；密钥加密存储、不落日志。 | 8 | 1-2 周 | Phase 4 | 已完成 |
| 14 | 动态后端 / 前后端分离（能力扩展） | 支持生成带后端逻辑的应用（Node/FastAPI），产物有 API + 状态；沙箱扩展为可运行进程 + 出站隔离。 | 21 | 3-5 周 | Phase 1（沙箱扩展） | 方向已确认 |
| 15 | 多语言 / 多文件项目（能力扩展） | 单文件 HTML → 多文件项目 + 构建流水线（React/Vue 等），含文件树、依赖安装、构建、产物托管闭环。 | 34 | 5 周+ | Phase 1 + Phase 14 | 方向已确认 |
| 16 | 统一业务异常体系（横切加固） | 建立业务异常基类与分级、错误码-消息映射、全局异常处理器；对外统一返回 `ErrorResponse{code, message, details?}` 而非裸状态码；日志脱敏。牵动 API 错误响应契约与现有测试。 | 5 | 约 1 周 | 无（建议 P0 前置，可早于 Phase 5） | 已完成 |
| 17 | 认证与多用户数据隔离（横切加固） | 登录与会话、数据按 `user_id` 归属、查询强制过滤、历史 `studio-shared` 数据迁移回填、越权访问测试、前后端联调。解决共享账号与数据串用风险。 | 13 | 2-3 周 | 无；建议紧接 Phase 16、早于 Phase 5 | 已完成（仅本地验证） |
| 18 | 多版本迭代稳定性（核心链路加固） | 引入 Iteration（变更单）语义层与 feature 契约，统一主输入框与预览区“修改意见”为 `/changes` 入口；通过上下文分层与预算、生成模式区分、功能覆盖检查，保证新需求迭代时旧功能不被静默丢弃、修改意见可追溯、旧版本可解释、token 增长受控。 | 13 | 2-3 周 | Phase 2/3/4（复用 Phase 11 的 BM25 检索） | 已完成（范围 1–8 + 迭代链路加固） |
| 19 | 行为验收与版本门禁 | 把用户修改意见转成 1–5 条可执行断言，在 Phase 1 沙箱的真实 `preview_url` 上用内嵌 Playwright 执行；通过才推进 `current_version`，失败返回 409 并以草稿态保留。补齐 Phase 7/18/10/5/6 都不覆盖的“产物运行后行为是否正确”。 | 13 | 2-3 周 | Phase 1、Phase 18 | 未开始（下一轮首位） |
| 20 | 运行修复回路与代码级编辑 | 把验收失败证据回注生成链路，形成“观察→定位→修复→复验”的受限循环；补样式/脚本的定向编辑通道，替代当前“纯 CSS/JS 只能整页重做”。 | 13 | 2-3 周 | Phase 19 | 第二批已完成（仅本地验证；零真实 AI） |
| 21 | 产物工作区与版本快照 | 把产物内容从数据库文本列迁到持久工作区目录；版本=目录的不可变快照；数据库只存版本目录、指针与审计；Git 只做可导出审计副本。先生成单文件、后扩多文件。 | 13 | 2-3 周 | Phase 1、Phase 18、Phase 19 | 仅完成设计，未实施（迁移路径仅供 1.x） |
| 22 | Atoms 2.0（不兼容重建） | 当前版本定格 release 1.x，直接开发不向后兼容的 2.0：全新数据库、工作区与部署，不迁移 1.x 项目/版本/正文；目录树+快照从第一天生效，删除六步列迁移。 | 13 | 2-3 周 | Phase 21（设计复用） | 仅完成设计与分批，未实施 |

**合计：约 261 points，约 44-61 周（单人）。** 其中主线 Phase 1-12 约 128 points、多版本迭代稳定性 Phase 18 约 13 points、行为验收与版本门禁 Phase 19 约 13 points、运行修复回路 Phase 20 约 13 points、产物工作区与版本快照 Phase 21 约 13 points、能力扩展 Phase 13-15 约 63 points、横切加固 Phase 16 约 5 points、认证与多用户隔离 Phase 17 约 13 points。多人并行可压缩，核心链路（1→2→4→18→19→20→5→6）不可压缩；能力扩展（13→14→15）相对独立、可与主线并行推进；Phase 16/17/18/19/20/21 编号追加在末尾，**建议实施时点前置到 Phase 5 之前**，其中 Phase 18 已完成、Phase 19 为下一轮首位。

## 项目痛点归并与落位

> 来源：逐条提取 [项目说明](项目说明.md) §二「未完成 / 关键横切缺口」与 §三「后续扩展与优先级判断」，并对照 [需求说明](需求说明.md) §1/§2/§5/§6。归并去重后得 16 条待排期/待办项，另列 6 条已覆盖项。实施与验证过程见 [实施记录](实施记录/2026-W45.md)。

| # | 痛点（归并去重） | 出处（文件·章节） | 现状判定 | 落位（Phase / 横切） |
|---|---|---|---|---|
| P1 | 多用户数据隔离缺失：studio 路由共享 `studio-shared` 数据，未按 `user_id` 过滤 | 项目说明 §二「关键横切缺口」；需求说明 §1 | **已解决** | Phase 17（与登录/会话合并实施） |
| P2 | 服务端速率限制缺失（auth 防暴力破解、artifact/build 防 DoS） | 项目说明 §二；本文件 NFR P0 | **已解决**（生成类接口令牌桶） | 横切 P0，已实施 |
| P3 | 请求体大小限制缺失（`artifact_html` 无上限） | 项目说明 §二；本文件 NFR P0 | **已解决**（413 `PAYLOAD_TOO_LARGE`） | 横切 P0，已实施 |
| P4 | CORS 未收紧（`allow_origin_regex=".*"` + 凭据） | 项目说明 §二；本文件 NFR P0 | **已解决**（环境变量白名单） | 横切 P0，已实施 |
| P5 | AI 密钥轮换缺失 | 项目说明 §二；本文件 NFR P1「密钥管理」 | 待解决 | 横切 P1，Phase 16 或 Phase 5 前 |
| P6 | AI token 用量与成本追踪缺失 | 项目说明 §二 | **部分解决**（应用内用量落库 + 聚合 + 设置页展示；配额/计费未做） | Phase 9a「成本追踪」 |
| P7 | CI 流水线缺失（无 `.github/workflows`） | 项目说明 §二；本文件「代码质量门禁」P1 | 待解决 | 横切 P0/P1，先建骨架 |
| P8 | 后端 lint/format 缺失（无 ruff/black 配置） | 项目说明 §二；门禁 P0 | **已解决**（ruff 已配置） | 横切 P0，已实施 |
| P9 | 后端类型检查缺失（无 mypy 配置） | 项目说明 §二；门禁 P1 | 待解决 | 横切 P1，Phase 5 前 |
| P10 | 覆盖率阈值门禁缺失（`.coveragerc` 无 `fail_under`） | 项目说明 §二；门禁 P0 | **已解决**（阈值 75%） | 横切 P0，已实施 |
| P11 | Phase 5–12 未实施（多 Agent/工具框架/安全扫描/生产预览/发布/终端/知识库/队列） | 项目说明 §二「未完成」 | 待排期（方向已确认） | 既有 Phase 5–12 |
| P12 | 无登录/认证/租户体系（共享账号、无登录入口） | 需求说明 §1「产品目标和边界」、阅读背景 | **已解决** | Phase 17（与 P1 多用户隔离合并实施；不含角色/租户后台） |
| P13 | 错误协议只回 HTTP 状态码 + 固定文案（422/404/502/500），用户看不懂 | 需求说明 §5「当前规则与限制·错误协议」 | 待解决 | **Phase 16** 统一业务异常体系 |
| P14 | 后端无自动化测试入口（文档记 18 条设计用例未建立） | 需求说明 §6「验证与追溯」；后端测试计划 §5-P3 | **已解决**（后端测试体系已建立） | 已覆盖 |
| P15 | 多版本迭代不稳定：主输入框的新需求不带旧产物 HTML、旧需求与旧计划；预览区“修改意见”只带旧产物 HTML，`revision_note` 不落库，且无新旧功能对比 | 本轮需求梳理 | **部分解决**（Phase 18 范围 1–6 已落地；范围 7–8 待做） | **Phase 18**（实施中） |
| P16 | 生成产物无运行验收：产物“看起来改了、跑起来没改”无法判定；`current_version` 在保存后直接推进，用户可能拿到未验证版本 | 2026-12-16 需求梳理；Phase 7/18/10/5/6 能力边界核对 | 待解决（仅有规划文档） | **Phase 19**（下一轮首位）+ **Phase 20**（失败回注与定向修复） |

### 已覆盖 / 已完成的痛点（不重复排期）

| 痛点 | 出处 | 结论 |
|---|---|---|
| 沙箱资源隔离（只读挂载、`--cap-drop=ALL`、CPU/内存/PID 限额） | 项目说明 §一、§二；本文件 NFR P0 | ✅ 已完成（Phase 1） |
| 产物脱离主站同源渲染（iframe `srcDoc` → 沙箱 `preview_url`） | 项目说明 §一 | ✅ 已完成（Phase 1） |
| 孤儿沙箱容器 / 工作区回收 | 本文件 NFR P2「孤儿资源回收」 | ✅ 已覆盖（Phase 1 回收器 + 兜底守卫） |
| 三阶段编排 + 产物校验（错误可独立定位） | 项目说明 §一「关键取舍」 | ✅ 已完成（Phase 1–4） |
| 真实 AI 接入 + 限流指数退避 | 项目说明 §一、§二 | ✅ 已完成（Phase 4） |
| 单镜像部署（Fly.io + Docker DinD） | 项目说明 §二/§三；需求说明 §2「部署仍为占位」 | ⚠️ 部署配置保留（`Dockerfile` + `fly.toml`，app `atoms-services`、区域 `sin`），自动部署流水线（`.github/workflows/fly-deploy.yml`）已停用移除；产品内 `/deploy` 页面仍是占位（发布能力未实现） |

## Phase 顺序评估与调整说明

**结论**：
1. **现有 Phase 1–18 一律不重排（有意保持不动）**。多篇文档按数字引用 Phase（项目说明「Phase 1–4 / Phase 5–12」、[执行与隔离层设计](执行与隔离层设计.md) Phase 1、后端测试计划等），重排会造成大量悬空引用与文档漂移。
2. **新增 Phase 17（认证与多用户数据隔离）**，编号追加在末尾；按 2026-11-04 决策，登录/认证与多用户数据隔离合并为同一件事，不再作为两个独立事项。
3. **Phase 16、Phase 17、Phase 18、Phase 19 与 Phase 20 均建议实施时点前置到 Phase 5 之前**——编号顺序与实施时点解耦，从根本上规避重编号冲突。具体落地顺序见「实现顺序与实施时点」。
4. 除 Phase 18/19/20 外，其余痛点全部落入既有 Phase 或横切 NFR 表，不新增其它 Phase 编号。
5. **新增 Phase 18（多版本迭代稳定性）**，编号追加在末尾；按 2026-12-08 决策，实施时点前置到 Phase 5 之前，作为下一轮首位。
6. **新增 Phase 19（行为验收与版本门禁）**，编号追加在末尾；按 2026-12-16 决策，作为下一轮首位，实施时点前置于 Phase 5（生产启用）。
7. **新增 Phase 20（运行修复回路与代码级编辑）**，编号追加在末尾；依赖 Phase 19，紧随其后，仍前置于 Phase 5（生产启用）。
8. Phase 1–18 的编号与既有决策不变；Phase 19/20 只新增验收、门禁与修复能力，不推翻 Phase 2/3/4/18 的链路。
9. **新增 Phase 21（产物工作区与版本快照）**，编号追加在末尾；按 2026-12-25 决策，事实来源从数据库文本列改为工作区目录树，版本为不可变快照，Git 退为可选导出审计；分七批（B0–B6）实施、每批可用开关回滚，B0–B4 不改变用户可见行为。

**紧迫度与用户体验影响评估**：

| 候选项 | 紧迫度 | 用户体验影响 | 结论 |
|---|---|---|---|
| 统一业务异常体系（Phase 16） | 高（对外前必须，错误不可读直接损可用性） | 高（用户只看到裸错误码） | 前置，P0，最先做 |
| 认证与多用户数据隔离（Phase 17） | 高（对外/多用户前必须，数据串用属事故级风险） | 高（实施前无登录入口，任何人可见全部数据） | 已完成，仅本地验证 |
| P0 横切（限流/请求体/CORS/lint/覆盖率门禁） | 高（原定 Phase 1 同期，已逾期） | 中（安全与稳定性，非直接可见） | 与 Phase 16 同期补 |
| Phase 5 多 Agent、Phase 6 工具框架 | 中（依赖已满足） | 高（产品差异化） | Phase 5 排在 Phase 19/20 之后（生产启用），Phase 6 顺延 |
| 行为验收与版本门禁（Phase 19） | 高（主链路正确性门禁；产物未验证就推进版本） | 高（用户会拿到“看起来改了、跑起来没改”的版本） | 新增 Phase 19，前置为下一轮首位 |
| 运行修复回路与代码级编辑（Phase 20） | 中高（承接验收失败，减少整页重做的浪费） | 中（提高修复成功率与改动精度） | 新增 Phase 20，紧随 Phase 19 |
| Phase 13–15 能力扩展 | 中低（相对独立） | 高（长期价值） | 保持原序，可并行 |
| 多版本迭代稳定性（Phase 18） | 高（主路径高频缺陷，旧功能静默丢失直接损可用性） | 高（每次提出新需求都可能丢旧功能） | 新增 Phase 18 并前置实施；当前进行中 |

**有意保持不动的顺序**：Phase 2 优先于 Phase 3（既有理由不变）；Phase 10 可纳入 Phase 1 一并做的提示不变；Phase 6 可从 Phase 5 提前到 Phase 4 的弹性不变。

### Phase 18 追加与排期

- **定位**：多版本迭代稳定性是现有主路径（主输入框 + 预览区“修改意见”）的质量缺陷，不修则用户每次提出新需求都可能静默丢失旧功能；按 2026-12-08 决策新增 Phase 18，编号追加在末尾以保持既有引用稳定。
- **为何不并入现有阶段**：Phase 2 已完成，只覆盖“带旧产物 HTML 再生成”的基础闭环；Phase 5 是 21 points 的多 Agent 大工程，体量与目标都不同。Phase 18 涉及版本表、生成链路、上下文组装与前端版本详情，独立成阶段便于明确验收、控制范围与回滚。
- **排期**：下一轮首位，前置于 Phase 5；Phase 5 顺延为其次。理由与验收见 Phase 18「排期与理由」。
- **不重排**：Phase 1–17 的编号与依赖不变；Phase 18 只新增版本与上下文语义，不推翻 Phase 2/3/4 的链路。

### Phase 19/20 追加与排期

- **定位**：1–18 没有任何 Phase 覆盖“可执行行为验收 + 版本门禁”。产物保存成功不等于行为正确；当前 `current_version` 在保存后直接推进，用户可能拿到“看起来改了、跑起来没改”的版本。
- **为何不并入 Phase 18**：Phase 18 已完成（范围 1–8），其功能合同是 Outline 描述级 diff，不读 DOM；把运行验收塞进已完成阶段会破坏其验收边界与回滚粒度。Phase 19/20 编号追加在末尾，保持 1–18 的编号与既有决策不变。
- **排期**：Phase 19 为下一轮首位，Phase 20 紧随其后；两者都在 Phase 5（生产启用）之前，实际落地顺序为 `18 → 19 → 20 → 5（生产启用）→ 6`。
- **不重排**：Phase 1–18 的编号与依赖不变；Phase 19/20 只新增验收、门禁与修复能力，不推翻 Phase 2/3/4/18 的链路。

### 2026-12-16 决策记录：可执行行为验收与版本门禁

1. **拆两个 Phase**：Phase 19 行为验收与版本门禁（P0，13 points，2–3 周）；Phase 20 运行修复回路与代码级编辑（13 points，2–3 周）。不扩展 Phase 18，编号追加，不重排 1–18。
2. **验收执行器选型**：后端内嵌 Playwright（Python），在 Phase 1 沙箱的真实 `preview_url` 上跑无头浏览器；**不使用 iframe 展示页做验收**。接受镜像变大与内存上升的代价，但必须把执行器与主站进程隔离，并限制并发、超时与出站。
3. **沙箱不可用**：验收状态记 `unverified`，**阻断并要求用户确认**，不能当作通过；`revision` / `feature` 变更默认不可直接发布。
4. **术语**：统一使用“验收门禁 / 版本门禁”，并明确它只决定项目 `current_version` 是否推进，**不是 Phase 9 的公网发布**。
5. **测试规则例外**：测试策略与开发规范中“不评估生成质量/语义/需求满足度”“不另设端到端测试层级”保持有效，但增加例外——用户明确要求的行为必须被验证，且该验证是产品运行门禁，不是第三个测试层级。

## 实现顺序与实施时点

**建议落地顺序（按紧迫度与用户影响，而非 Phase 编号）**：

| 顺序 | 内容 | 对应 Phase | 建议时点 | 前置依赖 | 理由 / 状态 |
|---|---|---|---|---|---|
| 1 | 执行与隔离层（Docker 沙箱 + `preview_url`） | Phase 1 | 已完成 | 无 | 所有预览、构建终端与动态后端能力的底座，已落地 |
| 2 | 多轮迭代回路（按修改意见生成新版本） | Phase 2 | 已完成 | Phase 1 | 已落地；真实模式下的上下文改稿在 Phase 4 后生效 |
| 3 | 代码编辑器（CodeMirror，源码编辑保存为新版本） | Phase 3 | 已完成 | Phase 1 | 已落地；文件树/Diff/编辑会话留待后续扩展 |
| 4 | 真实 AI Provider（多供应商主备 + 示例短路） | Phase 4 | 已完成 | Phase 2 或 Phase 3 | 已落地；供应商主备、降级与示例短路已实现 |
| 5 | 统一业务异常体系（`ErrorResponse{code,message,details?}`） | Phase 16 | 已完成 | 无 | 错误可读性直接决定可用性 |
| 6 | 认证与多用户数据隔离（登录/会话 + `user_id` 过滤） | Phase 17 | 已完成（仅本地验证） | 无（依赖 Phase 16 的错误契约） | 共享账号与数据串用属事故级风险 |
| 7 | P0 横切补强（限流、请求体上限、CORS 收紧、lint/覆盖率门禁） | 横切 NFR（非 Phase） | 已完成（仅本地验证） | Phase 16（共用异常与路由改造面） | 安全稳定底线，原定 Phase 1 同期、已逾期；429/413、CORS 白名单、安全响应头、ruff 与 75% 覆盖率门禁已落地 |
| 8 | 多版本迭代稳定性（Iteration 语义层 + `/changes` 统一入口 + 上下文分层 + 功能契约 + 版本详情/回填） | Phase 18 | 已完成（范围 1–8 + 迭代链路加固） | Phase 2/3/4；可复用 Phase 11 的 BM25 检索 | 已落地范围 1–8：Iteration 与版本扩展、`/changes`、L0–L3 上下文预算、Outline 补丁/分节替换、功能契约、版本详情与历史回填；批次 9 补齐父功能合同、失败重试与发布阻断；下一轮进入 Phase 19 |
| 9 | 行为验收与版本门禁（断言推导 + 内嵌 Playwright 执行 + 验收报告 + 409 门禁） | Phase 19 | 下一轮首位 | Phase 1、Phase 18 | 产物未验证就推进版本是主链路正确性缺陷；不依赖 Phase 5/6/8/9 |
| 10 | 运行修复回路与代码级编辑（失败证据回注 + 定向修复 + 复验 + 回归断言沉淀） | Phase 20 | Phase 19 之后 | Phase 19 | 承接验收失败，减少整页重做与无效生成 |
| 11 | 多 Agent 协作（角色体系 + 编排器 + 交接/审批 + @mention 指派 + checkpoint 恢复） | Phase 5 | Phase 19/20 之后（生产启用） | Phase 4 | 代码已完成、开关默认关闭；先用验收门禁保证产物行为，再启用生产链路 |
| 12 | 工具与集成框架（内置工具、MCP、外部连接器） | Phase 6 | Phase 5 之后（生产启用；可提前做内置工具） | Phase 4（或 Phase 5） | 多 Agent 需要工具才能落地；先内置后扩展 |
| 13 | 安全扫描与质量门禁（密钥泄漏、XSS、权限风险） | Phase 7 | 已完成首期 | Phase 1、Phase 6 | 扫描纯函数、`security_scan` 内置工具与仓库/沙箱门禁已落地；Phase 9 发布 UI 与阻断交互未接 |
| 14 | 生产预览通道（子域名/反代暴露沙箱） | Phase 8 | 暂缓 | Phase 1 | 需域名 + DNS/反向代理等外部资源，当前不具备；见下方恢复条件 |
| 15 | 发布与部署（公开 URL、自定义域名、回滚、自托管导出） | Phase 9 | 暂缓（连带于 Phase 8） | Phase 8、Phase 7 | 依赖生产预览通道；Phase 8 暂缓则本项无法独立开工 |
| 16 | 构建终端与实时反馈（stdout/stderr、文件创建、错误日志） | Phase 10 | 已完成 | Phase 1 | 只依赖沙箱与任务执行；SSE 事件流、构建终端面板与刷新回看已落地 |
| 17 | 知识库与工作区上下文（持久 prompt + RAG + 文件引用） | Phase 11 | 已完成首期 | Phase 4 | 工作区说明、知识条目 CRUD、确定性 BM25 Top-5 注入、产物摘要引用已落地；向量库与文件解析未做 |
| 18 | 消息队列与任务编排（排队、重排、暂停/恢复） | Phase 12 | 已完成首期 | Phase 5（或 Phase 4） | 单实例进程内队列 + DB 持久化已落地；优先级抢占、跨实例共享、前端拖拽 UI 未做 |
| 19 | 用户自选 AI API（工作区级 base_url + key + model） | Phase 13 | 已完成 | Phase 4 | 与供应商层相邻、体量可控；加密存储、掩码、连接测试、优先级与回退、设置页区块已落地 |
| 20 | 动态后端 / 前后端分离（Node/FastAPI 产物 + 出站隔离） | Phase 14 | 待做 | Phase 1（沙箱扩展） | 高风险高成本，需先有安全扫描与沙箱扩展基础 |
| 21 | 多语言 / 多文件项目（多文件 + 构建流水线） | Phase 15 | 待做 | Phase 1 + Phase 14 | 依赖动态后端与多文件沙箱，属长期能力 |
| 22 | 产物工作区与版本快照（目录树权威 + 不可变快照 + 数据库目录化） | Phase 21 | 设计完成、待实施 | Phase 1、Phase 18、Phase 19 | 前五批用户无感，只换存储与读取来源；B5 才交付手动编辑新体验 |
| 23 | Atoms 2.0（不兼容重建，全新库与工作区） | Phase 22 | 设计完成、待实施 | Phase 21（复用设计） | 删除全部迁移步骤；账号与 AI Key、旧实例处置需先拍板 |

**该表覆盖 Phase 1–22 全部，无遗漏项**（Phase 8、9 以「暂缓」保留在表中，不从表中消失）。

**历史排期决策（结论保留，过程见 [实施记录](实施记录/2026-W45.md)）**：

- Phase 10 提前于 Phase 5：Phase 5 体量大，窗口内先完整交付只依赖 Phase 1 的构建终端。
- Phase 13 提前于 Phase 11：Phase 13 与供应商层相邻、体量可控；Phase 11 顺延。
- P0 横切补强提前：安全底线、体量可控，先于 Phase 5/11 完成。
- Phase 11 首期：不引入向量库/embedding，改用确定性 BM25；向量检索、文件解析与分块、前端知识库 UI 待后续。
- Phase 12 首期：不引入 Redis/Celery/RQ/RabbitMQ，采用进程内调度 + PostgreSQL 持久化；分布式调度、跨实例共享、优先级抢占、前端拖拽 UI 待后续。
- 2026-12-08：Phase 18 前置，Phase 5 顺延；最终顺序 Phase 18 → Phase 5 → Phase 6（或 Phase 11 扩展）。
- 2026-12-16：Phase 19 前置为下一轮首位，Phase 20 紧随；Phase 5 由「已完成（仅本地验证）」调整为「生产启用前置于 Phase 19/20 之后」，最终顺序 `18 → 19 → 20 → 5（生产启用）→ 6`。

**P0 跨切面约定**：
- 限流：仅覆盖生成类接口（plan/outline/artifact、artifact/edit、builds、versions/{id}/run、user/ai-config/test），已登录按 `user_id`、未登录按 IP 使用令牌桶；默认登录 10 次/分钟、未登录 20 次/分钟/IP，超限 429 `RATE_LIMITED` + `Retry-After`。健康检查、SSE 已建立连接不计入。
- 请求体上限：默认 4 MiB，`Content-Length` 预检 + 流式累计双重防护，超限 413 `PAYLOAD_TOO_LARGE`。
- CORS：环境变量来源白名单，默认只允许本地开发前端；禁止 `*` 与凭据同时启用；预检与错误响应共用同一套 CORS 中间件。
- 安全响应头：`X-Content-Type-Options: nosniff`、`Referrer-Policy`、`X-Frame-Options: DENY`、`Permissions-Policy`。已确认预览页面由沙箱在独立端口提供（不同源、非本应用响应），因此 `DENY` 不会拦截 iframe 预览，也不额外下发 `frame-ancestors`。
- 质量门禁：`ruff check .` 必须通过；全量 `pytest tests` 由 `.coveragerc` 的 `fail_under = 75` 强制执行覆盖率阈值，排除名单保持不变。

**Phase 10 SSE 约定**：事件类型固定为 `stage_started` / `stage_finished` / `file_created` / `log` / `error` / `done`；一次构建以 `(user_id, project_id, build_id)` 定位，`seq` 在构建内递增；`done` 与 `error` 为终止事件，服务端发送后主动关闭连接；鉴权沿用 Phase 17 的 JWT，SSE 端点优先读 `Authorization: Bearer`，浏览器原生 `EventSource` 可用 `?access_token=` 兜底。事件只含文件名与字节数，不落页面正文。

**Phase 13 密钥约定**：`user_ai_configs.user_id` 唯一；`api_key_encrypted` 由 `APP_AUTH_SECRET` 经 SHA-256 派生 Fernet key 加密，明文不落库、不写日志；接口只返回 `sk-****abcd` 掩码。生成请求内把用户 provider 置于 `aihub` 链首位，失败后按系统默认链降级，并在 `stage_finished.data.fallbacks` 与错误 `details.fallback_message` 标注「已回退系统默认」。

**Phase 8 跳过 / 暂缓说明（用户决策）**：

- **跳过原因**：生产预览通道需要可用域名、DNS 解析与反向代理/子域名路由等外部资源，当前不具备；继续实施会产生外部依赖与环境不确定性，投入产出比低。
- **恢复条件**：具备可解析域名与反向代理（或云厂商子域名/路由能力）、明确对外访问范围与安全边界后，再重新评估；Phase 1 的沙箱能力已就绪，恢复时无需重做底座。
- **连带影响**：Phase 9（发布与部署）依赖 Phase 8，**随之暂缓**；Phase 7 安全扫描仍可先做（作为内置工具），不必等待 8/9。用户自选 API、动态后端等能力（Phase 13/14）不依赖 8/9，可照常并行。


**为什么编号与实施时点解耦**：Phase 编号已被多篇文档按数字引用（项目说明、执行与隔离层设计、后端测试计划等）。若把 Phase 16/17/18 插到中间重排 1–17，会产生大量悬空引用与文档漂移。因此新增能力一律追加编号（16、17、18、19、20），只在本文登记「建议实施时点」，编号保持历史稳定、时点随紧迫度调整。读者只需记住：**16 → 17 → 18 → 19 → 20 → 5（生产启用）→ 6 → 7 → 10/11/12 → 13/14 → 15** 是实际落地主线，**8/9 暂缓**。

**这样排的理由（按紧迫度与用户影响）**：

1. **错误可读性直接决定产品可用性**：用户看到 422/502 裸状态码无法自助处理，客服与重试成本高，且属于对外第一印象问题，故最先做。
2. **认证与数据隔离是事故级风险**：Phase 17 实施前所有使用者共享 `studio-shared` 数据，任何人可读写他人项目；一旦对外，数据串用不可接受，故紧随其后；已实施。
3. **先错误体系、后认证**：401/403/429 等分支需要统一错误契约承载；顺序颠倒会导致认证接口先写一套 `detail`、再返工。
4. **横切 P0 可并行**：限流、请求体上限、CORS、lint/覆盖率门禁与 Phase 16/17 改动面重叠（同批路由与异常处理），同批做最省成本。
5. **主路径质量优先于能力扩张**：Phase 18 修复现有“提新需求可能丢旧功能”的迭代主路径，属高频可用性缺陷，故排在 Phase 5 之前；Phase 5 多 Agent 价值高但不解决该问题，顺延为其次；Phase 13–15 可与主线并行，不阻塞。
6. **先保证产物行为正确、再扩张能力**：Phase 19/20 补上 1–18 缺失的运行验收与修复回路；Phase 5/6 的生产启用依赖它，否则多 Agent 与工具会放大“产物看起来对、跑起来错”的问题。

## 模型档位映射

三档与供应商强绑定（一档一家），模型名只发给该家；均为已实测可用的免费模型，不引入付费档。

| 档位 key | 展示（前端下拉） | 绑定供应商 | 模型 | 定位 |
| --- | --- | --- | --- | --- |
| `fast` | 快速 · GLM-4.7-Flash（智谱） | `zhipu` | `glm-4.7-flash` | 低延迟；智谱限流频繁，易触发降级 |
| `balanced`（默认） | 均衡 · Qwen3.8-Flash（阿里百炼） | `aliyun` | `qwen3.8-flash` | 速度与稳定平衡 |
| `quality` | 深度 · DeepSeek-V4.1-Flash-Economy（火山方舟） | `ark` | `deepseek-v4-1-flash-economy-261017` | 长文与复杂页面更稳 |

**降级策略（方案 a）**：档位绑定的供应商排在链首，失败后按 `APP_AI_PROVIDER_ORDER` 顺序降级到其它家，并**换成那一家自己的模型**（`ProviderConfig.model`），绝不把 A 家模型名发给 B 家（实现见 `services.aihub.providers_for`）。绑定家未配置时整条链退化为全局顺序。

**快速档在智谱限流（429）下的实际行为**：`AIHubService` 对单家按 `APP_AI_MAX_RETRIES`（默认 4 次）与 1s→30s 指数退避重试，单家并发默认 2；若仍 429，则依次降级到百炼 `qwen3.8-flash`（同量级小模型，不会直接跳到深度档），仅当智谱与百炼双双失败才会落到方舟 `deepseek-v4-1-flash-economy-261017`。因此「快速档实际跑成深度档」只可能发生在双家同时故障的极端情况；当前无生产调用数据，无法给出成功率百分比，文档明确记录：**快速档在智谱限流时可能降级到百炼，或整体失败**。

## 非功能性需求（横切关注点）

以下 NFR 不单独成 Phase，而是嵌入到对应 Phase 中实施。按优先级排列，**P0 必须在对外使用前落地**；其中多项原定 Phase 1 前/同期，已调整为与 Phase 16 同期补齐。

### P0 — 基础安全与隔离（原定 Phase 1 前/同期，已逾期）

| 项 | 当前状态 | 目标 | 落地 Phase |
|---|---|---|---|
| CORS 收紧 | 已实施（环境变量白名单） | 生产环境限制为前端域名，dev 放开 | 横切 P0 |
| 请求体大小限制 | 已实施（默认 4 MiB） | 限制 artifact 最大体积，超限 413 `PAYLOAD_TOO_LARGE` | 横切 P0 |
| 速率限制 | 已实施（生成类接口令牌桶） | auth 接口防暴力破解；artifact/build 接口防 DoS；按 IP + 用户限流 | 横切 P0 |
| 沙箱资源隔离 | ✅ 已实施 | Docker `--read-only`、`--cap-drop=ALL`、CPU/内存/PID 限制、只读挂载 | Phase 1（已完成） |
| artifact HTML 安全 | 沙箱内渲染已实施；发布前扫描已实施首期（纯函数 + 内置工具 + 测试/CI 门禁） | 沙箱内渲染（脱离主站同源）+ 发布前安全扫描 | Phase 1 + Phase 7 首期（均已完成） |

### P1 — 多用户与数据安全（随核心功能落地）

| 项 | 当前状态 | 目标 | 落地 Phase |
|---|---|---|---|
| 多用户数据隔离 | **已完成**：按登录用户 `user_id` 隔离项目/消息/版本/执行记录，越权返回 404 | 保持查询强制过滤，新增接口不得绕过 | Phase 17（已完成） |
| 服务端并发控制 | 仅前端 busy 状态 | 同项目构建加服务端锁（DB 行锁或 Redis），防止并发写冲突 | Phase 2 已过（未实施），待排期，建议 Phase 5 前 |
| 安全响应头 | 主应用缺失 | 加 CSP、HSTS、X-Content-Type-Options、Referrer-Policy | Phase 8（生产预览通道上线前） |
| 审计日志 | 仅有应用日志 | 记录关键操作（登录、构建、发布、配置变更）的 actor + 时间 + 对象 | Phase 5（多 Agent 引入更多操作时） |
| 密钥管理 | ✅ env 隔离已实施（`app/.env`）；轮换机制缺失 | JWT/OIDC/AI key 不进日志、提供轮换机制 | Phase 4（env 隔离已完成）；轮换待排期 |

### P2 — 生产就绪（发布/部署阶段）

| 项 | 目标 | 落地 Phase |
|---|---|---|
| 成本控制 | 追踪每轮 AI token 用量与沙箱资源消耗，设用户/工作区配额；台账见 [AI 额度使用记录](AI额度使用记录.md) | Phase 9 |
| 可观测性 | 结构化日志 + 请求指标 + 链路追踪（现有 telemetry 模块扩展） | Phase 8 前 |
| 孤儿资源回收 | 沙箱容器/工作区/数据库连接泄漏兜底清理 | Phase 1（已含回收器）+ 持续 |
| 备份与恢复 | 数据库定期备份、项目版本可恢复 | Phase 9 |
| 优雅降级 | AI/沙箱不可用时返回明确错误，不崩溃；前端降级展示 | 贯穿各 Phase |

### 产物行为验收（Phase 19 新增，跨阶段门禁）

产物行为验收不是安全扫描，也不是单元/集成测试层级，而是**产品运行门禁**：后端内嵌 Playwright 在沙箱真实 `preview_url` 上执行用户修改意见对应的断言，通过才推进 `current_version`。它专门补上 Phase 7（静态安全扫描，不启动页面）、Phase 18（Outline 描述级功能合同，不读 DOM）、Phase 10（终端只展示，不判定）与 Phase 5（Reviewer 只审计、不阻断）都不覆盖的“产物运行后行为是否正确”。沙箱不可用时记 `unverified` 并阻断，不当作通过。详见 [验收设计与测试](modules/验收设计与测试.md)。

### NFR 与 Phase 的映射总览

```
Phase 1  ── 沙箱隔离 + CORS + 限流 + 请求体限制
Phase 2  ── 服务端并发锁
Phase 4  ── 密钥管理
Phase 5  ── 审计日志
Phase 7  ── artifact 安全扫描
Phase 8  ── 安全响应头 + 可观测性
Phase 9  ── 成本控制 + 备份恢复
Phase 16 ── 统一错误响应契约 + 前端可读错误 + 日志脱敏
Phase 17 ── 登录/会话 + 多用户数据隔离 + 越权访问控制
Phase 18 ── 常驻上下文 + 上下文分层预算 + token 增长控制 + 功能契约
Phase 19 ── 产物行为验收 + 版本门禁 + 验收报告 + 409 错误码
Phase 20 ── 验收失败回注 + 定向修复 + 复验预算 + 回归断言沉淀
```

> **说明**：Phase 7 首期已对"产物 HTML"做扫描，并把密钥/`.env`/日志脱敏与沙箱参数检查接入 `pytest` 与安全 CI 工作流；仍未引入对"平台自身代码"的 SAST/DAST（如 Semgrep/Bandit）与依赖审计（pip-audit），建议在 Phase 8/9 前补齐。

## 代码质量门禁（横切关注点）

命名规范、代码分层、测试分层已写入 [命名规范](命名规范.md)、[开发规范](开发规范.md) 与 [测试策略与规范](测试策略与规范.md)。以下是**可执行的质量门禁**，当前大部分缺失，需在 Phase 16 同期建立，贯穿后续所有 Phase。

> 门禁要求见下方 P0/P1/P2；各门禁的建立时间、验证命令与当时缺口见 [实施记录](实施记录/2026-W45.md)。

### P0 — 与 Phase 16 同期必须建立（原定 Phase 1 同期，已逾期）

| 门禁 | 要求 | 落地方式 |
|---|---|---|
| 后端 lint + format | 统一代码风格，禁止未通过 lint 的代码合并 | 引入 `ruff`（替代 flake8+isort+black），配置 `ruff.toml`，CI 跑 `ruff check` + `ruff format --check` |
| 测试覆盖率阈值 | 新增业务代码必须有对应测试，核心模块覆盖率不低于阈值 | `.coveragerc` 加 `fail_under = 70`（整体），`core/`、`services/` 关键模块单独要求 ≥ 80%；CI 跑覆盖率不达标则失败 |
| 测试全绿准入 | 合并前单元+集成测试必须全绿 | CI 跑前端 `pnpm test` + 后端 `pytest`，失败则阻断合并 |
| 命名与分层合规 | 符合开发规范 §2-3 | CI 的 lint + 代码评审清单双重检查 |

### P1 — 随核心功能逐步加严

| 门禁 | 要求 | 落地 Phase |
|---|---|---|
| 后端类型检查 | 核心模块（`core/`、`services/`）通过 mypy | Phase 4（接真实 AI 前，类型边界更重要） |
| CI 流水线 | GitHub Actions：lint → test → coverage → build，PR 必过 | Phase 16 同期建立骨架，Phase 5 前完善 |
| pre-commit hooks | 提交前自动 ruff format + ruff check，防止未格式化代码入库 | Phase 16 同期 |
| 依赖审计 | 后端 `pip-audit`、前端 `npm audit`，高危依赖阻断合并 | Phase 4（接真实 AI/外部工具前） |
| 产物行为验收门禁 | 用户可见行为变更必须有可执行断言，并在沙箱预览上通过；失败/未验证不得推进 `current_version` | Phase 19（产品运行门禁，不是第三个测试层级） |

### P2 — 生产就绪

| 门禁 | 要求 | 落地 Phase |
|---|---|---|
| SAST | Semgrep / Bandit 扫描平台自身代码的安全漏洞 | Phase 8/9 前 |
| 覆盖率趋势 | 覆盖率不得随 PR 下降（diff-coverage） | Phase 8 前 |
| 构建产物检查 | 前端构建无 error、产物大小在阈值内 | Phase 9 |

### 与已有文档的关系

- 命名规范、代码分层、测试分层：命名沿用 [命名规范](命名规范.md)，分层沿用 [开发规范](开发规范.md) 与 [测试策略与规范](测试策略与规范.md)，不重复。
- 本节补充的是**可执行门禁**（工具+阈值+CI），是对现有规范的落地保障。
- 覆盖率阈值建议：先设整体 70%、核心模块 80%，随 Phase 推进逐步提高，避免一开始因阈值过高阻碍开发。
- 产物行为验收属于**产品运行门禁**（Phase 19），不是代码质量门禁的第三个测试层级：它检查生成产物在沙箱中的实际行为，[测试策略与规范](测试策略与规范.md) 的单元/集成两层划分保持不变。

## Phase 2 与 Phase 3 的优先级调整

**结论：Phase 2（多轮迭代回路）优先于 Phase 3（代码编辑器）。**

理由：
- 多轮迭代是对话式工作台的核心闭环：用户看了产物后提修改意见，系统基于已有 artifact 重新生成新版本。没有这个回路，工作台只能"一次性出活"，无法迭代。
- 代码编辑器是高级能力，依赖用户能看懂并修改 HTML/JS/CSS；在多轮回路跑通之前，编辑器的使用场景有限。
- 依赖关系上，两者都只依赖 Phase 1（执行与隔离层），互不依赖，因此可以按用户价值排序，多轮回路的用户价值更高。

排序后的实施顺序：Phase 1 → Phase 2 → Phase 3 → Phase 4 → Phase 18 → Phase 19 → Phase 20 → Phase 5（生产启用）→ Phase 6 → Phase 7 / Phase 8 → Phase 9 → Phase 10 / Phase 11 / Phase 12。

> Phase 16（统一业务异常体系）与 Phase 17（认证与多用户数据隔离）为横切加固，均已完成；Phase 18（多版本迭代稳定性）为 2026-12-08 追加，编号追加在末尾仅为稳定引用，实施时点前置于 Phase 5（见「实现顺序与实施时点」）；Phase 19/20 为 2026-12-16 追加，排在 Phase 18 之后、Phase 5（生产启用）之前。

## 依赖关系验证

逐一确认每个 Phase 在其依赖 Phase 完成后是否获得足够支持，并标注风险与可调整空间。

### Phase 1 → Phase 2（多轮迭代回路）
- Phase 1 提供：沙箱执行 + `preview_url` + 版本存库。
- Phase 2 需要：能取到当前版本的 `artifact_html` 作为上下文、能存新版本、能预览新版本。
- **结论：支持充分。** Phase 2 的核心改动是 artifact 路由增加 `base_version_id` 参数，把上版 HTML 传给 Provider；存库和预览复用 Phase 1 能力。
- 风险：Provider 契约需支持"基于已有 HTML 修改"，若真实模型（Phase 4）未到位，用 Mock 验证流程即可。

### Phase 1 → Phase 3（代码编辑器）
- Phase 1 提供：沙箱预览能力。
- Phase 3 需要：保存编辑后的 HTML、触发沙箱重跑、展示预览。
- **结论：支持充分。** 编辑器只需把修改后的 HTML 走一遍 Phase 1 的执行服务即可。
- 可调整：Phase 3 与 Phase 2 互不依赖，可并行；若人力有限，按已定优先级先做 Phase 2。

### Phase 2/3 → Phase 4（真实 AI Provider）
- Phase 2/3 提供：完整的调用链路（需求→Plan→Outline→HTML→存库→预览）。
- Phase 4 需要：一个可替换的 Provider 注入点。
- **结论：支持充分。** `RealOutputProvider` 契约已存在，只需实现并替换默认注入。Phase 2/3 的链路是验证真实输出效果的最佳场景。
- 前置条件：需确认目标模型是否支持 function-calling（影响 Phase 5/6）、是否需要 embedding 模型（影响 Phase 11）。建议在 Phase 4 选型时一并考虑。

### Phase 2/3/4 → Phase 18（多版本迭代稳定性）
- Phase 2 提供：`base_version_id` / `revision_note` 的迭代链路与版本保存。
- Phase 3 提供：源码编辑器与“保存为新版本”的入口，手动编辑也需纳入 Iteration。
- Phase 4 提供：真实模型调用与按上下文改稿能力。
- Phase 11 提供：确定性 BM25 检索，可复用于 L1 检索层。
- Phase 18 需要：在版本之上补 Iteration（变更单）语义，持久化需求原文、修改意见、计划 JSON、Outline JSON 与功能契约；统一 `/changes` 入口；实现上下文分层与预算、生成模式区分、功能覆盖检查与版本追溯。
- **结论：支持充分。** 现有版本表与 Provider 契约无需推翻，只在版本记录上扩展字段并新增 Iteration 表；上下文分层可复用 Phase 11 的检索与摘要能力。
- 风险：`revision` 增量补丁依赖产物 HTML 顶层区块稳定标记，历史版本无标记时需回退整份生成；feature snapshot 需避免把“无法解释的移除”误判为正常变更。

### Phase 1 + Phase 18 → Phase 19（行为验收与版本门禁）
- Phase 1 提供：沙箱容器与 `preview_url`，验收执行器可直接导航到该地址。
- Phase 18 提供：Iteration、父版本、功能快照与 Outline 功能契约，断言推导有确定性输入。
- Phase 19 需要：断言模型、内嵌 Playwright 执行器、验收报告、`current_version` 门禁与 409 错误码。
- **结论：支持充分。** 不依赖 Phase 5/6/8/9，可在 Phase 5 生产启用前独立交付。
- 风险：沙箱不可用会频繁触发 `unverified`；执行器资源（镜像、内存）上升；断言闭集过窄会漏判、过宽会误判，需要以 2048 等固定场景校准。

### Phase 19 → Phase 20（运行修复回路与代码级编辑）
- Phase 19 提供：验收报告、失败断言与最小证据、门禁与错误码。
- Phase 20 需要：把失败证据回注生成链路、定向修复、复验、预算与轮次上限、回归断言沉淀。
- **结论：支持充分。** Phase 20 不改变 Phase 19 的验收语义，只增加失败后的修复与定向编辑通道。
- 风险：修复回路可能反复触发模型调用，必须设硬上限并交给用户决策，不做无限重试。

### Phase 1/18/19 → Phase 21（产物工作区与版本快照）
- Phase 1 提供：沙箱挂载与预览；Phase 18 提供版本语义与 Iteration；Phase 19 提供验收报告与门禁。
- Phase 21 需要：持久工作区目录、不可变快照与清单、数据库目录化、`artifact_html` 迁移路径、快照预览与恢复覆盖。
- **结论：支持充分，可独立分批交付。** 前五批保持用户可见行为不变，只换存储与读取来源；不依赖 Phase 5/6/8/9。
- 风险：持久卷缺失会让“事实来源”退化为临时目录；数据库与文件系统无两阶段提交，需要影子写入、对账与孤儿隔离；恢复覆盖工作区必须原子化并保留旧树。
- 与验收的关系：只换内容来源，不改变“通过才推进版本”的语义；报告需绑定 `content_sha256` 防止对不上内容。

### Phase 19/20 → Phase 5（生产启用）与 Phase 6
- Phase 19/20 提供：产物行为验收门禁与失败修复回路。
- Phase 5/6 生产启用需要：打开多 Agent、工具与 MCP 后，产物仍要通过验收门禁，避免“能力变强、产物更不可信”。
- **结论：建议前置。** Phase 5 代码已完成、开关默认关闭；生产启用排在 Phase 19/20 之后，先建立验收与修复闭环。

### Phase 4 → Phase 5（多 Agent 协作）
- Phase 4 提供：真实模型调用能力。
- Phase 5 需要：多次模型调用、角色 prompt、任务编排、状态持久化、人机交互卡（提问/计划审批）。
- **结论：基本支持，但需补充编排层。** Phase 4 只提供单次生成，Phase 5 需要在其上构建编排器（顺序/条件分支、checkpoint、human-in-the-loop）。技术选型（LangGraph 或自研）需在 Phase 5 启动时定。
- **与 Phase 18 的关系**：Phase 5 不硬依赖 Phase 18，但建议先完成 Phase 18，使版本卡、交接记录与审批复用统一的 Iteration / Version 语义，避免多 Agent 再把版本来源做散。
- 风险：若 Phase 4 选的模型不支持稳定的多轮 tool/function calling，Phase 5 的交接质量会受影响。

### Phase 4/5 → Phase 6（工具与集成框架）
- 原依赖写的是 Phase 5，**实际可放宽到 Phase 4**。
- Phase 4 提供：模型调用（若支持 function-calling）。
- Phase 6 需要：工具注册表、MCP client、OAuth 连接器、权限模型、沙箱内执行。
- **结论：Phase 4 即可启动，Phase 5 让工具更强大。** 单 Agent 也能调用工具（如 Engineer 自己跑覆盖率）；多 Agent 时不同角色可使用不同工具集。
- 建议：若想提前验证工具机制，可在 Phase 4 完成后先做内置工具（覆盖率、Lint），MCP 和外部连接器后置。
- 风险：工具执行的沙箱隔离需复用 Phase 1 的隔离思路，但工具可能需要写操作（如 GitHub 提交），隔离模型要区分"只读工具"和"需确认的写工具"。

### Phase 1 + Phase 6 → Phase 7（安全扫描）
- Phase 1 提供：沙箱执行环境。
- Phase 6 提供：工具注册与执行框架。
- Phase 7 需要：把安全扫描作为内置工具注册，在构建后/发布前触发。
- **结论：支持充分。** 安全扫描本质是对 `artifact_html` 做静态分析，Phase 6 的工具框架足以承载。
- 可简化：首期可不依赖 Phase 6，直接在 artifact 路由后硬编码调用扫描函数；但为了统一工具管理，建议走 Phase 6。

### Phase 1 → Phase 8（生产预览通道）
- Phase 1 提供：绑定 127.0.0.1 的沙箱端口。
- Phase 8 需要：把端口通过反向代理/子域名暴露给远程用户，保持隔离。
- **结论：支持充分。** Phase 8 是网络层叠加，不改沙箱本身。
- 风险：安全边界复杂（防止用户通过预览端口访问宿主内网），需专门的安全设计与评审。

### Phase 8 + Phase 7 → Phase 9（发布与部署）
- Phase 8 提供：远程可访问的预览 URL。
- Phase 7 提供：发布前安全门禁。
- Phase 9 需要：托管平台、域名管理、暂停/下线、回滚、导出。
- **结论：支持充分。** 发布 = 把某个版本的沙箱产物固化为静态站点并托管；安全扫描在发布前阻断。
- 前置：需决定托管方案（自建 nginx/对象存储 CDN / 第三方如 Vercel/Netlify）。

### Phase 1 → Phase 10（构建终端）
- Phase 1 提供：沙箱进程。
- Phase 10 需要：捕获沙箱 stdout/stderr，实时推送到前端。
- **结论：支持充分，且可提前。** Phase 10 只依赖 Phase 1 的执行服务，甚至可以在 Phase 1 实施时一并做（把日志流作为执行服务的一部分）。
- 建议：若 Phase 1 实施时有余力，把终端输出纳入 Phase 1；否则单独立 Phase 10。

### Phase 4 → Phase 11（知识库与上下文）
- Phase 4 提供：模型调用。
- Phase 11 需要：embedding 模型、向量存储、文件解析、RAG 检索、上下文注入。
- **结论：基本支持，但需额外组件。** Phase 4 的 chat 模型不提供 embedding，需单独接入 embedding 模型（可用开源如 bge-m3 或模型厂商的 embedding API）和向量数据库（pgvector / Chroma / Qdrant）。
- 建议：Phase 4 选型时确认是否同时提供 embedding API，否则 Phase 11 需额外集成。

### Phase 5/4 → Phase 12（消息队列）
- 原依赖写的是 Phase 5，**可放宽到 Phase 4**。
- Phase 4/5 提供：任务执行模型。
- Phase 12 需要：任务队列状态、排队/重排/暂停 UI、任务调度。
- **结论：Phase 4 即可做简化版，Phase 5 让队列更有意义。** 单 Agent 时队列只排队"下一条指令"；多 Agent 时可排队给不同角色的指令。
- 建议：若 Phase 5 编排器已实现任务状态机，Phase 12 复用即可；否则单独立实现。

### 依赖关系小结

| 可提前/并行的 Phase | 说明 |
|---|---|
| Phase 3 | 与 Phase 2 并行，都只依赖 Phase 1 |
| Phase 8 | Phase 1 完成后即可做，不必等 Phase 5/6 |
| Phase 10 | 可纳入 Phase 1 一起做 |
| Phase 6 | 可从 Phase 5 提前到 Phase 4（先做内置工具） |
| Phase 12 | 可从 Phase 5 提前到 Phase 4（简化版队列） |
| Phase 18 | 已完成（范围 1–8 + 迭代链路加固）；不依赖 Phase 5/6/8/9，前置于 Phase 5 |
| Phase 19 | 依赖 Phase 1 与 Phase 18；不依赖 Phase 5/6/8/9，前置于 Phase 5（生产启用），为下一轮首位 |
| Phase 20 | 依赖 Phase 19；紧随其后，仍前置于 Phase 5（生产启用） |

**关键链路上的硬依赖**：Phase 1 → Phase 4 → Phase 5 → Phase 6（多 Agent 用工具）→ Phase 7/9。这条链不可压缩，是产品从"单轮 mock 生成"到"多 Agent 带工具真实开发"的核心路径。Phase 18 已完成并插在 Phase 4 与 Phase 5 之间，不构成 Phase 5 的硬依赖，但为版本卡、交接与审批提供统一的 Iteration / Version 语义；Phase 19/20 紧随 Phase 18，构成 Phase 5 生产启用前的产物行为门禁与修复闭环。

## 各阶段概要

### Phase 1：执行与隔离层
- 方案：1A（隔离静态服务）+ 2A（Docker 容器）+ 3A（临时服务超时回收）。
- HTML 写入隔离工作区 → `docker run` 起 `nginx:alpine`（只读挂载、`--cap-drop=ALL`、`--read-only`、`-p 127.0.0.1:<port>:80`、CPU/内存/PID 限制）→ 返回 `http://127.0.0.1:<port>/` → 超时回收。
- 详细计划见 [execution_sandbox_plan](execution_sandbox_plan.md)。
- **状态：已完成。** `services/execution.py` 已实现 `ExecutionService.run_html()`，端口分配、容器生命周期与超时回收均已落地，并有单元测试覆盖。

### Phase 2：多轮迭代回路
- 用户在预览旁输入修改意见（如"把标题改成红色"），后端把当前 `artifact_html` + 修改意见传给 Output provider，生成新 HTML，存为新版本（`version_no + 1`），更新项目 `current_version`。
- 保持 Output provider 契约不变，仅在请求中携带上一版 artifact_html 作为上下文。
- 需要前端新增"修改意见"输入区，后端 artifact 路由支持传入 `base_version_id`。
- **状态：已完成。** `ArtifactRequest` 新增 `base_version_id` / `revision_note`；artifact 路由按 `base_version_id` 加载基线版本并把其 `artifact_html` 作为 `context` 透传给 Provider，落库时 label 追加"（迭代自 vX）"、`plan_summary` 兜底为基线值。前端在预览区显示"修改意见"输入框，提交后走 outline + artifact 生成新版本。Mock 阶段仅验证"提意见 → 新版本号递增 → 旧版本保留"的闭环，真实按上下文智能修改在 Phase 4 接入后生效。
- **Phase 18 补强**：Phase 2 只验证“带旧产物 HTML 再生成”，不包含旧需求、旧计划、功能契约与修改意见落库；这些由 Phase 18 统一补齐。
- **决策点（Phase 2 启动时定）**：
  - 传给 Provider 的上下文是完整 `artifact_html` 还是 diff（首期建议传完整 HTML，简单可靠）。
  - 新版本的 `version_no` 策略：当前最大序号 +1，恢复历史版本后再构建取历史最大 +1。

### Phase 3：代码编辑器
- 前端嵌入 Monaco 或 CodeMirror，直接展示/编辑当前版本的 `artifact_html`。
- 编辑后保存为新版本（或覆盖当前版本，待定），并重新启动沙箱预览。
- 与 Phase 2 的关系：多轮回路是"用自然语言改"，编辑器是"用代码改"，两者可并存。
- 参考 Atoms：编辑器支持文件树、Diff 对比、编辑会话（Submit all / Discard all）、把文件作为上下文加入对话（`#` 引用）、下载项目为 ZIP。
- **状态：已完成。** 选型 **CodeMirror 6**（`@uiw/react-codemirror` + `@codemirror/lang-html`，轻量可定制）。语义采用"保存为新版本"：在预览区头部新增"编辑源码"入口，切换到内嵌 CodeMirror 编辑器，修改后可附备注，"保存并预览"调用新增路由 `POST /projects/{project_id}/artifact/edit`（`EditArtifactRequest { html, note }`），后端 `validate_artifact_html` 校验后以"当前最大 version_no +1"落库为新版本，label 沿用当前版本标题并可追加备注，随后复用沙箱执行服务重跑预览并更新 `current_version`。文件树 / Diff / 编辑会话等进阶能力留待后续 Phase 扩展。
- **Phase 18 补强**：手动编辑将归入 `manual_edit` 生成模式并创建 Iteration，纳入统一变更追溯。
- **决策点（Phase 3 启动时定）**：
  - 编辑器选型：Monaco（VS Code 内核，功能全但体积大）vs CodeMirror（轻量、可定制）——已定 **CodeMirror**。
  - 编辑保存语义：保存为新版本（保留历史）vs 覆盖当前版本（Atoms 是编辑会话 Submit all 后应用）——已定 **保存为新版本**。

### Phase 4：真实 AI Provider
- **当前 mock 已增强为示例驱动：** `services/studio_examples.py` 提供 4 个完整可交互示范网页（饮水追踪器 / 任务看板 / 记账本 / 读书笔记库）与一个通用演示页；`MockOutputProvider` 按需求命中示例返回对应三件套（plan / outline / html），未命中返回通用页。接真实 Provider 后，若用户输入与示例文本相同，应**短路返回对应示范网页**，不调用真实模型，保证首体验稳定。
- **状态：已完成。** `services/studio_output.py` 中 `RealOutputProvider` 实现为真实调用 `services/studio_ai.py` 的编排层（`generate_plan` / `generate_outline` / `generate_artifact`），并保留示例短路：任一方法先 `match_example(requirement)`，命中即返回对应示范网页（`deepcopy` 隔离 plan/outline，html 原样返回），不调用真实模型。启用方式为「任一 AI 供应商（aliyun / ark / zhipu）配置完整即启用」（见 `services/aihub._build_providers`），`get_provider()` 据此惰性返回 `RealOutputProvider` 或回退 `MockOutputProvider`；`resolve_model()` / `available_models()` 按同样开关分派到 `studio_ai` 或返回 mock 模型（`mock-fixed-v1`）。真实档位由 `studio_ai.MODEL_PROFILES` 维护（balanced / fast / quality 三档，主选模型 `qwen3.8-flash`），密钥只经环境变量注入、各家独立，不写死在代码里。`generate_artifact` 支持 `context`（基线 HTML）参数，使 Phase 2 的"按上下文智能修改"在真实模式下生效。
- `services/studio_ai.py` 通过 `AIHubService` 完成三次模型调用，并对产物做 `sanitize_html()` 清洗（带一次失败重试）。**调用层已升级为多供应商主备降级**：`aliyun`（阿里百炼 Qwen3.8-Flash，主选）→ `ark`（火山方舟 doubao，备选）→ `zhipu`（智谱 GLM-4.7-Flash，兜底），任一家缺失 `base_url`/`api_key`/`model` 自动跳过。触发降级的条件：429、5xx、超时、连接错误、空响应；**401/403 认证类错误立即降级、不重试**；逐级落到下一家，全部失败抛 `AllProvidersFailedError`（携带逐家供应商与失败原因，不含密钥）。每家独立 `base_url`/`api_key`/`model`/`max_tokens`/并发上限/超时、独立重试计数与独立并发信号量。环境变量见 `app/.env.example`：
  - 阿里百炼：`APP_AI_ALIYUN_BASE_URL` 使用**工作区专属 MaaS 域名** `https://ws-8mf1tjg3auks3710.cn-beijing.maas.aliyuncs.com/compatible-mode/v1`（不是公共 `dashscope.aliyuncs.com`；`app/.env.example` 里的公共域名只是示例默认值，实际以 `app/.env` 配置为准）、`APP_AI_ALIYUN_API_KEY`、`APP_AI_ALIYUN_MODEL`（`qwen3.8-flash`）。**已验证**：该域名 + 模型返回正文非空。注意两种域名权限不通用：同一模型在公共域名 `dashscope.aliyuncs.com` 返回 403 `AccessDenied.Unpurchased`（账号未在公共域名开通），不能把公共域名当作可用的等价配置。
  - 火山方舟：`APP_AI_ARK_BASE_URL`（默认 `https://ark.cn-beijing.volces.com/api/v3`）、`APP_AI_ARK_API_KEY`、`APP_AI_ARK_MODEL`（填推理接入点 ID `ep-xxx` 或模型 ID，无默认值，必须显式配置）。**已验证**：`deepseek-v4-1-flash-economy-261017` 返回 200、正文非空、`finish_reason=stop`。该模型默认开启 thinking，**`max_tokens` 过小（如 32）会被 reasoning 全部吃光，导致 `content` 为空**；配置 `max_tokens` 时必须为推理留出余量，或在需要正文时避免过小上限。
  - 智谱兜底：`APP_AI_ZHIPU_*`；未配置时回退读取历史 `APP_AI_BASE_URL` / `APP_AI_KEY`。
  - 全局：`APP_AI_PROVIDER_ORDER`（默认 `aliyun,ark,zhipu`）、`APP_AI_MAX_RETRIES`、`APP_AI_RETRY_BASE`、`APP_AI_RETRY_MAX`、`APP_AI_MAX_CONCURRENCY`。
  - 安全：密钥仅经环境变量注入，日志只记录供应商名、模型与错误类型，不打印密钥。
- **thinking 与预算**：调用层新增 `APP_AI_ENABLE_THINKING`（默认 `false`）。**关闭时**百炼传 `extra_body={"enable_thinking": false}`、方舟传 `extra_body={"reasoning_effort": "none"}`（不再传 `thinking.type`），其它供应商不传；**开启时**百炼传 `enable_thinking=true` + `thinking_budget`（默认 2048，可用 `APP_STUDIO_THINKING_BUDGET` 覆盖）、方舟传 `reasoning_effort=high`。请求体统一改用 `max_completion_tokens`（百炼/方舟语义均为“思考+回答”总量），移除 `max_tokens`；百炼不再同传 `max_tokens`/`reasoning_effort`，方舟不再同传 `max_tokens`/`thinking`，避免互斥 400。Studio 三阶段可见正文预算仍由 `APP_STUDIO_PLAN_MAX_TOKENS`（1600）、`APP_STUDIO_OUTLINE_MAX_TOKENS`（2200）、`APP_STUDIO_ARTIFACT_MAX_TOKENS`（6144）控制，请求总量自动换算：开启思考 = 正文 + thinking_budget + 1024；关闭思考 = 正文 + 1024（artifact 默认分别为 9216 / 7168）。`app/.env.example` 已同步说明。
- **调用韧性、超时与日志约定（长期有效）**：
  1. **429 不重试、直接降级**：`AsyncOpenAI(max_retries=0)` 关闭 SDK 内层重试；应用层 `_retryable_exceptions()` 只保留 5xx/超时/连接错误（默认 `APP_AI_MAX_RETRIES=1`）。限流时不再退避空转，数秒内切下一家（历史约 96s → 数秒）。
  2. **超时按阶段可配**：`APP_AI_STAGE_<STAGE>_TIMEOUT`（plan/outline/artifact），artifact 默认 **120s**（上游实测 46–80s），plan/outline 维持 60s；供应商级 `APP_AI_<PROVIDER>_TIMEOUT` 仍作为客户端默认值（默认 120s）。仅放宽必需的 artifact，并关闭 SDK 内层重试，避免长连接长期占满并发槽位。
  3. **生产日志级别**：非 debug 全局 INFO；`httpx`/`httpcore`/`openai`/`openai._base_client` 固定 WARNING；`uvicorn.access` 保留 INFO；本地 `DEBUG=true` 仍为 DEBUG。
  4. **流断线提示**：前端 SSE `fetch`/`read()` 抛错、流提前关闭、未收到 `done` 时统一显示「连接中断，服务可能已重启，请重试。」并标记构建失败；HTTP 4xx/5xx 优先展示后端 `message`，不把 `Network Error` 原样抛给用户。
- **限制说明**：Fly 试用机每 5 分钟强制停机仍会切断进行中的请求，上述修复只是让失败更快、提示更清晰，无法避免连接被切断。
- **决策点（Phase 4 启动时定，已收敛）**：
  - 模型选型：需确认是否支持 **function-calling / tool use**（直接影响 Phase 5 多 Agent 交接和 Phase 6 工具调用）。
  - 是否同时提供 **embedding API**（影响 Phase 11 知识库，若无则需单独接入 embedding 模型）。
  - API key 的存储与轮换方案（不写死在代码里）。

### Phase 5：多 Agent 协作
参考 Atoms 的 Team Mode 设计：
- **角色体系**：Team Leader（协调分派）、Product Manager（需求/范围/优先级）、Architect（系统结构/数据模型/集成）、Engineer（编码/测试）、Data Analyst（数据分析）、Deep Researcher（市场/竞品/技术调研）。当前可先实现核心 3-4 个角色。
- **Team Mode 开关**：关闭时单 Agent（Engineer）处理；开启时 Team Leader 协调多个 specialist。
- **@mention 直接指派**：用户可 `@某角色` 直接分派聚焦任务。
- **Agent 间交接**：工作可从一个 Agent 流转到另一个，用户在 Chat 中跟随 Working Process。
- **交互卡片**：
  - 问题卡（Question Card）：Agent 向用户追问信息，用户回答后继续。
  - 计划卡（Plan Card）：Agent 提出计划，用户 Approve / Decline 后才执行。
  - 版本卡（Version Card）：产出新版本时出现，可 Preview。
- **依赖**：需要真实 AI Provider（Phase 4），因为多 Agent 本质是多次模型调用 + 角色 prompt。
- **技术选型**：可用 LangGraph（状态图 + checkpoint + human-in-the-loop）或自研轻量编排层；先做角色 prompt + 顺序交接，再上图编排。
- **决策点（Phase 5 启动时定）**：
  - 编排框架：LangGraph / AutoGen / 自研轻量编排器（需评估对 human-in-the-loop 和 checkpoint 的支持）。
  - 首批角色集合：建议先实现 Team Leader + Engineer 两个角色跑通交接，再逐步扩展 PM / Architect。
- **实现结果**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：
  - 已完成 ① 角色注册表（Team Leader → Architect → Engineer → Reviewer，`services/agent_roles.py`）；② 轻量编排器与 `APP_MULTI_AGENT_ENABLED` 开关（默认关闭）；③ 阶段交接记录 `agent_handoffs`（成功/失败都写，含错误码、产物摘要、耗时）与只读查询路由；④ 审批复用现有 plan 确认（`awaiting_approval` → `approved`，超时 `expired` 仅审计不阻断）；⑤ 构建终端角色可见性（仅开关打开时下发 `agent_role`/`agent_label`）。
  - 开关关闭时：provider 参数逐字直传、不读角色表、零 `agent_handoffs` 写入，与单 Agent 行为等价。
  - 审批超时默认 1440 分钟（`APP_AGENT_APPROVAL_TIMEOUT_MINUTES`）；超时记录标记 `expired` + `AGENT_APPROVAL_EXPIRED`，后续阶段照常执行。
  - 后续增量：计划卡与版本卡的交互细节统一（已完成，沿用现有 `PlanCard` 与预览区版本卡，不另建范式）、Reviewer 质检节点的交接记录（已完成，见下条）、按角色的真实 prompt 注入（已完成，见下条）、内部 checkpoint 与恢复（已完成，见下条）、后续可将 `CheckpointStore` 替换为 LangGraph checkpointer（不引入依赖）。
  - **实现结果（问题卡 Question Card，2026-12-15）**：
    - 新增 `services/question_card.py`：问题与答案校验（最多 3 问、逐题必答、拒绝未知 id）、问答落库结构与需求拼装，全部纯函数。
    - provider 新增 `questions(requirement)` 契约：Mock 固定追问 2 问，Real 走 `studio_ai.generate_questions` 新增提示词；问题由计划阶段角色生成，`@mention` 校验与计划阶段一致。
    - 新增 `POST /projects/{id}/questions` 与 `POST /projects/{id}/questions/{message_id}/answer`：开关关闭时不调用 provider、不写消息；追问写 `kind=question`，回答写 `kind=answer` 并把问题消息置 `answered=true`；重复回答 409、答案不全 422、越权 404。
    - `GET /models` 新增 `multi_agent_enabled`；前端仅在该开关打开时先走问题卡，关闭时请求与渲染与旧版一致。
    - 前端新增 `QuestionCard`，回答后自动把拼接后的需求交给既有计划接口继续；计划卡与版本卡沿用现有 `PlanCard` 与预览，不另起范式。
    - 未新增迁移，`alembic heads` 仍为 `n4i5d6e7f8g9`。
  - **实现结果（@mention 直接指派与角色扩展，2026-12-15）**：
    - 角色注册表补齐 `product_manager` / `data_analyst` / `deep_researcher`，三者只声明可接管 `plan` 阶段；默认交接链 Team Leader → Architect → Engineer → Reviewer 不变。每个角色新增 `stages`（能力）与 `aliases`（@别名），启动期校验别名唯一、阶段合法。
    - `@mention` 解析为纯函数（`services/agent_roles.py`）：只识别 `@词元` 且排除邮箱形态；开关关闭时不解析，输入原样传给 provider。
    - 编排器按「被指派角色只接管其 `stages` 声明的阶段」路由，其余阶段沿用默认绑定；发生接管时交接 payload 增加 `assigned_by=mention` / `assigned_role` / `default_role`，成功与失败记录一致。
    - 非法 `@角色` 返回 422 `AGENT_ROLE_UNKNOWN`（details 含非法词元与可用角色），不调用 provider、不写交接记录。
    - plan 消息 meta 增加 `agent_assignment{role,label,mention,stages}`；`stage_started` 按实际执行角色下发 `agent_role/agent_label`，构建终端据此展示，不新增事件类型或交互卡。
    - 未新增迁移，`alembic heads` 仍为 `n4i5d6e7f8g9`。
  - **实现结果（Reviewer 质检节点交接，2026-12-15）**：
    - 新增 `services/reviewer_gate.py`：`review_artifact` 做本地结构校验（复用 `validate_artifact_html`）与产物安全扫描（复用 `services/security_scan.scan_artifact`），给出 `passed` / `blocked` / `structure_ok` 与严重级别计数，全程纯函数、不调用模型、不落 HTML 与证据原文。
    - 编排器新增 `review(html, source=...)`：开关关闭时直接返回 `None`（零扫描、零写入）；开启时写一条 `stage="review"`、`from_role="engineer"`、`to_role="reviewer"` 的交接记录，通过写 `completed`，结构不完整或存在阻断级发现写 `failed`，payload 仅含判定与计数摘要。
    - 错误码复用既有 `STUDIO_ARTIFACT_INVALID`，不新增错误码；质检只做审计与观测，不阻断产物保存与预览，质检异常一律降级为跳过记录。
    - 产物构建路由与 `/changes` 生成路径在 HTML 校验通过后触发质检，并通过既有 `log` 事件输出一行摘要，不新增 SSE 事件类型；手动编辑（源码编辑与 `/changes` 的 `html` 分支）不经 Agent，不产生 `review` 记录。
    - 未新增迁移，`alembic heads` 仍为 `n4i5d6e7f8g9`。
  - **实现结果（按角色提示词注入，2026-12-15）**：
    - 新增 `services/agent_prompts.py`：`ROLE_INSTRUCTIONS` 为每个角色的声明阶段提供中文指令（Team Leader / Product Manager / Data Analyst / Deep Researcher → plan，Architect → outline，Engineer → artifact；Reviewer 不参与生成，无指令），`instruction_for` 纯函数按 `角色 + 阶段` 取值，未知角色或未声明阶段返回空串。
    - `services/studio_ai.py` 的 plan / questions / outline / outline_patch / section_patch / artifact 六个入口新增可选 `role_instruction`，通过 `_with_role` 追加到系统提示词末尾；未提供时原样返回，旧提示词逐字不变（artifact 的修复重试同样携带角色指令）。
    - `RealOutputProvider` 读取编排器下发的 `agent_role`，换算为角色指令后仅在非空时向 `studio_ai` 追加该关键字；开关关闭时编排器不传 `agent_role`，provider 参数与提示词均与旧版一致。
    - `@mention` 指派因此真正改变模型行为：plan 由被指派角色（如 Product Manager / Data Analyst）执行对应指令，outline / artifact 仍按阶段绑定 Architect / Engineer；LangGraph 编排属可选替换，未引入，内部 checkpoint 已完成（见下条）。
    - 未新增迁移，`alembic heads` 仍为 `n4i5d6e7f8g9`。
  - **实现结果（内部 checkpoint 与恢复，2026-12-15）**：
    - 新增 `studio_iteration_steps` 表、模型与迁移（`o5j6e7f8g9h0`，接在 `n4i5d6e7f8g9` 之后）：记录 `iteration_id`/`user_id`/`project_id`/`stage`/`status`/`payload_json`/`attempt`/`error_code`/时间戳，唯一约束 `(iteration_id, stage, attempt)`，联合索引覆盖 `user_id + project_id + iteration_id + stage`。
    - 新增 `services/studio_checkpoints.py`：`CheckpointStore` 协议 + `DbCheckpointStore` 实现（begin / succeed / fail / latest / steps / attach_version / clear），编排器只依赖协议，后续可替换为 LangGraph checkpointer；写失败只记日志。
    - 编排器在 plan / questions / outline / artifact / review 边界记录步骤；payload 只存恢复所需摘要，artifact 只存 `version_id` 引用，不落 HTML。
    - plan / questions / outline / artifact 在开关打开时提前创建并绑定 Iteration；artifact 校验失败会把步骤置 `failed`，版本落库后回填 `version_id`。
    - 新增 `GET /projects/{id}/checkpoints/{iteration_id}` 与 `POST .../resume`：按 plan→outline→artifact 续跑，复用已保存的 plan / outline；artifact 已完成且已有 `result_version_id` 时幂等短路，不重复调用 provider、不新建版本；开关关闭或越权统一 404。
    - 新增 `APP_STUDIO_CHECKPOINT_ENABLED`，默认关闭；关闭时零读写、零查询。未引入 LangGraph 依赖。
    - **验收状态（2026-12-15）**：内部 checkpoint 已满足该增量验收点——步骤表与唯一约束、可替换 `CheckpointStore` 协议、plan/questions/outline/artifact/review 记录、失败后按阶段恢复、重复恢复幂等且不新建版本、开关关闭零读写、租户隔离、前端恢复入口与恢复用量均有通过证据。LangGraph 是可选的实现替换，不构成硬依赖，未引入不代表该项未完成；Phase 5 其余增量均已落地，但生产端仍默认关闭、未做真实模型端到端验证，父级 Phase 5 状态不因此单独升级。
    - **用户闭环增量（2026-12-15）**：前端新增 `CheckpointResume` 入口（`Index.tsx` 接线），checkpoint 开启且当前 iteration 有可恢复步骤时显示「继续生成」，点击后按阶段循环 `POST .../resume`，展示当前阶段与错误；接口 404（开关关闭/越权）时隐藏。后端恢复路径与正常生成共用 `ai_usage` 口径落库（`build_id=None`），重复恢复已完成阶段直接幂等短路、不重复计量。
    - 未新增其它迁移，`alembic heads` 唯一为 `o5j6e7f8g9h0`。
  - **Phase 5 验收核对（2026-12-15，逐项对照本节范围）**：
    - 角色体系：`services/agent_roles.py` 已注册 Team Leader、Product Manager、Architect、Engineer、Data Analyst、Deep Researcher、Reviewer 七个角色，含阶段能力与 `@` 别名；默认链路 Team Leader → Architect → Engineer → Reviewer。✅
    - Team Mode 开关：`APP_MULTI_AGENT_ENABLED` 默认关闭；关闭时 provider 参数逐字直传、不读角色表、零交接写入，单测与集成均覆盖等价性。✅
    - @mention 指派：纯函数解析、只接管角色声明的阶段、plan meta 记录指派来源、非法角色 422 且不调用 provider。✅
    - Agent 间交接：`agent_handoffs` 记录成功/失败/审批状态并提供只读路由；构建终端按实际角色展示阶段。**范围说明**：Working Process 以「构建终端阶段 + 角色标签」呈现，没有独立的交接时间线页面；交接明细可经只读路由查询，不另建 UI 范式。✅
    - 交互卡片：问题卡 `QuestionCard`；计划卡 `PlanCard`（确认执行 / 调整需求 / 复制计划）；版本卡由 `ArtifactPreview` + `VersionHistoryDialog` 提供预览、历史与回滚。✅
    - Reviewer 交接：`services/reviewer_gate.py` 做本地结构与安全校验并写 `review` 交接，仅审计、不阻断。✅
    - 内部 checkpoint 与可替换接口：步骤表/迁移、`CheckpointStore` 协议、五条路径记录、GET/resume、前端恢复入口与恢复用量均已落地并验证。✅
    - 角色 prompt 注入：`services/agent_prompts.py` + `studio_ai` 六个入口，开关关闭时提示词逐字不变，`@mention` 真正改变模型指令。✅
    - LangGraph：按本节「技术选型」为可选项，未引入不构成缺口；`CheckpointStore` 已预留替换点。✅
    - **结论**：Phase 5 范围内无未完成项，父级状态更新为「已完成（仅本地验证；真实模型端到端未验证）」；角色/多 Agent/checkpoint 开关仍默认关闭，生产端未启用，验证证据见 [实施记录](实施记录/2026-W51.md)。
- **与 Phase 18 的关系（2026-12-08）**：Phase 18 先统一 Iteration / Version 语义；Phase 5 的版本卡、交接记录与审批应复用该语义，不再另建版本来源。
- **与 Phase 19/20 的关系（2026-12-16）**：Phase 5 代码已完成但开关默认关闭；生产启用排在 Phase 19/20 之后，先用产物行为验收门禁与修复回路保证“跑起来对”，再打开真实多 Agent 生产链路。

### Phase 6：工具与集成框架
这是用户特别关注的"平台加载多种工具"的能力。参考 Atoms 的 Connector 机制和 MCP：

**工具的三种来源**：
1. **内置工具**：平台自带，不需要用户配置，如测试覆盖率计算、安全扫描、Lint、格式化。
2. **MCP 工具**：遵循 MCP（Model Context Protocol）协议的外部工具服务器，用户在配置中填入 MCP server 地址，平台启动 stdio 进程或连接远程 endpoint。
3. **外部连接器**：第三方服务集成（GitHub、Supabase、Stripe 等），通过 OAuth 授权，平台提供 Connector catalog 供用户浏览连接。

**工具如何接入、AI 如何发现和装载**：
- **工具注册表（Tool Registry）**：后端维护一个工具注册表，每条记录包含工具名、描述、参数 schema、执行方式（内置函数 / MCP / REST）、权限范围、是否需要用户确认。
- **发现**：AI 不"自动下载"工具，而是由用户在工作区/对话级别启用工具；启用的工具列表注入到 Agent 的 system prompt 或通过 function-calling 暴露给模型。模型根据描述决定调用哪个工具。
- **装载与执行**：
  - 内置工具：直接调用平台内函数（如 `compute_coverage(html)`）。
  - MCP 工具：后端启动 MCP client，按 MCP 协议调用工具，结果返回给 Agent。
  - 外部连接器：通过已授权的 OAuth token 调用第三方 API。
- **安全边界**：
  - 最小权限：连接时只申请必要 scope，用户可审阅。
  - 写操作确认：涉及创建/更新外部数据时，弹出确认卡，用户同意后才执行。
  - 沙箱执行：工具在隔离环境运行，不直接访问宿主。
- **首批内置工具**：测试覆盖率计算、安全扫描（Phase 7）、HTML Lint、依赖审计。
- **决策点（Phase 6 启动时定）**：
  - **工具执行的隔离模型**：与 Phase 1 的静态服务沙箱**分离**，单独设计"工具沙箱"。Phase 1 沙箱是只读静态服务（无代码执行、无网络出站）；工具沙箱需要执行代码、可能需要网络出站、可能写临时文件，安全策略不同。两者共享 Docker 基础设施但独立配置。
    - **是否需要现在改造 Phase 1：不需要。** Phase 1 无需为 Phase 6 预留，保持 `ExecutionService` 模块化、便于新增沙箱类型即可。工具若需读取 artifact，复用 Phase 1 工作区的只读挂载。
  - MCP 客户端库选型（Python 生态的 MCP SDK）。
  - 外部连接器的 OAuth 授权流程与 token 存储方案。
  - 工具权限分级：只读工具自动放行；写操作工具需用户确认卡。
- **实现结果（第一块）**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：
  - 已完成工具注册表 `services/tool_registry.py`：`ToolSpec`（名称、描述、来源、权限、是否项目级、Pydantic 输入模型、handler、超时），来源枚举 `builtin/mcp/connector`，注册时校验名称唯一、handler 为 async、来源合法。
  - 已完成执行框架 `services/tool_executor.py`：`APP_TOOL_FRAMEWORK_ENABLED` 默认关闭；关闭时 `GET /tools` 返回空列表、执行统一 404 `TOOL_NOT_FOUND`。权限按 `project:read`/`artifact:read` 判定，项目级工具缺 `project_id` 直接拒绝；输入用 Pydantic `extra="forbid"` 校验；`asyncio.wait_for` 超时映射 504 `TOOL_TIMEOUT`；业务异常透传，其余异常统一 `TOOL_EXECUTION_FAILED` 并记录日志。
  - 已完成最小可用内置工具集 `services/builtin_tools.py`：`project_overview`、`version_history`（`limit` 1–20）、`artifact_digest`（仅返回字节数、sha256 前 16 位、是否含 doctype、标题计数，不返回 HTML）；全部只读、按 `Project.id + user_id` 做多租户过滤。
  - 已完成只读/执行路由：`GET /api/v1/studio/tools` 与 `POST /api/v1/studio/projects/{project_id}/tools/{tool_name}/run`；错误码新增 `TOOL_NOT_FOUND`/`TOOL_PERMISSION_DENIED`/`TOOL_INPUT_INVALID`/`TOOL_EXECUTION_FAILED`/`TOOL_TIMEOUT`。
  - 测试：单元与接口集成均通过，零真实 AI 调用；详见 [实施记录](实施记录/2026-W45.md)。
- **实现结果（第二块）**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：
  - 交接 `seq` 竞态改为数据库兜底：`INSERT ... ON CONFLICT DO NOTHING RETURNING id`，冲突后重取 `max+1` 重试，依赖既有唯一约束 `uq_agent_handoffs_run_seq`，不再依赖调用方串行；新增强制同 max 的并发集成测试。
  - 工具启停：`APP_TOOL_DISABLED_TOOLS`（逗号分隔）选择环境变量而非配置表（免迁移、部署级回退）；禁用工具不出现在列表，执行返回 `TOOL_DISABLED`(404)。
  - 读/写分类：`ToolSpec.operation` 为 `read|write`；写类工具必须显式 `confirm=true`，生成链路（`for_generation=True`）一律拒绝，返回 `TOOL_CONFIRMATION_REQUIRED`(409)，复用既有确认语义而非新增 UI 范式。
  - 生成链路接入：多 Agent 与工具开关同时打开时，plan/outline/artifact 各自调用只读 `project_overview` 并把摘要放入 provider 的 `tools_context`；开关关闭时零工具调用、参数与旧版一致；工具失败自动降级为无工具上下文，不阻断生成，并在多 Agent 下写一条 `failed` 交接记录。
  - 并发与超时：`APP_TOOL_MAX_CONCURRENCY` 默认 2，信号量等待计入工具超时预算，排队过久同样返回 `TOOL_TIMEOUT`(504)，避免与 AI 并发槽位叠加。
  - MCP / 连接器：仅做注册与列出预留；列表返回 `available=false`，执行返回 `TOOL_SOURCE_UNAVAILABLE`(503)，不实现真实外部调用。
  - 测试：工具框架、接口与生成链路、交接并发均通过，零真实 AI 调用；详见 [实施记录](实施记录/2026-W45.md)。
  - 后续增量：MCP 客户端与连接器适配器、前端工具选择器与写工具确认卡、按租户的工具级开关。
- **实现结果（第三块：Agent function-calling 只读闭环）**（验证摘要见 [实施记录](实施记录/2026-W51.md)）：
  - 暴露：`APP_TOOL_FRAMEWORK_ENABLED` 打开时，把已启用、来源 `builtin`、`operation=read`、权限满足的工具按 provider function schema 暴露给模型（参数取 Pydantic JSON Schema，去掉内部 `title`，`additionalProperties=false`）；写工具与 MCP/连接器本批不暴露。
  - 校验与执行：模型请求的工具必须属于本次暴露集合；未知/禁用/写类/非内置/权限不足分别返回 `TOOL_NOT_FOUND`/`TOOL_DISABLED`/`TOOL_CONFIRMATION_REQUIRED`/`TOOL_SOURCE_UNAVAILABLE`/`TOOL_PERMISSION_DENIED` 错误结果且不执行；已暴露工具经既有 `tool_executor`（`for_generation=True`）执行，项目级工具带 `project_id`，实现内部仍按 `user_id + project_id` 查询。
  - 回注与上限：工具结果以 `role="tool"` 回注，复用 `sanitize_details` 脱敏并按 `APP_AGENT_TOOL_RESULT_TOKENS`（默认 320）裁剪；`APP_AGENT_TOOL_MAX_ROUNDS`（默认 2）与 `APP_AGENT_TOOL_TOKEN_BUDGET`（默认 3000）限制回合，超限分别返回 `TOOL_MAX_ROUNDS_EXCEEDED`(429) / `TOOL_BUDGET_EXCEEDED`(429)。
  - 开关等价：关闭时 runner 不存在，不构造 schema、不发 `tools`、不改提示词，请求参数与旧版逐字一致；工具循环独立于 `APP_MULTI_AGENT_ENABLED`。
  - checkpoint：成功步骤只追加 `tool_calls{rounds,calls,tools,errors,stop_reason}` 摘要，不存工具结果正文。
  - 测试：单测与接口集成均通过（受控模型替身，零真实 AI）；未新增迁移，`alembic heads` 仍为 `o5j6e7f8g9h0`；详见 [实施记录](实施记录/2026-W51.md)。
  - 后续增量：MCP 客户端与连接器适配器、写工具确认卡。
- **实现结果（第四块：用户级工具开关与前端选择器）**（验证摘要见 [实施记录](实施记录/2026-W51.md)）：
  - 新增 `user_tool_settings` 表（唯一约束 `(user_id, tool_key)`）与迁移 `p6k7l8m9n0a`（接在 `o5j6e7f8g9h0` 之后，heads 唯一）；默认继承部署级配置，只存「显式关闭」的覆盖记录，打开即删除记录恢复默认。
  - 新增 `GET/PUT /api/v1/user/tools`：按登录用户隔离，只列只读内置工具；未知工具 404 `TOOL_NOT_FOUND`、写工具 403 `TOOL_PERMISSION_DENIED`、非内置来源 503 `TOOL_SOURCE_UNAVAILABLE`、部署级禁用不可单侧打开（404 `TOOL_DISABLED`）。
  - 执行与暴露：`tool_executor` 增加请求级用户禁用集合，`is_tool_available`/`list_available_tools`/`execute_tool` 按「部署级 ∪ 用户级」判断；`agent_tool_calling` 的 schema 暴露与 `_allowed` 在生成前按用户收敛，关闭全部工具时退回无工具单次往返；`GET /tools` 与手动执行接口同样生效。
  - 设置页新增工具选择器：展示工具名、只读分类、项目级标记与启用状态，保存后回写刷新；`APP_TOOL_FRAMEWORK_ENABLED` 关闭时不渲染。
  - 测试：单测覆盖默认继承与覆盖写入/删除、未知/写类/部署级禁用拒绝、请求内绑定复位；接口集成覆盖租户隔离、保存后 function-calling 暴露集合收敛、框架关闭等价；前端 vitest 覆盖显示、保存、隐藏与失败提示。
  - 迁移链路：`alembic/env.py` 补读 `app/.env` 与 `app/backend/.env`（只补缺失、不覆盖、不回显密钥），连接串按 `alembic.ini` → `ALEMBIC_DATABASE_URL` → `DATABASE_URL` 解析；新增 `scripts/db-migrate.ps1` 统一入口（读取 .env、校验 heads 唯一、执行 upgrade、输出掩码目标）；开发库已实际升级到 `p6k7l8m9n0a` 并核对表结构。
  - 执行安全：`ToolLoopRunner` 生产路径必须提供 `db` 或 `settings_loader`，缺失时直接报错；单测注入 fake store，不再以 `None` 跳过用户开关加载。
  - 后续增量：MCP 客户端与连接器适配器、写工具确认卡与按工具级预算。
- **实现结果（第五块：MCP 客户端适配器，首期只读）**（验证摘要见 [实施记录](实施记录/2026-W51.md)）：
  - 依赖：官方 Python SDK `mcp==2.3.0` 锁版本写入 `requirements.txt`；首期只支持 `transport=stdio`，用 `mcp.Client` + `StdioServerParameters` 启动子进程；`tools/call` 不在本批。
  - 开关与配置：`APP_MCP_ENABLED` 默认关闭（关闭时不解析配置、不导入 SDK、不建 client、不起子进程）；`APP_MCP_SERVERS` 为部署级 JSON 数组，字段 `name`（`[a-z0-9_-]`，≤40）/`transport`（仅 stdio）/`command`/`args`/`allowed_tools`/`timeout_seconds`（0–60，默认 10）/`max_result_chars`（200–20000，默认 4000）；单条非法只跳过该条并记 warning，不接受用户填写任意 URL。
  - 适配层：`services/mcp_client.py` 定义 `MCPClient` 协议（`list_tools`）与 `StdioMCPClient`（connector 可注入，测试用假 transport）；连接、初始化、`tools/list` 失败与超时只记日志并跳过该 server，不影响主流程。
  - 暴露规则：只把 `allowed_tools` 白名单内的工具转成 function schema，命名 `mcp:<server>:<tool>`；工具描述去控制字符并截断到 200 字符，参数只保留 `properties`/`required`（去掉 `title`），畸形 schema 直接丢弃该工具。
  - 不信任 `readOnlyHint`：MCP 工具统一按平台只读分类（`operation=read`），白名单是唯一暴露依据，hint 仅记录不使用。
  - 本批不接入 function-calling：`list_mcp_tool_definitions()` 目前只被单测调用，模型工具定义仍只含内置只读工具。
  - 测试：`tests/unit/test_mcp_client.py` 12 条全 mock（开关关闭零连接、配置解析、白名单、schema、畸形丢弃、失败/超时隔离、hint 不生效）；另做一次真实 stdio 子进程端到端手工验证（未纳入自动测试）。
  - 后续增量：`tools/call`（超时与 `max_result_chars` 裁剪）、把 MCP 工具接入 `ToolLoopRunner`、远程 transport 与连接器适配器。
- **实现结果（第六块：MCP tools/call 与 function-calling 接入）**（验证摘要见 [实施记录](实施记录/2026-W51.md)）：
  - 别名：内部键名 `mcp:<server>:<tool>` 含冒号，不能直接作为 provider function name；派生稳定别名 `mcp__<server>__<tool>`（非法字符替换为 `_`，超 64 字符截断并附 sha256 前 8 位，重名时再加 6 位确定性后缀，仍冲突则丢弃该工具）。模型只能通过别名调用，别名到 server/tool 的映射由 `MCPToolCatalog` 维护。
  - `tools/call`：`StdioMCPClient.call_tool` 复用同一 stdio 连接器，整次调用受 `timeout_seconds` 约束；只接受对象参数、只取 text content，按 `max_result_chars` 截断并标记 `truncated`；`isError`、无文本结果、超时、子进程/协议崩溃分别映射为 `TOOL_EXECUTION_FAILED`/`TOOL_TIMEOUT`/`TOOL_SOURCE_UNAVAILABLE` 固定错误码，错误文案不透出内部细节。
  - function-calling：`agent_tool_calling` 在内置只读工具之外追加 MCP 白名单工具；`ToolLoopRunner` 首次执行前加载目录并剔除部署级/用户级禁用别名，模型调用别名时经 `MCPToolCatalog.call` 执行，结果复用 `sanitize_details` 与既有 token 预算裁剪后回注，失败以错误结果回注让模型自纠。
  - 开关等价：`APP_MCP_ENABLED` 或 `APP_TOOL_FRAMEWORK_ENABLED` 关闭时不加载目录、不创建 client、不暴露任何 MCP 工具；目录加载失败只记日志并降级为无 MCP 工具，不阻断生成；MCP 工具统一按只读处理，不开放写工具。
  - 测试：`tests/unit/test_mcp_client.py` 22 条 + `tests/unit/test_agent_tool_calling.py` 新增 MCP 循环用例，全部使用替身（假 transport / 假 catalog），零真实子进程、零网络、零真实 AI；并新增 `tests/integration/test_mcp_agent_flow.py` 5 条接口集成用例（真实 PostgreSQL 测试 schema + 假 MCP client）覆盖进入 function-calling、循环调用与回注、client 复用与关闭、用户禁用别名、开关关闭零连接、server 失败降级。
  - 连接管理：单请求内每个 server 只建一个 client，`tools/list` 与多次 `tools/call` 复用同一连接，`ToolLoopRunner.run()` 结束时统一 `aclose()`；调用异常会关闭并丢弃该连接，下次调用按需重连，避免半开连接与子进程泄漏。
  - **生产启用前必须补齐**：MCP server 由后端进程直接拉起 stdio 子进程，与后端同权限、无沙箱隔离，且 server 的 stderr 直接进入后端日志；上线前需要容器隔离与出站网络限制。
  - 后续增量：远程 transport、外部连接器适配器、写工具确认卡。
- **实现结果（第七块：MCP 容器隔离与出站限制）**（验证摘要见 [实施记录](实施记录/2026-W51.md)）：
  - 配置扩展：`sandbox.mode`（默认 `docker`；`host` 必须 `APP_MCP_ALLOW_UNSANDBOXED=true`）、`image`（docker 必填）、`network`（本批只允许 `none`）、`mounts`（只读，宿主路径必须在 `APP_MCP_MOUNT_ROOTS` 内，拒绝 Docker socket、`..`、相对容器路径）、`memory`/`cpus`/`pids_limit`/`user`；任一项非法整条 server 跳过并记 warning。
  - 启动参数：`docker run --rm -i --network none --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges` + 内存/CPU/pids/用户限制 + 只读 bind mount；不挂 Docker socket、不传 `-e` 宿主环境变量；Windows 路径先 `realpath + normcase`（统一盘符大小写与分隔符）再做根目录包含判断。
  - 失败映射：docker 不存在、镜像启动失败、连接异常统一映射为 `TOOL_SOURCE_UNAVAILABLE`/`TOOL_TIMEOUT` 固定错误码，错误文案不透出内部细节。
  - **安全边界（仍未覆盖）**：没有 egress allowlist——`--network none` 等于完全断网，需要访问外部 API 的场景本批不支持；挂载只靠根目录白名单，放行宿主目录需自行承担 Docker socket/敏感目录风险；生产建议 rootless Docker 或独立 VM，且保持 `APP_MCP_ENABLED` 默认关闭。
  - 测试：`tests/unit/test_mcp_sandbox.py` 12 条（配置校验、host 拒绝、挂载越界/socket、network 拒绝、参数硬化、资源限制、缺镜像、启动失败、Windows 路径大小写），全部替身，零真实 Docker；另做了一次真实 Docker 验证（Docker 29.10.1：`busybox:latest` 最小容器退出码 0、非 root、根文件系统只读、外网阻断、Windows bind mount 可读；`atoms-mcp-verify:1` 镜像内完成 `tools/list`/`tools/call` 一轮端到端）。详见 [实施记录](实施记录/2026-W51.md)）。
  - 后续增量：egress allowlist/代理、真实容器端到端验证、远程 transport、外部连接器适配器、写工具确认卡。
- **实现结果（第八块：写工具门禁与确认记录，后端部分）**：
  - `APP_WRITE_TOOLS_ENABLED` 默认关闭；MCP server 新增 `write_tools`，只有同时出现在 `allowed_tools` 与 `write_tools` 的才是写工具；开关关闭时写工具完全不进模型 schema，也不可执行。
  - 模型请求写工具时**绝不执行**：只落 `tool_confirmations` pending 记录（参数加密 + 参数哈希 + 脱敏摘要 + 过期时间），本轮立即停止；同请求同别名同参数幂等。
  - `approve` 才执行并落库结果，`reject` 只改状态；越权/不存在统一 404，过期/已决策/参数哈希不一致 409；执行失败记 `failed` 且只回固定错误码。
  - 状态机加固（无新增迁移）：`pending → executing → succeeded/failed`；approve 以条件更新原子占用并独立提交，并发只有一个赢家（其余 409）；停在 `executing` 的记录视为“执行结果未知”，再次 approve 返回人工核对提示且绝不重试；执行起止时间与结果摘要写入密文列。
  - 新增迁移 `q7l8m9n0a1b2`（已在本地 PostgreSQL 应用）；`tests/unit/test_write_tool_confirmations.py` 13 条全 mock 用例。
  - 待做：模型侧 pending 恢复、真实写操作端到端验证、多实例并发确认。
- **实现结果（第九块：写工具确认卡前端与列表过滤）**（验证摘要见 [实施记录](实施记录/2026-W51.md)）：
  - 列表接口新增可选过滤 `project_id` / `iteration_id` / `status`（不传保持原「本人最近 20 条」语义）；`list_payload` 只在开关打开时查询，过滤条件只作为附加 `WHERE`，不改变状态机与执行语义。
  - 新增 `lib/tool-confirmations.ts`：`list/approve/reject` 客户端与 `describeConfirmationError` 错误映射，其中 409 `reason=executing_unknown` 与 5xx 统一提示「执行状态未知，请人工核对，不会重复执行。」，不提供重试引导。
  - 新增 `components/studio/ToolConfirmationCard.tsx`：只展示 pending 记录（工具别名、脱敏参数摘要、风险提示、过期时间、状态），逐条「确认执行 / 拒绝」，处理中有禁用态与 loading；无 pending 或开关关闭时整块隐藏；批准后逐条移除并展示后端结果摘要。
  - 接入 `pages/Index.tsx` 会话区（构建终端上方）：按当前项目 + 状态过滤，项目详情刷新与决策后重新拉取；不做自动批准、不支持批量。
  - 继续生成（2026-12-15）：approve 响应带 `resume_available`/`stage` 时，确认卡显示「继续生成」与阶段，点击复用 checkpoint resume 按阶段循环推进；完成后刷新项目，不自动触发。
  - 接口集成测试（2026-12-15）：新增 `tests/integration/test_tool_confirmation_resume.py`（真实 PostgreSQL 测试 schema + 假 MCP）5 条，覆盖 pending→approve→resume 注入与阻断、再次写工具新 pending、checkpoint 关闭零恢复、越权/过期/executing、写工具开关关闭零行为；`testing/studio_app.py` 纳入 `tool_confirmations` 表与路由。
  - 待做：真实模型触发后的端到端确认体验验证、多实例并发确认、浏览器端点击验证。


### Phase 7：安全扫描与质量门禁
参考 Atoms 发布面板的 Security scan：
- 在构建完成后、发布前自动运行安全扫描。
- 检查项：硬编码密钥/API key、不安全的外链、XSS 风险、缺失的 CSP、权限配置、用户数据暴露。
- 输出：扫描状态（进行中 / 已通过 / 有发现），发现项列表，"一键修复"建议。
- 发布策略：有高危发现时阻断发布；中低危可"Publish Anyway"但需确认风险。
- 依赖：Phase 1（沙箱）和 Phase 6（工具框架）——安全扫描本身作为一个内置工具接入。
- **决策点（Phase 7 启动时定）**：
  - 扫描规则集与覆盖范围（密钥正则、CSP、XSS、外链白名单等）。
  - 严重等级阈值与发布门禁策略（哪些级别阻断、哪些允许带风险发布）。
  - 首期可简化为不依赖 Phase 6、直接在 artifact 路由后调用扫描函数。
- **首期实现结果**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：
  - 决策落地：`high`/`critical` 阻断，`medium`/`low` 只提示；产物扫描不依赖网络与外部服务，纯函数放在 `services/security_scan.py`。
  - HTML 判定：外链资源、外部 `<script src>`、`javascript:`/危险 `data:` 协议、`on*` 内联事件、内联脚本、`eval`/`new Function`/`document.write`、iframe/object/embed、外部表单 action、`base`、meta refresh、外部样式 `@import`/`url()`、`target=_blank` 缺 `noopener`、缺失 CSP 与 `unsafe-inline`/`unsafe-eval`/`script-src *`。
  - 密钥扫描：私钥、AWS/GitHub/Slack/Google/模型供应商 key、硬编码凭据赋值、带密码连接串、Bearer token；证据掩码，不回显完整值。
  - 仓库与日志门禁：生产代码全量扫描、`.env` 是否被 git 跟踪、日志脱敏回归，均在 `pytest tests` 中失败即失败。
  - 沙箱门禁：`build_run_command` 抽出纯函数，`evaluate_sandbox_policy` 检查 `--read-only`、`--cap-drop=ALL`、`no-new-privileges`、CPU/内存/PID、`:ro` 挂载、`--tmpfs noexec`、`127.0.0.1` 端口绑定；`--network=bridge` 作为中危出站风险记录，改 `none` 前需确认 nginx 不依赖外网。
  - 工具接入：`security_scan` 注册为只读、`artifact:read`、项目级内置工具，扫描当前版本产物并返回 `status`/`blocked`/`counts`/`findings`/`summary`。
  - 自动化：新增 `tests/security/` 门禁目录与 `.github/workflows/security-gate.yml`（ruff + 纯函数/仓库/沙箱测试），不依赖 PostgreSQL/Docker。
  - 未做：一键修复建议、扫描中/通过/发现的 UI、发布前阻断交互；这些依赖 Phase 9 发布流程，待其恢复后接。

### Phase 8：生产预览通道
- 当前 `preview_url` 绑定 `127.0.0.1`，仅本机可访问。
- 生产环境需要通过反向代理或子域名把沙箱端口暴露给远程用户，同时保持隔离边界。
- 涉及网络与安全配置，需单独设计。
- **决策点（Phase 8 启动时定，无需现在决定）**：
  - 远程暴露方案：反向代理按路径分发 vs 子域名通配符（`*.preview.example.com`）。
  - 网络隔离策略：防止用户通过预览端口访问宿主内网（网络命名空间 / 防火墙规则）。
  - **是否需要现在决定：不需要。** Phase 1 的端口分配（socket 取随机端口 + `docker -p 127.0.0.1:port:80`）天然兼容后续任何反向代理方案，不锁定具体选型。等到 Phase 8 启动时再根据部署环境决定。

### Phase 9：发布与部署
参考 Atoms 的 Publish 流程：
- 一键发布到平台托管的公开 URL（如 `[name].pub.atoms.world`）。
- 支持自定义域名。
- 更新已发布站点（编辑后不自动上线，需点 Update）。
- 暂停/下线（App Status: Live / Paused / Unpublished）。
- 发布前强制过安全扫描（Phase 7）。
- 导出自托管包（ZIP + Dockerfile）。
- 依赖：Phase 8（生产预览通道）。
- **决策点（Phase 9 启动时定，无需现在决定）**：
  - 托管方案：自建 nginx + 对象存储 CDN vs 第三方（Vercel / Netlify / Cloudflare Pages）。
  - 自定义域名与证书管理（自动续期）。
  - 版本回滚与数据迁移策略（数据库是否同步回滚）。
  - **是否需要现在决定：不需要。** 托管方案强依赖部署环境、预算和运维能力，Phase 1-7 不涉及。到 Phase 9 启动时再评估。

**Phase 9a：成本追踪**

- 每次 AI 调用按 `user_id` / `build_id` / `stage` / `provider` / `prompt_tokens` / `completion_tokens` / `reasoning_tokens` 落库（`ai_usage_records`，迁移 `f6a7b8c9d0e1`）；模拟输出记 NULL，不伪造数字。
- `GET /api/v1/user/ai-usage` 返回今日 / 近 7 天 / 累计用量、provider 分布与最近一次构建用量；要求登录且按 `user_id` 隔离。
- 设置页新增「AI 用量」区块；无数据显示「暂无数据」，有调用但无 usage 显示「token 未统计」。
- 与免费额度台账 [AI 额度使用记录](AI额度使用记录.md) 的口径关系见该文「与产品内统计的关系」。
- **暂缓部分（Phase 9b）**：公开 URL、自定义域名、回滚等发布能力随 Phase 8 暂缓，不在本轮范围。

### Phase 10：构建终端与实时反馈
参考 Atoms App Viewer 旁的 Terminal 面板：
- 在预览区旁实时展示 Agent 的构建活动：文件创建、代码生成、命令执行、错误日志。
- 支持刷新、清屏、复制。
- 依赖：Phase 1（沙箱执行层，终端展示沙箱内的 stdout/stderr）。

**收尾补强**：plan-only 构建通过 `final=true` 在计划阶段结束后追加 `done` 并关闭流；`build_events` 增加按项目保留最近 N 次构建的清理规则（`APP_BUILD_EVENT_KEEP_BUILDS`，默认 20）；Playwright 界面集成加入统一鉴权前置并适配当前 mock 产物文案。验证摘要见 [实施记录](实施记录/2026-W45.md)。

### Phase 11：知识库与工作区上下文
参考 AtomsAI 的 Workspace 概念：
- 工作区 = 持久 system prompt + 知识库 +（可选）工具 + 自定义 UI。
- 用户可上传文档/文件到知识库，Agent 在对话中通过 RAG 检索引用。
- 支持把项目文件作为上下文加入对话（`#` 引用文件）。
- 依赖：Phase 4（真实 AI Provider，需要 RAG 能力）。
- **决策点（Phase 11 启动时定）**：
  - embedding 模型选型：开源（bge-m3 等本地部署）vs 模型厂商 embedding API。
  - 向量数据库：pgvector（复用现有 PostgreSQL）/ Chroma / Qdrant。
  - 文件解析与分块策略（PDF/DOCX/代码的 chunk 大小与重叠）。

**首期实现结果**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：

- **决策：不引入向量库/embedding（首期）**。当前仓库无向量依赖，引入 pgvector/Chroma 需要新依赖、迁移与模型服务；而首期知识条目是用户手写的短文本，规模小、查询即用户需求原文，确定性 BM25 足够可用且完全可测。待知识条目规模或来源（PDF/DOCX）真正扩展时再评估向量方案，届时需先说明依赖与成本。
- 数据：新增 `project_contexts`（每项目一条长期说明，`user_id + project_id` 唯一）与 `project_knowledge`（文本条目），迁移 `j0e1f2a3b4c5`。
- 接口：`GET/PUT /api/v1/studio/projects/{id}/context`、`GET/POST /projects/{id}/knowledge`、`DELETE /projects/{id}/knowledge/{entry_id}`；全部按 `user_id` 过滤，越权/不存在统一 404。
- 检索：`services/context_retrieval.py` 纯函数 `tokenize`/`rank_knowledge`，ASCII 词 + 中文单字/双字，标题权重 2，标准 BM25（k1=1.2、b=0.75），同分按输入顺序，Top-5。
- 注入：`services/project_context.py` 组装「工作区长期说明 + 当前产物摘要（复用 `artifact_digest`）+ 按相关性排序的知识」，**不注入 HTML 正文**。
- 成本上限：单条说明 1000 字符、单条知识正文 600 字符、总 4000 字符且约 2000 token（中文 1 字符≈1 token、其余 4 字符≈1 token），超出截断并记 warning；单次最多读取 200 条候选。
- 开关：`APP_PROJECT_CONTEXT_ENABLED` 默认关闭；关闭时不创建构建器、零额外查询，provider 参数与旧版逐字一致；打开后上下文构建失败只记日志并降级继续生成。
- 未做：向量检索、PDF/DOCX 解析与分块、`#` 文件引用交互、前端知识库 UI、上下文 token 的精确计量（当前为保守估算）。

### Phase 12：消息队列与任务编排
参考 Atoms 的 Queue 功能：
- Agent 工作中，用户可输入后续指令并排队，不打断当前任务。
- 队列支持：重排、编辑、删除、暂停处理、恢复处理、立即发送。
- 依赖：Phase 5（多 Agent 协作，队列主要在多任务场景有价值）。

**首期实现结果**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：

- **决策：不引入 Redis / Celery / RQ / RabbitMQ**。本机内存紧张（WSL 上限 6GB、15 小时内两次蓝屏），加中间件只会放大不稳定；队列改为**进程内调度 + PostgreSQL 持久化**，明确只支持单实例。进程内调度锁保证「检查并发 → 占用执行槽/入队」的判定串行。
- 数据：新增 `task_queue_items`（`user_id + project_id` 隔离、`kind/status/paused/position/payload/result/error_reason`、`enqueued_at/started_at/finished_at`），迁移 `k1f2a3b4c5d6`。
- 状态机：`queued → running → succeeded | failed`、`queued → cancelled`；终态不可再转换。非法转换统一 409 `TASK_INVALID_TRANSITION`（details 保留 `from/to`）。暂停不是状态，只是 queued 上的 `paused` 标记。
- 调度：同项目同时最多 1 个 running；单用户并发上限 `APP_TASK_QUEUE_USER_CONCURRENCY` 默认 1。空闲时生成请求同步执行并登记为 running→succeeded/failed；项目忙或前面有未暂停排队项时入队并返回 202。worker 按 `position` 领取，跳过 paused。
- 接口：`GET/POST /projects/{id}/tasks`、`GET /tasks/{task_id}`、`POST /tasks/{task_id}/reorder|pause|resume|cancel`；全部按 `user_id + project_id` 过滤，越权与不存在统一 404。
- 重启语义：进程启动时把残留 running 统一标记 failed（原因 `WORKER_RESTARTED`），queued 原样保留并按原顺序继续；**不提供断点续跑**（无法恢复模型调用现场）。
- 开关：`APP_TASK_QUEUE_ENABLED` 默认关闭；关闭时生成接口零队列查询、零写入，响应形状与同步执行路径逐字一致，并用测试断言 `admit_or_enqueue` 从未被调用。
- 未做：分布式调度/跨实例共享队列、任务优先级抢占、执行中任务的协作式取消、队列项编辑、前端拖拽 UI、产物编辑（`artifact/edit`）入队。


### Phase 16：统一业务异常体系（横切加固，建议 P0 前置）

> 新增于 Phase 16 之后；**已完成**。编号追加在末尾以避免改动现有 Phase 1–15 的大量引用；实际建议实施时点早于 Phase 5（多用户 / 对外），见「实现顺序与实施时点」。

**此前现状（本阶段已解决）**：报错只返回 HTTP 状态码 + 固定 detail 文案（需求说明 §5：字段无效 422、不存在 404、阶段/结构无效 502、DB 提交失败 500），前端只能展示裸错误，用户看不懂。

**目标**：建立完整业务异常体系——遇到错误 `throw` 对应异常，异常 message 简洁但说清问题相关信息；API 统一返回 `ErrorResponse{code, message, details?}`，而非裸错误码。错误码采用 `DOMAIN_REASON`（如 `STUDIO_BUILD_FAILED`），message 为中文可读句子，不引入 i18n key、不做中英双语；**契约一次到位直接切换，不做 `detail` 双写过渡**。

**可执行条目**：

| 序号 | 条目 | 落地内容 | 交付物 |
|---|---|---|---|
| 16-1 | 异常基类与分级 | `AppError(code, message, http_status, details?, retryable=False)`；子类：`ValidationError(422)`、`NotFoundError(404)`、`ConflictError(409)`、`RateLimitError(429)`、`PayloadTooLargeError(413)`、`AuthError(401/403)`、`ProviderError(502)`、`SandboxUnavailableError(503)`、`InternalError(500)`。现有 `ValueError` / `DockerNotAvailableError` / `HTTPException` 逐点迁移 | `app/backend/core/exceptions.py` |
| 16-2 | 错误码与 message 映射 | 集中错误码常量（如 `STUDIO_PLAN_INVALID`、`STUDIO_OUTLINE_INVALID`、`STUDIO_ARTIFACT_INVALID`、`STUDIO_DB_COMMIT_FAILED`、`SANDBOX_DOCKER_UNAVAILABLE`、`SANDBOX_IMAGE_PULL_FAILED`、`ARTIFACT_TOO_LARGE`、`RATE_LIMITED`、`AUTH_INVALID_CREDENTIALS`、`AUTH_REQUIRED`、`AUTH_FORBIDDEN`、`INTERNAL_ERROR`）；每码对应中文可读 message，占位参数受控（禁止拼接堆栈 / SQL / 绝对路径）。命名规则见[命名规范](命名规范.md) §6 | `app/backend/core/error_codes.py` |
| 16-3 | 全局异常处理器 | 注册 `AppError` / `AllProvidersFailedError` / `RequestValidationError` / `HTTPException` / 兜底 `Exception` 处理器，统一输出契约；未知异常对外回 `INTERNAL_ERROR` 通用文案、对内留脱敏堆栈 | `app/backend/core/exception_handlers.py`（main 与测试宿主共用） |
| 16-4 | 对外响应契约与前端展示 | 定义 `ErrorResponse{code, message, details?}`；前端 `src/lib/api.ts` 与 `StudioOperation` 按 `code` 展示可读文案，未知码兜底 `INTERNAL_ERROR` | `app/backend/schemas/errors.py`、`src/lib/api.ts`、前端错误展示组件 |
| 16-5 | 日志与敏感信息脱敏 | 日志只记 `code` / 端点 / 摘要；不打印 `DATABASE_URL`、AI key、Authorization、artifact 全文；`details` 过滤 password / token / api_key | `app/backend/core/log_redaction.py`、异常处理器 |
| 16-6 | 测试覆盖 | 单元：异常基类 / 映射 / 处理器；集成：各状态码分支返回 `{code,message}`；前端：错误展示改为 `message` 优先 | `app/backend/tests/unit/test_exceptions.py`、`tests/integration/test_error_contract.py`、前端错误解析工具 |

**实现结果**（验证摘要见 [实施记录](实施记录/2026-W45.md)）：

- 新增 `core/error_codes.py`（31 个 DOMAIN_REASON 码 + 中文 message 唯一来源）、`core/exceptions.py`（分级与 details 脱敏）、`core/exception_handlers.py`（统一注册）、`core/log_redaction.py`、`schemas/errors.py`。
- `main.py` 与接口测试宿主统一调用 `register_exception_handlers`，避免线上与测试契约漂移。
- studio / studio_ai / execution / auth / 依赖注入的错误分支迁移为 `AppError`；`AllProvidersFailedError` 保留逐家 provider/model/reason（脱敏）。
- 前端 `studio.ts` / `auth.ts` / `settings.ts` 改为 `message` 优先，并提供 `describeErrorCode`。
- 单测、错误契约集成、前端 `tsc` 均通过；接口集成因本机 PostgreSQL/Docker 不可用未完整执行。详见 [实施记录](实施记录/2026-W45.md)。

**影响面（已完成同步）**：

- **API 响应契约变更**：所有错误响应从 `{"detail": ...}` 直接切换为 `ErrorResponse{code, message, details?}`，**未做双写过渡**。
- **现有测试**：后端错误断言已改为断言 `code` / `message`；未迁移的模板路由由全局 `HTTPException` 处理器映射为中文通用文案。
- **前端**：`StudioOperation` 的错误捕获与展示、表单与预览的错误提示改为读取 `message`。
- **文档**：需求说明 §5 错误协议、测试矩阵、开发规范、命名规范已同步。

**决策已收敛（用户拍板）**：

| 决策点 | 结论 |
|---|---|
| 是否保留 `detail` 兼容字段 | **不保留，直接切换**，一次到位为 `ErrorResponse{code, message, details?}` |
| message 语言策略 | **仅中文**，写成用户能直接看懂的句子；不用 i18n key、不做中英双语 |
| 错误码命名规范 | **`DOMAIN_REASON`**（如 `STUDIO_BUILD_FAILED`），详见[命名规范](命名规范.md) §6 |
| 是否引入 `request_id` | **已决策暂缓**（见下方暂缓条目） |

**已决策暂缓：`request_id`**

- 决策：本轮**不引入** `request_id`，响应结构固定为 `ErrorResponse{code, message, details?}`。
- 暂缓理由：引入 `request_id` 需要新增一层中间件贯穿请求生命周期、注入日志上下文并同步改造日志格式与测试断言；当前优先级是「让错误先可读」，少这一层中间件可以更快落地，也避免错误契约一次改动面过大。
- 保留与不删除：本条不因暂缓而删除；后续引入时的落位为：新增请求 ID 中间件 → 异常处理器写入 `request_id` → `ErrorResponse` 增加 `request_id` 字段 → 日志与前端错误提示展示该 ID。届时需重新评估对 11 个接口与前端错误展示的改动面。

**建议时点**：P0 前置，早于 Phase 5（多用户 / 对外），且早于 Phase 17（认证与多用户隔离）。越晚改，错误契约被越多代码与测试依赖，回归成本越高。

### Phase 17：认证与多用户数据隔离（已完成）

> 按用户决策，登录/认证与多用户数据隔离**合并为同一件事实施**，不再作为两个独立事项；编号追加在末尾，建议实施时点紧随 Phase 16、早于 Phase 5（见「实现顺序与实施时点」）。

**状态**：已实施并完成本地验证；仅本地验证，未部署生产。验证摘要与遗留项见 [实施记录](实施记录/2026-W45.md)。

**现状（实施前）**：产品不提供登录入口；Studio 业务路由统一使用 `SHARED_CONTEXT = "studio-shared"` 读写 `projects` / `studio_messages` / `studio_versions`，不按 `user_id` 过滤。模板侧的认证路由与 `AuthContext` 仍存在，但不构成产品登录入口，Studio 数据也不归属任何真实用户。

**目标**：引入登录与会话，使 Studio 数据按登录用户归属并在所有查询上强制过滤；历史共享数据完成迁移与回填；补齐越权测试与前后端联调。所有认证失败分支沿用 Phase 16 的 `ErrorResponse` 契约（`AUTH_REQUIRED` 401、`AUTH_INVALID_CREDENTIALS` 401、`AUTH_TOKEN_EXPIRED` 401、`AUTH_EMAIL_TAKEN` 409、`AUTH_FORBIDDEN` 403）。

**实施结论（决策已定，不再变更）**：

1. **会话**：JWT 访问令牌，有效期 7 天，无 refresh token；`APP_AUTH_SECRET` 缺失时应用启动直接失败，禁止随机兜底密钥。
2. **登录方式**：仅邮箱/密码，不做 OAuth；模板 OIDC 路由已替换，前端 `AuthCallback`、`AuthContext`、`ProtectedAdminRoute` 一并移除。
3. **历史数据**：存量 `studio-shared` 数据与 `executions` 回填到幂等创建的 `legacy` 用户（`legacy@atoms.local`，无密码、不可登录），不删除、不置空。
4. **越权语义**：跨用户访问统一返回 **404 `RESOURCE_NOT_FOUND`**，不使用 403。理由：403 会暴露“资源存在但无权访问”，攻击者可据此枚举他人项目/版本 id；404 与“资源确实不存在”不可区分，牺牲少量可观测性换取不泄露存在性。
5. **公开边界**：`/auth/*` 与 `/health` 公开；`/studio/*` 全部要求登录，查询按 `user_id` 过滤，客户端不能通过请求体覆盖归属。

**可执行条目**：

| 序号 | 条目 | 落地内容 | 交付物 |
|---|---|---|---|
| 17-1 | 登录与会话 | 邮箱/密码注册、登录、`/me`、登出；JWT 7 天、无 refresh；未登录访问 Studio 接口返回 401 `AUTH_REQUIRED`。模板 OIDC 路由与前端认证回调已移除 | `app/frontend/src/pages/LoginPage.tsx`、`lib/auth.ts`、`routers/auth.py`、`services/auth.py` |
| 17-2 | 数据按 `user_id` 归属 | `projects` / `studio_messages` / `studio_versions` / `executions` 明确归属；新记录写入当前登录用户 `user_id`，`SHARED_CONTEXT` 常量已移除 | `models/*`、`routers/studio.py`、`services/execution.py` |
| 17-3 | 查询强制过滤 | 所有 Studio 读写查询按当前 `user_id` 过滤；跨用户访问统一 404 `RESOURCE_NOT_FOUND`；客户端请求体无法覆盖 `user_id` | `routers/studio.py` |
| 17-4 | 历史数据迁移与回填 | Alembic `c2d3e4f5a6b7`：users 增加 `password_hash` / `is_legacy` 与邮箱唯一索引；executions 增加非空 `user_id`；存量共享数据回填到幂等 `legacy` 用户；迁移可重复执行，附回滚说明 | `app/backend/alembic/versions/c2d3e4f5a6b7_add_multiuser_auth.py` |
| 17-5 | 越权访问测试 | 集成测试：A 用户不能读/写/删/恢复 B 用户的项目与版本、不能停止 B 的执行；未登录 401；伪造 `user_id` 无效；列表只返回本人项目 | `app/backend/tests/integration/test_studio_authz.py` |
| 17-6 | 前后端联调 | 登录页（注册/登录切换）、令牌写入 `localStorage.token`、401 统一跳转 `/login`；错误按中文 message 展示。界面集成链路尚未补登录前置，见遗留风险 | `app/frontend/src/pages/LoginPage.tsx`、`lib/api.ts` |

**影响面（排期必须评估）**：

- **数据库结构变更**：`users` / `executions` 新增认证与归属字段属于生产表结构变更，必须先做迁移评审与回填演练；存量 `projects` / `studio_messages` / `studio_versions` 的 `studio-shared` 归属同时回填为 `legacy`。
- **现有接口与测试**：11 个 Studio 接口全部要求登录态；后端接口集成已改为由测试宿主注入固定用户并按 `user_id` 隔离；前端集成尚未做登录前置改造（见遗留风险）。
- **前端**：新增登录页与令牌持久化（`localStorage.token`）；web-sdk 请求附带 Bearer 头，401 由 `onUnauthorized` 统一跳转 `/login`。
- **越权语义**：已确定为 404 + `RESOURCE_NOT_FOUND`（见「实施结论」）。前端只展示“资源不存在或已被删除”，不再出现“无权限”与“不存在”两套文案。
- **模板代码取舍**：Phase 17 只保留邮箱/密码会话与凭据校验所需部分；OIDC 路由、前端认证回调、AuthContext、ProtectedAdminRoute 均已移除，不引入租户、角色、用户管理后台。

**依赖与决策点（已全部关闭）**：

1. 会话方案：JWT 无状态，TTL 7 天；不做服务端会话表。
2. 登录方式：仅邮箱/密码；不做邮箱验证码、不做 OAuth。
3. 历史数据回填：幂等 `legacy` 用户，保留“历史共享数据”归属，不删除、不置空。
4. 跨用户访问：统一 404 `RESOURCE_NOT_FOUND`，不用 403。
5. 过期与刷新：不引入 refresh token；过期后返回 `AUTH_TOKEN_EXPIRED`，前端跳转登录重新登录。

**建议时点**：Phase 16 完成之后、Phase 5 之前（对外/多用户前必须）。越晚做，数据归属字段与查询过滤需要覆盖的代码路径越多，回填风险越大。

### Phase 18：多版本迭代稳定性（核心链路加固，已完成）

> 新增并排期于 2026-12-08。编号追加在末尾以保持既有引用稳定；实施时点前置于 Phase 5（见「实现顺序与实施时点」）。**状态：已完成（范围 1–8 + 迭代链路加固）。**

**核心问题**：

- 主输入框的新需求被当作全新需求，不带旧产物 HTML、旧需求和旧计划，生成语义上可能丢失旧功能。
- 预览区“修改意见”只带旧产物 HTML；`revision_note` 不落库，也没有新旧功能对比。

**目标**：让“提出新需求 / 修改意见 / 手动编辑”都成为可追溯的变更单，保证旧功能不被静默丢弃、修改意见可追溯、旧版本可解释、token 增长受控。本阶段涉及 Atoms 源码的版本模型、生成链路、上下文组装与前端版本详情；产物 HTML 仍是单份 HTML。

**范围（做）**：

1. **Iteration（变更单）语义层**：建立 Project → Iteration → Version → FeatureSnapshot 关系；持久化需求原文、修改意见、计划 JSON、Outline JSON、父版本/结果版本、摘要与 `context_manifest`。
2. **扩展版本记录**：新增 `iteration_id`、`parent_version_id`、`outline_json`、`revision_note`、`feature_snapshot`；用 `change_kind` 表示变更类型（`initial` / `revision` / `feature` / `manual_edit`），用 `generation_mode` 表示生成方式（`full` / `outline_patch` / `section_patch` / `fallback`）。
3. **统一入口**：主输入框与预览区“修改意见”统一为 `/changes` 入口；用规则判定 `initial` / `revision` / `feature` / `manual_edit`，手动编辑也创建 Iteration。
4. **上下文分层与预算**：L0 常驻上下文（规则、功能契约、计划摘要、Outline 紧凑版）约 1200–1500 token；L1 用 BM25 检索约 500–800；L2 父产物相关分节 ≤2500；L3 工具上下文 ≤200；按阶段设上限，超限按固定顺序裁剪并记录 `context_manifest`。
5. **生成模式**：`initial` / `feature` 重写整份产物 HTML；`revision` 基于父 Outline 做增量补丁并只替换受影响分节，失败回退整份；产物 HTML 顶层区块使用稳定标记。
6. **功能契约**：Outline 的 `features` 作为契约，按版本生成 feature snapshot；先做确定性覆盖检查和 diff，只有疑似移除且无法解释时才调用小模型确认。
7. **可追溯与可解释**：版本详情可查看对应 Iteration、父版本、生成模式、修改意见与功能变更摘要。
8. **测试**：确定性单元/集成/回归用例覆盖迭代判定、上下文裁剪、增量补丁、功能覆盖检查与回退路径；真实模型只做少量冒烟。

**明确不做**：

- 不重做工作台布局，只统一入口并补必要的版本详情展示；不改变产物 HTML 的单份形态。
- 不做多 Agent 编排、工具框架、生产预览与发布（仍属 Phase 5/6/8/9）。
- 不引入向量库/embedding；L1 沿用 Phase 11 的确定性 BM25。
- 不做多语言项目与构建流水线（Phase 15）。
- 不承诺“语义等价”的完整证明；只做功能契约覆盖检查 + diff + 必要的小模型确认。
- 不为全部历史版本批量回填 feature snapshot；新版本生成时写入，旧版本按需解释，缺失字段显式标注“未知”。

**验收标准**：

1. 在主输入框提出新需求时，上下文包含旧产物 HTML 的相关分节、旧需求、旧计划与旧 Outline 功能契约；旧功能不被静默丢弃；若疑似移除，必须给出显式说明或进入确认。
2. 主输入框与预览区“修改意见”都走 `/changes`，每次提交有且只有一条 Iteration 记录；`revision_note` 落库并可在版本详情追溯。
3. 版本记录具备 `iteration_id`、`parent_version_id`、`outline_json`、`revision_note`、`feature_snapshot`、`generation_mode`；旧版本可解释其父版本与生成模式。
4. 上下文按 L0–L3 分层与预算组装，超限按固定顺序裁剪，`context_manifest` 可审计；L0 常驻上下文约 1200–1500 token，L1 约 500–800，L2 ≤2500，L3 ≤200。
5. `initial` / `feature` 重写整份产物 HTML；`revision` 基于父 Outline 做增量补丁并只替换受影响分节，失败自动回退整份；产物 HTML 顶层区块稳定标记可校验。
6. Outline 的 `features` 形成版本级 feature snapshot；确定性覆盖检查与 diff 先行，只有疑似移除且无法解释时才调用小模型确认并留痕。
7. 新增测试覆盖上述路径；不依赖真实 AI 的确定性用例为主，真实模型冒烟不阻塞 CI。

**批次进度**：

| 批次 | 对应范围 | 状态 | 关键交付 |
|---|---|---|---|
| 1 | 范围 1、2 | 已完成 | Iteration 模型与迁移、版本扩展字段、持久化服务 |
| 2 | 范围 3 | 已完成 | `/changes` 统一入口、变更类型判定、`manual_edit` 落库 |
| 3 | 范围 4 | 已完成 | L0–L3 上下文分层、阶段 token 预算、`context_manifest` |
| 4–5 | 范围 5 | 已完成 | 稳定标记、Outline 增量补丁、分节替换、懒注入、确定性删除、悬空引用检查、命名统一 |
| 6 | 范围 6 | 已完成 | 功能契约快照、确定性 diff 与覆盖检查、疑似移除的小模型确认与留痕 |
| 7 | 范围 7 | 已完成 | 版本详情接口与页面、功能快照/差异展示、无快照显式标记 |
| 8 | 范围 8 | 已完成 | 历史版本 Iteration 与扩展字段幂等回填、缺失字段留空、无快照不补算 |
| 9 | 范围 4–6 加固 | 已完成 | 父功能清单作为生成合同、分节失败自动带旧页重试、重试失败才请求整页重做、未解释移除阻断发布、L2 按 `atoms:section` 切分、分阶段生成模式留痕、功能匹配归一化 |

**实施记录**：批次 1–6 见 [2026 年第 50 周实施记录](实施记录/2026-W50.md)，批次 7–9 见 [2026 年第 51 周实施记录](实施记录/2026-W51.md)。本文件只保留范围、验收、批次进度与排期；后续实施细节按周登记，不再写入 roadmap。

**依赖关系**：Phase 2（迭代链路与版本保存）、Phase 3（手动编辑入口）、Phase 4（真实模型按上下文改稿）；可复用 Phase 11 的 BM25 检索。不依赖 Phase 5/6/8/9，因此可前置于 Phase 5。

**排期与理由**：

- **估算 13 points / 2-3 周**。改动集中在版本与生成链路、上下文组装和测试，不需要外部基础设施。
- **已完成，Phase 5 顺延为下一轮首位**。理由：① 这是当前已上线主路径的高频缺陷，用户每次提出新需求都可能丢失旧功能；② 越晚修，Phase 5/6 引入多 Agent 与工具后，版本来源与上下文更复杂，回归成本更高；③ 体量可控且依赖已满足，可完整交付；④ Phase 5 是 21 points 的大工程，继续顺延不会产生新的半成品。实施进度见 [实施记录](实施记录/2026-W51.md)。
- **与 Phase 5 的关系**：Phase 18 先统一 Iteration / Version 语义，Phase 5 的版本卡、交接记录与审批可复用；Phase 5 仍依赖 Phase 4，不因本次排期改变依赖。

### Phase 19：行为验收与版本门禁（P0，下一轮首位）

> 新增并排期于 2026-12-16。编号追加在末尾以保持既有引用稳定；**状态：Phase 19 已完成（仅本地验证；镜像内 Chromium 未验证）**，Phase 20 第二批已完成（仅本地验证；零真实 AI）。实施记录见 [验收设计与测试](modules/验收设计与测试.md) 第 4 节与 [测试执行记录](测试执行记录.md)。

**要解决的问题**：当前生成链路只保证“HTML 能保存、能预览”，不保证“用户这次改动真的生效”。用户说“把分数改成 100”，产物可能只是把页面标签改掉、计分脚本没变；现有能力都无法判定这类“看起来改了、跑起来没改”的产物。

**为何现有 Phase 都不覆盖**：

- Phase 7 是静态安全扫描，扫描 HTML 文本，不启动页面、不执行脚本。
- Phase 18 的功能合同是 Outline 描述级 diff，不读 DOM、不执行交互。
- Phase 10 构建终端只展示 stdout/stderr 与阶段事件，不做通过/失败判定。
- Phase 5 Reviewer 只做本地结构与安全审计，不阻断；checkpoint 只恢复阶段，不判断产物行为。
- Phase 6 有沙箱与工具框架，但 Playwright 只存在于测试套件，没有接到产品链路。
- 现有测试策略与开发规范明确“不评估生成质量/语义/需求满足度”“不另设端到端测试层级”；Phase 19 以例外条款补上“用户明确要求的行为必须被验证”，见 [测试策略与规范](测试策略与规范.md) 与 [开发规范](开发规范.md)。

**目标**：把用户这次修改意见转成 1–5 条可执行断言，在 Phase 1 沙箱的真实 `preview_url` 上跑无头浏览器执行；全部通过才推进 `current_version`，失败返回 409，新版本以草稿态保留。

**范围（做）**：

1. **断言推导**：输入 `revision_note` + 父版本功能快照 + 父 Outline；确定性规则优先（数量、初始状态等可从快照直接得出），模型只做补全；模型输出必须过 JSON schema 与白名单，最多 5 条，每条能追溯到用户原话。
2. **断言原语（闭集）**：数量、文本/数值、属性、交互后状态、几何关系（不重叠/在边界内/对齐）、刷新后持久化、无未捕获异常与控制台错误、初始状态；闭集之外不新增原语。
3. **执行**：后端内嵌 Playwright（Python），导航到沙箱 `preview_url`；逐条执行并记录最小证据（选择器、期望、实际、耗时），不保存 HTML 与截图正文。
4. **差分判定**：新增断言必须“父版本失败、子版本通过”；父版本已验收的断言作为回归集全部执行；删除断言需用户显式确认。
5. **存储**：新增 `acceptance_reports`（`user_id`/`project_id`/`iteration_id`/`version_id`/`status`/`assertions`/`results`/`runner`/`duration`）；`studio_versions` 增加 `acceptance_status`；不存 HTML/截图正文。
6. **门禁**：通过才更新 `current_version`；失败或未验证返回 409，错误码 `STUDIO_ACCEPTANCE_FAILED` / `STUDIO_ACCEPTANCE_UNAVAILABLE`；SSE 只在既有 `log` 事件加一行摘要，不新增事件类型。
7. **沙箱不可用**：验收状态记 `unverified`，**阻断并要求用户确认**，不得当作通过；`revision` / `feature` 变更默认不可直接发布。
8. **失败处理**：最多一次“带失败证据重试”；仍失败才请用户确认整页重做；再失败给三选一（手动修、保留原版本、带风险发布并留痕）。
9. **纯样式/文案类变更**：状态 `not_applicable`，要求人工确认，界面不得显示“验收通过”。
10. **测试**：断言推导、原语、差分判定、门禁、沙箱不可用降级与 `not_applicable` 均为确定性用例；Playwright 执行器以受控页面替身与少量真实沙箱用例覆盖。

**明确不做**：

- 不做代码级定向编辑 / AST 改写（属 Phase 20）。
- 不做视觉像素 diff，不做截图对比。
- 不替代现有单元/集成测试层级，不改变“两层测试”的分层。
- 不涉及 Phase 8/9 的公网发布与托管；**验收门禁 / 版本门禁只决定项目 `current_version` 是否推进，不是发布上线**。
- 不承诺“语义等价”证明，只验证列出的可执行断言。

**第一批实施进度（2026-12-17）**：

| 批次 | 内容 | 状态 |
|---|---|---|
| 1-1 | `acceptance_reports` 表、`studio_versions.acceptance_status`、Alembic `r8m9n0a1b2c3` | 已完成 |
| 1-2 | 8 种闭集原语、确定性推导、模型补全 schema/白名单校验、最多 5 条 | 已完成（模型补全仅提供校验入口，未接真实模型） |
| 1-3 | 后端内嵌 Playwright 执行器：独立子进程、总/单条超时、URL 白名单、并发上限、最小证据 | 已完成；本机 Chromium 已安装 |
| 1-4 | `/changes`、`/artifact`、`/artifact/edit` 门禁：通过才推进 `current_version`；失败/未验证 409；SSE 只加一行 `log` | 已完成 |
| 1-5 | 差分判定（父失败子通过）、回归集、坏补丁拦截、`not_applicable` 人工确认 | 已完成 |
| 1-6 | 前端 409 提示与“未验收确认后发布”入口；版本 `acceptance_status` 类型 | 已完成（最小提示） |
| 1-7 | 单元/集成/真实 Playwright 静态 fixture 测试 | 已完成 |

**第二批实施进度（2026-12-17）**：

| 批次 | 内容 | 状态 |
|---|---|---|
| 2-1 | 失败证据回注生成链路自动重试一次：只回注断言 id/选择器/期望/实际/错误，次数上限可配且最多 1 次，报告记录 `attempt` / `retry_of_report_id`，SSE 追加一行，409 `details.acceptance` 增加 `attempts` / `retried` | 已完成（仅 `/changes`、`/artifact` 生成路径；手动编辑与 `/artifact/edit` 不重试） |
| 2-2 | 验收报告查询接口 `GET /projects/{id}/versions/{id}/acceptance` 与前端版本详情断言展示（状态/期望/实际/错误摘要，不含 HTML 与截图） | 已完成 |
| 2-3 | 失败终态决策 `POST .../acceptance/decision`：保留原版本 / 手动修复 / 带风险发布；风险发布必须显式确认并写 `acceptance_decisions` 审计 | 已完成 |
| 2-4 | 删除父版本回归断言必须显式确认：未确认记 `unverified` + `assertion_removal_required` 并阻断，确认后写入 `deleted_assertions_json` | 已完成（API 与测试；前端暂无选择删除断言的入口） |
| 2-5 | 真实 PostgreSQL schema + 真实 Docker 沙箱 `preview_url` + 真实 Playwright 全链路集成；非 2048 页面 fixture 的 `not_applicable` + 确认 | 已完成：真实链路 1 条通过；非 2048 用例覆盖首轮阻断、确认后 200、报告不含 failed |
| 2-6 | 镜像内 Chromium 验证 | 部署前阻塞：`libatomic1` 缺失已修 Dockerfile；本机 Debian 源仍不可达，未完成整镜像构建与容器内启动验证 |
| 2-7 | 真实模型断言补全接入 provider 链：修改意见 + 父功能/Outline → ≤5 条断言，过 JSON schema、原语白名单、`source_quote` 可追溯；失败/超限回退确定性规则 | 已完成（受控 provider 测试，零真实 AI） |
| 2-8 | `/artifact` 自动重试集成用例；版本详情展示 passed/failed/unverified 三类报告与最小证据 | 已完成 |

收尾批次未做：前端选择删除回归断言的入口；真实 AI 端到端调用（按约定不做）。

**验收标准**：

1. 2048 场景中“只改显示分数标签、计分脚本未变”的补丁必须被判**失败**，不得推进 `current_version`。
2. 开局 2 枚 / 0 分、四方向不越界、重开 2 枚 / 0 分三类行为能被断言覆盖并通过。
3. 沙箱不可用时状态为 `unverified` 并阻断，需用户确认后才可继续。
4. 差分：新增断言在父版本失败、在子版本通过；父版本已验收断言作为回归集全部执行。
5. 纯样式/文案变更返回 `not_applicable`，不显示“验收通过”。

**资源与隔离注意事项**：内嵌 Playwright 会增大后端镜像并抬高常驻内存（浏览器进程与系统依赖）；验收执行器必须与主站进程隔离（独立子进程或容器、独立超时、并发上限、失败即回收），只访问本机沙箱 `127.0.0.1:<port>` 的 `preview_url`，不允许出站到公网。具体隔离与资源上限见 [验收设计与测试](modules/验收设计与测试.md)。

**依赖关系**：Phase 1（沙箱 `preview_url`）、Phase 18（Iteration / 功能快照 / 版本语义）。不依赖 Phase 5/6/8/9。

**排期与理由**：

- **估算 13 points / 2-3 周**。改动集中在断言模型、执行器、报告存储与门禁，不需要外部基础设施。
- **下一轮首位**。理由：① 它是主链路正确性门禁，产物未验证就推进版本会直接影响用户信任；② Phase 5/6 的生产启用放大生成复杂度，越晚补验收，回归成本越高；③ 依赖已满足，可独立交付与回滚。
- **与 Phase 20 的关系**：Phase 19 只负责“判得对、拦得住”；失败后的修复回路与定向编辑由 Phase 20 承接，两者不交叉。

### Phase 20：运行修复回路与代码级编辑

> 新增并排期于 2026-12-16，依赖 Phase 19。**状态：第二批已完成（仅本地验证；零真实 AI 调用）**，排在 Phase 19 之后、Phase 5（生产启用）之前。

**目标**：把 Phase 19 的验收失败证据回注生成链路，形成“观察 → 定位 → 修复 → 复验”的受限循环；同时补样式/脚本的定向编辑通道，替代当前“纯 CSS/JS 改动只能整页重做”。

**范围（做）**：

1. **失败证据回注**：把失败断言的最小证据（选择器、期望、实际、错误摘要）作为结构化上下文回注 provider，不注入 HTML 全文与截图。
2. **定向修复**：优先在既有分节补丁通道内修复；样式与脚本改动允许走定向 patch（只替换受影响样式块/脚本块），失败再回退整页重做。
3. **强制整页重做**：定向 patch 无法表达或连续失败时显式走整页重做，并记录原因。
4. **复验**：每次修复后重跑 Phase 19 的断言集（含父版本回归集），通过才推进版本。
5. **预算与上限**：限制修复轮次、token 与总耗时；超限即停并交给用户决策，不无限重试。
6. **回归套件沉淀**：把父版本已验收的断言沉淀为项目的回归断言集，后续 `revision` / `feature` 默认全部执行。
7. **测试**：修复回路、预算上限、定向 patch 与整页重做回退、回归套件沉淀均为确定性用例。

**第一批实施进度（2026-12-17）**：

| 批次 | 内容 | 状态 |
|---|---|---|
| 1-1 | 修复计划与定位：从失败断言/最小证据/父产物定位 `style`、`script`、HTML 区块或整页，输出可审计计划（目标、原因、允许修改范围） | 已完成（确定性规则；区块级第一批仅定位，第二批已补齐执行） |
| 1-2 | 样式/脚本定向补丁：唯一 `<style>` / `<script>` 块的解析、应用与结构/标记校验；无法定位、补丁非法或应用失败回退整页重做 | 已完成（仅单一内联块；多块/外链脚本回退整页） |
| 1-3 | 受限复验回路：定向修复最多 2 轮，每轮重跑 Phase 19 验收（含父版本回归集）；通过才推进版本，仍失败保留草稿并走既有 409/决策入口 | 已完成（定向轮次后沿用 Phase 19 单次整页重试作为回退） |
| 1-4 | 审计：新增 `acceptance_repairs` 记录每轮计划、补丁目标、状态、结果报告与短原因；版本详情验收接口返回修复尝试 | 已完成（迁移 `t1o2p3q4r5s6`） |
| 1-5 | 前端版本详情展示定向修复尝试（轮次、目标、状态、原因、失败断言） | 已完成（最小展示） |
| 1-6 | 单元/集成测试：定位、补丁解析/应用/回退、轮次上限、回归断言、非法补丁不发布 | 已完成（零真实 AI；集成用 fake runner + 受控 provider） |

**第二批实施进度（2026-12-17）**：

| 批次 | 内容 | 状态 |
|---|---|---|
| 2-1 | 区块级定向执行：只替换目标带标记区块内部，校验区块 key 集合不变、未受影响区块逐字保留、结构校验通过；失败回退整页 | 已完成 |
| 2-2 | 多段 `<style>` / `<script>`：按失败选择器与稳定标记 id 唯一消歧；外链脚本、无法唯一消歧的多块回退整页并记录原因 | 已完成 |
| 2-3 | 真实模型定向补丁入口：失败证据 + 最小证据 + 修复计划 → 严格 JSON；schema、目标/范围、长度、逃逸与区块 key 校验；自动测试只用受控 provider | 已完成（真实模型调用未执行） |
| 2-4 | 前端补口：版本详情展示修复计划、每轮结果与最小证据；新增“删除失败回归断言”显式入口与二次确认 | 已完成 |
| 2-5 | 端到端 fixture：2048 类静态页面 + 真实 Playwright，覆盖几何失败 → 样式修复 → 复验通过 → 回归断言仍通过，以及越界补丁 → 409 不发布 | 已完成 |
| 2-6 | 测试与文档：ruff、相关 pytest、tsc、相关 vitest，更新 roadmap 与验收文档 | 已完成（全量 vitest 的既有 PlanCard 定时器 exit 1 单独记录） |

**第二批未做 / 遗留**：真实模型端到端定向修复调用（自动测试未发起真实 AI）；区块内容未做完整 HTML 标签平衡校验（沿用 Phase 18 结构校验）；部署镜像内 Chromium 启动仍为 Phase 19 遗留阻塞。

**第一批未做（第二批已补齐）**：区块级定向执行、多 `<style>`/`<script>` 与外链脚本的定向补丁、真实 AI 端到端修复调用（入口已接、未实测）。

**明确不做**：

- 不做无限重试或自动无限修复。
- 不做通用断言学习库 / 自动生成任意断言。
- 不做代码级 AST 重构与跨文件工程改造。

**依赖关系**：Phase 19（断言模型、报告、门禁）。Phase 20 不改变 Phase 19 的验收语义，只增加失败后的修复与定向编辑通道。

**排期与理由**：**估算 13 points / 2-3 周**；排在 Phase 19 之后，因为修复回路的输入是验收报告，没有报告就无法定位失败断言。

### Phase 21：产物工作区与版本快照

> 新增并排期于 2026-12-25，依赖 Phase 1、Phase 18、Phase 19。**状态：仅完成设计，未实施**；设计文档为 [产物工作区与版本快照设计](产物工作区与版本快照设计.md)。
>
> **前提变更（2026-12-25）**：产品决策把当前版本定格为 release 1.x，直接开发不兼容的 Atoms 2.0（不迁移旧实例项目与数据）。因此本节的 M0–M5 六步列迁移、B1 回填、B2 双写、B4 停写**仅适用于 1.x 维护线**；2.0 走 Phase 22 的 N0–N5，从空库开始、`studio_versions` 不含 `artifact_html`。

**目标**：把产物内容的权威位置从 `studio_versions.artifact_html` 迁到持久工作区目录树；版本是该目录的不可变快照；数据库只保存版本目录、指针与审计元数据；Git 只作为可导出的审计副本，不进入内核读路径。

**范围（做）**：

1. **工作区**：`ARTIFACT_ROOT` 下按用户哈希/项目组织持久目录；单项目一个树，先只承载 `src/index.html`，预留 `public/` 与 `site.json`。
2. **快照**：版本=目录不可变副本 + `snapshot.json`（树摘要、入口、字节数、契约摘要）；默认整目录拷贝，介质可替换。
3. **数据库目录化**：`studio_versions` 增加 `snapshot_id/snapshot_digest/snapshot_bytes/entry_path/snapshot_state/snapshot_reused/content_sha256`；新增 `workspace_repairs` 审计；`acceptance_reports` 增加 `content_sha256`；`artifact_html` 降级为迁移期兼容列。
4. **读取与预览**：版本详情、项目当前产物、预览、父版本差分预览都改从快照取；快照缺失明确失败，不回退旧文本列。
5. **恢复**：用目标快照原子覆盖工作区并移动指针，不新增版本、不改写历史；失败按对账规则收敛。
6. **迁移**：M0 影子写入 → M1 回填 → M2 双写 → M3 切读 → M4 停写 → M5 删列，每步有开关可回滚。另有“丢弃历史”支线：只导入每个项目的当前版本（可选保留失败草稿），旧版本正文标记 `discarded`；前提是接受旧版本不可回看/回滚/差分，且当前版本正文完整。当前库仅 9 个项目、15 个版本、正文约 191 KB，**默认不推荐丢弃**，详见设计文档 §3.5。
7. **手动编辑**：提交全部/丢弃全部、单文件前后对比、契约 patch、失败现场与 `unverified` 一次确认（承接既有手动编辑契约设计）。
8. **可选导出**：Git/tar 审计导出，失败不影响内核；镜像内装 git 属于部署增强。

**分批实施进度（2026-12-25，全部未开始）**：

| 批次 | 内容 | 依赖 | 验证方式 | 回滚点 |
|---|---|---|---|---|
| B0 | 配置、路径安全、快照/清单服务、暂存与原子替换、影子写入、迁移加列 | 无 | 单测路径逃逸/摘要稳定/锁；集成影子快照与 DB 全等 | 关影子开关，新列可空 |
| B1 | 历史版本回填快照，幂等与断点 | B0 | 逐版本摘要对比、重跑不重复 | 删快照重跑，不动 DB |
| B2 | 新版本双写快照 + `artifact_html` | B1 | 新旧内容逐一相等，现网回归不变 | 关快照写入 |
| B3 | 读路径与预览切快照；恢复改快照覆盖；缺快照修复 | B2 | 版本/项目/预览/恢复对照旧行为 | `ARTIFACT_READ_SOURCE=db` |
| B4 | 停止写 `artifact_html`，列可空 | B3 | API 形状不变，老项目可读 | 重开双写并从快照回填 |
| B5 | 手动编辑提交全部/丢弃全部、前后对比、契约 patch、失败现场 | B4 | 成功/失败/丢弃/契约更新四类集成 | 回旧手动编辑入口 |
| B6 | 可选 Git/tar 导出、配额、回收站、对账定时任务 | B4 | 导出可重建、配额超限、恢复演练 | 停导出/停定时任务 |

**验收标准**：

1. 生成成功时，版本行、快照清单、`current_version`、预览与验收报告摘要一致；失败时版本保留草稿、指针不动。
2. 回填与切读后，项目详情、版本详情、预览、恢复的响应字段与旧行为逐字段一致。
3. 手动编辑“提交全部”生成新版本，“丢弃全部”不产生版本；前后对比只含入口文件且限长。
4. 恢复后工作区内容等于目标快照，后续版本号继续递增，历史快照不变。
5. 快照缺失、孤儿快照、DB 插入失败、预览不可用都能收敛且不静默丢数据。
6. 任意阶段都可用开关回滚到数据库文本列读取。

**明确不做**：

- 不做多文件/多语言生成与构建流水线；只把目录、快照、预览扩到能承载。
- 不做发布、独立环境、用户应用数据库与“恢复时同步数据库”开关。
- 不做 Remix、版本预览图、发布绑定版本。
- 不把 Git 放进内核读写路径，不做远程仓库与 push。
- 不改验收门禁语义，只换内容来源。

**依赖关系**：Phase 1（沙箱与预览）、Phase 18（版本语义）、Phase 19（验收报告与门禁）。不依赖 Phase 5/6/8/9。

**排期与理由**：估算 13 points / 2-3 周；B0–B4 是纯存储迁移、用户无感，可先行；B5 才交付手动编辑新体验。理由：当前版本历史是数据库大文本，无法做文件级对比、导出与多文件扩展；越晚迁移，`artifact_html` 数据量与迁移窗口越大。

**决策记录**：D1 事实来源改为工作区目录树 + 不可变快照（取消“DB 权威 + Git 派生”与“Git 权威”的主方案比较）；D2 快照不自动删除；D3 契约 patch 仍按保守白名单；D4 手动编辑安全扫描先 `warn` 后 `block`；D5 默认整目录拷贝；D6 恢复=快照覆盖工作区 + 指针移动；D7 预览只认已提交快照。详见设计文档 §8。

### Phase 22：Atoms 2.0（不兼容重建）

> 新增并排期于 2026-12-25。**状态：仅完成设计与分批，未实施**。设计文档为 [产物工作区与版本快照设计](产物工作区与版本快照设计.md) §3.6/§7.1。

**前提**：当前 Atoms 定格为 release 1.x；2.0 **不向后兼容**，不读取、不迁移 1.x 的项目、版本、正文与工作区。2.0 从全新数据库、全新工作区根、全新部署开始，`studio_versions` 从第一天就没有 `artifact_html` 列。

**直接消失的步骤**：M0 影子写入、M1 历史回填、M2 双写、M3 切读开关、M4 停写、M5 删列全部消失；B1 回填、B2 双写与新旧全等验证、B4 停写与“老项目仍可读”回归也消失；缺快照回退数据库文本的逻辑不存在。**不能消失的**：B0 底座（配置/路径/暂存/快照/锁/配额）、B3 的读路径（作为唯一读法从第一天实现）、B5 手动编辑、B6 运维与导出；以及账号与 AI Key、验收报告与契约、Iteration/版本语义、1.x 与 2.0 并存。

**实现批次**：

| 批次 | 内容 | 依赖 | 独立验证 | 回滚点 |
|---|---|---|---|---|
| N0 | 1.x 定格（`release/1.x` + tag）；2.0 新库初始迁移（无 `artifact_html`）；新工作区根；`schema_meta` 与启动命名空间校验；快照/暂存/锁；单文件写读与快照预览 | 无 | 空库启动；指向 1.x 库拒绝启动；建项目→生成→快照→预览闭环 | 开发环境删库/删卷重建，1.x 不受影响 |
| N1 | 版本卡、Iteration、契约与功能快照、验收报告绑定 `content_sha256`、门禁、恢复=快照覆盖工作区 | N0 | 成功推进版本；失败保留草稿；恢复内容等于快照；报告与内容摘要一致 | 关闭 2.0 入口，回到空库演示 |
| N2 | 手动编辑：提交全部/丢弃全部、单文件对比、契约 patch、失败现场、`unverified` 一次确认 | N1 | 成功/失败/丢弃/契约更新四类集成 | 关闭手动编辑入口 |
| N3 | 账号与 AI Key（条件批）：选 B 做身份+加密 Key 导入，选 C 接外部身份；选 A 跳过 | N0、用户决策 | 导入后可登录、Key 可用；项目与版本仍为空 | 清空 2.0 账号表重来 |
| N4 | 配额、回收站、对账、可选 Git/tar 导出、备份演练、release 标签监控 | N1 | 导出可重建；配额超限；备份恢复演练 | 停导出/停定时任务 |
| N5 | 旧实例处置：冻结只读、导出归档、销毁（需用户先拍板） | N0、用户决策 | 只读不可写；归档可校验；销毁签收 | 冻结可解冻；归档期内可恢复；销毁不可逆 |

**验收标准**：2.0 空库可完成“建项目→生成→快照→预览→验收→手动编辑→恢复”闭环；1.x 库被启动校验拒绝；不迁移也能解释“版本=目录快照”；账号策略按拍板结果可验证；旧实例处置有书面签收。

**需用户拍板**：D8 旧实例处置（冻结/归档/销毁，推荐先冻结+归档再销毁）；D9 账号与 Key（A 全新注册 / B 只导入身份与加密 Key / C 外部身份，按用户量选 A 或 B）；D10 数据库形态（推荐独立库+独立角色，同库新 schema 仅限开发）。

**明确不做**：不迁移 1.x 项目/版本/正文/工作区；不做兼容层与双读；不做 1.x 与 2.0 共用库或共用产物卷；不把发布能力（Phase 8/9）塞进本期。

**依赖关系**：复用 Phase 21 的设计（目录树、快照、预览、手动编辑），但去掉全部迁移步骤；不依赖 Phase 5/6/8/9。1.x 维护线与 2.0 开发线可并行，但不能共用数据库与卷。

## Atoms 已实现但我们尚未规划的产品点（备忘）

以下是 Atoms 官网/帮助中心体现、但未排入上述 Phase 的能力，留作后续讨论：

- **SEO 优化（Sarah 角色）**：针对 Web 项目的 SEO 内容规划与改进。
- **广告投放（Adrian 角色）**：Google Ads 准备与分析。
- **积分/用量计费**：每轮对话显示 Credits used，工作区余额管理。
- **密钥与密钥管理**：独立于源码的 secrets 管理，不在对话中粘贴密钥。
- **分享与导出**：Share（打开 Atoms 项目本身）vs Publish（打开成品网站），导出项目 ZIP。
- **磁盘空间管理**：查看存储用量、清理大文件。
- **多模型选择**：用户可在消息中用 `#` 指定模型（Anthropic / Gemini / Open models）。

## 能力扩展规划：Phase 13–15（多语言 / 动态后端 / 自选 AI API）

> 以下三项已并入阶段总览表，作为 Phase 13（用户自选 AI API）、Phase 14（动态后端 / 前后端分离）、Phase 15（多语言 / 多文件项目）与其他 Phase 并列。此节保留现状、排序理由与决策点。

### 现状答复（均为「不支持」）

| 问题 | 现状 | 关键约束 |
|---|---|---|
| 除 HTML 外的其他语言 | ❌ 仅支持单文件 HTML | `sanitize_html` 强约束 `<!DOCTYPE html>…</html>`，`validate_artifact_html` 要求 `<body`/`</html>` |
| 动态逻辑 / 前后端分离 | ❌ 无后端运行时 | 沙箱为 `nginx:alpine` 只读静态托管，产物只有内联 JS，无 API 层、无持久化、无出站 |
| 用户自选 AI API | ❌ 仅平台侧 env 配置 | 模型硬编码于 `MODEL_PROFILES`（glm-4.7-flash），key 由 `APP_AI_BASE_URL`/`APP_AI_KEY` 环境变量注入，终端用户不可自选 |

### 排序理由

1. **用户自选 AI API**：改动最小（把模型配置从「平台环境变量」下沉为「用户级配置」）、价值最直接（用户用自己的 key 免去平台成本与限流、可换更强模型），且是后两项的「质量杠杆」——更好的模型才能稳定产出复杂后端代码。故最优先。
2. **动态后端 / 前后端分离**：产品形态从「静态原型」跃迁到「可运行 Web 应用」，价值高，但需先扩展沙箱运行时（Node/Python 进程 + 网络/密钥/持久化策略），代价大，故次之。
3. **多语言 / 多文件项目**：复杂度最高（依赖安装 + 构建流水线 + 供应链安全），且依赖「动态后端」运行时打底，故最后。

### 与既有 Phase 的关系

- 「用户自选 AI API」是对 Phase 4 的增强，可与 Phase 5/6 并行启动，并应处理「用户 key 的加密存储与轮换」（对应 P1 密钥管理）。
- 「动态后端」的产物运行时沙箱，应与 Phase 6 已规划的「工具沙箱（需执行代码、可能出站/写文件）」统一设计，共享 Docker 基础设施但独立隔离策略。
- 「多语言/多文件」可复用 Phase 3 编辑器已预留的「文件树 / 编辑会话」方向，以及 Phase 9 发布的产物托管。

### 各规划项的关键决策点（启动时定）

- 自选 AI API：支持哪些厂商预设；用户 key 的加密与用量统计归属；模型参数（max_tokens/温度）是否让用户可调。
- 动态后端：运行时选型（优先 Node.js 还是 Python，或两者）；出站网络白名单；持久化（临时卷 vs 数据库服务）；密钥如何注入产物。
- 多语言/多文件：构建环境（Docker 多阶段 vs DevContainer）；依赖供应链审计（npm audit / pip-audit）；构建超时与资源配额；产物缓存与增量构建。
