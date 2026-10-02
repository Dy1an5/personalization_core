# Personalization Core v0.5.0 实施进度

更新时间：2026-10-02

## 当前状态

| 项目 | 状态 |
| --- | --- |
| 当前版本 | v0.5.0 |
| 主题 | 反馈、评估与可观测闭环 |
| 计划进度 | 28/28 Step |
| 当前 Phase | Phase 6：文档与发布门禁（已完成） |
| 当前 Step | Step 6.2 完成 |
| 下一步 | 等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行 |
| 计划文件 | work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md |
| 开发基线 | v0.4.0 ContextBundle、append-only Event、Feature/Profile 重建、Subject export/purge 和通用 evaluation |
| 工作区状态 | 本计划初始化时 `git status --short --branch --untracked-files=all` 为干净 |

## 执行规则

- 一次只执行一个 Step；开始时将该 Step 从 [ ] 改为 [~]。
- 只有目标测试、必要回归、验收、Git 检查和 Commit 全部完成后，才能改为 [x]。
- 完成后记录涉及文件及作用、验证命令和结果、Commit message/hash、遗留问题和下一步，然后停止。
- 任何时候最多一个 [~]；存在架构偏差时标记 [!] 并停止等待决策。
- 不自动 push，不改写共享历史；测试树忽略约定和 SQLite 提升权限复核规则沿用 AGENTS.md。
- 本文件初始化不代表开始 Step 0.1。

## Step 状态

### Phase 0：基线审计与契约冻结

- [x] Step 0.1 审计 Event、重建、Context、评估与隐私基线
- [x] Step 0.2 冻结反馈、追踪、重放与低置信度契约

### Phase 1：反馈事实与可观测追踪

- [x] Step 1.1 定义反馈 Event 结构和分类
- [x] Step 1.2 接入反馈 Event 写入与作用域校验
- [x] Step 1.3 定义 Context 使用与 Provider 执行摘要契约
- [x] Step 1.4 将调用追踪记录为追加式 Event
- [x] Step 1.5 扩展导出、删除与 purge 的追踪覆盖
- [x] Step 1.6 将明确纠正写为有 Event 证据的显式 Memory

### Phase 2：从事实重放派生结果

- [x] Step 2.1 定义有版本的重放请求、范围和报告
- [x] Step 2.2 实现 Feature 与 Profile 确定性重放协调
- [x] Step 2.3 实现 Context 重放和输出差异摘要
- [x] Step 2.4 验证重放隔离、幂等性和历史可解释性

### Phase 3：通用离线评测和指标

- [x] Step 3.1 定义领域无关评测 case 与数据集元数据
- [x] Step 3.2 实现 Feature 提取、偏好准确率和证据覆盖率指标
- [x] Step 3.3 实现置信度校准指标及分桶报告
- [x] Step 3.4 实现 Context 相关性、约束、冲突和 token 效率指标
- [x] Step 3.5 接入离线回放评测运行器、报告与 CLI

### Phase 4：Provider 对比与线上反馈评测

- [x] Step 4.1 定义 Provider 对比输入、运行记录与公平比较规则
- [x] Step 4.2 实现不绑定厂商的 Provider 对比评测执行器
- [x] Step 4.3 定义线上反馈评测窗口和聚合指标
- [x] Step 4.4 实现线上反馈指标查询与租户隔离

### Phase 5：低置信度策略及公共入口

- [x] Step 5.1 定义低置信度处置策略及决策结果
- [x] Step 5.2 将置信度门控接入 Context/推断交接边界
- [x] Step 5.3 暴露反馈与追踪的 Python/Embedded API
- [x] Step 5.4 暴露 HTTP/Remote SDK 反馈和评估边界
- [x] Step 5.5 验证完整反馈闭环、隐私和跨租户隔离

### Phase 6：文档与发布门禁

- [x] Step 6.1 完成反馈、追踪、重放和评测文档
- [x] Step 6.2 完成 v0.5.0 全量验证与发布准备

## 执行记录

### 计划初始化（2026-09-23）

- 实际操作：新建 `work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md`，定义 7 个 Phase、28 个 Step；新建本进度文件；更新 `AGENTS.md` 的当前版本和文档指针；在 `work_docs/MAINTENANCE.md` 增加 MNT-0012。
- 验证：28 个详细 Step、总览和 progress 数量一致；11 个必需小节各出现 28 次；`git diff --check` 通过。运行时代码、migration 和依赖未修改。
- Commit message/hash：`docs(plan): define v0.5 feedback evaluation roadmap` / `20a043e4d4f641201fc97cf56740980412ca22ef`。
- 遗留问题：无架构待确认项；Context/Provider 追踪采用追加式 Event，决策已由用户确认。
- 下一步：Step 0.1 — 审计 Event、重建、Context、评估与隐私基线；等待用户明确要求执行。

### Step 0.1 — 审计 Event、重建、Context、评估与隐私基线（2026-09-23）

- 实际操作：只读审计现有基线并产出可引用清单，**未修改任何运行时代码、DTO、API、数据库、migration 或依赖**。用四个 Explore 子代理并行审计 Event 子系统、rebuild/feature/profile/context、subject export/purge、evaluation+UoW+装配，再对决定性符号做人工抽样核实。
- 涉及文件及作用：
  - 新增 `work_docs/plan/v0.5-baseline-audit.md`：v0.5.0 实施基线事实清单——Event 存储/幂等/过滤能力与列宽上限、properties 为无上限 `JSONType`、FeatureState `replace_states` 破坏性覆盖、Profile 追加 revision、Context 单一 policy 版本且写外部索引、export/purge 类型无关地覆盖新 Event properties、evaluation 严格 typed 模型与 `_result` 非零分母、UoW 工厂可铸造隔离 dry-run、公共面冻结点，以及对计划 4 项验收的逐条对照与 §8 非阻塞限制清单。
  - `work_docs/progress/progress_v0.5.0.md`：Step 0.1 置 `[x]`，状态表推进到 1/28、下一步 Step 0.2，并新增本执行记录。
- 关键结论：反馈/追踪可纯 Event-only 落库（无新表/migration）；重放隔离可行（独立 `uow_factory` + 不 `commit` 自动回滚，需规避 `_start_run` 预提交与 `replace_states`）；export/purge 自动覆盖新 properties，仅需 Step 1.5 补回归测试；**无架构级阻塞，未标记 `[!]`**。
- 验证命令与结果：
  - `git status --short --branch --untracked-files=all`：进入前干净。
  - 抽样核实（`ports/repositories.py` `EventFilter`、`sqlalchemy_models.py` `properties JSONType`、`repositories.py:1147` `replace_states` delete+upsert、`migrations/versions/` head `0006`）：与审计一致。
  - 只读基线测试 `env UV_NO_SYNC=1 uv run pytest -q tests/unit/domain/test_event_idempotency.py tests/unit/domain/test_event_json_stability.py` → 58 passed（无运行时代码改动，行为不变）。
  - `git diff --check` → 通过（exit 0）。
- Commit message/hash：`docs(plan): audit v0.5 implementation baseline` / `9377bcb1e383572e20c500672f348926e4577de9`。
- 遗留问题：§8 列出 10 条非阻塞限制（EventFilter 查询能力、列宽上限、FeatureState 无历史版本、Context 单版本、非确定性来源、audit 按键名脱敏、无单事件删除、export 内存物化、evaluation 集合非插件式、公共面冻结），全部在 Step 0.2 契约冻结时消化，无需换架构。
- 下一步：Step 0.2 — 冻结反馈、追踪、重放与低置信度契约（新增 `docs/feedback-contract-v0.5.md`）。

### Step 0.2 — 冻结反馈、追踪、重放与低置信度契约（2026-09-23）

- 实际操作：把计划 §2/§6 的原则落成具体、可实现、隐私受限的事件契约文档；**未修改任何运行时代码、DTO、API、数据库、migration、依赖或既有 Event 公共 schema**。
- 涉及文件及作用：
  - 新增 `docs/feedback-contract-v0.5.md`：冻结 9 条不变量（Event-only、scope 注入、不回写派生、零正文、版本+证据、非破坏重放默认、三类评估分离、低置信度仅建议、零 migration）；Event type/schema_version 命名表（`feedback.recorded`/`trace.context_usage`/`trace.provider_execution`，全部 ≤100 列宽）；幂等与 trace_id/decision_id 关联与派生键规则；`FeedbackKind` 6 值与 `FeedbackEventPayload`/`change` 字段表；`ContextUsageTrace`/`ProviderExecutionTrace` 允许/禁止字段表与 canonical digest 规范；§6 冻结大小上限（properties≤8KiB、各 id 列表≤100、digest 64hex、value≤512、metadata≤16 键、无正文）；时间语义；`ReplayRequest`/`ReplayReport` 与 dry-run 不覆盖保证（隔离 UoW + 不 commit + 抑制 replace_states/ProcessingRun 预提交）；三类评估数据来源边界；低置信度 5 值处置语义与固定 gate 顺序；export/purge 覆盖；3 段可解析示例；§13 兼容性（不 bump 版本、migration head 仍 `0006`）。
  - `work_docs/progress/progress_v0.5.0.md`：Step 0.2 置 `[x]`，状态表推进 2/28、Phase 0 完成、下一步 Step 1.1。
- 验证命令与结果：
  - JSON 代码块校验：3 段 `json` 块全部 `json.loads` 通过。
  - Markdown 链接/表格校验：无失效相对链接；4 处表格内反引号枚举已转义为 `\|`，复检“表格内未转义竖线”=0。
  - `git diff --check` → 通过（clean）。
  - 只读，无运行时代码改动，故无需重跑测试套件。
- Commit message/hash：`docs(feedback): freeze v0.5 event contracts` / `c886b643e28770456df6ee8cf007055480416b39`。
- 遗留问题：无未决契约项；§8 基线限制已在对应小节给出冻结处理（EventFilter 读取用 occurred_at、无历史 FeatureState 精确重放列为“不可精确重放”、Context 单 policy 版本返回不可重放原因）。无需新增表/migration。
- 下一步：Step 1.1 — 定义反馈 Event 结构和分类（新增 `domain/feedback.py` + `tests/unit/domain/test_feedback.py`）。

### Step 1.1 — 定义反馈 Event 结构和分类（2026-09-23）

