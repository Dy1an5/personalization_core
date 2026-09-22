# v0.3.0 推断语义与兼容矩阵

本文档冻结 v0.3.0 的领域术语、推断边界、重建规则和 v0.2.0 兼容面。它是后续领域模型、
持久化、Job 和公共入口实现的规范；本 Step 只冻结契约，不实现这些新运行时类型。

## 1. 唯一事实来源和派生层

```text
Event / Entity / Evidence       事实与证据，追加或按既有隐私规则治理
            │
            ▼
FeatureObservation              某次事实经过某个 Extractor 的不可变观察
            │
            ▼
FeatureState                     按 pipeline 聚合的可替换投影
            │
            ├── inferred Memory  候选或稳定的推断投影
            ▼
ProfileSnapshot                  显式 Memory 与行为状态的解析快照
            │
            ▼
ContextBundle                    面向任务的临时消费结果
```

Event、Entity 和 Evidence 是事实层。FeatureObservation 也是历史推断记录，但不是事实；它
必须保留 source Event、Evidence、Extractor 名称/版本和产生时间。FeatureState、推断型
Memory、ProfileSnapshot 和 ContextBundle 都可以删除后从允许的输入重建，不能反向修改事实层
字段。

所有对象和重建操作都属于 `(tenant_id, namespace, subject_id)`。跨 Subject、跨 namespace 或
跨 tenant 的事实、观察、状态、Memory 和 Profile 不得参与同一次推断。

## 2. 五类信号

单条 Observation 和聚合后的 FeatureState 必须区分以下因素；`overall` 只能是带明确版本的
聚合结果，不能被解释成其中任一单项：

| 因素 | 规范语义 | 约束 |
| --- | --- | --- |
| 行为强度 | `abs(score)`；score 的符号表示方向 | Observation score 在 `[-1, 1]` |
| 来源可靠性 | 接入来源/Extractor 对来源本身的可靠性 | `[0, 1]`，默认 `1.0` 仅为 v0.2 兼容 |
| 模型置信度 | Extractor 或模型对本次观察的判断置信度 | `[0, 1]`；不代表证据数或时间新鲜度 |
| 证据数量 | 正、负、中性观察计数及归一化 evidence sufficiency | 原始整数计数必须保留 |
| 时间新鲜度 | 当前 `as_of` 下由发生时间、有效期和 half-life 得到的因素 | `[0, 1]`；未来观察不能获得额外权重 |

`polarity` 必须与 score 方向一致：positive 要求非负方向，negative 要求非正方向；neutral
只能表示无方向贡献，unknown 只能表示方向未知。精确的零值处理由领域 validator 和测试
固定，不能由调用方自行解释。

FeatureState 的 `confidence_factors` 至少包含：

```text
source_reliability
behavior_strength
evidence_sufficiency
temporal_freshness
model_confidence
consistency
overall
```

`overall` 的公式属于 pipeline/aggregator 版本。v0.3.0 默认治理阈值为至少 3 条证据、
overall 至少 `0.6`、consistency 至少 `0.6`；调用方可以显式覆盖，不能把默认值描述为适合
所有领域。

## 3. 时间、状态和有效期

所有时间内部为带时区 UTC，HTTP 使用 RFC 3339。Observation 的有效区间为半开区间
`[valid_from, valid_until)`：

- `valid_from=None` 时等同于 `occurred_at`；
- `valid_until=None` 表示没有由该字段指定的硬过期时间；
- `as_of < valid_from` 或 `as_of >= valid_until` 时 Observation 不参与聚合；
- `occurred_at > as_of` 的 Observation 不参与聚合，也不能因为未来时间得到更高权重；
- `valid_until` 必须晚于 `valid_from`，时间比较统一在 UTC 完成。

FeatureState 的状态只有三种：

| 状态 | 含义 | 正式 Profile 是否消费 |
| --- | --- | --- |
| `candidate` | 证据或一致性尚不足以成为稳定偏好 | 否；可查询、可解释 |
| `established` | 满足当前 pipeline 的治理阈值 | 是，仍须经过 Profile Resolver |
| `expired` | 在指定 `as_of` 下已失效 | 否 |

状态是针对 pipeline 和时点的派生结果，不会改变 Event 或 Observation。Memory 同样必须检查
state、deleted_at 和有效窗口；到期的 Memory/Feature 不进入指定 `as_of` 的正式解析。

## 4. Pipeline、插件版本和聚合边界

Pipeline 由名称、版本、精确的 Extractor/Aggregator 版本列表和治理策略组成。Registry 中存在
旧版本不代表旧版本参与本次处理；运行时必须按 Pipeline 的 exact plugin refs 选择。

增量处理和全量重建必须调用同一个 pipeline 配置、Extractor、Aggregator、治理策略、Profile
Resolver 版本和 `as_of` 语义。增量与重建的差别只在输入集合和 Job kind：

- 增量：读取新事实，追加 Observation，再替换该 pipeline 的受影响 State/Memory/Profile
  投影；
- 全量：从事实层重新运行同一 pipeline，替换该 pipeline 的全部派生投影；
- Observation 历史保留，旧 pipeline 的 Observation 不会被删除；
- 不同 pipeline 或不同 plugin version 的 Observation 不得混合聚合；
- 新 pipeline 的 Profile 可以与旧 Profile 并存用于比较，但同一正式解析只能指定一个版本。

