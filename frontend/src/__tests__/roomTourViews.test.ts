// Owner demo camera tour, from the room: the inside-room check, the five room
// views of a LIV-shaped room (dome, balcony, booth, LED walls) and the
// fallback to the fixture-based views. Pure maths, no WebGL.
import { describe, expect, it } from 'vitest';
import {
  ABOVE_CROWD, CAMERA_MARGIN, EASE_MS, HOLD_MS, MAX_EASE_MS, MAX_TURN_DEG_S, ROOM_TOUR_ORDER, TOUR_MAX_POLAR, boxRoom,
  clearSight, domeLidAt, easeInOutCubic, easeMsOf, frameOf, inRingPlan, insideRoom, orbit, planTourEntry, pointAlong,
  polarClamp, polarOf, releasePolarClamp, rigTourBounds, pinnedTourIndex, roomTourViews, sampleEntryPath,
  sampleTourPath, stepPolarClamp, tourMaxPolar, tourPose, tourViewId, tourViews, viewFits,
} from '../components/demo/tourViews';
import type { TourDome, TourFixture, TourPose, TourRoom, TourSolid, TourView, Vec3 } from '../components/demo/tourViews';
import { tourPlanFor, tourRoomFromScene, tourViewsFor } from '../components/demo/roomForTour';
import { cameraPreset } from '../components/rig/previs/layout';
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
    trussRows: [
      ...[-7.5, -2.5, 2.5, 7.5].map((z) => ({ z, chordY: 6.7, xMin: -9.5, xMax: 9.5 })),
      // The washes 10 ft over the crowd hang on two short trusses of their own
      // (layout.ts: 3.05 m plus a wash's 0.455 m hang, 0.5 m past the end ones).
      ...[-1.5, 1.5].map((z) => ({ z, chordY: WASH_CHORD, xMin: -4.1, xMax: 4.1 })),
    ],
  };
}

const WASH_CHORD = 3.505;

const NAMES = ['Front of house', 'Movers close', 'Side', 'DJ booth', 'Overhead'];

/** Raw bounds, no margin: in from the walls, over the floor, under the lid. */
function inShell(room: TourRoom, p: Vec3): boolean {
  return room.clearance(p[0], p[2]) >= 0 && p[1] > 0 && p[1] < room.ceilingAt(p[0], p[2]);
}

function byName(views: TourView[]): Record<string, TourView> {
  return Object.fromEntries(views.map((v) => [v.name, v]));
}

/** Points over every truss row's box, a quarter metre apart. */
function trussPoints(scene: SceneRoom): Vec3[] {
  const points: Vec3[] = [];
  for (const row of scene.trussRows) {
    for (let x = row.xMin; x <= row.xMax + 1e-9; x += 0.25) {
      for (const y of [row.chordY, row.chordY + 0.3]) {
        for (const dz of [-0.2, 0.2]) points.push([x, y, row.z + dz]);
      }
    }
  }
  return points;
}

/** Whether a point is on screen in a view. */
function onScreen(view: TourView, p: Vec3): boolean {
  const f = frameOf(view, p);
  return f !== null && Math.abs(f.x) <= 1 && Math.abs(f.y) <= 1;
}

/** The view's poses at both ends of its orbit and in the middle. */
function orbitEnds(view: TourView): TourView[] {
  const half = view.orbit ?? 0.14;
  return [-1, 0, 1].map((share) => ({ ...view, ...orbit(view, half * share) }));
}

