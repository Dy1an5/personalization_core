from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import HTMLResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, ValidationError

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.enums import Polarity
from personalization_core.domain.errors import SubjectDeletedError, SubjectNotFoundError
from personalization_core.domain.events import EventCreate
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)
from personalization_core.ports.repositories import (
    EventFilter,
    FeatureStateFilter,
    MemoryFilter,
    Page,
)

from ..dependencies import get_runtime

# The HTML/JavaScript document is intentionally inline so the local tool has no
# static-file packaging or extra runtime dependency.
# ruff: noqa: E501
router = APIRouter(tags=["local-web"])

LocalText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]


class LocalEventRequest(BaseModel):
    """Small browser-facing envelope; scope is still converted to a SubjectRef."""

    model_config = ConfigDict(extra="forbid")

    tenant_id: LocalText = "local"
    namespace: LocalText = "default"
    subject_id: LocalText
    event_type: LocalText
    source: LocalText = "manual-web"
    idempotency_key: LocalText
    value: float | None = Field(default=None, allow_inf_nan=False)
    polarity: Polarity = Polarity.UNKNOWN
    properties: dict[str, Any] = Field(default_factory=dict)
    occurred_at: datetime | None = None
    schema_version: LocalText = "1"

    def to_domain(self) -> tuple[SubjectRef, EventIngestionInput]:
        occurred_at = self.occurred_at or datetime.now(UTC)
        if occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            occurred_at = occurred_at.replace(tzinfo=UTC)
        subject = SubjectRef(
            tenant_id=TenantId(self.tenant_id),
            namespace=Namespace(self.namespace),
            subject_id=SubjectId(self.subject_id),
        )
        event = EventCreate(
            event_type=self.event_type,
            source=self.source,
            idempotency_key=self.idempotency_key,
            value=self.value,
            polarity=self.polarity,
            properties=self.properties,
            occurred_at=occurred_at,
            schema_version=self.schema_version,
        )
        return subject, EventIngestionInput(event=event)


def _model_json(value: Any) -> Any:
    return jsonable_encoder(value, exclude_none=True)


def _empty_data() -> dict[str, Any]:
    return {"events": [], "memories": [], "feature_states": [], "profile": None}


@router.get("/", response_class=HTMLResponse, include_in_schema=False)
async def local_home() -> HTMLResponse:
    return HTMLResponse(LOCAL_WEB_HTML)


@router.post("/ui/ingest", include_in_schema=False)
async def local_ingest(request: Request, body: LocalEventRequest) -> JSONResponse:
    try:
        subject, event_input = body.to_domain()
    except ValidationError as exc:
        raise HTTPException(
            status_code=422, detail="scope or event fields are invalid"
        ) from exc
    result = await get_runtime(request).engine.event_service.ingest_event(
        subject, event_input
    )
    return JSONResponse({"data": _model_json(result)})


@router.get("/ui/data", include_in_schema=False)
async def local_data(
    request: Request,
    tenant_id: str = Query(default="local", min_length=1, max_length=100),
    namespace: str = Query(default="default", min_length=1, max_length=100),
    subject_id: str = Query(..., min_length=1, max_length=200),
) -> JSONResponse:
    try:
        subject = SubjectRef(
            tenant_id=TenantId(tenant_id),
            namespace=Namespace(namespace),
            subject_id=SubjectId(subject_id),
        )
    except ValidationError as exc:
        raise HTTPException(status_code=422, detail="scope is invalid") from exc
    engine = get_runtime(request).engine
    try:
        events = await engine.event_service.list_events(
            subject, EventFilter(), Page(100)
        )
        memories = await engine.memory_service.list_memories(
            subject, MemoryFilter(), Page(100)
        )
        feature_states = await engine.feature_service.list_feature_states(
            subject, FeatureStateFilter()
        )
        profile = await engine.profile_service.get_latest_profile(subject)
    except (SubjectNotFoundError, SubjectDeletedError):
        return JSONResponse({"data": _empty_data()})
    return JSONResponse(
        {
            "data": {
                "events": _model_json(events.items),
                "memories": _model_json(memories.items),
                "feature_states": _model_json(feature_states),
                "profile": _model_json(profile),
            }
        }
    )


