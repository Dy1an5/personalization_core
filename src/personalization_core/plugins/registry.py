from __future__ import annotations

from personalization_core.domain.errors import InvalidArgumentError

from .builtins import FrequencyAggregator, RecencyDecayAggregator
from .contracts import FeatureAggregator, FeatureExtractor


class FeatureExtractorRegistry:
    def __init__(self) -> None:
        self._extractors: dict[tuple[str, str], FeatureExtractor] = {}
        self._aggregators: dict[tuple[str, str, str], FeatureAggregator] = {}

    def register_extractor(self, extractor: FeatureExtractor) -> None:
        name = self._validated_metadata(extractor.name, "extractor name")
        version = self._validated_metadata(extractor.version, "extractor version")
        key = (name, version)
        if key in self._extractors:
            raise InvalidArgumentError(
                f"extractor {name!r} version {version!r} is already registered"
            )
        self._extractors[key] = extractor

    def register_aggregator(self, aggregator: FeatureAggregator) -> None:
        name = self._validated_metadata(aggregator.name, "aggregator name")
        version = self._validated_metadata(aggregator.version, "aggregator version")
        dimension = self._validated_metadata(
            aggregator.dimension, "aggregator dimension"
        )
        key = (name, version, dimension)
        if key in self._aggregators:
            raise InvalidArgumentError(
                "aggregator "
                f"{name!r} version {version!r} dimension {dimension!r} "
                "is already registered"
            )
        self._aggregators[key] = aggregator

    def get_extractor(self, name: str, version: str) -> FeatureExtractor:
        name = self._validated_metadata(name, "extractor name")
        version = self._validated_metadata(version, "extractor version")
        extractor = self._extractors.get((name, version))
        if extractor is not None:
            return extractor
        reason = (
            "wrong_kind"
            if any(
                item_name == name and item_version == version
                for item_name, item_version, _ in self._aggregators
            )
            else "not_found"
        )
        raise InvalidArgumentError(
            f"extractor {name!r} version {version!r} is not available",
            details={
                "kind": "extractor",
                "name": name,
                "version": version,
                "reason": reason,
            },
        )

    def get_aggregator(
        self, name: str, version: str, dimension: str
    ) -> FeatureAggregator:
        name = self._validated_metadata(name, "aggregator name")
        version = self._validated_metadata(version, "aggregator version")
        dimension = self._validated_metadata(dimension, "aggregator dimension")
        matches = [
            aggregator
            for (
                item_name,
                item_version,
                item_dimension,
            ), aggregator in self._aggregators.items()
            if item_name == name
            and item_version == version
            and item_dimension in {dimension, "*"}
        ]
        if len(matches) == 1:
            return matches[0]
        reason = "duplicate" if len(matches) > 1 else "not_found"
        if not matches and (name, version) in self._extractors:
            reason = "wrong_kind"
        raise InvalidArgumentError(
            f"aggregator {name!r} version {version!r} is not uniquely available",
            details={
                "kind": "aggregator",
                "name": name,
                "version": version,
                "dimension": dimension,
                "reason": reason,
            },
        )

    def extractors_for(self, event_type: str) -> tuple[FeatureExtractor, ...]:
        result = [
            extractor
            for extractor in self._extractors.values()
            if event_type in extractor.supported_event_types
        ]
        return tuple(sorted(result, key=lambda item: (item.name, item.version)))

    def aggregators_for(self, dimension: str) -> tuple[FeatureAggregator, ...]:
        result = [
            aggregator
            for aggregator in self._aggregators.values()
            if aggregator.dimension in {dimension, "*"}
        ]
        return tuple(
            sorted(result, key=lambda item: (item.name, item.version, item.dimension))
        )

    def all_extractors(self) -> tuple[FeatureExtractor, ...]:
        return tuple(self._extractors[key] for key in sorted(self._extractors))

    def all_aggregators(self) -> tuple[FeatureAggregator, ...]:
        return tuple(self._aggregators[key] for key in sorted(self._aggregators))

    @classmethod
    def with_builtins(cls) -> FeatureExtractorRegistry:
        registry = cls()
        registry.register_aggregator(FrequencyAggregator())
        registry.register_aggregator(RecencyDecayAggregator())
        return registry

    @staticmethod
    def _validated_metadata(value: str, label: str) -> str:
        if not value.strip():
            raise InvalidArgumentError(f"{label} must not be blank")
        return value
