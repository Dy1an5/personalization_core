## MNT-0001 — 连续执行与进度记录规则

日期：2026-09-22
类型：Documentation

### 需求

用户要求在已授权连续执行版本计划时，完成一个 Step 后直接执行下一 Step，不再逐步等待；
同时要求每个 Step 的进度记录说明实际操作、涉及目录或文件及其作用。

### 修改前

`AGENTS.md` 只要求 Step 完成后更新进度，没有规定文件/目录与作用的最小记录内容，也没有
连续执行授权规则。

### 修改

- 增加连续执行授权规则及允许停止的边界。
- 增加每个 Step 的 progress 记录最小字段要求。
- 同步根目录当前实施状态为 1/14，下一步 Step 0.2。

### 涉及文件

- `AGENTS.md`：增加全仓库协作与进度记录规则。
- `work_docs/MAINTENANCE.md`：记录本次计划外文档调整。

### 验证

- `git diff --check`
- 人工核对规则与用户要求一致，且未修改产品运行行为。

结果：通过。

### Commit

`docs(repo): require continuous step progress records`

### 备注

无。

## MNT-0002 — 记录 SQLite/HTTP E2E 的沙盒复核流程

日期：2026-09-22
类型：Documentation

### 需求

记录默认沙盒权限可能导致 SQLite 异步 worker 和 HTTP E2E 初始化无输出超时的已知现象，
避免后续 Agent 将环境阻塞误判为代码测试失败或误报全部测试通过。

### 修改前

仓库规则没有说明以下测试在默认沙盒下可能卡住，也没有规定必须使用提升权限环境复核：

- `tests/contract/api/test_api.py` 的 SQLite-backed API 测试；
- `tests/integration/http/test_http_e2e.py::test_http_full_lifecycle_and_scope_isolation`；
- `tests/e2e/test_embedded_sdk.py::test_sqlite_complete_flow_and_persistence`。

### 修改

- 在 `AGENTS.md` 增加沙盒测试诊断、提升权限复核命令和结果记录要求。
- 明确外部 Provider/PostgreSQL 的条件跳过与沙盒超时的区别。

### 涉及文件

- `AGENTS.md`：新增测试执行与沙盒权限规则，指导 SQLite/HTTP E2E 的复核方式。
- `work_docs/MAINTENANCE.md`：记录本次计划外协作文档修改。

### 验证

- `git diff --check`
- 提升权限环境：`uv run pytest -q`（909 passed, 13 skipped）
- 提升权限环境：`uv build`（wheel/source distribution 构建通过）
- 提升权限环境：`uv run python scripts/release_smoke.py`（通过）

结果：通过。

### Commit

`docs(repo): document sandbox test verification`（`abbde20`）

### 备注

无。

## MNT-0003 — 建立 v0.3.0 推断流程开发计划

日期：2026-09-22
类型：Documentation

### 需求

v0.2.0 开发完成后，用户要求基于“Core 内部事实到偏好的推断流程”建立可直接交给
Coding Agent 逐 Step 执行的 v0.3.0 `DEVELOPMENT_PLAN`。

### 修改前

仓库当前版本仍指向 v0.2.0，后续方向文档只有宏观范围，没有 v0.3.0 的文件级实现顺序、
测试、验收、Commit 边界和独立进度文件。

### 修改

- 建立 v0.3.0 的 8 个 Phase、23 个 Step，覆盖信号分离、有效期、候选治理、版本化推断、
  Feature 重建、Memory/Profile、Durable Jobs、API/SDK、E2E、评测、文档和发布门禁。
- 建立 v0.3.0 初始 progress，明确尚未开始 Step 0.1。
- 将 `AGENTS.md` 的当前版本、状态和文档入口切换到 v0.3.0。

### 涉及文件

- `work_docs/plan/DEVELOPMENT_PLAN_v0.3.0.md`：v0.3.0 AI 可执行开发计划。
- `work_docs/progress/progress_v0.3.0.md`：v0.3.0 状态与后续执行记录入口。
- `AGENTS.md`：切换当前版本和计划/进度指针。
- `work_docs/MAINTENANCE.md`：记录本次计划外文档调整。

### 验证

- `git diff --check`
- 结构脚本检查 23 个详细 Step 与总览/进度数量一致。
- 人工核对每个 Step 均包含目标、原因、前置条件、文件、实现要求、排除项、测试、验收、
  Commit、完成状态和下一步。

结果：通过；23 个详细 Step、计划总览和 progress 状态数量一致，每个 Step 的 11 个必需
小节均完整，`git diff --check` 通过。

### Commit

`docs(plan): define v0.3 inference roadmap`（`cd38215`）

### 备注

`work_docs/` 按仓库规则被 Git 忽略，但仍作为本地开发事实来源维护；本次未开始任何实现 Step。

## MNT-0004 — 建立 v0.4.0 ContextBundle 开发计划

日期：2026-09-22
类型：Documentation

### 需求

v0.3.0 已完成后，用户将下一版本目标确定为 ContextBundle 的稳定结构化输出：明确约束、明确偏好、
推断偏好、近期/长期兴趣、冲突、证据、有效期、算法版本、任务过滤、token budget、确定性截断、来源
说明、重放元数据和 LLM/Reranking 交接边界。

### 修改

- 建立 v0.4.0 的 7 个 Phase、21 个 Step，覆盖 Context 基线、Domain DTO、预算/排序/截断、Service
  集成、Python/HTTP/SDK 公共入口、E2E/隐私/评测、文档和发布门禁。
