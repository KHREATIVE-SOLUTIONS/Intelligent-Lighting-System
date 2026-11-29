/**
 * Owner demo camera tour: the pure part.
 *
 * A handful of views of the rig (front of house, overhead, side, close on the
 * movers, the DJ booth), each held about 12 s with a slow orbit, eased into
 * from wherever the camera was. No three.js here: plain tuples, so the
 * sequence and the easing are tested without a WebGL context. CameraTour.tsx
 * applies the poses to the scene's camera and controls each frame.
 *
 * World axes match the previs (layout.ts boxCameraPreset): y up, the audience
 * at +z, the DJ booth upstage at -z. Every view stands above its target, so
 * the orbit controls' maxPolarAngle never clamps it, except a view marked
 * `aimUp` (the room's Movers close, under the truss looking up at the heads).
 * For that one CameraTour relaxes the clamp while the tour drives the camera
 * (stepPolarClamp below) and puts it back when the user takes over.
 */

export type Vec3 = [number, number, number];

export interface TourPose {
  position: Vec3;
  target: Vec3;
}

export interface TourView extends TourPose {
  name: string;
  /** Half the orbit swept during the hold, in radians; ORBIT_HALF_ANGLE when absent. */
  orbit?: number;
  /**
   * The camera stands below its target, looking up. The visualizer's orbit
   * controls stop the camera at level (maxPolarAngle 90 degrees), so the tour
   * relaxes that clamp while it runs; see stepPolarClamp.
   */
  aimUp?: boolean;
  /**
   * Points the camera passes through on its way in from the view before it
   * in the tour, straight between them (a room's tour only: planned round the
   * truss by planVia). The ease in from wherever the camera was when the tour
   * (re)started is planned when it starts (planTourEntry).
   */
  via?: Vec3[];
  /**
   * How long the ease in from the view before lasts, in ms, when it is longer
   * than EASE_MS: lengthened so the view never turns faster than
   * MAX_TURN_DEG_S (a room's tour only; see planMove).
   */
  ease?: number;
}

/**
 * The ease into the first view when the tour (re)starts, from the live
 * camera: where it starts (the camera, moved into the clear if it was not),
 * the points it passes through and how long it lasts. planTourEntry.
 */
export interface TourEntry {
  from: TourPose;
  via: Vec3[];
  ease: number;
  /** The look turns (swungTarget) rather than the look point sliding across. */
  swing?: boolean;
}

export interface Bounds {
  min: Vec3;
  max: Vec3;
}

/** Fixture rows as the rig API returns them; only position and type are read. */
export interface TourFixture {
  position_x: number;
  position_y: number;
  position_z: number;
  fixture?: { fixture_type?: string } | null;
}

export const HOLD_MS = 12_000;
export const EASE_MS = 3_500;
/** The longest a lengthened ease may last: a quarter of the hold is still held still. */
export const MAX_EASE_MS = 9_000;
/** The fastest a room tour's view turns on its way between views, in degrees a second. */
export const MAX_TURN_DEG_S = 90;
/** Half the orbit swept during one hold, in radians (about 8 degrees). */
export const ORBIT_HALF_ANGLE = 0.14;
/** How long the tour waits after the user lets go of the camera. */
export const RESUME_AFTER_MS = 10_000;

const DEFAULT_BOUNDS: Bounds = { min: [-4, 2, -3], max: [4, 5, -1] };

/** Box around the fixtures; a stand-in rig-sized box when there are none. */
export function boundsOf(fixtures: TourFixture[]): Bounds {
  const usable = fixtures.filter((f) =>
    Number.isFinite(f.position_x) && Number.isFinite(f.position_y) && Number.isFinite(f.position_z));
  if (usable.length === 0) return { min: [...DEFAULT_BOUNDS.min], max: [...DEFAULT_BOUNDS.max] };
  const min: Vec3 = [Infinity, Infinity, Infinity];
  const max: Vec3 = [-Infinity, -Infinity, -Infinity];
  for (const f of usable) {
    const p: Vec3 = [f.position_x, f.position_y, f.position_z];
    for (let i = 0; i < 3; i += 1) {
      min[i] = Math.min(min[i], p[i]);
      max[i] = Math.max(max[i], p[i]);
    }
  }
  return { min, max };
}

/** The rig's bounds and its movers' (the whole rig's when it has none). */
export function rigTourBounds(fixtures: TourFixture[]): { rig: Bounds; movers: Bounds } {
  const rig = boundsOf(fixtures);
  const movers = fixtures.filter((f) => f.fixture?.fixture_type === 'moving_head');
  return { rig, movers: movers.length > 0 ? boundsOf(movers) : rig };
}

function centre(b: Bounds): Vec3 {
  return [(b.min[0] + b.max[0]) / 2, (b.min[1] + b.max[1]) / 2, (b.min[2] + b.max[2]) / 2];
}

/**
 * The tour's views, in order. Neighbours are never opposite each other, so
 * easing between two of them never flies the camera through the rig.
 */
export function tourViews(rig: Bounds, movers: Bounds = rig): TourView[] {
  const c = centre(rig);
  const width = Math.max(rig.max[0] - rig.min[0], 4);
  const depth = Math.max(rig.max[2] - rig.min[2], 2);
  const top = Math.max(rig.max[1], 2);
  const span = Math.max(width, depth * 1.5);
  // Look a little below the trusses: at the light they throw, not the bars.
  const look: Vec3 = [c[0], Math.max(top * 0.5, 1), c[2]];
  const m = centre(movers);
  const moverSpan = Math.max(movers.max[0] - movers.min[0], 2);

  return [
    { name: 'Front of house', position: [c[0], top * 0.7 + 0.8, c[2] + span * 1.25], target: look },
    { name: 'Movers close', position: [m[0] - moverSpan * 0.35, m[1] + 0.4, m[2] + moverSpan * 0.9 + 1.5], target: [m[0], m[1] - 0.6, m[2]] },
    { name: 'Side', position: [c[0] + span * 1.1, top * 0.8 + 1, c[2] + span * 0.35], target: look },
    { name: 'DJ booth', position: [c[0] - span * 0.15, top * 0.55 + 0.6, rig.min[2] - 1.5], target: [c[0], top * 0.45, c[2] + span * 0.8] },
    // Off the pole to one side (facing +x), between the booth (facing the
    // crowd) and front of house (facing the stage), so neither hop flips it.
    { name: 'Overhead', position: [c[0] - span * 0.25, top + span * 0.9, c[2]], target: [c[0], 0, c[2]] },
  ];
}

