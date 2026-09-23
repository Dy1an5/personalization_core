# Personalization Core 调用说明

本文说明调用 Core 时需要构造哪些对象，以及 Embedded、Remote SDK、HTTP 和本地 Web 的区别。

## 1. 数据隔离 Scope

所有数据都属于：

```text
tenant_id + namespace + subject_id
```

Embedded 调用需要显式构造 `SubjectRef`：

```python
from personalization_core.public import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)

subject = SubjectRef(
    tenant_id=TenantId("demo-tenant"),
    namespace=Namespace("default"),
    subject_id=SubjectId("user-001"),
)
```

HTTP 调用不在 body 中传 Scope：

- `tenant_id`：来自 Bearer Token
- `namespace`：来自 `X-Namespace`
- `subject_id`：来自 URL

## 2. 初始化本地 SQLite

### 异步调用

```python
from personalization_core.public import PersonalizationEngine

async with PersonalizationEngine.from_sqlite("./personalization.db") as engine:
    await engine.initialize()
    # 使用 engine.events / memories / context 等接口
```

### 同步调用

```python
from personalization_core.sdk import PersonalizationClient

client = PersonalizationClient.from_sqlite("./personalization.db")
try:
    # 使用 client.events / memories / context 等接口
    pass
finally:
    client.close()
```

同步客户端不能在已有事件循环的 async 函数、ASGI handler 或 Notebook 中使用。

## 3. 写入 Event

### Event 必填字段

```text
event_type
source
idempotency_key
occurred_at（必须带时区）
schema_version
```

### 最小 Event

```python
from datetime import UTC, datetime

from personalization_core.public import EventCreate, EventIngestionInput

event_input = EventIngestionInput(
    event=EventCreate(
        event_type="article.viewed",
        source="my-app",
        idempotency_key="view-20260923-001",
        occurred_at=datetime.now(UTC),
        schema_version="1",
    )
)

result = await engine.events.ingest_event(subject, event_input)
```

结果状态：

```text
created   第一次写入
replayed  相同 Scope、source、idempotency_key 且内容完全相同
```

相同幂等键但内容变化会返回 `IDEMPOTENCY_CONFLICT`。

### Event 完整字段

```python
from personalization_core.public import Polarity

event_input = EventIngestionInput(
    event=EventCreate(
        event_type="article.viewed",
        source="my-app",
        idempotency_key="view-article-001",
        value=1.0,
        polarity=Polarity.POSITIVE,
        properties={
            "article_id": "article-001",
            "topic": "python",
            "duration_seconds": 120,
        },
        occurred_at=datetime.now(UTC),
        schema_version="1",
    )
)
```

`polarity` 可选值：`positive`、`neutral`、`negative`、`unknown`。

### Event 关联 Entity

先创建或更新 Entity：

```python
from personalization_core.public import EntityCreate

await engine.events.upsert_entity(
    subject,
    EntityCreate(
        entity_type="article",
        external_id="article-001",
        attributes={"title": "Python 入门", "category": "programming"},
        content_text="Python 基础教程",
        schema_version="1",
    ),
)
```

再在 Event 中引用：

```python
from personalization_core.public import EntityRef

event_input = EventIngestionInput(
    event=EventCreate(
        event_type="article.viewed",
        source="my-app",
        idempotency_key="view-article-001",
        entity=EntityRef(
            subject=subject,
            entity_type="article",
            external_id="article-001",
        ),
        occurred_at=datetime.now(UTC),
        schema_version="1",
    )
)
```

Entity 必须属于同一个 Subject Scope。

### Event 带 Evidence

```python
from personalization_core.public import EvidenceCreate, EvidenceSourceType

event_input = EventIngestionInput(
    event=EventCreate(
        event_type="user.preference.updated",
        source="conversation",
        idempotency_key="preference-update-001",
        occurred_at=datetime.now(UTC),
        schema_version="1",
    ),
    evidence=EvidenceCreate(
        source_type=EvidenceSourceType.CONVERSATION,
        source_ref="conversation-message-001",
        excerpt="用户明确表示喜欢 Python",
        metadata={"channel": "chat"},
        occurred_at=datetime.now(UTC),
    ),
)
```

