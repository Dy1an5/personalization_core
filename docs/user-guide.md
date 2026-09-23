# Personalization Core 使用指南

这份指南面向第一次接入 Personalization Core 的开发者。它按“我要完成什么任务”组织内容；API 字段的完整定义请同时参考 [`api.md`](api.md)，领域模型语义请参考 [`data-model.md`](data-model.md)。

## 1. 先理解数据边界

Core 的每一条数据都属于下面的完整作用域：

```text
(tenant_id, namespace, subject_id)
```

- `tenant_id`：调用方、组织或租户。
- `namespace`：应用或数据域，例如 `recommendation`、`support`。
- `subject_id`：调用方定义的用户 ID。

不要把 `subject_id` 当成全局唯一键。相同的 `subject_id` 在不同租户或命名空间下代表不同主体。

一个典型的数据流如下：

```text
写入 Event / Memory
       ↓
Evidence（可选但推荐）
       ↓
Feature Observation → Feature State
       ↓
Profile Snapshot
       ↓
Context Bundle（面向当前任务）
```

`Event` 是原始事实；`Feature State`、`Profile Snapshot` 和 `Context Bundle` 是可以重建或重新解析的派生结果。

## 2. 选择接入方式

### Embedded

使用 `PersonalizationEngine.from_sqlite(...)`。适合单进程应用、本地工具、测试和不想维护独立服务的场景。

```python
async with PersonalizationEngine.from_sqlite("./data/personalization.sqlite") as engine:
    ...
```

引擎上下文会初始化数据库并在退出时释放连接。`:memory:` 适合测试；持久化场景使用稳定的 SQLite 路径。

### HTTP Server

使用 PostgreSQL 和 `create_server_app` 将 Core 独立部署。适合多个应用共享服务、需要独立扩缩容或希望通过 HTTP 隔离运行边界的场景。启动步骤见 [`server-quickstart.md`](server-quickstart.md)。

### Remote SDK

应用不直接访问数据库，而是使用 `AsyncPersonalizationClient` 或 `PersonalizationClient` 调用 HTTP Server。异步程序、Notebook 和 ASGI handler 使用异步客户端；普通同步程序才使用同步客户端。

如果外部 payload 已经是通用事实，直接构造 `EventIngestionInput`；只有字段位置需要
安全转换时才使用 `InputMappingConfig`/`map_input`，只有需要可复用 Python 转换逻辑时才
实现 `GenericEventAdapter`。三者最终都走同一 EventService，不需要平台 Adapter 才能开始接入。

## 3. 第一次运行：写入并解析上下文

下面是一条完整的 Embedded 流程。它使用明确偏好，因此不需要 LLM 或外部 Provider。

```python
import asyncio
from datetime import UTC, datetime

from personalization_core.public import (
    ContextRequest,
    EventCreate,
    EventIngestionInput,
    MemoryCreateInput,
    MemoryKind,
    Namespace,
    PersonalizationEngine,
    Polarity,
    PreferenceTarget,
    SubjectId,
    SubjectRef,
    TenantId,
)


async def main() -> None:
    subject = SubjectRef(
        tenant_id=TenantId("demo-tenant"),
        namespace=Namespace("demo"),
        subject_id=SubjectId("user-1"),
    )

    async with PersonalizationEngine.from_sqlite(":memory:") as engine:
        event_result = await engine.events.ingest_event(
            subject,
            EventIngestionInput(
                event=EventCreate(
                    event_type="article.viewed",
                    source="demo",
                    idempotency_key="view-1",
                    occurred_at=datetime.now(UTC),
                    schema_version="1",
                    polarity=Polarity.POSITIVE,
                    properties={"topic": "python"},
                )
            ),
        )

        memory = await engine.memories.add(
            subject,
            MemoryCreateInput(
                key="preference.language",
                kind=MemoryKind.PREFERENCE,
                content="The user prefers Python.",
                target=PreferenceTarget(dimension="language", value_key="python"),
                polarity=Polarity.POSITIVE,
            ),
        )

        profile = await engine.profiles.refresh(subject)
        bundle = await engine.context.resolve(
            ContextRequest(
                subject=subject,
                query="python",
                use_case="recommendation",
            )
        )

        print(event_result.status, memory.id, profile.version)
        print(bundle.estimated_tokens, len(bundle.memories))


asyncio.run(main())
```

