# Personalization Core v0.5.0 Development Plan

> 版本：v0.5.0
> 主题：反馈、评估与可观测闭环
> 基线：v0.4.0 ContextBundle、append-only Event、Feature/Profile 重建、Subject export/purge、通用 evaluation
> 状态：计划已建立；所有 Step 初始为 [ ]
> 技术栈：沿用 Python >=3.11、uv、Pydantic v2、SQLAlchemy 2.x、FastAPI、pytest、pytest-asyncio、Hypothesis、Pyright strict、Ruff；原则上不增加运行时依赖。

本文是 Coding Agent 的逐步实施合同。一次只执行一个 Step；完整生命周期为：确认当前 Step → 检查代码 → 实现 → 测试 → 验收 → 检查 Git diff → Commit → 更新 progress → 停止。计划初始化本身不代表开始 Step 0.1。

## 0. Coding Agent 执行协议

### 0.1 开始任务

1. 完整阅读 `AGENTS.md`、本计划、`work_docs/progress/progress_v0.5.0.md`、`work_docs/MAINTENANCE.md` 和 `work_docs/command.md`。
2. 执行 `git status --short --branch --untracked-files=all`，保留现有修改。
3. 从 progress 确认 Phase、唯一当前 Step、最近 commit、遗留问题和下一步；没有 `[~]` 时只能开始 progress 指定的第一个 `[ ]`。
4. 检查当前 Step 的前置条件、文件清单、实现、排除项、测试和验收，再核对真实代码。
5. 若现状与计划在数据模型、模块边界、持久化、反馈语义或隐私行为上明显不符，标记 `[!]`、写明证据并停止报告，不得自行选另一种架构。

### 0.2 单 Step 生命周期

```text
确认当前 Step 并标记 [~]
→ 检查现有代码和用户修改
→ 只实现当前 Step
→ 运行指定测试与必要回归
→ 逐项验收
→ git status / git diff / git diff --check
→ 创建仅含当前 Step 的 Commit
→ 将 [~] 改为 [x] 并更新 progress（含文件作用、验证、commit、遗留、下一步）
→ 向用户汇报并停止
```

### 0.3 状态、变更和提交

- `[ ]` 未开始；`[~]` 进行中；`[x]` 已通过验收并提交；`[!]` 阻塞。任何时候最多一个 `[~]`。
- 文件清单是预期范围。若确需额外文件，先在 Step 范围内说明原因；若改变架构或 Step 边界，标记 `[!]` 并等待用户决定。
- Commit 前执行 `git status --short --branch --untracked-files=all`、`git diff --check`、`git diff -- <本 Step 文件>`，确认无无关/敏感/生成文件。
- 一个 Step 对应一个最终可验收 commit；格式 `type(scope): description`。不得自动 push，不执行 force push、hard reset 或共享历史 rebase。
- `tests/` 被忽略的约定保持不变；Ruff 必须显式使用 `src tests`。SQLite/HTTP 测试若在沙盒初始化超时，按 AGENTS.md 在提升权限环境用现有 `.venv` 与 `UV_NO_SYNC=1` 复核，不能把超时记为通过。

## 1. 项目目标

让 Core 能追踪画像/上下文被如何用于调用方决策、用户如何反馈、反馈如何成为新的事实，以及 Feature/Profile/Context 派生结果是否有效。通过可重放事实、通用离线评测、Provider 对比和线上反馈指标形成可追溯闭环，同时保持 Core 不绑定特定模型、推荐领域或内容平台。

目标闭环：

```text
Event 事实 → Feature / Profile → ContextBundle → 调用方 Provider / 决策
    ↑                                                   ↓
    └──── 用户接受、拒绝、跳过、修改、明确纠正等反馈 Event
```

## 2. 核心需求

1. 反馈使用带 schema version 的 append-only Event 表达；类型覆盖展示、接受、拒绝、跳过、修改、明确纠正。反馈指向可选的 Context/决策追踪 id 与目标资源引用，作用域恒为 `(tenant_id, namespace, subject_id)`。
2. 每次 Context 输出可记录使用的 Memory、Feature、Evidence 标识；Provider/决策记录可记录名称、版本、输入契约版本、结构化结果摘要及关联 Context。仅存必要摘要、引用、计数和 hash，不存候选正文、原始 prompt、原始 Provider 响应或自然语言答案。
3. 调用追踪和反馈都写入现有 Event 存储；不建立专用追踪表或 migration。Event `properties` 必须符合 JSON、大小和脱敏约束；具体上限在 Step 0.2 冻结。
4. 从原始 Event 以显式 pipeline/algorithm 版本和固定 `as_of` 重建 Feature、Profile 和 Context；报告输入范围、版本、输出摘要、错误和可重放限制。重放必须有 dry-run/隔离输出能力，不得悄悄覆盖线上派生状态。
5. 建立不依赖 Bilibili 或单一内容领域的评测数据格式，包含数据集版本、算法/契约版本、任务类型、预期/观测结果和来源引用；数据集中不放个人敏感正文。
6. 分别度量 Feature 提取准确率、偏好推断准确率、证据覆盖率、置信度校准，以及 Context 相关性、约束遵守、冲突暴露和 token 效率。所有指标定义分母、空样本行为和方向；不得把单一离线值当作线上效果代理。
7. 区分离线回放评测、Provider 对比评测和线上反馈评测；报告必须标明数据来源、样本量、时间窗口、版本和是否运行外部 Provider。
8. 低置信度结果支持 `skip`、`degrade`、`request_confirmation`、`retry_stronger_provider` 等可解释决策建议。Core 不负责自动调用模型或代替证据规则；Provider 调用由调用方显式执行。
9. feedback、trace、评测查询遵守 tenant/namespace/subject 隔离；Subject export 包含适用的事件；purge 删除其事件及关联数据并保留既有最小 purge 审计语义；日志不暴露原文。

## 3. 非目标

- 没有真实反馈数据时训练复杂推荐模型、在线学习模型、协同过滤或跨租户模型。
- 用单一离线指标推断所有领域线上效果，或给所有 Provider/领域设一个普适阈值。
- Core 内置或强制调用 LLM、Tokenizer、外部推荐服务；本版本不新增供应商绑定。
- 把模型置信度作为绕过 Evidence、scope、用户明确表达或 Profile 冲突规则的授权。
- 存储候选正文、prompt、完整 Provider 响应、答案自然语言或敏感 evidence excerpt；自动把 Provider 输出转成事实。
- 把追踪结果持久化到专用表、引入 migration，或改变既有 Event 幂等、Subject scope、export/purge 语义；若实现发现必须如此，停止报告架构偏差。
- 为了指标好看调整数据集标签、降低断言、忽略失败样本或合并三类评测。
- 本计划不包含发布 tag、push 或发布到包索引。

## 4. 技术栈与总体架构

沿用仓库现有 Python/asyncio、Pydantic、SQLAlchemy、FastAPI、Embedded/Remote SDK 和 evaluation CLI。新增数据以现有 `EventCreate` → `EventService` → `EventRepository` 流程持久化；Application 用例只依赖 ports；评估核心尽量为纯函数；HTTP 路由不得直接访问 Repository。

```text
Feedback API / Context caller
          ↓
Application FeedbackService / TraceService / ReplayService
          ↓ ports (EventRepository, UoW, rebuild services, Clock)
Existing Event rows (versioned properties; subject scoped)
          ↓
Feature/Profile/Context rebuild → evaluation datasets + pure metrics
          ↓
offline replay | provider comparison | online feedback reports
```

依赖方向遵循 `domain ← application ← api/sdk`，`ports ← infrastructure`；evaluation 依赖 Domain DTO/纯指标，不依赖具体 adapter、Provider 或 HTTP。

