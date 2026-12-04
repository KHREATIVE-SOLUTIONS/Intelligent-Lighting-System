"""Fixture realism: dimmer curve and lamp response

Revision ID: 013
Revises: 012
Create Date: 2026-12-01 00:00:00.000000

Adds `fixtures.dimmer_curve`, `lamp_type`, `rise_ms` and `fall_ms`
(docs/DIMMER_EFFECTS.md, D9). All nullable and additive: a profile without
them takes the defaults for its lamp, and the lamp is inferred, so an
existing LED profile sends exactly the bytes it sent before.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '013'
down_revision: Union[str, None] = '012'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME = 'fixtures'
COLUMNS = (
    ('dimmer_curve', sa.String(length=20)),
    ('lamp_type', sa.String(length=20)),
    ('rise_ms', sa.Float()),
    ('fall_ms', sa.Float()),
)


def _existing() -> set:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE_NAME):
        return {name for name, _ in COLUMNS}  # nothing to add to: treat as done
    return {c['name'] for c in inspector.get_columns(TABLE_NAME)}


def upgrade() -> None:
    have = _existing()
    for name, kind in COLUMNS:
        if name not in have:
            op.add_column(TABLE_NAME, sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE_NAME):
        return
    have = {c['name'] for c in inspector.get_columns(TABLE_NAME)}
    drop = [name for name, _ in COLUMNS if name in have]
    if not drop:
        return
    with op.batch_alter_table(TABLE_NAME) as batch:
        for name in drop:
            batch.drop_column(name)