- 实际操作：实现严格、隐私受限的反馈 domain DTO，把 `FeedbackKind` 与结构化纠正表达为可转成 `EventCreate` 的 append-only 输入；不写数据库、不加 HTTP/SDK、不投影成 Memory/Profile。
- 涉及文件及作用：
  - `src/personalization_core/domain/enums.py`：新增 `FeedbackKind`（shown/accepted/rejected/skipped/modified/corrected）与 `FeedbackAssertion`（set/clear/affirm/negate）枚举。
  - 新增 `src/personalization_core/domain/feedback.py`：`FeedbackChange`（结构化纠正，value 有界、polarity 禁 neutral）、`FeedbackEventPayload`（`schema_version` Literal、trace_id UUID 规范化、target 成对、change 仅限 modified/corrected、metadata ≤16 键/值长度/有限 JSON、properties ≤8KiB）与 `to_event_create()`/`to_properties()`/`derive_idempotency_key()`（键排除 metadata，幂等重试去重）。常量 `FEEDBACK_EVENT_TYPE`/`FEEDBACK_SCHEMA_VERSION`。
  - `src/personalization_core/domain/__init__.py`：导出 4 个新公共名，`__all__` 保持字母序唯一。
  - `tests/unit/domain/test_public_api.py`：冻结快照加入 4 名。
  - `tests/unit/domain/test_strict_models.py`：把两个新模型登记进 `VALUE_PAYLOADS`（extra=forbid、额外字段与非法字段回归）。
  - 新增 `tests/unit/domain/test_feedback.py`：枚举全类型、纠正 payload、to_event_create 包络、派生键稳定/区分、trace_id/target/polarity/schema_version/额外字段/空必填/naive 时间/非有限数/大小边界等。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/domain` → 通过（含新 30 例与 strict/public-api 回归）。
  - `uv run pytest -q -m unit` → 1033 passed, 309 deselected。
  - `uv run ruff format --check src tests` → 270 files already formatted；`uv run ruff check src tests` → All checks passed；`uv run pyright src/personalization_core` → 0 errors。
  - `git diff --check` → 通过。
- Commit message/hash：`feat(feedback): define feedback event contracts` / `b4216aa27e28812523198f7969c305d9ce1b78cd`。
- 遗留问题：无。properties 8KiB 校验为纵深防御（各字段上限已把合法总量约束到 ~4KiB，最大合法 payload 测试确认 ≤8192）。
- 下一步：Step 1.2 — 接入反馈 Event 写入与作用域校验（新增 `application/feedback_service.py` + unit/contract 测试）。

### Step 1.2 — 接入反馈 Event 写入与作用域校验（2026-09-23）

- 实际操作：新增应用服务把已校验的反馈事实经现有 `EventService` 落库为 append-only Event，复用其幂等与事务，并强制 `(tenant_id, namespace, subject_id)` 隔离；反馈不直接改 Profile。未新增专用表/migration，未暴露外部 API。
- 涉及文件及作用：
  - 新增 `src/personalization_core/application/feedback_service.py`：`FeedbackService.record(subject, payload)` 用 `payload.to_event_create()` 构造 `EventIngestionInput` 并委托 `EventService.ingest_event`；当 `trace_id` 存在时，先在 subject 作用域内用 `uow.events.get` 校验目标 Event 存在，跨作用域/缺失统一抛 `InvalidArgumentError`（不区分以杜绝存在性探测）；主体由服务参数注入，payload 不含 tenant。
  - `src/personalization_core/application/__init__.py`：导出 `FeedbackService`（import 位置按 isort）。
  - 新增 `tests/unit/application/test_feedback_service.py`：合法落库（event_type/schema_version/properties/event-backed evidence）、重复提交 replay、派生键 replay、同键不同内容 conflict、缺失 trace 拒绝、有效 trace 接受、跨作用域 trace 统一拒绝、跨 subject 不可见、纠正不改 envelope polarity。
  - 新增 `tests/contract/test_feedback_service.py`：反馈可经 `get_by_idempotency_key`/`list` 取回且 schema_version 保留；他租户 `get`/`get_by_idempotency_key` 均 None。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/application/test_feedback_service.py tests/contract/test_feedback_service.py tests/unit/application/test_event_service.py tests/contract/test_event_extensions.py` → 24 passed。
  - `-m "unit or contract"` 全量回归 → 1223 passed, 130 deselected。
  - `uv run ruff format --check src tests` → 273 files already formatted；`ruff check src tests` → All checks passed；`pyright src/personalization_core/application` 与新增两测试文件 → 0 errors；`git diff --check` 通过。
- 关键语义确认：派生 `idempotency_key` 虽排除 metadata，但内容摘要含 properties，因此“相同键 + 不同内容”判为 CONFLICT，重试必须逐字节一致；已在测试与进度记录中体现。
- Commit message/hash：`feat(feedback): persist scoped feedback events` / `d9fa0054110913625e8d841177fef9ffb7eb2da8`。
- 遗留问题：无。trace 事件本体在 Step 1.4 落库后，Step 1.2 的存在性校验即对真实 trace 生效（当前用普通 Event 验证作用域判定逻辑）。
- 下一步：Step 1.3 — 定义 Context 使用与 Provider 执行摘要契约（新增 `domain/traces.py` + 测试）。

### Step 1.3 — 定义 Context 使用与 Provider 执行摘要契约（2026-09-23）

- 实际操作：新增无敏感正文的调用追踪 domain payload，冻结 Context usage 与 Provider execution 的字段白名单、大小上限与 canonical digest 规范；不写 Event、不改 ContextService、不做调用方自动埋点。
- 涉及文件及作用：
  - `src/personalization_core/domain/enums.py`：新增 `TraceStatus`（ok/error/skipped）。
  - 新增 `src/personalization_core/domain/traces.py`：`ContextUsageTrace`（trace_id 归一 UUID、Context 算法/策略版本、as_of、memory_ids/evidence_ids/feature_state_keys 去重+排序+≤100、section_counts ≤10 非负、bundle_digest 64hex）与 `ProviderExecutionTrace`（trace_id/context_trace_id、provider name/version、input contract version、status、error_code 仅 error 时且 error 必填、result_digest、result_summary ≤16 键/值有界、无正文）；共享 `_TraceBase` 做 properties ≤8KiB 与 `canonical_digest()`（`canonical_json_bytes`，排序列表 → 跨进程稳定）。常量 event_type/schema_version 串。
  - `domain/__init__.py`：导出 `ContextUsageTrace`/`ProviderExecutionTrace`/`TraceStatus`，`__all__` 保持字母序。
  - `tests/unit/domain/test_public_api.py`、`tests/unit/domain/test_strict_models.py`：登记新模型/枚举进冻结快照与 `VALUE_PAYLOADS`。
  - 新增 `tests/unit/domain/test_traces.py`：digest 与 id 顺序无关/确定性、空引用、列表上限与去重、section_counts 排序/非负/上限、UUID、digest 格式、未知版本/额外字段（raw_response）拒绝、status↔error_code 一致、skipped 免 digest、result_summary 非有限/超长/超键拒绝、无正文字段。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/domain/test_traces.py tests/unit/domain/test_public_api.py tests/unit/domain/test_strict_models.py` → 136 passed。
  - `-m "unit or contract"` → 1246 passed, 130 deselected。
  - `ruff format --check src tests` → 275 files already formatted；`ruff check src tests` → All checks passed；`pyright src/personalization_core/domain tests/unit/domain/test_traces.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(trace): define privacy-safe execution traces` / `52bfdc0424309f44a9acfe8142be803b12d0b283`。
- 遗留问题：无。canonical digest 依赖 id 列表在验证期已排序去重；调用方产生 bundle_digest/result_digest 需自行按 §5 canonical 规范，Step 1.4 仅存取不重算。
- 下一步：Step 1.4 — 将调用追踪记录为追加式 Event（新增 `application/trace_service.py` + 查询扩展 + 测试）。

### Step 1.4 — 将调用追踪记录为追加式 Event（2026-09-23）

- 实际操作：新增应用服务把 Context/Provider 追踪按不同 `event_type` 落为 versioned-properties 的 append-only Event，并按 `SubjectRef` + 时间窗 + 分页读取，仅返回经 schema 再校验的摘要。复用现有 `EventService`/`EventRepository`/`EventFilter`/`Page`，**未新增表/migration、未修改 port、未在 Context 请求内隐式持久化、未加 HTTP 路由**。
- 范围说明：基线 §1.3 确认现有 `EventFilter`（event_type + occurred 窗）与 `Page` 已满足本步“scope/time/type”查询，故计划文件清单中“修改 Event 查询过滤/Repository/UoW”一项**无需执行**（保持最小改动、migration head 不变）。feedback↔trace 的关联作用域校验沿用 Step 1.2 的 `events.get(subject, event_id)`（关联 id 为 trace Event 的 id）。
- 涉及文件及作用：
  - 新增 `src/personalization_core/application/trace_service.py`：`TraceService.record_context_trace/record_provider_trace`（`EventCreate` 用 `trace.to_properties()` 作 properties、`schema_version`、`idempotency_key=<event_type>:<trace_id>` 实现按 trace_id 幂等）；`list_context_traces/list_provider_traces/list_feedback_events`（`EventFilter(event_type, occurred_from/until)`+`Page`）；`get_trace`（按 Event id 取回并 `model_validate` properties，非 trace 类型返回 None）；`_validated` 用 TypeVar 保证只回合法摘要，损坏/未知版本抛 `InvalidArgumentError`。
  - `application/__init__.py`：导出 `TraceService`。
  - 新增 `tests/unit/application/test_trace_service.py`：落库+回读、按 trace_id 幂等、同 id 改内容 CONFLICT、provider 列表、顺序(occurred DESC)+分页、时间窗、跨 scope 不可见、非 trace Event 返回 None、损坏 properties 读取报错。
  - 新增 `tests/integration/sqlite/test_trace_events.py`：写后**重开引擎（模拟重启，不再 create_all）**读回 trace 与 provider 列表、跨租户隔离；feedback 引用已落库 trace Event 的同/跨作用域接受/拒绝。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/application/test_trace_service.py tests/integration/sqlite/test_trace_events.py` → 11 passed。
  - `-m "unit or contract"` → 1255 passed, 132 deselected；`tests/integration/sqlite` → 42 passed。
  - `ruff format --check src tests` → 278 files already formatted；`ruff check src tests` → All checks passed；`pyright`（trace_service、__init__、两测试文件）→ 0 errors；`git diff --check` 通过。
  - migration head 仍为 `0006`（未新增）。SQLite 在本环境可直接跑，无需额外提权复核。
- Commit message/hash：`feat(trace): persist context and provider trace events` / `c6484b48b15e03fb4c0932ca583f5ea1790487c9`。
- 遗留问题：无。properties 未进任何日志；列表分页为 offset（≤200/页），高频 trace 读取分页优化留待需要时。
- 下一步：Step 1.5 — 扩展导出、删除与 purge 的追踪覆盖。

