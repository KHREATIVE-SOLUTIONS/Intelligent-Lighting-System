"""Rig room display mesh

Revision ID: 014
Revises: 011
Create Date: 2026-11-29 00:00:00.000000

Adds the table `rig_room_meshes` (the applied scan's display copy as a GLB,
one row per rig, never read with the rig) and `rigs.room_mesh_info` (its
summary, sent with the rig), docs/ROOM_SCAN.md. Additive: a rig without them
has no display copy and the 3D view offers no Scanned room toggle.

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
COLUMN_NAME = 'room_mesh_info'
MESH_TABLE = 'rig_room_meshes'


def _has_column(bind) -> bool:
    inspector = sa.inspect(bind)
    if not inspector.has_table(TABLE_NAME):
        return False
    return COLUMN_NAME in {c['name'] for c in inspector.get_columns(TABLE_NAME)}


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if not inspector.has_table(TABLE_NAME):
        return
    if not _has_column(bind):
        op.add_column(TABLE_NAME, sa.Column(COLUMN_NAME, sa.JSON(), nullable=True))
    if not inspector.has_table(MESH_TABLE):
        op.create_table(
            MESH_TABLE,
            sa.Column('rig_id', sa.Integer(), sa.ForeignKey('rigs.id', ondelete='CASCADE'), primary_key=True),
            sa.Column('stamp', sa.String(length=32), nullable=False),
            sa.Column('data', sa.LargeBinary(), nullable=False),
        )


def downgrade() -> None:
    bind = op.get_bind()
    if sa.inspect(bind).has_table(MESH_TABLE):
        op.drop_table(MESH_TABLE)
    if _has_column(bind):
        op.drop_column(TABLE_NAME, COLUMN_NAME)
