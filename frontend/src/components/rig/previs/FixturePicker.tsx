/**
 * Clicking a fixture in the 3D view opens its card (FixtureActions3d);
 * clicking empty space closes it.
 *
 * Listens on the canvas itself, not through react-three-fiber's pointer
 * events: those would raycast every fixture mesh on every pointer move. A
 * press that travels is the camera being turned and picks nothing. A click is
 * one ray against one point per fixture (fixturePick.ts).
 *
 * Off in Move fixtures mode, where a click is the drag layer's. Nothing here
 * sends DMX.
 */
import { useEffect, useMemo, useRef } from 'react';
import { useThree } from '@react-three/fiber';
import * as THREE from 'three';
import { isClick, pickFixture } from './fixturePick';
import type { PickPoint } from './fixturePick';
import { useFixtureCardStore } from './fixtureCardStore';

export function FixturePicker({ points, enabled }: { points: PickPoint[]; enabled: boolean }) {
  const camera = useThree((state) => state.camera);
  const gl = useThree((state) => state.gl);
  const raycaster = useMemo(() => new THREE.Raycaster(), []);
  const pointer = useMemo(() => new THREE.Vector2(), []);
  // Read by the listeners, which outlive a render: the camera is swapped with the view.
  const latest = useRef({ points, camera });
  latest.current = { points, camera };

  useEffect(() => {
    if (!enabled) {
      useFixtureCardStore.getState().close();
      return undefined;
    }
    const element = gl.domElement;
    let pressedAt: { x: number; y: number } | null = null;
    const onDown = (event: PointerEvent) => {
      pressedAt = event.button === 0 ? { x: event.clientX, y: event.clientY } : null;
    };
    const onUp = (event: PointerEvent) => {
      const from = pressedAt;
      pressedAt = null;
      if (!from || event.button !== 0 || !isClick(from, { x: event.clientX, y: event.clientY })) return;
      const rect = element.getBoundingClientRect();
      pointer.set(
        ((event.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1,
        -((event.clientY - rect.top) / Math.max(1, rect.height)) * 2 + 1,
      );
      raycaster.setFromCamera(pointer, latest.current.camera);
      const id = pickFixture(
        { origin: raycaster.ray.origin, direction: raycaster.ray.direction },
        latest.current.points,
      );
      const store = useFixtureCardStore.getState();
      if (id === null) store.close();
      else store.open({ fixtureId: id, x: event.clientX - rect.left, y: event.clientY - rect.top });
    };
    const onCancel = () => {
      pressedAt = null;
    };
    // The press on the canvas, the release anywhere: the orbit controls take
    // the pointer on press, so a release may never reach the canvas itself.
    element.addEventListener('pointerdown', onDown);
    window.addEventListener('pointerup', onUp);
    window.addEventListener('pointercancel', onCancel);
    return () => {
      element.removeEventListener('pointerdown', onDown);
      window.removeEventListener('pointerup', onUp);
      window.removeEventListener('pointercancel', onCancel);
    };
  }, [enabled, gl, pointer, raycaster]);

  // The card belongs to this view: it goes when the view does.
  useEffect(() => () => useFixtureCardStore.getState().close(), []);

  return null;
}