/** A view's name as a URL id: "Front of house" is "front-of-house". */
export function tourViewId(name: string): string {
  return name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '');
}

/**
 * The view a `?tourView=<id>` query pins the tour to (dev builds only, for a
 * screen check), or -1 for none or an id no view has.
 */
export function pinnedTourIndex(views: TourView[], search: string): number {
  const id = new URLSearchParams(search).get('tourView');
  return id ? views.findIndex((v) => tourViewId(v.name) === id) : -1;
}

/** Smooth start and stop. */
export function easeInOutCubic(t: number): number {
  const x = Math.min(Math.max(t, 0), 1);
  return x < 0.5 ? 4 * x * x * x : 1 - (-2 * x + 2) ** 3 / 2;
}

function lerp3(a: Vec3, b: Vec3, t: number): Vec3 {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
}

/**
 * The point `k` (0..1) of the way along a path of straight legs, by length.
 * Two points are a plain lerp, exactly as the tour always eased.
 */
export function pointAlong(points: Vec3[], k: number): Vec3 {
  if (points.length <= 2) return lerp3(points[0], points[points.length - 1], k);
  const lengths = points.slice(1).map((p, i) => Math.hypot(
    p[0] - points[i][0], p[1] - points[i][1], p[2] - points[i][2],
  ));
  const total = lengths.reduce((sum, length) => sum + length, 0);
  if (!(total > 0)) return [...points[0]];
  let left = Math.min(Math.max(k, 0), 1) * total;
  for (let i = 0; i < lengths.length; i += 1) {
    if (left <= lengths[i] || i === lengths.length - 1) {
      return lerp3(points[i], points[i + 1], lengths[i] > 0 ? Math.min(left / lengths[i], 1) : 1);
    }
    left -= lengths[i];
  }
  return [...points[points.length - 1]];
}

/** The view turned by `angle` about the vertical through its target. */
export function orbit(view: TourPose, angle: number): TourPose {
  const dx = view.position[0] - view.target[0];
  const dz = view.position[2] - view.target[2];
  const cos = Math.cos(angle);
  const sin = Math.sin(angle);
  return {
    position: [view.target[0] + dx * cos + dz * sin, view.position[1], view.target[2] - dx * sin + dz * cos],
    target: [...view.target],
  };
}

// ---------------------------------------------------------------------------
// The orbit controls' polar clamp. The visualizer's controls stop the camera
// at level (maxPolarAngle, 90 degrees in the demo's 'iso' preset), so a camera
// below what it looks at is pulled up to level by the controls' update. While
// the tour drives the camera, and a view needs to look up, the clamp is lifted;
// it goes back to the scene's own value the moment the user takes the camera,
// the tour waits or stops. CameraTour calls these every frame.
// ---------------------------------------------------------------------------

/** The clamp while the tour drives a view that looks up: none (the top preset's value). */
export const TOUR_MAX_POLAR = Math.PI;

/** A pose's polar angle as the orbit controls measure it: 0 straight down on the target, PI/2 level, more looking up. */
export function polarOf(pose: TourPose): number {
  const dx = pose.position[0] - pose.target[0];
  const dy = pose.position[1] - pose.target[1];
  const dz = pose.position[2] - pose.target[2];
  return Math.atan2(Math.hypot(dx, dz), dy);
}

/**
 * The maxPolarAngle the tour wants: the scene's own (`normal`) unless the tour
 * is driving and one of its views looks up past it. Lifted for the whole tour,
 * not per view, as the eases into and out of such a view pass under it too.
 */
export function tourMaxPolar(views: TourPose[], normal: number, driving: boolean): number {
  if (!driving) return normal;
  return views.some((view) => polarOf(view) > normal + 1e-6) ? Math.max(normal, TOUR_MAX_POLAR) : normal;
}

/** What the tour remembers of the clamp: the scene's own value, and the value it last put on the controls. */
export interface PolarClamp {
  normal: number | null;
  applied: number | null;
}

export function polarClamp(): PolarClamp {
  return { normal: null, applied: null };
}

/**
 * One frame: the maxPolarAngle to put on the controls, given what they hold
 * now (`current`). The scene's own value is read the first time, and again
 * whenever something other than the tour has set it (a new camera preset).
 */
export function stepPolarClamp(clamp: PolarClamp, current: number, views: TourPose[], driving: boolean): number {
  if (clamp.normal === null || current !== clamp.applied) clamp.normal = current;
  const value = tourMaxPolar(views, clamp.normal, driving);
  clamp.applied = value;
  return value;
}

/**
 * The tour lets go (the user grabs the camera, the tour is switched off): the
 * scene's own value to put back, or null when there is nothing to undo (the
 * tour never set it, or something else has set it since).
 */
export function releasePolarClamp(clamp: PolarClamp, current: number): number | null {
  const { normal, applied } = clamp;
  clamp.normal = null;
  clamp.applied = null;
  if (normal === null || current !== applied || current === normal) return null;
  return normal;
}

function orbitAngle(view: TourView, holdElapsed: number): number {
  const half = view.orbit ?? ORBIT_HALF_ANGLE;
  return -half + (2 * half * holdElapsed) / HOLD_MS;
}

/** How long the ease into a view from the one before lasts. */
export function easeMsOf(view: TourView): number {
  return view.ease ?? EASE_MS;
}

/**
 * The look point `k` of the way from `a`'s to `b`'s for a camera at
 * `position`, swinging the way it looks (a slerp of the look direction, and
 * a lerp of how far off the look point is) rather than sliding the point:
 * the view then turns by the angle between the two looks over the ease,
 * however the camera goes, never whipping round as it passes near the point.
 */
