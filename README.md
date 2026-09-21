# Personalization Core

Personalization Core 是一个领域无关、证据可追溯的 memory / 用户画像核心：接收外部适配器已经标准化的事件和明确记忆，生成可重建的行为特征、画像快照和面向任务的上下文。

当前版本：`v0.1.0` · Python `>=3.11`

它不绑定业务平台、LLM、Embedding、向量数据库或具体 Web 框架。外部领域适配器只依赖稳定公共契约 [`personalization_core.public`](src/personalization_core/public.py)，Core 不反向依赖适配器。

## 项目特点

- **显式记忆优先，行为特征晚期融合**：用户明确表达的偏好、约束和指令具有更高权威；行为推断不能静默覆盖它们。冲突会保留，并在 `ProfileSnapshot` / `ContextBundle` 中返回。
- **全链路可追溯**：`Event → Evidence → Feature Observation → Feature State → Profile Snapshot → Context Bundle`。派生结果记录算法或插件版本及证据引用。
- **完整作用域隔离**：所有读写都以 `(tenant_id, namespace, subject_id)` 为边界，避免仅凭用户 ID 跨租户访问。
- **幂等且可重建**：事件按 `(subject, source, idempotency_key)` 幂等写入；事件和观察只追加，`FeatureState`、`ProfileSnapshot` 等派生数据可从原始事实重建。
- **轻量运行**：不需要 LLM、Embedding 或向量库即可运行；无向量组件时使用结构化过滤和全文匹配。
- **两种部署形态**：同一套异步应用服务支持 SQLite Embedded 和 PostgreSQL HTTP Server，Remote SDK 调用已部署的 Server。
- **协议化扩展**：Feature、Memory、语义增强、检索、审计和保留策略均通过协议接入，领域字段留在通用 JSON 属性中。
- **可控的数据治理**：默认软删除，支持导出；彻底删除需要显式 purge token，并清理关系数据与索引。

## 数据流与依赖边界

```text
Domain Adapter
      │  standardize Entity/Event; register domain plugins
      ▼
Event / Memory ──► Feature Observation ──► Feature State
      │                                      │
      └──────────────────────────────────────┼──► Profile Snapshot
                                             │
                                             └──► Context Bundle
                                                       │
                                                       ▼
                                                  Application
```

适配器只应导入 `personalization_core.public`；不要依赖 `domain`、`application`、`infrastructure` 或 SDK 实现模块。原始事件是事实来源，记忆和特征是带证据的领域无关数据。

## 选择运行方式

| 方式 | 存储 / 入口 | 适合场景 |
| --- | --- | --- |
| **Embedded** | SQLite，`PersonalizationEngine` | 单进程、本地集成、测试或轻量应用；不启动 HTTP Server |
| **HTTP Server** | PostgreSQL，FastAPI `create_server_app` | 将 Core 独立服务化，多个调用方共享同一数据边界 |
| **Remote SDK** | `AsyncPersonalizationClient` / `PersonalizationClient` 调用已部署 Server | 应用与 Core 分离部署 |

Application Service 和异步 SDK 以 `async` 为主。同步 `PersonalizationClient` 会为每次调用管理短生命周期的 event loop，只适用于当前线程没有运行中 event loop 的同步程序；在 async 函数、Notebook、ASGI handler 中必须使用异步 API。

## 快速开始

### 安装

```bash
uv sync
# 使用 PostgreSQL Server 或 PostgreSQL 测试时：
uv sync --extra postgres
```

### Embedded：SQLite

