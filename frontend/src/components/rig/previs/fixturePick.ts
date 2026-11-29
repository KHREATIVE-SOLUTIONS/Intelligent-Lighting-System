/**
 * Which fixture a click in the 3D view is on, worked out in plain arithmetic.
 *
 * The view has no pointer handler on each fixture: react-three-fiber would
 * raycast every mesh of every fixture on each pointer move. A click is instead
 * one ray tested against one point per fixture (where its housing is drawn),
 * and a press that travelled is an orbit, not a click.
 */

export type PickPoint = { id: number; x: number; y: number; z: number };
export type PickRay = {
  origin: { x: number; y: number; z: number };
  /** Normalised. */
  direction: { x: number; y: number; z: number };
};

/** How close the ray has to pass to a fixture's centre, in metres. About a housing's size. */
export const PICK_RADIUS = 0.45;

/** Pointer travel, in pixels, past which a press is a drag (orbit) rather than a click. */
export const CLICK_SLOP_PX = 6;

/**
 * The fixture the ray passes within `radius` of, nearest the camera first.
 * Null for empty space, or for anything behind the camera.
 */
export function pickFixture(ray: PickRay, points: PickPoint[], radius = PICK_RADIUS): number | null {
  const { origin: o, direction: d } = ray;
  const r2 = radius * radius;
  let best: number | null = null;
  let bestT = Infinity;
  for (const p of points) {
    const px = p.x - o.x;
    const py = p.y - o.y;
    const pz = p.z - o.z;
    const t = px * d.x + py * d.y + pz * d.z;
    if (t <= 0) continue;
    const cx = px - t * d.x;
    const cy = py - t * d.y;
    const cz = pz - t * d.z;
    if (cx * cx + cy * cy + cz * cz > r2) continue;
    if (t < bestT) {
      bestT = t;
      best = p.id;
    }
  }
  return best;
}

/** Whether a press and its release were close enough on screen to be a click. */
export function isClick(down: { x: number; y: number }, up: { x: number; y: number }, slop = CLICK_SLOP_PX): boolean {
  return Math.hypot(up.x - down.x, up.y - down.y) <= slop;
}
