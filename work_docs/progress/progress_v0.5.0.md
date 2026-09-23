# Personalization Core v0.5.0 实施进度

更新时间：2026-09-23

## 当前状态

| 项目 | 状态 |
| --- | --- |
| 当前版本 | v0.5.0 |
| 主题 | 反馈、评估与可观测闭环 |
| 计划进度 | 1/28 Step |
| 当前 Phase | Phase 0：基线审计与契约冻结 |
| 当前 Step | Step 0.1 完成 |
| 下一步 | Step 0.2 — 冻结反馈、追踪、重放与低置信度契约 |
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
- Commit message/hash：`docs(plan): audit v0.5 implementation baseline` / 见下方记录。
- 遗留问题：§8 列出 10 条非阻塞限制（EventFilter 查询能力、列宽上限、FeatureState 无历史版本、Context 单版本、非确定性来源、audit 按键名脱敏、无单事件删除、export 内存物化、evaluation 集合非插件式、公共面冻结），全部在 Step 0.2 契约冻结时消化，无需换架构。
- 下一步：Step 0.2 — 冻结反馈、追踪、重放与低置信度契约（新增 `docs/feedback-contract-v0.5.md`）。
