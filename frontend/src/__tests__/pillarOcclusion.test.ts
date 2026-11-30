/**
 * Beams stop at pillars (slice 46, backlog #56): the ray against an upright
 * cylinder and a turned box, a beam's landing cut short by one, and a place
 * the app chooses for a fixture moved out of one.
 */
import { describe, expect, it } from 'vitest';
import type { RoomShell } from '../types';
import { createPillarHit, firstPillarHit } from '../components/rig/previs/pillarOcclusion';
import { PILLAR_CLEARANCE, clearOfPillars, pillarAt, scanPillars } from '../components/rig/previs/pillars';
import type { DrawnPillar } from '../components/rig/previs/pillars';
import { beamLanding } from '../components/rig/previs/beamThrow';
import type { BeamRoom, BeamSurface } from '../components/rig/previs/beamThrow';
import { paletteClickSpot, roomPlan } from '../components/rig/roomPlan2d';
import { blockedWords } from '../components/rig/previs/PillarBeamsToggle';

function round(x: number, z: number, radius: number, bottom = 0, top = 5, name = 'Pillar 1'): DrawnPillar {
  return { index: 0, name, shape: 'round', x, z, radius, halfWidth: radius, halfDepth: radius, heading: 0, bottom, top };
}

function box(x: number, z: number, width: number, depth: number, heading: number, bottom = 0, top = 5): DrawnPillar {
  const halfWidth = width / 2;
  const halfDepth = depth / 2;
  return {
    index: 0, name: 'Box', shape: 'box', x, z, radius: Math.hypot(halfWidth, halfDepth), halfWidth, halfDepth,
    heading, bottom, top,
  };
}

const ACROSS = { x: 1, y: 0, z: 0 };
const DOWN = { x: 0, y: -1, z: 0 };
const UP = { x: 0, y: 1, z: 0 };

describe('firstPillarHit: a round pillar', () => {
  const pillar = round(2, 0, 0.5);

  it('meets its face, and says which pillar and the face there', () => {
    const hit = createPillarHit();
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [pillar], hit)).toBeCloseTo(1.5);
    expect(hit.pillar).toBe(pillar);
    expect(hit.index).toBe(0);
    expect([hit.nx, hit.ny, hit.nz].map((n) => n + 0)).toEqual([-1, 0, 0]);
  });

  it('misses one beside the beam, and one behind the light', () => {
    const hit = createPillarHit();
    expect(firstPillarHit(0, 1, 0, { x: 0, y: 0, z: 1 }, 20, [pillar], hit)).toBe(20);
    expect(hit.pillar).toBeNull();
    expect(hit.index).toBe(-1);
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [round(-2, 0, 0.5)], hit)).toBe(20);
  });

  it('lets a beam over its top and under its bottom go on', () => {
    expect(firstPillarHit(0, 3, 0, ACROSS, 20, [round(2, 0, 0.5, 0, 2)])).toBe(20);
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [round(2, 0, 0.5, 2, 5)])).toBe(20);
  });

  it('lands a beam from above on its top, and one from below on its underside', () => {
    const hit = createPillarHit();
    expect(firstPillarHit(2, 4, 0, DOWN, 20, [round(2, 0, 0.5, 0, 2)], hit)).toBeCloseTo(2);
    expect([hit.nx, hit.ny, hit.nz]).toEqual([0, 1, 0]);
    expect(firstPillarHit(2, 0.5, 0, UP, 20, [round(2, 0, 0.5, 2, 5)], hit)).toBeCloseTo(1.5);
    expect([hit.nx, hit.ny, hit.nz]).toEqual([0, -1, 0]);
  });

  it('does not stop a beam that starts inside it', () => {
    const hit = createPillarHit();
    expect(firstPillarHit(2, 1, 0, ACROSS, 20, [pillar], hit)).toBe(20);
    expect(hit.pillar).toBeNull();
  });

  it('is not met past the beam\'s own end', () => {
    expect(firstPillarHit(0, 1, 0, ACROSS, 1, [pillar])).toBe(1);
  });

  it('takes the nearest of several, whatever order they are listed in', () => {
    const near = round(2, 0, 0.5, 0, 5, 'Near');
    const far = round(4, 0, 0.5, 0, 5, 'Far');
    const hit = createPillarHit();
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [far, near], hit)).toBeCloseTo(1.5);
    expect(hit.pillar?.name).toBe('Near');
    expect(hit.index).toBe(1);
  });

  it('meets a pillar a leaning beam reaches on its way down', () => {
    const lean = { x: Math.SQRT1_2, y: -Math.SQRT1_2, z: 0 };
    // Down 45 degrees from 4 m up: at the face (x 1.5) it is 2.5 m up, inside the pillar's height.
    expect(firstPillarHit(0, 4, 0, lean, 20, [pillar])).toBeCloseTo(1.5 * Math.SQRT2);
    // A pillar only 2 m tall is passed over: the beam is still 2.5 m up at its face, and
    // reaches its top (2 m up) at x 2, inside it, so it lands on the top.
    expect(firstPillarHit(0, 4, 0, lean, 20, [round(2, 0, 0.5, 0, 2)])).toBeCloseTo(2 * Math.SQRT2);
  });
});

