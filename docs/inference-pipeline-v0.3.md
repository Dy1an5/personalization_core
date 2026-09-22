# v0.3.0 推断、重建与后台处理基线

本文档记录 v0.2.0 发布基线（`5fc2314`）在 v0.3.0 开始前的实际行为。它是后续
`Step 0.2` 兼容矩阵和实现步骤的事实来源；本文描述的是当前代码，不是 v0.3.0 的目标
契约。

## 1. 当前数据流

```text
Event + Entity + Evidence
        │
        ├─ FeatureService.process_event
        │      └─ registered Extractor → FeatureObservation
        │             └─ registered Aggregator → FeatureState
        │
        ├─ MemoryService.add/extract
        │      └─ explicit Memory 或 inferred candidate Memory
        │
        └─ ProfileService.refresh_profile
               └─ active Memory + FeatureState → ProfileSnapshot
```

事件接入只保存事实和证据，不自动调用 FeatureService。Feature、Profile 和 Context 都是
由调用方显式触发的派生处理；`ProcessingRun` 只记录这些显式处理，不是持久化队列。

## 2. 现有模型、字段与唯一性

| 对象 | 代码位置 | 当前关键字段和事实 | 当前持久化唯一性 |
| --- | --- | --- | --- |
| Event | `src/personalization_core/domain/events.py` | `subject`、`event_type`、`source`、`idempotency_key`、`value`、`polarity`、`properties`、`occurred_at`、`observed_at`、`schema_version`；事实对象不可变 | `(subject_pk, source, idempotency_key)` |
| Entity | `src/personalization_core/domain/entities.py` | 通用 `entity_type`、`external_id`、attributes/content 和观察时间；不包含平台语义 | `(subject_pk, entity_type, external_id)` |
| Evidence | `src/personalization_core/domain/evidence.py` | 证据来源、可选 `event_id`、excerpt、metadata、发生/创建时间 | `(subject_pk, source_type, source_ref)` |
| FeatureObservation | `src/personalization_core/domain/features.py` | `dimension`、`value_key`、`value`、`score [-1, 1]`、`polarity`、`confidence [0, 1]`、`occurred_at`、`source_event_id`、单个 `evidence_id`、Extractor 名称/版本、`created_at` | `(source_event_id, dimension, value_key, extractor_name, extractor_version)` |
| FeatureState | `src/personalization_core/domain/features.py` | 长短期 score、单一 `confidence`、正/负/中性计数、首末证据时间、`evidence_ids`、Aggregator 名称/算法版本、更新时间；没有 candidate/established/expired 状态 | `(subject_pk, dimension, value_key, aggregator_name)` |
| MemoryRecord | `src/personalization_core/domain/memory.py` | authority、state、polarity、scope、confidence、有效期、evidence_count、revision；explicit 创建为 active，inferred 创建为 candidate | 数据库对 active Memory 建立 `(subject, key, scope, scope_value)` 唯一索引；MemoryEvidence 为 `(memory_id, evidence_id)` |
| ProfileSnapshot | `src/personalization_core/domain/profile.py` | 版本、状态、生成时间、单一算法版本、source watermark、coverage、已解析 preferences、warnings | `(subject_pk, version)` |
| ProcessingRun | `src/personalization_core/domain/jobs.py` | `pending/running/succeeded/failed`、operation、单一 algorithm_version、计数、错误码和生命周期时间 | 无 operation/payload 去重键 |

Observation 只引用主 `evidence_id`；FeatureState 会对观察中的 evidence ID 去重后保存。所有
Repository 和 SQLAlchemy 行都通过 `(tenant_id, namespace, subject_id)` 对 Subject 做隔离。

## 3. Extractor、Aggregator 与默认算法

相关实现位于 `src/personalization_core/plugins/`、`src/personalization_core/application/feature_service.py`
和 `src/personalization_core/domain/features.py`。

- `FeatureExtractor` 接收一个 Event 和可选 Entity，返回 `FeatureObservationDraft` 序列；当前
  draft 没有 `source_reliability`、`valid_from` 或 `valid_until`。
- `FeatureAggregator` 接收同一 dimension 的 Observation 序列和 `now`，返回 FeatureStateDraft。
- `FeatureExtractorRegistry.with_builtins()` 默认注册 `frequency@1.0` 和
  `recency_decay@1.0`，两者默认 dimension 为 `*`。
- Registry 允许同名不同版本并按 `(name, version)` 排序；同一 extractor 或 aggregator
  key 重复注册时报 `InvalidArgumentError`。当前没有 PipelineConfig 或活动版本选择，
  因此同一事件会运行所有匹配的 extractor，重建会运行所有匹配的 aggregator。
- Frequency aggregator 默认取最近 10 条观察；长短期 score 都是有符号 score 的平均值，
  confidence 为样本因子 × 一致性 × 30 天 freshness。