// The LIV test room's middle of the movers and its booth front.
const MOVERS_MIDDLE: Vec3 = [0, 6.5, 0];
const BOOTH_FRONT: Vec3 = [0, 1.25, -12.2];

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
    // ...the truss (four chords, two wash rows) and the fixtures are only stood clear of.
    expect(room.solids.filter((s) => s.blocksSight === false)).toHaveLength(6 + livFixtures().length);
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

  it('names the same five views as the fixture tour, Movers close moved round between Overhead and Front of house', () => {
    // Lap check: after Movers close came Side, on the far side of the movers'
    // middle, and the ease passed under its own look point (a whip pan).
    expect([...views.map((view) => view.name)].sort()).toEqual([...NAMES].sort());
    expect(views.map((view) => view.name)).toEqual(ROOM_TOUR_ORDER);
    expect(ROOM_TOUR_ORDER).toEqual(['Front of house', 'Side', 'DJ booth', 'Overhead', 'Movers close']);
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
      // Only Movers close looks up (the tour lifts the controls' clamp for it).
      if (view.name === 'Movers close') expect(view.aimUp).toBe(true);
      else expect(view.position[1]).toBeGreaterThanOrEqual(view.target[1]);
    }
  });

  it('stays inside the walls, over the floor and under the lid all the way round, eases included', () => {
    for (let t = 0; t < HOLD_MS * views.length; t += 50) {
      expect(inShell(room, tourPose(views, t).position)).toBe(true);
    }
    expect(EASE_MS).toBeLessThan(HOLD_MS);
  });

  // --- Still review, Nov 28 2026: one test per thing the stills showed wrong.

  it('keeps every camera off the balcony\'s plan, over it or under it, all through its orbit', () => {
    // Front of house stood under the balcony (its soffit across the frame) and
    // the side view over it (its deck filling the bottom left).
    for (const view of views) {
      const half = view.orbit ?? 0.14;
      for (let i = 0; i <= 20; i += 1) {
        const [x, , z] = orbit(view, half * (-1 + i / 10)).position;
        expect(room.rings.some((ring) => inRingPlan(ring, x, z, CAMERA_MARGIN))).toBe(false);
      }
    }
  });

  it('never has a truss across the lens: none on screen nearer than 2.5 m', () => {
    // Movers close stood level with the truss, the nearest row filling the
    // top third. Overhead is checked by its own angle below: it looks down
    // past the truss, which runs just under it.
    const truss = trussPoints(scene);
    for (const view of views.filter((each) => each.name !== 'Overhead')) {
      for (const pose of orbitEnds(view)) {
        for (const p of truss) {
          if (onScreen(pose, p)) expect(frameOf(pose, p)!.distance).toBeGreaterThan(2.5);
        }
      }
    }
  });

  it('puts front of house over the open floor, the booth in the middle and the rig over it', () => {
    const foh = v['Front of house'];
    // In from the balcony's inner edge (10 m) and downstage of the movers (7.5 m)...
    expect(foh.position[2]).toBeGreaterThan(7.5);
    expect(foh.position[2]).toBeLessThan(10 - CAMERA_MARGIN);
    expect(Math.abs(foh.position[0])).toBeLessThan(1);
    expect(foh.position[1]).toBeGreaterThanOrEqual(ABOVE_CROWD);
    // ...looking back at the booth: its front sits in the middle of the frame...
    expect(Math.abs(foh.target[2] - -12.2)).toBeLessThan(1);
    const booth = frameOf(foh, BOOTH_FRONT)!;
    expect(Math.abs(booth.x)).toBeLessThan(0.1);
    expect(Math.abs(booth.y)).toBeLessThan(0.35);
    // ...no further off than about 21 m (it was 24.7 m from the far wall)...
    expect(booth.distance).toBeGreaterThan(12);
    expect(booth.distance).toBeLessThan(22.5);
    // ...and the middle of the movers in the top half of the frame.
    const rows = frameOf(foh, MOVERS_MIDDLE)!;
    expect(rows.y).toBeGreaterThan(0);
    expect(rows.y).toBeLessThan(0.9);
    // The fixture tour's front of house is well outside this room.
    const outside = byName(fromFixtures)['Front of house'];
    expect(room.clearance(outside.position[0], outside.position[2])).toBeLessThan(0);
  });

  // --- On-screen check, Nov 28 2026 (demo track playing).

  it('keeps front of house high enough that the nearest heads are inside the frame', () => {
    // The wash truss 3.5 m over the middle of the floor lies across the DJ's
    // head from here (the DJ shows between two wash heads). That is accepted:
    // lowered to 3.75 m to clear it, the two big row C heads at the top of
    // the frame went to y 0.97, on the top edge.
    const foh = v['Front of house'];
    for (const x of [-1.8, 1.8]) {
      const head = frameOf(foh, [x, 6.5, 2.5])!;
      expect(head.y).toBeGreaterThan(0.5);
      expect(head.y).toBeLessThan(0.92);
    }
    // And the wash truss, now in the test room, is not across the lens: it
    // is 7.5 m off or more, just under the middle of the frame.
    for (const z of [-1.5, 1.5]) {
      const chord = frameOf(foh, [0, WASH_CHORD, z])!;
      expect(chord.distance).toBeGreaterThan(2.5);
      expect(Math.abs(chord.y)).toBeLessThan(0.35);
    }
  });

  it('stands movers close 4 to 7 m from the movers\' middle, under the truss, looking up at them', () => {
    // On-screen check: 11.4 m off and not allowed to look up, the heads were
    // a thin band at the top of the frame.
    const m = v['Movers close'];
    expect(m.aimUp).toBe(true);
    // A metre under the middle of the heads (lap check: aimed at the heads, the
    // frame's middle was the empty dome between rows B and C).
    m.target.forEach((value, i) => expect(value).toBeCloseTo(MOVERS_MIDDLE[i] - (i === 1 ? 1 : 0)));
    // Clear under the truss (chord at 6.7) and over the crowd.
    expect(m.position[1]).toBeLessThanOrEqual(6.7 - 2);
    expect(m.position[1]).toBeGreaterThanOrEqual(ABOVE_CROWD);
    expect(m.position[1]).toBeLessThan(m.target[1]);
    // Over the open floor, short of the balcony's inner edge (10 m).
    expect(Math.hypot(m.position[0], m.position[2])).toBeLessThan(10 - CAMERA_MARGIN - 1);
    for (const pose of orbitEnds(m)) {
      expect(insideRoom(room, pose.position)).toBe(true);
      expect(pose.position[1]).toBeLessThanOrEqual(6.7 - 2);
      expect(clearSight(room, pose.position, MOVERS_MIDDLE)).toBe(true);
      const middle = frameOf(pose, MOVERS_MIDDLE)!;
      expect(middle.distance).toBeGreaterThan(4);
      expect(middle.distance).toBeLessThan(7);
      // The movers' middle straight ahead, in the top half, not on the top edge.
      expect(Math.abs(middle.x)).toBeLessThan(0.1);
      expect(middle.y).toBeGreaterThan(0.25);
      expect(middle.y).toBeLessThan(0.55);
    }
  });

  it('shows the beams under the movers in the movers close frame, not just the heads', () => {
    // Movers close still, Nov 28 2026 (camera tilted up 22 degrees at the
    // heads): the heads point down, their beams went off the bottom of the
    // frame and its middle was dark dome. A point 3 m under a head is in the
    // beam whatever the look, near enough; at least six must be on screen.
    const m = v['Movers close'];
    const heads: Vec3[] = fixtures
      .filter((f) => f.fixture?.fixture_type === 'moving_head')
      .map((f): Vec3 => [f.position_x, f.position_y, f.position_z]);
    const beamsSeen = (pose: TourView) => heads.filter((p) => onScreen(pose, [p[0], p[1] - 3, p[2]])).length;
    for (const pose of orbitEnds(m)) {
      expect(beamsSeen(pose)).toBeGreaterThanOrEqual(6);
      // The heads over them still in frame, the nearest up in the top half.
      const seen = heads.filter((p) => onScreen(pose, p)).map((p) => frameOf(pose, p)!.y);
      expect(seen.length).toBeGreaterThanOrEqual(6);
      expect(Math.max(...seen)).toBeGreaterThan(0.5);
    }
    // Aimed at the heads, as in the still, no beam was on screen.
    const atHeads: TourView = { ...m, target: [...MOVERS_MIDDLE] };
    expect(beamsSeen(atHeads)).toBeLessThan(6);
  });

  it('fills the movers close frame with heads, not a thin band at the top', () => {
    const m = v['Movers close'];
    const heads: Vec3[] = fixtures
      .filter((f) => f.fixture?.fixture_type === 'moving_head')
      .map((f): Vec3 => [f.position_x, f.position_y, f.position_z]);
    expect(heads).toHaveLength(22);
    for (const pose of orbitEnds(m)) {
      const seen = heads.filter((p) => onScreen(pose, p)).map((p) => frameOf(pose, p)!.y);
      // The two middle rows from just left of the middle to their far end, at least.
      expect(seen.length).toBeGreaterThanOrEqual(6);
      // Spread up and down the frame round its middle, not bunched at the top.
      expect(Math.max(...seen) - Math.min(...seen)).toBeGreaterThan(0.5);
      const meanY = seen.reduce((sum, y) => sum + y, 0) / seen.length;
      expect(Math.abs(meanY)).toBeLessThan(0.5);
    }
  });

  it('frames the side view from floor to truss across the middle of the rig', () => {
    const s = v.Side;
    // Towards the wall to the booth's right, short of the balcony's inner edge.
    expect(s.position[0]).toBeGreaterThan(7);
    expect(s.position[0]).toBeLessThan(10 - CAMERA_MARGIN);
    expect(s.position[1]).toBeLessThanOrEqual(6.7 - 2);
    // At half the trim, not at the floor, which left the rig off the top.
    expect(s.target[1]).toBeCloseTo(6.5 / 2);
    for (const pose of orbitEnds(s)) {
      for (const p of [MOVERS_MIDDLE, [0, 0, 0] as Vec3]) {
        const f = frameOf(pose, p)!;
        expect(Math.abs(f.x)).toBeLessThan(0.3);
        expect(Math.abs(f.y)).toBeLessThan(0.9);
      }
    }
  });

  it('puts the DJ booth view by the booth, over head height, looking out at the room and the rig', () => {
    const dj = v['DJ booth'];
    expect(Math.hypot(dj.position[0], dj.position[2] - -12.2)).toBeLessThan(2.5);
    expect(dj.position[1]).toBeGreaterThan(0.3 + 1.9);
    expect(dj.target[2]).toBeGreaterThan(dj.position[2] + 5);
    expect(dj.orbit).toBeLessThan(0.14);
    // Nearly level, so the middle of the movers is on screen, not cut off at the
    // top edge as it was looking down at the crowd.
    for (const pose of orbitEnds(dj)) {
      const middle = frameOf(pose, MOVERS_MIDDLE)!;
      expect(Math.abs(middle.x)).toBeLessThan(0.2);
      expect(middle.y).toBeGreaterThan(0);
      expect(middle.y).toBeLessThan(0.85);
    }
  });

  it('puts overhead just under the lid, well off to one side, looking down at about 50 degrees', () => {
    const o = v.Overhead;
    const under = room.ceilingAt(o.position[0], o.position[2]) - o.position[1];
    expect(under).toBeGreaterThan(CAMERA_MARGIN);
    expect(under).toBeLessThan(1.5);
    expect(o.target[1]).toBe(0);
    // Straight over (73 degrees down), it saw a strip of floor between two trusses.
    const out = Math.hypot(o.position[0] - o.target[0], o.position[2] - o.target[2]);
    const down = (Math.atan2(o.position[1] - o.target[1], out) * 180) / Math.PI;
    expect(down).toBeGreaterThan(40);
    expect(down).toBeLessThan(60);
    // The floor 6 m past the middle and 6 m to either side is on screen.
    const [cx, , cz] = o.target;
    const ax = (o.target[0] - o.position[0]) / out;
    const az = (o.target[2] - o.position[2]) / out;
    for (const pose of orbitEnds(o)) {
      expect(onScreen(pose, [cx + ax * 6, 0, cz + az * 6])).toBe(true);
      expect(onScreen(pose, [cx - az * 6, 0, cz + ax * 6])).toBe(true);
      expect(onScreen(pose, [cx + az * 6, 0, cz - ax * 6])).toBe(true);
    }
  });
});

