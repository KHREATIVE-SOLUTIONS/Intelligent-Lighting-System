// Owner demo camera tour, from the room: the inside-room check, the five room
// views of a LIV-shaped room (dome, balcony, booth, LED walls) and the
// fallback to the fixture-based views. Pure maths, no WebGL.
import { describe, expect, it } from 'vitest';
import {
  ABOVE_CROWD, CAMERA_MARGIN, EASE_MS, HOLD_MS, boxRoom, domeLidAt, insideRoom, orbit, rigTourBounds,
  pinnedTourIndex, roomTourViews, tourPose, tourViewId, tourViews, viewFits,
} from '../components/demo/tourViews';
import type { TourDome, TourFixture, TourRoom, TourView, Vec3 } from '../components/demo/tourViews';
import { tourRoomFromScene, tourViewsFor } from '../components/demo/roomForTour';
import type { SceneRoom } from '../components/demo/roomForTour';

// --- A LIV-shaped room (backend venue_presets.py _liv_room_shell) ----------

const DOME: TourDome = { radius: 13.4, center_x: 0, center_z: 0, rim_height: 7.2, apex_height: 9.1 };

function livFixtures(): TourFixture[] {
  const out: TourFixture[] = [];
  const add = (x: number, y: number, z: number, type: string) =>
    out.push({ position_x: x, position_y: y, position_z: z, fixture: { fixture_type: type } });
  for (const [z, count, half] of [[-7.5, 5, 6], [-2.5, 6, 9], [2.5, 6, 9], [7.5, 5, 6]]) {
    for (let i = 0; i < count; i += 1) add(-half + (2 * half * i) / (count - 1), 6.5, z, 'moving_head');
  }
  for (let i = 0; i < 4; i += 1) add(-7.5 + 5 * i, 4, 11, 'spot');
  for (const z of [-1.5, 1.5]) for (let i = 0; i < 4; i += 1) add(-3.6 + 2.4 * i, 3.05, z, 'wash');
  for (let i = 0; i < 16; i += 1) {
    const a = ((11.25 + i * 22.5) * Math.PI) / 180;
    add(3.5 * Math.sin(a), 8.6, -3.5 * Math.cos(a), 'bar');
    add(8.5 * Math.sin(a), 7.8, -8.5 * Math.cos(a), 'bar');
  }
  for (const x of [-2.7, -0.9, 0.9, 2.7]) add(x, 1, -12.1, 'bar');
  for (const x of [-13.3, 13.3]) for (const z of [-4, 4]) add(x, 3, z, 'bar');
  return out;
}

function livScene(): SceneRoom {
  return {
    layout: {
      width: 27, depth: 27, height: 6.5,
      wallX: 13.5, backZ: -13.5, houseZ: 13.5, ceilingY: 7.2,
      booth: { width: 6.5, fasciaZ: -12.2, riserHeight: 0.3, deskTopY: 1.25, deskDepth: 0.55, djZ: -12.85 },
      speakers: { x: 4.5, z: -12.5, width: 0.95, depth: 0.8, present: true },
      danceFloor: { xMin: -7.5, xMax: 7.5, zMin: -7.5, zMax: 7.5 },
      floorCamera: { x: 0, y: 1.7, z: 4, clearRadius: 1 },
    },
    outline: null,
    shell: {
      dome: DOME,
      balcony: {
        center_x: 0, center_z: 0, inner_radius: 10, outer_radius: 13.4,
        soffit_height: 4, deck_height: 4.4, start_deg: 90, end_deg: 270,
      },
      dj_booth: { center_x: 0, center_z: -12.85, width: 6.5, depth: 1.3, height: 1.25 },
      rear_stage: { center_x: 0, center_z: 12.5, width: 7, depth: 1.8, height: 0.6 },
      led_walls: [
        { center_x: 0, center_z: -13.4, width: 6, depth: 0.1, height: 2.4, base_height: 3.2 },
        { center_x: -5, center_z: -13.4, width: 2, depth: 0.1, height: 2.4, base_height: 3.2 },
        { center_x: 5, center_z: -13.4, width: 2, depth: 0.1, height: 2.4, base_height: 3.2 },
      ],
    },
    scanned: false,
    scanBooth: null,
    trussRows: [-7.5, -2.5, 2.5, 7.5].map((z) => ({ z, chordY: 6.7, xMin: -9.5, xMax: 9.5 })),
  };
}

const NAMES = ['Front of house', 'Movers close', 'Side', 'DJ booth', 'Overhead'];

/** Raw bounds, no margin: in from the walls, over the floor, under the lid. */
function inShell(room: TourRoom, p: Vec3): boolean {
  return room.clearance(p[0], p[2]) >= 0 && p[1] > 0 && p[1] < room.ceilingAt(p[0], p[2]);
}