function swungTarget(a: TourPose, b: TourPose, position: Vec3, k: number): Vec3 {
  const look = (p: TourPose) => {
    const v: Vec3 = [p.target[0] - p.position[0], p.target[1] - p.position[1], p.target[2] - p.position[2]];
    const length = Math.hypot(v[0], v[1], v[2]);
    return { dir: length > 0 ? v.map((x) => x / length) as Vec3 : [0, 0, -1] as Vec3, length };
  };
  const u = look(a);
  const w = look(b);
  const dot = Math.min(1, Math.max(-1, u.dir[0] * w.dir[0] + u.dir[1] * w.dir[1] + u.dir[2] * w.dir[2]));
  const angle = Math.acos(dot);
  let dir: Vec3;
  if (Math.sin(angle) < 1e-6) {
    // Parallel (no swing), or exactly opposite: swing round level.
    if (dot > 0) dir = lerp3(u.dir, w.dir, k);
    else {
      const turn = Math.PI * k;
      dir = [u.dir[0] * Math.cos(turn) - u.dir[2] * Math.sin(turn), u.dir[1] * Math.cos(turn), u.dir[0] * Math.sin(turn) + u.dir[2] * Math.cos(turn)];
    }
  } else {
    const [s0, s1] = [Math.sin((1 - k) * angle) / Math.sin(angle), Math.sin(k * angle) / Math.sin(angle)];
    dir = [0, 1, 2].map((i) => u.dir[i] * s0 + w.dir[i] * s1) as Vec3;
  }
  const length = u.length + (w.length - u.length) * k;
  return [position[0] + dir[0] * length, position[1] + dir[1] * length, position[2] + dir[2] * length];
}

/**
 * The camera `inHold` ms into the ease into `view` from `before`, by the
 * `via` points, over `ease` ms; the view's orbit runs on through the ease.
 * The look point slides straight across (the lap, as it always eased), or
 * with `swing` the look turns (swungTarget: the way in from the live camera).
 */
function easePose(before: TourPose, via: Vec3[], view: TourView, inHold: number, ease: number, swing = false): TourPose {
  const here = orbit(view, orbitAngle(view, inHold));
  const k = easeInOutCubic(inHold / ease);
  const position = pointAlong([before.position, ...via, here.position], k);
  return { position, target: swing ? swungTarget(before, here, position, k) : lerp3(before.target, here.target, k) };
}

/**
 * Where the camera is `elapsed` ms into the tour. The tour starts on view
 * `startIndex`, eased in from `from`: the camera as the tour found it
 * (straight, over EASE_MS), or an entry planned from it (planTourEntry). Each
 * later view is eased in from the end of the one before, so the path is
 * continuous. Between two views the camera goes by the view's `via` points,
 * if it has any; the look point eases straight across all the same.
 */
export function tourPose(
  views: TourView[],
  elapsed: number,
  startIndex = 0,
  from?: TourPose | TourEntry | null,
): TourPose & { index: number } {
  const n = views.length;
  const t = Math.max(elapsed, 0);
  const segment = Math.floor(t / HOLD_MS);
  const index = (((startIndex + segment) % n) + n) % n;
  const inHold = t - segment * HOLD_MS;
  const view = views[index];
  const previous = views[(index - 1 + n) % n];
  let before: TourPose | null = null;
  let via: Vec3[] = [];
  let ease = easeMsOf(view);
  let swing = false;
  if (segment > 0) {
    before = orbit(previous, orbitAngle(previous, HOLD_MS));
    via = view.via ?? [];
  } else if (from && 'from' in from) {
    ({ from: before, via, ease } = from);
    swing = from.swing === true;
  } else if (from) {
    // A bare pose: straight in, over the usual time, as the tour always eased.
    before = from;
    ease = EASE_MS;
  }
  if (!before || inHold >= ease) return { ...orbit(view, orbitAngle(view, inHold)), index };
  return { ...easePose(before, via, view, inHold, ease, swing), index };
}

/** `count` + 1 times evenly spread over `ms`, both ends included. */
function evenly(ms: number, samples: number): number[] {
  const count = Math.max(1, Math.round(samples));
  return Array.from({ length: count + 1 }, (_, s) => (ms * s) / count);
}

/**
 * The camera's way into view `index` from the view before it, on a lap that
 * started on view 0: `samples` + 1 poses evenly spaced in time across the
 * ease, both ends included (the first is the view before at the end of its
 * hold, the last this view as the ease ends, its orbit already a little way
 * on). What CameraTour shows, frame by frame, for a lap check without a
 * browser.
 */
export function sampleTourPath(views: TourView[], index: number, samples = 24): TourPose[] {
  const n = views.length;
  const i = ((index % n) + n) % n;
  // View 0 is eased into from the last view a whole lap in.
  const start = (i === 0 ? n : i) * HOLD_MS;
  return evenly(easeMsOf(views[i]), samples).map((t) => {
    const { position, target } = tourPose(views, start + t);
    return { position, target };
  });
}

/** The same for the ease in from the live camera into view `startIndex` (planTourEntry). */
export function sampleEntryPath(views: TourView[], startIndex: number, entry: TourEntry, samples = 24): TourPose[] {
  return evenly(entry.ease, samples).map((t) => {
    const { position, target } = tourPose(views, t, startIndex, entry);
    return { position, target };
  });
}

/** The angle between the ways two poses look, in degrees. */
function lookTurn(a: TourPose, b: TourPose): number {
  const d = (p: TourPose) => {
    const v = [0, 1, 2].map((i) => p.target[i] - p.position[i]);
    const length = Math.hypot(v[0], v[1], v[2]) || 1;
    return v.map((x) => x / length);
  };
  const [u, w] = [d(a), d(b)];
  const dot = u[0] * w[0] + u[1] * w[1] + u[2] * w[2];
  return (Math.acos(Math.min(1, Math.max(-1, dot))) * 180) / Math.PI;
}

/** The fastest the view turns along poses evenly spaced over `ms`, in degrees a second. */
export function fastestTurn(path: TourPose[], ms: number): number {
  const seconds = ms / Math.max(1, path.length - 1) / 1000;
  let fastest = 0;
  for (let s = 1; s < path.length; s += 1) fastest = Math.max(fastest, lookTurn(path[s - 1], path[s]) / seconds);
  return fastest;
}

// ---------------------------------------------------------------------------
// Views from the room. A rig with a room shell is drawn inside walls, a lid
// (a flat ceiling or a dome) and solid things (the booth, risers, a balcony,
// LED walls). roomForTour.ts reads those from what the scene draws; here they
// are plain numbers and two functions of the plan, so the maths is tested
// without three.js.
// ---------------------------------------------------------------------------