describe('frameOf', () => {
  const view: TourView = { name: 'test', position: [0, 2, 10], target: [0, 2, 0] };
  it('puts the target in the middle, right to the right and up to the top', () => {
    const middle = frameOf(view, [0, 2, 0])!;
    expect(middle.x).toBeCloseTo(0);
    expect(middle.y).toBeCloseTo(0);
    expect(middle.distance).toBeCloseTo(10);
    expect(frameOf(view, [1, 2, 0])!.x).toBeGreaterThan(0);
    expect(frameOf(view, [0, 3, 0])!.y).toBeGreaterThan(0);
  });
  it('puts the frame\'s edges at half the 50 degree height and the 16:9 width', () => {
    const tan = Math.tan((25 * Math.PI) / 180);
    expect(frameOf(view, [0, 2 + 10 * tan, 0])!.y).toBeCloseTo(1);
    expect(frameOf(view, [10 * tan * (16 / 9), 2, 0])!.x).toBeCloseTo(1);
  });
  it('gives null for a point behind the camera', () => {
    expect(frameOf(view, [0, 2, 12])).toBeNull();
  });
  it('frames a camera looking up: the target in the middle, higher up the frame above it', () => {
    const up: TourView = { name: 'up', position: [0, 0, 10], target: [0, 5, 0] };
    const middle = frameOf(up, [0, 5, 0])!;
    expect(middle.x).toBeCloseTo(0);
    expect(middle.y).toBeCloseTo(0);
    expect(frameOf(up, [0, 6, 0])!.y).toBeGreaterThan(0);
    expect(frameOf(up, [0, 4, 0])!.y).toBeLessThan(0);
    expect(frameOf(up, [1, 5, 0])!.x).toBeGreaterThan(0);
  });
});