- 明确 Core 不绑定 LLM/tokenizer；token budget 使用可注入且版本化的确定性 estimator。
- 明确 Context/Candidate 为临时结构化交接，不持久化候选正文，不把自然语言输出回写为事实。
- 建立 v0.4.0 初始 progress，并将 AGENTS.md 的当前版本、计划和进度入口切换到 v0.4.0。

### 涉及文件

- work_docs/plan/DEVELOPMENT_PLAN_v0.4.0.md：v0.4.0 AI 可执行开发计划。
- work_docs/progress/progress_v0.4.0.md：v0.4.0 状态和后续执行记录入口。
- AGENTS.md：切换当前版本和计划/进度指针；保留 v0.3.0 完成基线。
- work_docs/MAINTENANCE.md：记录本次计划外协作文档调整。

### 验证

- git diff --check
- 计划/进度 Step 数量一致性检查。
- 人工核对每个 Step 均包含目标、为什么现在做、前置条件、涉及文件、实现要求、不在本步骤处理、
  测试、验收标准、Git Commit、完成后的状态和下一步。

结果：通过；计划 21 个详细 Step、路线总览和 progress 状态数量一致，每个 Step 的 11 个必需小节均完整，
git diff --check 通过；运行时代码、数据库 migration 和依赖未修改。

### Commit

docs(plan): define v0.4 context roadmap（58bf683）

### 备注

work_docs/ 按仓库规则被 Git 忽略，但仍作为本地开发事实来源维护；本次只建立计划，没有开始 v0.4.0
运行时代码 Step。

## MNT-0005 — 同步 AGENTS.md 的 v0.4.0 实施状态

日期：2026-09-22
类型：Documentation

### 需求

v0.4.0 Phase 0（Step 0.1、0.2）已完成并提交，`AGENTS.md` 仍写着“v0.4.0 计划已建立，尚未开始
实现”，会让后续会话误判当前状态。

### 修改前

`AGENTS.md` 根状态表记录：发布阶段为“尚未开始实现”，总体实施状态为“v0.4.0 尚未开始”。

### 修改

发布阶段改为“v0.4.0 ContextBundle 实施中，Phase 0 已完成”，总体实施状态改为
“v0.4.0 已规划 21 个 Step，已完成 2/21”。当前版本、计划与进度指针保持 v0.4.0 不变。

### 涉及文件

- `AGENTS.md`：同步根目录版本与实施状态摘要。
- `work_docs/MAINTENANCE.md`：记录本次计划外文档调整。

### 验证

- `git diff --check`
- 与 `work_docs/progress/progress_v0.4.0.md` 的状态表和 Step 状态逐项核对一致。

结果：通过；仅文档状态同步，未修改运行时代码、测试、migration 或依赖。

### Commit

`docs(repo): sync v0.4 phase 0 status`

### 备注

实施期间 `AGENTS.md` 的状态摘要以 `work_docs/progress/progress_v0.4.0.md` 为准，
Step 6.2 发布门禁再统一复核。

## MNT-0006 — 修复仓库中预先存在的 Ruff 格式漂移

日期：2026-09-22
类型：Style

### 需求

v0.4 Step 2.1 验证需要 `uv run ruff format --check .` 全仓通过；`tests/contract/test_openapi_compatibility.py`
和 `tests/unit/domain/test_context_metadata.py` 在 HEAD 状态下就已不满足当前 Ruff 格式化规则，
导致格式门禁失败。

### 修改前

两个测试文件存在长断言未换行 / 括号换行方式不符合 `ruff format` 的问题（在 v0.4 之前的提交中
就已存在，与 v0.4 Context 实现无关）。

### 修改

- 仅按 `uv run ruff format` 的输出重排这两处断言，不改变任何断言内容或测试语义。
- 后续 Step 只对本期触碰的文件运行格式化，避免再次引入跨范围变更。

### 涉及文件

- `tests/contract/test_openapi_compatibility.py`：长断言按格式化器要求换行。
- `tests/unit/domain/test_context_metadata.py`：等价断言重写为格式化器期望的形式。

### 验证

- `uv run ruff format --check .` → 全部文件 already formatted。
- `uv run ruff check .` → All checks passed。
- `uv run pytest tests/unit tests/contract -q` → 1097 passed。
- `git diff` 仅含格式化差异，无语义改动。

结果：通过。

### Commit

`style(tests): resolve pre-existing ruff format drift`

### 备注

Step 6.2 发布门禁仍需全量复核格式化、Lint、Pyright 和测试。

## MNT-0007 — 撤销误提交的 __pycache__ 构建产物

日期：2026-09-23
类型：Chore

### 需求

Step 3.3 的 Commit `1e81de7` 使用了目录形式的 `git add -f src/personalization_core`，
把 198 个 `__pycache__/*.pyc` 构建产物一并纳入版本控制；`.gitignore` 明确忽略
`__pycache__/`，且这些文件在本仓库任何历史提交中都不曾被跟踪。

### 修改前

`1e81de7` 起，198 个 `.pyc` 被 Git 跟踪，后续运行测试即产生大量无关 diff。

### 修改

对这些路径执行 `git rm --cached`（仅解除索引，不删除工作区文件），使其回到
“本地生成物 + 被 .gitignore 忽略”的状态；`docs/openapi-0.4.0.json` 等真实产物不受影响。
后续 Step 一律使用显式文件路径执行 `git add -f`。

### 涉及文件

- `src/personalization_core/**/__pycache__/*.pyc`：解除跟踪，共 198 个。

### 验证

