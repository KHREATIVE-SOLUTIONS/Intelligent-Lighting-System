"""Rig function walk results

Revision ID: 012
Revises: 011
Create Date: 2026-11-29 00:00:00.000000

Adds `rigs.function_walks`, each fixture's last function walk (keyed by rig
fixture id; docs/FUNCTION_WALK.md). Nullable and additive: a rig without it
has simply not been walked.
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
COLUMN_NAME = 'function_walks'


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