describe('the orbit controls\' polar clamp during the tour', () => {
  const LEVEL = Math.PI / 2;
  const fixtures = livFixtures();
  const livViews = tourViewsFor(livScene(), fixtures);
  const { rig, movers } = rigTourBounds(fixtures);
  const fromFixtures = tourViews(rig, movers);

  it('measures the polar angle as the controls do: down, level, up', () => {
    expect(polarOf({ position: [0, 10, 0.001], target: [0, 0, 0] })).toBeCloseTo(0, 3);
    expect(polarOf({ position: [0, 2, 10], target: [0, 2, 0] })).toBeCloseTo(LEVEL);
    // Movers close looks about 11 degrees up.
    expect(polarOf(byName(livViews)['Movers close'])).toBeGreaterThan(LEVEL + 0.15);
  });

  it('is lifted only while the tour drives a set of views that looks up', () => {
    expect(tourMaxPolar(livViews, LEVEL, true)).toBe(TOUR_MAX_POLAR);
    expect(tourMaxPolar(livViews, LEVEL, false)).toBe(LEVEL);
    // The fixture tour never looks up: the clamp is left alone even while it drives.
    expect(tourMaxPolar(fromFixtures, LEVEL, true)).toBe(LEVEL);
  });

  it('is lifted while driving, put back while the user has the camera, and restored when the tour lets go', () => {
    const clamp = polarClamp();
    let controls = LEVEL;
    // The tour drives: lifted, and lifting again changes nothing.
    controls = stepPolarClamp(clamp, controls, livViews, true);
    expect(controls).toBe(TOUR_MAX_POLAR);
    controls = stepPolarClamp(clamp, controls, livViews, true);
    expect(controls).toBe(TOUR_MAX_POLAR);
    // The user drags, or the tour waits to resume: the scene's own clamp.
    controls = stepPolarClamp(clamp, controls, livViews, false);
    expect(controls).toBe(LEVEL);
    // The tour resumes, then is switched off: put back.
    controls = stepPolarClamp(clamp, controls, livViews, true);
    expect(controls).toBe(TOUR_MAX_POLAR);
    expect(releasePolarClamp(clamp, controls)).toBe(LEVEL);
    // Released twice, or never lifted: nothing to undo.
    expect(releasePolarClamp(clamp, LEVEL)).toBeNull();
    expect(releasePolarClamp(polarClamp(), LEVEL)).toBeNull();
  });

  it('follows a new camera preset, and leaves alone a clamp something else has set', () => {
    const clamp = polarClamp();
    stepPolarClamp(clamp, LEVEL, livViews, true);
    // The scene sets its own value (a new preset) while the tour has it lifted.
    const preset = Math.PI / 2.05;
    expect(stepPolarClamp(clamp, preset, livViews, false)).toBe(preset);
    stepPolarClamp(clamp, preset, livViews, true);
    expect(releasePolarClamp(clamp, TOUR_MAX_POLAR)).toBe(preset);
    // Set by something else since the tour last touched it: not undone.
    stepPolarClamp(clamp, LEVEL, livViews, true);
    expect(releasePolarClamp(clamp, 1.2)).toBeNull();
  });
});

