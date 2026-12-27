"""CI check: undo and redo the latest migration (``python -m scripts.migration_round_trip``, from ``backend/``).

Usually that is ``alembic downgrade -1`` then ``alembic upgrade head``. When the latest revision is a merge point (two
parents, e.g. after merging two migration lines), ``downgrade -1`` is ambiguous and Alembic refuses it. Then each side
is round-tripped in turn: the merge and the latest migration on that side are undone (downgrade to that parent's own
parent), then upgraded back to head. So the latest real migration of both lines is checked, not just the empty merge.
"""

from __future__ import annotations

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory


def targets(script: ScriptDirectory) -> list[str]:
    heads = script.get_heads()
    if len(heads) != 1:
        raise SystemExit(f"expected exactly one migration head, found {len(heads)}: {', '.join(heads)}")
    down = script.get_revision(heads[0]).down_revision
    if not isinstance(down, tuple):
        return ["-1"]
    out = []
    for parent in down:
        before = script.get_revision(parent).down_revision
        # A parent that is itself a merge (or the first migration): undo just the latest merge back to that parent.
        out.append(before if isinstance(before, str) else parent)
    return out


def main() -> None:
    config = Config("alembic.ini")
    for target in targets(ScriptDirectory.from_config(config)):
        print(f"round trip: downgrade {target}, then upgrade head", flush=True)
        command.downgrade(config, target)
        command.upgrade(config, "head")


if __name__ == "__main__":
    main()