### Step 1.5 — 扩展导出、删除与 purge 的追踪覆盖（2026-09-23）

- 实际操作：以端到端测试证明反馈与追踪作为通用 Event 被现有隐私生命周期正确导出与删除；核实无缺口后**未修改任何运行时代码、序列化或 migration**（Step 0.1 基线确认 `export_subject` 空 `EventFilter` + 原始 `list[Event]`、`purge_subject` 类型无关 `delete(EventRow)` 已自动覆盖 properties 与事件级 evidence）。
- 涉及文件及作用：
  - 新增 `tests/integration/sqlite/test_v050_feedback_trace_privacy.py`：自建 SQLite 引擎（含 `SQLAlchemyAuditSink`）验证——(1) export 含 `feedback.recorded`/`trace.context_usage`/`trace.provider_execution` 三类 Event 且保留 `schema_version` 与 properties（sentinel `target_id`/`decision_id`）、含事件 evidence；(2) purge 后 `events` 表计数归零、仅保留 1 条 `purge_audit_log` 且其 metadata 不含 sentinel 正文、export 抛 `SubjectNotFoundError`；(3) 两租户 export 事件 id 互斥且 sentinel 不串。
- 验证命令与结果：
  - `uv run pytest -q tests/integration/sqlite/test_v050_feedback_trace_privacy.py` → 3 passed。
  - `uv run pytest -q tests/integration/sqlite -m integration` → 44 passed, 1 deselected（无回归）。
  - `ruff format --check src tests` → 279 files；`ruff check src tests` → All checks passed；`pyright` 该测试文件 → 0 errors；`git diff --check` 通过。
- Commit message/hash：`test(privacy): cover feedback trace export and purge` / `7d9aa4a3e98cbd3ba4cd50359abf5405afae2d88`。
- 遗留问题：无。未新增表/migration；purge 仍无“删单个 Event”能力（既有 `evidence.event_id` NO ACTION 语义），Step 1.6 只在同 Subject 追加，不触发。
- 下一步：Step 1.6 — 将明确纠正写为有 Event 证据的显式 Memory（Phase 1 最后一步）。

### Step 1.6 — 将明确纠正写为有 Event 证据的显式 Memory（2026-09-23）

- 实际操作：新增编排服务，把用户明确确认的结构化纠正先落为不可变 Feedback Event，再经现有 `MemoryService.add_memory` 显式 authority 路径创建/替代对应 slot，形成后续 Profile/Context 可用的显式画像事实；**未绕开 MemoryService 的 slot/assertion/revision/权限治理、未直接写 ProfileSnapshot、未新增表/migration、未修改 `memory_service.py`**（现有公开能力足够）。
- 涉及文件及作用：
  - 新增 `src/personalization_core/application/feedback_projection_service.py`：`FeedbackProjectionService.record(subject, payload)` → 先 `FeedbackService.record` 落 Event（append-only 事实，先提交），仅当 `feedback_kind ∈ {corrected, modified}` 且 `change is not None` 时，映射为 `MemoryCreateInput`（`kind=PREFERENCE`、`target=PreferenceTarget(dimension,value_key)`、`structured_value={assertion,value,polarity}`、`polarity`、`authority` 经 `create_explicit_memory` 为 EXPLICIT、`evidence=EvidenceCreate(EVENT, source_ref=event:<id>, event_id=<id>)`）并调 `add_memory`；`FeedbackProjectionResult` 携带 event/status/projected/memory。复用 `(source_type,source_ref)` 唯一约束使 Memory 绑定的正是 Event 自带 evidence（无重复 evidence）。shown/accepted/rejected/skipped 与无 change 一律不投影，自由文本不解析。
  - `application/__init__.py`：导出 `FeedbackProjectionService`、`FeedbackProjectionResult`。
  - 新增 `tests/unit/application/test_feedback_projection.py`：正常纠正产 Event+EXPLICIT/ACTIVE Memory+target+slot key；重复纠正幂等不改 revision；纠正替代旧 slot（SUPERSEDED 保留）；accepted/无 change 不投影且无 Memory；跨 subject 隔离；Memory 绑定 1 条 event evidence。
  - 新增 `tests/integration/sqlite/test_feedback_projection.py`：纠正经既有 Profile rebuild 产出 `EXPLICIT_ONLY` 偏好（polarity 正确、`explicit_memory_ids` 含该 Memory、含 evidence_ref）；非纠正不改 Profile。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/application/test_feedback_projection.py tests/integration/sqlite/test_feedback_projection.py` → 9 passed。
  - `-m "unit or contract"` → 1262 passed, 137 deselected；`tests/integration/sqlite` → 47 passed。
  - `ruff format --check src tests` → 282 files；`ruff check src tests` → All checks passed；`pyright`（新服务、__init__、两测试）→ 0 errors；`git diff --check` 通过；migration head 仍 `0006`。
- 事务语义：纠正采用「Event 先提交（append-only 事实不回滚）+ Memory 侧单事务原子创建/替代」，重试时 Event replay 复用同 id、Memory 内容幂等，故不产生重复修订；符合“原 Event/旧 revision/evidence provenance 均保留”。
- Commit message/hash：`feat(feedback): project explicit corrections into memory` / `383a1d073022be301c7e02a6393517e06d848cf8`。
- 遗留问题：无。低置信度/Provider 不介入纠正投影。
- 下一步：Phase 2 Step 2.1 — 定义有版本的重放请求、范围和报告。

### Step 2.1 — 定义有版本的重放请求、范围和报告（2026-09-23）

- 实际操作：新增重放 domain 契约 DTO（不执行重放、不覆盖派生表、不新增 API）。
- 涉及文件及作用：
  - `src/personalization_core/domain/enums.py`：新增 `ReplayMode`（dry_run/commit_projection）与 `ReplayStage`（feature/profile/context）。
  - 新增 `src/personalization_core/domain/replay.py`：`ReplayRequest`（**无 subject 字段**防伪造，pipeline_name/version、context_policy_version、固定 as_of、mode 默认 dry_run、可选 event_from/to 且 from≤to、dimensions ≤50 去重排序、`schema_version` Literal）；`ReplayStageError`（stage/code/message，无正文无 subject）；`ReplayReport`（subject、mode、版本、as_of、窗口、event_count≥0、input_digest 必填 64hex、feature/profile/context 计数与可选 digest、started/finished_at 且 start≤finish、replayable + 可读 replayability、errors 列表、`schema_version` Literal、`to_properties()`）。
  - `domain/__init__.py`：导出 `ReplayMode/ReplayReport/ReplayRequest/ReplayStage/ReplayStageError`，`__all__` 保持字母序。
  - `tests/unit/domain/test_public_api.py`、`test_strict_models.py`：登记 5 新名/3 模型。
  - 新增 `tests/unit/domain/test_replay.py`：默认 dry_run/当前版本、请求拒绝 subject/tenant/namespace 越权字段、dimensions 排序/去重/上限、窗口顺序、naive datetime、未知 schema_version、报告 digest 格式/计数/timing/未知 mode/额外正文、stage_error 无 subject、报告 subject 合法、可选 digest 为 None。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/domain/test_replay.py tests/unit/domain/test_public_api.py tests/unit/domain/test_strict_models.py` → 140 passed。
  - `-m "unit or contract"` → 1283 passed, 137 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/domain tests/unit/domain/test_replay.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(replay): define versioned replay contracts` / `65d0f0dc8b86bbd3c5dad98aa15eab7363cd50c8`。
- 遗留问题：无。dry_run 与 commit_projection 的实际副作用语义在 Step 2.2 用隔离 UoW 落实。
- 下一步：Step 2.2 — 实现 Feature 与 Profile 确定性重放协调。

### Step 2.2 — 实现 Feature 与 Profile 确定性重放协调（2026-09-23）

- 实际操作：新增 `ReplayService`，在**隔离 store** 中重放 Feature/Profile：从 live 只读拉取 subject 窗口内原始 Event 及其引用 Entity，复制进一个全新的隔离 UoW，用**现有** `FeatureService.rebuild` + `ProfileService.refresh_profile`（同 pipeline + 固定 as_of）产出结果；live 派生状态全程不被写。`commit_projection` 模式为显式 opt-in，直接在 live UoW 上按既有 rebuild 写入语义执行。只跑本引擎注册的 pipeline，其它版本报告为不可重放而非混算。
- 关键设计决策：`FeatureService.rebuild` 的 `projection_digest` 与 `profile_content_digest` 含易变证据 UUID，逐 store 变化，无法跨隔离库/多次运行稳定。故重放报告改用 **content-only 摘要**：`_feature_digest`（states 去掉 evidence_ids/id 后排序 canonical sha256）、`_profile_digest`（preferences 取 dimension/value_key/resolution/polarity/score、candidates 取 dimension/value_key/feature_state_key/pipeline，排序 sha256），保证「同输入 → 同摘要」且跨运行/跨隔离库确定，不泄露正文或易变 id。
- 涉及文件及作用：
  - 新增 `src/personalization_core/application/replay_service.py`：`replay(subject, request)`、`_read_window`（含 `_collect_entities`）、`_seed`（create subject + upsert entities(EntityCreate 含 schema_version/attributes/content_text) + re-ingest events）、`_run_projection`（dry_run 隔离 / commit 走 live）、`_input_digest`（事件内容摘要排序）、`_report`、`_feature_digest`/`_profile_digest`。dry-run 前后 live states 指纹逐字段一致。
  - `application/__init__.py`：导出 `ReplayService`。
  - 新增 `tests/unit/application/test_replay_service.py`：dry-run 隔离且 feature_count 匹配生产 rebuild、live 指纹不变；跨运行摘要确定；空窗口 0 states 仍可重放；未知 pipeline 版本 → replayable False + UNKNOWN_PIPELINE；仅读请求 subject 的事件（2 vs 5）；commit 模式写 live。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/application/test_replay_service.py` → 6 passed。
  - `-m "unit or contract"` → 1289 passed, 137 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/application` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(replay): rebuild feature and profile in isolation` / `b2404f932a3a9bb7a51b112287d061174ee8a4c9`。
- 遗留问题：显式 Memory 的完整重放投影留待 Step 2.3/2.4 与 Context 一起验证（本步 profile 由事件派生的 FeatureState 构建）；多维度 `request.dimensions` 目前仅单维下推，多维将在需要时逐个 rebuild 合并。
- 下一步：Step 2.3 — 实现 Context 重放和输出差异摘要。

### Step 2.3 — 实现 Context 重放和输出差异摘要（2026-09-23）