// --- Lap check, Nov 28 2026: one unpinned lap, every ease sampled ----------

/** How far a point is from a box (the test's own sum, not the tour's). */
function boxGap(box: TourSolid, p: Vec3): number {
  const gaps = [0, 1, 2].map((i) => Math.max(box.min[i] - p[i], 0, p[i] - box.max[i]));
  return Math.hypot(gaps[0], gaps[1], gaps[2]);
}

function lookDirection(pose: TourPose): Vec3 {
  const d: Vec3 = [0, 1, 2].map((i) => pose.target[i] - pose.position[i]) as Vec3;
  const length = Math.hypot(d[0], d[1], d[2]);
  return [d[0] / length, d[1] / length, d[2] / length];
}

function degreesBetween(a: Vec3, b: Vec3): number {
  const dot = a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  return (Math.acos(Math.min(1, Math.max(-1, dot))) * 180) / Math.PI;
}

/** The fastest the look turns along a path of poses evenly spaced across an ease of `ms`, in degrees a second. */
function fastestTurn(path: TourPose[], ms: number): number {
  const seconds = ms / (path.length - 1) / 1000;
  let fastest = 0;
  for (let s = 1; s < path.length; s += 1) {
    fastest = Math.max(fastest, degreesBetween(lookDirection(path[s - 1]), lookDirection(path[s])) / seconds);
  }
  return fastest;
}