LOCAL_WEB_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Personalization Core · Local Web</title>
  <style>
    :root { color-scheme: light; font-family: Inter, system-ui, sans-serif; background: #f5f7fb; color: #172033; }
    body { max-width: 1280px; margin: 0 auto; padding: 32px 20px 64px; }
    h1 { margin-bottom: 6px; } h2 { margin-top: 0; }
    .muted { color: #68738a; } .grid { display: grid; grid-template-columns: minmax(340px, 0.8fr) minmax(480px, 1.2fr); gap: 20px; align-items: start; }
    section { background: white; border: 1px solid #e1e6ef; border-radius: 14px; padding: 20px; box-shadow: 0 4px 16px #1720330b; margin-top: 20px; }
    label { display: block; font-size: 13px; font-weight: 650; margin: 12px 0 5px; } input, select, textarea { width: 100%; box-sizing: border-box; border: 1px solid #cbd3e1; border-radius: 8px; padding: 9px 10px; font: inherit; } textarea { min-height: 110px; font-family: ui-monospace, monospace; }
    .two { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; } button { border: 0; border-radius: 8px; padding: 10px 14px; margin-top: 16px; background: #315efb; color: white; font-weight: 700; cursor: pointer; } button.secondary { background: #e9eefc; color: #2444a8; }
    .status { min-height: 24px; margin-top: 12px; white-space: pre-wrap; } .ok { color: #147a45; } .error { color: #b42318; }
    .table-wrap { overflow-x: auto; } table { width: 100%; border-collapse: collapse; font-size: 13px; } th, td { text-align: left; vertical-align: top; padding: 9px 7px; border-bottom: 1px solid #edf0f5; } th { color: #68738a; font-size: 12px; } code, pre { white-space: pre-wrap; word-break: break-word; } .empty { color: #8993a6; padding: 12px 0; }
    @media (max-width: 900px) { .grid { grid-template-columns: 1fr; } }
  </style>
</head>
<body>
  <h1>Personalization Core</h1>
  <p class="muted">本地 SQLite 手动录入与查看工具。页面只建议绑定 localhost 使用。</p>
  <div class="grid">
    <section>
      <h2>写入 Event</h2>
      <form id="event-form">
        <div class="two"><div><label>Tenant ID</label><input name="tenant_id" value="local" required></div><div><label>Namespace</label><input name="namespace" value="default" required></div></div>
        <label>Subject ID</label><input name="subject_id" placeholder="user-001" required>
        <div class="two"><div><label>Event type</label><input name="event_type" placeholder="article.viewed" required></div><div><label>Source</label><input name="source" value="manual-web" required></div></div>
        <div class="two"><div><label>Idempotency key</label><input name="idempotency_key" placeholder="view-001" required></div><div><label>Schema version</label><input name="schema_version" value="1" required></div></div>
        <div class="two"><div><label>Occurred at</label><input name="occurred_at" type="datetime-local"></div><div><label>Value (optional)</label><input name="value" type="number" step="any"></div></div>
        <label>Polarity</label><select name="polarity"><option value="unknown">unknown</option><option value="positive">positive</option><option value="neutral">neutral</option><option value="negative">negative</option></select>
        <label>Properties (JSON)</label><textarea name="properties">{"topic":"demo"}</textarea>
        <button type="submit">写入 Core</button>
        <div id="form-status" class="status"></div>
      </form>
    </section>
    <section>
      <h2>查看当前 Subject</h2>
      <p class="muted">读取和写入使用上方相同的 tenant / namespace / subject。</p>
      <button class="secondary" id="refresh" type="button">刷新 SQLite 数据</button>
      <div id="data-status" class="status"></div>
      <div id="data"></div>
    </section>
  </div>
  <script>
    const form = document.querySelector('#event-form');
    const status = document.querySelector('#form-status');
    const dataStatus = document.querySelector('#data-status');
    const dataEl = document.querySelector('#data');
    const esc = value => String(value ?? '').replace(/[&<>'"]/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;',"'":'&#39;','"':'&quot;'}[ch]));
    const readScope = () => Object.fromEntries(['tenant_id','namespace','subject_id'].map(k => [k, form.elements[k].value.trim()]));
    const json = value => esc(JSON.stringify(value ?? {}, null, 2));
    const table = (title, columns, rows) => `<h3>${title} (${rows.length})</h3>${rows.length ? `<div class="table-wrap"><table><thead><tr>${columns.map(c => `<th>${c[0]}</th>`).join('')}</tr></thead><tbody>${rows.map(row => `<tr>${columns.map(c => `<td>${c[1](row)}</td>`).join('')}</tr>`).join('')}</tbody></table></div>` : '<div class="empty">暂无数据</div>'}`;
    const render = value => {
      dataEl.innerHTML = table('Events', [['时间', r => esc(r.occurred_at)], ['类型', r => esc(r.event_type)], ['来源', r => esc(r.source)], ['属性', r => `<code>${json(r.properties)}</code>`]], value.events)
        + table('Memories', [['Key', r => esc(r.key)], ['Kind', r => esc(r.kind)], ['Content', r => esc(r.content)], ['Confidence', r => esc(r.confidence)]], value.memories)
        + table('Feature States', [['Dimension', r => esc(r.dimension)], ['Value', r => esc(r.value_key)], ['Status', r => esc(r.status)], ['Score', r => esc(r.score)]], value.feature_states)
        + (value.profile ? `<h3>Latest Profile</h3><pre>${json(value.profile)}</pre>` : '<h3>Latest Profile</h3><div class="empty">暂无 Profile</div>');
    };
    async function refresh() {
      const scope = readScope();
      if (!scope.subject_id) { dataStatus.textContent = '请先填写 Subject ID'; dataStatus.className = 'status error'; return; }
      dataStatus.textContent = '读取中…'; dataStatus.className = 'status';
      const query = new URLSearchParams(scope);
      try { const response = await fetch(`/ui/data?${query}`); const body = await response.json(); if (!response.ok) throw new Error(body.detail || '读取失败'); render(body.data); dataStatus.textContent = '已刷新'; dataStatus.className = 'status ok'; }
      catch (error) { dataStatus.textContent = error.message; dataStatus.className = 'status error'; }
    }
    form.addEventListener('submit', async event => {
      event.preventDefault(); status.textContent = '写入中…'; status.className = 'status';
      const raw = Object.fromEntries(new FormData(form));
      let properties; try { properties = JSON.parse(raw.properties || '{}'); } catch { status.textContent = 'Properties 必须是合法 JSON'; status.className = 'status error'; return; }
      const payload = {...readScope(), event_type: raw.event_type.trim(), source: raw.source.trim(), idempotency_key: raw.idempotency_key.trim(), schema_version: raw.schema_version.trim(), polarity: raw.polarity, properties};
      if (raw.value !== '') payload.value = Number(raw.value);
      if (raw.occurred_at) payload.occurred_at = new Date(raw.occurred_at).toISOString();
      try { const response = await fetch('/ui/ingest', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(payload)}); const body = await response.json(); if (!response.ok) throw new Error(body.detail || body.error?.message || '写入失败'); status.textContent = `写入成功：${body.data.status} · ${body.data.event.id}`; status.className = 'status ok'; await refresh(); }
      catch (error) { status.textContent = error.message; status.className = 'status error'; }
    });
    document.querySelector('#refresh').addEventListener('click', refresh);
  </script>
</body>
</html>"""