/** A solid box. `blocksSight: false` for things a view may see past (truss, fixtures). */
export interface TourSolid {
  min: Vec3;
  max: Vec3;
  blocksSight?: boolean;
  /** A truss: the camera keeps TRUSS_CLEARANCE from it on its way between views. */
  truss?: boolean;
}

/** Part of a flat ring between two heights: a balcony. Degrees clockwise from upstage (-Z). */
export interface TourRing {
  centerX: number;
  centerZ: number;
  inner: number;
  outer: number;
  yMin: number;
  yMax: number;
  startDeg: number;
  endDeg: number;
}

/** The DJ booth: `x, z` is the middle of its front face, and it faces `faceX, faceZ` (a unit vector). */
export interface TourBooth {
  x: number;
  z: number;
  faceX: number;
  faceZ: number;
  width: number;
  /** What the decks sit on. */
  deskTopY: number;
  /** What the DJ stands on. */
  baseY: number;
}

export interface TourRoom {
  /** How far (x, z) is inside the walls; negative outside. */
  clearance: (x: number, z: number) => number;
  /** Height of the lid over (x, z). */
  ceilingAt: (x: number, z: number) => number;
  solids: TourSolid[];
  rings: TourRing[];
  booth: TourBooth | null;
}

/** Shapes of a dome, as the room shell stores it. */
export interface TourDome {
  center_x: number;
  center_z: number;
  radius: number;
  rim_height: number;
  apex_height: number;
}

/** How far a camera keeps from every wall, the lid and anything solid. */
export const CAMERA_MARGIN = 0.35;
/** No camera goes lower than this off the floor: it would stand in the crowd. */
export const ABOVE_CROWD = 2.3;
/**
 * How far under the movers' trim the side views stand. Level with the truss,
 * every row is seen edge on and the nearest one lies across the lens (the
 * Movers close still of Nov 28 2026); this far under, the rows are seen from
 * below and the nearest is over the top of the frame.
 */
export const UNDER_TRUSS = 2;
/**
 * How far out on the plan from the movers' middle the Movers close camera
 * stands. 2 m under the trim, that is about 5.4 m from the middle of the
 * heads.
 */
export const MOVERS_CLOSE_REACH = 5;
/**
 * How far under the movers' trim Movers close aims: about 11 degrees up from
 * 5 m out, so the heads are in the top half and the beams they throw down
 * fill the bottom. Aimed at the heads themselves (22 degrees up), the still
 * of Nov 28 2026 was the empty dome between two rows, the beams off the
 * bottom of the frame.
 */
export const MOVERS_CLOSE_AIM_BELOW = 1;
/** How far the camera keeps from a truss on its way between views. */
export const TRUSS_CLEARANCE = 1;

/** The demo's camera: the visualizer's default ('iso') preset, on a 16:9 screen. */
export const TOUR_FOV_DEG = 50;
export const TOUR_ASPECT = 16 / 9;

/**
 * Where a point lands in a view: `x` and `y` run -1..1 across the frame
 * (right and up), so a point is on screen when both are within 1, and in the
 * middle when both are near 0. Null for a point behind the camera. The camera
 * never rolls, as the orbit controls keep y up.
 */
export function frameOf(
  view: TourPose, p: Vec3, fovDeg = TOUR_FOV_DEG, aspect = TOUR_ASPECT,
): { x: number; y: number; distance: number } | null {
  const [cx, cy, cz] = view.position;
  const length = Math.hypot(view.target[0] - cx, view.target[1] - cy, view.target[2] - cz);
  if (!(length > 0)) return null;
  const fx = (view.target[0] - cx) / length;
  const fy = (view.target[1] - cy) / length;
  const fz = (view.target[2] - cz) / length;
  // Right is forward across up; up is right across forward.
  const across = Math.hypot(fx, fz);
  if (!(across > 1e-9)) return null;
  const rx = -fz / across;
  const rz = fx / across;
  const ux = -rz * fy;
  const uy = rz * fx - rx * fz;
  const uz = rx * fy;
  const dx = p[0] - cx;
  const dy = p[1] - cy;
  const dz = p[2] - cz;
  const depth = dx * fx + dy * fy + dz * fz;
  if (!(depth > 1e-6)) return null;
  const tan = Math.tan((fovDeg * Math.PI) / 360);
  return {
    x: (dx * rx + dz * rz) / (depth * tan * aspect),
    y: (dx * ux + dy * uy + dz * uz) / (depth * tan),
    distance: Math.hypot(dx, dy, dz),
  };
}

/** Half a box's size along a direction on the plan. */
function halfAlong(b: Bounds, dx: number, dz: number): number {
  return (Math.abs(dx) * (b.max[0] - b.min[0]) + Math.abs(dz) * (b.max[2] - b.min[2])) / 2;
}

/**
 * Height of a dome's surface `distance` out from its centre line: the same
 * spherical cap as roomShell.ts domeHeightAt (that file imports three.js).
 */
export function domeLidAt(dome: TourDome, distance: number): number {
  const rise = Math.max(1e-3, dome.apex_height - dome.rim_height);
  const sphere = (dome.radius * dome.radius + rise * rise) / (2 * rise);
  const reach = Math.min(Math.abs(distance), dome.radius);
  return dome.apex_height - (sphere - Math.sqrt(sphere * sphere - reach * reach));
}

/**
 * A box room: walls at xMin..xMax and zMin..zMax, a flat ceiling, or a dome
 * with a flat soffit at its rim height round it.
 */
export function boxRoom(
  walls: { xMin: number; xMax: number; zMin: number; zMax: number; ceiling: number },
  dome: TourDome | null = null,
  extras: Partial<Pick<TourRoom, 'solids' | 'rings' | 'booth'>> = {},
): TourRoom {
  return {
    clearance: (x, z) => Math.min(x - walls.xMin, walls.xMax - x, z - walls.zMin, walls.zMax - z),
    ceilingAt: (x, z) => {
      if (!dome) return walls.ceiling;
      const distance = Math.hypot(x - dome.center_x, z - dome.center_z);
      return distance <= dome.radius ? domeLidAt(dome, distance) : dome.rim_height;
    },
    solids: extras.solids ?? [],
    rings: extras.rings ?? [],
    booth: extras.booth ?? null,
  };
}