describe('one unpinned lap of the LIV room tour', () => {
  const LEVEL = Math.PI / 2;
  const SAMPLES = 120;
  const fixtures = livFixtures();
  const scene = livScene();
  const room = tourRoomFromScene(scene, fixtures);
  const views = tourViewsFor(scene, fixtures);
  const v = byName(views);
  const n = ROOM_TOUR_ORDER.length;
  const truss = room.solids.filter((solid) => solid.truss);
  const half = (view: TourView) => view.orbit ?? 0.14;
  /** The end of view i's orbit, where the ease out of it starts. */
  const holdEnd = (i: number) => orbit(views[i], half(views[i])).position;
  /** The start of view i's orbit, where the ease into it heads. */
  const holdStart = (i: number) => orbit(views[i], -half(views[i])).position;
  /** Where the ease into view i ends: its orbit runs on through the ease. */
  const easeEnd = (i: number) => orbit(views[i], -half(views[i]) + (2 * half(views[i]) * easeMsOf(views[i])) / HOLD_MS).position;
  const nearestTruss = (p: Vec3) => Math.min(...truss.map((box) => boxGap(box, p)));

  it('has the six truss rows the scene builds: four for the movers, two for the washes', () => {
    expect(truss).toHaveLength(6);
  });

  for (let i = 0; i < n; i += 1) {
    const from = ROOM_TOUR_ORDER[(i + n - 1) % n];
    const to = ROOM_TOUR_ORDER[i];
    it(`${from} to ${to}: in the room, off the balcony's plan, a metre or more from every truss`, () => {
      const path = sampleTourPath(views, i, SAMPLES);
      expect(path).toHaveLength(SAMPLES + 1);
      // From the end of the view before's orbit into this one's, as the tour runs it.
      path[0].position.forEach((value, k) => expect(value).toBeCloseTo(holdEnd((i + n - 1) % n)[k], 6));
      path[SAMPLES].position.forEach((value, k) => expect(value).toBeCloseTo(easeEnd(i)[k], 6));
      for (const { position } of path) {
        // Clear of walls, floor, lid, booth, risers, fixtures and truss by the camera margin...
        expect(insideRoom(room, position)).toBe(true);
        // ...never over or under the balcony...
        const [x, , z] = position;
        expect(room.rings.some((ring) => inRingPlan(ring, x, z, CAMERA_MARGIN))).toBe(false);
        // ...and a metre from every truss.
        expect(nearestTruss(position)).toBeGreaterThanOrEqual(1);
      }
    });
  }

  it('goes straight where it can, and round the truss into Overhead and Front of house', () => {
    expect(v.Side.via).toBeUndefined();
    expect(v['DJ booth'].via).toBeUndefined();
    expect(v['Movers close'].via).toBeUndefined();
    // The straight ways it replaces: DJ booth to Overhead crossed row B just
    // over its chord; Movers close to Front of house passed under 0.9 m over
    // the wash truss.
    const straightNearest = (i: number) => {
      let nearest = Infinity;
      for (let s = 0; s <= 200; s += 1) {
        nearest = Math.min(nearest, nearestTruss(pointAlong([holdEnd((i + n - 1) % n), holdStart(i)], s / 200)));
      }
      return nearest;
    };
    const overhead = ROOM_TOUR_ORDER.indexOf('Overhead');
    const foh = ROOM_TOUR_ORDER.indexOf('Front of house');
    expect(straightNearest(overhead)).toBeLessThan(0.5);
    expect(straightNearest(foh)).toBeLessThan(1);
    // Into Overhead: across the floor at the DJ camera's height, then straight
    // up through the gap between rows B and C to the camera over the truss.
    expect(v.Overhead.via).toHaveLength(1);
    const corner = v.Overhead.via![0];
    expect(corner[0]).toBeCloseTo(holdStart(overhead)[0]);
    expect(corner[2]).toBeCloseTo(holdStart(overhead)[2]);
    expect(corner[1]).toBeCloseTo(v['DJ booth'].position[1]);
    // Into Front of house: up half way, to a metre under the trim (5.5 m),
    // over the wash truss (3.8 m) and under the movers' (6.7 m).
    expect(v['Front of house'].via).toHaveLength(1);
    expect(v['Front of house'].via![0][1]).toBeCloseTo(5.5);
  });

  it('turns the view like a pan, never a whip: 90 degrees a second at the fastest, the ease lengthened where needed', () => {
    for (let i = 0; i < n; i += 1) {
      const ease = easeMsOf(views[i]);
      expect(ease).toBeGreaterThanOrEqual(EASE_MS);
      expect(ease).toBeLessThanOrEqual(MAX_EASE_MS);
      expect(fastestTurn(sampleTourPath(views, i, SAMPLES), ease)).toBeLessThanOrEqual(MAX_TURN_DEG_S);
    }
    // At the old 3.5 s, DJ booth to Overhead's corner turned the view at
    // about 150 degrees a second; its ease is lengthened.
    const overhead = ROOM_TOUR_ORDER.indexOf('Overhead');
    expect(v.Overhead.ease).toBeGreaterThan(EASE_MS);
    const quick = views.map((view, i) => (i === overhead ? { ...view, ease: undefined } : view));
    expect(fastestTurn(sampleTourPath(quick, overhead, SAMPLES), EASE_MS)).toBeGreaterThan(MAX_TURN_DEG_S);
    // In the old order Movers close went on to Side, on the far side of the
    // movers' middle: the camera passed under its own look point and the view
    // swung half a turn in about a third of a second.
    const movers = ROOM_TOUR_ORDER.indexOf('Movers close');
    const side = ROOM_TOUR_ORDER.indexOf('Side');
    const before = orbit(views[movers], half(views[movers]));
    const here = orbit(views[side], -half(views[side]));
    const old: TourPose[] = Array.from({ length: SAMPLES + 1 }, (_, s) => {
      const k = easeInOutCubic(s / SAMPLES);
      return { position: pointAlong([before.position, here.position], k), target: pointAlong([before.target, here.target], k) };
    });
    expect(fastestTurn(old, EASE_MS)).toBeGreaterThan(400);
  });

  it('looks up only on the way into Movers close, its hold and the way out, under the lifted clamp', () => {
    const movers = ROOM_TOUR_ORDER.indexOf('Movers close');
    const lifted = tourMaxPolar(views, LEVEL, true);
    expect(lifted).toBe(TOUR_MAX_POLAR);
    for (let i = 0; i < n; i += 1) {
      const path = sampleTourPath(views, i, SAMPLES);
      for (const pose of path) expect(polarOf(pose)).toBeLessThan(lifted);
      const looksUp = path.some((pose) => polarOf(pose) > LEVEL);
      const nextToMovers = i === movers || i === (movers + 1) % n;
      if (!nextToMovers) expect(looksUp).toBe(false);
    }
    // The ease into Movers close ends looking up, the ease out starts so.
    expect(polarOf(sampleTourPath(views, movers, SAMPLES)[SAMPLES])).toBeGreaterThan(LEVEL);
    expect(polarOf(sampleTourPath(views, (movers + 1) % n, SAMPLES)[0])).toBeGreaterThan(LEVEL);
    // A lap as CameraTour runs it: lifted every frame the tour drives; put
    // back the moment the user grabs the camera on Movers close, kept down
    // while the tour waits, lifted when it resumes, put back when it stops.
    const clamp = polarClamp();
    let controls = LEVEL;
    for (let t = 0; t < HOLD_MS * n; t += 500) {
      controls = stepPolarClamp(clamp, controls, views, true);
      expect(controls).toBe(lifted);
      if (tourPose(views, t).index === movers) break;
    }
    controls = releasePolarClamp(clamp, controls) ?? controls; // the grab
    expect(controls).toBe(LEVEL);
    controls = stepPolarClamp(clamp, controls, views, false); // waiting to resume
    expect(controls).toBe(LEVEL);
    controls = stepPolarClamp(clamp, controls, views, true); // resumed
    expect(controls).toBe(lifted);
    expect(releasePolarClamp(clamp, controls)).toBe(LEVEL); // tour switched off
  });
});

// --- The way in from the live camera: tour start and resume ---------------

