"""Fixture gobo wheel slot table

Revision ID: 014
Revises: 013
Create Date: 2026-12-02 00:00:00.000000

Adds `fixtures.gobo_wheel` (docs/DIMMER_EFFECTS.md, D12c): the profile's gobo
wheel slot table as JSON. Nullable and additive: a profile without one keeps
the gobo palettes' generic values, so nothing on the wire changes.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '014'
down_revision: Union[str, None] = '013'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME = 'fixtures'
COLUMN = 'gobo_wheel'


def _columns() -> set:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE_NAME):
        return {COLUMN}  # nothing to add to: treat as done
    return {c['name'] for c in inspector.get_columns(TABLE_NAME)}


def upgrade() -> None:
    if COLUMN not in _columns():
        op.add_column(TABLE_NAME, sa.Column(COLUMN, sa.JSON(), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE_NAME):
        return
    if COLUMN not in {c['name'] for c in inspector.get_columns(TABLE_NAME)}:
        return
    with op.batch_alter_table(TABLE_NAME) as batch:
        batch.drop_column(COLUMN)
