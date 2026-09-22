"""ContextAnalysisInput 与 CandidateSet 交接边界（Step 1.4）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from uuid import UUID

import pytest
from pydantic import ValidationError

from personalization_core.domain.context import (
    MAX_ANALYSIS_CANDIDATES,
    Candidate,
    CandidateSet,
    ContextAnalysisInput,
    ContextBundle,
)

pytestmark = pytest.mark.unit

NOW = datetime(2026, 9, 19, tzinfo=UTC)
SUBJECT = {
    "tenant_id": "tenant",
    "namespace": "default",
    "subject_id": "user",
}


def bundle() -> ContextBundle:
    from personalization_core.domain.identifiers import SubjectRef

    return ContextBundle(
        subject=SubjectRef.model_validate(SUBJECT),
        query_hash="0" * 64,
        generated_at=NOW,
        evidence_ids=[UUID(int=10)],
    )


def candidate(number: int = 1, **overrides: object) -> Candidate:
    payload: dict[str, object] = {
        "id": f"article-{number}",
        "content": "A long article body about Python.",
        "metadata": {"language": "en", "rank": number},
        "score": 0.5,
        "source": "caller-index",
        "source_version": "2026.09",
    }
    return Candidate.model_validate({**payload, **overrides})


def handoff(**overrides: object) -> ContextAnalysisInput:
    payload: dict[str, object] = {
        "bundle": bundle(),
        "candidates": CandidateSet(version="set-1", candidates=[candidate(1)]),
    }
    return ContextAnalysisInput.model_validate({**payload, **overrides})


def test_candidate_keeps_stable_id_content_and_source_summary() -> None:
    item = candidate()
    assert item.id == "article-1"
    assert item.score == 0.5
    assert item.model_dump(mode="json")["metadata"] == {"language": "en", "rank": 1}
    assert Candidate.model_validate_json(item.model_dump_json()) == item
    assert candidate(score=None).score is None


def test_candidate_rejects_empty_ids_and_oversized_content() -> None:
    for empty in ("", "   "):
        with pytest.raises(ValidationError):
            candidate(id=empty)
    with pytest.raises(ValidationError):
        candidate(id="x" * 201)
    with pytest.raises(ValidationError):
        candidate(content="x" * 20_001)
    with pytest.raises(ValidationError):
        candidate(content="   ")
    for missing in ("source", "source_version"):
        payload = candidate().model_dump()
        del payload[missing]
        with pytest.raises(ValidationError):
            Candidate.model_validate(payload)


def test_candidate_score_stays_in_the_documented_range() -> None:
    assert candidate(score=-1.0).score == -1.0
    assert candidate(score=1.0).score == 1.0
    for score in (-1.1, 1.1, float("inf")):
        with pytest.raises(ValidationError):
            candidate(score=score)


def test_candidate_metadata_must_stay_json_safe() -> None:
    assert candidate(metadata={}).metadata == {}
    assert candidate(metadata={"nested": [1, "two", None]}).metadata == {
        "nested": [1, "two", None]
    }
    with pytest.raises(ValidationError):
        candidate(metadata={"nested": object()})
    with pytest.raises(ValidationError):
        candidate(metadata={"token": b"bytes"})
    with pytest.raises(ValidationError):
        candidate(metadata={"when": NOW})


def test_candidate_set_requires_a_version_and_unique_ids() -> None:
    assert CandidateSet(version="1", candidates=[]).candidates == []
    with pytest.raises(ValidationError, match="candidate ids must be unique"):
        CandidateSet(version="1", candidates=[candidate(1), candidate(1)])
    for empty in ("", "  "):
        with pytest.raises(ValidationError):
            CandidateSet(version=empty, candidates=[])


def test_candidate_set_caps_the_number_of_candidates() -> None:
    items = [candidate(number) for number in range(1, MAX_ANALYSIS_CANDIDATES + 1)]
    assert len(CandidateSet(version="1", candidates=items).candidates) == (
        MAX_ANALYSIS_CANDIDATES
    )
    with pytest.raises(ValidationError):
        CandidateSet(
            version="1",
            candidates=[*items, candidate(MAX_ANALYSIS_CANDIDATES + 1)],
        )


def test_analysis_input_only_combines_bundle_and_caller_candidates() -> None:
    item = handoff()
    assert item.bundle is not None
    assert [cand.id for cand in item.candidates.candidates] == ["article-1"]
    assert set(item.model_dump(mode="json")) == {"bundle", "candidates"}
    assert ContextAnalysisInput.model_validate_json(
        item.model_dump_json()
    ) == ContextAnalysisInput.model_validate(item.model_dump())
    assert json.loads(item.model_dump_json())["candidates"]["version"] == "set-1"


def test_analysis_input_exposes_no_llm_or_write_back_surface() -> None:
    forbidden = (
        "persist",
        "save",
        "store",
        "apply",
        "write_back",
        "respond",
        "completion",
        "prompt",
        "explain",
        "answer",
        "generate",
        "llm",
        "model_response",
        "feedback",
    )
    for name in forbidden:
        assert not hasattr(ContextAnalysisInput, name)
        assert not hasattr(Candidate, name)
        assert not hasattr(CandidateSet, name)
    for model in (ContextAnalysisInput, Candidate, CandidateSet):
        assert not any(name in model.model_fields for name in forbidden)
    assert set(Candidate.model_fields) == {
        "id",
        "content",
        "metadata",
        "score",
        "source",
        "source_version",
    }


def test_analysis_input_rejects_unknown_fields_and_missing_bundle() -> None:
    with pytest.raises(ValidationError):
        ContextAnalysisInput.model_validate(
            {
                "bundle": bundle().model_dump(mode="json"),
                "candidates": {"version": "1", "candidates": []},
                "response": "natural language",
            }
        )
    with pytest.raises(ValidationError):
        handoff(bundle=None)
    with pytest.raises(ValidationError):
        handoff(candidates={"version": "1", "candidates": [{"id": ""}]})


def test_candidates_are_ephemeral_and_never_join_the_bundle() -> None:
    item = handoff()
    payload = item.bundle.model_dump(mode="json")
    assert "article-1" not in json.dumps(payload)
    assert not hasattr(item.bundle, "candidates")
