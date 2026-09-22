import pytest
from pydantic import ValidationError

from personalization_core.application.input_mapping import (
    InputMappingConfig,
    InputMappingRule,
    InputValueType,
    ScopeBinding,
    ScopeSource,
    SubjectScopeMapping,
)


def _scope() -> SubjectScopeMapping:
    return SubjectScopeMapping(
        tenant_id=ScopeBinding(source=ScopeSource.CALLER),
        namespace=ScopeBinding(source=ScopeSource.FIXED, value="default"),
        subject_id=ScopeBinding(source=ScopeSource.PAYLOAD, path="user.id"),
    )


def test_schema_accepts_paths_constants_defaults_and_type_conversion() -> None:
    config = InputMappingConfig(
        name="article-v1",
        version="1",
        scope=_scope(),
        fields=(
            InputMappingRule(
                target="event.event_type",
                constant="article.viewed",
            ),
            InputMappingRule(
                target="event.idempotency_key",
                path="event.id",
                required=True,
                value_type=InputValueType.STRING,
            ),
            InputMappingRule(
                target="event.value",
                path="metrics.score",
                default=0,
                value_type=InputValueType.NUMBER,
            ),
            InputMappingRule(
                target="entity.attributes",
                path="article",
                value_type=InputValueType.JSON,
            ),
        ),
    )

    assert config.model_dump(mode="json")["fields"][1]["path"] == "event.id"
    assert config.fields[2].default == 0


@pytest.mark.parametrize(
    "path",
    [
        "",
        "user.id.more.too.deep.too_deep",
        "user.id[0]",
        "user.__class__",
        "user.id()",
    ],
)
def test_path_is_bounded_and_not_an_expression(path: str) -> None:
    with pytest.raises(ValidationError):
        InputMappingRule(target="event.source", path=path)


def test_unknown_target_and_subject_rule_are_rejected() -> None:
    with pytest.raises(ValidationError):
        InputMappingRule(target="event.unknown", constant="x")  # type: ignore[arg-type]
    with pytest.raises(ValidationError, match="subject fields"):
        InputMappingRule(target="subject.namespace", path="namespace")


def test_rule_requires_one_source_and_rejects_ambiguous_fallbacks() -> None:
    with pytest.raises(ValidationError):
        InputMappingRule(target="event.source")
    with pytest.raises(ValidationError):
        InputMappingRule(target="event.source", path="source", constant="fixed")
    with pytest.raises(ValidationError):
        InputMappingRule(
            target="event.source", path="source", required=True, default="x"
        )


def test_duplicate_targets_and_untrusted_tenant_are_rejected() -> None:
    with pytest.raises(ValidationError, match="tenant_id"):
        SubjectScopeMapping(
            tenant_id=ScopeBinding(source=ScopeSource.PAYLOAD, path="tenant.id"),
            namespace=ScopeBinding(source=ScopeSource.CALLER),
            subject_id=ScopeBinding(source=ScopeSource.CALLER),
        )
    with pytest.raises(ValidationError, match="unique"):
        InputMappingConfig(
            name="duplicate",
            version="1",
            scope=_scope(),
            fields=(
                InputMappingRule(target="event.source", constant="a"),
                InputMappingRule(target="event.source", constant="b"),
            ),
        )
