/**
 * Keeping placed fixtures out of a room's pillars (slice 47, docs/ROOM_SCAN.md).
 *
 * Every way the editor puts a fixture somewhere (a drag or nudge let go on the
 * 2D plan, a drop or a key in the 3D view, Lay on truss, Mirror, Space evenly,
 * a palette drop) asks this once, when the place is final: never while a drag
 * is under way, and never for an undo or redo, which put back exactly what was.
 *
 * A fixture is in a pillar when its place on the plan is inside the pillar's
 * footprint grown by `PILLAR_CLEARANCE` and its height is between the
 * pillar's base and top (the server's rule, `pillar_holding`). It is slid to
 * the nearest place clear of every pillar that the caller allows (inside the
 * walls), to the millimetre. A place already clear is left as it is, so doing
 * it again moves nothing.
 *
 * Numbers and words only: no React and no drawing.
 */
import type { Rig } from '../../types';
import { clampPosition, positionLimits } from './previs/fixtureDrag';
import type { Point3 } from './previs/fixtureDrag';
import { clearOfPillars, pillarAt, pillarsAtHeight, PILLAR_CLEARANCE, scanPillars } from './previs/pillars';
import type { DrawnPillar } from './previs/pillars';
import { holdOnPlan, insideWalls, roomPlan } from './roomPlan2d';
import type { PlanWalls } from './roomPlan2d';
import type { PlanMove } from './rowMove2d';

const roundMm = (value: number) => Math.round(value * 1000) / 1000 + 0;

export type AllowedPlace = (x: number, z: number) => boolean;

/** Where a place lands clear of the pillars: as it was with no `pillar`, slid with one, or left (`clear` false). */
export interface PillarPlace {
  x: number;
  z: number;
  pillar?: string;
  clear: boolean;
}

/** One fixture's place at height `y`, kept out of the pillars inside what `allowed` lets it go to. */
export function placeClearOfPillars(
  x: number, y: number, z: number, pillars: readonly DrawnPillar[], allowed?: AllowedPlace,
): PillarPlace {
  if (pillars.length === 0) return { x, z, clear: true };
  const standing = pillarsAtHeight(pillars, y);
  if (!pillarAt(x, z, standing)) return { x, z, clear: true };
  const out = clearOfPillars(x, z, standing, PILLAR_CLEARANCE, allowed && ((px, pz) => {
    // Asked as it will be stored: to the millimetre.
    const rx = roundMm(px);
    const rz = roundMm(pz);
    return allowed(rx, rz) && !pillarAt(rx, rz, standing);
  }));
  if (!out) return { x, z, clear: true };
  if (!out.clear) return { x, z, pillar: out.pillar.name, clear: false };
  return { x: roundMm(out.x), z: roundMm(out.z), pillar: out.pillar.name, clear: true };
}

/**
 * What the 2D plan lets a place be: inside the scanned room's walls, and where
 * a drag there would be held to (`holdOnPlan`) without being moved.
 */
export function planAllows(
  walls: PlanWalls | null | undefined, stageWidth: number, stageDepth: number,
): AllowedPlace {
  return (x, z) => {
    if (walls && !insideWalls(walls, x, z)) return false;
    const held = holdOnPlan(x, z, stageWidth, stageDepth, walls);
    return Math.abs(held.x - x) < 1e-9 && Math.abs(held.z - z) < 1e-9;
  };
}

type Placed = { id: number; position_x: number; position_y: number; position_z: number; name?: string | null };

/** What keeping a set of moves out of the pillars did: the moves as they now are, and who was slid or left. */
export interface PillarSlide {
  moves: PlanMove[];
  /** Fixtures moved clear of a pillar, each with its pillar: only those whose stored place changes. */
  slid: Array<{ id: number; pillar: string }>;
  /** Fixtures left inside a pillar, with no clear place allowed. */
  stuck: Array<{ id: number; pillar: string }>;
}

/**
 * A set of moves, each one's end kept out of the pillars. A fixture is named
 * as slid only where where it ends differs from where it stands now, so a
 * row laid twice, or a drag let go where the last one already slid it, names
 * nothing the second time.
 */
export function keepMovesClearOfPillars(
  moves: readonly PlanMove[], fixtures: readonly Placed[], pillars: readonly DrawnPillar[], allowed?: AllowedPlace,
): PillarSlide {
  if (pillars.length === 0) return { moves: [...moves], slid: [], stuck: [] };
  const byId = new Map(fixtures.map((fixture) => [fixture.id, fixture]));
  const slid: PillarSlide['slid'] = [];
  const stuck: PillarSlide['stuck'] = [];
  const next = moves.map((move) => {
    const fixture = byId.get(move.id);
    const y = move.y ?? fixture?.position_y ?? 0;
    const place = placeClearOfPillars(move.x, y, move.z, pillars, allowed);
    if (!place.pillar) return move;
    if (!place.clear) {
      stuck.push({ id: move.id, pillar: place.pillar });
      return move;
    }
    const moved = !fixture || fixture.position_x !== place.x || fixture.position_z !== place.z;
    if (moved) slid.push({ id: move.id, pillar: place.pillar });
    return { ...move, x: place.x, z: place.z };
  });
  return { moves: next, slid, stuck };
}