function inBox(solid: TourSolid, p: Vec3, margin: number): boolean {
  for (let i = 0; i < 3; i += 1) {
    if (p[i] < solid.min[i] - margin || p[i] > solid.max[i] + margin) return false;
  }
  return true;
}

/** Whether (x, z) is over or under a ring (a balcony) on the plan, at any height. */
export function inRingPlan(ring: TourRing, x: number, z: number, margin: number): boolean {
  const dx = x - ring.centerX;
  const dz = z - ring.centerZ;
  const r = Math.hypot(dx, dz);
  if (r < ring.inner - margin || r > ring.outer + margin) return false;
  const deg = ((Math.atan2(dx, -dz) * 180) / Math.PI + 360) % 360;
  const sweep = (((ring.endDeg - ring.startDeg) % 360) + 360) % 360 || 360;
  return (((deg - ring.startDeg) % 360) + 360) % 360 <= sweep;
}

function inRing(ring: TourRing, p: Vec3, margin: number): boolean {
  if (p[1] < ring.yMin - margin || p[1] > ring.yMax + margin) return false;
  return inRingPlan(ring, p[0], p[2], margin);
}

/** Whether a camera at `p` is in the room: clear of the walls, the floor, the lid and every solid. */
export function insideRoom(room: TourRoom, p: Vec3, margin = CAMERA_MARGIN): boolean {
  if (!p.every(Number.isFinite)) return false;
  if (!(room.clearance(p[0], p[2]) >= margin)) return false;
  if (p[1] < margin || p[1] > room.ceilingAt(p[0], p[2]) - margin) return false;
  if (room.solids.some((solid) => inBox(solid, p, margin))) return false;
  return !room.rings.some((ring) => inRing(ring, p, margin));
}

/** Whether nothing solid stands between a camera and what it looks at (truss and fixtures aside). */
export function clearSight(room: TourRoom, from: Vec3, to: Vec3): boolean {
  const steps = 60;
  // Stops a little short: what it looks at may stand on something solid.
  for (let i = 1; i <= steps; i += 1) {
    const t = (i / steps) * 0.92;
    const p = lerp3(from, to, t);
    if (room.clearance(p[0], p[2]) < 0 || p[1] < 0 || p[1] > room.ceilingAt(p[0], p[2])) return false;
    if (room.solids.some((solid) => solid.blocksSight !== false && inBox(solid, p, 0))) return false;
    if (room.rings.some((ring) => inRing(ring, p, 0))) return false;
  }
  return true;
}

/** How far it is from (x, z) to the walls in a direction on the plan, to a tenth of a metre. */
export function reachToWall(room: TourRoom, x: number, z: number, dx: number, dz: number, limit = 80): number {
  let d = 0;
  while (d < limit && room.clearance(x + dx * (d + 0.1), z + dz * (d + 0.1)) >= 0) d += 0.1;
  return d;
}

/**
 * Whether a view can be held in the room: the camera inside at every point of
 * its orbit, looking at a point in the room, with nothing solid in the way at
 * either end of the orbit or in the middle. And never below what it looks at,
 * which the orbit controls would not allow, unless the view is marked
 * `aimUp` (the tour lifts the controls' clamp for it).
 *
 * Never over or under a balcony either, at any height: under it, its soffit
 * cuts across the top of the frame; over it, its deck and upstand fill the
 * bottom (the LIV stills of Nov 28 2026 showed both). Kept off the balcony's
 * plan, a view that wanted to stand there is brought in towards what it looks
 * at, out over the open floor, instead of up or down.
 */
export function viewFits(room: TourRoom, view: TourView, minY = ABOVE_CROWD): boolean {
  const [tx, ty, tz] = view.target;
  if (!(room.clearance(tx, tz) >= 0) || ty < 0 || ty > room.ceilingAt(tx, tz)) return false;
  if ((view.position[1] < ty && !view.aimUp) || view.position[1] < minY) return false;
  const half = view.orbit ?? ORBIT_HALF_ANGLE;
  for (const share of [-1, -0.5, 0, 0.5, 1]) {
    const pose = orbit(view, half * share);
    if (!insideRoom(room, pose.position)) return false;
    const [px, , pz] = pose.position;
    if (room.rings.some((ring) => inRingPlan(ring, px, pz, CAMERA_MARGIN))) return false;
    if (share !== -0.5 && share !== 0.5 && !clearSight(room, pose.position, view.target)) return false;
  }
  return true;
}

const HEIGHT_STEPS = [0, 0.5, -0.5, 1, -1, 1.5, -1.5, 2, 2.5, 3, 3.5];

/**
 * The nearest view to `wanted` that fits the room: the camera moved up or
 * down a little, then brought in towards what it looks at a step at a time.
 * Null when nothing within three quarters of the way there fits.
 */
export function fitView(room: TourRoom, wanted: TourView, minY = ABOVE_CROWD): TourView | null {
  const [px, py, pz] = wanted.position;
  const [tx, , tz] = wanted.target;
  for (let pull = 0; pull <= 0.75 + 1e-9; pull += 0.05) {
    for (const dy of HEIGHT_STEPS) {
      const view: TourView = {
        ...wanted,
        position: [px + (tx - px) * pull, py + dy, pz + (tz - pz) * pull],
        target: [...wanted.target],
      };
      if (viewFits(room, view, minY)) return view;
    }
  }
  return null;
}

/** How far a point is from a box; 0 inside it. */
export function distanceToBox(box: TourSolid, p: Vec3): number {
  let sum = 0;
  for (let i = 0; i < 3; i += 1) {
    const d = Math.max(box.min[i] - p[i], 0, p[i] - box.max[i]);
    sum += d * d;
  }
  return Math.sqrt(sum);
}

/**
 * Whether the camera may pass through `p` on its way between views: inside
 * the room and clear of everything solid (as a view's camera is), off the
 * balcony's plan (the views' balcony rule) and TRUSS_CLEARANCE from every truss.
 */
