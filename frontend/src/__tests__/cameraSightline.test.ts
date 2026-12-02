// Cameras that see past pillars (slice 49, backlog #58, docs/ROOM_SCAN.md):
// a preset in a column, or with one between it and what it looks at, is moved
// to the nearest 0.25 m grid point with a clear line, 0.6 m clear of the walls
// on its own side of them. A room with no pillars is the very same preset.
import { describe, expect, it } from 'vitest';
import { cameraBlocked, CAMERA_GRID, presetClearOfPillars } from '../components/rig/previs/cameraSightline';
import { CAMERA_WALL_CLEARANCE } from '../components/rig/previs/layout';
import type { CameraPreset } from '../components/rig/previs/layout';
import { outlineClearance } from '../components/rig/previs/outline';
import { drawnPillar } from '../components/rig/previs/pillars';
import type { DrawnPillar } from '../components/rig/previs/pillars';
import { boxFloor } from '../components/rig/previs/scanFloor';
import type { RoomShellPillar } from '../types';

const CEILING = 5;
const ROOM = boxFloor(-6, 6, -5, 5);

const pillar = (raw: Partial<RoomShellPillar> & { center_x: number; center_z: number }, index = 0): DrawnPillar => {
  const drawn = drawnPillar({ name: `Pillar ${index + 1}`, shape: 'round', radius: 0.3, ...raw } as RoomShellPillar, index, CEILING);
  if (!drawn) throw new Error('not drawable');
  return drawn;
};

// The Floor camera: over the heads on the dance floor, looking upstage at the booth.
const floor: CameraPreset = { position: [0, 2.2, 3], target: [0, 2.5, -4], maxPolar: 2, fov: 66 };
// The Front camera: outside the house wall, looking at the middle of the room.
const front: CameraPreset = { position: [0, 3, 9], target: [0, 2, 0], maxPolar: 1.6, fov: 50 };

const onGrid = (value: number, from: number) => {
  const steps = (value - from) / CAMERA_GRID;
  return Math.abs(steps - Math.round(steps)) < 1e-9;
};

describe('presetClearOfPillars', () => {
  it('gives the very same preset for a room with no pillars, a clear line, and the top view', () => {
    expect(presetClearOfPillars('floor', floor, [], ROOM)).toBe(floor);
    expect(presetClearOfPillars('floor', floor, null, ROOM)).toBe(floor);
    expect(presetClearOfPillars('floor', floor, [pillar({ center_x: 4, center_z: 0 })], ROOM)).toBe(floor);
    const top: CameraPreset = { position: [0, 12, 0.01], target: [0, 0, 0], maxPolar: Math.PI, fov: 50 };
    expect(presetClearOfPillars('top', top, [pillar({ center_x: 0, center_z: 0 })], ROOM)).toBe(top);
  });

  it('moves a camera with a pillar between it and its target to the nearest clear grid point in the room', () => {
    const pillars = [pillar({ center_x: 0, center_z: 0 })];
    expect(cameraBlocked(0, 2.2, 3, floor.target, pillars)).toBe(true);
    const moved = presetClearOfPillars('floor', floor, pillars, ROOM);
    const [x, y, z] = moved.position;
    // Same height, same target and view; only where it stands.
    expect(y).toBe(2.2);
    expect(moved.target).toBe(floor.target);
    expect(moved.fov).toBe(66);
    expect(onGrid(x, 0) && onGrid(z, 3)).toBe(true);
    expect(cameraBlocked(x, y, z, moved.target, pillars)).toBe(false);
    expect(outlineClearance(ROOM, x, z)).toBeGreaterThanOrEqual(CAMERA_WALL_CLEARANCE);
    // The nearest: every grid point nearer than it is blocked.
    const got = Math.hypot(x, z - 3);
    expect(got).toBeGreaterThan(0);
    expect(got).toBeLessThan(1.5);
    for (let i = -8; i <= 8; i += 1) {
      for (let j = -8; j <= 8; j += 1) {
        if (Math.hypot(i, j) * CAMERA_GRID >= got - 1e-9) continue;
        expect(cameraBlocked(i * CAMERA_GRID, 2.2, 3 + j * CAMERA_GRID, floor.target, pillars)).toBe(true);
      }
    }
  });

  it('moves a camera standing inside a pillar out of it', () => {
    const pillars = [pillar({ center_x: 0.1, center_z: 3 })];
    const moved = presetClearOfPillars('floor', floor, pillars, ROOM);
    expect(moved).not.toBe(floor);
    const [x, y, z] = moved.position;
    expect(cameraBlocked(x, y, z, moved.target, pillars)).toBe(false);
  });

  it('sees over a short pillar, and a pillar holding the point it looks at is not in the way', () => {
    expect(presetClearOfPillars('floor', floor, [pillar({ center_x: 0, center_z: 0, height: 1.5 })], ROOM)).toBe(floor);
    expect(presetClearOfPillars('floor', floor, [pillar({ center_x: 0, center_z: -4 })], ROOM)).toBe(floor);
  });

  it('keeps a camera standing outside the walls outside them, 0.6 m clear', () => {
    const pillars = [pillar({ center_x: 0, center_z: 4, radius: 0.4 })];
    const moved = presetClearOfPillars('front', front, pillars, ROOM);
    expect(moved).not.toBe(front);
    const [x, y, z] = moved.position;
    expect(outlineClearance(ROOM, x, z)).toBeLessThanOrEqual(-CAMERA_WALL_CLEARANCE);
    expect(cameraBlocked(x, y, z, moved.target, pillars)).toBe(false);
  });

  it('leaves the preset as it was when nowhere is clear', () => {
    // A room 2 m square with a pillar filling its middle: no grid point 0.6 m from the walls sees past it.
    const small = boxFloor(-1, 1, -1, 1);
    const tight: CameraPreset = { position: [0, 2, 0.4], target: [0, 2, -0.6], maxPolar: 2, fov: 66 };
    const pillars = [pillar({ center_x: 0, center_z: 0, radius: 0.5 })];
    expect(presetClearOfPillars('floor', tight, pillars, small)).toBe(tight);
  });
});