- `git ls-files | grep -c "pyc$"` → 0。
- `git ls-tree -r 58bf683 --name-only | grep -c "pyc$"` → 0，确认未误删历史跟踪文件。
- `git status --short` 无 `__pycache__` 残留条目。
- `uv run pytest -q` → 1252 passed, 15 skipped。

结果：通过。

### Commit

`chore(repo): stop tracking accidentally added bytecode`

### 备注

无。

---

## MNT-0008 — 修复测试树从未被 Lint 覆盖的问题及由此暴露的遗留漂移

日期：2026-09-23
类型：Chore / Test

### 需求

Step 5.1 之后确认发布门禁（Step 6.2）要求的 `ruff` 与 `pyright` 结果真实可信时，发现
`.gitignore` 含 `/tests/`，而 Ruff 默认跳过被 Git 忽略的路径，因此
`ruff format --check .` 与 `ruff check .`（`command.md` 和 `Makefile` 里的写法）从未检查
过任何测试文件；同时 `pyright` 一直报 2 个 v0.3 遗留错误。这些都不属于 v0.4.0 计划的任何
Step，作为计划外维护处理。

### 修改前

- `Makefile` 的 `fix`/`check` 与 `work_docs/command.md` 的检查命令使用 `.`，测试树整体
  不在 Lint 覆盖范围内。
- `uv run ruff check src tests` 暴露 3 个已提交的 E501：
  `tests/contract/test_v040_context_baseline.py:603`、
  `tests/contract/test_v040_context_scope.py:275`、
  `tests/unit/domain/test_context_items.py:190`。
- `uv run pyright` 报 2 个错误：`tests/contract/repositories/suite.py:160` 和
  `tests/unit/application/test_profile_service.py:96` 直接以构造器创建 `FeatureState`，
  而 `confidence_factors`/`as_of`/`pipeline_name`/`pipeline_version` 由
  `FeatureState.populate_legacy_defaults` 这个 before-validator 在运行时补齐，类型签名上
  仍是必填。

### 修改

- `Makefile`、`work_docs/command.md`：Ruff 命令改为显式 `src tests`，并在 `command.md`
  注明原因；`git前` 段落补上 `uv run pyright`。
- `tests/contract/repositories/suite.py`、`tests/unit/application/test_profile_service.py`：
  两个 `FeatureState` fixture helper 改为 `FeatureState.model_validate({...})`，保持与
  原构造器完全一致的 python 模式校验路径（因此仍走 legacy 默认值补齐），不改变任何
  fixture 语义；不手写 `confidence_factors`，避免在测试里复制生产侧推导公式。
- 三处 E501：缩短两个测试函数名
  （`test_interests_rank_by_weighted_score_and_drop_expired`、
  `test_as_of_is_resolved_once_and_drives_all_cutoffs`）并重排一条注释换行。
- `AGENTS.md`：状态表从 “Phase 0 已完成 / 2/21” 同步为 “Phase 5 进行中 / 17/21”。

### 涉及文件

- `Makefile`、`work_docs/command.md`、`AGENTS.md`
- `tests/contract/repositories/suite.py`、
  `tests/unit/application/test_profile_service.py`、
  `tests/contract/test_v040_context_baseline.py`、
  `tests/contract/test_v040_context_scope.py`、
  `tests/unit/domain/test_context_items.py`

### 验证

- `env UV_NO_SYNC=1 make check` → Ruff format/check（src tests）通过、
  `uv run pyright` → 0 errors、`pytest -m unit` → 984 passed, 299 deselected。
- `env UV_NO_SYNC=1 uv run pytest -q` → 1268 passed, 15 skipped（skip 原因为未配置
  `POSTGRES_TEST_URL` 的外部 Postgres/Provider 用例，无 fail、无 timeout）。
- `uv run ruff format --check src tests` → 265 files already formatted。

结果：通过。

### Commit

`chore(tooling): lint the test tree that ruff silently skipped`

### 遗留问题

`tests/` 被 `.gitignore` 忽略，而历史提交只用 `git add -f` 逐个补交了部分测试文件：磁盘上
161 个测试 `.py` 中仅 76 个被 Git 跟踪，`tests/conftest.py`、`tests/fixtures/fakes.py`、
`tests/contract/repositories/suite.py`、`tests/unit/application/test_profile_service.py`
等支撑文件均未入库。因此本条对 `suite.py`、`test_profile_service.py` 的修改只存在于本地
工作区，不进入本次 Commit。

用户已决定（2026-09-23）：测试树按现状保持**不入库**，但每次修改仍必须真实运行全量测试；
不做批量 `git add -f`，不修改 `.gitignore`。相应前提见 MNT-0009。

### 备注

Step 6.2 发布门禁必须使用 `src tests` 形式的 Ruff 命令；若后续新增其他被 `.gitignore`
忽略的源码目录，同样需要显式传入路径。

---

## MNT-0009 — 把“测试树不入库”固化为显式约定

日期：2026-09-23
类型：Docs / Chore

### 需求

Step 6.2 报告了“161 个测试文件中只有 76 个被 Git 跟踪”，MNT-0008 也把它写成遗留问题。
用户确认：测试不进入 Git 仓库，但每次仍必须真实运行测试。该约定必须写进协作规则，
否则后续会话会反复把它当缺陷去补交文件或改 `.gitignore`。

### 修改前

`AGENTS.md` 只说明 `work_docs/` 默认被忽略，没有说明 `tests/` 的处境；门禁记录里出现
“干净检出可复现”与实际情况不一致的风险表述。

### 修改