describe('the LIV room tour\'s way in from the live camera', () => {
  const SAMPLES = 120;
  const fixtures = livFixtures();
  const scene = livScene();
  const plan = tourPlanFor(scene, fixtures);
  const { views, cruise } = plan;
  const room = plan.room!;
  const n = views.length;
  const truss = room.solids.filter((solid) => solid.truss);
  const nearestTruss = (p: Vec3) => Math.min(...truss.map((box) => boxGap(box, p)));
  /** Every point in the room, off the balcony's plan and a metre from every truss. */
  const clearOfAll = (p: Vec3) => insideRoom(room, p)
    && !room.rings.some((ring) => inRingPlan(ring, p[0], p[2], CAMERA_MARGIN))
    && nearestTruss(p) >= 1;
  const expectClear = (path: TourPose[], label: string) => {
    expect(path).toHaveLength(SAMPLES + 1);
    path.forEach(({ position }, s) => {
      expect({ label, s, position, clear: clearOfAll(position) }).toEqual({ label, s, position, clear: true });
    });
  };

  // The visualizer's default camera, as the demo opens: outside the house wall.
  const preset = cameraPreset('iso', scene.layout, scene.outline);
  const DEFAULT: TourPose = { position: preset.position, target: preset.target };

  // Where a user might leave the camera after a drag or zoom, looking at the floor under the rig.
  const LEFT: Array<{ name: string; position: Vec3 }> = [
    { name: 'outside the house wall', position: [2, 5, 16] },
    { name: 'on the balcony', position: [11.5, 4.6, 3] },
    { name: 'touching a mover truss', position: [3, 6.6, -2.5] },
    { name: 'just over a wash truss', position: [0, 4, 1.5] },
    { name: 'between the rows under the dome', position: [-1, 6, 0] },
    { name: 'down in the crowd', position: [-4, 1.7, 5] },
    { name: 'behind the booth, by the LED wall', position: [3, 3.5, -13.2] },
  ];
  const LOOK: Vec3 = [0, 2, 0];

  it('starts outside the room, so the first move starts at the nearest clear point', () => {
    expect(clearOfAll(DEFAULT.position)).toBe(false);
    const entry = planTourEntry(room, cruise, views, 0, DEFAULT);
    expect(clearOfAll(entry.from.position)).toBe(true);
    // Looking the same way as the camera it replaces.
    lookDirection(entry.from).forEach((value, k) => expect(value).toBeCloseTo(lookDirection(DEFAULT)[k], 6));
  });

  it(`first move, default camera into ${ROOM_TOUR_ORDER[0]}: in the room, off the balcony, a metre from every truss`, () => {
    const entry = planTourEntry(room, cruise, views, 0, DEFAULT);
    expectClear(sampleEntryPath(views, 0, entry, SAMPLES), 'default');
  });

  for (const left of LEFT) {
    it(`resume from ${left.name}, into every view: in the room, off the balcony, a metre from every truss`, () => {
      for (let i = 0; i < n; i += 1) {
        const entry = planTourEntry(room, cruise, views, i, { position: left.position, target: LOOK });
        expectClear(sampleEntryPath(views, i, entry, SAMPLES), `${left.name} -> ${views[i].name}`);
      }
    });
  }

  it('lifts or pulls a camera left where the way may not go, and leaves one in the clear where it is', () => {
    const gap = (a: Vec3, b: Vec3) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
    /** Clear of all, and not behind a balcony (cut off from the floor). */
    const reachable = (p: Vec3) => clearOfAll(p)
      && !room.rings.some((ring) => inRingPlan({ ...ring, outer: Infinity }, p[0], p[2], CAMERA_MARGIN));
    // 400 ways out round a sphere, evenly spread (a Fibonacci lattice).
    const ways: Vec3[] = Array.from({ length: 400 }, (_, j) => {
      const y = 1 - (2 * (j + 0.5)) / 400;
      const r = Math.sqrt(1 - y * y);
      const a = j * Math.PI * (3 - Math.sqrt(5));
      return [r * Math.cos(a), y, r * Math.sin(a)];
    });
    /** How far the nearest reachable point is, searched out by brute force in 5 cm shells. */
    const nearestGap = (p: Vec3) => {
      for (let r = 0.05; r < 12; r += 0.05) {
        if (ways.some((d) => reachable([p[0] + d[0] * r, p[1] + d[1] * r, p[2] + d[2] * r]))) return r;
      }
      return Infinity;
    };
    for (const name of ['outside the house wall', 'on the balcony', 'touching a mover truss', 'just over a wash truss']) {
      const left = LEFT.find((l) => l.name === name)!;
      expect(clearOfAll(left.position)).toBe(false);
      const nearest = nearestGap(left.position);
      for (let i = 0; i < n; i += 1) {
        const entry = planTourEntry(room, cruise, views, i, { position: left.position, target: LOOK });
        expect(entry.from.position).not.toEqual(left.position);
        expect(reachable(entry.from.position)).toBe(true);
        // Its own way in from there (not the lap's, from the view before).
        expect({ name, i, swing: entry.swing }).toEqual({ name, i, swing: true });
        // Moved to the nearest clear point, whichever view it goes to: within
        // the search's 10 cm step and 5 cm slack of the nearest there is.
        const moved = gap(entry.from.position, left.position);
        expect({ name, i, moved: moved <= nearest + 0.2 }).toEqual({ name, i, moved: true });
      }
    }
    // From z = 16 the house wall is 6.7 m off; from the balcony, its inner edge about 2.4 m.
    const outside = planTourEntry(room, cruise, views, 0, { position: LEFT[0].position, target: LOOK });
    expect(gap(outside.from.position, LEFT[0].position)).toBeCloseTo(6.7, 1);
    // Not left behind the balcony, where the way out would cross it.
    for (const ring of room.rings) {
      expect(inRingPlan({ ...ring, outer: Infinity }, outside.from.position[0], outside.from.position[2], 0)).toBe(false);
    }
    const crowd = LEFT.find((l) => l.name === 'down in the crowd')!;
    expect(clearOfAll(crowd.position)).toBe(true);
    expect(planTourEntry(room, cruise, views, 0, { position: crowd.position, target: LOOK }).from.position).toEqual(crowd.position);
  });

  it('never turns the view faster than 90 degrees a second, on the lap, the first move or a resume', () => {
    for (let i = 0; i < n; i += 1) {
      expect(fastestTurn(sampleTourPath(views, i, SAMPLES), easeMsOf(views[i]))).toBeLessThanOrEqual(MAX_TURN_DEG_S);
    }
    const starts = [DEFAULT, ...LEFT.map((l) => ({ position: l.position, target: LOOK }))];
    for (const from of starts) {
      for (let i = 0; i < n; i += 1) {
        const entry = planTourEntry(room, cruise, views, i, from);
        expect(entry.ease).toBeGreaterThanOrEqual(EASE_MS);
        expect(entry.ease).toBeLessThanOrEqual(MAX_EASE_MS);
        const turn = fastestTurn(sampleEntryPath(views, i, entry, SAMPLES), entry.ease);
        expect({ from: from.position, i, turn: turn <= MAX_TURN_DEG_S }).toEqual({ from: from.position, i, turn: true });
      }
    }
  });

  it('ends where the lap would have the view after the ease, and holds on from there', () => {
    const entry = planTourEntry(room, cruise, views, 2, DEFAULT);
    const end = tourPose(views, entry.ease, 2, entry);
    const held = tourPose(views, entry.ease + 1, 2, entry);
    expect(end.index).toBe(2);
    end.position.forEach((value, k) => expect(value).toBeCloseTo(held.position[k], 2));
    end.target.forEach((value, k) => expect(value).toBeCloseTo(held.target[k], 2));
    // And it starts looking where the camera it replaces looked.
    const first = tourPose(views, 0, 2, entry);
    first.target.forEach((value, k) => expect(value).toBeCloseTo(entry.from.target[k], 6));
  });
});