- Recency aggregator 默认短期/长期 half-life 为 7/30 天，按指数衰减加权；未来观察的 age
  被截断为 0。其 confidence 同样把样本数、一致性和 freshness 混在一个结果中。
- 两个内置 aggregator 都按 polarity 重新决定 score 方向，但 Observation 模型本身没有
  强制 polarity 与 score 方向一致的 validator。

## 4. Feature 增量、幂等与重建

`FeatureService` 位于 `src/personalization_core/application/feature_service.py`。

### `process_event(subject, event_id)`

1. 创建 `ProcessingRun(operation="feature.process_event", algorithm_version="feature-engine-1.0")`。
2. 读取同一 Subject 的 Event、关联 Entity 和全部 Evidence；没有 Evidence 就失败。
3. 按 Registry 排序运行所有支持该 event type 的 Extractor；每个 draft 被严格校验，并只
   绑定该事件返回的第一条 Evidence。
4. 以 Observation 的 identity key 查询并保存；重复调用返回 replayed，不新增 Observation。
5. 只重建本次产生 Observation 的 dimension，并对该 dimension 的每个 value 运行所有匹配
   Aggregator，upsert FeatureState。
6. 成功或失败都更新 ProcessingRun；失败不会提交本次 UoW 中的 Observation/State，但会
   另开 UoW 把 run 标记为 failed。

Extractor 升级到新版本不会覆盖旧 Observation；同一 Event 会产生新版本 Observation，并在
   当前重建中同时参与聚合。这意味着当前实现允许不同 extractor 版本混算。

### `process_pending(subject, limit=50)`

读取按 occurred_at 分页的 Event（limit 允许 1–200），在内存中逐个调用同一套事件处理逻辑，
默认不是“未处理事件”队列；已处理事件依赖 Observation 幂等而被 replay。该过程是串行的，
有一个外层 `feature.process_pending` ProcessingRun 和逐事件失败计数，没有 lease、heartbeat
或恢复游标。

### `rebuild_dimension(subject, dimension)`

读取该 Subject、该 dimension 的全部已持久化 Observation，再使用当前 Registry 中的全部
Aggregator 重建 State。它不会重新读取 Event/Entity/Evidence，也不会重新运行 Extractor，
没有全 Subject/full-pipeline rebuild 入口；因此修改 Extractor 语义后，仅调用它不能从事实层
完整重建。

## 5. Memory、Profile 与冲突

Memory 领域规则位于 `src/personalization_core/domain/memory.py`，应用编排在
`src/personalization_core/application/memory_service.py`。

- 用户明确写入通过 `create_explicit_memory` 得到 `authority=explicit`、`state=active`。
- 推断候选通过 `create_inferred_memory` 得到 `authority=inferred`、`state=candidate`，不能
  直接 active；确认候选才转为 `authority=confirmed`、`state=active`。
- Memory 的有效性要求 active、未删除且在 `[valid_from, valid_until)` 内。候选 Memory 不会
  被 Profile 的 active Memory 查询直接消费。
- `ProfileService.refresh_profile` 读取 active Memory、全部 Event、ProcessingRun 和全部
  FeatureState。它按作用域/authority/更新时间选择 Memory，并按每个
  `(dimension, value_key)` 选择 confidence 最高的 State，平分时再比较长短期 score、名称和
  算法版本。
- 有 Memory 和 State 时由 `resolve_preference_pair` 解析；explicit/confirmed Memory 的
  authority 高于行为，行为相反时输出 `EXPLICIT_OVERRIDES_BEHAVIOR` 和完整 conflict/evidence
  引用，不删除或平均行为结果。只有 State 时会产生 `BEHAVIOR_ONLY` preference。
- Profile 不是每次无条件新增：若 semantic content digest 与最新 snapshot 相同，默认返回旧
  snapshot；`force_new_snapshot` 才增加版本。
- `ContextService` 默认排除 inferred Memory，可通过 `include_inferred=True` 查询；但 recent
  和 long-term interests 当前直接读取全部 FeatureState，因为 State 没有候选状态。

## 6. 数据库与后台处理基线

`src/personalization_core/infrastructure/persistence/sqlalchemy_models.py` 和
`migrations/versions/0001_initial.py` 定义了 subjects、entities、events、evidence、memories、
memory_evidence、memory_revisions、feature_observations、feature_states、
feature_state_evidence、profile_snapshots、processing_runs、audit_log。`0002_privacy_audit.py`
只追加了不带 Subject 外键图的 purge_audit_log。

当前没有 durable jobs 表、Job payload、状态机持久化、claim/lease/fencing token、heartbeat、
retry/backoff、dead-letter 或 worker。`src/personalization_core/ports/job_runner.py` 的
`JobRunner` 只有内存式 `submit(name, job)` 协议；仓库中没有生产实现接入 Feature/Profile
处理。`ProcessingRun` 是一次业务处理审计记录，不能在进程重启后恢复未完成工作。

