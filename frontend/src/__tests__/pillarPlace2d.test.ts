/**
 * Every way the editor places a fixture keeps it out of a pillar (slice 47,
 * backlog #57): a drag or nudge let go on the 2D plan, Lay on truss, Mirror
 * and Space evenly (their moves), the 3D view's drop or nudge, a palette drop,
 * and what the server says of fixtures a truss carried.
 */
import { describe, expect, it } from 'vitest';
import type { RoomShell } from '../types';
import {
  carriedPillarText, dropClearOfPillars, dropPillarWords, keepMovesClearOfPillars, pillarSlideText,
  placeClearOfPillars, planAllows, standingMoves, typedPlaceClearOfPillars,
} from '../components/rig/pillarPlace2d';
import { PILLAR_CLEARANCE, clearOfPillars, pillarAt, scanPillars } from '../components/rig/previs/pillars';
import { insideWalls, roomPlan } from '../components/rig/roomPlan2d';
import { withMoves } from '../components/rig/rowMove2d';

const shell = (pillars: unknown[], extra: Partial<RoomShell['room']> = {}): RoomShell => ({
  source: 'scan',
  room: { width: 6, depth: 4, height: 5, ...extra },
  pillars: pillars as RoomShell['pillars'],
});
const ROUND = { name: 'Pillar 1', shape: 'round', center_x: 0, center_z: 0, radius: 0.3 };
const REACH = 0.3 + PILLAR_CLEARANCE;

const fixture = (id: number, x: number, z: number, y = 3) => ({ id, position_x: x, position_y: y, position_z: z });

describe('placeClearOfPillars', () => {
  const pillars = scanPillars(shell([ROUND]));

  it('leaves a clear place as it is and names nothing', () => {
    expect(placeClearOfPillars(2, 3, 1, pillars)).toEqual({ x: 2, z: 1, clear: true });
    expect(placeClearOfPillars(0, 3, 0, [])).toEqual({ x: 0, z: 0, clear: true });
  });

  it('slides one inside to the nearest clear place, to the millimetre, and a second time moves nothing', () => {
    const place = placeClearOfPillars(0.1, 3, 0, pillars);
    expect(place.pillar).toBe('Pillar 1');
    expect(place.clear).toBe(true);
    expect(place.x).toBeCloseTo(REACH + 0.002, 3);
    expect(place.z).toBe(0);
    expect(place.x).toBe(Math.round(place.x * 1000) / 1000);
    expect(placeClearOfPillars(place.x, 3, place.z, pillars)).toEqual({ x: place.x, z: place.z, clear: true });
  });

  it('leaves a fixture over a short pillar, or under one that starts above the floor', () => {
    const short = scanPillars(shell([{ ...ROUND, height: 1 }]));
    expect(placeClearOfPillars(0, 3, 0, short).pillar).toBeUndefined();
    expect(placeClearOfPillars(0, 0.5, 0, short).pillar).toBe('Pillar 1');
    const raised = scanPillars(shell([{ ...ROUND, base_height: 2 }]));
    expect(placeClearOfPillars(0, 1, 0, raised).pillar).toBeUndefined();
  });

  it('keeps inside the walls: a pillar against one sends it the other way', () => {
    const room = shell([{ ...ROUND, center_x: 2.75 }]);
    const walls = roomPlan(room)!.walls!;
    const place = placeClearOfPillars(2.9, 3, 0, scanPillars(room), planAllows(walls, 6, 4));
    expect(place.clear).toBe(true);
    expect(insideWalls(walls, place.x, place.z)).toBe(true);
    expect(pillarAt(place.x, place.z, scanPillars(room))).toBeNull();
  });

  it('with nowhere allowed it is left and named', () => {
    expect(placeClearOfPillars(0, 3, 0, pillars, () => false)).toEqual({ x: 0, z: 0, pillar: 'Pillar 1', clear: false });
  });
});

describe('clearOfPillars asks what is allowed', () => {
  it('passes over a place refused for the next nearest', () => {
    const pillars = scanPillars(shell([ROUND]));
    const out = clearOfPillars(0.1, 0, pillars, PILLAR_CLEARANCE, (x) => x < 0)!;
    expect(out.clear).toBe(true);
    expect(out.x).toBeLessThan(0);
    expect(pillarAt(out.x, out.z, pillars)).toBeNull();
  });
});

describe('a drag or nudge let go on the 2D plan', () => {
  const room = shell([ROUND]);
  const pillars = scanPillars(room);
  const allowed = planAllows(roomPlan(room)!.walls, 6, 4);

  it('slides each dropped fixture inside a pillar clear of it, names it, and a second check moves nothing', () => {
    const fixtures = [fixture(1, 0.1, 0), fixture(2, 2, 1)];
    const slide = keepMovesClearOfPillars(standingMoves(fixtures, [1, 2]), fixtures, pillars, allowed);
    expect(slide.slid).toEqual([{ id: 1, pillar: 'Pillar 1' }]);
    expect(pillarSlideText(slide)).toBe('Moved clear of Pillar 1.');
    const next = withMoves(fixtures, slide.moves);
    expect(next.changed).toEqual([1]);
    expect(pillarAt(next.fixtures[0].position_x, next.fixtures[0].position_z, pillars)).toBeNull();

    const again = keepMovesClearOfPillars(standingMoves(next.fixtures, [1, 2]), next.fixtures, pillars, allowed);
    expect(again.slid).toEqual([]);
    expect(pillarSlideText(again)).toBe('');
    expect(withMoves(next.fixtures, again.moves).changed).toEqual([]);
  });

  it('changes nothing in a room with no pillars', () => {
    const fixtures = [fixture(1, 0, 0)];
    const moves = standingMoves(fixtures, [1]);
    const slide = keepMovesClearOfPillars(moves, fixtures, [], allowed);
    expect(slide).toEqual({ moves, slid: [], stuck: [] });
  });
});