- 实际操作：在 `ReplayService` 增加 Context 重放阶段，复用现有 `ContextService.resolve_context`（其外部 provider 全部可选，隔离构造即用），对固定 as_of + context_policy 版本重放 ContextBundle，只输出内容级结构摘要与计数，绝不持久化 Bundle/候选正文/query。
- 涉及文件及作用：
  - `src/personalization_core/domain/replay.py`：`ReplayRequest` 新增可选 `context_request: ContextRequest | None`（service 端强制覆盖 subject/as_of，忽略外部传入 subject 防伪造）。
  - `src/personalization_core/application/replay_service.py`：新增 `_replay_stages`（feature→profile→context 分阶段，Context 失败仅记 CONTEXT 阶段错误、不影响 feature/profile）；`_read_window`/`_collect_memories` 现读取 active Memory **及其 Evidence 绑定**（`ResolvedPreference.evidence_refs` 至少 1，故必须带证据）；`_seed` 提交 memory+evidence 并 `bind_evidence`；新增 `_context_digest`（基于 structured 各栏 dimension/value_key/polarity/resolution/horizon/kind/scope/authority + query_hash + truncation 计数/原因 + metadata 版本，排除 generated_at/profile_id 等易变）与 `_context_count`；报告 context_count/context_digest 由 0/None 改为真实值。
  - 新增 `tests/integration/sqlite/test_context_replay.py`：同输入两次重放 context_digest 相同且 >0、query 正文不出现在 `model_dump_json`；错误 policy 版本 → CONTEXT 阶段 UNREPLAYABLE 而 feature/profile 仍 replayable；as_of 越过 memory valid_until → context_count 0 且摘要变化；dry-run 后 live events/memories 计数不变。
- 关键修复：初次实现 raw-copy Memory 未 `commit` 且未复制其 Evidence，导致隔离库 Profile 无法产出 `evidence_refs` 非空的偏好、Context 计数为 0；已补 commit + evidence 复制 + bind_evidence。
- 验证命令与结果：
  - `uv run pytest -q tests/integration/sqlite/test_context_replay.py tests/unit/application/test_replay_service.py` → 10 passed。
  - `-m "unit or contract"` → 1289 passed, 141 deselected；`tests/integration/sqlite` → 51 passed。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/application/replay_service.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(replay): replay context with deterministic summaries` / `11ca8a66ffb9be9e01e30990e34c0e5b91425886`。
- 遗留问题：无。Context 外部索引/provider 在 dry-run 不接入（保持确定性、无副作用）；若未来需要含 provider 的重放需显式注入并声明版本。
- 下一步：Step 2.4 — 验证重放隔离、幂等性和历史可解释性（端到端矩阵）。

### Step 2.4 — 验证重放隔离、幂等性和历史可解释性（2026-09-23）

- 实际操作：新增端到端矩阵测试，在真实 SQLite 上验证 Event→Feature→Profile→Context 的可追溯性与非破坏性重放；**未修改生产代码**（未发现新缺陷）。
- 涉及文件及作用：
  - 新增 `tests/e2e/test_v050_replay_lifecycle.py`（自建 SQLite engine + `TopicExtractor` 注册 + `E2E_PIPELINE`）：
    1. 非破坏 + 确定 + 可解释：3 事件重建 live，捕获 feature_states/profile_snapshots 原始行 sha256 指纹，dry-run 重放后指纹逐字段不变；两次重放 input/feature/profile digest 相同；report 记录 event_count=3、feature_count>0、replayability 含 “isolated store”（历史 FeatureState 只存最新的限制已声明）。
    2. 未注册 pipeline 版本 → replayable False + FEATURE/UNKNOWN_PIPELINE。
    3. 闭环：Context/Provider trace 落库并按同 scope 查询；纠正反馈经投影成显式 Memory；重复投影幂等不改 revision；跨租户引用同 trace id 被 `InvalidArgumentError` 统一拒绝（不泄露存在性）。
    4. 同 idempotency_key 不同内容 → `IdempotencyConflictError`。
- 验证命令与结果：
  - `uv run pytest -q tests/e2e/test_v050_replay_lifecycle.py` → 4 passed；`tests/e2e` 全目录 → 24 passed。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright` 该测试 → 0 errors；`git diff --check` 通过。
- Commit message/hash：`test(replay): verify isolated end to end replay` / `93419c25e78ce5ff41e359414f2a82924da30c59`。
- 遗留问题：无。多维度 `request.dimensions` 目前仅单维下推（记录于此，需要时在评测/发布阶段扩展），其余重放边界均由矩阵覆盖。
- 下一步：Phase 3 Step 3.1 — 定义领域无关评测 case 与数据集元数据。

### Step 3.1 — 定义领域无关评测 case 与数据集元数据（2026-09-23）

- 实际操作：把 `EvaluationDataset` 扩展为版本化、多任务、领域中立格式；不实现指标公式/Provider 调用/CLI（3.2-3.5）。
- 涉及文件及作用：
  - `src/personalization_core/evaluation/models.py`：新增严格 typed case `FeatureExtractionCase`（expected/observed feature keys，去重）、`PreferenceLabel`+`PreferenceInferenceCase`（坐标+polarity+value 匹配，非空校验）、`EvidenceCoverageCase`（expected 非空、covered 去重）、`CalibrationLabelCase`（confidence∈[0,1]、strict、correct）、`RelevanceLabel`+`ContextQualityCase`（graded 排序、required/forbidden/retained/violated constraints、expected/surfaced conflicts、violated⊆known、relevant_item_count/estimated_tokens≥1）；`EvaluationDataset` 新增可选 metadata 字段 `dataset_name/domain/task/contract_version`（默认值，向后兼容）与 5 个默认空 collection；`validate_case_ids` 覆盖新集合且跨集合 case_id 唯一；`EvaluationReport` 同步 `domain/task/contract_version`。三处 model_validator 更名 `validate`→`validate_case`（避免与 `BaseModel.validate` 冲突）。
  - `evaluation/__init__.py`：导出 9 个新公共名。
  - 新增 `evaluation/datasets/quality_v050.json`：领域中立样例（generic topic/cooking/travel 标签、无正文/身份/bilibili/adapter 词），覆盖全部 5 类新任务。
  - 新增 `tests/unit/evaluation/test_v050_models.py`：新 dataset 解析、旧 dataset 向后兼容、无领域词、各 case 去重/边界/strict/额外字段/未知 violated 拒绝、dataset 非空、跨集合 case_id 唯一。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/evaluation/test_v050_models.py tests/evaluation` → 34 passed, 1 skipped（skip 为外部 Provider opt-in）。
  - `-m "unit or contract"` → 1301 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/evaluation tests/unit/evaluation/test_v050_models.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): add domain neutral dataset cases` / 短 hash `d77dbda`（完整 hash 见 `git log`）。
- 遗留问题：新 collection 尚无 metric/runner 分支（Step 3.2-3.5 接入）；`run_evaluation` 暂不消费这些 case，样例 dataset 仅用于 schema 校验，不作为可运行报告。
- 下一步：Step 3.2 — 实现 Feature 提取、偏好准确率和证据覆盖率指标。

### Step 3.2 — 实现 Feature 提取、偏好准确率和证据覆盖率指标（2026-09-23）

- 实际操作：在 `evaluation/metrics.py` 增加 5 个纯函数指标，复用 `_result`（分母≤0 抛错，不伪造 0/通过）；不改 v0.4 指标定义。
- 涉及文件及作用：
  - `src/personalization_core/evaluation/metrics.py`：`feature_extraction_precision/recall/f1`（按 expected/observed key 集合 TP/FP/FN，F1=2TP/(2TP+FP+FN)）、`preference_accuracy`（按 (dimension,value_key,polarity,value) 全键匹配的 F1，仅数量或坐标相同不算命中）、`required_evidence_coverage`（分母=expected 引用去重数，分子=covered∩expected）；各带 definition/sample_count/target；`_feature_confusion`/`_pref_key` 辅助。
  - `evaluation/__init__.py`：导出新指标。
  - 新增 `tests/unit/evaluation/test_v050_accuracy_metrics.py`：precision/recall/F1 的完全匹配/漏检/多报/调和均值、空分母 unavailable（raise）、偏好极性/值/坐标不一致算 miss、证据部分覆盖与去重输入拒绝。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/evaluation/test_v050_accuracy_metrics.py tests/evaluation` → 33 passed, 1 skipped；`tests/unit/evaluation/test_v050_accuracy_metrics.py` → 11 passed。
  - `-m "unit or contract"` → 1312 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/evaluation tests/.../test_v050_accuracy_metrics.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): measure inference and evidence accuracy` / 短 hash `36eb916`。
- 遗留问题：无。runner 分支在 Step 3.5 接入。
- 下一步：Step 3.3 — 实现置信度校准指标及分桶报告。

### Step 3.3 — 实现置信度校准指标及分桶报告（2026-09-23）

- 实际操作：为概率型 confidence∈[0,1] 与二元 `correct` 标签实现固定边界分桶校准与校准分数；`target` 由调用方提供（默认仅使指标可计算，非普适阈值），校准 bins 为纯描述、不参与 pass/fail 策略。
- 涉及文件及作用：
  - `src/personalization_core/evaluation/models.py`：（3.1 已加 `CalibrationLabelCase`）本步无新增字段。
  - `src/personalization_core/evaluation/metrics.py`：`calibration_bins(cases)`（固定 5 桶 [0,1]，边界 0/1 归桶，仅非空桶，sample_count/mean_confidence/empirical_accuracy）、`expected_calibration_error(cases,target=0.10)`（桶加权 |mean_conf−acc| 之和/总数，lower_is_better，空→raise）、`brier_score(cases,target=0.10)`（mean (conf−(1|0))²，lower_is_better，空→raise）。
  - `src/personalization_core/evaluation/runner.py`：`run_evaluation` 新增 `calibration_labels` 分支（ECE+Brier 指标）、把 `calibration_labels` 计入 sample_count、`calibration = _calibration(inference_baseline) + calibration_bins(calibration_labels)`；空集合向后兼容（既有 dataset 报告不变）。
  - `evaluation/__init__.py`：导出 `brier_score`/`calibration_bins`/`expected_calibration_error`。
  - 新增 `tests/unit/evaluation/test_v050_calibration.py`：桶互斥且并集覆盖全样本/边界 0/1、完美校准 ECE=0、过度自信 ECE=1 且 fail、空 unavailable、单样本一桶、calibration-only dataset 报告 render_json 确定且 sample_count/metric 名正确。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/evaluation/test_v050_calibration.py tests/evaluation` → 28 passed, 1 skipped。
  - `-m "unit or contract"` → 1318 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright`（evaluation + 校准测试）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): report confidence calibration` / 短 hash `ae6d72d`。
- 遗留问题：无。report.py 未改（既有 Markdown 表已通用渲染 `report.calibration`）。
- 下一步：Step 3.4 — 实现 Context 相关性、约束、冲突和 token 效率指标。

### Step 3.4 — 实现 Context 相关性、约束、冲突和 token 效率指标（2026-09-23）

- 实际操作：为 Context 质量四类维度实现独立纯指标（不合成万能分数）；把 token 估算的 estimator name/version 作为 provenance 显式标注（估算非真实成本）。
- 涉及文件及作用：
  - `src/personalization_core/evaluation/models.py`：`ContextQualityCase` 增加 `estimator_name`/`estimator_version`（默认 unspecified），使 token 效率明确标注估算器来源。
  - `src/personalization_core/evaluation/metrics.py`：`context_relevance_ndcg`（graded NDCG，ΣDCG/ΣIDCG，无相关信号或空→raise）、`context_constraint_compliance`（required 保留 + forbidden 未违反，分母=required+forbidden，空→raise）、`context_conflict_exposure`（surfaced∩expected/expected，空→raise）、`context_token_efficiency`（relevance>0 条数 / Σestimated_tokens，definition 标明 estimator-based，空→raise）；`import math` + `_dcg` 辅助。
  - `evaluation/__init__.py`：导出 4 指标。
  - 新增 `tests/unit/evaluation/test_v050_context_metrics.py`：理想排序 NDCG=1 / 反序<1 / 全零与空 unavailable；约束保留与违反计分；冲突 surfaced vs hidden vs 空；token 效率数值不受 estimator_version 变化影响、definition 含 “estimated”、空 raise。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/evaluation/test_v050_context_metrics.py tests/evaluation` → 27 passed, 1 skipped。
  - `-m "unit or contract"` → 1323 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/evaluation` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): measure context quality and token efficiency` / 短 hash `3cd2923`。
