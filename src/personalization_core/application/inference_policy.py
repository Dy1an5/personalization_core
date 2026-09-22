from __future__ import annotations

from typing import Annotated

from pydantic import Field, model_validator

from personalization_core.domain.base import StrictFrozenDomainModel
from personalization_core.domain.features import SignalFactor
from personalization_core.domain.types import NonEmptyString
from personalization_core.plugins.contracts import FeatureAggregator, FeatureExtractor
from personalization_core.plugins.registry import FeatureExtractorRegistry


class PluginRef(StrictFrozenDomainModel):
    name: NonEmptyString
    version: NonEmptyString


class CandidatePromotionPolicy(StrictFrozenDomainModel):
    min_evidence_count: Annotated[int, Field(ge=1, strict=True)] = 3
    min_overall_confidence: SignalFactor = 0.6
    min_consistency: SignalFactor = 0.6


def promotion_policy_for(
    pipeline: InferencePipelineConfig | None,
) -> CandidatePromotionPolicy:
    """Return the policy bound to a pipeline, or the compatibility default."""

    return CandidatePromotionPolicy() if pipeline is None else pipeline.promotion


def _default_aggregators() -> tuple[PluginRef, ...]:
    return (
        PluginRef(name="frequency", version="2.0"),
        PluginRef(name="recency_decay", version="2.0"),
    )


class InferencePipelineConfig(StrictFrozenDomainModel):
    name: NonEmptyString
    version: NonEmptyString
    extractors: tuple[PluginRef, ...] = ()
    aggregators: tuple[PluginRef, ...] = Field(default_factory=_default_aggregators)
    promotion: CandidatePromotionPolicy = Field(
        default_factory=CandidatePromotionPolicy
    )

    @model_validator(mode="after")
    def validate_plugin_refs(self) -> InferencePipelineConfig:
        for kind, refs in (
            ("extractor", self.extractors),
            ("aggregator", self.aggregators),
        ):
            keys = [(ref.name, ref.version) for ref in refs]
            if len(keys) != len(set(keys)):
                raise ValueError(f"{kind} plugin references must be unique")
        return self

    @classmethod
    def default(cls) -> InferencePipelineConfig:
        return cls(name="default", version="0.3.0")

    def resolve_extractors(
        self, registry: FeatureExtractorRegistry
    ) -> tuple[FeatureExtractor, ...]:
        return tuple(
            registry.get_extractor(ref.name, ref.version) for ref in self.extractors
        )

    def resolve_aggregators(
        self, registry: FeatureExtractorRegistry, dimension: str
    ) -> tuple[FeatureAggregator, ...]:
        return tuple(
            registry.get_aggregator(ref.name, ref.version, dimension)
            for ref in self.aggregators
        )
