"""Rig room display mesh

Revision ID: 014
Revises: 011
Create Date: 2026-11-29 00:00:00.000000

Adds `rigs.room_mesh` (the applied scan's display copy as a GLB) and
`rigs.room_mesh_info` (its summary, sent with the rig), docs/ROOM_SCAN.md.
Nullable and additive: a rig without them has no display copy and the 3D view
offers no Scanned room toggle.

Numbered 014, not 012: other open branches already use 012 (fixture label
token, pan/tilt flags, function walks) and 013. It revises 011, the head of
the base this branch was cut from; re-chain it when those land.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = '014'
down_revision: Union[str, None] = '011'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


TABLE_NAME = 'rigs'
COLUMNS = (('room_mesh', sa.LargeBinary()), ('room_mesh_info', sa.JSON()))


def _columns(bind) -> set:
    inspector = sa.inspect(bind)
    if not inspector.has_table(TABLE_NAME):
        return set()
    return {c['name'] for c in inspector.get_columns(TABLE_NAME)}


def upgrade() -> None:
    bind = op.get_bind()
    if not sa.inspect(bind).has_table(TABLE_NAME):
        return
    have = _columns(bind)
    for name, kind in COLUMNS:
        if name not in have:
            op.add_column(TABLE_NAME, sa.Column(name, kind, nullable=True))


def downgrade() -> None:
    bind = op.get_bind()
    have = _columns(bind)
    for name, _ in COLUMNS:
        if name in have:
            op.drop_column(TABLE_NAME, name)