- 遗留问题：这些指标尚未接入 `run_evaluation`（Step 3.5 统一接线并加 CLI）。
- 下一步：Step 3.5 — 接入离线回放评测运行器、报告与 CLI。

### Step 3.5 — 接入离线回放评测运行器、报告与 CLI（2026-09-23）

- 实际操作：把 3.2-3.4 的新指标接入 `run_evaluation`，报告输出数据集 hash/来源/skip 原因，CLI 计算并传入 source_hash；**无网络、不读线上库、不称离线为线上表现**。
- 涉及文件及作用：
  - `evaluation/models.py`：`EvaluationReport` 增 `data_source`（默认 offline）、`source_hash`、`skipped`。
  - `evaluation/runner.py`：`run_evaluation` 增 `source_hash` 关键字参、feature_extraction（precision/recall/f1）、preference_inference（preference_accuracy）、evidence_coverage（required_evidence_coverage）、context_quality（经 `_context_quality_metrics`，Unavailable→记 `skipped` 而非崩溃）分支；sample_count 计入新集合；报告透传 domain/task/contract_version/data_source/source_hash/skipped；新增 `source_hash_of(path)`。
  - `evaluation/report.py`：Markdown 渲染 data source/domain/task/contract/source hash/context policy/token estimator（标注估算）与「Skipped metrics」小节。
  - `evaluation/cli.py`：解析并 resolve dataset（含目录→minimal.json），计算 `source_hash_of` 传入；旧参数 `--dataset/--json-out/--markdown-out` 保持，dataset_name 仍取文件 stem（默认 "minimal"）。
  - 新增 `tests/evaluation/test_v050_offline_runner.py`：全集合指标产出、metric.sample_count 与真实样本一致、render 确定性且无正文、不可用 context 指标记 skip 不致命、CLI 正常/坏 JSON/空 dataset 退出码。
- 验证命令与结果：
  - `uv run pytest -q tests/evaluation` → 28 passed, 1 skipped。
  - `-m "unit or contract"` → 1329 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/evaluation` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): run offline replay evaluations` / 短 hash `c804b57`。
- 遗留问题：无。CLI 未新增必需参数，向后兼容。
- 下一步：Phase 4 Step 4.1 — 定义 Provider 对比输入、运行记录与公平比较规则。

### Step 4.1 — 定义 Provider 对比输入、运行记录与公平比较规则（2026-09-23）

- 实际操作：定义 provider-neutral 的对比记录与公平比较 spec；不发请求、不装 SDK、不指定厂商价格或排行榜。
- 涉及文件及作用：
  - `src/personalization_core/evaluation/models.py`：新增 `ProviderRunRecord`（case_id、input_contract_version、provider_name/version（仅描述符，不绑定实现类）、status 复用 `TraceStatus`(ok/error/skipped)、predicted 结构化标签去重、error_code 仅 error 且 error 必填、cost≥0 与 cost_unit 成对、ran_at；`extra=forbid`/strict 拒绝 raw_response 等正文字段）、`ProviderComparisonSpec`（dataset_version、contract_version、metric、case_ids 非空去重、target∈[0,1]，声明所有 Provider 必须共享的同一 case 集/metric/版本 = 公平比较规则）；导入 `TraceStatus`/`UtcDatetime`；`__all__` 加 2 名。
  - `evaluation/__init__.py`：导出两个新模型。
  - 新增 `tests/unit/evaluation/test_v050_provider_comparison_models.py`：多 provider 同 case、error↔error_code 一致、skipped、cost/unit 成对、predicted 去重、raw_response 拒绝、cost 严格数值、spec case_ids 唯一非空。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/evaluation/test_v050_provider_comparison_models.py` → 9 passed；`tests/evaluation tests/unit/evaluation` 回归通过。
  - `-m "unit or contract"` → 1338 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright`（evaluation + 新测试）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): define provider comparison records` / 短 hash `e53b743`。
- 遗留问题：无。执行器在 Step 4.2。
- 下一步：Step 4.2 — 实现不绑定厂商的 Provider 对比评测执行器。

### Step 4.2 — 实现不绑定厂商的 Provider 对比评测执行器（2026-09-23）

- 实际操作：实现纯输入、完全离线的 Provider 对比执行器（无网络/SDK/并发/重试/密钥/自动选赢家/流量切换）；调用方适配器产出的 `ProviderRunRecord` 经同一 `ProviderComparisonSpec` 公平比较。
- 涉及文件及作用：
  - `evaluation/models.py`：新增 `ProviderScore`（provider 描述符、input_contract_version、score∈[0,1]、passed、cases_evaluated/failed/skipped/missing、`descriptor` 属性）、`ProviderComparisonReport`（dataset/contract/metric/target/case_count/data_source=offline/scores(min1)/ranking，provider 描述符唯一）；`__all__` 加 2 名。
  - `evaluation/runner.py`：`compare_providers(spec, gold, records)`：按 (name,version) 分组；case 对齐（record.case_id 必须 ∈ spec.case_ids，contract 必须 = spec.contract_version，重复 record 报错）；每 provider 在**同一** case 集上算 F1，error/skipped/missing 均按 miss 计入 fn（失败 Provider 不被丢弃）；stable tie-break (-score,name,version)；产出 report（无 predicted 正文）。
  - `evaluation/report.py`：`render_provider_comparison_markdown`（rank/provider/score/pass + 状态计数，不含原文）。
  - `evaluation/__init__.py`：导出 `compare_providers`/`ProviderScore`/`ProviderComparisonReport`/`render_*`/`report_as_dict`/`source_hash_of`。
  - 新增 `tests/evaluation/test_v050_provider_comparison.py`：完全 vs 部分 provider 离线打分、tie-break 稳定、missing 计 miss 不丢弃、未知 case 拒绝、重复 record 拒绝、predicted 正文不进 report json/markdown。
- 验证命令与结果：
  - `uv run pytest -q tests/evaluation/test_v050_provider_comparison.py` → 6 passed；`tests/evaluation` 回归通过。
  - `-m "unit or contract"` → 1344 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/evaluation tests/.../test_v050_provider_comparison.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): compare provider outputs offline` / 短 hash `e966e19`。
- 遗留问题：无。Provider 结果只读比较，不回写 Core profile。
- 下一步：Step 4.3 — 定义线上反馈评测窗口和聚合指标。

### Step 4.3 — 定义线上反馈评测窗口和聚合指标（2026-09-23）

- 实际操作：定义隐私受限的在线反馈聚合输入与按窗口/类型分组的聚合指标；不把接受率等同真实相关性、不自动改模型、不做跨 tenant 默认聚合。
- 涉及文件及作用：
  - `evaluation/models.py`：`OnlineFeedbackAggregate`（window_start/end（end exclusive）、scope_kind subject|tenant、authorized_tenant、consent_filtered、exposures/shown/accepted/rejected/skipped/modified/corrected、latency_sum_seconds/latency_count）；validator：end>start、shown≤exposures、decisions≤shown、latency_count≤decisions、tenant scope 需 authorized_tenant=True。
  - `evaluation/metrics.py`：`_online_rate` 辅助 + `online_acceptance_rate/rejection/skip/modify/correct`（各自 /shown，独立分母，definition 含「未反馈≠拒绝、接受率非真实相关性、选择/曝光偏差」）、`exposure_coverage_rate`（shown/exposures）、`mean_feedback_latency`（latency_sum/latency_count，空→raise）；shown=0 → `_result` raise（unavailable）。
  - `evaluation/__init__.py`：导出 `OnlineFeedbackAggregate` 与 7 个在线指标。
  - 新增 `tests/unit/evaluation/test_v050_online_metrics.py`：各类型独立 rate、无反馈≠拒绝（rate 0、不强行和为1）、曝光覆盖/延迟、多窗口求和、shown=0 不可用、无延迟样本不可用、tenant 需授权、窗口/计数不变量拒绝。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/evaluation/test_v050_online_metrics.py` → 8 passed。
  - `-m "unit or contract"` → 1352 passed, 145 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright`（evaluation + 测试）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): define online feedback metrics` / 短 hash `ca6990c`。
- 遗留问题：无。Event 流查询实现（授权 scope/时间窗、schema 版本校验、租户隔离）在 Step 4.4。
- 下一步：Step 4.4 — 实现线上反馈指标查询与租户隔离。

### Step 4.4 — 实现线上反馈指标查询与租户隔离（2026-09-23）

- 实际操作：新增应用服务，从 Event 流按授权 scope + 时间窗分页聚合在线反馈，schema 版本校验、未知/损坏显式计数，只回计数/比率/版本/窗口、不回传 Event properties；时间窗结束 exclusive。**未扩展 EventFilter/Repository、未新增表/migration**（现有 `EventFilter(event_type, occurred_from/until)` + `Page` 已足够）。
- 涉及文件及作用：
  - 新增 `src/personalization_core/application/online_evaluation_service.py`：`OnlineEvaluationService.feedback_summary(subject, window_start, window_end)` 分页读 `feedback.recorded`，`event.occurred_at < window_end` 强制 exclusive；`_classify(event)` 以 `event.schema_version` 判未知版本、`properties.feedback_kind` 判合法/损坏；`OnlineFeedbackSummary` 暴露 counts/exposures/shown/schema_versions/ignored_unknown_schema/corrupt_events 与 acceptance/rejection/skip/modify/correct 比率（shown 为 0 → None），曝光分母来源=可观测的 shown+决策事件（含曝光偏差说明），无任何 properties 外泄。subject 不存在 → `SubjectNotFoundError`；窗口/naive datetime 校验。
  - `application/__init__.py`：导出 `OnlineEvaluationService`/`OnlineFeedbackSummary`。
  - 新增 `tests/unit/application/test_online_evaluation_service.py` + `tests/integration/sqlite/test_online_evaluation.py`：计数/比率手算、窗口 exclusive、未知/损坏不静默、跨 subject 隔离、缺失 subject 抛错、空窗无率、SQLite 上隔离 + purge 后不可查。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/application/test_online_evaluation_service.py tests/integration/sqlite/test_online_evaluation.py` → 7 passed。
  - `-m "unit or contract"` → 1358 passed, 146 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright`（服务 + 两测试）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(evaluation): aggregate scoped online feedback` / 短 hash `6e7394a`。