function byName(views: TourView[]): Record<string, TourView> {
  return Object.fromEntries(views.map((v) => [v.name, v]));
}

// ---------------------------------------------------------------------------

describe('the room the tour moves in', () => {
  it('has a dome lid at the apex in the middle and the rim at its edge and beyond', () => {
    expect(domeLidAt(DOME, 0)).toBeCloseTo(9.1);
    expect(domeLidAt(DOME, 13.4)).toBeCloseTo(7.2);
    expect(domeLidAt(DOME, 20)).toBeCloseTo(7.2);
    expect(domeLidAt(DOME, 6)).toBeLessThan(9.1);
    expect(domeLidAt(DOME, 6)).toBeGreaterThan(7.2);
  });

  it('is read from the scene: walls, dome, booth, balcony and solids', () => {
    const room = tourRoomFromScene(livScene(), livFixtures());
    expect(room.clearance(0, 0)).toBeCloseTo(13.5);
    expect(room.clearance(14, 0)).toBeLessThan(0);
    expect(room.ceilingAt(0, 0)).toBeCloseTo(9.1);
    expect(room.ceilingAt(13.45, 13.45)).toBeCloseTo(7.2);
    expect(room.booth).toMatchObject({ x: 0, z: -12.2, faceX: 0, faceZ: 1, deskTopY: 1.25, baseY: 0.3 });
    expect(room.rings).toHaveLength(1);
    // Booth, DJ, two speaker stacks, shell booth, rear stage, three LED walls block the view...
    expect(room.solids.filter((s) => s.blocksSight !== false)).toHaveLength(9);
    // ...the truss and the fixtures are only stood clear of.
    expect(room.solids.filter((s) => s.blocksSight === false)).toHaveLength(4 + livFixtures().length);
  });

  it('keeps a camera out of the walls, the floor, the lid, the booth and the balcony', () => {
    const room = tourRoomFromScene(livScene(), livFixtures());
    expect(insideRoom(room, [0, 3, 0])).toBe(true);
    expect(insideRoom(room, [0, 3, 14])).toBe(false); // behind the rear wall
    expect(insideRoom(room, [14, 3, 0])).toBe(false); // behind a side wall
    expect(insideRoom(room, [0, -0.1, 0])).toBe(false); // under the floor
    expect(insideRoom(room, [0, 0.2, 0])).toBe(false); // on the floor, inside the margin
    expect(insideRoom(room, [0, 9, 0])).toBe(false); // in the dome
    expect(insideRoom(room, [0, 7.5, 12.9])).toBe(false); // over the rim, near the wall
    expect(insideRoom(room, [0, 0.8, -12.8])).toBe(false); // in the booth
    // The balcony runs round the rear half (90..270 degrees clockwise from upstage)...
    expect(insideRoom(room, [0, 4.7, 11.5])).toBe(false);
    // ...and not the booth side: the same radius and height upstage is open.
    expect(insideRoom(room, [0, 4.7, -11.5])).toBe(true);
    expect(insideRoom(room, [Number.NaN, 3, 0])).toBe(false);
    expect(CAMERA_MARGIN).toBeGreaterThan(0);
  });
});

