from __future__ import annotations

from collections.abc import Sequence

import pytest
from pydantic import ValidationError

from personalization_core.application.inference_policy import (
    CandidatePromotionPolicy,
    InferencePipelineConfig,
    PluginRef,
)
from personalization_core.domain.entities import Entity
from personalization_core.domain.errors import InvalidArgumentError
from personalization_core.domain.events import Event
from personalization_core.domain.features import FeatureObservationDraft
from personalization_core.plugins import FeatureExtractorRegistry
from personalization_core.plugins.builtins import FrequencyAggregator

pytestmark = pytest.mark.unit


class Extractor:
    name = "topic"
    version = "1.0"
    supported_event_types = frozenset({"view"})

    async def extract(
        self, event: Event, entity: Entity | None
    ) -> Sequence[FeatureObservationDraft]:
        del event, entity
        return []


class OtherDimensionAggregator(FrequencyAggregator):
    name = "frequency"
    version = "3.0"


def test_default_pipeline_is_explicit_and_json_stable() -> None:
    config = InferencePipelineConfig.default()

    assert config.extractors == ()
    assert [(ref.name, ref.version) for ref in config.aggregators] == [
        ("frequency", "2.0"),
        ("recency_decay", "1.0"),
    ]
    assert config.promotion == CandidatePromotionPolicy(
        min_evidence_count=3,
        min_overall_confidence=0.6,
        min_consistency=0.6,
    )
    assert (
        InferencePipelineConfig.model_validate_json(config.model_dump_json()) == config
    )


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "", "version": "1"},
        {"name": "default", "version": ""},
        {
            "name": "default",
            "version": "1",
            "aggregators": [
                {"name": "frequency", "version": "2.0"},
                {"name": "frequency", "version": "2.0"},
            ],
        },
    ],
)
def test_pipeline_config_rejects_invalid_or_duplicate_refs(
    payload: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        InferencePipelineConfig.model_validate(payload)


@pytest.mark.parametrize(
    "field,value",
    [
        ("min_evidence_count", 0),
        ("min_evidence_count", True),
        ("min_overall_confidence", 1.1),
        ("min_overall_confidence", True),
        ("min_consistency", -0.1),
    ],
)
def test_promotion_policy_rejects_invalid_thresholds(field: str, value: object) -> None:
    with pytest.raises(ValidationError):
        CandidatePromotionPolicy.model_validate({field: value})


def test_registry_resolves_only_the_configured_exact_versions() -> None:
    registry = FeatureExtractorRegistry.with_builtins()
    registry.register_extractor(Extractor())
    registry.register_aggregator(OtherDimensionAggregator("*"))

    config = InferencePipelineConfig(
        name="default",
        version="0.3.0",
        extractors=(PluginRef(name="topic", version="1.0"),),
        aggregators=(PluginRef(name="frequency", version="2.0"),),
    )

    assert config.resolve_extractors(registry)[0].version == "1.0"
    assert config.resolve_aggregators(registry, "topic")[0].version == "2.0"


def test_registry_reports_missing_duplicate_and_wrong_kind_structured_errors() -> None:
    registry = FeatureExtractorRegistry()
    registry.register_extractor(Extractor())
    registry.register_aggregator(FrequencyAggregator("topic"))
    registry.register_aggregator(FrequencyAggregator("*"))

    with pytest.raises(InvalidArgumentError) as missing:
        registry.get_extractor("missing", "1.0")
    assert missing.value.details == {
        "kind": "extractor",
        "name": "missing",
        "version": "1.0",
        "reason": "not_found",
    }

    with pytest.raises(InvalidArgumentError) as wrong_kind:
        registry.get_aggregator("topic", "1.0", "topic")
    assert wrong_kind.value.details["reason"] == "wrong_kind"

    with pytest.raises(InvalidArgumentError) as duplicate:
        registry.get_aggregator("frequency", "2.0", "topic")
    assert duplicate.value.details["reason"] == "duplicate"
