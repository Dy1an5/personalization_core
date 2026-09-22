from collections.abc import Mapping
from contextlib import suppress

from hypothesis import given
from hypothesis import strategies as st

from personalization_core.application import (
    InputMappingConfig,
    InputMappingRule,
    InputValueType,
    ScopeBinding,
    ScopeSource,
    SubjectScopeMapping,
    map_input,
)
from personalization_core.domain.errors import DomainError
from personalization_core.domain.identifiers import (
    Namespace,
    SubjectId,
    SubjectRef,
    TenantId,
)


def _subject() -> SubjectRef:
    return SubjectRef(
        tenant_id=TenantId("tenant"),
        namespace=Namespace("default"),
        subject_id=SubjectId("subject-1"),
    )


def _config() -> InputMappingConfig:
    return InputMappingConfig(
        name="fuzz",
        version="1",
        scope=SubjectScopeMapping(
            tenant_id=ScopeBinding(source=ScopeSource.CALLER),
            namespace=ScopeBinding(source=ScopeSource.CALLER),
            subject_id=ScopeBinding(source=ScopeSource.CALLER),
        ),
        fields=(
            InputMappingRule(target="event.event_type", constant="fuzz"),
            InputMappingRule(target="event.source", constant="fuzz"),
            InputMappingRule(target="event.idempotency_key", constant="fuzz-1"),
            InputMappingRule(
                target="event.occurred_at",
                constant="2026-09-22T00:00:00Z",
                value_type=InputValueType.DATETIME,
            ),
            InputMappingRule(target="event.schema_version", constant="1"),
            InputMappingRule(
                target="event.properties",
                path="payload",
                value_type=InputValueType.JSON,
            ),
        ),
    )


json_values = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | st.text(max_size=30),
    lambda children: (
        st.lists(children, max_size=3)
        | st.dictionaries(st.text(max_size=15), children, max_size=3)
    ),
    max_leaves=20,
)


@given(json_values)
def test_arbitrary_json_never_executes_or_raises_unstructured_errors(
    payload_value: object,
) -> None:
    payload: Mapping[str, object] = {"payload": payload_value}
    with suppress(DomainError):
        map_input(_subject(), payload, _config())