- `AGENTS.md` 新增“测试树不入库的约定”一节：这是既定约定而非缺陷；测试与发布结论只在
  含完整测试树的本地工作区有效，记录时必须写明该前提；不批量补交测试、不改
  `.gitignore` 的测试条目；同时提醒 Ruff 需要 `src tests` 形式才覆盖测试树。
- `work_docs/MAINTENANCE.md` MNT-0008 的遗留问题改述为引用本条决定。
- `work_docs/progress/progress_v0.4.0.md` Step 6.2 的遗留问题 2 同步为该前提的说明，
  不再表述为待修复缺陷。

### 涉及文件

- `AGENTS.md`
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.4.0.md`（不入库的开发文档）

### 验证

- `uv run ruff check src tests` → 通过；`uv run ruff format --check src tests` → 通过。
- `env UV_NO_SYNC=1 uv run pytest -q` → 1285 passed, 15 skipped（仅文档改动，无回归）。
- `git status --short` 只包含 `AGENTS.md`；`git diff --check` 通过。

结果：通过。

### Commit

`docs(agents): record that the test tree stays untracked on purpose`

### 备注

无。

---

## MNT-0010 — 升级发布版本到 v0.4.0

日期：2026-09-23
类型：Release

### 需求

Step 6.2 把版本号升级作为待用户决定的事项报告；用户已确认“一起升到 0.4.0”。
本条记录该发布准备，仍不打 tag、不 push。

### 修改前

`pyproject.toml`、`api/app.py` 的 FastAPI `info.version`、`public.PUBLIC_API_VERSION`、
`uv.lock` 中的包版本与 `docs/openapi-0.4.0.json` 的 `info.version` 全部为 `0.3.0`，
`CHANGELOG.md` 无 v0.4.0 条目，`README.md` 与 `docs/api.md`、`docs/user-guide.md` 仍把
v0.3.0 描述为当前版本。

### 修改

- 版本站点统一升到 `0.4.0`：`pyproject.toml`、`src/personalization_core/api/app.py`、
  `src/personalization_core/public.py`（`PUBLIC_API_VERSION`）。
- 对应门禁常量同步：`tests/contract/test_public_api_freeze.py` 的
  `EXPECTED_PUBLIC_API_VERSION`、`tests/contract/test_openapi_compatibility.py` 的
  `info["version"]` 断言。
- 重新生成 `docs/openapi-0.4.0.json`，与提交版本逐行对比后差异只有
  `info.version: 0.3.0 → 0.4.0`，证明运行时 schema 无漂移。
- `uv lock` 刷新锁文件中的包版本，差异只有 1 行（依赖未变）。
- `CHANGELOG.md` 新增 `[0.4.0]` 条目（Added / Changed / Compatibility），其中 Changed
  严格对齐 `docs/context-contract-v0.4.md` §10 声明的 4 项行为变化加 HTTP naive `as_of`
  400；Compatibility 写明零迁移、零新依赖、纯附加。
- `README.md` 当前版本、`docs/api.md` 快照说明、`docs/user-guide.md` 快照链接、
  `docs/context-contract-v0.4.md` §10 中 OpenAPI 与 `public.py` 两行更新为已发布状态。
- 未改动 `InferencePipelineConfig.default()` 的 `version="0.3.0"` 及各测试里的 pipeline
  版本字面量：它是 `feature_state_key` 与已存派生数据的一部分，属于数据语义而非发布版本。

### 涉及文件

- `pyproject.toml`、`uv.lock`、`CHANGELOG.md`、`README.md`、`AGENTS.md`
- `src/personalization_core/api/app.py`、`src/personalization_core/public.py`
- `tests/contract/test_public_api_freeze.py`、`tests/contract/test_openapi_compatibility.py`
- `docs/api.md`、`docs/user-guide.md`、`docs/context-contract-v0.4.md`、
  `docs/openapi-0.4.0.json`

### 验证

- `uv run ruff check src tests` / `ruff format --check src tests` → 通过。
- `uv run pyright` → 0 errors。
- `env UV_NO_SYNC=1 uv run pytest -q`（提升权限）→ 1285 passed, 15 skipped，无 fail/timeout。
- `uv build` → `personalization_core-0.4.0-py3-none-any.whl` 与 sdist；
  `uv run python scripts/release_smoke.py` → 通过；`PUBLIC_API_VERSION` 运行时读数为 `0.4.0`。
- `git diff --check` 通过。

结果：通过。

### Commit

`chore(release): bump version to 0.4.0`

### 备注

tag 与 push 仍需用户明确指示；`docs/context-baseline-v0.4.md` 是 Step 0.1 的基线审计快照，
按“审计时现状”记录，不随发布改写。

---

## MNT-0011 — 修复 v0.4 Context 隔离、历史时点与预算契约

日期：2026-09-23
类型：Fix

### 需求

审查 qoder 分支时发现四处已完成 Step 的验收缺口：冲突可能返回 selector 不可见的
Memory 引用；历史 `as_of` 可能使用未来计算的 FeatureState/Profile；预算漏算 Bundle
固定字段；未知 `policy_version` 被静默接受。

### 修改前

- 冲突只要求任一 Memory 可见，原样返回全部 Memory ID 和证据引用。
- `FeatureState.as_of` 和 Profile `generated_at` 不参与历史时点选择。
- 策略只累计条目成本，空 Bundle 在预算为 1 时可报告 0 token、within_budget。
- 请求版本只进入 digest，实际策略始终使用 `context-policy-2.0`。

### 修改

- 冲突要求全部支持 Memory 可见；未来计算或包含未来证据的 FeatureState 不进入历史输出。
- 选择 `generated_at <= as_of` 的最新 Profile；保持现有 Repository 接口和迁移不变。
- Service 对最终可序列化 Bundle 复核估算，将固定结构纳入 mandatory 成本；必要时按
  策略顺序进一步省略普通条目，并重新计算截断原因和统计。
- 未知策略版本返回 `INVALID_ARGUMENT`；增加 Unit/HTTP 回归用例。
- 更新确定性评测基线的预算、摘要和值，并使低预算用例仍覆盖普通条目截断；同步契约文档。

### 涉及文件

- `src/personalization_core/application/context_policy.py`：冲突隔离、派生状态时点过滤与预算固定成本入口。
- `src/personalization_core/application/context_service.py`：版本拒绝、Profile 时点选择与完整 Bundle 预算复核。
- `tests/unit/application/test_context_scope_and_as_of.py`、`test_context_service_v040.py`：四类回归。
- `tests/contract/api/test_v040_context_api.py`：未知版本的 HTTP 错误语义。
- `tests/evaluation/test_v040_context_evaluation.py`、`src/personalization_core/evaluation/datasets/context_v040.json`：重建预算评测基线。
- `docs/context-contract-v0.4.md`：同步时点、冲突、预算及示例数值。
- `work_docs/progress/progress_v0.4.0.md`：记录本次维护与复核状态。

### 验证

- 修复前四个最小回归用例：4 failed；修复后相关用例通过。
- 默认沙盒 `timeout 120s uv run pytest -q`：SQLite 初始化处无输出，exit 124；按 AGENTS.md 提升权限复核。
- 提升权限 `timeout 300s uv run pytest -q`：1291 passed、15 skipped、0 failed、0 timeout；跳过原因同发布门禁（未配置 Postgres 14、外部 Provider opt-in 1）。测试结果只适用于含完整本地测试树的工作区。
- `ruff format --check src tests`：268 files already formatted；`ruff check src tests`：通过；`pyright`：0 errors。
- 预算 1 至 2100 的逐值复核：最终估算等于 `estimate_bundle`，且除 mandatory 超预算外均不超过请求预算。
- 提升权限 `uv build`：0.4.0 wheel/sdist 成功；`scripts/release_smoke.py`：通过；`git diff --check`：通过。

结果：通过。

### Commit

`fix(context): enforce context selection and budget contracts`（`22d4eae`）

### 备注

FeatureState 当前只保存最新聚合状态，不保存每个历史版本；历史 `as_of` 现在不会使用未来状态，
但过去已被覆盖的兴趣仍无法精确恢复。未改动 migration、依赖、版本号、tag 或远程仓库。
## MNT-0012 — 建立 v0.5.0 反馈、评估与可观测闭环计划

日期：2026-09-23
类型：Documentation

### 需求

用户确定开始 v0.5.0，目标为通过用户反馈修正画像，并建立推断有效性、Context 使用和 Provider 输出的可追溯评估闭环。经用户确认，Context/Provider 追踪写入追加式 Event。

### 修改前

v0.4.0 已完成 ContextBundle；仓库有 append-only Event、Feature/Profile/Context 构建、Subject export/purge 和 provider-independent evaluation，但没有 v0.5.0 执行计划与进度入口。

### 修改

- 建立 v0.5.0 逐 Step 计划和初始进度，冻结复用 Event properties 的追踪存储边界。
- 将 AGENTS.md 当前版本指针切至 v0.5.0。

### 涉及文件

- `work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md`：定义 v0.5.0 架构、范围和可验收实施路线。
- `work_docs/progress/progress_v0.5.0.md`：记录初始状态，Step 0.1 尚未开始。
- `AGENTS.md`：更新当前计划和进度入口。
- `work_docs/MAINTENANCE.md`：记录本次计划文档变更。

### 验证

- `git diff --check`
- `rg -c '^#### Step ' work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md` → 28；总览未完成项和 progress Step 数均为 28。
- 逐项检查目标、原因、前置条件、文件、实现、排除项、测试、验收、Commit、完成状态和下一步标题 → 每项各 28 处。
- 人工复核计划与 v0.4.0 Event、重建、评估、export/purge 基线及用户确认的 Event 追踪决策一致。

结果：通过；28 个详细 Step、总览和 progress 数量一致，每个 Step 的 11 个必需小节完整；仅开发计划文档和状态指针，未修改运行时代码、数据库、migration 或依赖。

### Commit

`docs(plan): define v0.5 feedback evaluation roadmap`（`20a043e4d4f641201fc97cf56740980412ca22ef`）

### 备注

v0.4.0 仍未创建 tag 或 push；本次未开始 v0.5.0 Step 0.1。

## MNT-0013 — 修复 v0.5 重放、纠正投影与线上曝光边界

日期：2026-09-23
类型：Fix

### 需求

代码审查发现重放的 Context policy 版本和多个维度处理不准确、历史重放可能混入未来 Memory、纠正反馈写入与 Memory 投影分属两个事务且公开入口未触发投影、线上曝光会重复计数，以及完整测试中 SQLite worker 线程未被清理。

### 修改前

- Replay 忽略未知的顶层 Context policy；指定多个 feature dimensions 时退化为不筛选；历史查询复制当前活动 Memory；Context 阶段有错误时总报告可重放。
- Feedback Event 先独立提交，Memory 投影失败会留下孤立反馈事实；HTTP/Embedded 反馈门面只调用事实记录服务。
- Online summary 把 `shown` 数和 decision 事件数直接相加，同一 `decision_id` 曝光重复进入分母。
- Replay E2E 创建的 SQLite engine 未 dispose，完整套件会出现 `Event loop is closed` worker warning。
- Evaluation 文档公式与实现的 micro-F1/证据引用覆盖公式不一致。

### 修改

- 重放逐个执行请求中的维度；拒绝未注册的 Context policy，并将请求阶段错误反映到 `replayable`；排除 `as_of` 之后创建的 Memory，对无法还原的后续 Memory 更新报告 `HISTORY_UNAVAILABLE`。
- 将 Event ingest 与 Memory add 提供 caller-owned Unit of Work 路径，结构化纠正经 Embedded/API 门面在单事务内投影；任一写入失败整体回滚。
- Online feedback 根据共享 `decision_id` 去重曝光，无 id 事件仍各自计数；同步指标文档。
- 为 Replay E2E 和 v0.4 API 合约测试显式 dispose SQLite engine；校正文档指标公式。

### 涉及文件

- `src/personalization_core/application/{replay_service,event_service,memory_service,feedback_service,feedback_projection_service,online_evaluation_service}.py`：修复重放范围/版本/历史边界、共享事务和曝光去重。
- `src/personalization_core/domain/replay.py`、`src/personalization_core/sdk/async_client.py`：拒绝空维度范围，并将结构化纠正从公共反馈门面接入投影。
- `tests/unit/application/`、`tests/unit/domain/`、`tests/integration/sqlite/`、`tests/contract/api/`、`tests/e2e/`：增加回归覆盖、修正错误的旧 replay 预期，并确保 SQLite engine 清理。
- `docs/evaluation-v0.5.md`、`docs/replay-and-observability-v0.5.md`：同步准确率/证据/曝光与 replay 版本/历史语义。
- `work_docs/progress/progress_v0.5.0.md`：记录计划外维护结果；v0.5.0 既有 28/28 Step 状态不变。

### 验证

- 定向回归（提升权限、本地完整测试树）：63 passed，无 warning。
- 全量 `pytest -q` 最终复跑（提升权限、本地完整测试树）→ **1559 passed, 15 skipped, 0 failed, 0 warnings**；15 个 skip 均为外部 Provider opt-in 或未配置 `POSTGRES_TEST_URL`。
- 定向回归（提升权限）→ 63 passed、0 warnings。
- `ruff check src tests`、`ruff format --check src tests`、`pyright`：全部通过（311 files formatted，Pyright 0 errors/warnings）。

结果：通过；全量测试树仅在包含完整本地 `tests/` 的工作区执行，不代表干净检出可复现。

### Commit

`fix(v0.5): correct replay and feedback edge cases`（提交 hash 见 Git 历史与本次交付记录）

### 备注

测试树被 Git 忽略，本地全量结果只适用于包含完整 `tests/` 的当前工作区；PostgreSQL 未配置和外部 Provider opt-in 用例按原因跳过。

## MNT-0014 — 增加本地 SQLite 手动录入 Web UI

日期：2026-09-23
类型：UI / UX

### 需求

提供一个简单的本地 Web 页面，让用户手动输入进入 Core 的通用 Event 字段，并查看本地
SQLite 中同一 Subject 的 Event、Memory、Feature State 和最新 Profile。

### 修改前

仓库只有需要 Bearer 认证的 `/v1` API 和 SDK 入口；没有面向本地 SQLite 的浏览器表单，也
没有一个开箱即用的本地 Web 启动命令。

### 修改

- 增加显式启用的本地 Web 路由：手动录入 Event、按 scope 查询派生数据，并复用现有
  `EventService` / Application Service，不直接操作 SQLite 表。
- 增加 SQLite 本地 Web 工厂和 `personalization-core-web` 启动命令，默认使用
  `personalization.db`、绑定 `127.0.0.1`，并启用本地 job worker。
- 增加使用文档和本地 Web 合约测试；默认 `create_app()` 不挂载页面，既有 API/OpenAPI
  行为保持不变。

### 涉及文件

- `src/personalization_core/api/routers/local_web.py`：页面、Event 输入和 SQLite 数据查询。
- `src/personalization_core/api/local.py`：本地 SQLite Web App 工厂和启动入口。
- `src/personalization_core/api/app.py`、`src/personalization_core/api/routers/__init__.py`：
  增加显式 `local_web_enabled` 路由开关。
- `pyproject.toml`：注册 `personalization-core-web` 命令。
- `docs/local-web.md`：启动、配置和安全边界说明。
- `tests/contract/api/test_local_web.py`：页面、写入和读取闭环合约测试。

### 验证

- 默认沙盒本地 SQLite smoke：超时；符合 `AGENTS.md` 已记录的 SQLite 异步初始化限制。
- 提升权限本地 SQLite smoke：通过，验证页面 GET、Event created/replayed 和数据读取。
- `pytest -q tests/contract/api/test_local_web.py`：1 passed。
- 提升权限定向 API 回归：6 passed。
- `ruff format --check`、`ruff check`、`pyright`（涉及文件）：通过。
- `tests/contract/test_openapi_compatibility.py`：2 passed。

结果：通过；未改变默认 API/OpenAPI，未新增 migration 或依赖。

### Commit

`feat(web): add local SQLite browser UI`（`c75f1a7`）

### 备注

页面是本地开发工具，默认仅绑定 localhost；不要直接暴露到公网。v0.5.0 既有 28/28 Step
状态不变，版本号、CHANGELOG、tag 和 push 均未修改。

## MNT-0015 — 完善本地 Web 默认值和 Memory 录入

日期：2026-09-23
类型：UI / UX

### 需求

用户确认页面中的自动字段应直接显示默认值，并指出 Core 还需要支持 Memory 手动输入。

### 修改前

Web 页面只提供 Event 表单；`Occurred at` 为空时由后端补当前时间，幂等键没有自动生成并显示，
用户无法在页面直接创建 Memory。

### 修改

- 页面加载时显示当前本地时间和自动生成的幂等键；Event 成功后自动生成下一组值。
- 增加 Memory 表单和 `/ui/memory` 路由，复用现有 `MemoryService`，支持 key、kind、content、
  polarity、scope、scope value 和 confidence。
- 更新本地 Web 文档和合约测试，原有默认 API/OpenAPI、数据库结构和迁移保持不变。

### 涉及文件

- `src/personalization_core/api/routers/local_web.py`：增加 Memory DTO/路由和页面表单、自动默认值。
- `tests/contract/api/test_local_web.py`：覆盖 Memory 写入与读取。
- `docs/local-web.md`：补充自动字段和 Memory 使用说明。
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.5.0.md`：记录计划外维护。

