/**
 * Owner demo camera tour: drives the scene's own camera and orbit controls
 * through the views in tourViews.ts. Drawn inside the visualizer's Canvas.
 *
 * Everything per frame lives in refs, so the tour costs no React render. A
 * drag (or wheel zoom) on the controls pauses it; ten seconds after the user
 * lets go it eases back in from wherever they left the camera.
 */
import { useContext, useEffect, useMemo, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import type { Rig } from '../../types';
import { RESUME_AFTER_MS, pinnedTourIndex, tourPose } from './tourViews';
import type { TourPose } from './tourViews';
import { SceneRoomContext, tourViewsFor } from './roomForTour';

/** The part of drei's OrbitControls the tour uses. */
type TourControls = {
  target: { x: number; y: number; z: number; set: (x: number, y: number, z: number) => void };
  enabled: boolean;
  update: () => void;
  addEventListener: (type: string, listener: () => void) => void;
  removeEventListener: (type: string, listener: () => void) => void;
};

/** A long frame (a background tab coming back) moves the tour no more than this. */
const MAX_STEP_MS = 100;

export default function CameraTour({ rig }: { rig: Rig }) {
  const camera = useThree((state) => state.camera);
  const controls = useThree((state) => state.controls) as unknown as TourControls | null;
  const canvas = useThree((state) => state.gl.domElement);
  // The room as the scene draws it; null for a rig with no room shell, or the venue hidden.
  const sceneRoom = useContext(SceneRoomContext);

  const views = useMemo(() => tourViewsFor(sceneRoom, rig.fixtures ?? []), [rig, sceneRoom]);
  // Dev only: ?tourView=<id> holds the camera still on one view, for a screen check.
  const pinned = useMemo(
    () => ((import.meta as unknown as { env?: { DEV?: boolean } }).env?.DEV ? pinnedTourIndex(views, window.location.search) : -1),
    [views],
  );

  const state = useRef({
    dragging: false,
    releasedAt: -Infinity,
    // Set when the tour (re)starts: it eases in from the live camera.
    restart: true,
    elapsed: 0,
    startIndex: 0,
    index: 0,
    from: null as TourPose | null,
  });

  useEffect(() => {
    if (!controls) return undefined;
    const onStart = () => { state.current.dragging = true; };
    const onEnd = () => {
      state.current.dragging = false;
      state.current.releasedAt = performance.now();
    };
    controls.addEventListener('start', onStart);
    controls.addEventListener('end', onEnd);
    return () => {
      controls.removeEventListener('start', onStart);
      controls.removeEventListener('end', onEnd);
    };
  }, [controls]);

  useFrame((_, delta) => {
    const s = state.current;
    if (!controls || !controls.enabled) return;
    if (s.dragging || performance.now() - s.releasedAt < RESUME_AFTER_MS) {
      s.restart = true;
      return;
    }
    if (pinned >= 0) {
      const view = views[pinned];
      if (canvas.dataset.tourView !== view.name) canvas.dataset.tourView = view.name;
      camera.position.set(view.position[0], view.position[1], view.position[2]);
      controls.target.set(view.target[0], view.target[1], view.target[2]);
      controls.update();
      return;
    }
    if (s.restart) {
      s.restart = false;
      s.elapsed = 0;
      s.startIndex = s.from ? (s.index + 1) % views.length : 0;
      const t = controls.target;
      s.from = {
        position: [camera.position.x, camera.position.y, camera.position.z],
        target: [t.x, t.y, t.z],
      };
    } else {
      s.elapsed += Math.min(delta * 1000, MAX_STEP_MS);
    }
    const pose = tourPose(views, s.elapsed, s.startIndex, s.from);
    s.index = pose.index;
    // Which view is on, for a screen check to read; written only when it changes.
    const name = views[pose.index].name;
    if (canvas.dataset.tourView !== name) canvas.dataset.tourView = name;
    camera.position.set(pose.position[0], pose.position[1], pose.position[2]);
    controls.target.set(pose.target[0], pose.target[1], pose.target[2]);
    controls.update();
  });

  return null;
}
