# Personalization Core 协作规则

本仓库是通用的 memory 和用户画像核心，代码包为 `personalization_core`。

## 当前版本与完成状态

| 项目 | 状态 |
| --- | --- |
| 当前版本 | v0.5.0 |
| 发布阶段 | v0.4.0 ContextBundle 21/21 Step 完成、发布门禁通过；v0.5.0 全部 28/28 Step 完成、发布门禁通过（lint/format/pyright/全量测试/build/release_smoke 均通过，无失败/timeout），尚未创建 tag、尚未 push，发布动作等待用户决定 |
| Core MVP | 已完成（技术验收） |
| 总体实施状态 | v0.3.0 已规划 23 个 Step，已完成 23/23；v0.4.0 已规划 21 个 Step，已完成 21/21；v0.5.0 已规划 28 个 Step，已完成 28/28 |

本文件中版本化路径里的 `<version>` 均指上表记录的“当前版本”。当前版本变更时，
plan 和 progress 均切换到对应版本的文件。

版本和进度以以下文件为准：

- 当前执行进度：[work_docs/progress/progress_v0.5.0.md](work_docs/progress/progress_v0.5.0.md)
- 当前版本的实施计划：[work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md](work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md)
- 计划外修改记录：[`work_docs/MAINTENANCE.md`](work_docs/MAINTENANCE.md)
- 常用命令：[`work_docs/command.md`](work_docs/command.md)

后续版本应在 `work_docs/plan/` 中建立对应版本的计划文件，并在 `work_docs/progress/` 中建立或更新对应进度文件。

## 每次操作前必须做的事

1. 读取本文件。
2. 读取当前版本对应的 `work_docs/progress/progress_<version>.md`，确认当前版本、状态、下一步和最近变更。
3. 读取当前版本对应的 work_docs/plan/DEVELOPMENT_PLAN_<version>.md，严格按计划执行；当前版本是 v0.5.0，对应文件为 work_docs/plan/DEVELOPMENT_PLAN_v0.5.0.md。
4. 读取 `work_docs/MAINTENANCE.md`，确认已有的计划外修改和未完成记录。
5. 根据任务范围检查 `git status`，保留用户已有修改，不覆盖、不重置、不清理无关变更。

计划文件是架构、数据结构、文件骨架、阶段顺序和验收条件的事实来源。计划中 `[x]` 表示已完成，`[ ]` 表示未完成；没有完成当前阶段验收前，不得擅自进入后续阶段。计划中已标记完成的后续条目也不能让 Core MVP 自动变为完成，最终状态必须同时参考 MVP 完成定义和进度文件。

完成工作后：

- 按实际结果更新当前版本对应的 `work_docs/progress/progress_<version>.md`。
- 每个 Step 的进度记录必须说明实际执行了什么，至少列出涉及的目录或文件，以及每项修改的作用；同时记录验证命令、结果、Commit message、Commit hash、遗留问题和下一步。
- 如果修改不属于当前计划步骤，必须在 `work_docs/MAINTENANCE.md` 新增一条连续编号的维护记录。
- 运行与修改直接相关的测试、格式检查或构建检查；命令优先参考 `work_docs/command.md`。
- 提交前检查 `git diff` 和 `git status`，不要提交无关文件。

当用户已明确授权连续执行当前版本计划时，一个 Step 完成并更新进度后直接开始下一个
Step，不再等待逐步确认；只有用户要求暂停、计划规定必须报告的架构偏差、外部权限缺失或
无法安全继续的阻塞出现时才停止。

## 测试执行与沙盒权限
## 测试树不入库的约定

`tests/` 被 `.gitignore` 忽略，历史上只有少量测试文件被 `git add -f` 补交进版本库；这是
既定约定，不是缺陷。因此任何“全量测试通过”或发布门禁结论都只在包含完整测试树的本地
工作区有效，记录时必须写明这一前提，不得声称干净检出可复现。除非用户改变该约定，不要
批量补交测试文件，也不要修改 `.gitignore` 的测试相关条目。

由于 Ruff 默认跳过被 Git 忽略的路径，`ruff check .` 与 `ruff format --check .` 不会覆盖
测试树；代码检查一律使用 `src tests` 形式（见 `work_docs/command.md`）。


默认沙盒权限可能阻止 SQLite 异步 worker 或 HTTP E2E 完成初始化，表现为以下测试无输出
并超时；这不应直接判定为代码失败：

- `tests/contract/api/test_api.py` 中使用 SQLite-backed API 的测试；
- `tests/integration/http/test_http_e2e.py::test_http_full_lifecycle_and_scope_isolation`；
- `tests/e2e/test_embedded_sdk.py::test_sqlite_complete_flow_and_persistence`。

遇到上述现象时，必须在获得提升权限的执行环境中，使用现有 `.venv` 和 `UV_NO_SYNC=1`
重新运行相关测试或全量测试，例如：

```bash
env UV_NO_SYNC=1 UV_CACHE_DIR=/tmp/personalization-core-uv-cache \
  timeout 300s uv run pytest -q
```

发布检查还应在同一环境复核 `uv build` 和
`uv run python scripts/release_smoke.py`。必须记录实际的通过、失败和超时结果；全量测试
中的外部 Provider 或未配置 `POSTGRES_TEST_URL` 只能作为有原因的 `skipped`，不能把沙盒
超时当作测试通过。