如果要保存到磁盘，把 `":memory:"` 换成稳定路径即可。后续代码片段默认已经导入前例中的 `engine`、`subject` 和相关 DTO。

## 4. 记录用户行为 Event

事件可以直接使用领域无关的公共结构写入 Core；复杂平台仍可先由 Domain Adapter 转换：

```python
result = await engine.events.ingest_event(
    subject,
    EventIngestionInput(
        event=EventCreate(
            event_type="content.completed",
            source="article-adapter",
            idempotency_key="article-123-completed",
            occurred_at=occurred_at,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={
                "content_type": "article",
                "topic": "python",
                "duration_seconds": 640,
            },
        )
    ),
)
```

写入约定：

- `event_type` 和 `properties` 使用调用方定义的通用事件协议，不要把平台专有字段写进 Core 公共模型；
- `occurred_at` 使用带时区的 UTC 时间；
- `schema_version` 用于解释事件结构变化；
- `idempotency_key` 必须稳定，重试时不要重新生成；
- 能提供来源时，为事件附加 `EvidenceCreate`，这样后续派生结果可以追溯到原始证据。

批量写入使用 `engine.events.ingest_batch(subject, events)`，默认是原子模式；HTTP API 还支持 best-effort 模式，并返回每项的 created、replayed 或 failed 状态。批量入口是 `POST /v1/subjects/{subject_id}/events:batch`。

如果重复提交同一事件，保持相同的 `idempotency_key`。相同内容会返回 replay 结果；相同键对应不同内容会返回幂等冲突。

## 5. 保存明确 Memory

Memory 适合保存用户明确表达的偏好、约束、目标、事实或指令。明确 Memory 的权威性高于行为推断：两者冲突时，冲突会保留，不会静默平均。

```python
memory = await engine.memories.add(
    subject,
    MemoryCreateInput(
        key="constraint.content_rating",
        kind=MemoryKind.CONSTRAINT,
        content="The user does not want horror content.",
        target=PreferenceTarget(
            dimension="content_rating",
            value_key="horror",
        ),
        polarity=Polarity.NEGATIVE,
        actor="user",
        reason="explicit user request",
    ),
)
```

Memory 的修改使用 `expected_revision`，防止并发更新覆盖。修改、确认、删除和恢复都会保留 revision、操作者和原因；具体 DTO 和状态转换见 [`data-model.md`](data-model.md)。

如果要从对话中提取候选 Memory，可以调用 `engine.memories.extract(...)`。这需要注入 `MemoryExtractor`；Core 不内置具体 LLM，也不会自动把候选推断直接当作用户明确表达。

## 6. 从 Event 生成 Feature

`PersonalizationEngine.from_sqlite()` 默认提供 `frequency` 和 `recency_decay` 聚合器，但不包含任何业务领域的 `FeatureExtractor`。适配器需要注册自己的插件：

```python
from personalization_core.public import FeatureExtractorRegistry

registry = FeatureExtractorRegistry.with_builtins()
registry.register_extractor(MyArticleFeatureExtractor())

async with PersonalizationEngine.from_sqlite(
    "./data/personalization.sqlite",
    feature_registry=registry,
) as engine:
    result = await engine.features.process_event(subject, event_result.event.id)
    print(result.created_observation_count)
```

也可以使用 `process_pending(subject)` 批量处理待处理事件。Feature Observation 只追加；Feature State 是聚合结果，可以根据原始观察重建。

插件必须保存稳定的插件名称和版本，并通过证据引用说明观察值来自哪些事件。完整协议和注册方式见 [`plugin-development.md`](plugin-development.md)。

## 7. 刷新 Profile 并解析 Context

刷新 Profile 会将明确 Memory、Feature State 和冲突信息进行晚期融合，生成不可变的版本快照：

```python
profile = await engine.profiles.refresh(subject)
latest = await engine.profiles.get_latest(subject)
```

Context Resolver 面向当前任务选择有限上下文，而不是把完整用户历史全部交给模型：

```python
bundle = await engine.context.resolve(
    ContextRequest(
        subject=subject,
        query="推荐适合今晚阅读的 Python 内容",
        use_case="recommendation",
        token_budget=1200,
        recent_limit=5,
        long_term_limit=10,
        include_inferred=False,
    )
)
```

`ContextBundle` 可能包含：

