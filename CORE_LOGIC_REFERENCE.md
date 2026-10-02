# Personalization Core 核心逻辑与新项目交接索引

> 用途：让新项目 Agent 快速查找旧项目的业务规则、计算方法、调用边界和实现限制。
> 本文总结现有代码；最后的「新项目取舍」是建议，不能视为已经实现的能力或新的开发指令。

## 文档基线

| 项目 | 基线 |
| --- | --- |
| 整理时间 | 2026-10-02 |
| 原项目位置 | `/home/dylan/Projects/me/personalization_core` |
| 原代码基线 | `700ac783d11b73ed0cb16ea7e853d6ea2da91810`，`feat(tools): add profile output command` |
| 包名 | `personalization_core` |
| 开发状态 | AGENTS / progress 记录 v0.5.0，28/28 Step 完成，发布动作待决定 |
| 包与公共 API 版本 | `pyproject.toml` 和 `public.py` 仍为 `0.4.0`，不能据此认为 v0.5.0 已发布 |
| 依据 | 以当前源码为主，计划、进度和对外文档作为补充 |

**交接方式：**可以把本文件复制到新项目的 `docs/`。正文中的源码链接相对于原项目根目录；复制后，用上面的原项目位置查找。本文不包含数据库内容、密钥或用户原文导出。新项目不必继承旧项目的目录层次、全部 DTO 或接口数量。