## 目录职责

### 项目根目录

- `AGENTS.md`：本仓库的协作规则、文档入口和当前状态。
- `README.md`：面向使用者的产品说明、边界和快速开始。
- `pyproject.toml`：包元数据、依赖、构建、Ruff、Pyright 和 pytest 配置。
- `uv.lock`：依赖锁文件；只有依赖确实发生变化时才修改。
- `alembic.ini`：Alembic 迁移配置。
- `Makefile`：项目常用检查命令入口。
- `CHANGELOG.md`：已发布版本的变更记录。
- `Dockerfile`、`docker-compose.yml`：Server/生产运行示例。
- `personalization.db`：本地运行时 SQLite 数据库，不是源代码。

### `src/personalization_core/`

生产代码，采用 `src` layout。

- `domain/`：与框架无关的领域模型、值对象、枚举、状态转换和领域错误。不得依赖 FastAPI、SQLAlchemy 或具体 Provider。
- `application/`：应用服务和 DTO，编排用例，只通过 `ports/` 访问外部能力。
- `ports/`：Repository、Unit of Work、Provider、检索、时钟、审计和任务等抽象接口。
- `plugins/`：Feature Extractor、Aggregator 等插件协议、注册表和内置插件。
- `infrastructure/`：端口的具体实现，包括 SQLAlchemy/SQLite/PostgreSQL 持久化、索引、Provider、任务和可观测性。
- `api/`：FastAPI App、认证、依赖注入、错误映射和 HTTP 路由；不直接绕过 Application Service 访问 Repository。
- `sdk/`：Embedded/远程 Python SDK 的同步和异步客户端，以及 SDK 错误映射。
- `evaluation/`：评测数据、指标、运行器、报告和评测 CLI。

### `tests/`

- `unit/`：单个领域对象、服务、插件或基础设施组件的快速测试。
- `contract/`：Repository、Provider、SDK、API、OpenAPI 和公共导出的契约测试。
- `integration/`：真实 SQLite/PostgreSQL、迁移和多组件集成测试。
- `e2e/`：从用户入口验证完整业务链路。
- `evaluation/`：评测指标、数据集、报告和外部 Provider 相关测试。
- `fixtures/`：测试共享的 Fake、In-memory 实现和样本数据。

### 其他运行和发布目录

- `migrations/`：Alembic 环境、迁移模板和版本迁移；已发布迁移不得原地修改，结构变化必须新增迁移。
- `adapters/`：独立领域适配器示例（当前包括 article 和 bilibili）；适配器依赖 Core 的公共 API/插件协议，Core 不反向依赖适配器。
- `docs/`：对外架构、数据模型、API、插件、隐私、SDK/Server/Embedded 使用说明和发布兼容性资料。
- `scripts/`：发布冒烟测试和一次性工程脚本。
- `dist/`：构建生成的 wheel/source distribution，仅用于发布产物检查，不作为源码修改入口。

### `work_docs/`

开发过程文档，按项目约定集中存放，模型处理任何开发任务都必须到这里查找：

- `plan/`：各版本 `DEVELOPMENT_PLAN_<version>.md`，定义架构、数据结构、步骤和验收条件。
- `progress/`：各版本的 `progress_<version>.md`，记录版本、完成状态、当前阶段、下一步和验证结果。
- `MAINTENANCE.md`：所有不属于当前 Development Plan Step 的计划外修改记录。
- `command.md`：格式化、Lint、测试、构建和提交前检查命令。

`work_docs/` 是开发期文档目录，默认被 Git 忽略；即使它不在提交内容中，执行任务时仍必须读取和维护其中的文件。

### 工具与生成目录

- `.codex/`：本地 Codex/Agent 辅助配置；除非任务明确要求，不修改其中配置。
- `.agents/`：本地 Agent 相关目录（如果存在），不属于产品运行代码。
- `.venv/`、`__pycache__/`、`.pytest_cache/`、`.ruff_cache/`、`.hypothesis/`：本地环境或工具生成目录，不修改、不提交。

## 依赖方向与实现约束

允许的主要依赖方向：

```text
domain <- application <- api/sdk
   ^          ^
 ports <- infrastructure
   ^
plugins
```

- Core 不包含 Bilibili 等具体平台概念。
- Core 不直接绑定某个 LLM、Embedding、向量库或 Web 框架实现。
- 原始 Event 是事实来源；Memory、Feature State 和 Profile Snapshot 是可重建的派生数据。
- 行为推断不能覆盖用户明确表达；冲突必须保留并返回。
- 派生结果必须保存算法/插件版本和证据引用。
- 所有用户数据必须遵守 `(tenant_id, namespace, subject_id)` 隔离。

## Development workflow

对于非平凡代码变更，按以下顺序协作：

1. Explore：先定位相关文件、执行流、接口、模型、依赖、测试和架构约束。
2. Design：由主 Agent 根据计划和探索结果制定文件、接口、数据流、错误行为和测试方案。
3. Implement：按设计实现，并补充或更新测试。
4. Review：检查实现摘要、重要 diff、计划完成状态和验证结果。

实现完成不等于项目完成；只有当前计划阶段验收通过，并且当前版本的 `progress_<version>.md`、计划勾选项和验证结果一致时，才能把对应状态记录为已完成。