describe('room tour views of the LIV-shaped room', () => {
  const fixtures = livFixtures();
  const scene = livScene();
  const room = tourRoomFromScene(scene, fixtures);
  const views = tourViewsFor(scene, fixtures);
  const v = byName(views);
  const { rig, movers } = rigTourBounds(fixtures);
  const fromFixtures = tourViews(rig, movers);

  it('names the same five views in the same order as the fixture tour', () => {
    expect(views.map((view) => view.name)).toEqual(NAMES);
  });

  it('fits every view: camera inside the room all through its orbit', () => {
    for (const view of views) {
      const minY = view.name === 'DJ booth' ? 0.3 + 1.9 : ABOVE_CROWD;
      expect(viewFits(room, view, minY)).toBe(true);
      const half = view.orbit ?? 0.14;
      for (let i = 0; i <= 20; i += 1) {
        const p = orbit(view, half * (-1 + i / 10)).position;
        expect(inShell(room, p)).toBe(true);
      }
      expect(view.position[1]).toBeGreaterThanOrEqual(view.target[1]);
    }
  });

  it('stays inside the walls, over the floor and under the lid all the way round, eases included', () => {
    for (let t = 0; t < HOLD_MS * views.length; t += 50) {
      expect(inShell(room, tourPose(views, t).position)).toBe(true);
    }
    expect(EASE_MS).toBeLessThan(HOLD_MS);
  });

  it('puts front of house at the far side looking back at the booth', () => {
    const foh = v['Front of house'];
    expect(foh.position[2]).toBeGreaterThan(10);
    expect(Math.abs(foh.position[0])).toBeLessThan(1);
    expect(Math.abs(foh.target[2] - -12.2)).toBeLessThan(1);
    // The fixture tour's front of house is well outside this room.
    const outside = byName(fromFixtures)['Front of house'];
    expect(room.clearance(outside.position[0], outside.position[2])).toBeLessThan(0);
  });

  it('frames the movers from just downstage, looking at their middle', () => {
    const m = v['Movers close'];
    expect(m.target[0]).toBeCloseTo(0);
    expect(m.target[1]).toBeCloseTo(6.5 - 0.8);
    expect(m.target[2]).toBeCloseTo(0);
    expect(m.position[1]).toBeGreaterThan(6.5);
  });

  it('puts the side view just in from the wall to the booth\'s right', () => {
    const s = v.Side;
    expect(s.position[0]).toBeGreaterThan(10);
    expect(s.position[0]).toBeLessThan(13.5 - CAMERA_MARGIN);
    expect(s.target[1]).toBeCloseTo(1);
  });

  it('puts the DJ booth view by the booth, over head height, looking out at the room', () => {
    const dj = v['DJ booth'];
    expect(Math.hypot(dj.position[0], dj.position[2] - -12.2)).toBeLessThan(2.5);
    expect(dj.position[1]).toBeGreaterThan(0.3 + 1.9);
    expect(dj.target[2]).toBeGreaterThan(dj.position[2] + 5);
    expect(dj.orbit).toBeLessThan(0.14);
  });

  it('puts overhead just under the lid, off the pole, looking at the floor', () => {
    const o = v.Overhead;
    const under = room.ceilingAt(o.position[0], o.position[2]) - o.position[1];
    expect(under).toBeGreaterThan(CAMERA_MARGIN);
    expect(under).toBeLessThan(1.5);
    expect(o.target[1]).toBe(0);
    expect(Math.hypot(o.position[0] - o.target[0], o.position[2] - o.target[2])).toBeGreaterThan(0.5);
  });
});

describe('room tour fallback', () => {
  const fixtures: TourFixture[] = [
    { position_x: -3, position_y: 4, position_z: -2, fixture: { fixture_type: 'par' } },
    { position_x: 3, position_y: 4, position_z: -2, fixture: { fixture_type: 'par' } },
    { position_x: -1, position_y: 4.5, position_z: -1, fixture: { fixture_type: 'moving_head' } },
    { position_x: 1, position_y: 4.5, position_z: -1, fixture: { fixture_type: 'moving_head' } },
  ];
  const { rig, movers } = rigTourBounds(fixtures);
  const fromFixtures = tourViews(rig, movers);

  it('gives exactly the fixture views when the scene draws no room shell', () => {
    expect(tourViewsFor(null, fixtures)).toEqual(fromFixtures);
    expect(tourViewsFor(null, [])).toEqual(tourViews(rigTourBounds([]).rig, rigTourBounds([]).movers));
  });

  it('makes up a booth upstage of the rig for a room with none, and still fits every view', () => {
    const room = boxRoom({ xMin: -6, xMax: 6, zMin: -5, zMax: 7, ceiling: 6 });
    const views = roomTourViews(room, rig, movers, fromFixtures);
    expect(views.map((view) => view.name)).toEqual(NAMES);
    for (const view of views) {
      expect(viewFits(room, view, view.name === 'DJ booth' ? 1.9 : ABOVE_CROWD)).toBe(true);
    }
    // The booth view stands upstage of the rig and looks downstage.
    const dj = byName(views)['DJ booth'];
    expect(dj.position[2]).toBeLessThan(rig.min[2]);
    expect(dj.target[2]).toBeGreaterThan(dj.position[2]);
  });

  it('keeps the fixture views as they are where no view fits the room at all', () => {
    // A cupboard the rig does not even stand in.
    const room = boxRoom({ xMin: -1, xMax: 1, zMin: 3, zMax: 4, ceiling: 2 });
    expect(roomTourViews(room, rig, movers, fromFixtures)).toEqual(fromFixtures);
  });
});

describe('?tourView pin (screen check)', () => {
  const views = tourViews(rigTourBounds([]).rig, rigTourBounds([]).movers);
  it('names every view by a URL id', () => {
    expect(views.map((v) => tourViewId(v.name))).toEqual(
      ['front-of-house', 'movers-close', 'side', 'dj-booth', 'overhead'],
    );
  });
  it('pins to the view named, and to none for a missing or unknown id', () => {
    expect(pinnedTourIndex(views, '?tourView=dj-booth')).toBe(3);
    expect(pinnedTourIndex(views, '?tourView=balcony')).toBe(-1);
    expect(pinnedTourIndex(views, '')).toBe(-1);
  });
});
