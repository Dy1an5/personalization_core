# v0.3.0 Migration and compatibility

本文说明从 v0.2.0 数据库 head 到 v0.3.0 的兼容边界。迁移只追加，不修改已经发布的
`0001_initial.py` 和 `0002_privacy_audit.py`。

## Migration chain

```text
0001_initial -> 0002_privacy_audit -> 0003_inference_provenance
              -> 0004_durable_jobs -> 0005_memory_provenance
              -> 0006_profile_candidates
```

从旧库升级：

```bash
uv run alembic upgrade head
```

SQLite 和 PostgreSQL 都支持这条链；发布前应在备份副本上执行并验证 `alembic current`。

## 各迁移的作用

| Migration | 新增内容 |
| --- | --- |
| `0003_inference_provenance` | Observation 的 `source_reliability`/validity，FeatureState 的 status、confidence factors、as_of、validity、pipeline refs 和新唯一边界 |
| `0004_durable_jobs` | durable queue、payload digest、pipeline refs、attempt/lease/retry/dead-letter 字段和 claim index |
| `0005_memory_provenance` | inferred producer/source feature refs、`memory_assertions`、assertion Evidence 和 imported baseline 标记 |
| `0006_profile_candidates` | ProfileSnapshot 的独立 `candidates` JSON |

`0003` 对旧 FeatureState 回填 `status=candidate`、`pipeline_name=legacy`、
`pipeline_version=0.2.0`；旧 confidence 会被放入兼容的 model-confidence/overall 因素，
旧首条 Evidence 时间作为 `valid_from`，而不会伪造 `valid_until`。`0005` 的旧 Memory
会带兼容的空 producer/source feature 字段；只有迁移或显式重建产生的 assertion 才标记
为 `imported_baseline`。`0006` 的候选列表默认为空。

## 兼容行为

- 既有 Event、Entity、Evidence、Memory、Profile 和 `/v1` 路径保留；新增 rebuild、Job
  status、候选和 provenance 字段是追加能力。
- 既有 `profiles:refresh` 是同步接口；`profiles:rebuild` 返回 HTTP 202 和 JobAccepted。
- v0.2 extractor/aggregator 的旧记录不会自动与新 pipeline 混算；新 pipeline 只选择
  exact name/version。旧数据可作为 `legacy@0.2.0` 输入重建，结果必须与新版本分开解释。
- 三类入口都使用完整 `(tenant_id, namespace, subject_id)`；不能用仅 subject id 的代码
  读取旧或新数据。
- explicit Memory 仍优先于 behavior inference。迁移不会把 inferred candidate 直接
  提升为正式 preference；Profile 的 `candidates` 和 `preferences` 保持分离。

## 升级、验证和回滚限制

1. 备份旧数据库，记录 Alembic revision 和当前应用版本。
2. 在副本运行 `uv run alembic upgrade head`，确认六个 migration 均成功。
3. 先运行只读 export，再用固定 pipeline/as_of 执行 Feature/Profile rebuild；比较 scope、
   projection digest、candidate 数和 conflict/Evidence 引用。
4. 灰度切换读取端，观察 Job backlog、dead-letter、scope violation 和 purge/export 检查。

向下 downgrade 会删除 v0.3 的 provenance、Job、assertion、candidate 数据或列，可能
丢失派生历史；它不是无损应用回滚。要恢复应用版本，应保留已升级数据库并回滚应用读取
配置，或从升级前备份恢复。不要原地修改 migration 文件，也不要用 downgrade 替代数据
恢复方案。

## Provider 和隐私边界

Provider 只是可选 Extractor/Memory provider port 的实现，不是迁移前置条件。离线 Core
功能不需要网络、LLM、Embedding 或向量数据库；Provider 场景必须显式标记并单独验证。
迁移、export、purge 和日志都不得扩大原有隐私边界：Job payload 不含用户正文，assertion
Evidence 只保存必要的 bounded source reference，日志使用 scope digest，purge 后仅保留
最小化审计行。
