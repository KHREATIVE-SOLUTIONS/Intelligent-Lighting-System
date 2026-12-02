// A wide wash past a thin column (slice 49, backlog #58, docs/ROOM_SCAN.md):
// where a beam is wider than the column its middle meets, rays round its edge
// are asked; if at least half get past, the beam goes on whole to the room. A
// beam no wider than the column there is cut exactly as before.
import { describe, expect, it } from 'vitest';
import { beamLanding } from '../components/rig/previs/beamThrow';
import type { BeamRoom } from '../components/rig/previs/beamThrow';
import { createPillarHit } from '../components/rig/previs/pillarOcclusion';
import { drawnPillar } from '../components/rig/previs/pillars';
import type { RoomShellPillar } from '../types';

const column = (x: number, radius: number, more: Partial<RoomShellPillar> = {}) =>
  drawnPillar({ name: 'Pillar 1', shape: 'round', center_x: x, center_z: 0, radius, ...more } as RoomShellPillar, 0, 5)!;

const room = (pillars: ReturnType<typeof column>[]): BeamRoom => ({
  ceilingY: 5, walls: { xMin: -6, xMax: 6, zMin: -5, zMax: 5 }, pillars,
});

// A light at 2 m pointing level across the room, at the wall 6 m away.
const ACROSS = { x: 1, y: 0, z: 0 };
const degrees = (value: number) => (value * Math.PI) / 180;

function land(pillars: ReturnType<typeof column>[], halfAngle?: number) {
  const hit = createPillarHit();
  const reach = beamLanding(0, 2, 0, ACROSS, room(pillars), 30, undefined, hit, halfAngle);
  return { reach, pillar: hit.pillar?.name ?? null };
}

describe('a wash past a column', () => {
  it('asks the middle alone, as before, when given no width', () => {
    expect(land([column(3, 0.1)])).toEqual({ reach: expect.closeTo(2.9, 9), pillar: 'Pillar 1' });
    expect(land([])).toEqual({ reach: expect.closeTo(6, 9), pillar: null });
  });

  it('cuts a beam no wider than the column where it meets it exactly as before', () => {
    // 1 degree: 5 cm wide at 2.9 m, a column 10 cm in radius.
    expect(land([column(3, 0.1)], degrees(1))).toEqual(land([column(3, 0.1)]));
    // 25 degrees onto a column 1.2 m in radius: 0.84 m wide where it meets it.
    expect(land([column(3, 1.2)], degrees(25))).toEqual(land([column(3, 1.2)]));
  });

  it('lets a wide wash past a thin column to the wall, with no pillar said to stop it', () => {
    expect(land([column(3, 0.1)], degrees(25))).toEqual({ reach: expect.closeTo(6, 9), pillar: null });
  });

  it('still cuts a wide wash whose edges meet pillars too', () => {
    // Three columns side by side across the beam's path: the middle and both edges are stopped.
    const wall = [column(3, 0.1), { ...column(3, 0.9), index: 1, name: 'Pillar 2', z: 1.4 },
      { ...column(3, 0.9), index: 2, name: 'Pillar 3', z: -1.4 }];
    const cut = land(wall, degrees(25));
    expect(cut.pillar).not.toBeNull();
    expect(cut.reach).toBeLessThan(6);
  });

  it('a wash over a short column it does not meet is not changed', () => {
    expect(land([column(3, 0.1, { height: 1 })], degrees(25))).toEqual(land([]));
  });
});
