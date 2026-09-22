# Durable Job 运维指南

v0.3 的派生处理使用数据库 durable queue。Job 只保存稳定的 Subject scope、Job kind、
pipeline name/version 和参数摘要，不保存用户正文、完整 Event 或 token。Job payload 使用
规范化 JSON 计算 digest；同一 scope、kind、pipeline 和 digest 的重复提交可复用已有 Job。

## 生命周期

```text
pending -> running -> succeeded
                 \-> retry_scheduled -> running
                 \-> dead_letter
```

Worker claim 时写入 `lease_owner`、随机 `lease_token` 和过期时间，并用 fencing token
保护完成写入。默认每个 Job 最多 3 次尝试，失败重试采用确定性指数退避并封顶 300 秒。
永久输入错误、未知 pipeline 和版本不匹配进入 `dead_letter`；租约过期的 running Job
可以被后续 worker 重新 claim。执行模型是 at-least-once，因此每个 handler 和投影写入
都必须幂等。

## Job 种类

| kind | 作用 |
| --- | --- |
| `feature.process_event` | 从一个 Event 生成 Observation 并更新派生 Feature |
| `feature.rebuild_subject` | 按 pipeline/as_of 重建 Subject Feature |
| `profile.rebuild` | 重建 ProfileSnapshot |
| `memory.consolidate` | 按 Feature provenance 整理 inferred Memory |

读取 Job 时仍需提供完整 `(tenant_id, namespace, subject_id)`。跨 scope 查询返回稳定的
`JOB_NOT_FOUND`，不会泄露另一个租户的 Job 是否存在。

## Embedded drain

Embedded Engine 创建 SQLite queue 和 worker，但不会替应用决定调度策略。一次性处理可以
使用：

```python
accepted = await engine.enqueue_profile_rebuild(subject)
while True:
    execution = await engine.run_pending_jobs(limit=20, worker_id="local-drain")
    if execution.claimed == 0:
        break
status = await engine.get_job(subject, accepted.id)
```

常驻应用可使用 `start_job_worker(limit=20, poll_interval=1.0)`，关闭时调用
`stop_job_worker()`；Engine context manager 会在退出时停止 worker。

## Server worker

Server factory通过环境变量控制生命周期 worker：

```bash
export RUN_JOB_WORKER=1
export JOB_WORKER_BATCH_SIZE=20
export JOB_WORKER_POLL_INTERVAL=1.0
uv run uvicorn 'personalization_core.api.server:create_server_app' --factory --port 8080
```

多个 Server worker 可以共享 PostgreSQL queue，但必须使用不同的 worker identity。生产
部署应监控 queue backlog、ready/running/retry/dead-letter 数量、attempts、lease loss、
handler latency 和 HTTP 202→terminal 状态延迟。`engine.metrics` 暴露的 queue metrics
应接入部署自己的 metrics sink；Core 不承诺性能 SLA。

## 故障处理

1. 先查询 Job 状态和 `last_error_code`，确认是否为 retry、lease recovery 或 dead-letter。
2. 检查 pipeline name/version 和对应 exact plugins 是否已安装；不要让新版本 worker
   处理旧版本 Job。
3. 对暂时性数据库/Provider 故障等待 retry；对输入或版本错误修复数据/部署后重新提交
   rebuild。不要直接修改 queue 行绕过 fencing。
4. dead-letter 需保留 Job ID、scope digest、kind、pipeline version 和错误码，日志中不得
   写入 payload、Memory content、Evidence excerpt 或授权 token。
5. 需要重新生成派生结果时，重新 enqueue 同一 pipeline 的 rebuild；事实 Event 和历史
   Observation 不做 destructive delete。

## 隐私边界

Job payload 的大小限制为 16 KiB，内容只能是稳定标识和时间/范围参数。导出包含可重建
的 Job/provenance 数据时仍需原 scope 授权；purge 必须级联删除该 Subject 的 Job、
Evidence assertion、Feature/Memory/Profile 派生数据和索引，只保留最小化 purge audit。
日志只允许 scope digest、Job kind、状态、错误码和计数等运维信息。