## 5. 模块划分

- `domain/events.py` 与新增 `domain/feedback.py`：事实事件及反馈/追踪 payload schema、版本和校验。
- `application/feedback_service.py`、`trace_service.py`、`replay_service.py`：输入校验、作用域、写入/读取和重建编排。
- `ports/repositories.py`：现有 Event 查询能力的最小必要扩展；不得引入具体 ORM 类型。
- `evaluation/models.py`、`metrics.py`、`runner.py`、`report.py`、`cli.py`：通用数据集、离线回放、Provider 比较、线上反馈指标和报告。
- `api/models.py`、`api/routers/feedback.py`、依赖注入和 SDK：按计划逐步暴露契约。
- `infrastructure/`：复用 Event JSON properties 与已有数据库实现；除非用户重新确认，不新增表/migration。

## 6. 核心数据结构和关键决策

- `FeedbackKind`：`shown | accepted | rejected | skipped | modified | corrected`。`shown` 可以是带关联 id 的展示事实；派生的匿名汇总曝光可纳入线上统计，但不单独构成偏好证据。
- `FeedbackEventPayload`：`schema_version`、`feedback_kind`、可选 `trace_id` / `decision_id` / 目标类型与稳定 id、发生时间、结构化修改/纠正字段及受控 metadata。不得接收自由文本作为自动事实。
- `ContextUsageTrace`：`trace_id`、Context 构建/策略版本、as_of、Memory IDs、FeatureState keys、Evidence IDs、scope、必要计数和 digest。无正文。
- `ProviderExecutionTrace`：`trace_id`、provider name/version、input contract version、关联 context trace、结构化结果 digest/有限白名单字段、结果状态和时间。禁止 raw input/output。
- `ReplayRequest/ReplayReport`：subject、时间窗/事件水位、pipeline/algorithm/context policy 版本、固定 as_of、模式（dry-run/commit projection）、输入输出摘要和逐段错误。权限必须在 subject scope 内。
- 通用 Evaluation Dataset：`dataset_name/version/domain/task/contract_version` 和 typed cases；case 可选择 feature extraction、preference inference、evidence coverage、calibration、context quality、provider comparison、online feedback。未知额外字段拒绝。
- 指标：使用明确公式和样本数；置信度校准报告 reliability bins / Brier-style score（若其标签语义足以支持），空数据显式失败或 unavailable，不伪造 0 分。
- 低置信度默认产出纯数据建议，不执行外部副作用；操作方可选择跳过、降级、人工确认或显式重试。
- Context 与 Provider trace 复用 Event properties 且版本化。若 Event 存储体积约束、删除追踪或查询性能无法安全满足，不自行换表，标记 `[!]` 交由用户决策。

## 7. 推荐目录结构

```text
src/personalization_core/
├── domain/{events.py,feedback.py}
├── application/{feedback_service.py,trace_service.py,replay_service.py}
├── ports/{repositories.py,unit_of_work.py}
├── evaluation/{models.py,metrics.py,runner.py,report.py,cli.py,datasets/}
├── api/{models.py,dependencies.py,routers/feedback.py}
└── sdk/{async_client.py,client.py,remote_client.py}
tests/{unit,contract,integration,e2e,evaluation}/
docs/{feedback-contract-v0.5.md,replay-and-observability-v0.5.md,evaluation-v0.5.md}
```

以上为预期路径而非硬限制；调整模块边界必须先停下报告。

## 8. 测试与 Git 策略

- Domain：合法类型/枚举、版本、scope、字段长度、有限 JSON、禁止正文和拒绝未知字段。
- Application/Repository：subject scope、幂等、重复反馈、追踪引用校验、分页/时间窗、重放不覆盖模式、空值和失败部分报告。
- Privacy/Integration：SQLite migration head 不变；export/purge 覆盖；跨 tenant/namespace/subject 无法读取；日志和报告无正文。
- Evaluation：公式手算 fixture、空样本、标签边界、排序和报告可重复；通用 fixture 不含领域专属概念。
- Public API：Embedded/HTTP/Remote 同义契约、错误码、兼容性 snapshot 和 OpenAPI 更新（仅实际公共变更 Step）。
- 每 Step 运行目标 pytest 文件，再执行 `uv run ruff format --check src tests`、`uv run ruff check src tests`、`uv run pyright` 中与修改有关者；回归范围依 Step 定义。全量测试/发布门禁依 `work_docs/command.md` 与 `AGENTS.md`。
- Commit message：`feat(feedback): ...`、`feat(trace): ...`、`feat(evaluation): ...`、`test(replay): ...`、`docs(v0.5): ...`。Commit 后记录完整 message/hash；不 push。

## 9. 开发路线总览

### Phase 0：基线审计与契约冻结

- [ ] Step 0.1 审计 Event、重建、Context、评估与隐私基线
- [ ] Step 0.2 冻结反馈、追踪、重放与低置信度契约

### Phase 1：反馈事实与可观测追踪

- [ ] Step 1.1 定义反馈 Event 结构和分类
- [ ] Step 1.2 接入反馈 Event 写入与作用域校验
- [ ] Step 1.3 定义 Context 使用与 Provider 执行摘要契约
- [ ] Step 1.4 将调用追踪记录为追加式 Event
- [ ] Step 1.5 扩展导出、删除与 purge 的追踪覆盖
- [ ] Step 1.6 将明确纠正写为有 Event 证据的显式 Memory

### Phase 2：从事实重放派生结果

- [ ] Step 2.1 定义有版本的重放请求、范围和报告
- [ ] Step 2.2 实现 Feature 与 Profile 确定性重放协调
- [ ] Step 2.3 实现 Context 重放和输出差异摘要
- [ ] Step 2.4 验证重放隔离、幂等性和历史可解释性

### Phase 3：通用离线评测和指标

- [ ] Step 3.1 定义领域无关评测 case 与数据集元数据
- [ ] Step 3.2 实现 Feature 提取、偏好准确率和证据覆盖率指标
- [ ] Step 3.3 实现置信度校准指标及分桶报告
- [ ] Step 3.4 实现 Context 相关性、约束、冲突和 token 效率指标
- [ ] Step 3.5 接入离线回放评测运行器、报告与 CLI

### Phase 4：Provider 对比与线上反馈评测

- [ ] Step 4.1 定义 Provider 对比输入、运行记录与公平比较规则
- [ ] Step 4.2 实现不绑定厂商的 Provider 对比评测执行器
- [ ] Step 4.3 定义线上反馈评测窗口和聚合指标
- [ ] Step 4.4 实现线上反馈指标查询与租户隔离

### Phase 5：低置信度策略及公共入口

- [ ] Step 5.1 定义低置信度处置策略及决策结果
- [ ] Step 5.2 将置信度门控接入 Context/推断交接边界
- [ ] Step 5.3 暴露反馈与追踪的 Python/Embedded API
- [ ] Step 5.4 暴露 HTTP/Remote SDK 反馈和评估边界
- [ ] Step 5.5 验证完整反馈闭环、隐私和跨租户隔离

### Phase 6：文档与发布门禁

- [ ] Step 6.1 完成反馈、追踪、重放和评测文档
- [ ] Step 6.2 完成 v0.5.0 全量验证与发布准备

## 10. 详细实施步骤

### Phase 0：基线审计与契约冻结

#### Step 0.1 — 审计 Event、重建、Context、评估与隐私基线