Evidence 来源包括：`conversation`、`event`、`user`、`system`、`import`。

### 批量 Event

```python
from personalization_core.public import BatchMode

result = await engine.events.ingest_batch(
    subject,
    [event_input],
    mode=BatchMode.ATOMIC,
)
```

- `ATOMIC`：一条失败，整体失败。
- `BEST_EFFORT`：每条独立处理。

## 4. 写入 Memory

### Memory 必填字段

```text
key
kind
content
```

```python
from personalization_core.public import MemoryCreateInput, MemoryKind

memory = await engine.memories.add(
    subject,
    MemoryCreateInput(
        key="preference.language",
        kind=MemoryKind.PREFERENCE,
        content="用户喜欢 Python",
    ),
)
```

`kind` 可选值：

```text
preference
constraint
goal
fact
instruction
```

### Memory 完整字段

```python
from personalization_core.public import PreferenceTarget

memory = await engine.memories.add(
    subject,
    MemoryCreateInput(
        key="preference.language",
        kind=MemoryKind.PREFERENCE,
        content="用户喜欢 Python",
        structured_value={"language": "python"},
        target=PreferenceTarget(
            dimension="language",
            value_key="python",
        ),
        polarity=Polarity.POSITIVE,
        confidence=0.95,
        actor="user",
        reason="用户明确表达",
    ),
)
```

### Memory Scope

```python
# 全局记忆，scope_value 必须为空
MemoryCreateInput(
    key="preference.language",
    kind=MemoryKind.PREFERENCE,
    content="用户喜欢 Python",
    scope=MemoryScope.GLOBAL,
)

# 非全局记忆必须提供 scope_value
MemoryCreateInput(
    key="preference.response_style",
    kind=MemoryKind.PREFERENCE,
    content="写代码时回答简洁",
    scope=MemoryScope.USE_CASE,
    scope_value="coding",
)

MemoryCreateInput(
    key="preference.topic",
    kind=MemoryKind.PREFERENCE,
    content="用户关注人工智能",
    scope=MemoryScope.TOPIC,
    scope_value="ai",
)

MemoryCreateInput(
    key="preference.article",
    kind=MemoryKind.PREFERENCE,
    content="用户喜欢这篇文章",
    scope=MemoryScope.ENTITY,
    scope_value="article-001",
)
```

### Memory 有效时间

```python
from datetime import timedelta

now = datetime.now(UTC)

MemoryCreateInput(
    key="goal.current_project",
    kind=MemoryKind.GOAL,
    content="用户当前在开发推荐系统",
    valid_from=now,
    valid_until=now + timedelta(days=30),
)
```

### Memory 更新和状态操作

```python
from personalization_core.public import MemoryPatchInput

updated = await engine.memories.patch(
    subject,
    memory.id,
    MemoryPatchInput(
        expected_revision=memory.revision,
        content="用户非常喜欢 Python",
        confidence=0.99,
        actor="user",
        reason="用户再次确认",
    ),
)
```

确认、恢复、删除都需要 `memory_id`、`expected_revision`、`actor`、`reason`：

```python
await engine.memories.confirm(subject, memory.id, memory.revision, "user", "用户确认")
await engine.memories.restore(subject, memory.id, memory.revision, "user", "恢复记忆")
await engine.memories.delete(subject, memory.id, memory.revision, "user", "用户要求删除")
```

### 从对话提取 Memory

```python
from personalization_core.public import ConversationMessage

messages = [
    ConversationMessage(
        role="user",
        content="我喜欢 Python，不喜欢 Java",
        occurred_at=datetime.now(UTC),
        evidence_ref="conversation-message-001",
        metadata={"channel": "chat"},
    )
]

result = await engine.memories.extract(subject, messages)
```

## 5. 读取 Context

### 最简单的 Context

```python
from personalization_core.public import ContextRequest

bundle = await engine.context.resolve(
    ContextRequest(
        subject=subject,
        query="用户喜欢什么编程语言？",
    )
)
```

### 完整 ContextRequest