- 遗留问题：无。后台定时任务/dashboard 属非目标。
- 下一步：Phase 5 Step 5.1 — 定义低置信度处置策略及决策结果。

### Step 5.1 — 定义低置信度处置策略及决策结果（2026-09-23）

- 实际操作：实现纯数据、可解释的低置信度处置建议与固定 gate 顺序；不提供通用默认阈值、不自动调 Provider/人工流程、不改推断结果。
- 涉及文件及作用：
  - `domain/enums.py`：`ConfidenceAction`（accept/skip/degrade/request_confirmation/retry_stronger_provider）。
  - 新增 `domain/confidence_policy.py`：`ConfidenceSignals`（has_evidence/in_scope/has_explicit_conflict/confidence[0,1]|None/calibrated）、`ConfidencePolicy`（accept_threshold≥degrade_threshold 校验、requires_calibration、confirm_when_low、fallback_action、calibration_profile）、`ConfidenceDisposition`（action/reason_code/dependency_metric/requires_caller_action/message）、纯函数 `recommend(signals, policy)`：evidence→scope→explicit conflict 硬 gate 先于 confidence（confidence 不可覆写），无 confidence/未校准时走 policy 显式 fallback，否则按阈值 accept/degrade/（confirm|retry）；accept 时 requires_caller_action=False。
  - 新增 `application/confidence_policy.py`：`ConfidencePolicyService.recommend` 薄委托（无副作用）。
  - `domain/__init__.py`/`application/__init__.py`：导出 5 名 + ConfidencePolicyService；`tests/unit/domain/test_public_api.py` 冻结快照加入。
  - `tests/unit/domain/test_strict_models.py`：登记 3 模型。
  - 新增 `tests/unit/domain/test_confidence_policy.py` + `tests/unit/application/test_confidence_policy_service.py`：证据/作用域/冲突 gate 覆盖高置信度、无 confidence/未校准 fallback、边界值、degrade、retry vs confirm、纯建议不改信号、阈值倒置拒绝、额外字段拒绝、application 委托。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/domain/test_confidence_policy.py tests/unit/application/test_confidence_policy_service.py tests/unit/domain/test_public_api.py tests/unit/domain/test_strict_models.py` → 151 passed。
  - `-m "unit or contract"` → 1381 passed, 146 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright`（两服务 + 两测试）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(policy): add confidence handling recommendations` / 短 hash `e5e3dae`。
- 遗留问题：无。硬 gate 与 confidence 分离，confidence 永不单独删 mandatory/Evidence/conflict（Step 5.2 接入时遵守）。
- 下一步：Step 5.2 — 将置信度门控接入 Context/推断交接边界。

### Step 5.2 — 将置信度门控接入 Context/推断交接边界（2026-09-23）

- 实际操作：以**附加式方法**在 Context 交接边界提供可选置信度建议，不改动 `resolve_context`，保证未配置时与 v0.4 完全相同；配置时仅在旁路给出结构化建议/原因码，绝不删 mandatory/Evidence/conflicts，Provider retry 仅建议。
- 涉及文件及作用：
  - `src/personalization_core/application/context_service.py`：新增 dataclass `ContextConfidenceGuidance`（section/coordinate/disposition）与方法 `ContextService.resolve_with_confidence_guidance(request, policy, *, calibrated=False)` → 内部调用不变的 `resolve_context` 得 bundle，`_confidence_guidance` 对 inferred_preferences/structured_interests 用 `recommend`（confidence + evidence/scope/conflict gate + calibration fallback）、对 structured_conflicts 走 conflict gate 得 REQUEST_CONFIRMATION；explicit/mandatory 不产建议。
  - 新增 `tests/unit/application/test_context_service_v050_confidence.py`：guidance 版 bundle 与 plain `resolve_context` model_dump 逐字段相同、guidance 为 list、constraint-only bundle guidance 为空、aggressive 政策仍保留 hard constraint。
- 验证命令与结果：
  - `uv run pytest -q tests/unit/application/test_context_service_v050_confidence.py` → 3 passed；v0.4 契约回归 `test_v040_context_baseline/scope + test_context_service_v040` → 33 passed（bundle golden 未变）。
  - `-m "unit or contract"` → 1384 passed, 146 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright`（context_service + 测试）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(context): expose optional confidence guidance` / 短 hash `0b14a9e`。
- 遗留问题：无。guidance 为旁路结构，不改默认排序/截断，不写 Event。
- 下一步：Step 5.3 — 暴露反馈与追踪的 Python/Embedded API。

### Step 5.3 — 暴露反馈与追踪的 Python/Embedded API（2026-09-23）

- 实际操作：在 Embedded 引擎与同步客户端新增显式 `record_feedback`/`record_context_trace`/`record_provider_trace`、trace 列表/取回与授权的 `feedback_summary`；不暴露 Repository/ORM、不改旧方法语义、不加 HTTP 路由、不在 SDK 自动采集正文；未 bump `PUBLIC_API_VERSION`（保持 0.4.0，属发布决策）。
- 涉及文件及作用：
  - `sdk/async_client.py`：`FeedbackOperations`（record_feedback→FeedbackService.record；feedback_summary→OnlineEvaluationService）、`TraceOperations`（record_context/provider_trace、list_context/provider_traces、get_trace）；`PersonalizationEngine.__init__` 从已注入的 `event_service`+`uow_factory`+`clock` 内部构建 `FeedbackService`/`TraceService`/`OnlineEvaluationService` 并注册 `self.feedback`/`self.traces`（**未改 `from_components`/`cls` 签名**）；新增 `feedback_service`/`trace_service` 属性。
  - `sdk/client.py`：`SyncFeedbackOperations`/`SyncTraceOperations` 以 `self._client._run(lambda: engine.<ns>.<m>(...))` 包装异步（同步仅包 async engine），embedded 分支注册 `self.feedback`/`self.traces`；remote 分支留待 Step 5.4。
  - `sdk/__init__.py`：导出 4 个新 operations 类。
  - `public.py`：导出 `FeedbackEventPayload`/`ContextUsageTrace`/`ProviderExecutionTrace`/`FeedbackKind`/`TraceStatus`/`FeedbackOperations`/`TraceOperations`/`OnlineFeedbackSummary`（追加到 `__all__` 尾，服务仍不导出）；`PUBLIC_API_VERSION` 保持 `0.4.0`。
  - `tests/contract/test_public_api_freeze.py`：`EXPECTED_PUBLIC_EXPORTS` 追加同序 8 名。
  - 新增 `tests/contract/test_v050_public_api.py`（导出存在、版本未 bump、服务不外泄）、`tests/contract/test_v050_embedded_sdk.py`（async round-trip、idempotent replay、跨 scope trace 拒绝、feedback summary、sync 与 async 一致）。
- 验证命令与结果：
  - `uv run pytest -q tests/contract/test_v050_public_api.py tests/contract/test_v050_embedded_sdk.py tests/contract/test_public_api_freeze.py` → 18 passed。
  - `-m "unit or contract or e2e"` → 1422 passed, 122 deselected。
  - `ruff format --check`/`ruff check src tests` 通过；`pyright src/personalization_core/sdk src/personalization_core/public.py` → 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(sdk): expose feedback and trace methods` / 短 hash `1ae9373`。
- 遗留问题：无。remote HTTP/Remote SDK 边界在 Step 5.4。
- 下一步：Step 5.4 — 暴露 HTTP/Remote SDK 反馈和评估边界。

### Step 5.4 — 暴露 HTTP/Remote SDK 反馈和评估边界（2026-09-23）

- 实际操作：以兼容新增 HTTP 路由与 Remote SDK 方法暴露 feedback 写入、context/provider trace 写入和授权 feedback 汇总查询；认证主体仍是 scope 唯一来源，输入拒绝未知字段，错误码复用既有映射，Remote 序列化与 Embedded domain DTO 等价，评估 endpoint 只返回聚合不返回原始 properties；`PUBLIC_API_VERSION`/包版本/CHANGELOG 均未动（不擅自升版本）。
- 涉及文件及作用：
  - `api/models.py`：新增严格包装模型 `FeedbackRequest{feedback: FeedbackEventPayload}`、`ContextTraceRequest{trace}`、`ProviderTraceRequest{trace}`，各带 `to_domain()`；scope 不进 body，未知字段经 `ApiModel`(extra=forbid) 拒绝。
  - 新增 `api/routers/feedback.py`：`POST /subjects/{id}/feedback`、`/traces/context`、`/traces/provider`（created→201 / replayed→200）与 `GET /subjects/{id}/feedback/summary`（`Annotated[datetime, Query(...)]` 必填窗口，`_aware` 拒绝 naive、end<=start 拒绝，`OnlineEvaluationService` 走授权 scope）；`_summary_payload` 仅暴露 counts/rates/exposures 等聚合，**不返回 Event properties**；不开放无认证 trace 读取。
  - `api/app.py`：导入并 `include_router(feedback.router, prefix="/v1")`。
  - `sdk/remote_client.py`：新增 `FeedbackRemoteOperations`（record_feedback POST，`Idempotency-Key` 取自 payload、有 key 才 retryable；feedback_summary GET 返回 dict）与 `TraceRemoteOperations`（record_context/provider_trace，`Idempotency-Key` 为 `<event_type>:<trace_id>`，retryable）；`AsyncPersonalizationClient.__init__` 注册 `self.feedback`/`self.traces`；修正 import 序（traces 归位到 subjects 之后）。
  - `sdk/client.py`：remote 分支 `_SyncRemoteGroup(self, remote.feedback)`/`remote.traces`。
  - `docs/openapi-0.4.0.json`、`tests/contract/api/openapi.json`：以 `_current_openapi()` 同构脚本重算，snapshot 纯增（+4 路径 +FeedbackRequest/ContextTraceRequest/ProviderTraceRequest/FeedbackEventPayload/FeedbackChange/FeedbackKind/ContextUsageTrace/ProviderExecutionTrace/TraceStatus/FeedbackAssertion schema，0 删除；`ensure_ascii=False` 保中文原样）。
  - 新增 `tests/contract/api/test_v050_feedback_api.py`（created/replayed、401/403、未知字段/未知顶层字段 400、trace 引用未知 400 与在 scope 201、context trace replay、provider trace 及 error 无 error_code 400、summary 404、窗口 400、跨 subject scope 隔离且计数互不可见、summary 不含 properties/字段集固定）、`tests/contract/test_v050_remote_sdk.py`（record_feedback 路径/头/体与 Embedded DTO round-trip、无 key 时不发 Idempotency-Key、summary GET params、context/provider trace scoped key、4 路径存在于 OpenAPI、sync remote wrapper）。