describe('firstPillarHit: a box pillar', () => {
  it('meets one standing square', () => {
    const hit = createPillarHit();
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [box(3, 0, 2, 0.2, 0)], hit)).toBeCloseTo(2);
    expect([hit.nx, hit.ny, hit.nz].map((n) => n + 0)).toEqual([-1, 0, 0]);
  });

  it('meets one turned, as pillarCorners turns it', () => {
    // 2 m wide and 0.2 m deep, turned 90 degrees: its width runs along Z.
    const turned = box(3, 0, 2, 0.2, 90);
    const hit = createPillarHit();
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [turned], hit)).toBeCloseTo(2.9);
    expect(hit.nx).toBeCloseTo(-1);
    expect(hit.nz).toBeCloseTo(0);
    // Half a metre off the middle: inside the turned one's width, outside the square one's depth.
    expect(firstPillarHit(0, 1, 0.5, ACROSS, 20, [turned])).toBeCloseTo(2.9);
    expect(firstPillarHit(0, 1, 0.5, ACROSS, 20, [box(3, 0, 2, 0.2, 0)])).toBe(20);
  });

  it('meets the corner of one turned 45 degrees', () => {
    const hit = createPillarHit();
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [box(3, 0, 1, 1, 45)], hit)).toBeCloseTo(3 - Math.SQRT1_2);
    expect(hit.pillar).not.toBeNull();
  });

  it('respects its bottom and top, and a light inside it', () => {
    expect(firstPillarHit(0, 3, 0, ACROSS, 20, [box(3, 0, 1, 1, 30, 0, 2)])).toBe(20);
    expect(firstPillarHit(0, 1, 0, ACROSS, 20, [box(3, 0, 1, 1, 30, 2, 5)])).toBe(20);
    expect(firstPillarHit(3, 4, 0, DOWN, 20, [box(3, 0, 1, 1, 30, 0, 2)])).toBeCloseTo(2);
    expect(firstPillarHit(3, 1, 0, ACROSS, 20, [box(3, 0, 1, 1, 30)])).toBe(20);
  });
});

describe('beamLanding with pillars', () => {
  const walls = { xMin: -10, xMax: 10, zMin: -10, zMax: 10 };
  const lean = { x: Math.SQRT1_2, y: -Math.SQRT1_2, z: 0 };
  const pillar = round(2, 0, 0.5);

  it('ends a beam on the pillar face it meets before the floor', () => {
    const surface: BeamSurface = { x: 0, y: 0, z: 0, d: 0 };
    const hit = createPillarHit();
    const room: BeamRoom = { ceilingY: 5, walls, pillars: [pillar] };
    expect(beamLanding(0, 4, 0, lean, room, 30, surface, hit)).toBeCloseTo(1.5 * Math.SQRT2);
    expect(hit.pillar).toBe(pillar);
    // The face there, as a plane: x = 1.5, facing back at the light.
    expect(surface.x).toBeCloseTo(-1);
    expect(surface.y + 0).toBeCloseTo(0);
    expect(surface.d).toBeCloseTo(-1.5);
  });

  it('lands on the floor as before with no pillars, or with them not blocking', () => {
    const surface: BeamSurface = { x: 0, y: 0, z: 0, d: 0 };
    const hit = createPillarHit();
    for (const room of [{ ceilingY: 5, walls }, { ceilingY: 5, walls, pillars: null }] as BeamRoom[]) {
      expect(beamLanding(0, 4, 0, lean, room, 30, surface, hit)).toBeCloseTo(4 * Math.SQRT2);
      expect(surface).toEqual({ x: 0, y: 1, z: 0, d: 0 });
      expect(hit.pillar).toBeNull();
    }
  });

  it('is not cut by a pillar past the wall the beam meets first', () => {
    const room: BeamRoom = { ceilingY: 5, walls: { xMin: -1, xMax: 1, zMin: -10, zMax: 10 }, pillars: [pillar] };
    const hit = createPillarHit();
    expect(beamLanding(0, 1, 0, ACROSS, room, 30, undefined, hit)).toBeCloseTo(1);
    expect(hit.pillar).toBeNull();
  });

  it('is never shorter than the shortest throw, so a spot light is never given no limit', () => {
    const room: BeamRoom = { ceilingY: 5, walls, pillars: [round(0.6, 0, 0.5)] };
    expect(beamLanding(0, 1, 0, ACROSS, room, 30)).toBe(0.25);
  });
});