describe('the fixture tour\'s way in (no room)', () => {
  const { rig, movers } = rigTourBounds([]);
  const views = tourViews(rig, movers);
  it('goes straight in over the usual ease, exactly as before', () => {
    const from: TourPose = { position: [0, 20, 40], target: [0, 0, 0] };
    const entry = planTourEntry(null, 4, views, 1, from);
    expect(entry).toEqual({ from, via: [], ease: EASE_MS });
    for (const t of [0, 500, 1750, 3000, EASE_MS, 6000]) {
      expect(tourPose(views, t, 1, entry)).toEqual(tourPose(views, t, 1, from));
    }
    expect(tourPlanFor(null, [])).toEqual({ views, room: null, cruise: 4 });
  });
});

describe('pointAlong, the tour\'s path between views', () => {
  it('is a plain lerp for two points, as the tour always eased', () => {
    expect(pointAlong([[0, 0, 0], [10, 2, -4]], 0.25)).toEqual([2.5, 0.5, -1]);
  });
  it('goes along the legs by length', () => {
    const path: Vec3[] = [[0, 0, 0], [0, 3, 0], [4, 3, 0]];
    expect(pointAlong(path, 0)).toEqual([0, 0, 0]);
    pointAlong(path, 3 / 7).forEach((value, i) => expect(value).toBeCloseTo([0, 3, 0][i]));
    pointAlong(path, 5 / 7).forEach((value, i) => expect(value).toBeCloseTo([2, 3, 0][i]));
    pointAlong(path, 1).forEach((value, i) => expect(value).toBeCloseTo([4, 3, 0][i]));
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
    expect(views.map((view) => view.name)).toEqual(ROOM_TOUR_ORDER);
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
    const views = roomTourViews(room, rig, movers, fromFixtures);
    // In the room tour's order, each exactly the fixture view, no way round
    // planned. In that order an ease may be lengthened for the pan cap.
    expect(views.map((view) => view.name)).toEqual(ROOM_TOUR_ORDER);
    const unhurried = views.map(({ ease, ...view }) => {
      if (ease !== undefined) expect(ease).toBeGreaterThan(EASE_MS);
      return view;
    });
    expect(byName(unhurried)).toEqual(byName(fromFixtures));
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
