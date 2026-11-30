/**
 * Pillars of a scanned room (slice 45, docs/ROOM_SCAN.md): what can be drawn
 * of `room_shell.pillars`, with no three.js and no React in it, so the 3D view
 * and the 2D plan read the same pillars the same way.
 *
 * A pillar stands from its base (0, the floor, when it says none) to the
 * ceiling, unless it carries a height of its own. A box's heading is a raised
 * area's: degrees clockwise from across the room seen from above, its width
 * along it; turned in three.js by `-heading` about Y (as `roomShell.ts` turns a
 * raised area).
 */
import * as THREE from 'three';
import type { RoomShell, RoomShellPillar } from '../../../types';
import { boxHeading } from './raisedArea';

const UP = new THREE.Vector3(0, 1, 0);

/**
 * One matrix per pillar of one shape, for an InstancedMesh whose geometry is a
 * unit cylinder (radius 1) or a unit cube, each 1 high with its base at y 0.
 */
export function pillarMatrices(pillars: DrawnPillar[]): THREE.Matrix4[] {
  const turn = new THREE.Quaternion();
  return pillars.map((pillar) => {
    const high = pillar.top - pillar.bottom;
    const scale = pillar.shape === 'round'
      ? new THREE.Vector3(pillar.radius, high, pillar.radius)
      : new THREE.Vector3(2 * pillar.halfWidth, high, 2 * pillar.halfDepth);
    // Turned as a raised area is (roomShell.ts): clockwise seen from above is -Y in three.js.
    turn.setFromAxisAngle(UP, pillar.shape === 'box' ? -(pillar.heading * Math.PI) / 180 : 0);
    return new THREE.Matrix4().compose(new THREE.Vector3(pillar.x, pillar.bottom, pillar.z), turn, scale);
  });
}

const finite = (...values: unknown[]) => values.every((value) => typeof value === 'number' && Number.isFinite(value));

/** A pillar ready to draw: where it stands, how big it is, and from what height to what height. */
export interface DrawnPillar {
  index: number;
  name: string;
  shape: 'round' | 'box';
  x: number;
  z: number;
  /** Round: the radius. Box: half its width and half its depth. */
  radius: number;
  halfWidth: number;
  halfDepth: number;
  /** Degrees clockwise from across the room, seen from above; 0 for a round one. */
  heading: number;
  bottom: number;
  top: number;
}

/** The ceiling a pillar with no height of its own reaches. */
function ceilingOf(shell: RoomShell | null | undefined): number | null {
  const height = shell?.room?.height;
  return finite(height) && (height as number) > 0 ? (height as number) : null;
}

/** One pillar as it can be drawn, or null when a number it needs is missing or makes no sense. */
export function drawnPillar(pillar: RoomShellPillar | null | undefined, index: number, ceiling: number | null): DrawnPillar | null {
  if (!pillar || !finite(pillar.center_x, pillar.center_z)) return null;
  const bottom = finite(pillar.base_height) && (pillar.base_height as number) > 0 ? (pillar.base_height as number) : 0;
  const own = finite(pillar.height) && (pillar.height as number) > 0 ? bottom + (pillar.height as number) : null;
  const top = own ?? ceiling;
  if (top === null || top <= bottom) return null;
  const name = typeof pillar.name === 'string' && pillar.name.trim() ? pillar.name : `Pillar ${index + 1}`;
  const base = { index, name, x: pillar.center_x, z: pillar.center_z, bottom, top };
  if (pillar.shape === 'round') {
    if (!finite(pillar.radius) || (pillar.radius as number) <= 0) return null;
    const radius = pillar.radius as number;
    return { ...base, shape: 'round', radius, halfWidth: radius, halfDepth: radius, heading: 0 };
  }
  if (pillar.shape === 'box') {
    if (!finite(pillar.width, pillar.depth) || (pillar.width as number) <= 0 || (pillar.depth as number) <= 0) return null;
    const halfWidth = (pillar.width as number) / 2;
    const halfDepth = (pillar.depth as number) / 2;
    return {
      ...base, shape: 'box', radius: Math.hypot(halfWidth, halfDepth), halfWidth, halfDepth,
      heading: boxHeading(pillar),
    };
  }
  return null;
}

/** The pillars of a scanned room that can be drawn; none for a shell that is not a scan's, or has none. */
export function scanPillars(shell: RoomShell | null | undefined): DrawnPillar[] {
  if (!shell || shell.source !== 'scan' || !Array.isArray(shell.pillars)) return [];
  const ceiling = ceilingOf(shell);
  const drawn: DrawnPillar[] = [];
  shell.pillars.forEach((pillar, index) => {
    const one = drawnPillar(pillar, index, ceiling);
    if (one) drawn.push(one);
  });
  return drawn;
}

/** A box pillar's four corners on the plan, turned to its heading: [x, z] each, in order round it. */
export function pillarCorners(pillar: DrawnPillar): Array<[number, number]> {
  const radians = (pillar.heading * Math.PI) / 180;
  const cos = Math.cos(radians);
  const sin = Math.sin(radians);
  return ([[-1, -1], [1, -1], [1, 1], [-1, 1]] as const).map(([u, v]) => [
    pillar.x + u * pillar.halfWidth * cos - v * pillar.halfDepth * sin,
    pillar.z + u * pillar.halfWidth * sin + v * pillar.halfDepth * cos,
  ]);
}

/** Words for a tooltip: "Pillar 1: round, 0.5 m across, floor to ceiling (5 m)". */
export function pillarWords(pillar: DrawnPillar, ceiling?: number | null): string {
  const metres = (value: number) => `${Math.round(value * 100) / 100} m`;
  const size = pillar.shape === 'round'
    ? `round, ${metres(2 * pillar.radius)} across`
    : `a box ${metres(2 * pillar.halfWidth)} by ${metres(2 * pillar.halfDepth)}`
      + (pillar.heading ? `, turned ${Math.abs(pillar.heading)} degrees` : '');
  const toCeiling = ceiling !== undefined && ceiling !== null && Math.abs(pillar.top - ceiling) < 0.0005;
  const span = pillar.bottom === 0 && toCeiling
    ? `floor to ceiling (${metres(pillar.top)})`
    : `${metres(pillar.bottom)} to ${metres(pillar.top)} above the floor`;
  return `${pillar.name}: ${size}, ${span}`;
}