- 验证命令与结果：
  - `uv run pytest -q tests/contract/api/test_v050_feedback_api.py tests/contract/test_v050_remote_sdk.py tests/contract/test_openapi_compatibility.py` → 22 passed（含 OpenAPI baseline 无破坏性删除、v040 snapshot 与当前 app 一致）。
  - 加跑 embedded/public/remote SDK contract → 46 passed。
  - `-m "unit or contract"` → 1418 passed, 146 deselected（SQLite in-memory contract 收尾出现 aiosqlite 线程 “Event loop is closed” teardown warning，非失败）。
  - `ruff format`/`ruff check src tests` 通过；`pyright`（全量）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`feat(api): expose feedback and trace endpoints` / 短 hash `a4307e8`。
- 遗留问题：无。真实 SQLite/HTTP E2E 与跨租户隐私矩阵在 Step 5.5；Release smoke/全量提升权限复核在 Step 6.2。
- 下一步：Step 5.5 — 验证完整反馈闭环、隐私和跨租户隔离。

### Step 5.5 — 验证完整反馈闭环、隐私和跨租户隔离（2026-09-23）

- 实际操作：**仅新增测试**，未改动任何运行时代码/DTO/API/migration/依赖（Step 5.5 若暴露缺陷才改闭环模块，实测未发现缺陷）。用两条端到端链路把 v0.5 闭环钉死：单 Subject 固定时间线跑通 Event→Feature→Profile→Context→调用方 trace（含可解释 error/skip）→用户 feedback（shown/accepted 仅计数、explicit correction 经 Step 1.6 生成 Event-backed Evidence+显式 Memory）→再次 Profile/Context 重建体现纠正→确定性非破坏重放→授权线上汇总→export→purge；四 scope（tenant-a/default、tenant-a/other-ns、tenant-a/default 第二主体、tenant-b/default）系统性矩阵核验每条读路径只见授权 scope 且互不可见。
- 涉及文件及作用：
  - 新增 `tests/e2e/test_v050_feedback_loop.py`（`test_closed_loop_correction_reaches_replay_eval_export_purge`：纠正进入后续 context explicit_preferences、feedback 仅计数不建 Memory、replay 两次 digest 相等且 dry-run 后 profile version 不变、线上汇总计数正确、report/summary dump 不含 slot 正文、export 三类事件齐全且含 evidence、purge 后 summary/memories/export 全 `SubjectNotFoundError`；`test_feedback_and_trace_reads_are_bounded_to_their_subject`：他主体看不到 owner 的 feedback/trace，且用 owner 的 trace event id 报 `InvalidArgumentError`）。
  - 新增 `tests/integration/sqlite/test_v050_privacy_matrix.py`（`test_every_read_path_is_limited_to_its_own_scope`：online/context/replay/export 逐路径 scope 限定，context 每个 hit/recent state 的 subject 恒等、replay `event_count==5`（非 20）且各 digest 唯一、export 事件 id 两两不相交且无跨 scope sentinel、跨 scope 与缺失 trace 引用报同一 “trace reference is not available” 不泄露存在性；`test_purge_is_scope_bounded_and_leaves_bodyless_audit`：purge 一个 scope 后其余三个 feedback/trace/export 完好、剩余事件数 15、purge 审计不含正文）。
- 关键结论：完整闭环符合边界——原始 Event 是事实、feedback/trace 为追加式 Event、纠正经既有治理成显式 Memory 影响重建、replay/eval/export/purge 严格按 `(tenant, namespace, subject)` 隔离、报告与审计无正文、Provider error/skip 可单独追溯；migration 未变。
- 验证命令与结果：
  - `uv run pytest -q tests/e2e/test_v050_feedback_loop.py tests/integration/sqlite/test_v050_privacy_matrix.py` → 4 passed（SQLite 在普通环境即通过，未触发 AGENTS 沙盒超时）。
  - 叠加既有闭环相关 e2e/integration（replay lifecycle、feedback_trace_privacy、feedback_projection、online_evaluation、trace_events）→ 16 passed。
  - `-m "unit or contract or e2e"` → 1444 passed, 124 deselected（aiosqlite 线程收尾 “Event loop is closed” warning 非失败）。
  - `ruff format`/`ruff check src tests` 通过；`pyright`（全量）→ 0 errors；`git diff --check` 通过。
- Commit message/hash：`test(e2e): verify v0.5 feedback loop and privacy` / 短 hash `8c38c19`。
- 遗留问题：无。Phase 6 文档与发布门禁待办（Step 6.1/6.2）。
- 下一步：Step 6.1 — 完成反馈、追踪、重放和评测文档。

### Step 6.1 — 完成反馈、追踪、重放和评测文档（2026-09-23）

- 实际操作：**仅文档**，未改运行时代码/DTO/API/migration/依赖/包版本/CHANGELOG。同步 Step 0.2 冻结的契约文档到“已实现”现实，并新增两篇使用文档，再在 README/user-guide/api/sdk/embedded-quickstart/privacy 里补入口链接与脱敏示例；只写 v0.5.0 已交付行为。
- 涉及文件及作用：
  - 新增 `docs/replay-and-observability-v0.5.md`：反馈闭环图、Embedded/HTTP/Remote 上报 feedback、trace（error/skip 可解释）、线上汇总（聚合无正文、半开窗口、无未认证 trace 读）、显式纠正→显式 Memory、`ReplayRequest/ReplayReport` 读法与 dry-run 非破坏/确定性/版本限制、低置信度 `recommend` 固定门控、export/purge 覆盖。
  - 新增 `docs/evaluation-v0.5.md`：三态分离、数据集元数据与领域中性 case 集（内嵌真实 `quality_v050.json` 片段）、各指标分子/分母/方向/空样本 unavailable 口径、校准（bins/ECE/Brier）、线上比率以 `shown` 为分母且带选择/暴露偏差注记、Provider 对比公平规则（共享 case、error/skip 计 miss、稳定 tie-break、无正文）、runner/report/CLI（`personalization-core-eval`、`-m ...evaluation.cli`、退出码）。
  - 同步 `docs/feedback-contract-v0.5.md`：状态改“v0.5.0 已实现”；§3 更正 `trace_id` 由**调用方拥有/mint**（`ContextBuildMetadata` 无 trace_id，Core 不自动铸造）；§13 列出已落地 HTTP/SDK 入口、`PUBLIC_API_VERSION` 仍 0.4.0、replay 非 HTTP 路由。
  - `README.md`：阅读清单加三链接 + “它如何工作”段加 v0.5 闭环说明；`docs/user-guide.md`：新增“反馈、追踪、重放与评测闭环（v0.5）”小节含 SDK 示例；`docs/api.md`：新增 v0.5 四端点表、包裹体、scope/未知字段/created-replayed/窗口与无正文与无 trace 读说明；`docs/privacy.md`：新增 v0.5 事件复用 events 表的 export/purge/审计/scope 与无正文小节；`docs/sdk-quickstart.md`/`docs/embedded-quickstart.md`：各加 v0.5 feedback/trace/summary 示例段。