**阅读优先级：**先读 [1. 最小业务图景](#overview)、[3. 数据模型](#models)、[4. 输入与 Event](#ingestion)、[5. Memory](#memory)、[10. Context](#context)、[20. 已知限制](#limits)。按需要再深入其他章节和 [源码符号索引](#source-index)。

## 快速查找

| 要回答的问题 | 阅读位置 | 第一处源码 |
| --- | --- | --- |
| Core 对外到底提供什么？ | [公共调用入口](#public-api) | [sdk/async_client.py](src/personalization_core/sdk/async_client.py) |
| 原始输入怎么进入系统？ | [输入与 Event](#ingestion) | [event_service.py](src/personalization_core/application/event_service.py) |
| 自然语言如何成为记忆？ | [候选提取](#extraction) | [memory_service.py](src/personalization_core/application/memory_service.py) |
| 为什么不能只存 `google: positive`？ | [输入失真](#semantic-loss) | [memory_extractor.py](src/personalization_core/ports/memory_extractor.py) |
| 显式声明怎么覆盖旧声明？ | [Memory 写入与状态转换](#memory) | [domain/memory.py](src/personalization_core/domain/memory.py) |
| 行为如何变成偏好？ | [Feature 提取](#features)、[计算公式](#aggregation) | [feature_service.py](src/personalization_core/application/feature_service.py) |
| 置信度是什么意思？ | [聚合置信度](#aggregation)、[低置信度建议](#confidence) | [domain/features.py](src/personalization_core/domain/features.py) |
| 用户声明与行为冲突怎么办？ | [Profile 合并](#profile) | [domain/profile.py](src/personalization_core/domain/profile.py) |
| 如何检索并控制上下文预算？ | [Context](#context) | [context_policy.py](src/personalization_core/application/context_policy.py) |
| 用户反馈如何改记忆？ | [Feedback](#feedback) | [feedback_projection_service.py](src/personalization_core/application/feedback_projection_service.py) |
| 怎样重建或历史重放？ | [投影与重放](#replay) | [replay_service.py](src/personalization_core/application/replay_service.py) |
| 异步任务是什么保证？ | [任务与 Worker](#jobs) | [infrastructure/jobs/worker.py](src/personalization_core/infrastructure/jobs/worker.py) |
| 数据隔离、导出和删除怎么做？ | [隔离与隐私](#privacy) | [subject_service.py](src/personalization_core/application/subject_service.py) |
| 怎么评价效果？ | [评测](#evaluation) | [evaluation/metrics.py](src/personalization_core/evaluation/metrics.py) |
| 哪些值得新项目保留？ | [新项目取舍](#new-project) | 先确定调用契约，再决定实现 |

<a id="overview"></a>
## 1. 最小业务图景

Core 管理三件事：**保存事实与声明、从它们形成可解释的用户记忆/偏好、按当前任务提供可用上下文。**

它有两条主要输入链路，以及一条反馈链路：

```mermaid
flowchart TD
    A[调用方行为数据] --> B[Event + Evidence]
    B --> C[FeatureExtractor]
    C --> D[FeatureObservation]
    D --> E[Aggregator + 候选晋升规则]
    E --> F[FeatureState]
    G[调用方确认的用户声明] --> H[显式 Memory + Assertion + Evidence]
    I[ConversationMessage] --> J[注入的 MemoryExtractor]
    J --> K[推断 Memory candidate]
    K --> L[确认策略与状态转换]
    L --> H2[confirmed Memory]
    F --> M[ProfileSnapshot]
    H --> M
    H2 --> M
    F --> N[MemoryConsolidation 候选投影]
    N --> K
    M --> O[ContextBundle]
    H --> O
    H2 --> O
    O --> P[调用方模型 / 排序器 / Agent]
    P --> Q[Trace 与 Feedback Event]
    Q --> B
    Q --> R[明确纠正的原子投影]
    R --> H
```

- **Event 写入成功 ≠ Feature/Profile 已更新。**标准 Engine 会在部分写入事务中同时排入 durable job；Worker 或显式处理入口完成后，派生结果才更新。
- **自然语言提取结果 ≠ 用户正式声明。**模型产物先是 `inferred + candidate`；提取器不能自行授予 `explicit`。
- **Profile ≠ 所有记忆。**Profile 汇总可映射到 `(dimension, value_key)` 的偏好、约束和候选；事实、目标、指令等还可以直接通过 Memory 进入 Context。
- **Context ≠ 最终回答。**Core 输出结构化上下文，调用方决定如何用于模型、推荐或其他业务。
- **可重建 ≠ 任意历史都可精确还原。**Entity、Memory 当前状态及 Provider 非确定性会限制重放，详见 [12](#replay)。

<a id="architecture"></a>
## 2. 架构边界与不能丢的规则

### 2.1 模块职责

| 层 | 职责 | 不应承担的职责 |
| --- | --- | --- |
| `domain/` | 值对象、记录、状态转换、语义规则与领域错误 | SQL、HTTP、具体模型厂商调用 |
| `application/` | 事务内的业务编排、输入校验、投影与合并 | 绕过端口绑定具体外部实现 |
| `ports/` | Repository、UoW、模型、检索、时间、审计等协议 | 具体存储与平台逻辑 |
| `plugins/` | FeatureExtractor / Aggregator 协议、注册表、内置算法 | Bilibili 等平台业务 |
| `infrastructure/` | SQLAlchemy、索引、任务 Worker、可观测性等实现 | 决定用户业务语义 |
| `sdk/`、`api/` | 输入输出适配、生命周期、认证、错误转换 | 独立复制一套业务规则 |
| `evaluation/` | 固定数据集、指标、评测与报告 | 用测试集结果宣称线上效果 |
| `adapters/` | article / bilibili 字段规范化、领域特征插件示例 | 让 Core 反向依赖具体平台 |

### 2.2 跨模块规则

1. 用户数据必须完整携带 `(tenant_id, namespace, subject_id)`；所有引用也要在同一个作用域内重新验证。
2. 保存原始事实和证据，推断结果要能追溯到证据、算法版本与 pipeline 版本。
3. 用户明确表达优先于行为推断；冲突要保留，不能用平均分掩盖。
4. 事实重试用幂等键，可编辑记忆用 revision；两者是不同机制。
5. 事务内的数据库原子性不包含外部索引、模型调用、审计 sink 或提交后的 retention hook。
6. 业务判断、召回相关性、模型自报置信度、校准后的正确率不能混为一个数字。
7. 时间均要求带时区，规范化为 UTC；有效期通常为 `[valid_from, valid_until)`。

**事实来源的准确理解：**行为链路以 Event 为来源；直接 Memory 写入还有 `MemoryAssertion` 和声明 Evidence。不能把全部 Memory 都假定为“只靠行为 Event 就能恢复”。

<a id="models"></a>
## 3. 数据模型与标识体系

### 3.1 作用域、时间与 JSON

来源：[identifiers.py](src/personalization_core/domain/identifiers.py)、[types.py](src/personalization_core/domain/types.py)、[base.py](src/personalization_core/domain/base.py)。

- `TenantId` / `Namespace`：去首尾空白，保留大小写，长度 1–100。
- `SubjectId`：长度 1–200；`SubjectRef` 必须同时包含三项标识。
- `EntityRef`：SubjectRef + `entity_type` + `external_id`。
- `UtcDatetime`：拒绝无时区时间；接收后转换为 UTC。
- JSON 值拒绝不可序列化对象和非有限数值；各入口还有自己的长度/结构限制。
- Pydantic 模型普遍使用严格校验与禁止额外字段。`frozen` 不等于深层不可变：嵌套 dict/list 仍需按只读对象使用。

### 3.2 主要记录

| 对象 | 主要内容 | 业务角色 |
| --- | --- | --- |
| `Subject` | 三项 scope、创建/更新时间、删除状态 | 隔离单元与生命周期入口 |
| `Entity` | 类型、外部 ID、attributes、content、schema version、first/last seen | Event 所指对象的当前信息 |
| `Event` | event_type、source、幂等键、occurred/observed、entity、value、polarity、properties | 追加式事实 |
| `Evidence` | source_type、source_ref、event_id、excerpt、metadata、时间 | 证据与事实的可追溯引用 |
| `MemoryCandidate` | key、kind、content、structured_value、target、polarity、scope、confidence、有效期 | 提取器返回的候选，不能指定 authority |
| `MemoryRecord` | 候选字段 + authority、state、revision、evidence_count、producer/source_feature_keys | 当前记忆投影 |
| `MemoryAssertion` | logical_memory_id、revision、assertion_type、完整 snapshot、actor、reason、Evidence | 追加式声明/转换输入 |
| `MemoryRevision` | Memory 的不可变修订快照与审计信息 | 查修改历史、支持状态恢复 |
| `FeatureObservation` | dimension/value_key、score、polarity、confidence、reliability、Event/Evidence、extractor version | 单次信号 |
| `FeatureState` | 长短期分数、六因素 confidence、计数、证据、有效期、状态、pipeline/aggregator version | 聚合偏好投影 |
| `ProfileSnapshot` | version、status、coverage、preferences、candidates、warnings、source watermark | 用户画像快照 |
| `ContextBundle` | 约束、显式/推断偏好、长短期兴趣、冲突、Memory、证据、metadata/truncation | 任务上下文，通常不作为独立表存储 |
| `ProcessingRun` | operation、运行状态、处理/失败计数、错误码、时间 | 处理过程记录，不是任务队列 |
| `DurableJob` | kind、payload、dedupe、attempt、lease、status、错误码 | 可持久化后台任务 |
| Feedback / Trace | 版本化结构，经 Event 存储 | 反馈与调用摘要，无独立追踪表 |

### 3.3 关键枚举

| 类别 | 值 |
| --- | --- |
| Polarity | `positive`、`neutral`、`negative`、`unknown` |
| MemoryKind | `preference`、`constraint`、`goal`、`fact`、`instruction` |
| MemoryAuthority | `explicit`、`confirmed`、`inferred` |
| MemoryScope | `global`、`use_case`、`topic`、`entity` |
| MemoryState | `candidate`、`active`、`superseded`、`expired`、`deleted` |
| FeatureStateStatus | `candidate`、`established`、`expired` |
| ResolutionType | `explicit_only`、`behavior_only`、`aligned`、`explicit_overrides_behavior`、`unresolved_conflict` |
| FeedbackKind | `shown`、`accepted`、`rejected`、`skipped`、`modified`、`corrected` |
| 置信度建议 | `accept`、`skip`、`degrade`、`request_confirmation`、`retry_stronger_provider` |
| ReplayMode | `dry_run`、`commit_projection` |

`unknown` 表示未确定；`neutral` 表示确定的中性，输入语义上不能互换。内置聚合计数把二者归入零分组，这是计算实现的限制。

<a id="ingestion"></a>
## 4. 输入、字段映射与 Event 写入

来源：[event_service.py](src/personalization_core/application/event_service.py)、[input_mapping.py](src/personalization_core/application/input_mapping.py)、[dto.py](src/personalization_core/application/dto.py)、[events.py](src/personalization_core/domain/events.py)。

### 4.1 三种输入入口

| 输入类型 | 入口 | 调用方负责什么 |
| --- | --- | --- |
| 行为事实 | `events.ingest_event` / `events.ingest_batch` | event_type、source、稳定幂等键、发生时间、对象与业务 properties |
| 已确认的声明 | `memories.add` | 可信来源、记忆内容、槽位、作用域、Evidence；不能把任意模型输出直接当确认声明 |
| 对话候选 | `memories.extract` | 消息角色、原文、时间、evidence_ref，并注入 MemoryExtractor |

字段映射可以降低外部系统构造 Event 的成本；它不是自然语言理解器。现有源码也没有把 `is_memory → 关键词 → positive/negative → JEV` 做成通用主入口。

### 4.2 EventCreate 契约

必填：`event_type`、`source`、`idempotency_key`、`occurred_at`、`schema_version`。

可选：`entity`、`value`、`polarity`（默认 unknown）、`properties`（默认空 dict）。调用时还要提供完整 `subject`；持久化后生成 UUID 与 `observed_at`。

写入步骤：

1. 确认 Subject 存在；不存在可创建，已删除则拒绝。
2. 如引用 Entity，验证作用域一致且对象已存在；Event 输入不会自动替代 `upsert_entity`。
3. 计算 canonical content hash，检查幂等键。
4. 写 Event 和 Evidence。未提供 Evidence 时，生成 `source_type=event`、`source_ref=event:<uuid>` 的默认证据。
5. 调用方 Evidence 的 subject/event_id 由服务绑定为当前事实；保留合法的来源说明、excerpt、metadata。
6. 若注入 JobService 且本次为新 Event，同一事务排入 `feature.process_event`。
7. 显式 commit；提交后的审计、保留策略 hook 与数据库事务不是一个原子单元。

### 4.3 幂等与批量语义

幂等范围是 `(subject, source, idempotency_key)`。

```text
canonical_event_content =
  event_type + entity + value + polarity + properties + occurred_at + schema_version
content_hash = SHA256(排序键、紧凑 JSON、规范化 UTC 时间)

同一幂等键 + 同一 hash → 返回已有 Event，status=replayed
同一幂等键 + 不同 hash → IdempotencyConflictError
```

- hash 不包含新传入的 Evidence；不能靠同一 Event 重试任意修订证据或正文。
- `source` / 幂等键通过唯一性范围参与身份判定，不属于上述内容 hash 字段。
- 重试必须复用原来的 occurred_at，不能每次 `now()`；properties 或 polarity 变化也会产生冲突。
- replay 不重复排入新事实的处理任务。
- 唯一键竞争会再次读取并判断已有记录，不能简单当成所有数据库错误都可忽略。
- `ATOMIC` 批量模式在一个事务里处理，失败整体回滚。
- `BEST_EFFORT` 按项事务处理，返回逐项状态与 created/replayed/failed 计数；它针对预期领域错误处理，不承诺吞掉所有程序错误。

### 4.4 Entity 与 Evidence

- `upsert_entity` 的已有对象更新会替换本次提供的 attributes/content/schema 信息，并更新 last_seen/hash；不是通用 JSON patch merge。first_seen 保留。
- Entity 是当前对象表示，没有通用历史版本。重建时读取的是当前 Entity。
- Evidence 身份范围是 `(subject, source_type, source_ref)`；excerpt 上限 2000 字符。
- Evidence 是“为什么有这个结果”的引用，不代表系统已经验证了文字确实支持那个推断。

### 4.5 声明式字段映射

`InputMappingConfig` + `InputMappingRule` + `SubjectScopeMapping`：

- 使用安全 dict 路径读取，路径最多 5 段；不执行任意表达式、脚本或 `eval`。
- 规则选择 path 或 constant，并可指定类型转换、required/default；同一 target 不可重复。
- 目标字段有白名单，映射后继续构造并验证领域模型。
- tenant 不能从不可信 payload 任意指定；scope 要由固定配置/可信调用方绑定，payload scope 必须与调用 scope 对齐。
- `map_input(subject, payload, config)` 验证调用方 SubjectRef，返回 EventIngestionInput；后续仍经过正常 EventService 校验，不创建或切换 Subject。
- 配置允许描述部分 EntityCreate 目标，但当前执行器只接受 entity_type/external_id 形成 EntityRef；attributes/content_text/schema_version 等需要单独 upsert，不能因为出现在配置白名单就认为能够一起落库。
- `GenericEventAdapter` 是外部适配协议，适配本身不意味着已经落库。

<a id="memory"></a>
## 5. Memory：声明、槽位、修订与状态

来源：[domain/memory.py](src/personalization_core/domain/memory.py)、[memory_service.py](src/personalization_core/application/memory_service.py)、[memory_projection_service.py](src/personalization_core/application/memory_projection_service.py)。

### 5.1 内容和作用域

- `key` 是调用方定义的逻辑键；槽位为 `(key, scope, scope_value)`，并处于一个 subject 下。
- `content` 保留可读断言；`structured_value` 可放结构化补充；`target=(dimension, value_key)` 用于接入偏好合并。
- `global` 必须没有 scope_value；use_case/topic/entity 必须有非空 scope_value。
- 有效期不改变业务事实本身，决定该记录在某个时点是否适用。
- 生产者 `producer_name/version`、`source_feature_keys` 用于推断投影溯源；不能据此升级为显式声明。

### 5.2 显式写入

`create_explicit_memory` 创建 `explicit + active + revision=1`。`MemoryService.add_memory_in_uow` 查当前 ACTIVE 同槽记录：

| 情形 | 行为 |
| --- | --- |
| 无 active 同槽记录 | 创建新 Memory，声明 Evidence、Assertion、Revision 与证据关联 |
| 同槽 content 相同 | 复用记录，绑定新 Evidence、更新证据计数；并非自动覆盖所有其他字段 |
| 同槽 content 改变 | 创建新显式 Memory，把旧记录 supersede，保留两者与相关修订/证据 |

有 JobService 时，同一事务排入 Profile 重建。这里的“相同”主要按槽位与 content 判断；不要假定它等价于语义完全相同，或 structured_value / polarity 的所有差异都自动处理。

### 5.3 修改与乐观锁

`patch` 必须提供 `expected_revision`：

1. 读取本作用域 Memory。
2. 校验 expected_revision；不匹配为 RevisionConflict。
3. 只接受允许修改的字段，重新校验 scope、target、内容与有效期。
4. 传入可修改字段时 revision + 1，追加 Assertion/Revision，保存 Evidence 关联并触发后续任务；当前不是按字段值完全相等自动跳过。
5. 空修改返回原记录。

修订号保护并发；不会自动替调用方解决内容冲突。

### 5.4 状态转换

| 操作 | 主要规则 |
| --- | --- |
| inferred 创建 | `inferred + candidate + revision=1` |
| confirm | 候选推断通过 confirmation policy 后成为 `confirmed + active` |
| supersede | 旧 Memory 进入 superseded；新记录和槽位必须满足规则，推断不能替换显式声明 |
| expire | 通过领域校验后进入 expired，保留内容与历史 |
| delete | 软删除为 deleted，设置 deleted_at，保留修订 |
| restore | 从删除前修订取得可恢复的状态，增加 revision；不是任意历史内容回滚接口 |

状态转换均通过领域函数检查允许的来源状态、revision 与保护规则，并记录 transition/revision。数据库还保护 active 槽位唯一性。完整边界以 `confirm_memory`、`supersede_memory`、`expire_memory`、`soft_delete_memory`、`restore_memory` 为准。

默认确认策略要求 evidence_count ≥ 1 且 confidence ≥ 0.5；这只是准入规则，**不等于用户实际点过确认，也不等于置信度已经校准**。新项目应先定义 `confirmed` 究竟表示人工确认还是系统接受。

### 5.5 查询口径

- 默认 Memory list/search 包含 candidate、active、superseded、expired，排除 deleted；不是只返回可用记忆。
- Context 的有效性判断另行要求 active、未删除且位于有效期内。
- 普通结构化 search 不接自然语言 query 做语义召回；混合检索见 Context。
- Revision/Assertion 历史可通过对应 Repository / 导出路径读取；不能假定每个 SDK 操作组都提供修订历史查询。

<a id="extraction"></a>
## 6. 对话提取与输入失真

### 6.1 现有提取流程

来源：[ports/memory_extractor.py](src/personalization_core/ports/memory_extractor.py)、[memory_service.py](src/personalization_core/application/memory_service.py)。

```text
ConversationMessage[]
  role + content + occurred_at + evidence_ref + metadata
    ↓ 注入 MemoryExtractor(name, version)
MemoryExtraction[]
  MemoryCandidate + evidence_ref + evidence_quote
    ↓ 校验引用、原文子串、内容过滤与槽位合并
conversation Evidence + inferred candidate + Assertion/Revision
```

- 未注入提取器时不能凭空调用自然语言提取；仓库没有默认生产 LLM 厂商实现。
- 输入消息 evidence_ref 不可重复；产物必须指向输入消息，evidence_quote 必须是对应原文的子串。
- Provider 超时、网络异常与非法响应转换成稳定的领域错误。
- 校验完候选后，写入过程在一个数据库事务内完成。
- `MemoryContentFilter` 默认 `AllowAllMemoryContentFilter`；`MemoryMergeStrategy` 默认不做语义相似合并，精确槽位由服务判断。
- 已有 inferred candidate 可合并证据并提高 confidence；不会自动把 content、polarity、target 替换为新候选字段。
- 显式 active Memory 不会被提取结果覆盖；返回状态可区分 created / merged / reused。
- 默认角色字段只是字符串；没有自动实现“只允许用户本人、禁止助手建议、区分引用与转述”的完整语义规则。

`DeterministicMemoryExtractor` 只是按预设 evidence_ref 返回候选的无网络实现，适合测试/本地固定样本，不是通用语言理解模型。

### 6.2 证据校验的真实强度

quote 在原文中，只证明“引用没有凭空编造”；不能证明“候选断言被原文蕴含”。例如取到「Firefox」子串，依然不能证明用户讨厌 Firefox。

现有系统保留 content / structured_value / Evidence，为改善语义留下位置，但没有专门的比较关系模型、否定范围解析器、说话者归因器或语义蕴含裁判。

<a id="semantic-loss"></a>
### 6.3 `google: positive` / `firefox: negative` 为什么失真

以「在这个任务里，比起 Firefox，我更喜欢 Google」为例：

| 原句包含的信息 | 独立 polarity 的损失 |
| --- | --- |
| 两个对象之间的相对偏好 | “A 优于 B”被误读成“A 喜欢，B 讨厌” |
| `在这个任务里` | 局部选择被扩大为全局偏好 |
| `Google` 的指代可能不清楚 | 被擅自归一成 Chrome / 搜索引擎 / 公司 |
| 说话者、时间、原句 | 无法分辨用户声明、引用、假设或过期偏好 |

**新项目建议，尚非旧 Core 实现：**先保留完整断言，再选择能安全使用的派生标签。比较应存关系，不强制拆成正负分。

```json
{
  "assertion_type": "relative_preference",
  "subject_role": "user",
  "preferred": {"surface": "Google", "canonical_id": null},
  "alternative": {"surface": "Firefox", "canonical_id": "firefox"},
  "scope": {"type": "use_case", "value": "当前任务，待具体确认"},
  "claim": "在当前任务中，相比 Firefox 更偏好 Google",
  "evidence_ref": "message:example",
  "evidence_quote": "在这个任务里，比起 Firefox，我更喜欢 Google",
  "requires_clarification": ["Google 的具体指代", "任务范围"]
}
```

这是建议的数据契约示意，不是能直接传给当前 MemoryCreateInput 的完整输入。当前可用 content / structured_value 暂存关系，但旧 Profile 的独立 value_key 聚合不会自动理解这段关系。

可安全派生：「这次任务选择 Google 胜过 Firefox」。不可仅据此派生：「Firefox 是负面偏好」。不确定对象先保留 surface 与未知 canonical_id，不自行补全。

### 6.4 新输入契约优先考虑的参数

| 优先级 | 参数 | 原因 |
| --- | --- | --- |
| 必需 | scope 三元组、source、稳定输入 ID、occurred_at、原始内容 | 隔离、重试、追溯 |
| 必需 | speaker / role、证据引用、断言类型、适用范围 | 防止助手输出和相对偏好被错误记为用户长期事实 |
| 必需 | schema / extractor version、处理结果状态 | 允许解释、比较和重建 |
| 视场景 | canonical entity、否定/条件/比较关系、有效期 | 保留关系与语境，避免过度归一 |
| 可后置 | 模型 confidence、importance、长期/短期分类 | 不应让这几个数字代替事实语义与准入规则 |

这些参数应尽量由系统派生或填默认值，调用方只提供它真正知道的事实。外部调用成本也是新项目的核心设计约束。

<a id="features"></a>
## 7. Feature：行为提取、幂等与候选晋升

来源：[feature_service.py](src/personalization_core/application/feature_service.py)、[contracts.py](src/personalization_core/plugins/contracts.py)、[registry.py](src/personalization_core/plugins/registry.py)、[inference_policy.py](src/personalization_core/application/inference_policy.py)。

### 7.1 提取流程

1. 创建 `ProcessingRun`；运行开始记录可以先独立提交。
2. 读取当前作用域 Event、当前 Entity 和 Event Evidence；缺证据或跨作用域则失败。
3. 按 pipeline 选择支持该 event_type 的 FeatureExtractor，调用 `extract(event, entity)`。
4. 对每个 draft 做严格模型校验，附 Event/Evidence、extractor name/version 与创建时间。
5. 幂等保存 Observation；对受影响 dimension 聚合并更新 FeatureState。
6. 成功更新 ProcessingRun；可按参数排入 Memory consolidation / Profile rebuild 等 follow-up。
7. 失败时回滚当前事务，再尝试保存失败运行记录。

当前实现从 Event 的证据列表取第一个 Evidence 绑定 Observation；不是每个 draft 都能独立选择多个原文引用。

### 7.2 Observation 的规则

身份键：`(source_event_id, dimension, value_key, extractor_name, extractor_version)`。

- score ∈ [-1, 1]，confidence / source_reliability ∈ [0, 1]。
- positive 要求非负 score；negative 要求非正 score；neutral / unknown 要求 score=0。
- valid_from 不早于 occurred_at；valid_until 必须晚于有效起点。
- 同一个版本对同一 Event 的同一 feature identity 不会重复累积。
- 更改提取算法却不升级版本会复用已有 Observation，而不是自动纠正旧结果。
- 这个 identity 不支持同一 Event、同一 extractor 版本对同一 dimension/value_key 输出多个独立断言；需要提前合并或设计不同标识。

### 7.3 Pipeline 与插件注册

`InferencePipelineConfig` 包含 name/version、extractor refs、aggregator refs 和 promotion policy。默认 pipeline 为 `default@0.3.0`；默认聚合器为 `frequency@2.0` 与 `recency_decay@2.0`。

- 插件按精确 name/version 选择；聚合器可用 dimension `*` 作为通用实现。
- pipeline 中重复插件引用被拒绝，未知版本不能静默换成最新版本。
- 当前服务兼容未显式指定 pipeline 的 legacy 路径；新项目可直接删除这类兼容分支。
- 默认配置的 extractor 列表为空；没有注册并选中适用的领域提取器，Event 可以成功入库而不产生偏好。

### 7.4 处理与重建入口的区别

| 入口 | 当前行为 |
| --- | --- |
| `process_event` | 一条 Event 提取并更新受影响维度 |
| `process_pending(limit)` | 读取 Event 第一页，逐项事务处理；不是持久化游标式消费队列，已有 Observation 靠幂等复用 |
| `rebuild_dimension` | 主要从已有 Observation 重算一个维度 |
| `rebuild(as_of, pipeline, dimension)` | 分页遍历 Event，运行提取，聚合指定 pipeline 并替换该范围的 States |

`process_pending` 的 limit 为 1–200。大量 Event 不能只靠反复处理第一页保证完整消费，应使用 durable jobs 或显式全量 rebuild。

全量 rebuild 保留 Event 和 Observation；替换的是目标 pipeline / dimension 的 FeatureState。传入 as_of 控制聚合有效性，但当前提取循环仍读取全部 Event；不能宣称它只读取历史截止时间之前的事实。

### 7.5 Candidate → Established

来源：[feature_governance.py](src/personalization_core/application/feature_governance.py)。默认门槛：

```text
min_evidence_count = 3
min_overall_confidence = 0.6
min_consistency = 0.6

已到 valid_until → expired
尚未 valid_from / 证据不足 / overall 太低 / consistency 太低 → candidate
没有失败原因 → established
```

这是 FeatureState 的晋升，与 Memory confirm 是两套规则。一个高模型 confidence 不能单独绕过其他门槛。

<a id="aggregation"></a>
## 8. 聚合算法与置信度公式

来源：[frequency.py](src/personalization_core/plugins/builtins/frequency.py)、[recency.py](src/personalization_core/plugins/builtins/recency.py)、[features.py](src/personalization_core/domain/features.py)。

### 8.1 有效观测与共同定义

只聚合同一 dimension/value_key，且在 as_of 已发生、已生效、未过期的观测。

```text
c_i = signed_score_i × source_reliability_i × model_confidence_i
n = 有效 Observation 数量
counts = (positive 数量, negative 数量, 其余零分组数量)
consistency = max(counts) / n
evidence_sufficiency = min(1, n / 5)
```

`evidence_count` 是 Observation 数量；`evidence_ids` 列表则去重。**三条来自同一个来源的观测不一定是三份独立证据。**

六个置信度因素：source_reliability、behavior_strength、evidence_sufficiency、temporal_freshness、model_confidence、consistency。overall 是六者算术平均，FeatureState.confidence 必须与 overall 相同。

### 8.2 frequency@2.0

```text
long_term_score = mean(所有有效 c_i)
short_term_score = mean(按 occurred_at/UUID 排序的最近 recent_count 个 c_i)
recent_count 默认 10

source_reliability = mean(reliability_i)
behavior_strength = mean(abs(score_i))
evidence_sufficiency = min(1, n / 5)
temporal_freshness = 1
model_confidence = mean(confidence_i)
consistency = max(counts) / n
overall = mean(上面六因素)
```

frequency 的短期是最近 N 条，不是固定天数；不会按时间衰减。

### 8.3 recency_decay@2.0

```text
age_i = max(0, as_of - occurred_at_i)
w_i(h) = 2 ** (-age_i / half_life_h)

score_h = sum(w_i(h) × c_i) / sum(w_i(h))
short_half_life 默认 7 天
long_half_life 默认 30 天

temporal_freshness = mean(原始 long-term w_i)
behavior_strength = long-term 时间权重下 abs(score_i) 的加权平均
其余因素沿用共同定义或原始平均，overall 仍为六因素平均
```

实现通过指数最大值平移避免所有权重下溢，保持加权平均的比例。

**容易误解的点：**若只有一条观测，分子分母权重抵消，其 score 不会随着年龄趋于零；下降的是 freshness 及综合 confidence。这个算法不是直接的“偏好强度乘衰减”，新项目要按产品语义选择。

### 8.4 这些数字的限制

- 六因素平均是版本化工程启发式，不是“结果有 80% 概率正确”。
- reliability 默认 1，需要调用方/插件定义可信来源，不会自动鉴别数据质量。
- unknown 与 neutral 在计数一致性里合并，多个未知零分也可能提高 consistency。
- latest observation 的 `value` 用作状态结构化值；不是结构化字段的语义融合。
- 平均分可能抵消正负证据，计数和证据引用必须一起保留。
- 实际正确率要用独立标注数据校准，不能只调几个门槛就宣称解决。

<a id="profile"></a>
## 9. Profile：合并声明、行为与冲突

来源：[profile_service.py](src/personalization_core/application/profile_service.py)、[domain/profile.py](src/personalization_core/domain/profile.py)。

### 9.1 输入与选择

Profile refresh 读取当前作用域的 Memory、FeatureState、Event、ProcessingRun，构建下一个版本：

- 正式 Memory 必须有效、有 target、有 Evidence，kind 为 preference/constraint，authority 为 explicit/confirmed。
- 适用范围先过滤，再按 entity > topic > use_case > global、authority、更新时间、UUID 选择同 target 的声明。
- 正式 Feature 选择 established；兼容 legacy `0.2.0` 的 candidate 状态也有正式准入分支。
- 同一 target 的多个 Feature 按 confidence、长短期 score 绝对值、算法标识稳定选择；不是自动把多个 pipeline 分数再平均。
- inferred candidate Memory 与 candidate Feature 进入单独的 `candidates`，不会直接成为正式偏好。

### 9.2 解析结果

| 输入情况 | resolution | 生效规则 |
| --- | --- | --- |
| 只有声明 | explicit_only | 按声明 polarity 与 confidence |
| 只有行为 | behavior_only | 按 Feature 分数与置信度 |
| 二者方向一致 | aligned | 保留声明和行为来源 |
| 二者方向相反 | explicit_overrides_behavior | 声明优先，同时返回 Conflict |
| 无法可靠决定 | unresolved_conflict | 保留不确定性与来源，不默默选一边 |

行为不能覆盖用户明确表达；冲突保留 Memory IDs、Feature key、Evidence refs、confidence factors、algorithm/pipeline version。实体关系比较还没有接入这套独立偏好解析。

**当前细节：**声明 + 行为的 pair 解析可按 horizon 选长/短期；只有行为的 `_resolve_behavior_only` 使用 long_term_score。不能假设所有 Profile 分支都遵循同一 horizon。

同 target 的多个声明选择一个作为有效声明，但引用列表可能包含多个候选声明的 Memory/Evidence；不能把“所有引用”理解成“每条都支持最后方向”。

### 9.3 版本、摘要与覆盖率

- snapshot 是不可变版本；semantic digest 忽略 ID/version/generated_at，包含 scope、状态、算法、watermark、coverage、偏好、候选与 warnings。
- 语义摘要未变时 refresh 可返回旧 snapshot；`force_new_snapshot` 才强制新版本。
- ProfileDiff 可比较添加、移除以及 polarity/confidence/resolution/evidence 等变化。
- 当前状态构建主要产生 empty / complete / partial；枚举里存在 stale/failed 不代表每个分支都已实现对应判定。
- coverage 从 ProcessingRun 计数累加并封顶，不是对 distinct Event ID 的准确处理水位。重试可重复计数；rebuild run 也不能简单当作同一覆盖口径。
- `complete` 表示这套计数口径达到当前事件数，不等于语义完整或预测正确。
- 候选 Memory 构建分支没有复用正式 Memory 的 scope 匹配过滤；使用候选做业务决策前需再次校验适用范围。

<a id="context"></a>
## 10. Context：召回、约束、证据闭包与预算

来源：[context_service.py](src/personalization_core/application/context_service.py)、[context_policy.py](src/personalization_core/application/context_policy.py)、[domain/context.py](src/personalization_core/domain/context.py)。

### 10.1 请求

`ContextRequest`：subject 必填；query、use_case、topic、entity、as_of、token_budget、recent_limit、long_term_limit、include_inferred、policy_version 可选。

- query 上限 4000 字符；use_case/topic/entity 上限 200。
- token_budget 范围 1–1,000,000；默认最近/长期数量分别为 5 / 10。
- 默认 include_inferred=false；默认 policy 为 `context-policy-2.0`，未知策略版本被拒绝。
- 请求的 scope 是 Memory 适用条件，不是租户隔离的替代品。

### 10.2 召回链路

```text
校验 Subject → 读取有效 active Memory → scope/time 过滤
   → 结构化候选 + 全文候选 + 可选向量候选
   → 从权威 Repository 重新加载命中并校验 scope/state
   → 可选 reranker
   → 读取适用的 Profile / Feature
   → ContextPolicy 组装各 section、冲突和证据
   → 预算截断、完整结构成本复算、metadata 与审计
```

- MemoryService.search 主要是结构化过滤与分页；混合召回由 ContextService 编排。
- 结构化 score 基于 authority；全文/向量命中加入召回来源，候选得分按实现合并，不是通用可调 RRF 框架。
- 提供 query 与检索能力时，普通记忆需要满足相应召回条件；硬约束不因 query 不匹配而消失。
- 当前 resolve 会 upsert 有效 Memory 到全文索引；配置 Embedder + VectorIndex 时会对相应文档建向量并嵌入 query。可能有重复模型成本与外部写副作用。
- 向量命中需有合法分数与版本；索引命中不直接绕过数据库 authority 与 scope 验证。
- reranker 失败会回退原排序；Embedding 等其他 Provider 失败走对应错误映射，不能统称所有 Provider 都自动降级。
- Profile 选择生成时间不晚于 as_of 的快照；as_of 不会自动恢复所有历史对象状态。

### 10.3 硬约束与输出

硬约束 Memory：**explicit/confirmed 的 constraint 或 instruction**。不是所有 negative preference 都被直接当成不可违背的硬约束。

主要七类输出：hard_constraints、explicit_preferences、inferred_preferences、recent_interests、long_term_interests、conflicts、memories，并带结构化表示、来源与 metadata。

- include_inferred 控制推断偏好/兴趣等输出，不意味着把 candidate Memory 当 active 提取出来。
- global Memory 普遍适用；其他 scope 必须与请求对应字段匹配。
- 只输出在作用域、时间与证据闭包上可使用的冲突；冲突关联 Memory/Evidence 不能缺失或越界。
- 决定最终回答、排序、推荐、工具动作的是调用方。
- `ContextAnalysisInput` 仅把 ContextBundle 与调用方 CandidateSet 配成一个 DTO。它不会自动执行最终模型，也不会自动把候选正文写入记忆。

### 10.4 Token 预算

标准 Engine 默认注入 `Utf8CharEstimator@1.0`：按 UTF-8 字节长度除以 4 向上取整，加入 item/bundle envelope 成本，计入字段、结构化值、证据引用和 metadata。它是估算器，不是某个模型的真实 tokenizer。

- 硬约束与冲突是 mandatory，必要时保留并标明超预算。
- 其他 section 按政策优先级与稳定排序选择，截断原因和计数必须返回。
- 组装后复算整个可序列化结构的成本，避免只计算 content 文本。
- token_budget 不是保证 mandatory 内容一定塞得下的承诺。
- 直接构造服务且不注入 estimator 时，还有按字符长度估计 Memory 的旧兼容路径；新项目宜保留单一预算口径。

### 10.5 元数据与可解释性

返回 resolver/policy version、as_of/generated_at、请求摘要、Profile 引用、索引版本、来源计数、截断与缺失提示。query 使用摘要避免直接落入日志元数据，但业务输入本身仍由调用方和 Provider 处理。

`context.explain` 可解释一个 dimension/value_key 的声明、行为、证据和冲突；不是自由形式的模型理由生成器。

<a id="confidence"></a>
## 11. 低置信度决策建议

来源：[application/confidence_policy.py](src/personalization_core/application/confidence_policy.py)、[domain/confidence_policy.py](src/personalization_core/domain/confidence_policy.py)。

这是纯规则决策，依据 Evidence、scope、显式冲突、confidence 是否存在/是否校准、策略阈值输出 accept / skip / degrade / request_confirmation / retry_stronger_provider。

- 优先处理缺证据、范围不符、显式冲突等原因，不能仅看一个高分。
- calibrated 标记来自外部已知条件；规则不会自己做校准。
- “request_confirmation”是给调用方的建议；没有自动弹 UI 或收集用户确认。
- “retry_stronger_provider”不自动调用更强模型，也不保证调用后更正确。
- 阈值随任务、来源与错误代价选择，不应冻结成跨领域通用正确率门槛。

<a id="replay"></a>
## 12. Memory 投影、Consolidation 与 Replay

### 12.1 MemoryAssertion 投影

来源：[memory_projection_service.py](src/personalization_core/application/memory_projection_service.py)。

- 声明/修订保存 Memory snapshot、revision、actor/reason 和 Evidence，按 logical_memory_id 形成追加历史。
- rebuild 选择 occurred_at 不晚于 as_of 的 Assertions，按 revision / 时间 / ID 排序。
- 仅应用符合递增条件的修订；当前更高 revision 不会为了较早 as_of 自动回退。
- 对没有 Assertion 的旧记录可以导入 baseline；导入时点不是原始历史的替代品。
- 当前现有 Memory 读取存在单页 200 条限制；不能据接口名字推断它能完整重建任意数量的数据。
- 返回的 applied_revision_count 按选中 Assertion 数量计算，不是逐笔实际写入计数；相同结果重跑也可能返回非零。

它提供声明投影基础，但还不是完整双时间模型或任意历史恢复系统。

### 12.2 Feature → Memory consolidation

`MemoryConsolidationService` 根据目标 pipeline 的 established FeatureState 形成 inferred candidate，记录 producer name/version 和 source Feature keys。

- 保护 explicit/confirmed Memory。
- 更新或失效推断候选，保留 Evidence 与修订；现有候选查询没有按 producer/pipeline 过滤，按 target 构建 by_key，因此不能保证只更新/失效当前管线产物。
- established Feature 不会因此直接变成 confirmed Memory。
- 当前实现也存在读取现有 Memory 的单页 200 条边界，迁移前应补齐分页与 pipeline 隔离验收。
- [memory_consolidation_service.py](src/personalization_core/application/memory_consolidation_service.py) 是入口重导出，主要实现位于 memory_projection_service.py，避免找错文件。

### 12.3 ReplayService

来源：[replay_service.py](src/personalization_core/application/replay_service.py)、[domain/replay.py](src/personalization_core/domain/replay.py)。

请求指定 pipeline/version、context_policy/version、as_of、时间范围、dimensions、mode，以及可选 ContextRequest；默认 dry_run。

| 模式 | 行为 |
| --- | --- |
| dry_run | 要求隔离 replay store factory，复制可用事实到隔离存储，运行 Feature / Profile / 可选 Context，输出报告 |
| commit_projection | 使用生产投影入口更新派生结果；阶段是各自事务，不是全流程一次原子提交 |

报告包含输入范围、版本、阶段计数、摘要/digest、差异与错误，不以正文 dump 代替解释。

**当前重放限制必须保留：**

1. Entity 读取当前版本，不能还原历史 metadata。
2. Memory 源选择基于当前 active 记录；之后被 supersede/delete 的历史声明可能缺失。
3. Memory 在 as_of 后被修改时可报 HISTORY_UNAVAILABLE，而不是凭空重建那个时间的内容。
4. 当前 MemoryAssertion rebuild 不会把高 revision 回退，不等于任意时点历史快照。
5. commit_projection 使用 live rebuild；请求范围与输入报告不能自动视为生产 rebuild 已严格使用相同事件子集。
6. 不传 ContextRequest 时，Context policy 版本不是同样完整的执行验证路径。
7. 模型提取有外部非确定性；只冻结 pipeline 版本不够，还要冻结事实、Entity 版本、Provider 输入/输出或确定性实现。
8. ReplayService 是独立应用编排，不能假定当前每个 SDK/HTTP 客户端都有完整公开入口。

<a id="feedback"></a>
## 13. Feedback：事实记录与明确纠正

来源：[feedback.py](src/personalization_core/domain/feedback.py)、[feedback_service.py](src/personalization_core/application/feedback_service.py)、[feedback_projection_service.py](src/personalization_core/application/feedback_projection_service.py)。

### 13.1 反馈事实

反馈作为 `feedback.recorded` Event 保存，schema `feedback-1.0`，kind 包含 shown / accepted / rejected / skipped / modified / corrected。

- 可附 decision_id、trace_id、target_type/id、发生时间和有限 metadata。
- target_type/id 成对出现；引用要在当前 SubjectRef 校验。
- trace_id 是 Event UUID 引用口径；不要与任意外部字符串 trace_id 混用。当前部分校验着重存在性与 scope，不能假定所有入口都强制对方一定是某种 Trace Event。
- metadata 最多 16 个简单字段，key 最长 40 字符，字符串 value 最长 120 字符；properties 最大 8 KiB，change.value 字符串最长 512 字符，不用于塞原始 prompt/answer。
- change.polarity 仅允许 positive / negative / unknown；不接受 neutral。
- 未显式给幂等键时按固定反馈身份字段派生；change/metadata 不属于相同的身份字段组合，重用身份但改变内容仍会由 Event hash 报冲突。

### 13.2 明确纠正的投影

`FeedbackService` 本身主要记录事实。标准 `engine.feedback.record_feedback` 遇到 payload.change 时走 `FeedbackProjectionService`：

```text
同一 UoW：Feedback Event + Evidence
             + 明确 change 对应的 explicit Memory / supersession / revision
             + 后续任务
成功一起提交，失败一起回滚
```

- change 仅适用于 modified/corrected，并要明确 dimension/value_key、操作、值、polarity 等。
- 构造的 Memory key 类似 `explicit:<dimension>:<value_key>`，global preference，用户纠正 actor，confidence=1；这是权威写入口径，不是测量所得概率。
- accepted/rejected/skipped 没有结构化纠正时，不自动解释成“长期喜欢/讨厌目标”。
- clear / negate 等操作首先作为明确 change 结构保存；不能把每个名称直接等同于删除 Memory 的生命周期动作。
- 当前纠正 content 由 assertion 类型和坐标构造，不包含 value/polarity 的完整差异；同类型、同坐标的新 value/polarity 可能被 Memory 的相同 content 复用分支保留为旧值。不能把“Feedback 已写入”当作“所有纠正字段都已生效”。
- 业务是否要把一般反馈再变成行为信号，由 FeatureExtractor 定义。

<a id="traces"></a>
## 14. Trace、审计与可观测性

来源：[domain/traces.py](src/personalization_core/domain/traces.py)、[trace_service.py](src/personalization_core/application/trace_service.py)、[infrastructure/observability/](src/personalization_core/infrastructure/observability)。

### 14.1 调用追踪

- ContextUsageTrace 写为 `trace.context_usage` Event：Context 摘要/版本、使用的 Memory/Feature/Evidence 引用、决策关联和有限 metadata。
- ProviderExecutionTrace 写为 `trace.provider_execution` Event：Provider name/version、输入契约/摘要、执行状态、输出摘要、延迟、用量等。
- 返回或查询的 Event UUID 是 Core 的事实标识；Trace payload 自己的 trace_id 需要调用方明确关联方式。
- 验证作用域与引用、合法 hash/数值/版本、允许的 metadata；不自动保存 prompt、原始回答或候选正文。
- typed trace 没有正文，并不代表通用 Event.properties 永远无法承载正文；两种入口的限制要分别理解。

### 14.2 审计、日志与指标

- AuditSink 保存关键操作的 scope、对象、动作及受控 metadata。
- Logging sanitizer 递归过滤敏感字段名，降低 content/query/excerpt、凭证等进入日志的风险。
- metrics 聚合 Provider 调用、队列、处理与检索表现；以摘要处理作用域标识，避免直接暴露正文。
- 这些主要是结构与字段规则，不是任意 JSON 文本的语义隐私识别器；换一个普通字段名仍可能装入敏感数据。
- 提交后审计或索引失败可出现“调用报错但事实已持久化”；恢复时先查幂等结果和外部副作用。

<a id="jobs"></a>
## 15. Durable Job、Worker 与最终一致性

来源：[domain/jobs.py](src/personalization_core/domain/jobs.py)、[job_service.py](src/personalization_core/application/job_service.py)、[handlers.py](src/personalization_core/infrastructure/jobs/handlers.py)、[worker.py](src/personalization_core/infrastructure/jobs/worker.py)、[job_queue.py](src/personalization_core/infrastructure/persistence/job_queue.py)。

Job kind：`feature.process_event`、`feature.rebuild_subject`、`profile.rebuild`、`memory.consolidate`。

```text
pending → running → succeeded
                 → retry_scheduled → running
                 → dead_letter
租约过期的 running 可以被其他 Worker 回收
```

- 入队与触发它的事实写入可以共用数据库事务，避免“事实成功而任务完全没排入”的窗口。
- Job identity 绑定 subject、kind、pipeline 与规范化 payload digest，防止重复请求无界堆积。
- 当前 SQLAlchemy 去重包含已完成/失败终态，重复 payload 会返回旧 Job；Profile/Consolidation follow-up 常用固定 payload（如 as_of=null），旧任务完成后新事实可能不产生新的 follow-up。新项目需要区分“活跃任务合并”与“终态任务重用”，不能直接复制成永久去重。
- payload 要合法有限 JSON，有 16 KiB 大小限制；标准 handler 使用 ID/时间/版本，不传整个用户正文。通用 JSON 大小限制本身不是正文敏感字段识别器。
- claim 返回 owner、lease token 与 expiry；heartbeat / complete / fail 检查租约，防止旧 Worker 越权完成新租约。
- 默认 max_attempts=3；重试延迟实际公式为 `min(300, 2 ** min(attempts - 1, 8))` 秒，按公式上限为 256 秒。
- 可重试错误与永久错误分类；未知 pipeline/plugin/version 等不能反复当临时网络错误重试。
- 保证是至少一次执行；handler 必须幂等，不能假定恰好一次。
- claim、handler 业务提交、job completion 是不同事务；业务成功后确认丢失会重跑。
- 没有运行 Worker 或手动 drain 时，pending job 不会自己完成；本地脚本/Server 的启动行为要分别检查。
- `ProcessingRun` 记录“处理了什么与结果”；`DurableJob` 记录“还有什么需要执行”。

新项目若起步采用同步处理，仍应把“事实已写入”“推断完成”“Context 就绪”作为不同结果状态，不要将整个链路用单一布尔 success 隐藏。

<a id="persistence"></a>
## 16. Repository、事务、索引与迁移

来源：[ports/repositories.py](src/personalization_core/ports/repositories.py)、[ports/unit_of_work.py](src/personalization_core/ports/unit_of_work.py)、[sqlalchemy_uow.py](src/personalization_core/infrastructure/persistence/sqlalchemy_uow.py)、[sqlalchemy_models.py](src/personalization_core/infrastructure/persistence/sqlalchemy_models.py)。

### 16.1 事务

- UoW 在进入时建立 session 与各 Repository；业务服务显式 commit。
- 异常或退出时没有 commit，则 rollback 并关闭 session。
- Repository 通过 Subject 的内部主键关联各记录，对外仍保持完整 scope。
- 同一个业务可通过 `*_in_uow` 复用调用者事务，例如 Feedback + Memory 的原子写入。
- Provider 请求与外部 FullText/VectorIndex 不能由关系数据库 rollback 自动撤销。

### 16.2 重要唯一性与分页

Event 的 scope/source/idempotency、Entity 的 scope/type/external ID、Evidence 的 scope/source identity、ACTIVE Memory 的槽位、Observation identity、Profile scope/version、MemoryAssertion logical ID/revision 和 Job dedupe 均有对应持久化约束。

FeatureState 的身份还包括 pipeline 与 aggregator 版本；迁移时不能只按 dimension/value_key 存一条而丢掉生产者。

公共列表常用 Page(limit, offset)；完整扫描要循环翻页。单页 200 条返回不等于全量数据，特别留意 Memory 投影、consolidation 与旧处理入口。

### 16.3 索引

FullTextSearch / VectorIndex 是可替换端口，有内存、空实现等基础实现；索引是派生数据，权威记录仍在 Repository。检索返回后重新验证 ID/state/scope。

单纯删数据库不保证删干净外部索引；purge 的外部步骤与失败恢复见下一节。

### 16.4 迁移和 Embedded 初始化

- 当前迁移从 `0001_initial` 到 `0006_profile_candidates`，保存隐私审计、推断溯源、任务与候选等结构演进。
- 已发布迁移不可原地改；新结构增加迁移。
- Embedded `from_sqlite` 使用 metadata.create_all 建表；**不等于对所有旧数据库完成 Alembic upgrade**。
- Local Web 的 [api/local.py](src/personalization_core/api/local.py) 有启动前升级与旧 SQLite 修复逻辑；不要把它当所有 SDK 入口共有的保证。
- 本地 `personalization.db` 是运行数据，新项目交接默认不复制；若要迁移需要独立的数据契约与迁移计划。

<a id="privacy"></a>
## 17. 隔离、导出、软删除与 Purge

来源：[subject_service.py](src/personalization_core/application/subject_service.py)、[ports/purge_tokens.py](src/personalization_core/ports/purge_tokens.py)、[ports/retention.py](src/personalization_core/ports/retention.py)。

### 17.1 隔离与软删除

- 同 subject_id 在不同 tenant/namespace 下是不同用户。
- Event、Evidence、Memory、Feature、Profile、Feedback/Trace、Job 以及外部索引引用都需要 scope 验证。
- Subject 软删除后普通业务入口拒绝继续读写，数据本身仍留在存储中。
- 内部管理/导出/清理路径按自己的生命周期规则处理，不能绕过授权随意取其他 Subject。

### 17.2 Export

导出当前 Subject 下事实、Entity、Evidence、Memory/Revision/Assertion、Feature、Profile、运行记录和适用审计/任务摘要。Feedback/Trace 本来就在 Event 里。

- 这是用户数据导出，可以包含业务原文，和日志摘要的脱敏口径不同。
- 实现分页收集后形成内存导出结构；不是大用户数据的流式备份系统。
- Job 导出保留必要摘要，避免导出 payload / lease 凭证等内部字段。

### 17.3 Purge

- 有 PurgeTokenStore 时，使用与 Subject 绑定的一次性确认 token，默认有效期 5 分钟。
- 没有 token store 的兼容路径仍有旧确认字符串行为；新项目建议统一一个清理契约。
- 数据库按依赖顺序删除审计、关联表、Observation、Revision/Assertion、Profile、Run/Job、State、Memory/Evidence、Event/Entity、Subject 等记录。
- commit 后删除全文/向量索引，并执行 retention hook；保留最小 purge 审计信息。
- 数据库与外部索引不是分布式事务；外部失败可能留下残余索引，必须有可重试清理与报告。
- 不应宣称一个 purge 返回值就覆盖了调用方备份、第三方 Provider 侧保留或所有外部系统。

<a id="public-api"></a>
## 18. Core 调用入口、错误与扩展端口

### 18.1 当前公共调用方式

来源：[public.py](src/personalization_core/public.py)、[sdk/async_client.py](src/personalization_core/sdk/async_client.py)、[sdk/client.py](src/personalization_core/sdk/client.py)、[sdk/remote_client.py](src/personalization_core/sdk/remote_client.py)。

| 方式 | 入口 | 生命周期与适用方式 |
| --- | --- | --- |
| Embedded async | `PersonalizationEngine`，`from_sqlite` / 数据库构造 / `from_components` | 在应用进程内调用异步操作，管理数据库与 close |
| Embedded sync | `PersonalizationClient` | 包装异步 Engine；不能在已有 async loop 中随意阻塞使用 |
| Remote async | `AsyncPersonalizationClient` | httpx 请求远程 Server，配置 base URL、认证与 namespace |
| Remote sync | `PersonalizationClient` 远程构造 | 同步远程操作与错误映射 |
| HTTP | FastAPI `create_app` / server | 路由适配应用服务，认证与生命周期由部署方配置 |
| Local Web | `api/local.py` 与 local_web router | 本地调试表单与数据查看，不是自然语言记忆产品 |

Engine 操作组：events、features、memories、profiles、context、feedback、traces、subjects、jobs。部分有别名；不能假设 Embedded / Sync / Remote 方法覆盖完全一致。

| 场景 | 常用操作 |
| --- | --- |
| 对象/行为 | `events.upsert_entity`、`events.ingest_event`、`events.ingest_batch`、`events.list_events` |
| 特征 | `features.process_event`、`features.process_pending`、维度重算/全量重建、state 查询 |
| 记忆 | add、extract、list/search、patch、confirm、delete/restore；Remote 另有 get，历史查询按相应 Repository / 导出路径处理 |
| 画像 | refresh、latest / version 查询、compare |
| 上下文 | `context.resolve`、`context.analysis_input`、`context.explain` |
| 反馈/追踪 | `feedback.record_feedback`、`feedback.feedback_summary`、traces.record/list/get |
| 数据生命周期 | Subject export、soft delete、请求确认与 purge |
| 后台任务 | rebuild 请求、`jobs.get`、Engine Worker drain / run 入口 |

确切的方法名和参数以 [附录 SDK 方法索引](#sdk-index) 为准。不要根据上述业务简称直接生成调用代码。

`from_components` 是组装 JobService、Feature/Memory/Profile/Context 等服务并注入 Provider/端口的主要位置。最简 `from_sqlite` 并没有暴露全部提取器注入参数。

**导入边界：**public.py 是适配器稳定导出，但并未导出所有内部类型。例如 ConversationMessage / MemoryExtraction / MemoryExtractor 位于 ports.memory_extractor，MemoryCandidate 位于 domain.memory；不能因为某篇学习文档提到类型就假定它从 public 导出。

### 18.2 HTTP scope 与错误

来源：[api/auth.py](src/personalization_core/api/auth.py)、[api/dependencies.py](src/personalization_core/api/dependencies.py)、[api/errors.py](src/personalization_core/api/errors.py)、[api/routers/](src/personalization_core/api/routers)。

- tenant 从认证上下文绑定；namespace 从约定头部取得；subject_id 来自路由。
- 传入 X-Tenant 与认证 tenant 不符时拒绝，不能让请求头覆盖认证作用域。
- 响应关联 request_id；成功是 data envelope，错误包含 code/message/details。
- HTTP rebuild 等异步操作可以返回 202 与 JobAccepted；调用方轮询状态或运行 Worker，不能把 202 当推断成功。

| 典型错误 | HTTP |
| --- | --- |
| invalid argument / purge confirmation | 400 |
| 未认证 / scope 越权 | 401 / 403 |
| 找不到对象 | 404 |
| revision / idempotency / 保护与状态转换冲突 | 409 |
| Subject 已删除 | 410 |
| 请求过大 | 413 |
| Provider 网络错误 / 超时 | 502 / 504 |
| 非法 Provider 响应 / 处理失败等服务错误 | 500 |

远程 SDK 再映射为 SDKError 子类；不要用捕获所有 Exception 的方式把 scope 越权当成空结果。

### 18.3 可替换端口

| 端口 | 职责 |
| --- | --- |
| Repository / UnitOfWork | 数据访问与事务 |
| Clock | 可注入时间，支持固定 as_of 与可重复计算 |
| MemoryExtractor / ContentFilter / MergeStrategy / ConfirmationPolicy | 对话提取、过滤、合并与候选确认 |
| FeatureExtractor / FeatureAggregator | 行为信号与版本化聚合 |
| Embedder / Reranker | 向量化与候选排序 |
| FullTextSearch / VectorIndex | 可替换检索索引 |
| TokenBudgetEstimator | 上下文成本估计 |
| SemanticEnricher | Entity 语义属性补充协议；不能据协议存在推断已接入所有主流程 |
| JobQueue / JobRunner | 后台任务存储与执行 |
| AuditSink / Metrics | 审计与聚合观测 |
| PurgeTokenStore / Retention | 清理确认与外部保留策略 |
| GenericEventAdapter | 领域原始数据适配 |

新增端口前，先证明有两个实际实现或明确的隔离需求；协议数量本身不代表产品更容易用。

<a id="evaluation"></a>
## 19. 离线评测、Provider 对比与线上反馈

来源：[evaluation/models.py](src/personalization_core/evaluation/models.py)、[metrics.py](src/personalization_core/evaluation/metrics.py)、[runner.py](src/personalization_core/evaluation/runner.py)、[cli.py](src/personalization_core/evaluation/cli.py)、[online_evaluation_service.py](src/personalization_core/application/online_evaluation_service.py)。

### 19.1 离线任务与指标

| 类别 | 指标与要检查的事情 |
| --- | --- |
| Memory / Feature 提取 | precision、recall、F1，按标准化标签或身份集合与标注匹配 |
| 偏好/冲突 | polarity/解析准确率、显式优先、冲突保留、候选门槛 |
| Evidence | 需要的引用覆盖、Context 证据闭包，引用存在不等于语义支持正确 |
| 检索 | recall@k、MRR、排序相关性 NDCG |
| Profile | 无新事实时稳定、有事实变化时敏感 |
| Context | 字段完整性、mandatory 保留、约束遵守、冲突暴露、scope 不泄漏、预算与 token 效率 |
| 重建 | 固定输入/版本/as_of 的语义摘要一致性 |
| Provider 错误 | 超时、网络、非法结果等是否稳定映射 |
| 置信度 | ECE 与 Brier，需要独立正确性标签 |

```text
precision = TP / (TP + FP)
recall = TP / (TP + FN)
F1 = 2 × precision × recall / (precision + recall)
ECE = sum_b (n_b / N) × abs(mean_confidence_b - accuracy_b)
Brier = mean((confidence_i - correctness_i) ** 2)
NDCG = 实际排序 DCG / 理想排序 DCG
```

这些只是相应指标的主要公式；具体空分母、匹配字段、pass/fail target 以 metrics.py 的每个函数为准。不能统一把空样本算成功或 100%。

### 19.2 Provider 对比

固定 dataset version、输入摘要、任务/契约、参数与评测口径，分别记录 Provider name/version、成功/失败、结果摘要、latency/usage/cost 及 calibration 警告。

- 固定 dataset 不等于固定模型输出；外部 Provider 非确定性仍要报告。
- 不同参数/输入不可宣称公平对比；费用未知不要填为零。
- 内置固定样本/CLI 基线不代表真正运行了生产 LLM，需要区分 Provider 执行与 fixture 评测。

### 19.3 线上反馈汇总

查询窗口为 `[window_start, window_end)`，读取 Feedback Event，计数并计算 acceptance / rejection / skip / modify / correct 等比率。独立评测指标还定义反馈延迟等统计，不能假定当前在线 Service 返回了全部指标。

- 按 schema 校验，未知版本与非法数据有单独统计口径。
- 当前 exposure 集合使用 decision_id，缺失时用 Event ID，存在没有 shown 也参与分母的路径；`shown` 汇总不应简单视为 raw shown Event 数。
- 同一 decision 多次反馈可能使计数/分母不对称；不要默认比率天然落在 [0,1]。
- 没有有效 exposure 时比率可为 None，不等于零接受率。
- 接受率衡量使用行为，不能替代偏好预测准确率，更不能单独解释因果效果。

### 19.4 测试与发布结论的边界

完整 tests 树与 work_docs 默认被 Git 忽略。历史“全量测试通过”只在含完整测试树的本地工作区成立，不能宣称从干净 checkout 可复现。

PostgreSQL/外部 Provider 相关样本可能因环境缺失 skipped；SQLite/HTTP 的沙盒初始化超时要与真实测试失败区分。本次交接整理仅做文档检查，不重新作发布验收。

<a id="limits"></a>
## 20. 已知限制与迁移前检查表

下表是源码阅读发现的行为边界，不是本次已修复的 Bug，也不是完整安全审计或性能压测结果。

| 边界 | 影响 | 新项目处理方向 |
| --- | --- | --- |
| 开发状态 v0.5.0，包/public 仍为 0.4.0 | 不能按文件标题推断发布与兼容性 | 统一发布和契约版本来源 |
| plan 首页仍有初始化状态，progress 记录完成 | 文档不同步风险 | 用源码/实际进度核对，不自动照搬状态 |
| 输入 DTO 多、操作组和别名多 | 调用方需要了解过多内部概念 | 先冻结少量主要用例契约 |
| 默认无生产 MemoryExtractor，默认 pipeline extractor 可为空 | 写入事实不一定产生记忆或偏好 | 明确能力配置与处理状态 |
| quote 子串校验，默认 allow-all | 语义失真、助手/转述误归因仍可能发生 | 断言类型、角色归因、语义支持校验 |
| 同槽相同 content 复用、不覆盖全部字段 | polarity/structured_value 更新可能与预期不同 | 定义完整内容身份与更新规则 |
| candidate 合并只更新部分字段 | 新语义可能被旧候选内容吞掉 | 用可解释的 merge/conflict 决策 |
| Feedback content 身份未包含完整 change | 同操作、同坐标的值/方向纠正可能复用旧值 | 按规范化完整断言判定相同与变更 |
| 正负标签不表达比较/条件/否定范围 | 相对偏好被误当绝对负面 | 保存关系与完整断言，谨慎派生标签 |
| 证据计数按 Observation | 多插件/同源数据可能被当独立支持 | 明确来源去重与独立证据单位 |
| overall 六因素平均未必校准 | 高分不代表真实正确率 | 标注集校准，分开 confidence 与 importance |
| recency 加权平均不直接衰减单条 score | 衰减语义可能与产品直觉不同 | 明确强度、时效、准入分别怎样变化 |
| process_pending 只拿第一页 | 大数据不能保证完整消费 | 游标/任务队列/完整扫描 |
| Memory 投影/consolidation 单页 200 | 大用户可能遗漏记录 | 完整分页验收 |
| Consolidation 现有候选未按 producer 隔离 | 可能更新或失效其他 pipeline 候选 | 完整生产者身份与作用范围过滤 |
| Profile coverage 依据 Run 计数 | complete 可能高估实际 Event 覆盖 | distinct Event watermark / processing identity |
| 候选 Profile 分支 scope 过滤不一致 | 候选被误用于不适用场景 | 所有输出统一 scope/time 校验 |
| only-behavior Profile 分支使用 long score | horizon 使用不统一 | 将 horizon 变成统一的解析参数 |
| 当前 Entity/Memory 版本限制历史还原 | Replay 不能任意时间旅行 | 历史版本或明确的重放边界 |
| commit replay 阶段事务与范围不完全统一 | 失败可能部分更新、报告范围不等执行范围 | 隔离计算后受控替换与范围校验 |
| query 时建索引/向量 | 召回可能产生写副作用与重复模型成本 | 写入后建索引、增量更新、查询只读 |
| DB / 索引 / audit / hooks 分开提交 | 成功/失败状态与清理可能部分完成 | 明确幂等恢复与外部补偿任务 |
| Job payload 去重包含终态，follow-up 常为固定 payload | 新事实可能复用完成任务而无新投影执行 | 活跃合并、版本/水位身份与终态重排策略 |
| metadata.create_all 不是 migrate | 旧库可能缺列或结构 | 统一迁移入口 |
| 键名脱敏不是语义脱敏 | 普通字段仍能藏敏感内容 | 最小数据契约与明确允许字段 |
| 测试树大部分不入库 | 无法仅凭仓库复现验收 | 新项目早期决定测试与 CI 的可复现约定 |

<a id="new-project"></a>
## 21. 新项目取舍：复用业务规则，控制实现规模

### 21.1 优先保留

1. 完整作用域隔离与跨引用校验。
2. 原始输入/证据保留，声明与推断分开。
3. 输入幂等、修改 revision、明确冲突规则。
4. 稳定的断言结构：内容、关系、角色、范围、时间和来源。
5. 用户明确纠正优先，行为推断不能隐式覆盖。
6. 所有派生物携带 producer/version/Evidence。
7. Context 的硬约束、冲突、证据和预算可解释。
8. 导出/删除与少量针对失真、隔离、冲突的可复现样例。

### 21.2 可按真实需求后置

| 能力 | 何时需要再增加 |
| --- | --- |
| 通用插件 registry + 多 pipeline | 真的有多个可独立部署/比较的提取算法 |
| 长短期 FeatureState 与独立 ProfileSnapshot | 业务需要从大量行为统计画像，而不只是对话记忆 |
| Durable Worker、租约与 dead-letter | 处理时长/吞吐/恢复需求超过同步或简单队列 |
| FullText + Vector + Reranker | 单一召回方式经固定样例验证确实不足 |
| 多种 SDK、HTTP、local web | 已有对应消费者，而非为了预设所有使用场景 |
| 任意版本 Replay / Provider 对比平台 | 需要真实算法迭代和历史评测，而不只是可追溯存储 |
| 所有 ports 一开始全部抽象 | 已有外部依赖或多个真实实现，确实需要替换 |

### 21.3 先确定其他人怎样调用 Core

下面是建议的用例边界，**不是当前库的方法名，也不是决定新项目必须采用的 API**：

| 用例 | 最小输入 | 必须返回的结果 |
| --- | --- | --- |
| 写入观察/对话 | scope、source/input_id、时间、角色、原始内容 | created/replayed、处理状态、事实/证据 ID、候选与拒绝原因 |
| 提供任务上下文 | scope、query/task、适用范围、预算、是否允许推断 | 记忆/约束/冲突、证据、版本、截断信息 |
| 明确纠正 | scope、对象/槽位、明确变更、Evidence、expected_revision | 新旧记录关系、revision、冲突或成功 |
| 数据生命周期 | scope、授权、导出/删除类型 | 完成范围、外部清理状态与可重试信息 |

调用方不应为了“记住这句话”先理解 FeatureAggregator、ProcessingRun、MemoryAssertion 和 ProfileSnapshot。内部可以保留这些机制，但应给主要调用方一个小而明确的契约。

### 21.4 建议的第一条端到端链路

```text
输入原文 → 保存事实/Evidence → 提取完整断言
        → 归因/语义/范围校验 → candidate 或明确接受的 Memory
        → 按任务召回 → 输出约束/冲突/Evidence
        → 用户纠正 → 保存新的声明历史
```

先用几类困难样例建立行为边界：比较句、条件句、否定句、助手建议、他人转述、短期目标、同槽纠正、跨租户引用、重复输入。再根据失败样例决定是否增加参数与模块。

### 21.5 给新 Agent 的使用约定

- 本文件是旧项目参考资料，不是新项目的强制架构计划。
- 先列清楚新项目消费者、用例与非目标，再选旧模块复用。
- 抄规则之前，查对应源码符号；尤其注意本文件明确列出的实现限制。
- 未明确实现的比较关系、语义校验、历史恢复能力，不可用示例或文档措辞假装已经存在。
- 复用生产代码时单独处理 license、依赖、数据迁移和测试；本文本身不执行任何迁移。

<a id="source-index"></a>
## 22. 源码符号索引

以下索引按本文件基线的 Python AST 整理。列出领域公开类型/函数、应用服务公开方法、SDK 入口，以及各源码模块的一行定位说明。方法是否从 public.py 导出、是否在 Remote 中存在，需要分别核对。

### 22.1 领域对象与纯函数

| 文件 | 公开类型 / 函数 |
| --- | --- |
| [base.py](src/personalization_core/domain/base.py) | `DomainModel`、`FrozenDomainModel`、`StrictFrozenDomainModel` |
| [confidence_policy.py](src/personalization_core/domain/confidence_policy.py) | `ConfidenceSignals`、`ConfidencePolicy`、`ConfidenceDisposition`、`recommend` |
| [context.py](src/personalization_core/domain/context.py) | `ContextSource`、`ContextItemSource`、`ContextSection`、`ContextTruncationReason`、`context_request_digest`、`ContextRequest`、`MemorySearchHit`、`ContextProvenance`、`ContextInputSummary`、`ContextBuildMetadata`、`ContextSourceSummary`、`ContextSectionCounts`、`ContextTruncation`、`ContextInterestHorizon`、`ContextPreference`、`ContextConstraint`、`ContextInterest`、`ContextConflict`、`Candidate`、`CandidateSet`、`ContextAnalysisInput`、`ContextBundle` |
| [entities.py](src/personalization_core/domain/entities.py) | `EntityCreate`、`EntityPatch`、`Entity`、`entity_content_digest`、`build_entity`、`merge_entity` |
| [enums.py](src/personalization_core/domain/enums.py) | `Polarity`、`FeedbackKind`、`FeedbackAssertion`、`TraceStatus`、`ReplayMode`、`ReplayStage`、`ConfidenceAction`、`FeatureStateStatus`、`EvidenceSourceType`、`IdempotencyDecision`、`MemoryKind`、`MemoryAuthority`、`MemoryScope`、`MemoryState`、`MemoryTransitionType`、`MemoryConflictType`、`ResolutionType`、`ProfileStatus` |
| [errors.py](src/personalization_core/domain/errors.py) | `ErrorCode`、`DomainError`、`InvalidArgumentError`、`build_input_mapping_error`、`SubjectNotFoundError`、`SubjectDeletedError`、`EntityNotFoundError`、`MemoryNotFoundError`、`JobNotFoundError`、`MemoryError`、`MemoryTransitionError`、`MemoryProtectionError`、`RevisionConflictError`、`IdempotencyConflictError`、`TenantScopeViolationError`、`ProviderTimeoutError`、`ProviderNetworkError`、`ProviderInvalidResponseError`、`ProcessingFailedError`、`PurgeConfirmationRequiredError` |
| [events.py](src/personalization_core/domain/events.py) | `EventCreate`、`Event`、`normalize_event_content`、`canonical_json_bytes`、`event_content_digest`、`has_same_idempotency_scope`、`has_same_event_content`、`classify_idempotency` |
| [evidence.py](src/personalization_core/domain/evidence.py) | `EvidenceCreate`、`Evidence` |
| [features.py](src/personalization_core/domain/features.py) | `FeatureConfidence`、`FeatureObservationDraft`、`FeatureObservation`、`FeatureStateDraft`、`FeatureState` |
| [feedback.py](src/personalization_core/domain/feedback.py) | `FeedbackChange`、`FeedbackEventPayload` |
| [identifiers.py](src/personalization_core/domain/identifiers.py) | `TenantId`、`Namespace`、`SubjectId`、`SubjectRef`、`EntityRef` |
| [jobs.py](src/personalization_core/domain/jobs.py) | `JobKind`、`JobStatus`、`canonical_job_payload`、`job_payload_digest`、`retry_delay`、`ProcessingStatus`、`ProcessingRun`、`DurableJob` |
| [memory.py](src/personalization_core/domain/memory.py) | `PreferenceTarget`、`MemoryCandidate`、`MemoryRecord`、`MemoryAssertion`、`MemoryRevision`、`to_revision_snapshot`、`MemoryTransition`、`MemoryTransitionResult`、`MemoryConflict`、`create_explicit_memory`、`create_inferred_memory`、`assert_revision`、`confirm_memory`、`supersede_memory`、`expire_memory`、`soft_delete_memory`、`restore_memory`、`is_within_validity_window`、`is_memory_effective`、`same_memory_slot` |
| [profile.py](src/personalization_core/domain/profile.py) | `PreferenceConflict`、`ResolvedPreference`、`ProfileCandidate`、`polarity_for_score`、`AuthorityLevel`、`compare_authority`、`feature_state_key`、`resolve_preference_pair`、`ProfileCoverage`、`ProfileSnapshot`、`PreferenceChangeKind`、`PreferenceChange`、`CandidateChange`、`ProfileDiff`、`profile_content_digest`、`diff_profile_snapshots` |
| [replay.py](src/personalization_core/domain/replay.py) | `ReplayRequest`、`ReplayStageError`、`ReplayReport` |
| [subjects.py](src/personalization_core/domain/subjects.py) | `SubjectCreate`、`Subject` |
| [traces.py](src/personalization_core/domain/traces.py) | `ContextUsageTrace`、`ProviderExecutionTrace` |
| [types.py](src/personalization_core/domain/types.py) | 模块常量 / 类型别名 |

### 22.2 应用编排与规则

#### [confidence_policy.py](src/personalization_core/application/confidence_policy.py)

- `ConfidencePolicyService`: `recommend`。

#### [context_policy.py](src/personalization_core/application/context_policy.py)

- `RetrievalSignal`：数据契约 / 配置类型。
- `ContextPolicyInput`：数据契约 / 配置类型。
- `ContextSelection`：数据契约 / 配置类型。
- `ContextBudget`：数据契约 / 配置类型。
- `ContextPolicy`: `select`、`evidence_ids`、`apply_budget`。

#### [context_service.py](src/personalization_core/application/context_service.py)

- `ContextConfidenceGuidance`：数据契约 / 配置类型。
- `ContextService`: `resolve_with_confidence_guidance`、`explain_preference`、`resolve_context`。

#### [dto.py](src/personalization_core/application/dto.py)

- `EventIngestionInput`：数据契约 / 配置类型。
- `BatchMode`：数据契约 / 配置类型。
- `EventIngestionStatus`：数据契约 / 配置类型。
- `EventIngestionResult`：数据契约 / 配置类型。
- `BatchItemResult`：数据契约 / 配置类型。
- `BatchIngestionResult`：数据契约 / 配置类型。
- `EventPage`：数据契约 / 配置类型。
- `MemoryCreateInput`：数据契约 / 配置类型。
- `MemoryPatchInput`：数据契约 / 配置类型。
- `MemoryPage`：数据契约 / 配置类型。
- `MemoryExtractionStatus`：数据契约 / 配置类型。
- `MemoryExtractionItem`：数据契约 / 配置类型。
- `MemoryExtractionResult`：数据契约 / 配置类型。
- `MemoryProjectionResult`：数据契约 / 配置类型。
- `MemoryConsolidationResult`：数据契约 / 配置类型。
- `FeatureProcessingResult`：数据契约 / 配置类型。
- `FeatureProcessingOptions`：数据契约 / 配置类型。
- `JobAccepted`：数据契约 / 配置类型。
- `JobStatusView`：数据契约 / 配置类型。
- `ExportDurableJob`：数据契约 / 配置类型。
- `FeatureRebuildResult`：数据契约 / 配置类型。
- `ProfileRefreshOptions`：数据契约 / 配置类型。
- `ExportEntity`：数据契约 / 配置类型。
- `MemoryEvidenceBinding`：数据契约 / 配置类型。
- `SubjectExport`：数据契约 / 配置类型。
- `PurgeResult`：数据契约 / 配置类型。
- `PreferenceExplanation`：数据契约 / 配置类型。

#### [event_service.py](src/personalization_core/application/event_service.py)

- `EventService`: `upsert_entity`、`ingest_event`、`ingest_event_in_uow`、`after_ingest`、`ingest_batch`、`list_events`。

#### [feature_governance.py](src/personalization_core/application/feature_governance.py)

- `GovernanceReason`：数据契约 / 配置类型。
- `FeatureGovernanceDecision`：数据契约 / 配置类型。
- `evaluate_feature_state`：模块级函数。
- `govern_feature_state`：模块级函数。

#### [feature_service.py](src/personalization_core/application/feature_service.py)

- `FeatureService`: `process_event`、`process_pending`、`rebuild_dimension`、`rebuild`、`list_feature_states`。

#### [feedback_projection_service.py](src/personalization_core/application/feedback_projection_service.py)

- `FeedbackProjectionResult`：数据契约 / 配置类型。
- `FeedbackProjectionService`: `record`。

#### [feedback_service.py](src/personalization_core/application/feedback_service.py)

- `FeedbackService`: `unit_of_work_factory`、`record`、`record_in_uow`、`after_record`。

#### [inference_policy.py](src/personalization_core/application/inference_policy.py)

- `PluginRef`：数据契约 / 配置类型。
- `CandidatePromotionPolicy`：数据契约 / 配置类型。
- `promotion_policy_for`：模块级函数。
- `InferencePipelineConfig`: `validate_plugin_refs`、`default`、`resolve_extractors`、`resolve_aggregators`。

#### [input_mapping.py](src/personalization_core/application/input_mapping.py)

- `InputValueType`：数据契约 / 配置类型。
- `ScopeSource`：数据契约 / 配置类型。
- `ScopeBinding`: `parse_source`、`validate_source_arguments`。
- `SubjectScopeMapping`: `reject_untrusted_tenant`。
- `InputMappingRule`: `parse_value_type`、`validate_source_and_fallback`。
- `InputMappingConfig`: `normalize_serialized_fields`、`reject_duplicate_targets`。
- `map_input`：模块级函数。

#### [job_service.py](src/personalization_core/application/job_service.py)

- `JobService`: `enqueue_feature_process_event`、`enqueue_feature_followups`、`enqueue_profile_rebuild_in_uow`、`enqueue_feature_rebuild`、`enqueue_profile_rebuild`、`get_job`。

#### [memory_consolidation_service.py](src/personalization_core/application/memory_consolidation_service.py)

- 入口重导出 / 模块配置。

#### [memory_projection_service.py](src/personalization_core/application/memory_projection_service.py)

- `ensure_assertion_evidence`：模块级函数。
- `append_memory_assertion`：模块级函数。
- `MemoryProjectionService`: `rebuild`。
- `MemoryConsolidationService`: `consolidate`。

#### [memory_service.py](src/personalization_core/application/memory_service.py)

- `MemoryService`: `get_memory`、`add_memory`、`after_add_memory`、`add_memory_in_uow`、`list_memories`、`search_memories`、`patch_memory`、`confirm_memory`、`delete_memory`、`restore_memory`、`extract_memories`。

#### [online_evaluation_service.py](src/personalization_core/application/online_evaluation_service.py)

- `OnlineFeedbackSummary`: `rate`、`acceptance_rate`、`rejection_rate`、`skip_rate`、`modify_rate`、`correct_rate`。
- `OnlineEvaluationService`: `feedback_summary`。

#### [profile_service.py](src/personalization_core/application/profile_service.py)

- `ProfileService`: `refresh_profile`、`get_latest_profile`、`get_profile_version`、`compare_profiles`。

#### [rebuild_service.py](src/personalization_core/application/rebuild_service.py)

- `FeatureRebuildService`: `rebuild`、`promotion_policy`。

#### [replay_service.py](src/personalization_core/application/replay_service.py)

- `ReplayService`: `replay`。

#### [subject_service.py](src/personalization_core/application/subject_service.py)

- `SubjectService`: `create_or_get_subject`、`ensure_in_uow`、`soft_delete_subject`、`export_subject`、`issue_purge_token`、`purge_subject`。

#### [trace_service.py](src/personalization_core/application/trace_service.py)

- `TraceService`: `record_context_trace`、`record_provider_trace`、`list_context_traces`、`list_provider_traces`、`list_feedback_events`、`get_trace`。

<a id="sdk-index"></a>
### 22.3 SDK 真实方法名

下表只列类中直接定义的公开方法/属性（包含 property 与 classmethod），不展开继承、动态代理或模块重导出。业务简称应与该表及方法签名核对。

#### [async_client.py](src/personalization_core/sdk/async_client.py)

| 类 | 公开方法 |
| --- | --- |
| `SystemClock` | `now` |
| `EventOperations` | `ingest_batch`、`ingest_event`、`upsert_entity`、`list_events`、`list` |
| `FeatureOperations` | `process_event`、`process_pending`、`rebuild_dimension`、`list_states` |
| `MemoryOperations` | `add`、`list`、`patch`、`confirm`、`delete`、`restore`、`extract`、`search`、`add_memory`、`list_memories`、`patch_memory`、`confirm_memory`、`delete_memory`、`restore_memory`、`extract_memories`、`search_memories` |
| `ProfileOperations` | `refresh`、`rebuild`、`get_latest`、`get_version`、`compare`、`refresh_profile`、`get_latest_profile`、`get_profile_version`、`compare_profiles` |
| `JobOperations` | `get` |
| `ContextOperations` | `resolve`、`analysis_input`、`resolve_context`、`explain` |
| `FeedbackOperations` | `record_feedback`、`feedback_summary` |
| `TraceOperations` | `record_context_trace`、`record_provider_trace`、`list_context_traces`、`list_provider_traces`、`get_trace` |
| `SubjectOperations` | `export`、`delete`、`issue_purge_token`、`purge` |
| `PersonalizationEngine` | `from_components`、`from_sqlite`、`from_database`、`from_postgres`、`subject_service`、`event_service`、`feedback_service`、`trace_service`、`memory_service`、`profile_service`、`context_service`、`feature_service`、`clock`、`uow_factory`、`is_closed`、`database_engine`、`initialize`、`close`、`run_pending_jobs`、`enqueue_profile_rebuild`、`get_job`、`start_job_worker`、`stop_job_worker`、`refresh_job_metrics`、`metrics` |

#### [client.py](src/personalization_core/sdk/client.py)

| 类 | 公开方法 |
| --- | --- |
| `SyncEventOperations` | `ingest_batch`、`ingest_event`、`upsert_entity`、`list_events`、`list` |
| `SyncFeatureOperations` | `process_event`、`process_pending`、`rebuild_dimension`、`list_states` |
| `SyncMemoryOperations` | `add`、`list`、`patch`、`confirm`、`delete`、`restore`、`extract`、`search` |
| `SyncProfileOperations` | `refresh`、`rebuild`、`get_latest`、`get_version`、`compare` |
| `SyncContextOperations` | `resolve`、`analysis_input` |
| `SyncJobOperations` | `get` |
| `SyncSubjectOperations` | `export`、`delete`、`issue_purge_token`、`issue_token`、`purge` |
| `SyncFeedbackOperations` | `record_feedback`、`feedback_summary` |
| `SyncTraceOperations` | `record_context_trace`、`record_provider_trace`、`list_context_traces`、`list_provider_traces`、`get_trace` |
| `PersonalizationClient` | `from_sqlite`、`initialize`、`run_pending_jobs`、`close` |

#### [remote_client.py](src/personalization_core/sdk/remote_client.py)

| 类 | 公开方法 |
| --- | --- |
| `HealthOperations` | `live`、`ready` |
| `EventRemoteOperations` | `upsert_entity`、`ingest_event`、`ingest_batch`、`list_events`、`list` |
| `MemoryRemoteOperations` | `add`、`list`、`extract`、`search`、`get`、`patch`、`confirm`、`restore`、`delete`、`add_memory`、`list_memories`、`patch_memory`、`confirm_memory`、`restore_memory`、`delete_memory`、`extract_memories`、`search_memories` |
| `ProfileRemoteOperations` | `refresh`、`rebuild`、`get_latest`、`get_version`、`compare`、`refresh_profile`、`get_latest_profile`、`get_profile_version`、`compare_profiles` |
| `JobRemoteOperations` | `get` |
| `ContextRemoteOperations` | `resolve`、`analysis_input`、`resolve_context`、`explain` |
| `FeedbackRemoteOperations` | `record_feedback`、`feedback_summary` |
| `TraceRemoteOperations` | `record_context_trace`、`record_provider_trace` |
| `SubjectRemoteOperations` | `issue_purge_token`、`issue_token`、`export`、`delete`、`purge` |
| `PreferencesRemoteOperations` | `explain` |
| `AsyncPersonalizationClient` | `subject_ref`、`initialize`、`close` |

### 22.4 HTTP 路由定位

列出各 router 内定义的相对路径；完整前缀与挂载方式看 [api/app.py](src/personalization_core/api/app.py)。Local Web 路由只是本地开发工具。

| 路由文件 | 方法与相对路径 |
| --- | --- |
| [context.py](src/personalization_core/api/routers/context.py) | `POST /subjects/{subject_id}/context:resolve`<br>`GET /subjects/{subject_id}/preferences/{dimension}/{value_key}:explain` |
| [events.py](src/personalization_core/api/routers/events.py) | `POST /subjects/{subject_id}/entities`<br>`POST /subjects/{subject_id}/events`<br>`POST /subjects/{subject_id}/events:batch`<br>`GET /subjects/{subject_id}/events` |
| [feedback.py](src/personalization_core/api/routers/feedback.py) | `POST /subjects/{subject_id}/feedback`<br>`POST /subjects/{subject_id}/traces/context`<br>`POST /subjects/{subject_id}/traces/provider`<br>`GET /subjects/{subject_id}/feedback/summary` |
| [health.py](src/personalization_core/api/routers/health.py) | `GET /health/live`<br>`GET /health/ready` |
| [jobs.py](src/personalization_core/api/routers/jobs.py) | `GET /subjects/{subject_id}/jobs/{job_id}` |
| [local_web.py](src/personalization_core/api/routers/local_web.py) | `GET /`<br>`POST /ui/ingest`<br>`POST /ui/memory`<br>`GET /ui/data` |
| [memories.py](src/personalization_core/api/routers/memories.py) | `POST /subjects/{subject_id}/memories`<br>`GET /subjects/{subject_id}/memories`<br>`POST /subjects/{subject_id}/memories:extract`<br>`POST /subjects/{subject_id}/memories:search`<br>`GET /subjects/{subject_id}/memories/{memory_id}`<br>`PATCH /subjects/{subject_id}/memories/{memory_id}`<br>`POST /subjects/{subject_id}/memories/{memory_id}:confirm`<br>`POST /subjects/{subject_id}/memories/{memory_id}:restore`<br>`DELETE /subjects/{subject_id}/memories/{memory_id}` |
| [profiles.py](src/personalization_core/api/routers/profiles.py) | `POST /subjects/{subject_id}/profiles:refresh`<br>`POST /subjects/{subject_id}/profiles:rebuild`<br>`GET /subjects/{subject_id}/profiles/latest`<br>`GET /subjects/{subject_id}/profiles/{version}`<br>`GET /subjects/{subject_id}/profiles:compare` |
| [subjects.py](src/personalization_core/api/routers/subjects.py) | `GET /subjects/{subject_id}:export`<br>`DELETE /subjects/{subject_id}`<br>`POST /subjects/{subject_id}:purge-token`<br>`POST /subjects/{subject_id}:purge` |

### 22.5 端口、基础设施、插件与评测模块

本表覆盖其他生产模块；仅列公开顶层符号，用于快速定位具体实现，不声明每个符号都是对外稳定 API。

#### `ports/`

| 文件 | 顶层公开符号 / 入口 |
| --- | --- |
| [audit_sink.py](src/personalization_core/ports/audit_sink.py) | `sanitize_log_fields`、`subject_digest`、`AuditEvent`、`AuditSink`、`NullAuditSink` |
| [clock.py](src/personalization_core/ports/clock.py) | `Clock` |
| [embedder.py](src/personalization_core/ports/embedder.py) | `Embedder` |
| [full_text_search.py](src/personalization_core/ports/full_text_search.py) | `TextDocument`、`TextSearchHit`、`FullTextIndex` |
| [input_adapter.py](src/personalization_core/ports/input_adapter.py) | `GenericEventAdapter` |
| [job_queue.py](src/personalization_core/ports/job_queue.py) | `DurableJobQueue` |
| [job_runner.py](src/personalization_core/ports/job_runner.py) | `JobRunner` |
| [memory_extractor.py](src/personalization_core/ports/memory_extractor.py) | `ConversationMessage`、`MemoryExtractor`、`MemoryExtraction`、`MemoryContentFilter`、`MemoryMergeStrategy`、`MemoryConfirmationPolicy`、`AllowAllMemoryContentFilter`、`ExactKeyMergeStrategy`、`EvidenceConfidenceConfirmationPolicy` |
| [metrics.py](src/personalization_core/ports/metrics.py) | `MetricsSink` |
| [purge_tokens.py](src/personalization_core/ports/purge_tokens.py) | `PurgeToken`、`PurgeTokenStore`、`InMemoryPurgeTokenStore` |
| [repositories.py](src/personalization_core/ports/repositories.py) | `Page`、`EventFilter`、`MemoryFilter`、`FeatureStateFilter`、`SubjectRepository`、`EntityRepository`、`EventRepository`、`EvidenceRepository`、`MemoryRepository`、`MemoryRevisionRepository`、`MemoryAssertionRepository`、`FeatureRepository`、`ProfileRepository`、`ProcessingRunRepository` |
| [reranker.py](src/personalization_core/ports/reranker.py) | `RerankCandidate`、`RerankResult`、`Reranker` |
| [retention.py](src/personalization_core/ports/retention.py) | `RetentionHook`、`NoopRetentionHook` |
| [semantic_enricher.py](src/personalization_core/ports/semantic_enricher.py) | `SemanticAttribute`、`SemanticEnricher` |
| [token_budget.py](src/personalization_core/ports/token_budget.py) | `TokenBudgetEstimator` |
| [unit_of_work.py](src/personalization_core/ports/unit_of_work.py) | `UnitOfWork` |
| [vector_index.py](src/personalization_core/ports/vector_index.py) | `VectorDocument`、`VectorSearchHit`、`VectorIndex` |

#### `plugins/`

| 文件 | 顶层公开符号 / 入口 |
| --- | --- |
| [builtins/frequency.py](src/personalization_core/plugins/builtins/frequency.py) | `FrequencyAggregator` |
| [builtins/recency.py](src/personalization_core/plugins/builtins/recency.py) | `RecencyDecayAggregator` |
| [contracts.py](src/personalization_core/plugins/contracts.py) | `VersionedPlugin`、`FeatureExtractor`、`FeatureAggregator` |
| [registry.py](src/personalization_core/plugins/registry.py) | `FeatureExtractorRegistry` |

#### `infrastructure/`

| 文件 | 顶层公开符号 / 入口 |
| --- | --- |
| [context/token_estimator.py](src/personalization_core/infrastructure/context/token_estimator.py) | `Utf8CharEstimator` |
| [indexes/full_text.py](src/personalization_core/infrastructure/indexes/full_text.py) | `SimpleFullTextIndex` |
| [indexes/in_memory.py](src/personalization_core/infrastructure/indexes/in_memory.py) | `InMemoryVectorIndex` |
| [indexes/null_index.py](src/personalization_core/infrastructure/indexes/null_index.py) | `NullVectorIndex` |
| [jobs/handlers.py](src/personalization_core/infrastructure/jobs/handlers.py) | `PermanentJobError`、`RetryableJobError`、`FeatureProcessEventPayload`、`FeatureRebuildPayload`、`ProfileRebuildPayload`、`MemoryConsolidatePayload`、`InferenceJobHandlers`、`classify_handler_error` |
| [jobs/worker.py](src/personalization_core/infrastructure/jobs/worker.py) | `JobExecutionResult`、`JobWorker` |
| [observability/audit.py](src/personalization_core/infrastructure/observability/audit.py) | `SQLAlchemyAuditSink` |
| [observability/logging.py](src/personalization_core/infrastructure/observability/logging.py) | `redact_fields`、`safe_subject_metadata` |
| [observability/metrics.py](src/personalization_core/infrastructure/observability/metrics.py) | `safe_metric_label`、`safe_metric_path`、`MetricsRegistry`、`elapsed_milliseconds` |
| [persistence/database.py](src/personalization_core/infrastructure/persistence/database.py) | `DatabaseSettings`、`create_async_engine_for_url`、`create_postgres_engine`、`probe_database`、`sqlite_url`、`create_sqlite_engine`、`initialize_sqlite_engine`、`create_session_factory` |
| [persistence/job_queue.py](src/personalization_core/infrastructure/persistence/job_queue.py) | `SQLAlchemyDurableJobQueue` |
| [persistence/repositories.py](src/personalization_core/infrastructure/persistence/repositories.py) | `SQLAlchemySubjectRepository`、`SQLAlchemyEntityRepository`、`SQLAlchemyEventRepository`、`SQLAlchemyEvidenceRepository`、`SQLAlchemyMemoryRepository`、`SQLAlchemyMemoryRevisionRepository`、`SQLAlchemyMemoryAssertionRepository`、`SQLAlchemyFeatureRepository`、`SQLAlchemyProfileRepository`、`SQLAlchemyProcessingRunRepository` |
| [persistence/sqlalchemy_models.py](src/personalization_core/infrastructure/persistence/sqlalchemy_models.py) | `Base`、`UUIDType`、`JSONType`、`UTCDateTime`、`SubjectRow`、`EntityRow`、`EventRow`、`EvidenceRow`、`MemoryRow`、`MemoryEvidenceRow`、`MemoryRevisionRow`、`MemoryAssertionRow`、`FeatureObservationRow`、`FeatureStateRow`、`FeatureStateEvidenceRow`、`ProfileSnapshotRow`、`ProcessingRunRow`、`DurableJobRow`、`AuditLogRow`、`PurgeAuditLogRow` |
| [persistence/sqlalchemy_uow.py](src/personalization_core/infrastructure/persistence/sqlalchemy_uow.py) | `SQLAlchemyUnitOfWork`、`SQLAlchemyUnitOfWorkFactory`、`create_uow_factory` |
| [providers/deterministic.py](src/personalization_core/infrastructure/providers/deterministic.py) | `DeterministicMemoryExtractor` |

#### `evaluation/`

| 文件 | 顶层公开符号 / 入口 |
| --- | --- |
| [cli.py](src/personalization_core/evaluation/cli.py) | `build_parser`、`main` |
| [metrics.py](src/personalization_core/evaluation/metrics.py) | `memory_extraction_precision`、`memory_extraction_recall`、`retrieval_recall_at_k`、`retrieval_mrr`、`preference_conflict_accuracy`、`context_constraint_retention`、`profile_stability`、`profile_change_sensitivity`、`tenant_isolation_leakage_rate`、`provider_failure_mapping_accuracy`、`candidate_gate_accuracy`、`explicit_precedence_accuracy`、`conflict_retention_rate`、`evidence_coverage`、`rebuild_determinism`、`context_field_completeness`、`context_mandatory_retention`、`context_evidence_closure`、`context_scope_leakage_rate`、`context_explicit_precedence`、`context_conflict_retention`、`context_ranking_determinism`、`context_replay_digest`、`context_budget_compliance`、`context_baseline_metrics`、`feature_extraction_precision`、`feature_extraction_recall`、`feature_extraction_f1`、`preference_accuracy`、`required_evidence_coverage`、`calibration_bins`、`expected_calibration_error`、`brier_score`、`context_relevance_ndcg`、`context_constraint_compliance`、`context_conflict_exposure`、`context_token_efficiency`、`online_acceptance_rate`、`online_rejection_rate`、`online_skip_rate`、`online_modify_rate`、`online_correct_rate`、`exposure_coverage_rate`、`mean_feedback_latency` |
| [models.py](src/personalization_core/evaluation/models.py) | `MemoryExtractionCase`、`RetrievalCase`、`ConflictCase`、`ConstraintRetentionCase`、`ProfilePreference`、`ProfileCase`、`TenantIsolationCase`、`ProviderFailureCase`、`InferenceBaselineCase`、`ContextBaselineCase`、`FeatureExtractionCase`、`PreferenceLabel`、`PreferenceInferenceCase`、`EvidenceCoverageCase`、`CalibrationLabelCase`、`RelevanceLabel`、`ContextQualityCase`、`ProviderRunRecord`、`ProviderComparisonSpec`、`ProviderScore`、`ProviderComparisonReport`、`OnlineFeedbackAggregate`、`EvaluationDataset`、`MetricResult`、`CalibrationBin`、`EvaluationReport` |
| [report.py](src/personalization_core/evaluation/report.py) | `render_json`、`render_markdown`、`report_as_dict`、`render_provider_comparison_markdown` |
| [runner.py](src/personalization_core/evaluation/runner.py) | `default_dataset_path`、`default_context_dataset_path`、`load_context_dataset`、`load_dataset`、`source_hash_of`、`run_evaluation`、`compare_providers` |

#### `api/`

| 文件 | 顶层公开符号 / 入口 |
| --- | --- |
| [app.py](src/personalization_core/api/app.py) | `RequestContextMiddleware`、`create_app` |
| [auth.py](src/personalization_core/api/auth.py) | `AuthenticationContext`、`Authenticator`、`TokenAuthenticator`、`authenticate_token` |
| [dependencies.py](src/personalization_core/api/dependencies.py) | `ApiRuntime`、`get_runtime`、`get_authentication`、`AuthenticationRequiredError`、`get_subject_ref` |
| [errors.py](src/personalization_core/api/errors.py) | `RequestTooLargeError`、`request_id`、`error_response`、`success_response`、`install_exception_handlers` |
| [local.py](src/personalization_core/api/local.py) | `upgrade_local_sqlite_schema`、`create_local_web_app`、`main` |
| [models.py](src/personalization_core/api/models.py) | `ApiModel`、`EntityRequest`、`EventRequest`、`BatchEventRequest`、`MemoryCreateRequest`、`MemoryPatchRequest`、`MemorySearchRequest`、`ConversationRequest`、`MemoryActionRequest`、`ProfileRefreshRequest`、`ContextResolveRequest`、`FeedbackRequest`、`ContextTraceRequest`、`ProviderTraceRequest`、`PurgeRequest`、`SuccessEnvelope`、`ErrorBody`、`ErrorEnvelope`、`page_params` |
| [server.py](src/personalization_core/api/server.py) | `create_server_app` |

### 22.6 对外文档与适配器

| 资料 | 用途 |
| --- | --- |
| [architecture.md](docs/architecture.md)、[data-model.md](docs/data-model.md) | 架构和数据模型背景，具体行为仍与源码核对 |
| [inference-semantics.md](docs/inference-semantics.md)、[inference-pipeline-v0.3.md](docs/inference-pipeline-v0.3.md) | Feature / 候选 / pipeline 语义 |
| [context-contract-v0.4.md](docs/context-contract-v0.4.md)、[context-llm-boundary.md](docs/context-llm-boundary.md) | Context 契约与调用方模型边界 |
| [feedback-contract-v0.5.md](docs/feedback-contract-v0.5.md)、[evaluation-v0.5.md](docs/evaluation-v0.5.md) | 反馈和评测契约 |
| [replay-and-observability-v0.5.md](docs/replay-and-observability-v0.5.md)、[durable-jobs.md](docs/durable-jobs.md) | 重放、观测与任务说明 |
| [privacy.md](docs/privacy.md) | 导出、删除、清理规则 |
| [learning.md](learning.md) | 已有调用学习材料，导入与入口覆盖需和当前代码核对 |
| [SDK errors](src/personalization_core/sdk/errors.py)、[公共导出](src/personalization_core/public.py) | 远程错误类型与适配器稳定导出边界 |
| [数据集](src/personalization_core/evaluation/datasets) | minimal / inference_v030 / context_v040 / quality_v050 固定评测样本 |
| [article adapter](adapters/personalization-article/src/personalization_article)、[bilibili adapter](adapters/personalization-bilibili/src/personalization_bilibili) | 外部业务模型、字段映射与特征提取示例 |

### 22.7 在原项目中搜索

```bash
cd /home/dylan/Projects/me/personalization_core
rg -n "class MemoryService|def extract_memories|def add_memory_in_uow" src
rg -n "class ProfileService|def resolve_preference_pair" src
rg -n "class ContextService|class ContextPolicy|def apply_budget" src
rg -n "class ReplayService|HISTORY_UNAVAILABLE" src
rg -n "MemoryConsolidationService|enqueue_feature_followups" src
```

查找时优先按符号与路径搜索，避免重新通读整仓库。以上行号会随维护变化，本文件固定记录了基线 commit。
