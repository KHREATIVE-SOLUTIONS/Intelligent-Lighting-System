"""Rig fixture group orders

Revision ID: 012
Revises: 011
Create Date: 2026-11-30 00:00:00.000000

Adds `rigs.group_orders`, the order an operator set for each fixture group
({group name: [fixture id, ...]}; docs/DIMMER_EFFECTS.md), so group dimmer
effects walk a group in that order instead of patch order. Nullable and
additive: a rig without it keeps its groups in patch order, as before.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '012'
down_revision: Union[str, None] = '011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME = 'rigs'
COLUMN_NAME = 'group_orders'


def _has_column() -> bool:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE_NAME):
        return True  # nothing to add to: treat as done
    return any(c['name'] == COLUMN_NAME for c in inspector.get_columns(TABLE_NAME))


def upgrade() -> None:
    if _has_column():
        return
    op.add_column(TABLE_NAME, sa.Column(COLUMN_NAME, sa.JSON(), nullable=True))


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    if not inspector.has_table(TABLE_NAME):
        return
    if not any(c['name'] == COLUMN_NAME for c in inspector.get_columns(TABLE_NAME)):
        return
    with op.batch_alter_table(TABLE_NAME) as batch:
        batch.drop_column(COLUMN_NAME)