### 验证

- `pytest -q tests/contract/api/test_local_web.py`：1 passed。
- `ruff format`、`ruff check`、`pyright`（涉及文件）：通过。
- 页面 smoke：验证 Event 与 Memory HTTP 写入、同一 scope 查询返回数据。

结果：通过；无新增依赖、migration 或版本变化。

### Commit

`feat(web): add memory input and visible defaults`（`1824b8e`）

### 备注

页面仍仅面向 localhost 本地开发。

## MNT-0016 — 修复本地 SQLite schema 漂移导致的 Web 查询失败

日期：2026-09-23
类型：Fix

### 需求

本地 Web 访问现有 `personalization.db` 时失败，需要恢复 Event、Memory、Feature State 和
Profile 查询。

### 修改前

数据库文件完整性正常，但 Alembic 标记为 `0001_initial`，实际表结构来自多个后续版本：缺少
`memories.producer_name`、`feature_states.confidence_factors` 等 ORM 当前需要的列。直接从
`0001_initial` 执行 migration 又会因为后续表已存在而失败，页面 `/ui/data` 返回 500。

### 修改

- 本地 Web 启动时自动执行 SQLite `alembic upgrade head`。
- 增加 legacy schema marker 修复：识别由旧 `Base.metadata.create_all` 产生的错标数据库，补齐
  0003/0005 缺失列和兼容默认值，再让 Alembic 应用 0006 migration。
