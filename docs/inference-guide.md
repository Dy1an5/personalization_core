# v0.3 推断使用指南

本文说明 Core v0.3 的平台中立推断流程。Core 只处理标准化的 Event、Memory 和
Evidence；领域适配器负责把平台对象转换为这些公共 DTO。本文示例使用 generic
`article.viewed`，不依赖真实平台或用户数据。

## 一条完整链路

```text
Event + Evidence
    -> FeatureObservation (extractor@exact-version)
    -> FeatureState (aggregator@exact-version)
    -> candidate / established / expired
    -> Memory projection + ProfileSnapshot
    -> ContextBundle
```

原始 Event 是事实来源。Observation、FeatureState、inferred Memory 和 Profile 都是带
版本与证据引用的派生投影，可以从事实重建。所有操作必须使用完整的
`(tenant_id, namespace, subject_id)`。

## 五类 confidence 因素

默认 `frequency@2.0` 和 `recency_decay@2.0` 分别提供以下独立因素：

| 因素 | 含义 |
| --- | --- |
| `source_reliability` | 来源或 Extractor 对来源本身的可靠性 |
| `behavior_strength` | 事件的有符号行为强度，取 `abs(score)` |
| `evidence_sufficiency` | 证据数量是否足够 |
| `temporal_freshness` | 证据相对当前 `as_of` 的新鲜程度 |
| `model_confidence` | Extractor 或模型对该观察的置信度 |
| `consistency` | 正、负、中性信号的一致程度 |

`overall` 是当前聚合算法的版本化结果，不代表通用概率。默认治理门槛是至少 3 条证据、
`overall >= 0.6`、`consistency >= 0.6`。一次行为可以生成 candidate，但不进入正式
Profile preference；达到治理条件后才可能成为 established。

短期和长期结果使用相同事实集合但不同时间衰减：默认短期半衰期 7 天、长期半衰期
30 天。有效性使用半开区间 `[valid_from, valid_until)`；`as_of` 等于 `valid_until`
时已过期。

## 显式优先与冲突

显式或 confirmed Memory 不会被行为推断覆盖。冲突解析的有效值使用显式侧，但结果仍
保留行为侧、显式侧和两侧的 Evidence 引用；无法安全决定时返回
`unresolved_conflict`，不能静默平均或删除冲突。

Profile 的 `preferences` 只放正式解析结果，`candidates` 单独返回。inferred Memory
创建时使用 `authority=inferred`、`state=candidate`，并携带 producer/pipeline、来源
Feature key、Evidence 和有效期。

## 重建

增量处理和完整重建必须选择相同的 pipeline name/version、exact plugin refs、治理策略、
Profile resolver version 和 `as_of`。重建只替换选定 pipeline 的派生投影，不删除事实或
历史 Observation。相同输入和版本重复重建应得到相同 projection digest；改变 Extractor、
Aggregator 或 Profile algorithm 时，应明确升级版本并重新 rebuild。

### Embedded

事实写入和插件处理仍使用异步 Engine；需要持久任务时，可提交 Profile rebuild 并显式
drain 本地 worker：

```python
async with PersonalizationEngine.from_sqlite("./data/personalization.sqlite") as engine:
    accepted = await engine.enqueue_profile_rebuild(subject)
    while True:
        result = await engine.run_pending_jobs(limit=20)
        if result.claimed == 0:
            break
    status = await engine.get_job(subject, accepted.id)
    profile = await engine.profiles.get_latest(subject)
```

`run_pending_jobs()` 是一次 drain，不是永不退出的服务循环；生产应用可以在自己的调度
器中反复调用或使用 `start_job_worker()`。

### HTTP Server

先用既有 Event/Memory 接口写入事实，再异步提交 Profile rebuild：

```bash
curl -X POST http://localhost:8080/v1/subjects/user-1/profiles:rebuild \
  -H 'Authorization: Bearer local-development-key' \
  -H 'X-Namespace: demo' -H 'Content-Type: application/json' \
  -d '{"horizon":"long_term"}'
```

响应为 HTTP 202，`data` 中只包含 `id`、`kind`、`status`、`created_at`。使用返回的 Job
ID 查询同一完整 scope 下的状态：

```bash
curl http://localhost:8080/v1/subjects/user-1/jobs/JOB_UUID \
  -H 'Authorization: Bearer local-development-key' \
  -H 'X-Namespace: demo'
```

Server 默认不启动 worker。设置 `RUN_JOB_WORKER=1`，并按部署需要设置
`JOB_WORKER_BATCH_SIZE` 与 `JOB_WORKER_POLL_INTERVAL`；也可以将 worker 作为独立进程
通过同一 PostgreSQL durable queue 执行。`profiles:refresh` 仍是同步兼容接口。

### Remote SDK

```python
accepted = await client.profiles.rebuild("user-1")
while True:
    status = await client.jobs.get("user-1", accepted.id)
    if status is not None and status.status.value in {"succeeded", "dead_letter"}:
        break
    await asyncio.sleep(0.5)
profile = await client.profiles.get_latest("user-1")
```

Remote SDK 与 HTTP 使用同一 Application Service 语义；同步 `PersonalizationClient` 提供
相同的操作名，但不得在已有 event loop 中使用。

## 版本升级与评测边界

Extractor、Aggregator 和 Profile algorithm 的版本是 provenance 的一部分；改变其语义
必须使用新版本，不能覆盖旧版本含义。升级后运行对应 pipeline 的 rebuild，并保存旧版本
结果或 projection digest 以便比较。

`src/personalization_core/evaluation/datasets/inference_v030.json` 是匿名、预计算的离线
baseline。它验证候选门槛、显式优先、冲突保留、Evidence coverage 和重建确定性，不能
解释为真实用户效果、跨领域性能或通用算法优越性。
