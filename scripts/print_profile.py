"""Process local data and print one subject's latest Profile as JSON."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

from personalization_core.public import (
    Namespace,
    PersonalizationEngine,
    SubjectId,
    SubjectRef,
    TenantId,
)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", default="personalization.db", help="SQLite path")
    parser.add_argument("--tenant", default="local")
    parser.add_argument("--namespace", default="default")
    parser.add_argument("--subject", default="user-001")
    return parser.parse_args()


async def _run(args: argparse.Namespace) -> None:
    subject = SubjectRef(
        tenant_id=TenantId(args.tenant),
        namespace=Namespace(args.namespace),
        subject_id=SubjectId(args.subject),
    )

    async with PersonalizationEngine.from_sqlite(Path(args.db)) as engine:
        await engine.initialize()
        while True:
            result = await engine.run_pending_jobs(limit=100)
            if result.claimed == 0:
                break
        profile = await engine.profiles.refresh(subject)
        print(profile.model_dump_json(indent=2))


def main() -> None:
    asyncio.run(_run(_parse_args()))


if __name__ == "__main__":
    main()