export function pathPointClear(room: TourRoom, p: Vec3): boolean {
  if (!insideRoom(room, p)) return false;
  if (room.rings.some((ring) => inRingPlan(ring, p[0], p[2], CAMERA_MARGIN))) return false;
  return !room.solids.some((solid) => solid.truss && distanceToBox(solid, p) < TRUSS_CLEARANCE);
}

/** Whether every point of a path of straight legs is clear (pathPointClear), checked every 10 cm. */
export function pathClear(room: TourRoom, points: Vec3[]): boolean {
  for (let i = 1; i < points.length; i += 1) {
    const a = points[i - 1];
    const b = points[i];
    const steps = Math.max(1, Math.ceil(Math.hypot(b[0] - a[0], b[1] - a[1], b[2] - a[2]) / 0.1));
    for (let s = 0; s <= steps; s += 1) {
      if (!pathPointClear(room, lerp3(a, b, s / steps))) return false;
    }
  }
  return true;
}

/**
 * The `via` points for the camera's way from one view's camera to the next
 * one's: none when the straight way is clear (pathClear), else the first that
 * is clear of
 * - a corner: across at the lower camera's height, and straight up or down
 *   at the higher one (into or out of a view over the truss, through the gap
 *   it hangs over);
 * - a lift: up to `cruise` half way (over a truss hung low, under the ones
 *   overhead).
 * None when neither is clear either: the straight way, as before.
 *
 * The next view's orbit runs on through the ease, so the way ends a little
 * along it from `to`, at `toLate` when the ease is done; both ends are checked.
 */
export function planVia(room: TourRoom, from: Vec3, to: Vec3, cruise: number, toLate: Vec3 = to): Vec3[] {
  const [high, low] = from[1] >= to[1] ? [from, to] : [to, from];
  const corner: Vec3 = [high[0], low[1], high[2]];
  const lift: Vec3 = [(from[0] + to[0]) / 2, Math.max(cruise, (from[1] + to[1]) / 2), (from[2] + to[2]) / 2];
  const candidates: Vec3[][] = [[], [corner], [lift]];
  for (const via of candidates) {
    if (pathClear(room, [from, ...via, to]) && pathClear(room, [from, ...via, toLate])) return via;
  }
  return [];
}

/**
 * The way in from the live camera: planVia's, or where none of its ways is
 * clear (the camera was left somewhere the lap never goes: between the rows,
 * beside a balcony), the first clear one of
 * - the other corner: straight up or down to the higher camera's height,
 *   then across;
 * - up to `cruise` where it is, across, and down;
 * - down under the low truss (ABOVE_CROWD) where it is, across, and up.
 * None when none is clear either.
 */
export function planEntryVia(room: TourRoom, from: Vec3, to: Vec3, cruise: number, toLate: Vec3 = to): Vec3[] | null {
  const clear = (via: Vec3[]) => pathClear(room, [from, ...via, to]) && pathClear(room, [from, ...via, toLate]);
  const lap = planVia(room, from, to, cruise, toLate);
  if (clear(lap)) return lap;
  const [high, low] = from[1] >= to[1] ? [from, to] : [to, from];
  const candidates: Vec3[][] = [
    [[low[0], high[1], low[2]]],
    [[from[0], cruise, from[2]], [to[0], cruise, to[2]]],
    [[from[0], ABOVE_CROWD, from[2]], [to[0], ABOVE_CROWD, to[2]]],
  ];
  return candidates.find(clear) ?? null;
}

/** The way into a view from a pose, and how long it takes: planMove. */
export interface TourMove {
  via: Vec3[];
  ease: number;
}

/**
 * The way into `view` from `before`, planned by `plan` (planVia for the lap,
 * planEntryVia from the live camera), and the ease's length: EASE_MS, or
 * longer where the view would turn faster than MAX_TURN_DEG_S on the way (a
 * corner taken fast, the look point swung across), up to MAX_EASE_MS. A
 * longer ease lets the view's orbit run further on before it ends, so the
 * way is planned again for it.
 */
export function planMove(
  before: TourPose,
  view: TourView,
  plan: (from: Vec3, to: Vec3, toLate: Vec3) => Vec3[] | null,
  swing = false,
): TourMove & { clear: boolean } {
  const to = orbit(view, orbitAngle(view, 0)).position;
  // Aim a little under the cap: the tour's frames do not fall on these samples.
  const aim = MAX_TURN_DEG_S * 0.95;
  let ease = EASE_MS;
  let best: (TourMove & { clear: boolean }) | null = null;
  for (let round = 0; round < 8; round += 1) {
    const toLate = orbit(view, orbitAngle(view, ease)).position;
    const planned = plan(before.position, to, toLate);
    const via = planned ?? [];
    const path = evenly(ease, 240).map((t) => easePose(before, via, view, t, ease, swing));
    const turn = fastestTurn(path, ease);
    best = { via, ease, clear: planned !== null };
    if (turn <= aim || ease >= MAX_EASE_MS) break;
    ease = Math.min(MAX_EASE_MS, Math.ceil((ease * turn * 1.02) / aim / 50) * 50);
  }
  return best!;
}

/**
 * Whether a point passes what pathPointClear asks of it with `slack` to
 * spare, and is not behind a balcony either: between its plan and the wall
 * is clear, but cut off from the floor (the way out would cross the plan).
 */
function pointClearBy(room: TourRoom, p: Vec3, slack: number): boolean {
  if (!insideRoom(room, p, CAMERA_MARGIN + slack)) return false;
  if (room.rings.some((ring) => inRingPlan({ ...ring, outer: Infinity }, p[0], p[2], CAMERA_MARGIN + slack))) return false;
  return !room.solids.some((solid) => solid.truss && distanceToBox(solid, p) < TRUSS_CLEARANCE + slack);
}

/** Up first (a lift), then the plan's eight ways round, then down. */
const CLEAR_DIRECTIONS: Vec3[] = [
  [0, 1, 0],
  ...[0, 1, 2, 3, 4, 5, 6, 7].map((i): Vec3 => [Math.sin((i * Math.PI) / 4), 0, Math.cos((i * Math.PI) / 4)]),
  ...[0, 1, 2, 3].map((i): Vec3 => [Math.SQRT1_2 * Math.sin((i * Math.PI) / 2), Math.SQRT1_2, Math.SQRT1_2 * Math.cos((i * Math.PI) / 2)]),
  [0, -1, 0],
];