/** The moves that put each fixture in `ids` where it now stands: a drag already made, to be checked. */
export function standingMoves(fixtures: readonly Placed[], ids: Iterable<number>): PlanMove[] {
  const wanted = new Set(ids);
  return fixtures
    .filter((fixture) => wanted.has(fixture.id))
    .map((fixture) => ({ id: fixture.id, x: fixture.position_x, z: fixture.position_z }));
}

/**
 * The 3D view's drop or nudge (`moveFixture`), kept out of the pillars: inside
 * the scanned room's walls, where the drag's own limits (`clampPosition`)
 * would not move it. The server asks the same of the position route, so a
 * place cleared here is stored as it is.
 */
export function dropClearOfPillars(
  rig: Pick<Rig, 'stage_width' | 'stage_depth' | 'stage_height' | 'room_shell'>, at: Point3,
): PillarPlace {
  const pillars = scanPillars(rig.room_shell);
  if (pillars.length === 0) return { x: at.x, z: at.z, clear: true };
  const walls = roomPlan(rig.room_shell)?.walls ?? null;
  const limits = positionLimits(rig);
  return placeClearOfPillars(at.x, at.y, at.z, pillars, (x, z) => {
    if (walls && !insideWalls(walls, x, z)) return false;
    const held = clampPosition({ x, y: at.y, z }, limits);
    return Math.abs(held.x - x) < 1e-9 && Math.abs(held.z - z) < 1e-9;
  });
}

/**
 * A place typed into the properties panel, settled once its field is left
 * (slice 48): never while it is being typed, so a number half written is never
 * moved. The 2D plan's own rule (`planAllows`), so the panel, the plan and a
 * drag agree. The server slides a typed place too (PUT .../fixtures/{id}), and
 * one cleared here is already clear, so it is stored as it is.
 */
export function typedPlaceClearOfPillars(
  rig: Pick<Rig, 'stage_width' | 'stage_depth' | 'room_shell'>, fixture: Placed,
): PillarPlace {
  const { position_x: x, position_y: y, position_z: z } = fixture;
  if (![x, y, z].every(Number.isFinite)) return { x, z, clear: true };
  return placeClearOfPillars(
    x, y, z, scanPillars(rig.room_shell),
    planAllows(roomPlan(rig.room_shell)?.walls ?? null, rig.stage_width, rig.stage_depth),
  );
}

/** " Moved clear of Pillar 1." after the 3D view's own words, or nothing. */
export function dropPillarWords(place: PillarPlace): string {
  if (!place.pillar) return '';
  return place.clear
    ? ` Moved clear of ${place.pillar}.`
    : ` It is inside ${place.pillar}: there is no clear place inside the walls.`;
}

/**
 * What the server did to fixtures a truss or raised area carried into a
 * pillar, from its `fixtures_moved` (each slid one has `clear_of`, each left
 * one `inside_pillar`): " Moved clear of Pillar 1." and the like, or ''.
 * Edit Room writes its own words for the edit, so this is added after them.
 */
export function carriedPillarText(moves: unknown): string {
  if (!Array.isArray(moves)) return '';
  const slid: PillarSlide['slid'] = [];
  const stuck: PillarSlide['stuck'] = [];
  moves.forEach((move, index) => {
    if (!move || typeof move !== 'object') return;
    const { clear_of: clearOf, inside_pillar: inside } = move as { clear_of?: unknown; inside_pillar?: unknown };
    if (typeof clearOf === 'string' && clearOf) slid.push({ id: index, pillar: clearOf });
    else if (typeof inside === 'string' && inside) stuck.push({ id: index, pillar: inside });
  });
  const text = pillarSlideText({ slid, stuck });
  return text ? ` ${text}` : '';
}

const names = (list: string[]) => {
  const unique = [...new Set(list)];
  return unique.length <= 1 ? unique.join('') : `${unique.slice(0, -1).join(', ')} and ${unique[unique.length - 1]}`;
};

/**
 * The short notice for a slide: "Moved clear of Pillar 1." for one fixture,
 * "3 fixtures moved clear of Pillar 1 and Pillar 2." for more, and a line for
 * any left inside one. Empty when nothing was slid or left.
 */
export function pillarSlideText(slide: Pick<PillarSlide, 'slid' | 'stuck'>): string {
  const words: string[] = [];
  if (slide.slid.length === 1) words.push(`Moved clear of ${slide.slid[0].pillar}.`);
  else if (slide.slid.length > 1) {
    words.push(`${slide.slid.length} fixtures moved clear of ${names(slide.slid.map((entry) => entry.pillar))}.`);
  }
  if (slide.stuck.length > 0) {
    const count = slide.stuck.length === 1 ? '1 fixture is' : `${slide.stuck.length} fixtures are`;
    words.push(
      `${count} still inside ${names(slide.stuck.map((entry) => entry.pillar))}: `
      + 'there is no clear place inside the walls.',
    );
  }
  return words.join(' ');
}
