# Personalization Core

Personalization Core 是一个与业务领域无关的用户记忆和画像核心。它接收已经标准化的用户事件与明确记忆，生成带证据的行为特征、画像快照和面向当前任务的上下文。

如果你的应用需要回答下面的问题，Core 可以作为底层能力：

- 这个用户明确说过什么？
- 用户最近关注什么，长期兴趣是什么？
- 当前任务需要哪些记忆、约束和证据？
- 用户数据如何按租户、命名空间和用户隔离、导出或删除？

当前版本：`v0.4.0` · Python `>=3.11` · Apache-2.0

## 先选择运行方式

| 方式 | 入口 | 适合场景 |
| --- | --- | --- |
| Embedded | `PersonalizationEngine` + SQLite | 单进程应用、本地工具、测试和轻量服务 |
| HTTP Server | FastAPI + PostgreSQL | Core 独立部署，多个应用共享同一服务 |
| Remote SDK | `AsyncPersonalizationClient` 或 `PersonalizationClient` | 应用通过 Python SDK 调用已部署的 Server |

第一次使用建议从 Embedded 开始。它不启动 HTTP 服务，也不需要 PostgreSQL、LLM、Embedding 或向量数据库。

## 五分钟运行第一个流程

从仓库安装开发依赖：

```bash
uv sync
```