describe('pillarAt and clearOfPillars', () => {
  it('finds what a footprint grown by the clearance holds, and nothing outside it', () => {
    const pillar = round(0, 0, 0.5);
    expect(pillarAt(0.6, 0, [pillar])).toBe(pillar);
    expect(pillarAt(0.5 + PILLAR_CLEARANCE + 0.01, 0, [pillar])).toBeNull();
    expect(clearOfPillars(3, 3, [pillar])).toBeNull();
  });

  it('moves a place out of a round pillar along the way it already lay', () => {
    const out = clearOfPillars(0.1, 0, [round(0, 0, 0.5)])!;
    expect(out.x).toBeCloseTo(0.652);
    expect(out.z + 0).toBeCloseTo(0);
    expect(out.clear).toBe(true);
    expect(out.pillar.name).toBe('Pillar 1');
    // Dead on its middle: towards the audience.
    expect(clearOfPillars(0, 0, [round(0, 0, 0.5)])!.z).toBeCloseTo(0.652);
  });

  it('moves a place out of a box through its nearer side, turned with it', () => {
    const square = clearOfPillars(0.8, 0.1, [box(0, 0, 2, 1, 0)])!;
    expect(square.x).toBeCloseTo(1.152);
    expect(square.z).toBeCloseTo(0.1);
    const turned = clearOfPillars(0.1, 0.8, [box(0, 0, 2, 1, 90)])!;
    expect(turned.x).toBeCloseTo(0.1);
    expect(turned.z).toBeCloseTo(1.152);
  });

  it('finds a clear place between two pillars that push it back and forth', () => {
    const pillars = [round(0, 0, 0.5), round(1.2, 0, 0.5, 0, 5, 'Pillar 2')];
    const out = clearOfPillars(0.4, 0, pillars)!;
    expect(out.clear).toBe(true);
    expect(pillarAt(out.x, out.z, pillars)).toBeNull();
    expect(out.pillar.name).toBe('Pillar 1');
  });
});

describe('paletteClickSpot keeps clear of pillars', () => {
  const shell = (pillars: unknown[]): RoomShell => ({
    source: 'scan',
    room: { width: 6, depth: 4, height: 5 },
    pillars: pillars as RoomShell['pillars'],
  });

  it('moves centre stage out of a pillar standing on it and names the pillar', () => {
    const room = shell([{ name: 'Pillar 1', shape: 'round', center_x: 0, center_z: 0, radius: 0.3 }]);
    const spot = paletteClickSpot(6, 4, roomPlan(room)!.walls, [], 0.6, scanPillars(room));
    expect(spot.clearOf).toBe('Pillar 1');
    expect(spot.x).toBeCloseTo(0);
    expect(spot.z).toBeCloseTo(0.3 + PILLAR_CLEARANCE + 0.002);
  });

  it('says nothing of a pillar that is not in the way', () => {
    const room = shell([{ name: 'Pillar 1', shape: 'round', center_x: 2, center_z: 1, radius: 0.3 }]);
    expect(paletteClickSpot(6, 4, roomPlan(room)!.walls, [], 0.6, scanPillars(room))).toEqual({ x: 0, z: 0 });
  });

  it('never steps clear of a fixture into a pillar', () => {
    const room = shell([{ name: 'Pillar 1', shape: 'box', center_x: 0.6, center_z: 0, width: 0.4, depth: 0.4 }]);
    const spot = paletteClickSpot(6, 4, roomPlan(room)!.walls, [{ x: 0, z: 0 }], 0.6, scanPillars(room));
    expect(pillarAt(spot.x, spot.z, scanPillars(room))).toBeNull();
    expect(Math.hypot(spot.x, spot.z)).toBeGreaterThanOrEqual(0.6);
  });
});

describe('the blocked readout', () => {
  it('counts in words', () => {
    expect(blockedWords(0)).toBe('0 beams blocked by pillars');
    expect(blockedWords(1)).toBe('1 beam blocked by pillars');
    expect(blockedWords(3)).toBe('3 beams blocked by pillars');
  });
});