- 将当前 `personalization.db` 升级到 `0006_profile_candidates`；保留原有 1 个 Subject 和
  1 个 Event，未清空业务数据。

### 涉及文件

- `src/personalization_core/api/local.py`：本地 SQLite migration、legacy schema 修复和启动前升级。
- `tests/contract/api/test_local_web.py`：增加 legacy marker 修复回归测试。
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.5.0.md`：记录问题、修复和验证。

### 验证

- SQLite `PRAGMA integrity_check`：`ok`。
- 备份副本 migration：升级到 `0006_profile_candidates`，1 个 Subject、1 个 Event 保留。
- 实际 Web 查询（`bilibili / agent / dylan`）：HTTP 200，返回 1 个 Event，Memory/Feature/Profile
  查询正常返回空集合/空值。
- `pytest -q tests/contract/api/test_local_web.py tests/contract/test_openapi_compatibility.py`：4 passed。
- Ruff format/check、Pyright（涉及文件）：通过。

结果：通过；实际数据库备份在 `/tmp/personalization-core-before-feature-repair-final.sqlite`，
无新增依赖或 migration 文件。

### Commit

`fix(web): repair legacy SQLite schema before serving`（`d03c534`）

### 备注

如果启动时使用其他 SQLite 文件，Web 会对该文件执行同样的本地 migration；页面仍仅面向
localhost 使用。

## MNT-0017 — 重排本地 Web 表单并完整展示 SQLite 字段

日期：2026-09-23
类型：UI / UX

### 需求

用户要求 Event 与 Memory 各占一列，表单字段全部自上而下排列；不需要用户填写的字段以灰色
禁用框显示；数据库区域展示完整字段。

### 修改

- 将 Event 与 Memory 表单调整为左右两列，每个表单内部按字段顺序纵向排列；Memory 补齐独立的
  tenant、namespace、subject、actor 和 reason 显示。
- 将 Event 的 source、idempotency key、schema version、occurred at，以及 Memory 的 actor、
  reason 设置为灰色不可编辑字段；前端提交时显式读取这些禁用字段的自动值。
- `/ui/data` 保留 Event、Memory、Feature State、Profile 的 `null` 字段；页面按每类记录返回的
  全部字段动态生成表格，嵌套对象以 JSON 展示。

### 涉及文件

- `src/personalization_core/api/routers/local_web.py`：调整表单布局、禁用字段、提交逻辑和完整数据序列化/展示。
- `tests/contract/api/test_local_web.py`：增加布局、禁用字段及 `null` 字段保留断言。
- `docs/local-web.md`：更新表单布局、自动字段和完整数据展示说明。
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.5.0.md`：记录计划外维护。

