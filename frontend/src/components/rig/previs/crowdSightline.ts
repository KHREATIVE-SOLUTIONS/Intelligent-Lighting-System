/**
 * What the audience cannot see past the pillars (slice 49, docs/ROOM_SCAN.md),
 * with no three.js and no React in it. Read only: it moves nothing.
 *
 * The crowd floor is the open floor the scanned room's crowd stands on
 * (`openFloorCells`: off the stage, risers and booth, clear of the walls),
 * one point in the middle of each square of its grid, less any square
 * inside a pillar. From eye height at each, a straight line is drawn to
 * the DJ's head at the booth (`placeScanBooth`), or, in a room with no
 * booth where the booth is a guess on the first stage, to the stage there.
 * The share of the points whose line meets a pillar first
 * (`firstPillarHit`, the beams' own ray test, so a short pillar is seen
 * over) is the answer.
 *
 * Worked out from the stored room alone, as the crowd is: no fixture, and
 * none of the view's own inventions for a room that is not a scan's.
 */
import type { RoomShell } from '../../../types';
import { firstPillarHit } from './pillarOcclusion';
import { pillarAt, scanPillars } from './pillars';
import { scanRisers } from './roomShell';
import { boxFloor, openFloorCells, placeScanBooth } from './scanFloor';
import type { OutlinePoint } from './outline';

/** Eye height of somebody standing on the floor. */
export const EYE_HEIGHT = 1.6;
/** Head height of the DJ above where they stand, and of a performer above the stage's top. */
export const HEAD_HEIGHT = 1.6;
const REACHES = 1e-6;

export interface CrowdSightline {
  /** 0 to 1: the share of the crowd floor whose view is cut by a pillar. */
  share: number;
  /** What it looks at: the marked or scanned booth, or the stage where the booth is only a guess on it. */
  looksAt: 'booth' | 'stage';
  /** How many points of the floor were asked. */
  points: number;
}

function floorOf(shell: RoomShell): OutlinePoint[] | null {
  const room = shell.room;
  const outline = (room as { outline?: OutlinePoint[] } | undefined)?.outline;
  if (Array.isArray(outline) && outline.length >= 3) return outline;
  if (!room || !(room.width > 0) || !(room.depth > 0)) return null;
  return boxFloor(-room.width / 2, room.width / 2, -room.depth / 2, room.depth / 2);
}

/**
 * The share of the crowd floor that cannot see the booth (or the stage) past
 * the pillars; null for a room with no pillars, no booth or stage to look
 * at, or no open floor.
 */
export function crowdSightline(shell: RoomShell | null | undefined): CrowdSightline | null {
  if (!shell) return null;
  const pillars = scanPillars(shell);
  if (pillars.length === 0) return null;
  const outline = floorOf(shell);
  if (!outline) return null;
  const risers = scanRisers(shell);
  const booth = placeScanBooth(outline, risers);
  if (!booth) return null;
  const looksAt: CrowdSightline['looksAt'] = booth.source === 'guess' ? 'stage' : 'booth';
  const target = booth.dj
    ? { x: booth.dj.x, y: booth.dj.y + HEAD_HEIGHT, z: booth.dj.z }
    : { x: booth.x, y: booth.baseY + HEAD_HEIGHT, z: booth.z };

  const direction = { x: 0, y: 0, z: 0 };
  let asked = 0;
  let cut = 0;
  for (const cell of openFloorCells(outline, risers, booth).cells) {
    // Nobody stands inside a pillar.
    if (pillarAt(cell.x, cell.z, pillars, 0)) continue;
    asked += 1;
    const dx = target.x - cell.x;
    const dy = target.y - EYE_HEIGHT;
    const dz = target.z - cell.z;
    const length = Math.hypot(dx, dy, dz);
    if (!(length > 0)) continue;
    direction.x = dx / length;
    direction.y = dy / length;
    direction.z = dz / length;
    if (firstPillarHit(cell.x, EYE_HEIGHT, cell.z, direction, length, pillars) < length - REACHES) cut += 1;
  }
  if (asked === 0) return null;
  return { share: cut / asked, looksAt, points: asked };
}

/** "12 percent of the crowd floor cannot see the booth past pillars". */
export function crowdSightlineWords(sightline: CrowdSightline): string {
  const percent = Math.round(sightline.share * 100);
  // Never "0 percent" for a view that is cut somewhere, nor "100" for one seen from somewhere.
  const shown = sightline.share > 0 && percent === 0 ? 'Under 1'
    : sightline.share < 1 && percent === 100 ? 'Over 99' : String(percent);
  return `${shown} percent of the crowd floor cannot see the ${sightline.looksAt} past pillars`;
}
