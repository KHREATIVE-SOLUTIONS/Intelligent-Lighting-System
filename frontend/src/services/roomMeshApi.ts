/**
 * The scanned room's display copy (docs/ROOM_SCAN.md, slice 38): a GLB, fetched
 * through the shared axios instance so it carries the operator's token. Not a
 * URL handed to a loader, which would not.
 */
import api from './api';

export const roomMeshPath = (rigId: number) => `/rigs/${rigId}/room-scan/mesh`;

export const roomMeshApi = {
  /** The GLB's bytes. Rejects with a 404 where the rig has no display copy. */
  glb: async (rigId: number): Promise<ArrayBuffer> => {
    const response = await api.get(roomMeshPath(rigId), { responseType: 'arraybuffer' });
    return response.data as ArrayBuffer;
  },
};
