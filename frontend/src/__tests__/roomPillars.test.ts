/**
 * Pillars of a scanned room (slice 45, backlog #55): what the 3D view and the
 * 2D plan draw of `room_shell.pillars`, the instance matrices, and the Add
 * pillar form.
 */
import { describe, expect, it } from 'vitest';
import * as THREE from 'three';
import type { RoomShell } from '../types';
import { pillarCorners, pillarMatrices, pillarWords, scanPillars } from '../components/rig/previs/pillars';
import { roomPlan } from '../components/rig/roomPlan2d';
import { newPillarDraft, pillarListPath, pillarPath, pillarRowText, readNewPillar } from '../utils/roomPillarEdit';

function shell(pillars: unknown[]): RoomShell {
  return {
    source: 'scan',
    room: { width: 12, depth: 9, height: 5 },
    pillars: pillars as RoomShell['pillars'],
  };
}

const ROUND = { name: 'Pillar 1', shape: 'round', center_x: 2, center_z: 1.5, radius: 0.25, base_height: 0 };
const BOX = { name: 'Pillar 2', shape: 'box', center_x: -2, center_z: 2, width: 0.6, depth: 0.4, heading_deg: 90 };

describe('scanPillars', () => {
  it('reads round and box pillars, from the floor to the ceiling unless they have a height', () => {
    const drawn = scanPillars(shell([ROUND, { ...BOX, base_height: 1, height: 2 }]));
    expect(drawn).toHaveLength(2);
    expect(drawn[0]).toMatchObject({ shape: 'round', x: 2, z: 1.5, radius: 0.25, bottom: 0, top: 5, heading: 0 });
    expect(drawn[1]).toMatchObject({ shape: 'box', halfWidth: 0.3, halfDepth: 0.2, heading: 90, bottom: 1, top: 3 });
  });

  it('leaves out what cannot be drawn and keeps each one its place in the stored list', () => {
    const drawn = scanPillars(shell([
      { shape: 'round', center_x: 0, center_z: 0 }, null, { shape: 'hex', center_x: 0, center_z: 0, radius: 1 }, ROUND,
    ]));
    expect(drawn.map((pillar) => pillar.index)).toEqual([3]);
  });

  it('draws nothing for a shell that is not a scan, or one stored before pillars were read', () => {
    expect(scanPillars({ ...shell([ROUND]), source: 'demo' })).toEqual([]);
    expect(scanPillars({ source: 'scan', room: { width: 1, depth: 1, height: 3 } })).toEqual([]);
    expect(scanPillars(null)).toEqual([]);
  });

  it('a box turned 90 degrees has its width running in depth', () => {
    const [box] = scanPillars(shell([BOX]));
    const zs = pillarCorners(box).map(([, z]) => z);
    const xs = pillarCorners(box).map(([x]) => x);
    expect(Math.max(...zs) - Math.min(...zs)).toBeCloseTo(0.6);
    expect(Math.max(...xs) - Math.min(...xs)).toBeCloseTo(0.4);
  });

  it('says what a pillar is in words', () => {
    const [round] = scanPillars(shell([ROUND]));
    expect(pillarWords(round, 5)).toBe('Pillar 1: round, 0.5 m across, floor to ceiling (5 m)');
  });
});

describe('pillarMatrices', () => {
  it('places a unit cylinder at its base, scaled to its radius and height', () => {
    const [matrix] = pillarMatrices(scanPillars(shell([ROUND])));
    const position = new THREE.Vector3();
    const turn = new THREE.Quaternion();
    const scale = new THREE.Vector3();
    matrix.decompose(position, turn, scale);
    expect(position.toArray()).toEqual([2, 0, 1.5]);
    expect(scale.x).toBeCloseTo(0.25);
    expect(scale.y).toBeCloseTo(5);
  });

  it('turns a box by minus its heading about Y, as a raised area is turned', () => {
    const [matrix] = pillarMatrices(scanPillars(shell([BOX])));
    // A unit step along the box's own width ends up where its corners say the width runs: along +Z.
    const along = new THREE.Vector3(0.5, 0, 0).applyMatrix4(matrix);
    expect(along.x).toBeCloseTo(-2);
    expect(along.z).toBeCloseTo(2.3);
  });
});

describe('the 2D plan', () => {
  it('lists the pillars with a circle or turned corners, and takes them into its bounds', () => {
    const plan = roomPlan({ ...shell([ROUND, BOX]), room: { width: 2, depth: 2, height: 5 } })!;
    expect(plan.pillars.map((pillar) => [pillar.shape, pillar.corners.length])).toEqual([['round', 0], ['box', 4]]);
    expect(plan.pillars[0].tooltip).toContain('round, 0.5 m across');
    expect(plan.bounds.xMax).toBeCloseTo(2.25);
    expect(plan.bounds.zMax).toBeCloseTo(2.3);
  });

  it('a room with no pillars has an empty list', () => {
    expect(roomPlan({ source: 'scan', room: { width: 4, depth: 4, height: 3 } })!.pillars).toEqual([]);
  });
});

describe('the Add pillar form', () => {
  it('sends a round pillar with its radius, and a box with its sides and a heading only when turned', () => {
    expect(readNewPillar({ ...newPillarDraft(), x: '1', z: '-2', name: '  Bar   post ' })).toEqual({
      body: { shape: 'round', center_x: 1, center_z: -2, radius: 0.25, name: 'Bar post' }, problem: null,
    });
    expect(readNewPillar(newPillarDraft('box')).body).toEqual({ shape: 'box', center_x: 0, center_z: 0, width: 0.5, depth: 0.5 });
    expect(readNewPillar({ ...newPillarDraft('box'), heading_deg: '30' }).body?.heading_deg).toBe(30);
  });

  it('names the first thing that cannot be sent', () => {
    expect(readNewPillar({ ...newPillarDraft(), x: 'left' }).problem).toMatch(/^Across/);
    expect(readNewPillar({ ...newPillarDraft(), radius: '2' }).problem).toMatch(/^Radius/);
    expect(readNewPillar({ ...newPillarDraft('box'), depth: '' }).problem).toMatch(/^Thickness must be between/);
    expect(readNewPillar({ ...newPillarDraft('box'), heading_deg: '400' }).problem).toMatch(/^Heading/);
  });

  it('has its paths and row words', () => {
    expect(pillarListPath(7)).toBe('/rigs/7/room-shell/pillars');
    expect(pillarPath(7, 2)).toBe('/rigs/7/room-shell/pillars/2');
    expect(pillarRowText({ shape: 'box', center_x: 0, center_z: 0, width: 0.6, depth: 0.4, added_by_hand: true }, 0))
      .toBe('Pillar 1 · box 0.6 × 0.4 m (added by hand)');
  });
});
