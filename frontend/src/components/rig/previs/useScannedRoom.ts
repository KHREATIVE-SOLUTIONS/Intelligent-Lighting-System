/**
 * The Scanned room toggle's state for the 3D view (docs/ROOM_SCAN.md, slice 38).
 *
 * - Offered only where the rig has a display copy (`room_mesh_info`).
 * - Off by default. The GLB is fetched the first time it is switched on, and
 *   kept: off and on again draws the same one, with no second fetch. A new
 *   copy (another stamp, or another rig) is fetched the next time it is on.
 * - The opacity lives in a ref the mesh reads in the frame loop, so moving the
 *   slider re-renders the slider, not the scene.
 * - A point cloud's copy (slice 39, `room_mesh_info.kind` "points") also has a
 *   point size, in a ref the same way.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { MutableRefObject } from 'react';
import type { RoomMeshInfo } from '../../../types';
import { loadScannedRoom } from './loadScannedRoom';
import type { ScannedRoomModel } from './loadScannedRoom';

export const SCANNED_ROOM_OPACITY = 0.6;
/** A point cloud's point size, in metres (three's PointsMaterial.size with sizeAttenuation). */
export const SCANNED_ROOM_POINT_SIZE = 0.02;

export type ScannedRoomStatus = 'idle' | 'loading' | 'ready' | 'error';

export interface ScannedRoomState {
  /** Whether the rig has a display copy, so the toggle is offered at all. */
  available: boolean;
  on: boolean;
  setOn: (on: boolean) => void;
  status: ScannedRoomStatus;
  /** The slider's value, for the slider only. */
  opacity: number;
  setOpacity: (opacity: number) => void;
  /** What the mesh reads every frame. */
  opacityRef: MutableRefObject<number>;
  /** Whether the rig's copy is a point cloud's (slice 39), so the point size slider is offered. */
  points: boolean;
  pointSize: number;
  setPointSize: (size: number) => void;
  /** What the points read every frame. */
  pointSizeRef: MutableRefObject<number>;
  /** The loaded copy to draw, while the toggle is on; else null. */
  model: ScannedRoomModel | null;
}

function dispose(model: ScannedRoomModel | null) {
  if (!model) return;
  model.geometry.dispose();
  model.texture?.dispose();
}

export default function useScannedRoom(rigId: number | null | undefined, info: RoomMeshInfo | null | undefined): ScannedRoomState {
  const available = rigId != null && Boolean(info?.stamp);
  const key = available ? `${rigId}:${info!.stamp}` : null;
  const [on, setOnState] = useState(false);
  const [opacity, setOpacityState] = useState(SCANNED_ROOM_OPACITY);
  const opacityRef = useRef(SCANNED_ROOM_OPACITY);
  const [pointSize, setPointSizeState] = useState(SCANNED_ROOM_POINT_SIZE);
  const pointSizeRef = useRef(SCANNED_ROOM_POINT_SIZE);
  const [loaded, setLoaded] = useState<{ key: string; model: ScannedRoomModel } | null>(null);
  const [status, setStatus] = useState<ScannedRoomStatus>('idle');
  // Refs, not state, decide whether to fetch: the fetch effect then runs only when on, the rig or the copy change.
  const loadingKey = useRef<string | null>(null);
  const loadedKey = useRef<string | null>(null);
  const mounted = useRef(true);

  // A copy that is no longer the rig's is let go.
  useEffect(() => {
    if (loaded && loaded.key !== key) {
      dispose(loaded.model);
      loadedKey.current = null;
      setLoaded(null);
      if (loadingKey.current === null) setStatus('idle');
    }
  }, [key, loaded]);

  // Fetched the first time it is wanted, once per copy. Switching off mid-fetch does not waste it.
  useEffect(() => {
    if (!on || !key || rigId == null) return;
    if (loadedKey.current === key || loadingKey.current === key) return;
    loadingKey.current = key;
    setStatus('loading');
    loadScannedRoom(rigId).then(
      (model) => {
        // Unmounted, or a newer copy asked for since: this one is not wanted.
        if (!mounted.current || loadingKey.current !== key) { dispose(model); return; }
        loadingKey.current = null;
        loadedKey.current = key;
        setLoaded({ key, model });
        setStatus('ready');
      },
      () => {
        if (mounted.current && loadingKey.current === key) {
          loadingKey.current = null;
          setStatus('error');
        }
      },
    );
  }, [on, key, rigId]);

  // Unmounted: nothing kept on the GPU.
  const last = useRef(loaded);
  last.current = loaded;
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      dispose(last.current?.model ?? null);
    };
  }, []);

  const setOn = useCallback((next: boolean) => setOnState(next), []);
  const setOpacity = useCallback((next: number) => {
    opacityRef.current = next;
    setOpacityState(next);
  }, []);
  const setPointSize = useCallback((next: number) => {
    pointSizeRef.current = next;
    setPointSizeState(next);
  }, []);

  const model = on && available && loaded?.key === key ? loaded.model : null;
  const points = available && info?.kind === 'points';
  return {
    available, on: on && available, setOn, status, opacity, setOpacity, opacityRef,
    points, pointSize, setPointSize, pointSizeRef, model,
  };
}
