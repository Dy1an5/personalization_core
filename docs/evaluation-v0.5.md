# v0.5 Evaluation: Offline, Provider Comparison & Online Feedback

Status: implemented in v0.5.0 (Phases 3–4). The three evaluation **data sources are reported
separately and never merged into one score**; a single offline number is never presented as an
online-effect proxy. This document describes only shipped behaviour. The frozen boundaries are
in [`feedback-contract-v0.5.md`](feedback-contract-v0.5.md) §9.

All code lives under `personalization_core.evaluation` and depends only on domain DTOs plus pure
metric functions — it never imports a provider, the web framework or the ORM.

## 1. Three modes, kept apart

| Mode | Data source | External provider? | What it proves |
| --- | --- | --- | --- |
| Offline replay | a fixed, versioned dataset and/or replay digests | never implied | the deterministic quality of Feature/Profile/Context derivation |
| Provider comparison | caller-supplied structured outputs over the **same** cases and labels | only if the caller ran one | relative quality of caller providers under a fair, shared case set |
| Online feedback | aggregated real `feedback.recorded` / trace Events in one subject window | no | descriptive in-scope behaviour rates |

## 2. Dataset model and metadata

`EvaluationDataset` carries provenance that every report echoes back:

```json
{
  "dataset_name": "v050-quality",
  "dataset_version": "1",
  "domain": "generic",
  "task": "mixed",
  "contract_version": "evaluation-1",
  "pipeline_version": "domain-pipeline/1.0",
  "context_policy_version": "context-policy-2.0",
  "token_estimator_name": "utf8-char",
  "token_estimator_version": "1.0"
}
```

Its case collections are **domain-neutral** (no recommender / no content-platform concepts):
`feature_extraction`, `preference_inference`, `evidence_coverage`, `calibration_labels`,
`context_quality`. A minimal example of three of them:

```json
[
  {
    "case_id": "feat-01",
    "expected_feature_keys": ["topic:cooking", "topic:travel"],
    "observed_feature_keys": ["topic:cooking", "topic:tech"]
  },
  {
    "case_id": "cal-01",
    "confidence": 0.9,
    "correct": true
  },
  {
    "case_id": "qual-01",
    "ranked": [
      { "item_id": "item-a", "relevance": 3 },
      { "item_id": "item-b", "relevance": 2 },
      { "item_id": "item-c", "relevance": 0 }
    ],
    "required_constraints": ["constraint:no-spoilers"],
    "forbidden_constraints": ["constraint:explicit"],
    "retained_constraints": ["constraint:no-spoilers"],
    "violated_constraints": [],
    "expected_conflicts": ["conflict:topic-a"],
    "surfaced_conflicts": ["conflict:topic-a"],
    "relevant_item_count": 2,
    "estimated_tokens": 120
  }
]
```

Datasets ship under `src/personalization_core/evaluation/datasets/` (`minimal.json`,
`inference_v030.json`, `context_v040.json`, `quality_v050.json`).

## 3. Metric families

Every `MetricResult` fixes its own numerator, denominator, direction (`lower_is_better`) and a
`definition` string. **Empty-sample rule:** a non-positive denominator raises
"unavailable" — the runner records it as *skipped*, never as a fabricated `0` or a fabricated
pass. A metric `passed` iff it clears the caller/dataset-supplied `target` in the stated
direction; there is **no** universal cross-domain default threshold.

### Offline — derivation quality (`quality_v050.json` collections)

| Metric | Numerator / denominator | Direction |
| --- | --- | --- |
| `feature_extraction_precision` | correctly predicted keys / all predicted keys | higher |
| `feature_extraction_recall` | correctly predicted keys / all expected keys | higher |
| `feature_extraction_f1` | harmonic mean of the two | higher |
| `preference_accuracy` | micro F1 over labels matching coordinate, polarity **and** value | higher |
| `required_evidence_coverage` | unique expected evidence references covered / unique expected references | higher |
| `context_relevance_ndcg` | DCG@k / ideal DCG@k over graded relevance | higher |
| `context_constraint_compliance` | mandatory constraints retained / mandatory constraints | higher |
| `context_conflict_exposure` | surfaced conflicts / expected conflicts | higher |
| `context_token_efficiency` | relevant items / estimated tokens (estimator-based, **not** real cost) | higher |

