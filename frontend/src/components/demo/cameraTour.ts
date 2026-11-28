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
 * the orbit controls' maxPolarAngle never clamps it.
 */

export type Vec3 = [number, number, number];

export interface TourPose {
  position: Vec3;
  target: Vec3;
}

export interface TourView extends TourPose {
  name: string;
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

/** Smooth start and stop. */
export function easeInOutCubic(t: number): number {
  const x = Math.min(Math.max(t, 0), 1);
  return x < 0.5 ? 4 * x * x * x : 1 - (-2 * x + 2) ** 3 / 2;
}

function lerp3(a: Vec3, b: Vec3, t: number): Vec3 {
  return [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t];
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

function orbitAngle(holdElapsed: number): number {
  return -ORBIT_HALF_ANGLE + (2 * ORBIT_HALF_ANGLE * holdElapsed) / HOLD_MS;
}

/**
 * Where the camera is `elapsed` ms into the tour. The tour starts on view
 * `startIndex`, eased in from `from` (the camera as the tour found it); each
 * later view is eased in from the end of the one before, so the path is
 * continuous.
 */
export function tourPose(
  views: TourView[],
  elapsed: number,
  startIndex = 0,
  from?: TourPose | null,
): TourPose & { index: number } {
  const n = views.length;
  const t = Math.max(elapsed, 0);
  const segment = Math.floor(t / HOLD_MS);
  const index = (((startIndex + segment) % n) + n) % n;
  const inHold = t - segment * HOLD_MS;
  const here = orbit(views[index], orbitAngle(inHold));
  const before = segment === 0 ? from : orbit(views[(index - 1 + n) % n], orbitAngle(HOLD_MS));
  if (!before || inHold >= EASE_MS) return { ...here, index };
  const k = easeInOutCubic(inHold / EASE_MS);
  return {
    position: lerp3(before.position, here.position, k),
    target: lerp3(before.target, here.target, k),
    index,
  };
}
