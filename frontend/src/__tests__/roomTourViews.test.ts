// Owner demo camera tour, from the room: the inside-room check, the five room
// views of a LIV-shaped room (dome, balcony, booth, LED walls) and the
// fallback to the fixture-based views. Pure maths, no WebGL.
import { describe, expect, it } from 'vitest';
import {
  ABOVE_CROWD, CAMERA_MARGIN, EASE_MS, HOLD_MS, TOUR_MAX_POLAR, boxRoom, clearSight, domeLidAt, frameOf, inRingPlan,
  insideRoom, orbit, polarClamp, polarOf, releasePolarClamp, rigTourBounds, pinnedTourIndex, roomTourViews,
  stepPolarClamp, tourMaxPolar, tourPose, tourViewId, tourViews, viewFits,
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
    m.target.forEach((value, i) => expect(value).toBeCloseTo(MOVERS_MIDDLE[i]));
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
      // The movers' middle in the middle of the frame, not on the top edge.
      expect(Math.abs(middle.x)).toBeLessThan(0.1);
      expect(Math.abs(middle.y)).toBeLessThan(0.1);
    }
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
    expect(polarOf(byName(livViews)['Movers close'])).toBeGreaterThan(LEVEL + 0.2);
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
