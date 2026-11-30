"""
Room Mesh Model
===============

The applied scan's display copy (a GLB, services/room_scan/display_mesh.py),
one row per rig, for the 3D view's Scanned room toggle. docs/ROOM_SCAN.md,
"What slice 38 built". A point cloud's copy (points, slice 39) is kept here too;
`rigs.room_mesh_info.kind` says which it is.

A table of its own, as the stage plot is, not a column on `rigs`: the copy can
be several megabytes and must never be read with the rig (a rig is read whole
in many places). Its summary, `rigs.room_mesh_info`, is what goes with the rig;
`stamp` here must match that summary's, so a row left behind is never served.
Scenery only: nothing reaches a device and no fixture moves.
"""

from sqlalchemy import Column, ForeignKey, Integer, LargeBinary, String

from app.db.database import Base


class RigRoomMesh(Base):
    """The scanned room's display copy for one rig."""

    __tablename__ = "rig_room_meshes"

    rig_id = Column(Integer, ForeignKey("rigs.id", ondelete="CASCADE"), primary_key=True)
    stamp = Column(String(32), nullable=False)
    data = Column(LargeBinary, nullable=False)
