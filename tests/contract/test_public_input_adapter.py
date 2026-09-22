import inspect
from collections.abc import Mapping
from typing import get_type_hints

from personalization_core.application.dto import EventIngestionInput
from personalization_core.domain.identifiers import SubjectRef
from personalization_core.ports.input_adapter import GenericEventAdapter
from personalization_core.public import (
    EventIngestionInput as PublicEventIngestionInput,
)
from personalization_core.public import (
    GenericEventAdapter as PublicGenericEventAdapter,
)
from personalization_core.public import (
    SubjectRef as PublicSubjectRef,
)


def test_generic_event_adapter_is_a_stable_public_export() -> None:
    assert PublicGenericEventAdapter is GenericEventAdapter
    assert PublicEventIngestionInput is EventIngestionInput
    assert PublicSubjectRef is SubjectRef
    assert GenericEventAdapter.__module__ == "personalization_core.ports.input_adapter"


def test_protocol_signature_uses_only_public_generic_types() -> None:
    method = GenericEventAdapter.adapt

    assert str(inspect.signature(method)) == (
        "(self, subject: 'SubjectRef', payload: 'Mapping[str, object]') -> "
        "'EventIngestionInput'"
    )
    hints = get_type_hints(method)
    assert hints["subject"] is SubjectRef
    assert hints["payload"] == Mapping[str, object]
    assert hints["return"] is EventIngestionInput
