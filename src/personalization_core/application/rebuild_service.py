from __future__ import annotations

from datetime import datetime

from personalization_core.application.dto import FeatureRebuildResult
from personalization_core.application.feature_service import FeatureService
from personalization_core.application.inference_policy import (
    CandidatePromotionPolicy,
    InferencePipelineConfig,
    promotion_policy_for,
)
from personalization_core.domain.identifiers import SubjectRef


class FeatureRebuildService:
    """Application entry point for deterministic Feature projection rebuilds."""

    def __init__(self, feature_service: FeatureService) -> None:
        self._feature_service = feature_service

    async def rebuild(
        self,
        subject: SubjectRef,
        *,
        pipeline: InferencePipelineConfig | None = None,
        as_of: datetime,
        dimension: str | None = None,
    ) -> FeatureRebuildResult:
        return await self._feature_service.rebuild(
            subject,
            pipeline=pipeline,
            as_of=as_of,
            dimension=dimension,
        )

    @staticmethod
    def promotion_policy(
        pipeline: InferencePipelineConfig | None,
    ) -> CandidatePromotionPolicy:
        return promotion_policy_for(pipeline)


RebuildService = FeatureRebuildService