- **目标**：形成可引用的代码基线清单，指出可复用入口和缺口；不改运行时代码。
- **为什么现在做**：后续每个契约依赖现有 Event schema、rebuild 行为、evaluation 结构及 export/purge 语义；先确认真实实现，避免重复造轮子。
- **前置条件**：无。
- **涉及文件**：新增 `work_docs/plan/v0.5-baseline-audit.md`；修改无；删除无。
- **实现要求**：审计 `domain/events.py`、`event_service.py`、`repositories.py`、`rebuild_service.py`、`feature_service.py`、`profile_service.py`、`context_service.py`、evaluation、`subject_service.py`、`sqlalchemy_uow.py`、API/SDK 路由和对应测试；记录 Event 大小/过滤能力、时间点、可否隔离重放、导出和 purge 清单、已有指标和可直接复用测试。引用具体符号及限制。
- **不在本步骤处理**：不新增 DTO、API、数据库表、migration 或实现反馈功能。
- **测试**：新增无；运行 `git status --short --branch --untracked-files=all`、相关现有目标测试（只读基线）和 `git diff --check`；命令以审计涉及模块为准。
- **验收标准**：
  - [ ] 基线报告覆盖上述模块并给出路径/符号。
  - [ ] 明确重放是否会覆盖当前派生状态及安全隔离方式。
  - [ ] 明确现有 export/purge 是否含新增 Event properties。
  - [ ] 报告列出方案无法满足的限制；若影响架构则标记 `[!]` 并停止。
  - [ ] 未修改运行时代码，diff 无无关内容。
- **Git Commit**：完成报告和检查后 `docs(plan): audit v0.5 implementation baseline`；只提交报告；记录 hash。
- **完成后的状态**：v0.5.0 实施以已核实的仓库能力为依据。
- **下一步**：Step 0.2 — 冻结反馈、追踪、重放与低置信度契约。

#### Step 0.2 — 冻结反馈、追踪、重放与低置信度契约

- **目标**：把第 2、6 节原则落成具体事件字段、限制和兼容规则。
- **为什么现在做**：Step 0.1 提供事实依据；后续 Domain/API/存储实现依赖契约冻结。
- **前置条件**：Step 0.1 已完成。
- **涉及文件**：新增 `docs/feedback-contract-v0.5.md`；修改本计划仅当审计发现已有文字事实错误且经用户决定；删除无。
- **实现要求**：冻结 Event type 命名、feedback payload schema version、幂等键策略、trace 关联 id、可保存字段白名单/禁止字段、最大 properties/列表大小、时间语义、反馈能否形成事实的规则；冻结 dry-run replay 输入输出和不可覆盖保证；定义评估三类数据来源；定义低置信度建议语义但不设跨领域普适阈值。兼容现有 Event API，追踪使用 Event properties，不新增表/migration。
- **不在本步骤处理**：不实现运行时代码、不承诺具体领域阈值、不更改现有 Event 的公共 schema。
- **测试**：新增文档契约示例 JSON 校验（计划实施后由 Step 1.1 起补充）；本步骤运行 Markdown 链接/JSON 代码块校验及 `git diff --check`。
- **验收标准**：
  - [ ] 反馈种类、字段、作用域、幂等和纠正规则无未决解释。
  - [ ] Context/Provider trace 的允许与禁止数据明确。
  - [ ] 重放不覆盖行为及三类评估边界明确。
  - [ ] 不需要新增表/migration；若无法满足须 `[!]` 停止。
  - [ ] 文档示例可解析且链接有效。
- **Git Commit**：`docs(feedback): freeze v0.5 event contracts`。
- **完成后的状态**：实现步骤可按稳定、隐私受限的事件契约推进。
- **下一步**：Step 1.1 — 定义反馈 Event 结构和分类。

### Phase 1：反馈事实与可观测追踪

#### Step 1.1 — 定义反馈 Event 结构和分类

- **目标**：提供严格的 domain DTO，把反馈种类和结构化字段表达为 append-only Event 输入。
- **为什么现在做**：契约已冻结；写入服务、trace 引用和后续线上评测都需要稳定 schema。
- **前置条件**：Step 0.2 完成。
- **涉及文件**：新增 `domain/feedback.py`、`tests/unit/domain/test_feedback.py`；修改 `domain/enums.py`（若 enum 有统一出口）、`domain/__init__.py`；删除无。
- **实现要求**：定义 `FeedbackKind` 和 `FeedbackEventPayload`；校验 schema version、有限 JSON、字段长度、修改/纠正结构、受控 metadata、目标引用和时间；payload 转换为现有 `EventCreate` 所需字段，禁止自由文本被默认为用户事实；字段未知时拒绝。保持主体由服务注入，不让 payload 自带可伪造 tenant scope。
- **不在本步骤处理**：不写数据库、不加 HTTP/SDK、不把 feedback 自动投影成 Memory/Profile。
- **测试**：`uv run pytest tests/unit/domain/test_feedback.py -q`；正常枚举和纠正 payload；边界大小/空字段；未知版本、额外字段、非法时间和非有限 JSON；公共旧 Event 测试回归。
- **验收标准**：DTO 字段与契约一致；所有边界/异常测试通过；现有 Event schema 行为不变；Ruff/Pyright 通过。
- **Git Commit**：`feat(feedback): define feedback event contracts`。
- **完成后的状态**：调用层可以构造经过校验且不会自行声明主体的反馈事实。
- **下一步**：Step 1.2 — 接入反馈 Event 写入与作用域校验。

#### Step 1.2 — 接入反馈 Event 写入与作用域校验

- **目标**：应用服务可将反馈持久化为现有 Event，并保持 subject 隔离和幂等语义。
- **为什么现在做**：Domain payload 已可校验；trace 与在线统计需要持久化反馈来源。
- **前置条件**：Step 1.1 完成。
- **涉及文件**：新增 `application/feedback_service.py`、对应 unit/contract tests；修改 `application/event_service.py` 或 `dto.py`、`application/__init__.py`；删除无。
- **实现要求**：`FeedbackService.record(subject, payload)` 将调用者认证后的 `SubjectRef` 注入 Event；复用 EventService/Repository 的幂等和事务；返回新建/重放/冲突结果；关联 trace 时必须确认其属于同一 Subject scope；不允许反馈引用另一个租户或不存在的资源被泄漏区分。Feedback 作为事实存储，不直接改变 Profile。
- **不在本步骤处理**：不新增专用表，不暴露外部 API，不生成线上评估报告。
- **测试**：`uv run pytest tests/unit/application/test_feedback_service.py tests/contract/test_feedback_service.py -q`；重复提交、幂等冲突、跨 scope trace、未知 subject、事务失败和合法反馈；相关 EventService 回归。
- **验收标准**：反馈落入 Event repository 并保留 schema version；重复请求按既有幂等约定处理；跨 scope 无法读取/绑定；所有目标测试通过。
- **Git Commit**：`feat(feedback): persist scoped feedback events`。
- **完成后的状态**：Core 可安全接收并持久化结构化用户反馈事实。
- **下一步**：Step 1.3 — 定义 Context 使用与 Provider 执行摘要契约。

#### Step 1.3 — 定义 Context 使用与 Provider 执行摘要契约

- **目标**：定义无敏感正文的调用追踪 domain payload。
- **为什么现在做**：反馈已经可关联稳定 Event；在写入前需冻结 payload 白名单和摘要计算。
- **前置条件**：Step 0.2、Step 1.1 完成。
- **涉及文件**：新增 `domain/traces.py`、`tests/unit/domain/test_traces.py`；修改 `domain/__init__.py`；删除无。
- **实现要求**：实现 Context usage 与 Provider execution payload，保存稳定 trace id、Context/策略版本、as_of、Memory ids、FeatureState keys、Evidence ids、Provider 名称/版本、input contract version、状态、结构化结果摘要 digest/受控枚举和时间；canonical digest 固定 JSON 规范；禁止正文、prompt、自然语言响应及非白名单字段；按冻结的大小上限校验。
- **不在本步骤处理**：不写 Event，不改 ContextService，不做调用方自动埋点。
- **测试**：`uv run pytest tests/unit/domain/test_traces.py -q`；确定性 digest、顺序规范化、scope、最大列表、空引用；raw input/output、未知 provider 字段、非 JSON 和无效版本拒绝。
- **验收标准**：trace 可关联 Context 与 Provider 决策；digest 跨进程稳定；模型中不存在正文载体；测试、Ruff、Pyright 通过。
- **Git Commit**：`feat(trace): define privacy-safe execution traces`。
- **完成后的状态**：调用追踪数据形状及隐私边界固定。
- **下一步**：Step 1.4 — 将调用追踪记录为追加式 Event。

