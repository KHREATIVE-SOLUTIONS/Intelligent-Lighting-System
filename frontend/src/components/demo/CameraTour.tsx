/**
 * Owner demo camera tour: drives the scene's own camera and orbit controls
 * through the views in tourViews.ts. Drawn inside the visualizer's Canvas.
 *
 * Everything per frame lives in refs, so the tour costs no React render. A
 * drag (or wheel zoom) on the controls pauses it; ten seconds after the user
 * lets go it eases back in from wherever they left the camera, by a way
 * planned round the truss when it (re)starts (planTourEntry).
 *
 * While it drives the camera (or a ?tourView pin holds it) the controls'
 * maxPolarAngle is lifted if a view looks up (Movers close in a room), and put
 * back to the scene's own value when the user grabs the camera, while the tour
 * waits to resume, and when the tour is switched off. The visualizer's prop is
 * left as it is, so the normal 3D view and the editor never see the change.
 */
import { useContext, useEffect, useMemo, useRef } from 'react';
import { useFrame, useThree } from '@react-three/fiber';
import type { Rig } from '../../types';
import {
  RESUME_AFTER_MS, pinnedTourIndex, planTourEntry, polarClamp, releasePolarClamp, stepPolarClamp, tourPose,
} from './tourViews';
import type { TourEntry, TourPose } from './tourViews';
import { SceneRoomContext, tourPlanFor } from './roomForTour';

/** The part of drei's OrbitControls the tour uses. */
type TourControls = {
  target: { x: number; y: number; z: number; set: (x: number, y: number, z: number) => void };
  enabled: boolean;
  maxPolarAngle: number;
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

  const plan = useMemo(() => tourPlanFor(sceneRoom, rig.fixtures ?? []), [rig, sceneRoom]);
  const { views } = plan;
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
    from: null as TourEntry | null,
  });

  // A new rig, or the room arriving after the tour started (it was planned
  // without walls): start again from the live camera, on the first view.
  useEffect(() => {
    state.current.restart = true;
    state.current.from = null;
  }, [plan]);
  // The controls' polar clamp as the tour found it, and what it last set.
  const clamp = useRef(polarClamp());

  useEffect(() => {
    if (!controls) return undefined;
    clamp.current = polarClamp();
    const restorePolar = () => {
      const normal = releasePolarClamp(clamp.current, controls.maxPolarAngle);
      if (normal !== null) controls.maxPolarAngle = normal;
    };
    const onStart = () => {
      state.current.dragging = true;
      // The user has the camera: the scene's own clamp, before they move it.
      restorePolar();
    };
    const onEnd = () => {
      state.current.dragging = false;
      state.current.releasedAt = performance.now();
    };
    controls.addEventListener('start', onStart);
    controls.addEventListener('end', onEnd);
    return () => {
      controls.removeEventListener('start', onStart);
      controls.removeEventListener('end', onEnd);
      // The tour switched off, or the controls replaced: put the clamp back.
      restorePolar();
    };
  }, [controls]);

  useFrame((_, delta) => {
    const s = state.current;
    if (!controls) return;
    const driving = controls.enabled && !s.dragging && performance.now() - s.releasedAt >= RESUME_AFTER_MS;
    const maxPolar = stepPolarClamp(clamp.current, controls.maxPolarAngle, views, driving);
    if (controls.maxPolarAngle !== maxPolar) controls.maxPolarAngle = maxPolar;
    if (!controls.enabled) return;
    if (!driving) {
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
      const live: TourPose = {
        position: [camera.position.x, camera.position.y, camera.position.z],
        target: [t.x, t.y, t.z],
      };
      // In a room, round the truss and inside the walls, as the lap goes; from
      // outside them (the default camera) or against a truss, it cuts to the
      // nearest clear point first.
      s.from = planTourEntry(plan.room, plan.cruise, views, s.startIndex, live);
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