```python
request = ContextRequest(
    subject=subject,
    query="推荐适合用户的 Python 内容",
    use_case="recommendation",
    topic="python",
    entity="article-001",
    as_of=datetime.now(UTC),
    token_budget=1200,
    recent_limit=5,
    long_term_limit=10,
    include_inferred=True,
    policy_version="context-policy-2.0",
)

bundle = await engine.context.resolve(request)
```

Context 不接收候选正文，也不调用 LLM。候选内容需要在调用方本地组合：

```python
analysis_input = await engine.context.analysis_input(
    request,
    candidates=[
        {"id": "article-001", "title": "Python Asyncio"},
        {"id": "article-002", "title": "Java 入门"},
    ],
)
```

## 6. Feedback

```python
from personalization_core.public import FeedbackEventPayload, FeedbackKind

feedback = FeedbackEventPayload(
    feedback_kind=FeedbackKind.ACCEPTED,
    source="app-ui",
    occurred_at=datetime.now(UTC),
)

await engine.feedback.record_feedback(subject, feedback)
```

反馈类型：

```text
shown / accepted / rejected / skipped / modified / corrected
```

带决策和目标：

```python
FeedbackEventPayload(
    feedback_kind=FeedbackKind.ACCEPTED,
    source="recommendation-ui",
    trace_id="2c4c0e54-6b8d-4df1-8a7d-2fdc1d3f0b11",
    decision_id="decision-001",
    target_type="article",
    target_id="article-001",
    metadata={"position": 1, "surface": "home"},
    occurred_at=datetime.now(UTC),
)
```

`target_type` 和 `target_id` 必须同时提供。

### 结构化纠正

```python
from personalization_core.public import FeedbackAssertion, FeedbackChange

FeedbackEventPayload(
    feedback_kind=FeedbackKind.CORRECTED,
    source="app-ui",
    decision_id="decision-001",
    target_type="preference",
    target_id="language",
    change=FeedbackChange(
        slot_dimension="language",
        slot_value_key="python",
        assertion=FeedbackAssertion.SET,
        value="python",
        polarity=Polarity.POSITIVE,
    ),
    occurred_at=datetime.now(UTC),
)
```

`FeedbackAssertion`：`SET`、`CLEAR`、`AFFIRM`、`NEGATE`。

## 7. Trace

### Context Trace

```python
from personalization_core.public import ContextUsageTrace

trace = ContextUsageTrace(
    trace_id="2c4c0e54-6b8d-4df1-8a7d-2fdc1d3f0b11",
    context_algorithm_version="context-1.0",
    context_policy_version="context-policy-2.0",
    as_of=datetime.now(UTC),
    memory_ids=[str(memory.id)],
    feature_state_keys=["topic:python"],
    evidence_ids=[],
    section_counts={"explicit_preferences": 1},
    bundle_digest="a" * 64,
    occurred_at=datetime.now(UTC),
)

await engine.traces.record_context_trace(subject, trace)
```

要求：`trace_id` 是 UUID，`bundle_digest` 是 64 位小写十六进制字符串。

### Provider Trace

```python
from personalization_core.public import ProviderExecutionTrace, TraceStatus

trace = ProviderExecutionTrace(
    trace_id="390e8400-e29b-41d4-a716-446655440000",
    context_trace_id="2c4c0e54-6b8d-4df1-8a7d-2fdc1d3f0b11",
    provider_name="my-ranker",
    provider_version="2026.09",
    input_contract_version="context-analysis-1.0",
    decision_id="decision-001",
    status=TraceStatus.OK,
    result_digest="b" * 64,
    result_summary={"selected_count": 3, "latency_ms": 42},
    occurred_at=datetime.now(UTC),
)

await engine.traces.record_provider_trace(subject, trace)
```

Provider 状态：`ok`、`error`、`skipped`。`error` 状态必须填写 `error_code`。
Trace 不能包含 Prompt、候选正文或原始模型输出。

## 8. Feedback 汇总

```python
summary = await engine.feedback.feedback_summary(
    subject,
    window_start=datetime(2026, 9, 1, tzinfo=UTC),
    window_end=datetime(2026, 10, 1, tzinfo=UTC),
)
```