#### Step 1.4 — 将调用追踪记录为追加式 Event

- **目标**：通过应用服务存取 Context/Provider trace Event，并按 scope 查询关联记录。
- **为什么现在做**：trace DTO 与反馈写入已有；复用 Event 可形成同一条可导出/删除事实链。
- **前置条件**：Step 1.2、Step 1.3 完成。
- **涉及文件**：新增 `application/trace_service.py` 与测试；修改 Event 查询过滤/Repository、UoW 和对应实现（仅为 scope/time/type 查询所需）；删除无。
- **实现要求**：记录不同 event_type 的 versioned properties；查询强制 `SubjectRef`、时间窗口和分页；只返回经 schema 校验的摘要；关联 feedback 的 trace id 必须同 scope；不向日志写 properties 原文。不得扩大为通用 analytics DB。
- **不在本步骤处理**：不新增 migration/table，不在每次 Context 请求内隐式持久化，不加 HTTP 路由。
- **测试**：`uv run pytest tests/unit/application/test_trace_service.py tests/integration/sqlite/test_trace_events.py -q`；新增/重复/排序/分页/时间界限/非法 payload/跨 scope 查询/数据库重启后读取；Event API 回归。
- **验收标准**：SQLite/PostgreSQL 共用已有 Event schema；migration head 不变；scope 不可绕过；持久化数据只含摘要和标识；测试通过。
- **Git Commit**：`feat(trace): persist context and provider trace events`。
- **完成后的状态**：调用方可显式记录并读取可审计的 Context/Provider 使用记录。
- **下一步**：Step 1.5 — 扩展导出、删除与 purge 的追踪覆盖。

#### Step 1.5 — 扩展导出、删除与 purge 的追踪覆盖

- **目标**：证明反馈和追踪作为 Event 被现有隐私生命周期正确导出和删除。
- **为什么现在做**：新 Event 已持久化；在新增 API/评估读取前确保全生命周期不留孤儿数据。
- **前置条件**：Step 1.2、Step 1.4 完成。
- **涉及文件**：修改 Subject export/purge 相关服务或序列化（仅发现缺口时）、隐私测试；删除无。
- **实现要求**：核实导出含反馈/trace Event 的 versioned properties；purge 删除 Subject 的新 Event 及引用；保留既有最小 purge audit 行为；若已有通用 Event 路径自动覆盖则仅补测试，不为追踪加表。
- **不在本步骤处理**：不扩展 retention 政策、不更改其他 Subject export 字段语义。
- **测试**：`uv run pytest tests/contract/test_subject_export.py tests/integration/sqlite/test_subject_purge.py -q`（按实际文件调整）；正常导出/解码、跨 subject 无混入、purge 后查询为空、purge audit 保留且不含敏感 properties；现有 purge 回归。
- **验收标准**：新事件随 Subject 完整导出且 purge 后不可取回；审计不含反馈正文/trace 内容；无新表或 migration；隐私用例通过。
- **Git Commit**：`test(privacy): cover feedback trace export and purge`（纯测试则使用 test 类型）。
- **完成后的状态**：反馈与可观测 Event 符合现有 Subject 隐私生命周期。
- **下一步**：Step 1.6 — 将明确纠正写为有 Event 证据的显式 Memory。

#### Step 1.6 — 将明确纠正写为有 Event 证据的显式 Memory

- **目标**：用户明确纠正偏好/约束时，追加纠正 Feedback Event，并通过既有 Evidence/Memory/Profile 流程形成之后可用的显式画像事实。
- **为什么现在做**：反馈 Event 和追踪已落库，但仅记录事件不会影响后续 Profile；现有 MemoryService 支持显式 Memory 和 Event-backed Evidence，可复用其冲突治理与画像重建。
- **前置条件**：Step 1.1、1.2 完成；Step 0.2 已冻结 correction payload 到 Memory 字段的映射与授权语义。
- **涉及文件**：新增 `application/feedback_projection_service.py` 及 unit/integration tests；修改 `application/memory_service.py`、evidence/feedback DTO 或 wiring（只在复用现有公开能力不足时）；删除无。
- **实现要求**：仅 `corrected` 或 `modified` 中被用户明确确认的结构化字段可投影；单事务内保存 Feedback Event、Event-backed Evidence，并通过现有显式 Memory 创建/修订入口更新对应 slot；保留原 Event、旧 Memory revision/assertion 和 evidence provenance；重复幂等反馈不得重复创建修订；冲突规则遵循现有显式 authority 规则。`accepted/rejected/skipped/shown` 不自动形成显式 Memory；不解析自由文本。
- **不在本步骤处理**：不把所有反馈转成偏好；不绕开 MemoryService 的 authority、slot、assertion、revision 或权限治理；不直接写 ProfileSnapshot；不新增表/migration。
- **测试**：`uv run pytest tests/unit/application/test_feedback_projection.py tests/integration/sqlite/test_feedback_projection.py -q`；正常更正产生 Event+Evidence+显式 Memory；重复请求幂等；同 slot 原 Memory 留有 revision/assertion；未明确结构化更正不投影；跨 scope、事务回滚和冲突语义。
- **验收标准**：明确纠正可通过既有 Profile rebuild 影响后续 Profile/Context；每项显式 Memory 可追溯到纠正 Event/Evidence；非纠正反馈不改 Memory/Profile；幂等、scope 和事务测试通过；migration head 不变。
- **Git Commit**：`feat(feedback): project explicit corrections into memory`。
- **完成后的状态**：用户明确纠正可以成为有证据、可重放、受显式规则保护的画像事实。
- **下一步**：Phase 2 Step 2.1 — 定义有版本的重放请求、范围和报告。

### Phase 2：从事实重放派生结果

#### Step 2.1 — 定义有版本的重放请求、范围和报告

- **目标**：提供明确、可验证的 ReplayRequest/ReplayReport domain 与 application DTO。
- **为什么现在做**：输入事件和追踪格式已稳定；运行重建前必须约束时间、版本和副作用。
- **前置条件**：Phase 1 完成。
- **涉及文件**：新增 `domain/replay.py`、`tests/unit/domain/test_replay.py`；修改 `application/dto.py` 或 exports；删除无。
- **实现要求**：请求含 SubjectRef（服务参数优先）、事件时间范围/watermark、固定 as_of、pipeline/algorithm/context policy 版本、dry-run/isolated projection 模式和可选维度；报告含输入 Event 数/digest、版本、Feature/Profile/Context 数量和摘要、开始/完成时间、错误分类、可重放性说明。禁止任意跨 subject 和开放式动态 import。
- **不在本步骤处理**：不执行重放、不覆盖线上派生表、不新增 API。
- **测试**：`uv run pytest tests/unit/domain/test_replay.py -q`；合法范围、空区间、naive datetime、未知版本、越权字段和严格报告 schema。
- **验收标准**：版本和 scope 均必填/可信；报告摘要不含正文；dry-run 与正式持久化模式语义清楚；测试通过。
- **Git Commit**：`feat(replay): define versioned replay contracts`。
- **完成后的状态**：重放的输入、输出和副作用边界可审计。
- **下一步**：Step 2.2 — 实现 Feature 与 Profile 确定性重放协调。

