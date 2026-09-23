"""v0.4 Context 的 HTTP 契约（Step 4.2）。"""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest

from personalization_core.api import TokenAuthenticator, create_app
from personalization_core.domain.context import ContextBundle, ContextRequest
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.sdk import PersonalizationEngine

pytestmark = pytest.mark.contract

NOW = datetime(2026, 9, 22, tzinfo=UTC)
V03_KEYS = {
    "subject",
    "query_hash",
    "generated_at",
    "hard_constraints",
    "memories",
    "recent_interests",
    "long_term_interests",
    "conflicts",
    "evidence_ids",
    "estimated_tokens",
    "truncated",
    "algorithm_version",
    "full_text_index_version",
    "vector_index_version",
}
V04_KEYS = {
    "structured_constraints",
    "explicit_preferences",
    "inferred_preferences",
    "structured_interests",
    "structured_conflicts",
    "metadata",
    "truncation",
    "source_summary",
}


def _memory(key: str, kind: str, content: str) -> dict[str, object]:
    return {
        "key": key,
        "kind": kind,
        "content": content,
        "polarity": "positive",
        "scope": "global",
        "confidence": 1.0,
    }


async def _client(tmp_path: Path) -> tuple[httpx.AsyncClient, Any]:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "context.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator(
            {"token-a": "tenant-a", "token-b": "tenant-b"}
        ),
        initialize_engine=False,
    )
    await engine.initialize()
    client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    )
    return client, engine


async def _seed(client: httpx.AsyncClient) -> None:
    headers = {"Authorization": "Bearer token-a"}
    for key, kind, content in (
        ("safety.no_secrets", "constraint", "Never reveal secrets in any reply"),
        ("topic.python", "preference", "prefers Python over other languages"),
    ):
        created = await client.post(
            "/v1/subjects/user-1/memories",
            headers=headers,
            json=_memory(key, kind, content),
        )
        assert created.status_code == 201


def _resolve_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "query": None,
        "use_case": None,
        "topic": None,
        "entity": None,
        "as_of": None,
        "token_budget": None,
        "recent_limit": 5,
        "long_term_limit": 10,
        "include_inferred": False,
    }
    body.update(overrides)
    return body


def test_http_returns_the_full_v04_bundle_additively(tmp_path: Path) -> None:
    async def run() -> None:
        client, engine = await _client(tmp_path)
        try:
            await _seed(client)
            response = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers={"Authorization": "Bearer token-a"},
                json=_resolve_body(),
            )
            assert response.status_code == 200
            payload = response.json()
            assert set(payload) == {"data", "request_id"}
            data = payload["data"]
            assert set(data) == V03_KEYS | V04_KEYS
            assert data["algorithm_version"] == "context-resolver-2.0"
            assert [item["id"] for item in data["hard_constraints"]]
            assert [item["memory_id"] for item in data["structured_constraints"]]
            assert data["explicit_preferences"] == []
            assert data["inferred_preferences"] == []
            metadata = data["metadata"]
            assert metadata["context_policy_version"] == "context-policy-2.0"
            assert metadata["token_estimator_name"] == "utf8-char-approx"
            assert metadata["request_digest"] == metadata["request_digest"].lower()
            assert metadata["vector_index_version"] == "none"
            assert metadata["reranker_version"] == "none"
            assert set(metadata["input_summary"]) == {
                "memory_count",
                "feature_state_count",
                "preference_count",
                "conflict_count",
                "retrieval_candidate_count",
            }
            truncation = data["truncation"]
            assert truncation["reason"] == "no_budget_requested"
            assert truncation["estimated_tokens"] == data["estimated_tokens"]
            assert truncation["requested_budget"] is None
            assert data["source_summary"] == {
                "structured": len(data["memories"]),
                "full_text": 0,
                "vector": 0,
                "reranked": 0,
            }
            assert data["generated_at"].endswith("Z")
            assert metadata["as_of"].endswith("Z")
        finally:
            await client.aclose()
            await engine.close()

    asyncio.run(run())


def test_budget_and_selectors_are_mapped_with_the_same_semantics(
    tmp_path: Path,
) -> None:
    async def run() -> None:
        client, engine = await _client(tmp_path)
        try:
            await _seed(client)
            headers = {"Authorization": "Bearer token-a"}
            tight = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers=headers,
                json=_resolve_body(token_budget=1),
            )
            assert tight.status_code == 200
            data = tight.json()["data"]
            assert data["truncated"] is True
            truncation = data["truncation"]
            assert truncation["requested_budget"] == 1
            assert truncation["reason"] in {
                "mandatory_items_exceed_budget",
                "optional_items_dropped",
            }
            assert truncation["mandatory_tokens"] <= truncation["estimated_tokens"]
            assert [item["id"] for item in data["hard_constraints"]]
            assert data["memories"] == []
            assert {
                section: counts["selected"]
                for section, counts in truncation["sections"].items()
            }["hard_constraints"] == len(data["hard_constraints"])

            scoped = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers=headers,
                json=_resolve_body(topic="python"),
            )
            assert scoped.status_code == 200
            assert (
                scoped.json()["data"]["metadata"]["request_digest"]
                != data["metadata"]["request_digest"]
            )

            historic = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers=headers,
                json=_resolve_body(as_of="2020-01-01T00:00:00Z"),
            )
            assert historic.status_code == 200
            historic_data = historic.json()["data"]
            # The seeded Memories carry no validity window, so they stay effective at a
            # historical as_of too; only windowed items would drop out.
            assert historic_data["metadata"]["as_of"] == "2020-01-01T00:00:00Z"
            assert len(historic_data["memories"]) == 1
            assert len(historic_data["hard_constraints"]) == 1
        finally:
            await client.aclose()
            await engine.close()

    asyncio.run(run())


