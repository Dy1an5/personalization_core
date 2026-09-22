"""HTTP 全链路的 v0.4 Context 生命周期与隔离矩阵（Step 5.1）。"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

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
from personalization_core.sdk import AsyncPersonalizationClient, PersonalizationEngine

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]

NOW = datetime(2026, 9, 22, tzinfo=UTC)
TENANTS = {"token-a": "tenant-a", "token-b": "tenant-b"}


def _owner(ref: SubjectRef) -> tuple[str, str, str]:
    return (ref.tenant_id.root, ref.namespace.root, ref.subject_id.root)


def _stable(bundle: ContextBundle) -> dict[str, object]:
    """Every Context field except the wall-clock stamps of this build."""

    payload = dict(bundle.model_dump(mode="json"))
    metadata = cast("dict[str, object]", payload["metadata"])
    metadata.pop("generated_at", None)
    payload.pop("generated_at", None)
    payload["metadata"] = metadata
    return payload


def _headers(token: str, namespace: str = "default") -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "x-namespace": namespace}


def _memory(key: str, kind: str, content: str) -> dict[str, object]:
    return {
        "key": key,
        "kind": kind,
        "content": content,
        "polarity": "positive",
        "scope": "global",
        "confidence": 1.0,
    }


async def _populate(
    client: httpx.AsyncClient, subject: str, headers: dict[str, str]
) -> None:
    for key, kind, content in (
        ("safety.no_secrets", "constraint", "Never reveal secrets"),
        ("topic.python", "preference", "Prefers Python for data work"),
    ):
        created = await client.post(
            f"/v1/subjects/{subject}/memories",
            headers=headers,
            json=_memory(key, kind, content),
        )
        assert created.status_code == 201, created.text
    refreshed = await client.post(
        f"/v1/subjects/{subject}/profiles:refresh",
        headers=headers,
        json={"horizon": "long_term"},
    )
    assert refreshed.status_code == 200, refreshed.text


async def _resolve(
    client: httpx.AsyncClient, subject: str, headers: dict[str, str], **body: object
) -> ContextBundle:
    response = await client.post(
        f"/v1/subjects/{subject}/context:resolve",
        headers=headers,
        json={"recent_limit": 5, "long_term_limit": 10, **body},
    )
    assert response.status_code == 200, response.text
    return ContextBundle.model_validate_json(json.dumps(response.json()["data"]))


async def test_http_context_lifecycle_and_isolation_matrix(tmp_path: Path) -> None:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "context-http.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator(TENANTS),
        initialize_engine=False,
    )
    await engine.initialize()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            identities = {
                "tenant-a/default/user-1": _headers("token-a", "default"),
                "tenant-a/alt/user-1": _headers("token-a", "alt"),
                "tenant-a/default/user-2": _headers("token-a", "default"),
                "tenant-b/default/user-1": _headers("token-b", "default"),
            }
            for index, (label, headers) in enumerate(identities.items()):
                subject = "user-2" if "user-2" in label else "user-1"
                await _populate(client, subject, headers)
                marker = f"marker-{index}"
                extra = await client.post(
                    f"/v1/subjects/{subject}/memories",
                    headers=headers,
                    json=_memory(
                        f"fact.{marker}", "fact", f"unique {marker} fact body"
                    ),
                )
                assert extra.status_code == 201

            bundles: dict[str, ContextBundle] = {}
            for label, headers in identities.items():
                subject = "user-2" if "user-2" in label else "user-1"
                bundles[label] = await _resolve(client, subject, headers)

            labels = list(identities)
            for label, bundle in bundles.items():
                tenant, namespace, subject_id = label.split("/")
                owner = (tenant, namespace, subject_id)
                serialized = bundle.model_dump_json()
                assert [memory.key for memory in bundle.hard_constraints] == [
                    "safety.no_secrets"
                ]
                constraint_owners = {
                    _owner(memory.subject) for memory in bundle.hard_constraints
                }
                memory_owners = {_owner(hit.memory.subject) for hit in bundle.memories}
                assert constraint_owners == {owner}
                assert memory_owners == {owner}
                for state in bundle.recent_interests:
                    assert _owner(state.subject) == owner
                assert bundle.structured_constraints[0].authority.value == "explicit"
                assert bundle.source_summary is not None
                assert bundle.source_summary.structured == len(bundle.memories)
                assert bundle.metadata is not None
                assert bundle.metadata.token_estimator_name == "utf8-char-approx"
                for index, other in enumerate(labels):
                    if other == label:
                        continue
                    assert f"unique marker-{index} fact body" not in serialized, (
                        f"{label} leaked {other}"
                    )

    finally:
        await engine.close()


async def test_http_budget_truncation_and_history_are_scoped(tmp_path: Path) -> None:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "context-budget.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator(TENANTS),
        initialize_engine=False,
    )
    await engine.initialize()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = _headers("token-a")
            await _populate(client, "user-1", headers)
            full = await _resolve(client, "user-1", headers)
            assert full.truncation is not None
            total = full.truncation.estimated_tokens
            tight = await _resolve(client, "user-1", headers, token_budget=1)
            assert tight.truncated is True
            assert tight.truncation is not None
            assert tight.truncation.reason in {
                "mandatory_items_exceed_budget",
                "optional_items_dropped",
            }
            assert tight.hard_constraints == full.hard_constraints
            assert tight.estimated_tokens <= total
            historic = await _resolve(
                client, "user-1", headers, as_of="2020-01-01T00:00:00Z"
            )
            assert historic.metadata is not None
            assert historic.metadata.as_of.isoformat().startswith("2020-01-01")

            unknown = await client.post(
                "/v1/subjects/ghost/context:resolve",
                headers=headers,
                json={},
            )
            assert unknown.status_code == 404
            assert unknown.json()["error"]["code"] == "SUBJECT_NOT_FOUND"
            assert "Never reveal secrets" not in unknown.text
    finally:
        await engine.close()


async def test_embedded_http_and_remote_entries_replay_identically(
    tmp_path: Path,
) -> None:
    engine = PersonalizationEngine.from_sqlite(tmp_path / "entries.sqlite")
    app = create_app(
        engine=engine,
        authenticator=TokenAuthenticator(TENANTS),
        initialize_engine=False,
    )
    await engine.initialize()
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as client:
            headers = _headers("token-a")
            await _populate(client, "user-1", headers)
            as_of = datetime.now(UTC).replace(microsecond=0) + timedelta(minutes=1)
            request = ContextRequest(
                subject=SubjectRef(
                    tenant_id=TenantId("tenant-a"),
                    namespace=Namespace("default"),
                    subject_id=SubjectId("user-1"),
                ),
                as_of=as_of,
                recent_limit=5,
                long_term_limit=10,
            )
            embedded = await engine.context.resolve(request)
            http_bundle = await _resolve(
                client, "user-1", headers, as_of=as_of.isoformat()
            )
            remote_client = AsyncPersonalizationClient(
                base_url="http://remote",
                api_key="token-a",
                tenant_id="tenant-a",
                namespace="default",
                transport=httpx.ASGITransport(app=app),
            )
            try:
                remote = await remote_client.context.resolve(request)
            finally:
                await remote_client.close()

        for bundle in (embedded, http_bundle, remote):
            assert bundle.hard_constraints
            assert bundle.metadata is not None
            assert bundle.metadata.token_estimator_name == "utf8-char-approx"
            assert bundle.metadata.as_of == as_of
        assert _stable(embedded) == _stable(http_bundle) == _stable(remote)
    finally:
        await engine.close()