- `hard_constraints`：必须优先遵守的约束；
- `memories`：与当前任务相关的 Memory 和匹配来源；
- `recent_interests` / `long_term_interests`：短期和长期 Feature State；
- `conflicts`：不能被静默覆盖的偏好冲突；
- `evidence_ids`：支持当前结果的证据；
- `truncated`：受 token budget 限制时是否发生裁剪。

v0.4 起额外提供结构化视图和构建元数据（均为附加字段，v0.3 字段含义不变）：

- `structured_constraints`、`explicit_preferences`、`inferred_preferences`、
  `structured_interests`、`structured_conflicts`：带 score、confidence、provenance 和
  evidence 引用，可直接交给 Agent 决策，不需要再从原文猜测；
- `metadata`：Context 算法/策略版本、`as_of`、`request_digest`、estimator 与索引版本、
  Profile 版本和输入计数，用于重放和解释同一次构建；
- `truncation`：请求预算、估算 token、mandatory/optional token 和每个分栏的
  selected/omitted 计数；
- `source_summary`：结构化、全文、向量和重排各来源命中的数量。

没有 Embedding 或 VectorIndex 时，Core 仍可使用结构化过滤和全文检索；硬约束和冲突不会因为 token budget 变小而被静默删除——超出 mandatory 时 `truncation.reason` 会是
`mandatory_items_exceed_budget`，并报告实际 token。`estimated_tokens` 是所注入 estimator 的
近似值（默认 `utf8-char-approx/1.0`），不是任何模型的真实 token 数。

## 8. 解释一个偏好来源

当 UI、Agent 或审计流程需要解释某个偏好时，可以查询偏好解释：

```python
explanation = await engine.context.explain(
    subject,
    dimension="language",
    value_key="python",
)
```

解释结果会返回 Profile、Feature State、Memory 和 Evidence 的来源信息。审计记录只保留维度、值键、来源数量和算法版本，不记录偏好正文。

HTTP 对应接口是：

```text
GET /v1/subjects/{subject_id}/preferences/{dimension}/{value_key}:explain
```

## 9. Durable Job、重建与版本升级

v0.3 的 Profile rebuild 是异步 Job；候选不进入正式 preferences，显式 Memory 在冲突
中优先，冲突和两侧 Evidence 仍然保留。完整流程、短长期 half-life、有效期和五类
confidence 因素见 [`inference-guide.md`](inference-guide.md)。

Embedded 可以使用 `engine.enqueue_profile_rebuild(subject)` 后反复调用
`engine.run_pending_jobs(limit=20)`；Server 用 `RUN_JOB_WORKER=1` 启动 worker；Remote
SDK 使用 `client.profiles.rebuild(subject_id)` 和 `client.jobs.get(...)` 查询状态。Job
是 at-least-once，handler 幂等，lease 过期会恢复，失败会 retry 或进入 dead-letter。
运维步骤见 [`durable-jobs.md`](durable-jobs.md)。

Extractor、Aggregator 和 Profile algorithm 发生语义变化时必须升版本并 rebuild；旧版本
Observation 不会与新版本混合。`0003` 到 `0006` 的旧行默认、兼容边界和不可逆 downgrade
限制见 [`migration-compatibility-0.3.0.md`](migration-compatibility-0.3.0.md)。

## 10. 导出、软删除和彻底删除

导出返回重建主体数据所需的标准化内容，包括 entities、events、evidence、memories、revisions、feature observations、feature states 和 profile snapshots：

```python
export = await engine.subjects.export(subject)
```

软删除是可重复的保留操作，会阻止普通导出、检索和上下文解析，但数据仍可由保留策略处理：

```python
await engine.subjects.delete(subject)
```

彻底删除不可恢复。Engine/API 使用一次性短期 Token：

```python
purge_token = await engine.subjects.issue_purge_token(subject)
result = await engine.subjects.purge(subject, purge_token.token)
```

Purge 会清理关系数据、全文索引和向量索引，并保留一条不含用户正文的最小责任审计记录。完整隐私边界见 [`privacy.md`](privacy.md)。

## 反馈、追踪、重放与评测闭环（v0.5）

v0.5 让调用方把「画像/上下文如何被用于决策、用户如何反馈」作为**只追加事实**显式写回，复用既有 `events` 表，不新增表或迁移。三条不变量：反馈与 trace 只存 id、受控枚举、计数与规范化 digest，**永不存正文**；scope 恒由认证层注入；派生结论的回写只能走显式纠正路径。

