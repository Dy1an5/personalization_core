import inspect

from personalization_core.application import (
    InputMappingConfig,
    InputMappingRule,
    InputPath,
    InputValueType,
    MappingTarget,
    ScopeBinding,
    SubjectScopeMapping,
)


def test_mapping_schema_is_public_from_application_boundary() -> None:
    assert (
        InputMappingConfig.__module__
        == "personalization_core.application.input_mapping"
    )
    assert (
        InputMappingRule.__module__ == "personalization_core.application.input_mapping"
    )
    assert (
        SubjectScopeMapping.__module__
        == "personalization_core.application.input_mapping"
    )
    assert InputPath is not None
    assert MappingTarget is not None
    assert issubclass(InputValueType, str)
    assert issubclass(ScopeBinding, object)


def test_mapping_models_are_frozen_and_serializable() -> None:
    config_fields = InputMappingConfig.model_fields
    assert tuple(config_fields) == ("name", "version", "scope", "fields")
    assert InputMappingRule.model_config.get("frozen") is True
    assert InputMappingConfig.model_config.get("strict") is True
    assert "eval" not in inspect.getsource(InputMappingRule).lower()


def test_json_serialization_round_trips_explicit_enum_and_tuple_values() -> None:
    config = InputMappingConfig.model_validate(
        {
            "name": "fixture",
            "version": "1",
            "scope": {
                "tenant_id": {"source": "caller"},
                "namespace": {"source": "fixed", "value": "default"},
                "subject_id": {"source": "payload", "path": "user.id"},
            },
            "fields": [{"target": "event.source", "constant": "fixture"}],
        }
    )

    restored = InputMappingConfig.model_validate(config.model_dump(mode="json"))
    assert restored == config