#### Step 2.2 — 实现 Feature 与 Profile 确定性重放协调

- **目标**：按请求范围从原始 Event 重建 Feature/Profile，默认不覆盖当前派生状态。
- **为什么现在做**：Replay DTO 冻结，既有 rebuild 服务已具备算法入口；当前可先协调既有能力。
- **前置条件**：Step 2.1 完成；Step 0.1 确认安全隔离实现可行。
- **涉及文件**：新增 `application/replay_service.py` 与 unit/integration tests；必要时修改现有 rebuild 服务/ports；删除无。
- **实现要求**：读取 subject scope 内符合 watermark 的 Event；固定 pipeline/as_of；dry-run 使用隔离 UoW 或不可持久化投影并生成摘要；正式重建必须显式选择并遵从当前现有 rebuild 写入语义。部分失败逐项报告，绝不把不同版本混算；不能安全隔离则标记阻塞而非临时覆盖再回滚。
- **不在本步骤处理**：不构建 Context；不触发 Provider；不变更用户当前 Profile/Feature 输出。
- **测试**：`uv run pytest tests/unit/application/test_replay_service.py tests/integration/sqlite/test_feature_profile_replay.py -q`；同输入 digest 稳定、事件增量/空集、版本差异、失败报告、dry-run 不改变数据库快照、跨 scope 阻断。
- **验收标准**：dry-run 前后持久化派生状态逐字段相同；结果明确记录 pipeline 和 event watermark；tenant isolation 通过；测试通过。
- **Git Commit**：`feat(replay): rebuild feature and profile in isolation`。
- **完成后的状态**：调用方可在不改变当前派生状态时验证事实到 Feature/Profile 的重建。
- **下一步**：Step 2.3 — 实现 Context 重放和输出差异摘要。

#### Step 2.3 — 实现 Context 重放和输出差异摘要

- **目标**：使用固定请求和相同事实版本，重复生成 ContextBundle 并比较结构摘要。
- **为什么现在做**：Feature/Profile 重放可提供隔离输入；Context 是闭环向调用方暴露的最终派生结果。
- **前置条件**：Step 2.2 完成；Context v0.4 构建版本能被显式固定。
- **涉及文件**：扩展 `application/replay_service.py`、`tests/integration/sqlite/test_context_replay.py`；修改 ContextService 仅限注入固定 as_of/版本所需；删除无。
- **实现要求**：重用 ContextService；输入包含原始 ContextRequest 结构（query 只保留 hash 或本次临时参数）、固定 as_of、profile/pipeline/context policy 版本；产出 canonical JSON digest、分栏计数和字段差异，不持久化 Bundle/候选内容；不可重建版本时返回结构化不可重放原因。
- **不在本步骤处理**：不存 Context 快照，不调用 LLM，不更改 Context 排序或截断策略。
- **测试**：`uv run pytest tests/integration/sqlite/test_context_replay.py -q`；同版本同输入 digest 相同、版本变化差异有定位、过期/未来数据时点、query 正文不进报告、跨 scope 隔离。
- **验收标准**：重放报告可识别相同或不同输出；无正文落盘；结果由现有 ContextService 产生而不是复制算法；测试通过。
- **Git Commit**：`feat(replay): replay context with deterministic summaries`。
- **完成后的状态**：Core 可解释固定事实和算法版本下 Context 如何生成。
- **下一步**：Step 2.4 — 验证重放隔离、幂等性和历史可解释性。

#### Step 2.4 — 验证重放隔离、幂等性和历史可解释性

- **目标**：以端到端矩阵验证 Event → Feature → Profile → Context 的可追溯性和非破坏性。
- **为什么现在做**：分段实现后需要验证跨服务协作和历史版本限制。
- **前置条件**：Step 2.2、Step 2.3 完成。
- **涉及文件**：新增/修改 `tests/e2e/test_v050_replay_lifecycle.py`、必要 fixtures；生产代码仅修复本 Step 发现的直接缺陷。
- **实现要求**：覆盖事件 watermark、算法版本、反馈事件是否按契约成为事实、相同输入重复重放、旧版本不可用、dry-run projection、导出追踪 id 关联；记录不能完全重建的历史状态及原因。
- **不在本步骤处理**：不做性能优化、分布式 replay worker 或批量所有租户任务。
- **测试**：`uv run pytest tests/e2e/test_v050_replay_lifecycle.py -q` 加对应 SQLite integration；检查当前数据库状态摘要无变化。
- **验收标准**：隔离矩阵全通过；非确定性/缺失输入会标记不可重放；错误不泄露其他 Subject 是否存在；无越界实现。
- **Git Commit**：`test(replay): verify isolated end to end replay`。
- **完成后的状态**：重放能力具备可复核的边界和失败解释。
- **下一步**：Step 3.1 — 定义领域无关评测 case 与数据集元数据。

### Phase 3：通用离线评测和指标

#### Step 3.1 — 定义领域无关评测 case 与数据集元数据

- **目标**：扩展 EvaluationDataset 为版本化、多任务、领域中立格式。
- **为什么现在做**：重放提供可重复输出；指标实现必须消费稳定案例结构。
- **前置条件**：Phase 2 完成；保留现有 v0.3/v0.4 datasets 可解析。
- **涉及文件**：修改 `evaluation/models.py`、`evaluation/__init__.py`；新增 `tests/unit/evaluation/test_v050_models.py` 和通用样例 JSON；删除无。
- **实现要求**：定义 dataset/domain/task/schema metadata 与严格 typed cases，支持 feature extraction、preference inference、evidence coverage、confidence label、context quality；禁止领域专属字段成为必填；旧数据集向后兼容；样例不含个人正文和真实身份。
- **不在本步骤处理**：不实现指标公式、外部 Provider 调用或 CLI。
- **测试**：`uv run pytest tests/unit/evaluation/test_v050_models.py tests/evaluation -q`；旧数据解析、新类型解析、无领域字段 fixture、非法标签/引用/版本和额外字段拒绝。
- **验收标准**：既有 dataset/report tests 通过；新 schema 可表达目标任务；新增通用数据例不含 Bilibili/adapter 名称；schema 校验严格。
- **Git Commit**：`feat(evaluation): add domain neutral dataset cases`。
- **完成后的状态**：通用评估输入可以携带不同任务的标注与版本元数据。
- **下一步**：Step 3.2 — 实现 Feature 提取、偏好准确率和证据覆盖率指标。

#### Step 3.2 — 实现 Feature 提取、偏好准确率和证据覆盖率指标

- **目标**：为 feature key、偏好坐标/值和证据引用实现可复算指标。
- **为什么现在做**：通用 case schema 已固定；这些是本计划最直接的推断有效性指标。
- **前置条件**：Step 3.1 完成。
- **涉及文件**：修改 `evaluation/metrics.py`、`evaluation/__init__.py`；新增 `tests/unit/evaluation/test_v050_accuracy_metrics.py`。
- **实现要求**：分别提供 precision/recall/F1 或计划明确的一组准确率定义；偏好需匹配坐标和值/极性，不能仅匹配数量；证据覆盖率分母为应有证据引用项，明确重复引用去重规则；report 标注公式、样本数和 target。空分母返回 unavailable/错误语义，不返回虚假通过。
- **不在本步骤处理**：不度量线上接受率，不引入行业通用 target，不改 v0.4 指标定义。
- **测试**：`uv run pytest tests/unit/evaluation/test_v050_accuracy_metrics.py -q`；完全匹配、漏检、多报、重复、空数据、部分证据、不同坐标同值。
- **验收标准**：指标 numerator/denominator 可手算；定义和代码一致；旧指标结果不变；测试通过。
- **Git Commit**：`feat(evaluation): measure inference and evidence accuracy`。
- **完成后的状态**：离线评估可分别显示抽取、偏好和证据质量，而不把它们混成单分。
- **下一步**：Step 3.3 — 实现置信度校准指标及分桶报告。