工厂方法是同步的，初始化和业务操作是异步的。下面的示例从空的内存 SQLite 完成：写入事件、添加明确记忆、刷新画像并解析上下文。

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
        await engine.events.ingest_event(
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
        context = await engine.context.resolve(
            ContextRequest(subject=subject, query="python")
        )
        assert profile.subject == subject
        assert memory.id in {hit.memory.id for hit in context.memories}


asyncio.run(main())
```

使用持久化数据库时，将 `":memory:"` 换成稳定的 SQLite 路径；父目录会自动创建。`from_sqlite()` 默认只注册 `frequency` 和 `recency_decay` 两个聚合器，**不包含领域 Feature Extractor**。因此事件写入本身不会自动生成 Feature Observation；适配器需要注册自己的 `FeatureExtractor`，再显式调用 `await engine.features.process_event(subject, event_id)` 或 `process_pending()`。详见 [`docs/embedded-quickstart.md`](docs/embedded-quickstart.md) 和 [`docs/plugin-development.md`](docs/plugin-development.md)。

### HTTP Server：PostgreSQL

先准备 PostgreSQL，再执行迁移并启动工厂：

```bash
uv sync --extra postgres

export DATABASE_URL='postgresql+asyncpg://user:password@localhost:5432/personalization'
export API_KEY='local-development-key'
export API_TENANT_ID='demo-tenant'

uv run alembic upgrade head
uv run uvicorn 'personalization_core.api.server:create_server_app' --factory --port 8080
```

`DATABASE_URL` 是必需项；`API_KEY` 与 `API_TENANT_ID` 未设置时会使用开发默认值。默认 `TokenAuthenticator` 是静态开发认证配置，只适合本地开发；生产环境应自行创建 Engine，并通过 `create_app(..., authenticator=...)` 注入真实认证器和密钥轮换策略。完整请求示例见 [`docs/server-quickstart.md`](docs/server-quickstart.md)。

### Remote SDK：调用已部署 Server

异步应用使用 `AsyncPersonalizationClient`。`base_url` 可以是 Server 根地址，也可以已经带 `/v1`，客户端会自动规范化。

```python
import asyncio
from datetime import UTC, datetime

from personalization_core.public import EventCreate, EventIngestionInput, Polarity
from personalization_core.sdk import AsyncPersonalizationClient


async def load_context() -> None:
    async with AsyncPersonalizationClient(
        base_url="http://localhost:8080",  # 也可以是 http://localhost:8080/v1
        api_key="local-development-key",
        tenant_id="demo-tenant",
        namespace="demo",
    ) as client:
        event = EventIngestionInput(
            event=EventCreate(
                event_type="article.viewed",
                source="demo",
                idempotency_key="view-1",
                occurred_at=datetime.now(UTC),
                schema_version="1",
                polarity=Polarity.POSITIVE,
                properties={"topic": "python"},
            )
        )
        await client.events.ingest_event("user-1", event)
        bundle = await client.context.resolve(
            "user-1", query="python", use_case="recommendation"
        )
        print(bundle.estimated_tokens)


if __name__ == "__main__":
    asyncio.run(load_context())
```

同步 `PersonalizationClient` 提供相同的远程 operation names，但不能在已有 event loop 中使用；在该场景调用会抛出 `SyncClientInAsyncContextError`。

## 核心概念与可靠性语义

| 概念 | 作用 | 可靠性 / 生命周期 |
| --- | --- | --- |
| `SubjectRef` | `(tenant_id, namespace, subject_id)` 完整主体作用域 | 所有操作必须携带；主体可软删除，purge 需二次确认 |
| `Event` | 已标准化的行为事实，带 `source`、`idempotency_key` 和时间 | 只追加；相同幂等内容重放，内容变化返回冲突 |
| `MemoryRecord` | 偏好、约束、目标、事实或指令 | 可修订但不覆盖历史；保留 `revision` 和证据；`explicit` 优先于推断 |
| `FeatureObservation` / `FeatureState` | 插件产生的单次观察 / 长短期聚合 | Observation 只追加；State 只能由观察重建和覆盖，记录聚合器版本 |
| `ProfileSnapshot` | Memory 与 Feature State 的晚期融合结果 | 不可变、按版本新增；冲突和证据引用随快照保留 |
| `ContextBundle` | 针对当前 query / use case 的有限上下文 | 面向任务而非全量画像；硬约束优先，`token_budget` 下不得静默删除 |

显式记忆和行为特征冲突时，结果不会被简单平均或覆盖；解析结果会标记冲突类型并携带双方证据。上下文解析默认可退回结构化与全文检索，不要求向量索引。

## 扩展插件

通过 `FeatureExtractorRegistry` 注册稳定版本的插件协议：

- `FeatureExtractor`：从通用 `Event` / `Entity` 生成 `FeatureObservationDraft`。
- `FeatureAggregator`：从 Observation 生成可重建的 `FeatureState`。v0.1 默认只有 `frequency` 与 `recency_decay`，没有任何领域 Extractor。
- `MemoryExtractor`：从调用方提供的消息生成候选记忆；Core 不内置具体模型 Provider。
- `SemanticEnricher`：为通用 Entity 补充结构化语义属性。
- `Embedder`、`VectorIndex`、`FullTextIndex`、`Reranker`：按需扩展检索链路；缺少 Embedder / VectorIndex 时仍可使用结构化和全文路径。
- `AuditSink`、`RetentionHook`：接入审计输出和外部保留 / 归档策略。

事件写入后，适配器必须显式调用 `process_event()` 或 `process_pending()` 才会运行已注册的 Feature Extractor。v0.1 不包含具体 OpenAI provider；Provider 由部署方通过端口注入。

## 配置、API 与文档导航

- 架构与依赖边界：[`docs/architecture.md`](docs/architecture.md)
- 数据模型与不可变 / 可重建语义：[`docs/data-model.md`](docs/data-model.md)
- HTTP API 与错误、幂等、删除契约：[`docs/api.md`](docs/api.md)
- Embedded / Server / Remote SDK：[`docs/embedded-quickstart.md`](docs/embedded-quickstart.md)、[`docs/server-quickstart.md`](docs/server-quickstart.md)、[`docs/sdk-quickstart.md`](docs/sdk-quickstart.md)
- 插件协议：[`docs/plugin-development.md`](docs/plugin-development.md)
- 隐私、导出、软删除与 purge：[`docs/privacy.md`](docs/privacy.md)
- 迁移兼容性：[`docs/migration-compatibility-0.1.0.md`](docs/migration-compatibility-0.1.0.md)
- v0.1.0 OpenAPI snapshot：[`docs/openapi-0.1.0.json`](docs/openapi-0.1.0.json)
- 发布记录：[`CHANGELOG.md`](CHANGELOG.md)

公共适配器契约集中在 [`src/personalization_core/public.py`](src/personalization_core/public.py)，HTTP API 基础路径为 `/v1`。Server 使用 `DATABASE_URL`、`API_KEY`、`API_TENANT_ID`；Remote SDK 还需要 `base_url`、`tenant_id`、`namespace`。

## 开发与验证

```bash
make check          # 格式检查、ruff、pyright、unit tests
make test-matrix    # unit / contract / integration / e2e
make build          # 构建 wheel 与 source distribution
make release-check  # check + test-matrix + build + release smoke
```

PostgreSQL 集成测试需要显式设置 `POSTGRES_TEST_URL`；external 标记的评估需要显式设置 `EVAL_EXTERNAL=1`，不会因默认测试命令自动调用外部 Provider。各命令的完整范围以 [`Makefile`](Makefile) 为准。

## 边界与非目标

Personalization Core 不负责调用平台 API、平台认证、Cookie / OAuth 或业务写操作；这些属于 Domain Adapter 或应用自身。v0.1 也不提供推荐候选生成或排序、协同过滤、双塔模型、强化学习、图数据库或分布式任务队列。后台处理由进程内或调用方驱动，不能当作分布式推荐平台使用。

## 发布信息

`v0.1.0` 是首个公开版本，冻结了公共 DTO 导出和插件协议。发布变更见 [`CHANGELOG.md`](CHANGELOG.md)，HTTP operation 基线见 [`docs/openapi-0.1.0.json`](docs/openapi-0.1.0.json)。