### Calibration

`calibration_bins` is a reliability curve over `(confidence, correct)` labels;
`expected_calibration_error = Σ (n_b / N) · |accuracy_b − mean_confidence_b|` (lower is better);
`brier_score = mean((confidence − outcome)²)` (lower is better). Calibration is reported as its
own numbers and is **never** folded into an accuracy score.

### Online feedback rates

For `OnlineFeedbackAggregate` inputs, each decision rate is that kind's count **over unique
observed exposures (`shown`)**:
`online_acceptance_rate`, `online_rejection_rate`, `online_skip_rate`, `online_modify_rate`,
`online_correct_rate`; `exposure_coverage_rate = shown / exposures`;
`mean_feedback_latency = mean(observed_at − occurred_at)`.

When `shown` and a decision share `decision_id`, they count as one exposure. Events without a
`decision_id` each count as a separate observable exposure. These are **descriptive within the
authorized subject scope only**. Absence of feedback is *not* treated as rejection, and
acceptance rate is *not* a proxy for true relevance — selection and exposure bias always apply.
The online query path itself (see
[`replay-and-observability-v0.5.md`](replay-and-observability-v0.5.md) §2) never returns raw
Event properties and never crosses a scope.

## 4. Provider comparison (vendor-neutral, fair)

`compare_providers(spec, gold, records)` groups caller runs by
`(provider_name, provider_version)`, scores each over the **shared case-id set** with the chosen
metric (default F1), and keeps failures honest:

- a record with `status` `error` / `skipped`, or a missing case, **counts as a miss** — it is
  never silently dropped from the denominator;
- ranking uses a stable tie-break `(-score, provider_name, provider_version)`;
- the report names each provider and its version and the identical case set, and **carries no
  predicted body**.

```python
from personalization_core.evaluation.models import ProviderComparisonSpec
```

`ProviderComparisonSpec` names the metric, the shared case set and (optionally) cost/latency
units. Core binds no specific vendor SDK or class; cost/latency is reported only if the caller
supplied it.

## 5. Runner, report and CLI

`run_evaluation(dataset, dataset_name=..., source_hash=...)` executes the wired collections and
returns an `EvaluationReport` whose `passed` is `all(metric.passed)`. The rendered report echoes
dataset name/domain/task/contract, the dataset `source_hash`, and the pipeline/policy/token
estimator versions, plus a **Skipped metrics** section listing every empty-denominator metric
with its reason.

```bash
# module form
uv run python -m personalization_core.evaluation.cli \
  --dataset src/personalization_core/evaluation/datasets/quality_v050.json \
  --markdown-out eval-report.md
# installed console-script form
uv run personalization-core-eval --dataset ... --json-out eval.json
```

`--dataset` accepts a JSON file, or a directory (resolved to `minimal.json`); JSON goes to
`--json-out` or stdout, Markdown to `--markdown-out`. The process exits `0` when every reported
metric passed, `1` otherwise, `2` on an input/parse error. External (paid) provider runs stay
behind `EVAL_EXTERNAL=1` and are **not** required by these deterministic datasets.

## 6. Related documents

- [`feedback-contract-v0.5.md`](feedback-contract-v0.5.md) — frozen Event/field contract.
- [`replay-and-observability-v0.5.md`](replay-and-observability-v0.5.md) — replay reports and the
  online feedback query the rates are computed from.
- [`inference-guide.md`](inference-guide.md) and
  [`context-contract-v0.4.md`](context-contract-v0.4.md) — the derivation being scored.
