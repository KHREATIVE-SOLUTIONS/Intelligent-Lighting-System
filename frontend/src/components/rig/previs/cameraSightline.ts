/**
 * Cameras that see past pillars (slice 49, docs/ROOM_SCAN.md), with no
 * three.js and no React in it.
 *
 * A camera preset (`cameraPreset`, then `boothCameraPreset` in a scanned room)
 * can stand inside a column, or behind one so that all it shows is the
 * column. Such a preset is moved, at its own height and still looking at the
 * same point, to the nearest point of a 0.25 m grid laid from where it stood
 * that is clear of every pillar (its footprint grown by `PILLAR_CLEARANCE`)
 * and whose straight line to the point it looks at meets no pillar
 * (`firstPillarHit`, the beams' own ray test, so a short pillar is seen over).
 *
 * The grid point keeps the side of the walls the preset was on, 0.6 m clear
 * of them (`CAMERA_WALL_CLEARANCE`): a camera standing in the room stays in
 * it, and one standing behind a wall that is not drawn from its outer side
 * (the front, audience and overview cameras, and the DJ camera of a box
 * room) stays out there. The top view looks down on the whole room and is
 * never moved.
 *
 * A pillar holding the point looked at is not in the way: the camera is
 * looking at it. Where no grid point within the room's own span is clear,
 * the preset is left as it was. A room with no pillars, or a preset with a
 * clear line, comes back as the very same object.
 */
import { CAMERA_WALL_CLEARANCE } from './layout';
import type { CameraMode, CameraPreset } from './layout';
import { outlineBox, outlineClearance } from './outline';
import type { OutlinePoint } from './outline';
import { firstPillarHit } from './pillarOcclusion';
import { PILLAR_CLEARANCE, pillarAt, pillarsAtHeight } from './pillars';
import type { DrawnPillar } from './pillars';

/** The grid a camera is moved on, as the outline's own camera moves are (`insetPoint`). */
export const CAMERA_GRID = 0.25;
/** A line this much shorter than the way to the target still reaches it (the end of a ray on a face). */
const REACHES = 1e-6;

/** The pillars that can stop a line to (tx, ty, tz): all but one holding that point itself. */
function inTheWay(pillars: readonly DrawnPillar[], tx: number, ty: number, tz: number): DrawnPillar[] {
  const looked = pillarAt(tx, tz, pillarsAtHeight(pillars, ty), 0);
  return looked ? pillars.filter((pillar) => pillar !== looked) : [...pillars];
}

/**
 * Whether a camera at (x, y, z) stands inside a pillar or has one between it
 * and the target. `blocking` is the pillars that can stop its line (`inTheWay`).
 */
export function cameraBlocked(
  x: number, y: number, z: number, target: readonly [number, number, number],
  pillars: readonly DrawnPillar[], blocking: readonly DrawnPillar[] = pillars,
): boolean {
  if (pillarAt(x, z, pillarsAtHeight(pillars, y), PILLAR_CLEARANCE)) return true;
  const dx = target[0] - x;
  const dy = target[1] - y;
  const dz = target[2] - z;
  const length = Math.hypot(dx, dy, dz);
  if (!(length > 0)) return false;
  const direction = { x: dx / length, y: dy / length, z: dz / length };
  return firstPillarHit(x, y, z, direction, length, blocking) < length - REACHES;
}

/**
 * The preset, moved off or out from behind a pillar as above. `outline` is
 * the room's floor: its outline, or its box's four corners (`boxFloor`).
 */
export function presetClearOfPillars(
  mode: CameraMode, preset: CameraPreset, pillars: readonly DrawnPillar[] | null | undefined,
  outline: OutlinePoint[] | null | undefined,
): CameraPreset {
  if (!pillars || pillars.length === 0 || mode === 'top' || !outline || outline.length < 3) return preset;
  const [px, py, pz] = preset.position;
  const blocking = inTheWay(pillars, ...preset.target);
  if (!cameraBlocked(px, py, pz, preset.target, pillars, blocking)) return preset;

  const inside = outlineClearance(outline, px, pz) >= 0;
  const box = outlineBox(outline);
  // Far enough to reach across the room from a camera standing well outside it.
  const reach = Math.hypot(box.xMax - box.xMin, box.zMax - box.zMin)
    + Math.max(0, -outlineClearance(outline, px, pz));
  const steps = Math.ceil(reach / CAMERA_GRID);
  let best: [number, number] | null = null;
  let bestDistance = Infinity;
  for (let i = -steps; i <= steps; i += 1) {
    for (let j = -steps; j <= steps; j += 1) {
      const distance = Math.hypot(i, j) * CAMERA_GRID;
      // Nearest first: a point no nearer than the best already found cannot win.
      if (distance >= bestDistance || distance > reach) continue;
      const x = px + i * CAMERA_GRID;
      const z = pz + j * CAMERA_GRID;
      const clearance = outlineClearance(outline, x, z);
      if ((clearance >= 0) !== inside || Math.abs(clearance) < CAMERA_WALL_CLEARANCE) continue;
      if (cameraBlocked(x, py, z, preset.target, pillars, blocking)) continue;
      best = [x, z];
      bestDistance = distance;
    }
  }
  if (!best) return preset;
  return { ...preset, position: [best[0], py, best[1]] };
}
