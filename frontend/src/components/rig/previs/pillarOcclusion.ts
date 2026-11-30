/**
 * Where a beam meets a pillar (slice 46, docs/ROOM_SCAN.md), with no three.js
 * and no React in it.
 *
 * A pillar is an upright cylinder or an upright box turned to its heading,
 * from its `bottom` to its `top` (pillars.ts, `DrawnPillar`). The ray is cut
 * by each pillar as by a stack of slabs: the box's two sides and its height,
 * or the cylinder's circle on the plan and its height. Where the ray is inside
 * all of them at once it is inside the pillar; the first moment it is is where
 * it meets the face. So a beam from above a short pillar lands on its top, one
 * from below a pillar that starts above the floor lands on its underside, and
 * one passing over or under it goes on.
 *
 * A beam that starts inside a pillar is not stopped by that pillar: it shines
 * out of it. A fixture clamped to a column's face is a millimetre inside it
 * once rounded, and must keep its beam. Placement keeps fixtures out of
 * pillars (pillars.ts, `clearOfPillars`; suggest.py on the server).
 *
 * Allocates nothing: it runs inside the frame loop.
 */
import type { BeamVector } from './beamThrow';
import type { DrawnPillar } from './pillars';

/** What `firstPillarHit` found. `pillar` is null when the beam met none. */
export interface PillarHit {
  distance: number;
  pillar: DrawnPillar | null;
  /** Its place in the list it was given; -1 for none. */
  index: number;
  /** The face's outward normal where the beam meets it (unit length). */
  nx: number;
  ny: number;
  nz: number;
}

export function createPillarHit(): PillarHit {
  return { distance: 0, pillar: null, index: -1, nx: 0, ny: 0, nz: 0 };
}

/** Used when the caller gives no result of its own. */
const SHARED_HIT = createPillarHit();

/** A direction this close to square to an axis is taken to be square to it. */
const PARALLEL = 1e-12;

// Scratch for one pillar's test: the interval the ray is inside it, and the
// normal of the face it went in through.
let enter = 0;
let exit = 0;
let enterNx = 0;
let enterNy = 0;
let enterNz = 0;

/**
 * Narrow [enter, exit] to the part of the ray between `low` and `high` along
 * one axis. `ax, ay, az` is that axis in the room, for the normal. False when
 * the ray never is between them.
 */
function slab(from: number, heading: number, low: number, high: number, ax: number, ay: number, az: number): boolean {
  if (Math.abs(heading) < PARALLEL) return from >= low && from <= high;
  let near = (low - from) / heading;
  let far = (high - from) / heading;
  // Going up the axis it comes in through the low face, whose normal points down it.
  let sign = -1;
  if (near > far) {
    const swap = near;
    near = far;
    far = swap;
    sign = 1;
  }
  if (near > enter) {
    enter = near;
    enterNx = sign * ax;
    enterNy = sign * ay;
    enterNz = sign * az;
  }
  if (far < exit) exit = far;
  return enter <= exit;
}

/** The interval of the ray inside one pillar, into `enter` and `exit`; false for none. */
function throughPillar(pillar: DrawnPillar, ox: number, oy: number, oz: number, dx: number, dy: number, dz: number): boolean {
  enter = -Infinity;
  exit = Infinity;
  enterNx = 0;
  enterNy = 0;
  enterNz = 0;
  const lx = ox - pillar.x;
  const lz = oz - pillar.z;
  if (!slab(oy, dy, pillar.bottom, pillar.top, 0, 1, 0)) return false;
  if (pillar.shape === 'round') {
    const r = pillar.radius;
    const a = dx * dx + dz * dz;
    const c = lx * lx + lz * lz - r * r;
    if (a < PARALLEL) return c <= 0;
    const b = lx * dx + lz * dz;
    const disc = b * b - a * c;
    if (disc < 0) return false;
    const root = Math.sqrt(disc);
    const near = (-b - root) / a;
    const far = (-b + root) / a;
    if (near > enter) {
      enter = near;
      enterNx = (lx + dx * near) / r;
      enterNy = 0;
      enterNz = (lz + dz * near) / r;
    }
    if (far < exit) exit = far;
    return enter <= exit;
  }
  // A box, turned as pillarCorners turns it: its width runs along (cos, sin)
  // on the plan and its depth along (-sin, cos).
  const radians = (pillar.heading * Math.PI) / 180;
  const cos = Math.cos(radians);
  const sin = Math.sin(radians);
  const u = lx * cos + lz * sin;
  const v = -lx * sin + lz * cos;
  const du = dx * cos + dz * sin;
  const dv = -dx * sin + dz * cos;
  if (!slab(u, du, -pillar.halfWidth, pillar.halfWidth, cos, 0, sin)) return false;
  return slab(v, dv, -pillar.halfDepth, pillar.halfDepth, -sin, 0, cos);
}

/**
 * Distance along a beam from (ox, oy, oz), heading along the unit vector
 * `direction`, to the first pillar face it meets, if that is nearer than
 * `maxLength`; else `maxLength`. Which pillar, and the face's normal there, go
 * in `out` (its `pillar` null and `index` -1 when it met none).
 */
export function firstPillarHit(
  ox: number,
  oy: number,
  oz: number,
  direction: BeamVector,
  maxLength: number,
  pillars: readonly DrawnPillar[] | null | undefined,
  out: PillarHit = SHARED_HIT,
): number {
  out.distance = maxLength;
  out.pillar = null;
  out.index = -1;
  out.nx = 0;
  out.ny = 0;
  out.nz = 0;
  if (!pillars || pillars.length === 0 || !(maxLength > 0)) return maxLength;
  const dx = direction.x;
  const dy = direction.y;
  const dz = direction.z;
  for (let i = 0; i < pillars.length; i += 1) {
    const pillar = pillars[i];
    // Too far on the plan to reach before the beam ends anyway.
    if (Math.hypot(ox - pillar.x, oz - pillar.z) - pillar.radius > out.distance) continue;
    if (!throughPillar(pillar, ox, oy, oz, dx, dy, dz)) continue;
    // Behind the light, or the light is inside it (enter <= 0 < exit): no hit.
    if (!(enter > 0) || enter >= out.distance) continue;
    out.distance = enter;
    out.pillar = pillar;
    out.index = i;
    // + 0 turns a -0 (a sign times a zero axis) into 0.
    out.nx = enterNx + 0;
    out.ny = enterNy + 0;
    out.nz = enterNz + 0;
  }
  return out.distance;
}