### 验证

- `ruff format`：2 files left unchanged。
- `ruff check src tests`：All checks passed。
- `pyright`：0 errors, 0 warnings, 0 informations。
- `pytest -q tests/contract/api/test_local_web.py tests/contract/test_openapi_compatibility.py`：4 passed。
- `git diff --check`：通过。

结果：通过；未新增依赖、migration 或版本变化，v0.5.0 28/28 Step 状态不变。

### Commit

`feat(web): reshape local forms and show full records`（`724ad30`）。

### 遗留问题

无；页面仍仅面向 localhost 本地开发，不应直接公网暴露。

## MNT-0018 — 增加 Core 调用学习说明

日期：2026-09-23
类型：Documentation

### 需求

用户需要将完整的库调用说明保存为文件，避免终端输出过长无法查看。

### 修改

- 新增 `learning.md`，集中说明 Scope、Embedded/Sync/Remote/HTTP 入口。
- 覆盖 Event、Entity、Evidence、Memory、Context、Feedback、Context Trace、Provider Trace、
  Profile、查询、导出、删除和 purge 的输入构造示例。
- 标注必填/可选字段、枚举值、幂等语义、Scope 隔离和错误使用边界。

### 涉及文件

- `learning.md`：新增面向调用方的中文学习文档。
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.5.0.md`：记录本次计划外文档维护。

### 验证

- `git diff --check`：通过。
- Markdown fenced code block 配对检查：92 个标记，配对正常。

结果：通过；未修改运行时代码、依赖、迁移或版本号。

### Commit

`docs(repo): add library usage guide`（`6942017`）。

### 备注

文档示例以当前 v0.5.0 工作区公共 API 为准。

## MNT-0019 — 增加短命令输出画像脚本

日期：2026-09-23
类型：Documentation / Tooling

### 需求

多行 heredoc 命令在用户终端中粘贴不完整，需要一个可直接输入的短命令输出本地画像。

### 修改

- 新增 `scripts/print_profile.py`，默认读取 `personalization.db` 的
  `local/default/user-001`。
- 自动处理 pending jobs，再调用 `profiles.refresh` 生成最新 Profile，并以格式化 JSON 输出。
- 支持 `--db`、`--tenant`、`--namespace`、`--subject` 参数切换数据库和 Scope。

### 涉及文件

- `scripts/print_profile.py`：本地 SQLite Profile 输出命令。
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.5.0.md`：记录本次维护。