#### Step 3.3 — 实现置信度校准指标及分桶报告

- **目标**：量化模型/算法置信度与标注正确率的一致程度。
- **为什么现在做**：只有正确/错误指标不足以判断置信度是否可信；低置信度策略将使用此评测证据。
- **前置条件**：Step 3.1 完成。
- **涉及文件**：修改 `evaluation/models.py`、`metrics.py`、`runner.py`、`report.py`；新增 `tests/unit/evaluation/test_v050_calibration.py`。
- **实现要求**：对概率型 confidence [0,1] 与二元/适配标签进行固定边界 bins；报告每 bin count、mean confidence、empirical accuracy 和校准误差；如支持 Brier score，定义标签编码和聚合方式；提供空集和单类集语义。不得把校准分数直接当作策略阈值。
- **不在本步骤处理**：不自动拟合/修改置信度，不按本地 dataset 自动改变生产阈值。
- **测试**：`uv run pytest tests/unit/evaluation/test_v050_calibration.py -q`；边界 0/1、bin boundary、空/单样本、完美/过度自信案例和确定性 report。
- **验收标准**：分桶互斥且并集覆盖全部合法样本；样本计数相加正确；定义与数值可手算；现有 calibration 行为兼容。
- **Git Commit**：`feat(evaluation): report confidence calibration`。
- **完成后的状态**：置信度质量可观察，但不会自动获得绕过规则的权限。
- **下一步**：Step 3.4 — 实现 Context 相关性、约束、冲突和 token 效率指标。

#### Step 3.4 — 实现 Context 相关性、约束、冲突和 token 效率指标

- **目标**：独立评估 Context 是否相关、是否遵守硬约束、是否显露预期冲突、预算使用是否有效。
- **为什么现在做**：通用指标基础完成；Context 自身质量和 token 效率须与推断准确率分开报告。
- **前置条件**：Step 3.1 完成。
- **涉及文件**：修改 `evaluation/models.py`、`metrics.py`、`__init__.py`；新增 `tests/unit/evaluation/test_v050_context_metrics.py`。
- **实现要求**：定义 relevance 的 graded label 与 NDCG/precision 之一；constraint compliance 用必需/禁止约束；conflict exposure 用预期冲突集合；token efficiency 定义有用相关条目或满足约束数除以估算 token，并明确 tokenizer name/version 是估算而非真实成本。指标分开输出，不能合成万能分数。
- **不在本步骤处理**：不改变 Context 排序，不把 estimator 值称为模型真实 token 消耗，不设线上效果结论。
- **测试**：`uv run pytest tests/unit/evaluation/test_v050_context_metrics.py -q`；完美/错误排序、遗漏/违反约束、隐藏冲突、零预算/空样本、estimate 版本变化。
- **验收标准**：每项公式、方向、分母和空样本行为文档化；约束违规与排序分不会互相抵消；测试通过。
- **Git Commit**：`feat(evaluation): measure context quality and token efficiency`。
- **完成后的状态**：Context 的四类质量可独立观察和比较。
- **下一步**：Step 3.5 — 接入离线回放评测运行器、报告与 CLI。

#### Step 3.5 — 接入离线回放评测运行器、报告与 CLI

- **目标**：从版本化数据集运行离线评测并输出带来源信息的 machine-readable 与 Markdown 报告。
- **为什么现在做**：case 与指标已完成；runner 必须统一绑定数据集和运行版本。
- **前置条件**：Step 3.2、3.3、3.4 完成。
- **涉及文件**：修改 `evaluation/runner.py`、`report.py`、`cli.py`；新增 evaluation datasets、tests；删除无。
- **实现要求**：支持传入已保存的 ReplayReport/预测数据离线执行，不隐式调用网络；报告包括 dataset/version/hash、算法、Context policy、estimator、样本数、指标与 skip 原因；数据集加载路径可配置且严格校验。
- **不在本步骤处理**：不运行 Provider 对比、不读取线上数据库、不把一个离线报告称为线上表现。
- **测试**：`uv run pytest tests/evaluation/test_v050_offline_runner.py -q`；CLI 正常、坏 dataset、空 task、可重复 JSON/Markdown、版本元信息齐全；既有 evaluation tests 回归。
- **验收标准**：无网络离线可运行；输出稳定；旧 CLI 参数兼容；每个 metric sample_count 与真实样本一致；敏感正文不进报告。
- **Git Commit**：`feat(evaluation): run offline replay evaluations`。
- **完成后的状态**：可针对固定 replay 输出复算并比较版本化离线质量。
- **下一步**：Step 4.1 — 定义 Provider 对比输入、运行记录与公平比较规则。

### Phase 4：Provider 对比与线上反馈评测

#### Step 4.1 — 定义 Provider 对比输入、运行记录与公平比较规则

- **目标**：定义 provider-neutral 的输入案例、结果摘要和对比运行 metadata。
- **为什么现在做**：离线 runner 已能评估单一预测；需要可比的同一输入多候选输出契约。
- **前置条件**：Phase 3 完成。
- **涉及文件**：修改 `evaluation/models.py`；新增 `tests/unit/evaluation/test_v050_provider_comparison_models.py`。
- **实现要求**：记录 dataset case id、输入契约版本、provider name/version、运行时间、结构化预测摘要、错误/skip、成本可选字段及其单位；确保各 Provider 共享同一 case、标注和 metric；敏感 prompt 不入报告。Provider name 仅描述符，不绑定实现类。
- **不在本步骤处理**：不发请求、不装 SDK、不指定厂商价格或排行榜。
- **测试**：`uv run pytest tests/unit/evaluation/test_v050_provider_comparison_models.py -q`；多个 Provider 同 case、失败/跳过、成本单位、schema 校验和敏感字段拒绝。
- **验收标准**：不同 Provider 结果可在同一指标定义下比较；输入集合可验证相同；无供应商依赖。
- **Git Commit**：`feat(evaluation): define provider comparison records`。
- **完成后的状态**：Provider 比较拥有公平、可序列化的记录格式。
- **下一步**：Step 4.2 — 实现不绑定厂商的 Provider 对比评测执行器。

#### Step 4.2 — 实现不绑定厂商的 Provider 对比评测执行器

- **目标**：接受调用方适配器返回的结构化结果并生成同数据集、多 Provider 对比报告。
- **为什么现在做**：运行记录已定型；执行器只需协调调用方注入的 adapter。
- **前置条件**：Step 4.1 完成。
- **涉及文件**：修改 `evaluation/runner.py`、`report.py`、`__init__.py`；新增 `tests/evaluation/test_v050_provider_comparison.py`。
- **实现要求**：定义轻量 Protocol/回调或纯输入 API，不强制网络/SDK；保证 case 对齐、相同 metric 配置、失败独立记录、不丢弃失败 Provider；禁止输入/输出原文进入报告；排序 tie-break 稳定。
- **不在本步骤处理**：不实现并发网络调度、重试 Provider、密钥管理、自动选择赢家或生产流量切换。
- **测试**：`uv run pytest tests/evaluation/test_v050_provider_comparison.py -q`；两 provider 同分/不同分、部分失败、输入集不匹配、重复结果、离线运行。
- **验收标准**：可从固定 adapter fixture 生成报告；错误和缺失样本显式呈现；无外部网络依赖；Provider 结果不可改变 Core profile。
- **Git Commit**：`feat(evaluation): compare provider outputs offline`。
- **完成后的状态**：可比较由调用方提供的 Provider 结构化输出，不依赖特定厂商。
- **下一步**：Step 4.3 — 定义线上反馈评测窗口和聚合指标。