- 验证命令与结果：
  - 临时脚本抽取所有 ```json 代码块 `json.loads`：全部解析通过；正则抽取相对链接 `](...)` 对 `docs/`（README 用仓库根）逐一存在性检查：全部可解析（含新链到 `replay-and-observability-v0.5.md`/`evaluation-v0.5.md`）。
  - `git diff --check` → 通过（exit 0）。无运行时代码/迁移/依赖改动，无需运行代码测试。
- Commit message/hash：`docs(v0.5): document feedback and evaluation loop` / 短 hash `9633eb0`。
- 遗留问题：无。发布门禁（ruff/pyright/全量提升权限测试/build/release_smoke、28/28 核对、不 push/不 tag）在 Step 6.2。
- 下一步：Step 6.2 — 完成 v0.5.0 全量验证与发布准备。

### Step 6.2 — 完成 v0.5.0 全量验证与发布准备（2026-09-23）

- 实际操作：执行完整发布门禁并核对计划/progress/代码一致；**未创建 tag、未 push、未发布包、未改包版本/CHANGELOG、未破坏历史**；本步只产生门禁记录 commit。逐项验收见下。
- 涉及文件及作用：仅 `work_docs/progress/progress_v0.5.0.md` 与 `AGENTS.md` 状态推进；`uv build` 产物落 `dist/`（被忽略，不入库）。
- 门禁执行与真实结果（均 `env UV_NO_SYNC=1 UV_CACHE_DIR=/tmp/... uv run ...`，普通沙盒未触发 SQLite/HTTP 超时）：
  - `ruff format --check src tests` → 311 files already formatted（通过）。
  - `ruff check src tests` → All checks passed。
  - `pyright`（全量 src+tests, strict）→ 0 errors。
  - 全量 `pytest -q` → **1553 passed, 15 skipped, 0 failed, 0 timeout**（9.4s）。15 个 skip 全部有具体原因：`tests/evaluation/test_external.py`（外部 Provider 评测需 `EVAL_EXTERNAL=1`，opt-in）1 项、`tests/integration/postgres/*`（`POSTGRES_TEST_URL` 未配置）14 项；均非失败、非 timeout。aiosqlite 线程收尾的 “Event loop is closed” 为 teardown warning，非用例失败。
  - `uv build` → 成功产出 `personalization_core-0.4.0` wheel + sdist（版本号未动，符合“不擅自升版本”）。
  - `uv run python scripts/release_smoke.py` → exit 0（用安装包跑通 ingest→drain→evaluation 冒烟）。
- 一致性核对：
  - **28/28 Step 各自独立可解析 commit**：Step 0.1…6.1 已各有 `feat/test/docs` commit（见 `git log 4718384..HEAD`，27 个既有 + 本次 6.2）。
  - **migration 与 Event-only 决策一致**：`migrations/versions/` head 仍为 `0006_profile_candidates`，v0.5 未新增迁移或表；反馈/trace 全部走既有 `events` 表 `properties`。
  - **无意外依赖**：`pyproject.toml`/`uv.lock` 未改动。
  - **OpenAPI / public API / 文档 / progress 与代码一致**：`test_openapi_compatibility`（baseline 无破坏性删除 + `docs/openapi-0.4.0.json` 快照与当前 app 一致）、`test_public_api_freeze`、`test_v050_public_api` 全通过；`PUBLIC_API_VERSION` 仍 `0.4.0`；Step 6.1 文档描述与实现一致（trace_id 由调用方拥有等）。
  - **本地完整测试树前提**：`tests/` 被 `.gitignore` 忽略，Step 5.3/5.4/5.5 的新契约/E2E/隐私文件按既有约定以 `git add -f` 单独入库，`docs/*/openapi.json` 快照为已跟踪文件；“全量通过”仅在含完整未跟踪测试树的本地工作区有效，非干净检出可复现——已在记录中标注。`git status`/`git diff` 除本文档外无本任务遗留。
- 验收标准逐条：28/28 完成 ✓；全量无失败/timeout、skip 有因 ✓；lint/format/pyright/build/smoke 通过 ✓；migration 与 Event-only 一致、无意外依赖 ✓；OpenAPI/public API/文档/progress 与代码一致 ✓；测试树前提已声明、工作区无遗留 ✓。
- Commit message/hash：`chore(release): verify v0.5 feedback readiness` / 短 hash `161f3f5`。
- 遗留问题：无（发布动作留给用户决定）。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0013）

- 实际操作：修复已完成 v0.5.0 计划之外的回放版本/维度/历史状态、结构化纠正投影事务与公开入口、线上曝光去重和 SQLite 测试引擎清理；同步评测/回放文档。原 28/28 Step 状态未变。
- 涉及目录及作用：`src/personalization_core/application/` 处理 replay、Feedback/Event/Memory 共事务与 online exposure；`src/personalization_core/domain/` 拒绝空 replay dimensions；`src/personalization_core/sdk/` 公开反馈入口执行结构化 correction projection；`tests/` 增加回归并修复 SQLite engine teardown；`docs/` 校正指标和 replay 契约；`work_docs/MAINTENANCE.md` 新增 MNT-0013。
- 验证：提升权限 `pytest -q` → 1559 passed, 15 skipped, 0 failed, 0 warnings（本地完整测试树；skip 为 Provider opt-in / 未配置 PostgreSQL）；定向回归 63 passed；`ruff check src tests`、`ruff format --check src tests`、`pyright` 均通过。
- Commit message：`fix(v0.5): correct replay and feedback edge cases`。
- 遗留问题：无；全量测试结论只适用于当前含完整 `tests/` 的本地工作区。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0014）

- 实际操作：新增显式启用的本地 SQLite Web UI，支持手动录入通用 Event，并按
  `(tenant_id, namespace, subject_id)` 查看 Event、Memory、Feature State 和最新 Profile；写入
  复用 Application Service，新增本地工厂、启动命令、文档和合约测试。原 v0.5.0 28/28 Step
  状态未变。
- 涉及文件及作用：`src/personalization_core/api/routers/local_web.py` 提供页面、输入 DTO、
  ingest/data 路由；`src/personalization_core/api/local.py` 提供 SQLite App factory；
  `src/personalization_core/api/app.py` 和 `routers/__init__.py` 提供显式挂载开关；
  `pyproject.toml` 注册 `personalization-core-web`；`docs/local-web.md` 记录使用边界；
  `tests/contract/api/test_local_web.py` 覆盖浏览器入口闭环。
- 验证：默认沙盒 SQLite smoke 超时（已知环境限制）；提升权限 SQLite smoke 通过；本地 Web
  合约 1 passed；提升权限 API 定向回归 6 passed；OpenAPI 兼容性 2 passed；涉及文件
  `ruff format --check`、`ruff check`、`pyright` 全部通过。
- Commit message/hash：`feat(web): add local SQLite browser UI` / `c75f1a7`。
- 遗留问题：无；页面仅面向 localhost 本地开发，不应直接公网暴露；未新增 migration/依赖。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0015）

- 实际操作：让本地 Web 页面在加载时显示当前时间和自动生成的幂等键，并在 Event 成功后更新；
  新增 Memory 手动录入表单和 `/ui/memory` 路由，按现有 Application Service 写入；原 v0.5.0
  28/28 Step 状态未变。
- 涉及文件及作用：`src/personalization_core/api/routers/local_web.py` 增加 Memory 输入 DTO、
  路由、表单和默认值逻辑；`tests/contract/api/test_local_web.py` 增加 Memory 闭环断言；
  `docs/local-web.md` 更新使用说明；`work_docs/` 记录维护结果。
- 验证：`pytest -q tests/contract/api/test_local_web.py` → 1 passed；涉及文件 Ruff format/check、
  Pyright 全部通过；页面 smoke 验证 Event/Memory 写入及 scope 查询。
- Commit message/hash：`feat(web): add memory input and visible defaults` / `1824b8e`。
- 遗留问题：无；页面仍仅面向 localhost 本地开发，无新增依赖/migration/版本变化。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0016）

- 实际操作：定位 `personalization.db` 的 Alembic 标记与真实表结构漂移，新增本地 Web 启动前
  migration，并修复旧 `Base.metadata.create_all` 数据库的 0003/0005 缺失列；实际数据库升级到
  `0006_profile_candidates`，原有 Subject/Event 保留。v0.5.0 28/28 Step 状态未变。
- 涉及文件及作用：`src/personalization_core/api/local.py` 在本地 Web 启动前升级/修复 SQLite；
  `tests/contract/api/test_local_web.py` 覆盖 legacy marker 修复；`work_docs/` 记录维护结果。
- 验证：备份副本升级成功；实际数据库 integrity check 为 `ok`；实际 scope
  `bilibili/agent/dylan` Web 查询 HTTP 200；定向测试 4 passed；Ruff/Pyright 全部通过。
- Commit message/hash：`fix(web): repair legacy SQLite schema before serving` / `d03c534`。
- 遗留问题：无；实际数据库备份位于 `/tmp/personalization-core-before-feature-repair-final.sqlite`，
  无新增依赖或 migration 文件。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0017）

- 实际操作：将本地 Web 的 Event 与 Memory 改为左右两列、每列纵向排列；固定/自动字段使用灰色
  禁用控件；`/ui/data` 与页面数据表保留并展示每类记录的全部字段和 `null` 值。v0.5.0 28/28
  Step 状态未变。
- 涉及文件及作用：`src/personalization_core/api/routers/local_web.py` 调整 HTML/CSS、禁用字段
  提交逻辑及完整字段序列化；`tests/contract/api/test_local_web.py` 增加布局、禁用字段和 null
  字段回归断言；`docs/local-web.md` 更新使用说明；`work_docs/` 记录本次维护。
- 验证：`ruff format` 2 files left unchanged；`ruff check src tests` 通过；`pyright` 0 errors、0
  warnings、0 informations；本地 Web + OpenAPI 定向测试 4 passed；`git diff --check` 通过。
- Commit message/hash：`feat(web): reshape local forms and show full records` / `724ad30`。
- 遗留问题：无；无新增依赖、migration 或版本变化，页面仍仅面向 localhost。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0018）

- 实际操作：新增根目录 `learning.md`，将库的 Scope、Embedded/Sync/Remote/HTTP 调用方式以及
  Event、Entity、Evidence、Memory、Context、Feedback、Trace、Profile、导出和清理的输入构造整理
  成中文示例。v0.5.0 28/28 Step 状态未变。
- 涉及文件及作用：`learning.md` 提供可离线查看的调用学习文档；`work_docs/` 记录本次维护。
- 验证：`git diff --check` 通过；Markdown fenced code block 配对检查通过。
- Commit message/hash：`docs(repo): add library usage guide` / `6942017`。
- 遗留问题：无；未修改运行时代码、依赖、迁移或版本号。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0019）

- 实际操作：新增 `scripts/print_profile.py`，默认读取 `personalization.db` 的
  `local/default/user-001`，自动处理 pending jobs、刷新 Profile 并打印 JSON；支持数据库和 Scope
  参数。v0.5.0 28/28 Step 状态未变。
- 涉及文件及作用：`scripts/print_profile.py` 提供可直接运行的短命令；`work_docs/` 记录本次维护。
- 验证：Ruff format/check 通过；Pyright 0 errors、0 warnings、0 informations；脚本输出合法 Profile
  JSON，状态 `complete`，处理 200/200 条 Event。
- Commit message/hash：待提交，`feat(tools): add profile output command`。
- 遗留问题：无；未修改依赖、迁移或版本号。
- 下一步：等待用户决定版本号 / CHANGELOG / tag / push / 发布；不自动执行。

## 计划外维护（MNT-0020）

- 实际操作：整理旧项目核心逻辑为 `CORE_LOGIC_REFERENCE.md`，共 22 个主题章节，附问题导航、源码符号/SDK/HTTP 索引、现有行为边界与新项目取舍建议。v0.5.0 28/28 Step 状态不变。
- 涉及文件及作用：根目录交接文档以 `700ac783d11b73ed0cb16ea7e853d6ea2da91810` 为源码基线，描述输入、记忆、特征、画像、Context、反馈、任务、持久化、隐私、重放和评测；`work_docs/` 记录本次维护。
- 验证：`python /tmp/personalization-core-doc-check.py` 通过，全部 101 个非初始化生产模块均有导航；118 个唯一本地链接、24 个显式锚点、247 个顶层公开符号、代码围栏与 JSON 示例检查通过。`git diff --cached --check`、`git diff --check` 通过，重要差异检查完成。文档任务未新增/运行测试。
- Commit message/hash：`docs(core): document core logic for project handoff` / `7f4bc4d`；已跟踪的维护/进度文件随后提交记录，以保存真实文档 commit hash。
- 遗留问题：本次文档无未完成项；正文列出的旧实现限制未在本次修复，未修改运行时代码、依赖、迁移或版本。
- 下一步：交给新项目 Agent 按需查询；旧项目发布动作继续等待用户决定，不自动执行。