反馈是**计数而非标签**：`shown`/`accepted`/`rejected`/`skipped` 只进入线上统计，不会生成显式 Memory、不会改 Profile；只有带结构化 `change` 的 `modified`/`corrected` 经 `FeedbackProjectionService` 才会生成有 Event 证据的显式 Memory。

```python
from datetime import UTC, datetime
from personalization_core.domain.enums import FeedbackKind
from personalization_core.domain.feedback import FeedbackEventPayload

# 1) 记一条反馈事实（feedback 不当作标签）
await engine.feedback.record_feedback(
    subject,
    FeedbackEventPayload(
        feedback_kind=FeedbackKind.ACCEPTED,
        source="app-ui",
        idempotency_key="fb-0001",
        occurred_at=datetime.now(UTC),
    ),
)

# 2) 记调用方 trace：trace_id 由调用方生成并贯穿 context/provider/feedback
from uuid import uuid4
from personalization_core.domain.traces import ContextUsageTrace

trace_id = str(uuid4())
await engine.traces.record_context_trace(
    subject,
    ContextUsageTrace(
        trace_id=trace_id,
        context_algorithm_version="context-resolver-2.0",
        context_policy_version="context-policy-2.0",
        as_of=datetime.now(UTC),
        bundle_digest="0" * 64,
        occurred_at=datetime.now(UTC),
    ),
)

# 3) 读取授权的线上反馈聚合（只返回计数/比率，不含原始 properties）
summary = await engine.feedback.feedback_summary(
    subject, window_start=start, window_end=end
)
```

显式纠正进入后续重建、确定性非破坏重放、`ReplayReport` 读法、低置信度处置，以及离线 /
Provider 对比 / 线上三态评测的指标口径与 CLI，分别见
[`replay-and-observability-v0.5.md`](replay-and-observability-v0.5.md) 与
[`evaluation-v0.5.md`](evaluation-v0.5.md)；字段与尺寸契约见
[`feedback-contract-v0.5.md`](feedback-contract-v0.5.md)。HTTP 与 Remote SDK 走同样的
`feedback`/`traces` 入口，见 [`api.md`](api.md) 和 [`sdk-quickstart.md`](sdk-quickstart.md)。

## 10. HTTP Server 与 Remote SDK

### 启动 Server

```bash
uv sync --extra postgres
export DATABASE_URL='postgresql+asyncpg://user:password@localhost:5432/personalization'
export API_KEY='local-development-key'
export API_TENANT_ID='demo-tenant'
uv run alembic upgrade head
uv run uvicorn 'personalization_core.api.server:create_server_app' \
  --factory --port 8080
```

健康检查：

```bash
curl http://localhost:8080/v1/health/live
```

请求需要携带：

- `Authorization: Bearer <token>`；
- `X-Namespace: <namespace>`，不传时使用 `default`；
- 单事件请求的 `Idempotency-Key`，且必须与事件体中的 `idempotency_key` 一致；
- 可选的 `X-Request-Id`，服务端会在响应中返回该请求 ID。

### 使用 Remote SDK

```python
from personalization_core.sdk import AsyncPersonalizationClient


async with AsyncPersonalizationClient(
    base_url="http://localhost:8080",
    api_key="local-development-key",
    tenant_id="demo-tenant",
    namespace="demo",
) as client:
    await client.events.ingest_event("user-1", event_input)
    bundle = await client.context.resolve(
        "user-1",
        query="python",
        use_case="recommendation",
    )
```

Remote SDK 会映射稳定的服务端错误为 SDK 异常，并只对安全或幂等操作自动重试。同步客户端不能在已经运行 event loop 的线程中使用。

HTTP API 的完整错误格式、Endpoint 和请求字段见 [`api.md`](api.md) 与当前
[`openapi-0.4.0.json`](openapi-0.4.0.json)；`openapi-0.3.0.json` 及更早快照作为已发布历史快照保持不变。

## 11. 生产使用前检查

- 使用 PostgreSQL Server，而不是把单个 SQLite 文件作为多进程共享数据库；
- 替换默认开发 TokenAuthenticator，配置真实认证、密钥轮换和权限边界；
- 为每个请求固定传入正确的 tenant、namespace 和 subject；
- 为每个事件生成稳定的幂等键，并在重试时复用；
- 为派生结果配置证据引用、算法版本和插件版本；
- 明确 Memory/Event 的保留期限，并接入 `RetentionHook`；
- 检查 Provider 出站字段，避免发送不必要的用户正文、凭据或完整对话历史；
- 在发布前运行 SQLite、PostgreSQL、HTTP、SDK 和跨租户隔离测试。