/**
 * The nearest point to `p` the camera may pass through (pathPointClear, with
 * 5 cm to spare) and get out to the floor from (not behind a balcony), `p`
 * itself when it is: a camera left outside the room, on or behind the
 * balcony or against a truss is lifted, or pulled in, to it. Searched out
 * in 10 cm rings: straight up first, then towards `toward` (a point that is
 * clear: the view the tour goes to), then round the plan and down. `toward`
 * itself when nothing nearer is.
 */
export function nearestClearPoint(room: TourRoom, p: Vec3, toward: Vec3): Vec3 {
  const slack = 0.05;
  if (pointClearBy(room, p, slack)) return [...p];
  const gap = Math.hypot(toward[0] - p[0], toward[1] - p[1], toward[2] - p[2]);
  const pull: Vec3 = gap > 0 ? [(toward[0] - p[0]) / gap, (toward[1] - p[1]) / gap, (toward[2] - p[2]) / gap] : [0, 1, 0];
  const directions = [CLEAR_DIRECTIONS[0], pull, ...CLEAR_DIRECTIONS.slice(1)];
  for (let r = 0.1; r < gap; r += 0.1) {
    for (const d of directions) {
      const q: Vec3 = [p[0] + d[0] * r, p[1] + d[1] * r, p[2] + d[2] * r];
      if (pointClearBy(room, q, slack)) return q;
    }
  }
  return [...toward];
}

/** The height a lift between views goes up to: a metre under the movers' trim. */
export function tourCruise(movers: Bounds): number {
  return movers.max[1] - 1;
}

/**
 * The ease into view `startIndex` from the live camera (`from`) when the tour
 * starts, or resumes after the user lets go. With no room (the fixture tour),
 * straight in over EASE_MS, as it always was. In a room it keeps the lap's
 * clearances: a camera left where the way may not go is first moved to the
 * nearest point that may (nearestClearPoint; the look point moved with it,
 * so it looks the same way), then the way is planned from there
 * (planEntryVia; where none of its ways is clear, by way of the nearest view
 * camera both legs reach, a point the lap already passes through) and the
 * ease lengthened to keep the turn under MAX_TURN_DEG_S (planMove). The look
 * turns rather than sliding across (swungTarget), as from wherever the user
 * left it the look point may lie across the camera's way. Where no way is
 * clear even so, the camera starts from the view before's camera instead,
 * whose way in is the lap's.
 */
export function planTourEntry(
  room: TourRoom | null, cruise: number, views: TourView[], startIndex: number, from: TourPose,
): TourEntry {
  if (!room || views.length === 0) return { from, via: [], ease: EASE_MS };
  const n = views.length;
  const view = views[((startIndex % n) + n) % n];
  const to = orbit(view, orbitAngle(view, 0)).position;
  const start = nearestClearPoint(room, from.position, to);
  const shift = [0, 1, 2].map((i) => start[i] - from.position[i]);
  const before: TourPose = {
    position: start,
    target: [from.target[0] + shift[0], from.target[1] + shift[1], from.target[2] + shift[2]],
  };
  // The views' cameras, at both ends of their orbits: clear, and on the lap.
  const hubs = views.flatMap((v) => [-1, 1].map((side) => orbit(v, side * (v.orbit ?? ORBIT_HALF_ANGLE)).position));
  const plan = (a: Vec3, b: Vec3, late: Vec3): Vec3[] | null => {
    const direct = planEntryVia(room, a, b, cruise, late);
    if (direct) return direct;
    const gap = (p: Vec3) => Math.hypot(p[0] - a[0], p[1] - a[1], p[2] - a[2]);
    for (const hub of [...hubs].sort((p, q) => gap(p) - gap(q))) {
      const first = planEntryVia(room, a, hub, cruise);
      if (!first) continue;
      const second = planEntryVia(room, hub, b, cruise, late);
      if (second) return [...first, hub, ...second];
    }
    return null;
  };
  const move = planMove(before, view, plan, true);
  if (move.clear) return { from: before, via: move.via, ease: move.ease, swing: true };
  const previous = views[(startIndex - 1 + n) % n];
  return { from: orbit(previous, orbitAngle(previous, HOLD_MS)), via: view.via ?? [], ease: easeMsOf(view) };
}

/** The order of a room's tour (see roomTourViews). */
export const ROOM_TOUR_ORDER = ['Front of house', 'Side', 'DJ booth', 'Overhead', 'Movers close'];

/**
 * The tour's five views of a room, each fitted inside the room. `fallback` is
 * tourViews for the rig: where a room view will not fit, that view is fitted
 * instead, and kept as it is only when neither fits.
 *
 * - Front of house: over the crowd just downstage of the movers, looking back
 *   at the booth with the rig over it.
 * - Side: under the trim towards the wall to the booth's right, looking
 *   across the floor at the rig from the floor to the truss.
 * - DJ booth: behind the DJ and to one side, looking out over the room and up
 *   into the rig.
 * - Overhead: under the lid, well off to one side, looking down at about 50
 *   degrees on the floor under the rig.
 * - Movers close: under the movers' trim, about 5 m to the left of their
 *   middle (between the rows), looking a little up at the heads and the
 *   beams under them.
 *
 * In that order (ROOM_TOUR_ORDER), not tourViews': Movers close stands on
 * the far side of the movers' middle from Side, and the ease from one to the
 * other passed under its own look point, the view whipping round half a turn
 * in a third of a second (lap check, Nov 28 2026). Here it sits between
 * Overhead and Front of house, both on its side. Each view's way in from the
 * one before is planned round the truss (planVia).
 */