### 验证

- `ruff format scripts/print_profile.py`：1 file left unchanged。
- `ruff check scripts/print_profile.py`：通过。
- `pyright scripts/print_profile.py`：0 errors, 0 warnings, 0 informations。
- `uv run python scripts/print_profile.py`：输出合法 Profile JSON，状态 `complete`，处理 200/200 条 Event。

结果：通过；未修改依赖、迁移或版本号。

### Commit

待提交：`feat(tools): add profile output command`。

### 备注

直接运行：`uv run python scripts/print_profile.py`。

## MNT-0020 — 整理新项目 Agent 核心逻辑交接文档

日期：2026-10-02
类型：Documentation

### 需求

用户已决定开启新项目，需要将旧项目全部核心逻辑保存为 Markdown，供新项目 Agent 按问题迅速定位。

### 修改前

架构、调用、推断、Context、反馈、任务和隐私资料分散在源码、docs 与 work_docs 中，缺少集中描述实际行为及实现限制的交接索引。

### 修改

- 新增 `CORE_LOGIC_REFERENCE.md`，以源码基线 `700ac783d11b73ed0cb16ea7e853d6ea2da91810` 为准。
- 22 个主题章节覆盖数据模型、Event/字段映射、显式/推断 Memory、修订和状态、对话提取、Feature/Pipeline、聚合公式、Profile 冲突、Context/预算、低置信度建议、投影/重放、反馈、Trace、任务、存储、隐私、公共调用和评测。
- 自动从 AST 整理公开类型、应用方法、SDK 方法/属性与 HTTP 路由；全部 101 个非 `__init__.py` 生产模块都有导航链接。
- 单独记录相对偏好失真、内容复用、候选/生产者隔离、分页、覆盖率、历史还原、任务终态去重和外部事务边界；明确区分现有实现与新项目建议。

### 涉及文件

- `CORE_LOGIC_REFERENCE.md`：面向新项目 Agent 的中文核心逻辑参考和源码索引。
- `work_docs/MAINTENANCE.md`、`work_docs/progress/progress_v0.5.0.md`：本次计划外文档维护记录；这两个既有文件实际已被 Git 跟踪，维护记录正常提交，不修改忽略规则。
- `/tmp/personalization-core-doc-check.py`：临时文档静态检查脚本，不作为产品文件提交。

### 验证

- `python /tmp/personalization-core-doc-check.py`：通过；22 章、24 个显式锚点、26 个锚点引用、118 个唯一文件/目录链接、101 个生产模块导航、247 个领域/应用/SDK 顶层公开符号、28 个代码围栏标记、1 个合法 JSON 示例；errors 为空。
- 人工核对关键输入字段、状态/事务、聚合公式和源码中的行为限制；没有复制用户数据库或凭证。
- `git diff --cached --check`、`git diff --check`：通过；检查新增交接文档与既有维护/进度文件的差异，均仅涉及本次文档任务。

结果：文档静态检查通过；未改动运行时代码、依赖、迁移或版本。文档任务未新增/运行测试，不重新宣称发布门禁通过。

### Commit

`docs(core): document core logic for project handoff`（`7f4bc4d`）。

交接文档先独立提交，再将真实文档 commit hash 写入已跟踪的维护/进度文件并提交记录，避免记录保留“待提交”状态。

### 遗留问题和下一步

本次文档工作无遗留项。正文列出的旧实现限制没有在本次修复；可由新项目按真实需求选择处理。v0.5.0 28/28 Step 和发布待决定状态保持不变。