时间窗口是左闭右开：`window_start <= time < window_end`。

## 9. 查询、Profile 和 Subject 管理

```python
events = await engine.events.list(subject)
memories = await engine.memories.list(subject)
profile = await engine.profiles.refresh(subject)
latest_profile = await engine.profiles.get_latest(subject)
exported = await engine.subjects.export(subject)
```

分页和过滤使用 `Page`、`EventFilter`、`MemoryFilter`：

```python
from personalization_core.ports.repositories import EventFilter, Page

events = await engine.events.list(
    subject,
    filters=EventFilter(event_type="article.viewed"),
    page=Page(limit=50, offset=0),
)
```

Subject 软删除：

```python
await engine.subjects.delete(subject)
```

彻底清理：

```python
token = await engine.subjects.issue_purge_token(subject)
await engine.subjects.purge(subject, token.token)
```

## 10. Remote SDK

```python
from personalization_core.sdk import AsyncPersonalizationClient

async with AsyncPersonalizationClient(
    base_url="http://127.0.0.1:8000",
    api_key="token",
    tenant_id="demo-tenant",
    namespace="default",
) as client:
    result = await client.events.ingest_event("user-001", event_input)
    memory = await client.memories.add("user-001", memory_input)
    context = await client.context.resolve(
        "user-001",
        query="用户喜欢什么语言？",
    )
```

Embedded 和 Remote 的主要区别：

```python
# Embedded
await engine.events.ingest_event(subject, event_input)

# Remote
await client.events.ingest_event("user-001", event_input)
```

Remote SDK 自动发送 Bearer Token、Tenant 和 Namespace。

## 11. 直接 HTTP API

Event：

```http
POST /v1/subjects/user-001/events
Authorization: Bearer token
X-Namespace: default
Idempotency-Key: view-001
Content-Type: application/json
```

```json
{
  "event": {
    "event_type": "article.viewed",
    "source": "my-app",
    "idempotency_key": "view-001",
    "occurred_at": "2026-09-23T10:00:00Z",
    "schema_version": "1",
    "polarity": "positive",
    "properties": {"topic": "python"}
  }
}
```

Memory：

```http
POST /v1/subjects/user-001/memories
```

```json
{
  "key": "preference.language",
  "kind": "preference",
  "content": "用户喜欢 Python",
  "polarity": "positive",
  "scope": "global",
  "confidence": 1.0
}
```

Context：

```http
POST /v1/subjects/user-001/context:resolve
```

```json
{
  "query": "用户喜欢什么编程语言？",
  "topic": "python",
  "token_budget": 1200,
  "include_inferred": true
}
```

Feedback 和 Trace 的 body 分别是：

```json
{"feedback": {"feedback_kind": "accepted", "source": "app-ui", "occurred_at": "2026-09-23T10:00:00Z"}}
```

```json
{"trace": {"trace_id": "390e8400-e29b-41d4-a716-446655440000", "provider_name": "my-ranker", "provider_version": "2026.09", "input_contract_version": "context-analysis-1.0", "status": "ok", "occurred_at": "2026-09-23T10:00:00Z"}}
```

## 12. 最小完整流程

```python
async with PersonalizationEngine.from_sqlite("./personalization.db") as engine:
    await engine.initialize()

    subject = SubjectRef(
        tenant_id=TenantId("local"),
        namespace=Namespace("default"),
        subject_id=SubjectId("user-001"),
    )

    await engine.events.ingest_event(
        subject,
        EventIngestionInput(
            event=EventCreate(
                event_type="article.viewed",
                source="my-app",
                idempotency_key="article-viewed-001",
                occurred_at=datetime.now(UTC),
                schema_version="1",
                properties={"article_id": "article-001", "topic": "python"},
            )
        ),
    )

    await engine.memories.add(
        subject,
        MemoryCreateInput(
            key="preference.language",
            kind=MemoryKind.PREFERENCE,
            content="用户喜欢 Python",
            polarity=Polarity.POSITIVE,
        ),
    )

    context = await engine.context.resolve(
        ContextRequest(
            subject=subject,
            query="用户喜欢什么语言？",
        )
    )
```