#### Step 4.3 — 定义线上反馈评测窗口和聚合指标

- **目标**：基于反馈 Event 定义按时间窗口、trace/决策类型分组的线上指标。
- **为什么现在做**：Feedback 和 trace Event 已有持久化契约；现定义线上观察口径，避免误用离线标签。
- **前置条件**：Step 1.2、Step 1.4、Step 3.1 完成。
- **涉及文件**：新增/修改 `evaluation/models.py`、`evaluation/metrics.py`、`tests/unit/evaluation/test_v050_online_metrics.py`。
- **实现要求**：定义曝光分母及其来源、accept/reject/skip/modify/correct 的独立 rate、反馈延迟、有效样本量和窗口边界；区分“未反馈”与“拒绝”；支持 opt-in/consent 或调用方过滤策略字段；仅聚合 subject 内数据或授权的显式 tenant report，不跨 tenant 默认聚合。提示选择偏差与曝光偏差。
- **不在本步骤处理**：不把接受率等同真实相关性，不自动改模型，不做跨 tenant 基准。
- **测试**：`uv run pytest tests/unit/evaluation/test_v050_online_metrics.py -q`；无反馈、重复 idempotent Event、窗口边界、拒绝/跳过区分、曝光分母、隐私过滤。
- **验收标准**：在线指标定义有分母和选择偏差说明；每类反馈独立；无反馈不会变成 negative label；跨租户聚合默认不可用。
- **Git Commit**：`feat(evaluation): define online feedback metrics`。
- **完成后的状态**：线上事件反馈有独立于离线标注的观察口径。
- **下一步**：Step 4.4 — 实现线上反馈指标查询与租户隔离。

#### Step 4.4 — 实现线上反馈指标查询与租户隔离

- **目标**：从 Event 流中按授权 scope/time window 计算线上反馈报告。
- **为什么现在做**：指标语义固定，查询实现可以避免原始 Event 导出给分析调用者。
- **前置条件**：Step 4.3 完成；Step 1.4 查询功能完成。
- **涉及文件**：新增 `application/online_evaluation_service.py` 与 tests；必要时扩展 EventFilter/Repository；删除无。
- **实现要求**：分页读取同 scope Event，schema-version 校验，忽略或计入未知版本的规则显式化；在内存中只保留算指标所需字段；输出计数/比率/版本和时间窗，不回传 Event properties；时间窗结束为 exclusive。
- **不在本步骤处理**：不做后台定时任务、dashboard、原始事件全文搜索或跨 tenant 聚合。
- **测试**：`uv run pytest tests/unit/application/test_online_evaluation_service.py tests/integration/sqlite/test_online_evaluation.py -q`；租户隔离、分页、窗口边界、坏/旧 schema、删除后的结果、空窗口。
- **验收标准**：结果等于 fixture 手算；不得读取其他 Subject；未知字段和损坏 Event 不导致静默偏差；原文不出现在响应/日志。
- **Git Commit**：`feat(evaluation): aggregate scoped online feedback`。
- **完成后的状态**：授权调用方可以按窗口评估线上反馈分布和决策结果。
- **下一步**：Step 5.1 — 定义低置信度处置策略及决策结果。

### Phase 5：低置信度策略及公共入口

#### Step 5.1 — 定义低置信度处置策略及决策结果

- **目标**：为结果提供可解释处置建议 DTO 和确定性纯策略。
- **为什么现在做**：离线校准指标和在线信号已存在；策略需建立在可观察输入上，但不得让 confidence 绕过证据规则。
- **前置条件**：Step 3.3 完成；Step 0.2 冻结低置信度字段。
- **涉及文件**：新增 `domain/confidence_policy.py`、`application/confidence_policy.py`、unit tests；修改 exports；删除无。
- **实现要求**：支持显式策略阈值/校准 profile，输出 `accept | skip | degrade | request_confirmation | retry_stronger_provider` 建议、原因码、依赖指标和需要调用方执行的动作；优先检查 evidence/scope/explicit conflict gates，confidence 不能覆写这些 gate；缺少校准资料时使用配置明确的 conservative fallback。
- **不在本步骤处理**：不提供通用默认阈值，不自动调用人工流程/Provider，不修改推断结果。
- **测试**：`uv run pytest tests/unit/domain/test_confidence_policy.py tests/unit/application/test_confidence_policy.py -q`；低/高 confidence、缺证据、显式冲突、无 calibration、策略边界和未知策略版本。
- **验收标准**：同输入同策略给出确定结果；硬规则优先；建议与执行区分；阈值由调用方/领域策略提供。
- **Git Commit**：`feat(policy): add confidence handling recommendations`。
- **完成后的状态**：Core 能解释低置信度结果适合跳过、降级、确认或请求更强 Provider。
- **下一步**：Step 5.2 — 将置信度门控接入 Context/推断交接边界。

#### Step 5.2 — 将置信度门控接入 Context/推断交接边界

- **目标**：在可选的交接 DTO 中携带处置建议，保持现有 Context 默认行为兼容。
- **为什么现在做**：纯策略已验证；集成必须明确由 caller 选择是否应用，不能改变 v0.4 Bundle 的既有解释。
- **前置条件**：Step 5.1 完成。
- **涉及文件**：修改 `application/context_service.py` 或 context composer、domain context DTO；新增 application tests；删除无。
- **实现要求**：策略可选注入；不配置时行为与 v0.4 完全相同；配置时结果只附带结构化建议/原因码；不得因 confidence 单独删除 mandatory constraints、Evidence 或 conflicts；Provider retry 仅为建议。
- **不在本步骤处理**：不改默认排序/截断，不执行 Provider 调用，不在 Event 中自动写低置信度建议。
- **测试**：`uv run pytest tests/unit/application/test_context_service_v050_confidence.py tests/contract/test_v040_context_contract.py -q`；默认兼容、逐类建议、mandatory 保留、explicit precedence 和冲突暴露。
- **验收标准**：v0.4 公共字段语义兼容；confidence 无法绕过权限/Evidence；未启用策略时 golden 输出一致。
- **Git Commit**：`feat(context): expose optional confidence guidance`。
- **完成后的状态**：调用方可把置信度处置建议纳入决策，Core 仍不替它执行。
- **下一步**：Step 5.3 — 暴露反馈与追踪的 Python/Embedded API。

#### Step 5.3 — 暴露反馈与追踪的 Python/Embedded API

- **目标**：提供稳定的 Python public API 和 Embedded client 方法用于写 feedback、trace 及读取报告。
- **为什么现在做**：领域、持久化和隔离能力已实现；公共入口应复用 application 服务。
- **前置条件**：Phase 1 完成；需要的 online evaluation service 完成。
- **涉及文件**：修改 `public.py`、`sdk/async_client.py`、`sdk/client.py`、`__init__.py`、API dependency wiring；新增 public/SDK contract tests；删除无。
- **实现要求**：增加显式 `record_feedback`、`record_context_trace`、`record_provider_trace` 和授权报告方法；类型和错误映射明确；同步 SDK 只包装 async engine；不暴露 Repository/ORM；添加 public exports freeze。
- **不在本步骤处理**：不加 HTTP route，不修改旧方法语义，不在 SDK 自动埋点收集调用方正文。
- **测试**：`uv run pytest tests/contract/test_v050_public_api.py tests/contract/test_v050_embedded_sdk.py -q`；正常/重复/错误/scope isolation/serialization；旧 public API freeze 回归。
- **验收标准**：导出符号、参数和响应契约固定；Embedded async/sync 语义一致；无正文自动采集；契约测试通过。
- **Git Commit**：`feat(sdk): expose feedback and trace methods`。
- **完成后的状态**：Embedded 用户可显式使用反馈和追踪闭环。
- **下一步**：Step 5.4 — 暴露 HTTP/Remote SDK 反馈和评估边界。

