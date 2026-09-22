from __future__ import annotations

import json
from pathlib import Path
from uuid import UUID

from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text


def _config(path: Path) -> Config:
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{path}")
    return config


def test_v030_migration_backfills_legacy_inference_rows_and_downgrades(
    tmp_path: Path,
) -> None:
    path = tmp_path / "v030-inference.sqlite"
    config = _config(path)
    command.upgrade(config, "0001_initial")
    engine = create_engine(f"sqlite:///{path}")
    observation_id = str(UUID(int=1))
    state_id = str(UUID(int=2))
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO feature_observations "
                "(id, subject_pk, dimension, value_key, value, score, polarity, "
                "confidence, occurred_at, source_event_id, evidence_id, "
                "extractor_name, extractor_version, created_at) "
                "VALUES (:id, :subject_pk, :dimension, :value_key, :value, :score, "
                ":polarity, :confidence, :occurred_at, :source_event_id, "
                ":evidence_id, :extractor_name, :extractor_version, :created_at)"
            ),
            {
                "id": observation_id,
                "subject_pk": str(UUID(int=10)),
                "dimension": "topic",
                "value_key": "python",
                "value": "{}",
                "score": 0.8,
                "polarity": "positive",
                "confidence": 0.7,
                "occurred_at": "2026-09-22 00:00:00",
                "source_event_id": str(UUID(int=11)),
                "evidence_id": str(UUID(int=12)),
                "extractor_name": "topic",
                "extractor_version": "1.0",
                "created_at": "2026-09-22 00:00:00",
            },
        )
        connection.execute(
            text(
                "INSERT INTO feature_states "
                "(id, subject_pk, dimension, value_key, value, long_term_score, "
                "short_term_score, confidence, positive_evidence_count, "
                "negative_evidence_count, neutral_evidence_count, first_evidence_at, "
                "last_evidence_at, aggregator_name, algorithm_version, updated_at) "
                "VALUES (:id, :subject_pk, :dimension, :value_key, :value, :long, "
                ":short, :confidence, :positive, :negative, :neutral, :first_at, "
                ":last_at, :aggregator, :algorithm, :updated_at)"
            ),
            {
                "id": state_id,
                "subject_pk": str(UUID(int=10)),
                "dimension": "topic",
                "value_key": "python",
                "value": "{}",
                "long": 0.8,
                "short": 0.4,
                "confidence": 0.7,
                "positive": 2,
                "negative": 1,
                "neutral": 0,
                "first_at": "2026-09-21 00:00:00",
                "last_at": "2026-09-22 00:00:00",
                "aggregator": "frequency",
                "algorithm": "1.0",
                "updated_at": "2026-09-22 00:00:00",
            },
        )

    command.upgrade(config, "head")
    with engine.connect() as connection:
        observation = connection.execute(
            text(
                "SELECT source_reliability, valid_from, valid_until "
                "FROM feature_observations WHERE id=:id"
            ),
            {"id": observation_id},
        ).one()
        state = connection.execute(
            text(
                "SELECT status, confidence_factors, as_of, valid_from, "
                "pipeline_name, pipeline_version FROM feature_states WHERE id=:id"
            ),
            {"id": state_id},
        ).one()

    assert observation.source_reliability == 1.0
    assert observation.valid_from is None
    assert observation.valid_until is None
    assert state.status == "candidate"
    factors = state.confidence_factors
    if isinstance(factors, str):
        factors = json.loads(factors)
    assert factors["overall"] == 0.7
    assert factors["evidence_sufficiency"] == 0.6
    assert state.as_of == "2026-09-22 00:00:00"
    assert state.valid_from == "2026-09-21 00:00:00"
    assert state.pipeline_name == "legacy"
    assert state.pipeline_version == "0.2.0"

    command.downgrade(config, "0002_privacy_audit")
    columns = {
        column["name"] for column in inspect(engine).get_columns("feature_states")
    }
    assert (
        not {
            "status",
            "confidence_factors",
            "as_of",
            "valid_from",
            "valid_until",
            "pipeline_name",
            "pipeline_version",
        }
        & columns
    )
    engine.dispose()