describe('Lay on truss, Mirror and Space evenly', () => {
  const room = shell([ROUND, { ...ROUND, name: 'Pillar 2', center_x: 2 }]);
  const pillars = scanPillars(room);
  const allowed = planAllows(roomPlan(room)!.walls, 6, 4);
  const fixtures = [fixture(1, -2, -1), fixture(2, -1, -1), fixture(3, 1, -1)];
  // A row laid through both pillars' middles.
  const asked = [{ id: 1, x: 0, z: 0 }, { id: 2, x: 1, z: 0 }, { id: 3, x: 2, z: 0 }];

  it('ends every move clear, names each pillar once and counts the fixtures', () => {
    const slide = keepMovesClearOfPillars(asked, fixtures, pillars, allowed);
    expect(slide.slid.map((entry) => entry.id)).toEqual([1, 3]);
    expect(pillarSlideText(slide)).toBe('2 fixtures moved clear of Pillar 1 and Pillar 2.');
    slide.moves.forEach((move) => expect(pillarAt(move.x, move.z, pillars)).toBeNull());
  });

  it('laid again from where the first left them, moves nothing and names nothing', () => {
    const first = keepMovesClearOfPillars(asked, fixtures, pillars, allowed);
    const laid = withMoves(fixtures, first.moves).fixtures;
    const second = keepMovesClearOfPillars(asked, laid, pillars, allowed);
    expect(withMoves(laid, second.moves).changed).toEqual([]);
    expect(pillarSlideText(second)).toBe('');
  });

  it('says so when a fixture has nowhere clear to go', () => {
    const slide = keepMovesClearOfPillars([{ id: 1, x: 0, z: 0 }], fixtures, pillars, () => false);
    expect(slide.stuck).toEqual([{ id: 1, pillar: 'Pillar 1' }]);
    expect(pillarSlideText(slide)).toBe('1 fixture is still inside Pillar 1: there is no clear place inside the walls.');
  });
});

describe('the 3D view drop or nudge', () => {
  const rig = { stage_width: 6, stage_depth: 4, stage_height: 5, room_shell: shell([ROUND]) };

  it('lands beside a pillar it was dropped in, and says so', () => {
    const place = dropClearOfPillars(rig, { x: 0.1, y: 3, z: 0 });
    expect(place.pillar).toBe('Pillar 1');
    expect(pillarAt(place.x, place.z, scanPillars(rig.room_shell))).toBeNull();
    expect(dropPillarWords(place)).toBe(' Moved clear of Pillar 1.');
    expect(dropClearOfPillars(rig, { x: place.x, y: 3, z: place.z })).toEqual({ x: place.x, z: place.z, clear: true });
  });

  it('is left alone over a short pillar and in a room with none', () => {
    const short = { ...rig, room_shell: shell([{ ...ROUND, height: 1 }]) };
    expect(dropClearOfPillars(short, { x: 0, y: 3, z: 0 })).toEqual({ x: 0, z: 0, clear: true });
    expect(dropClearOfPillars({ ...rig, room_shell: null }, { x: 0, y: 3, z: 0 })).toEqual({ x: 0, z: 0, clear: true });
    expect(dropPillarWords({ x: 0, z: 0, clear: true })).toBe('');
  });
});

describe('a place typed into the properties panel (slice 48)', () => {
  const rig = { stage_width: 6, stage_depth: 4, room_shell: shell([ROUND]) };

  it('is slid beside a pillar it was typed into, inside the walls, and a second time moves nothing', () => {
    const place = typedPlaceClearOfPillars(rig, fixture(1, 0.1, 0));
    expect(place.pillar).toBe('Pillar 1');
    expect(place.clear).toBe(true);
    expect(place.z).toBe(0);
    expect(pillarAt(place.x, place.z, scanPillars(rig.room_shell))).toBeNull();
    expect(insideWalls(roomPlan(rig.room_shell)!.walls!, place.x, place.z)).toBe(true);
    expect(typedPlaceClearOfPillars(rig, fixture(1, place.x, place.z))).toEqual({ x: place.x, z: place.z, clear: true });
  });

  it('leaves a clear place, a fixture over a short pillar, a room with none and a half-typed number alone', () => {
    expect(typedPlaceClearOfPillars(rig, fixture(1, 2, 1))).toEqual({ x: 2, z: 1, clear: true });
    const short = { ...rig, room_shell: shell([{ ...ROUND, height: 1 }]) };
    expect(typedPlaceClearOfPillars(short, fixture(1, 0, 0))).toEqual({ x: 0, z: 0, clear: true });
    expect(typedPlaceClearOfPillars({ ...rig, room_shell: null }, fixture(1, 0, 0))).toEqual({ x: 0, z: 0, clear: true });
    expect(typedPlaceClearOfPillars(rig, fixture(1, Number.NaN, 0)).pillar).toBeUndefined();
  });
});

describe('what a truss carried', () => {
  it('names the pillars the server slid carried fixtures out of', () => {
    expect(carriedPillarText([{ name: 'Spot 1', clear_of: 'Pillar 1' }, { name: 'Spot 2' }])).toBe(' Moved clear of Pillar 1.');
    expect(carriedPillarText([{ inside_pillar: 'Pillar 2' }]))
      .toBe(' 1 fixture is still inside Pillar 2: there is no clear place inside the walls.');
    expect(carriedPillarText([{ name: 'Spot 1' }])).toBe('');
    expect(carriedPillarText(3)).toBe('');
  });
});