SQLite Embedded 和 PostgreSQL Server 都通过同一组 Application Service 和 Repository/UoW；
SQLite 使用 `Base.metadata.create_all` 初始化，Server 使用同一 ORM schema。当前没有迁移
后的 durable queue schema。

## 7. 三类入口和 v0.2.0 兼容面

### Embedded Python

`src/personalization_core/sdk/async_client.py` 的 `PersonalizationEngine` 暴露
`events`、`features`、`memories`、`profiles`、`context`、`subjects` 操作组；
`src/personalization_core/sdk/client.py` 提供同步包装。Feature 处理是显式的
`process_event`、`process_pending`、`rebuild_dimension`，Profile 是显式 `refresh`。

### HTTP Server

`src/personalization_core/api/app.py` 当前版本为 `0.2.0`，路由由 events、memories、profiles、
context、subjects、health 注册。v0.2.0 OpenAPI 路径快照见 `docs/openapi-0.2.0.json`，包括：

- `/v1/health/live`、`/v1/health/ready`
- `/v1/subjects/{subject_id}/entities`
- `/v1/subjects/{subject_id}/events`、`/events:batch`
- `/v1/subjects/{subject_id}/memories`、`/memories:extract`、`/memories:search`
- `/v1/subjects/{subject_id}/memories/{memory_id}`、`:confirm`、`:restore`
- `/v1/subjects/{subject_id}/profiles:refresh`、`/profiles/latest`、`/profiles/{version}`、`:compare`
- `/v1/subjects/{subject_id}/context:resolve`
- `/v1/subjects/{subject_id}/preferences/{dimension}/{value_key}:explain`
- `/v1/subjects/{subject_id}`、`/v1/subjects/{subject_id}:export`、`/v1/subjects/{subject_id}:purge-token`、`/v1/subjects/{subject_id}:purge`

事件 HTTP 写入要求 `Idempotency-Key` 与 body 中的 Event key 一致；事件写入仍不触发 Feature
处理。`tests/contract/api/openapi.json` 和现有 OpenAPI contract test 冻结这些路径。

### Remote Python SDK

`src/personalization_core/sdk/remote_client.py` 的 `AsyncPersonalizationClient` 只封装现有
HTTP 路径，按 `health/events/memories/profiles/context/preferences/subjects` 分组；远程端
没有 Feature Job 或 Profile rebuild API。Remote SDK 兼容别名保留 `refresh_profile`、
`get_latest_profile`、`get_profile_version`、`compare_profiles` 等 v0.2 方法。

稳定公共 Python 导出位于 `src/personalization_core/public.py`，`PUBLIC_API_VERSION` 和
`__all__` 当前均为 v0.2.0 契约；FeatureExtractor/FeatureAggregator 的协议签名由
`tests/contract/test_public_api_freeze.py` 冻结。

## 8. v0.3.0 Gap 清单

| 能力 | 当前基线 | v0.3.0 差距/兼容约束 |
| --- | --- | --- |
| 五类信号分离 | score、polarity、confidence、计数、freshness 部分存在 | 缺 `source_reliability`、有效期、独立 freshness/evidence sufficiency；confidence 仍混合多个因素；新增字段须兼容 v0.2 extractor |
| 时间与状态 | Aggregator 接收 `now`，有 7/30 天默认衰减；Memory 有有效期 | Observation 未支持有效期；State 无 candidate/established/expired；未来/过期观察未统一过滤 |
| 版本治理 | Observation 保存 extractor 版本，State 保存 aggregator/algorithm 版本 | 没有显式 PipelineConfig、版本选择、版本隔离和不可混算策略；当前旧/新 Observation 会混算 |
| 可重建性 | 可按已保存 Observation 重建单 dimension State；Profile 可重新解析 | 没有从 Event 重新抽取的 full rebuild；增量和重建没有共享明确 pipeline 版本 |
| Memory 投影 | explicit/inferred candidate/confirmed 和冲突解析已有 | 没有可重放的 explicit assertion provenance；没有基于稳定 Feature 的整理/晋降级流程；candidate Feature 会进入 Profile/Context interests |
| Durable Job | `ProcessingRun` + 内存 `JobRunner.submit` | 无数据库 queue、去重 digest、租约/fencing、重试、dead-letter、worker、恢复和生命周期接入 |
| 公共入口 | Embedded/HTTP/Remote v0.2 事件、Memory、Profile、Context 契约稳定 | 只能新增兼容 API；不能删除现有字段/路径；需为 Job/rebuild 增加入口并保持三类入口语义一致 |
| 部署/schema | ORM 支持 SQLite/PostgreSQL，0001/0002 已发布 | 只能新增 migration，不得修改已发布 migration；Durable Job 和 provenance 必须同时满足两种数据库 |

上述差距是 v0.3.0 后续 Step 的输入；本 Step 不修改运行时代码、ORM schema、migration、API
或 SDK。