export function roomTourViews(room: TourRoom, rig: Bounds, movers: Bounds, fallback: TourView[]): TourView[] {
  const c = centre(rig);
  // The height the movers hang at (the rig's top when it has none), and the
  // height the views that look across the rig stand at, clear under it.
  const trim = movers.max[1];
  const underTruss = Math.max(ABOVE_CROWD, trim - UNDER_TRUSS);
  // A room with no booth is taken to have one upstage of the rig, facing downstage.
  const booth: TourBooth = room.booth ?? {
    x: c[0], z: rig.min[2], faceX: 0, faceZ: 1, width: 4, deskTopY: 1, baseY: 0,
  };
  const fx = booth.faceX;
  const fz = booth.faceZ;
  // To the booth's right as it faces: +X for one facing downstage.
  const rx = fz;
  const rz = -fx;
  const ahead = reachToWall(room, booth.x, booth.z, fx, fz);
  const behind = reachToWall(room, booth.x, booth.z, -fx, -fz);
  const ceilingOver = (x: number, z: number) => room.ceilingAt(x, z);

  const m = centre(movers);
  const moverHalfAcross = Math.max(halfAlong(movers, rx, rz), 1);
  const moverHalfDeep = Math.max(halfAlong(movers, fx, fz), 0.5);

  // Front of house: over the crowd a metre and a half downstage of the
  // movers (at least 8 m out, never nearer the wall than a metre), looking
  // back at the booth. The target is raised to half the trim so the rows
  // over the floor are in the top of the frame, not cut off by it. From the
  // far wall, as before, the booth was a speck 24 m off.
  const moverFront = (m[0] - booth.x) * fx + (m[2] - booth.z) * fz + moverHalfDeep;
  const fohOut = Math.max(2, Math.min(ahead - 1, Math.max(moverFront + 1.5, 8)));
  const fohX = booth.x + fx * fohOut;
  const fohZ = booth.z + fz * fohOut;
  const fohLook = Math.max(booth.deskTopY + 1.2, trim * 0.5);
  const foh: TourView = {
    name: 'Front of house',
    position: [
      fohX,
      Math.min(Math.max(ABOVE_CROWD, booth.deskTopY + 3, fohLook + 0.5), ceilingOver(fohX, fohZ) - 1),
      fohZ,
    ],
    target: [booth.x + fx * 0.5, fohLook, booth.z + fz * 0.5],
  };

  // Movers close: under the trim, to the booth's left of the movers' middle
  // and level with it up and down stage (between the rows, not under one),
  // looking a little up, a metre under the heads: the nearest heads in the
  // top corners, the rows running in towards the middle, their beams hanging
  // down through the bottom half. 5 m out (a small rig: 1.5 m past its end);
  // from 1.5 m off the end of the LIV rows, as before, the middle was 11.4 m
  // off and, not allowed to look up, the heads were a thin band at the top
  // (On-screen check, Nov 28 2026). Aimed at the heads themselves, the frame
  // was the empty dome between the rows (Lap check). The tour lifts the
  // controls' polar clamp for it (aimUp).
  const moverReach = Math.min(MOVERS_CLOSE_REACH, moverHalfAcross + 1.5);
  const moversView: TourView = {
    name: 'Movers close',
    position: [m[0] - rx * moverReach, underTruss, m[2] - rz * moverReach],
    target: [m[0], trim - MOVERS_CLOSE_AIM_BELOW, m[2]],
    aimUp: true,
  };

  // Side: under the trim towards the wall to the booth's right, looking at
  // the middle of the rig at half the trim, so the floor and the truss are
  // both in frame (looking at the floor, the rig was off the top).
  const sideOut = Math.max(2, reachToWall(room, c[0], c[2], rx, rz) - 1);
  const side: TourView = {
    name: 'Side',
    position: [c[0] + rx * sideOut, underTruss, c[2] + rz * sideOut],
    target: [c[0], trim * 0.5, c[2]],
  };

  // DJ booth: just behind the front face, a metre to the DJ's right and over
  // their head (under a wall hung behind the booth), looking out over the
  // floor nearly level, so the rows over the floor are in frame and not just
  // the crowd.
  const back = Math.max(0.3, Math.min(behind - 0.6, 0.7));
  const out = 0.375 + 0.35 * ahead;
  const djY = booth.baseY + 2.4;
  const dj: TourView = {
    name: 'DJ booth',
    position: [booth.x - fx * back + rx * 1.1, djY, booth.z - fz * back + rz * 1.1],
    target: [booth.x + fx * out, Math.min(djY - 0.2, Math.max(1.2, trim * 0.45)), booth.z + fz * out],
    // Near the DJ and the walls: a smaller sway.
    orbit: ORBIT_HALF_ANGLE / 2,
  };

  // Overhead: under the lid to the booth's left, out from the middle of the
  // floor by eight tenths of the height, so it looks down at about 50 degrees
  // and takes in the floor round the middle. Straight over, as before, it saw
  // a few metres of floor between two trusses just under the lens. The truss
  // is still not far under it, so it sways half as far.
  const overOut = Math.max(2.5, 0.8 * (ceilingOver(c[0], c[2]) - 0.8));
  const overX = c[0] - rx * overOut;
  const overZ = c[2] - rz * overOut;
  const overhead: TourView = {
    name: 'Overhead',
    position: [overX, ceilingOver(overX, overZ) - 0.8, overZ],
    target: [c[0], 0, c[2]],
    orbit: ORBIT_HALF_ANGLE / 2,
  };

  const byName = new Map(fallback.map((view) => [view.name, view]));
  const views = [foh, side, dj, overhead, moversView].map((wanted) => {
    const minY = wanted.name === 'DJ booth' ? booth.baseY + 1.9 : ABOVE_CROWD;
    const fitted = fitView(room, wanted, minY);
    if (fitted) return fitted;
    const instead = byName.get(wanted.name);
    return (instead && fitView(room, instead, minY)) ?? instead ?? wanted;
  });

  // The way into each view from the one before, as tourPose eases it: from
  // the end of the one before's orbit to the start of this one's. A lift goes
  // up to a metre under the trim: clear under the truss the movers hang from,
  // and over a wash truss hung lower (LIV's, 3.5 m over the floor). An ease
  // that would turn the view faster than MAX_TURN_DEG_S is lengthened.
  const cruise = tourCruise(movers);
  return views.map((view, i) => {
    const previous = views[(i + views.length - 1) % views.length];
    const before = orbit(previous, orbitAngle(previous, HOLD_MS));
    const { via, ease } = planMove(before, view, (from, to, toLate) => planVia(room, from, to, cruise, toLate));
    return {
      ...view,
      ...(via.length > 0 ? { via } : {}),
      ...(ease > EASE_MS ? { ease } : {}),
    };
  });
}