#### Step 5.4 — 暴露 HTTP/Remote SDK 反馈和评估边界

- **目标**：以兼容新增路由和 Remote SDK 方法暴露反馈写入、trace 和授权指标查询。
- **为什么现在做**：应用服务和 Embedded 契约稳定，HTTP schema 可据此冻结。
- **前置条件**：Step 5.3 完成。
- **涉及文件**：修改 `api/models.py`、dependencies、`api/routers/feedback.py`（新增）、`api/app.py`、`sdk/remote_client.py`；新增 API/SDK contract tests、OpenAPI snapshot；删除无。
- **实现要求**：认证主体作为 scope 唯一来源；输入拒绝未知字段；错误码与现有映射一致；Remote SDK 序列化与 Embedded domain DTO 等价；评估 endpoint 需分页/窗口上限及授权，不返回原始 properties；更新 public API version/snapshot 是否升版本遵循仓库兼容性策略，不擅自改包版本。
- **不在本步骤处理**：不开放无认证追踪、不新增 admin 跨租户分析、不更改公开版本号/CHANGELOG。
- **测试**：`uv run pytest tests/contract/api/test_v050_feedback_api.py tests/contract/test_v050_remote_sdk.py tests/contract/test_openapi_compatibility.py -q`；401/403/404/422、scope、响应兼容、SDK 编码解码和 OpenAPI 差异。
- **验收标准**：认证主体和请求不能混淆 scope；Remote/Embedded 字段一致；OpenAPI snapshot 与实现一致；旧端点兼容。
- **Git Commit**：`feat(api): expose feedback and trace endpoints`。
- **完成后的状态**：Server/Remote 用户拥有与 Embedded 一致的反馈和追踪入口。
- **下一步**：Step 5.5 — 验证完整反馈闭环、隐私和跨租户隔离。

#### Step 5.5 — 验证完整反馈闭环、隐私和跨租户隔离

- **目标**：证明一次事实、画像、Context、调用 trace、用户 feedback、再次重放/评估完整闭环符合边界。
- **为什么现在做**：核心服务与所有公共入口可用；发布前需端到端确认而非模块孤立通过。
- **前置条件**：Step 2.4、Step 4.4、Step 5.2、Step 5.4 完成。
- **涉及文件**：新增 `tests/e2e/test_v050_feedback_loop.py`、必要 fixtures；若暴露缺陷只修改闭环相关模块；删除无。
- **实现要求**：建立两个租户/Subject 的固定时间线；验证 explicit correction 经 Step 1.6 生成 Event-backed Evidence 和显式 Memory 后影响后续重建；上下文/Provider traces 可追溯；export 含记录、purge 删除数据；回放/指标只看授权 scope；日志和报告不包含正文；Provider 错误/skip 可解释。
- **不在本步骤处理**：不跑真实付费 Provider、不引入真实用户数据、不训练推荐模型。
- **测试**：`uv run pytest tests/e2e/test_v050_feedback_loop.py tests/integration/sqlite/test_v050_privacy_matrix.py -q`；按 AGENTS 对 SQLite 测试提升权限复核；运行全相关 contract/evaluation regressions。
- **验收标准**：完整数据流各事件和引用一致；两个 scope 互不可见；purge 后无反馈/trace 可读；无正文进入 metrics/logs；migration 未变化；所有测试通过。
- **Git Commit**：`test(e2e): verify v0.5 feedback loop and privacy`。
- **完成后的状态**：v0.5 反馈到画像修正闭环具有端到端验证证据。
- **下一步**：Step 6.1 — 完成反馈、追踪、重放和评测文档。

### Phase 6：文档与发布门禁

#### Step 6.1 — 完成反馈、追踪、重放和评测文档

- **目标**：使用者可理解如何显式上报反馈/trace、如何解释报告和重放边界。
- **为什么现在做**：公共契约和实现已稳定；文档应描述真实字段与已通过行为。
- **前置条件**：Phase 1–5 完成。
- **涉及文件**：新增 `docs/feedback-contract-v0.5.md`、`docs/replay-and-observability-v0.5.md`、`docs/evaluation-v0.5.md`（若 Step 0.2 已建文档则同步）；修改 README/user guide/API/SDK/privacy 文档的链接和示例；删除无。
- **实现要求**：提供脱敏 JSON 示例、事件字段说明、显式写入示例、feedback 不等同标签规则、重放版本限制、离线/provider/线上评测区别、指标公式/局限、低置信度建议用法、export/purge 说明；只写已实现内容。
- **不在本步骤处理**：不宣称推荐效果提升、不承诺 provider 中立以外的指标可比性、不更新 package version/changelog。
- **测试**：文档 JSON 代码块解析、链接检查、示例 API 调用的轻量文档测试（如仓库已有机制）；`git diff --check`。
- **验收标准**：示例 schema 与 API 测试一致；文档区分三类评估；明确禁止原文存储；所有相对链接有效。
- **Git Commit**：`docs(v0.5): document feedback and evaluation loop`。
- **完成后的状态**：使用者可按契约接入闭环且理解指标适用范围。
- **下一步**：Step 6.2 — 完成 v0.5.0 全量验证与发布准备。

#### Step 6.2 — 完成 v0.5.0 全量验证与发布准备

- **目标**：完成全仓发布门禁并确认计划实现与 progress 一致。
- **为什么现在做**：代码、测试与文档全部完成；最后检查迁移、公开契约、打包和安全范围。
- **前置条件**：Step 6.1 完成，其他所有 Step 为 [x]。
- **涉及文件**：只允许必要的 release smoke、版本元数据、CHANGELOG/兼容资料、计划勾选和 progress 记录；如发布版本升级范围超出已授权计划，先完成可验证准备并在报告中列出，不擅自 tag/push。
- **实现要求**：运行完整 lint/format/type/tests/build/release smoke；核对 SQLite/Postgres schema/migration 策略、OpenAPI/public API freeze、包内数据集、依赖、敏感文件、完整本地测试树前提和 skip 原因；记录真实通过/失败/skip/timeout。计划 Step 全部 commit 且工作区无本任务未提交代码。不得用默认 sandbox timeout 报通过。
- **不在本步骤处理**：不创建 tag、不 push、不发布包、不破坏 Git 历史。
- **测试**：按 `work_docs/command.md` 和 AGENTS.md 执行 `uv run ruff format --check src tests`、`uv run ruff check src tests`、`uv run pyright`、提升权限全量 `pytest -q`、`uv build`、`uv run python scripts/release_smoke.py`；报告 skip 原因。
- **验收标准**：
  - [ ] 28/28 Step 均已完成且各有独立可解析 commit。
  - [ ] 全量 tests 无失败/timeout；条件 skip 有具体原因。
  - [ ] lint、format、Pyright、build、release smoke 均通过。
  - [ ] migration 与计划的 Event-only 存储决策一致；无意外依赖。
  - [ ] OpenAPI、public API、文档和 progress 与代码一致。
  - [ ] 本地完整测试树前提明确；`git status`/`git diff` 无本任务遗留。
- **Git Commit**：门禁记录 commit 使用 `chore(release): verify v0.5 feedback readiness`；不包含未经用户决定的 tag/push。
- **完成后的状态**：v0.5.0 计划范围完成并达到可供用户决定发布动作的状态。
- **下一步**：等待用户决定版本号/CHANGELOG/tag/push/发布；不得自动执行。