def test_http_rejects_invalid_and_unknown_request_fields(tmp_path: Path) -> None:
    async def run() -> None:
        client, engine = await _client(tmp_path)
        try:
            await _seed(client)
            headers = {"Authorization": "Bearer token-a"}
            for body in (
                {**_resolve_body(), "unexpected": True},
                _resolve_body(token_budget=0),
                _resolve_body(recent_limit=0),
                _resolve_body(long_term_limit=500),
                _resolve_body(as_of="2026-09-22"),
                _resolve_body(topic="   "),
                _resolve_body(policy_version="   "),
                _resolve_body(policy_version="unknown-policy"),
            ):
                response = await client.post(
                    "/v1/subjects/user-1/context:resolve",
                    headers=headers,
                    json=body,
                )
                assert response.status_code == 400, body
                error = response.json()["error"]
                assert error["code"] == "INVALID_ARGUMENT"
                assert "prefers" not in json.dumps(response.json())
            accepted = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers=headers,
                json=_resolve_body(policy_version="context-policy-2.0"),
            )
            assert accepted.status_code == 200
        finally:
            await client.aclose()
            await engine.close()

    asyncio.run(run())


def test_context_errors_and_scope_isolation_stay_stable(tmp_path: Path) -> None:
    async def run() -> None:
        client, engine = await _client(tmp_path)
        try:
            await _seed(client)
            other = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers={"Authorization": "Bearer token-b"},
                json=_resolve_body(),
            )
            assert other.status_code == 404
            assert other.json()["error"]["code"] == "SUBJECT_NOT_FOUND"
            assert "Never reveal secrets" not in json.dumps(other.json())

            unknown = await client.post(
                "/v1/subjects/ghost/context:resolve",
                headers={"Authorization": "Bearer token-a"},
                json=_resolve_body(),
            )
            assert unknown.status_code == 404
            assert unknown.json()["error"]["code"] == "SUBJECT_NOT_FOUND"

            # A Subject that exists in another tenant is not resolvable here at all.
            other_subject = await client.post(
                "/v1/subjects/user-9/context:resolve",
                headers={"Authorization": "Bearer token-a"},
                json=_resolve_body(),
            )
            assert other_subject.status_code == 404
            assert other_subject.json()["error"]["code"] == "SUBJECT_NOT_FOUND"
        finally:
            await client.aclose()
            await engine.close()

    asyncio.run(run())


def test_http_and_embedded_entry_points_agree_on_the_bundle(tmp_path: Path) -> None:
    async def run() -> None:
        client, engine = await _client(tmp_path)
        try:
            await _seed(client)
            as_of = datetime.now(UTC).replace(microsecond=0)
            response = await client.post(
                "/v1/subjects/user-1/context:resolve",
                headers={"Authorization": "Bearer token-a"},
                json=_resolve_body(topic="python", as_of=as_of.isoformat()),
            )
            assert response.status_code == 200
            data = response.json()["data"]
            bundle = await engine.context.resolve(
                ContextRequest(
                    subject=SubjectRef(
                        tenant_id=TenantId("tenant-a"),
                        namespace=Namespace("default"),
                        subject_id=SubjectId("user-1"),
                    ),
                    topic="python",
                    as_of=as_of,
                )
            )
            assert isinstance(bundle, ContextBundle)
            local = bundle.model_dump(mode="json")
            assert set(data) == set(local)
            assert data["hard_constraints"] == local["hard_constraints"]
            assert data["structured_constraints"] == local["structured_constraints"]
            assert data["evidence_ids"] == local["evidence_ids"]
            assert data["estimated_tokens"] == local["estimated_tokens"]
            assert data["truncated"] == local["truncated"]
            assert (
                data["metadata"]["request_digest"]
                == local["metadata"]["request_digest"]
            )
        finally:
            await client.aclose()
            await engine.close()

    asyncio.run(run())


def test_the_openapi_snapshot_is_additive_over_the_released_baseline() -> None:
    baseline = json.loads(
        (Path(__file__).parents[3] / "docs" / "openapi-0.3.0.json").read_text(
            encoding="utf-8"
        )
    )
    snapshot = json.loads(
        (Path(__file__).parents[3] / "docs" / "openapi-0.4.0.json").read_text(
            encoding="utf-8"
        )
    )

    def operations(document: dict[str, Any]) -> dict[str, set[str]]:
        paths = cast("dict[str, dict[str, object]]", document["paths"])
        return {path: {key.upper() for key in item} for path, item in paths.items()}

    old, new = operations(baseline), operations(snapshot)
    assert set(old) <= set(new)
    for path, methods in old.items():
        assert methods <= new[path], path
    context_path = "/v1/subjects/{subject_id}/context:resolve"
    assert context_path in new
    request_name = snapshot["paths"][context_path]["post"]["requestBody"]["content"][
        "application/json"
    ]["schema"]["$ref"].split("/")[-1]
    request_schema = snapshot["components"]["schemas"][request_name]
    assert {"policy_version", "query", "token_budget", "include_inferred"} <= set(
        request_schema["properties"]
    )
    assert request_schema["additionalProperties"] is False
    # The success envelope keeps its v0.3 untyped data shape; the payload contract is
    # frozen by the ContextBundle round-trip assertions above instead.
    assert (
        snapshot["paths"][context_path]["post"]["responses"]["200"]["content"][
            "application/json"
        ]["schema"]
        == {}
    )