投影替换的最小范围包含 Subject、pipeline name/version、dimension/value 和 `as_of`；任何
替换都不能覆盖其他 pipeline 的投影或事实记录。

## 5. Memory assertion、推断 provenance 与 Profile

### 显式 Memory

显式 Memory 是用户声明的规范化内容投影。它必须绑定 assertion Evidence，Evidence metadata
保存以下受控字段：

```text
assertion_type, logical_memory_id, revision,
normalized_content, actor, reason, occurred_at
```

assertion Evidence 不能写入日志，`normalized_content` 只保留通过隐私/长度校验的规范化内容。
显式 Memory 的 authority 高于行为推断，但“优先”不等于删除或覆盖反向行为证据。

### 推断 Memory

推断 Memory 创建时只能是 `authority=inferred`、`state=candidate`，最低 provenance 为：

```text
producer_name, producer_version,
source_feature_state_keys, evidence_refs,
pipeline_name, pipeline_version, produced_at
```

只有满足治理策略并经过明确的确认流程，推断 Memory 才能成为 confirmed/active。它不能自行
获得 explicit authority，也不能直接 supersede active explicit Memory。

### Profile

ProfileSnapshot 的 `preferences` 只放正式解析结果，`candidates` 单独存放候选结果。候选项
可以解释和审计，但不得复制到 `preferences`。正式结果与候选结果都保留 pipeline/aggregator
版本、Evidence refs、有效期和 confidence factors。

当有效的 explicit/confirmed Memory 与行为方向相反时：

1. `effective_*` 使用显式/确认 Memory；
2. 返回 `conflict`，保留行为 score、Memory polarity 和双方 Evidence refs；
3. 不删除、平均或静默隐藏 FeatureState；
4. 若任一方在 `as_of` 已失效，则不把失效方作为正式冲突输入。

## 6. 重建输入/输出边界

| 重建目标 | 允许输入 | 替换内容 | 必须保留 |
| --- | --- | --- | --- |
| Observation | Event、Entity、Evidence、精确 Extractor 版本 | 当前 pipeline 新产生的 Observation | 原始 Event/Entity/Evidence、旧 Observation 历史 |
| FeatureState | 当前 pipeline 的 Observation、Aggregator、治理策略、`as_of` | 当前 pipeline 的 State | 其他 pipeline State、Observation 和事实 |
| inferred Memory | 当前 pipeline 的稳定 FeatureState、Evidence、Memory policy | 当前 pipeline 的 inferred/candidate 投影 | explicit/confirmed Memory、assertion Evidence |
| ProfileSnapshot | 指定 `as_of` 的有效 Memory/FeatureState、Resolver 版本、coverage | 新的不可变 Profile 版本 | 旧 Profile snapshot、冲突和 Evidence refs |
| ContextBundle | Profile、有效 Memory/FeatureState、任务请求 | 临时任务结果 | 事实和持久化派生源 |

Job payload 只允许保存稳定 Subject/对象标识、pipeline name/version、Job kind 和参数摘要；
不保存插件对象、闭包、凭据或完整用户正文。

## 7. v0.2.0 兼容矩阵

| 边界 | 必须保留 | v0.3.0 允许新增 | 迁移/弃用规则 |
| --- | --- | --- | --- |
| Domain | Event、Entity、Evidence、FeatureObservation 的既有字段；Memory authority/state；Profile preferences；ProcessingRun | Observation reliability/validity、FeatureState status/factors/pipeline、Memory provenance、Profile candidates | 既有字段不删除、不改变原有输入含义；新增字段提供兼容默认；发现需要改义时停止并报告 |
| Public Python | `personalization_core.public.__all__`、`PUBLIC_API_VERSION` 对 v0.2 consumer 的可用性；Extractor/Aggregator 协议参数 | 新 DTO、pipeline/rebuild/job 操作 | 只增加导出/方法；不重命名、删除或改变既有方法参数 |
| HTTP/OpenAPI | `/v1` 前缀、v0.2 所有字段和路径、现有错误语义 | 新的 rebuild/job/query 路径与可选响应字段 | 只能追加路径/字段；现有 required 字段和状态码不能无意变化 |
| Remote/Embedded SDK | 事件、Memory、Profile、Context 入口及兼容别名 | job drain、rebuild、candidate/provenance 查询 | 两类 SDK 调用同一 Application Service 语义；新增参数默认保持 v0.2 行为 |
| DB/迁移 | 已发布 `0001_initial.py`、`0002_privacy_audit.py` 的表、列、索引和数据 | 新 migration 中的 provenance、pipeline、candidate、durable job 表/列 | 只追加 migration，不原地修改已发布 migration；SQLite/PostgreSQL 同时支持 |

v0.2 当前的 `confidence`、`FeatureState` 无状态、单一 `algorithm_version` 等字段在迁移期
保留为兼容镜像或旧记录字段；新实现不得把它们悄悄解释成新的五类信号字段。

## 8. 当前实现边界

Step 0.2 只冻结语义。Step 0.1 已记录当前实现与本契约的差异，包括 Observation 版本混算、
无 Observation 有效期、State 无候选状态、候选 Feature 进入 Context interests、无完整事实层
重建和无 Durable Job。上述差异由后续 Step 按计划逐项实现；本 Step 不提前修改模型、公式、
migration、worker 或公开 endpoint。