## 12. 常见误区

### 写入事件后为什么没有 Feature？

Core 只保存事件事实，不猜测领域含义。需要注册领域 `FeatureExtractor`，再显式调用 `process_event` 或 `process_pending`。

### 为什么查询结果没有完整对话？

Context Resolver 的目标是返回与当前任务相关的有限上下文，而不是注入完整历史。默认只返回结构化结果、匹配 Memory、Feature State、冲突和证据引用。

### 为什么相同用户 ID 查不到另一套数据？

数据由 `(tenant_id, namespace, subject_id)` 三元组隔离。确认客户端、Header 和 SubjectRef 中的 tenant 与 namespace 是否一致。

### 没有向量数据库还能工作吗？

可以。结构化过滤和全文检索仍然可用；向量检索、Embedding 和 Reranker 都是可选端口。

### 为什么同步客户端报 event loop 错误？

同步客户端内部管理 event loop，只适合普通同步代码。在 async 函数、Notebook、ASGI handler 中改用异步 Engine 或 `AsyncPersonalizationClient`。

## 13. v0.4 Context 与 LLM 交接边界

Context 是 Core 的终点，也是调用方分析系统的起点。Core 不调用模型、不生成自然语言、
不解析自然语言，也不会把模型输出写回 Event、Evidence、Memory、FeatureState 或 Profile。

交接对象只有一个：

```python
from personalization_core.public import Candidate

analysis = await engine.context.analysis_input(
    ContextRequest(subject=subject, query="python", as_of=as_of),
    [
        Candidate(
            id="doc-7",
            content="调用方自己检索到的正文",
            source="caller-retriever",
            source_version="1",
        )
    ],
)
```

`ContextAnalysisInput` 只含 `bundle` 和 `candidates`，没有任何 persist/apply/write-back
方法；候选不落库、不进 audit、不进 Job，也从不通过 `context:resolve` 发往服务端。

如果确实要把模型结论变成事实，必须由调用方显式写入，并自带权威与来源：

```python
await engine.events.ingest_event(  # 观测到的行为
    subject,
    EventIngestionInput(
        event=EventCreate(
            event_type="assistant.feedback",
            source="my-analysis-system",
            idempotency_key="decision-20260923-001",
            occurred_at=as_of,
            schema_version="1",
            polarity=Polarity.POSITIVE,
            properties={"topic": "python"},
        )
    ),
)
await engine.memories.add_memory(  # 用户明确表达过的内容
    subject,
    MemoryCreateInput(
        key="topic.python",
        kind=MemoryKind.PREFERENCE,
        content="用户确认偏好 Python",
        target=PreferenceTarget(dimension="language", value_key="python"),
        polarity=Polarity.POSITIVE,
        actor="user",
        reason="explicit confirmation",
    ),
)
await engine.profiles.refresh(subject)
```

写入后仍遵循既有规则：明确表达优先于行为推断，冲突会被保留并返回。
完整边界见 [`context-llm-boundary.md`](context-llm-boundary.md)，字段与算法契约见
[`context-contract-v0.4.md`](context-contract-v0.4.md)。

## 相关文档

- [`README.md`](../README.md)：项目首页和最短入门。
- [`embedded-quickstart.md`](embedded-quickstart.md)：Embedded 完整示例。
- [`server-quickstart.md`](server-quickstart.md)：Server 启动示例。
- [`sdk-quickstart.md`](sdk-quickstart.md)：Remote SDK 快速开始。
- [`architecture.md`](architecture.md)：模块边界与依赖方向。
- [`data-model.md`](data-model.md)：领域模型和数据生命周期。
- [`api.md`](api.md)：HTTP API 参考。
- [`plugin-development.md`](plugin-development.md)：插件开发。
- [`privacy.md`](privacy.md)：隐私、审计和删除。
- [`inference-guide.md`](inference-guide.md)：v0.3 推断、冲突和重建。
- [`durable-jobs.md`](durable-jobs.md)：Job 运维与故障恢复。
- [`migration-compatibility-0.3.0.md`](migration-compatibility-0.3.0.md)：迁移兼容性。
- [`context-contract-v0.4.md`](context-contract-v0.4.md)：v0.4 Context 契约。
- [`context-llm-boundary.md`](context-llm-boundary.md)：Context 与 LLM 的职责边界。