下面的程序会完成：创建 SQLite 数据库、写入一条事件、保存一个明确偏好、生成画像快照，并解析当前上下文。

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

    occurred_at = datetime.now(UTC)
    async with PersonalizationEngine.from_sqlite(
        "./data/personalization.sqlite"
    ) as engine:
        created = await engine.events.ingest_event(
            subject,
            EventIngestionInput(
                event=EventCreate(
                    event_type="article.viewed",
                    source="demo",
                    idempotency_key="view-1",
                    occurred_at=occurred_at,
                    schema_version="1",
                    polarity=Polarity.POSITIVE,
                    properties={"topic": "python"},
                )
            ),
        )
        assert created.status.value == "created"

        replayed = await engine.events.ingest_event(
            subject,
            EventIngestionInput(
                event=EventCreate(
                    event_type="article.viewed",
                    source="demo",
                    idempotency_key="view-1",
                    occurred_at=occurred_at,
                    schema_version="1",
                    properties={"topic": "python"},
                )
            ),
        )
        assert replayed.status.value == "replayed"

        await engine.memories.add(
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
        print(profile.version, context.estimated_tokens)


asyncio.run(main())
```

事件写入是事实记录，不会自动产生领域特征。要从事件生成 Feature Observation，需要注册领域自己的 `FeatureExtractor`，然后调用 `engine.features.process_event(...)` 或 `process_pending(...)`。详见 [`docs/user-guide.md`](docs/user-guide.md) 和 [`docs/plugin-development.md`](docs/plugin-development.md)。

## 它如何工作

```text
Domain Adapter
  └─ 标准化 Entity / Event，并注册领域插件
       ↓
Event + Memory + Evidence
       ↓
Feature Observation → Feature State
       ↓
Profile Snapshot → Context Bundle（结构化视图 + 来源 + 构建元数据）
       ↓
CandidateSet（调用方自己的候选）
       ↓
Agent / Application / Recommender → 可选 LLM
```

Core 保存原始事件这一事实来源；Memory、Feature State、Profile Snapshot 和 Context Bundle 都是带证据、可审计或可重建的派生结果。

Context Bundle 交给调用方后即结束：Core 不调用 LLM、不生成或解析自然语言，也不会把模型答案写回事实。候选（Candidate）和模型输出始终属于调用方；要把结论变成事实，必须显式写入 Event 或 Memory。边界定义见 [`docs/context-llm-boundary.md`](docs/context-llm-boundary.md)。

从 v0.5 起，调用方可把「上下文如何被使用、用户如何反馈」也作为**只追加事实**显式写回：`feedback.recorded`、`trace.context_usage`、`trace.provider_execution` 三类 Event 复用既有事件存储，不新增表或迁移；显式纠正经治理生成带 Event 证据的显式 Memory，并可在隔离单元里对 Feature/Profile/Context 做**确定性、非破坏**重放与离线/Provider/线上三态评测。反馈是计数而非标签，任何报告与汇总都不含正文。用法与边界见 [`docs/replay-and-observability-v0.5.md`](docs/replay-and-observability-v0.5.md) 和 [`docs/evaluation-v0.5.md`](docs/evaluation-v0.5.md)。

## 最重要的三个概念

| 概念 | 你可以把它理解为 | 关键语义 |
| --- | --- | --- |
| `Event` | 用户做过什么 | 只追加；通过 `idempotency_key` 支持安全重放 |
| `Memory` | 用户明确表达或经确认的事实、偏好、约束、目标或指令 | 可修订；保留 revision 和证据；明确记忆优先于行为推断 |
| `ContextBundle` | 当前任务真正需要的上下文 | 硬约束与冲突优先，永不静默丢弃；包含相关记忆、近期/长期兴趣、明确与推断偏好，每项都带 score、confidence、来源与证据引用，外加可重放的 `metadata` 和 `truncation` |

所有数据都属于 `(tenant_id, namespace, subject_id)`。Core 不允许仅凭一个用户 ID 查询数据。

## 接下来阅读什么

- [`docs/user-guide.md`](docs/user-guide.md)：按任务学习如何记录事件、管理记忆、生成画像、解析上下文、部署和删除数据。
- [`docs/embedded-quickstart.md`](docs/embedded-quickstart.md)：完整的 SQLite Embedded 示例。
- [`docs/low-cost-ingestion.md`](docs/low-cost-ingestion.md)：最小 Event、Mapper、Adapter 选择和 v0.1 迁移说明。
- [`docs/server-quickstart.md`](docs/server-quickstart.md)：启动 PostgreSQL HTTP Server。
- [`docs/sdk-quickstart.md`](docs/sdk-quickstart.md)：使用远程 Python SDK。
- [`docs/api.md`](docs/api.md)：HTTP API、幂等、错误和删除契约。
- [`docs/data-model.md`](docs/data-model.md)：领域模型和数据生命周期。
- [`docs/plugin-development.md`](docs/plugin-development.md)：开发 Feature Extractor 和其他插件。
- [`docs/inference-guide.md`](docs/inference-guide.md)：Event 到 candidate/established、冲突和重建的完整流程。
- [`docs/durable-jobs.md`](docs/durable-jobs.md)：Embedded drain、Server worker、lease、retry 和故障恢复。
- [`docs/migration-compatibility-0.3.0.md`](docs/migration-compatibility-0.3.0.md)：v0.2→v0.3 迁移和回滚限制。
- [`docs/context-contract-v0.4.md`](docs/context-contract-v0.4.md)：v0.4 Context 分栏、排序、token 预算和重放契约。
- [`docs/feedback-contract-v0.5.md`](docs/feedback-contract-v0.5.md)：v0.5 反馈、追踪、重放与评测的字段契约。
- [`docs/replay-and-observability-v0.5.md`](docs/replay-and-observability-v0.5.md)：如何上报反馈/trace、解读重放报告与低置信度处置。
- [`docs/evaluation-v0.5.md`](docs/evaluation-v0.5.md)：离线评测、Provider 对比与线上反馈指标的边界和口径。
- [`docs/context-llm-boundary.md`](docs/context-llm-boundary.md)：Context 与调用方 LLM/排序系统的职责边界。
- [`docs/privacy.md`](docs/privacy.md)：导出、软删除、purge、审计和 Provider 数据出站边界。
- [`docs/architecture.md`](docs/architecture.md)：模块边界和依赖方向。

## HTTP Server 和 Remote SDK

安装 PostgreSQL 依赖并配置数据库：

```bash
uv sync --extra postgres
export DATABASE_URL='postgresql+asyncpg://user:password@localhost:5432/personalization'
export API_KEY='local-development-key'
export API_TENANT_ID='demo-tenant'
uv run alembic upgrade head
uv run uvicorn 'personalization_core.api.server:create_server_app' \
  --factory --port 8080
```

Server 的 API 基础路径是 `/v1`。本地开发可以使用默认静态 Token；生产环境应注入真实认证器并自行管理密钥轮换。

v0.3 的异步派生操作使用 `POST /v1/subjects/{subject_id}/profiles:rebuild` 返回 Job，
再用 `GET /v1/subjects/{subject_id}/jobs/{job_id}` 查询状态。Embedded 和 Remote SDK
分别使用 `enqueue_profile_rebuild`/`profiles.rebuild`；可复制流程见
[`docs/inference-guide.md`](docs/inference-guide.md)。

异步应用使用 `AsyncPersonalizationClient`：

```python
from personalization_core.sdk import AsyncPersonalizationClient

async with AsyncPersonalizationClient(
    base_url="http://localhost:8080",
    api_key="local-development-key",
    tenant_id="demo-tenant",
    namespace="demo",
) as client:
    context = await client.context.resolve(
        "user-1", query="python", use_case="recommendation"
    )
```

同步的 `PersonalizationClient` 适合没有运行中 event loop 的普通同步程序；在 async 函数、Notebook 或 ASGI handler 中必须使用异步客户端。

## 边界

Personalization Core 不负责：

- 调用 Bilibili、YouTube、GitHub 等平台 API；
- 平台登录、Cookie、OAuth 或业务写操作；
- 直接绑定某个 LLM、Embedding、向量数据库或推荐模型；
- 生成推荐候选、排序、协同过滤或强化学习结果。

平台数据应由独立 Domain Adapter 标准化后再交给 Core。适配器只依赖 [`personalization_core.public`](src/personalization_core/public.py)，不要导入 Core 的内部实现模块。

## 开发与验证

```bash
make check
make test-matrix
make build
make release-check
```

PostgreSQL 集成测试需要设置 `POSTGRES_TEST_URL`；需要外部 Provider 的评测需要显式设置 `EVAL_EXTERNAL=1`。完整命令说明见 [`Makefile`](Makefile)。

## 许可证

本项目按 [Apache License 2.0](LICENSE) 发布。第三方依赖和独立适配器的许可证以各自项目声明为准。
