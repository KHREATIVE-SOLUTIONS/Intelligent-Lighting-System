/**
 * The room the camera tour moves in, read from what the 3D view draws.
 *
 * The visualizer's Scene builds the venue once (layout.ts buildVenue: walls,
 * ceiling, booth, truss) and the room shell adds a dome, a balcony, risers and
 * LED walls. Scene hands those to the tour through SceneRoomContext, and this
 * file turns them into the plain TourRoom of tourViews.ts, so the tour's walls
 * are exactly the drawn ones.
 *
 * Only a rig with a room shell, drawn with the venue on, gets one: every other
 * rig keeps the fixture-based views.
 */
import { createContext } from 'react';
import type { RoomShell, RoomShellBox } from '../../types';
import type { ClubLayout, TrussRow } from '../rig/previs/layout';
import type { OutlinePoint } from '../rig/previs/outline';
import { outlineClearance } from '../rig/previs/outline';
import type { ScanBooth } from '../rig/previs/scanFloor';
import { boxRoom, rigTourBounds, roomTourViews, tourCruise, tourViews } from './tourViews';
import type { TourBooth, TourFixture, TourRing, TourRoom, TourSolid, TourView } from './tourViews';

/** What the scene draws the room from. */
export interface SceneRoom {
  layout: ClubLayout;
  /** The floor outline of a room that is not a box; null for a box. */
  outline: OutlinePoint[] | null;
  shell: RoomShell;
  /** A scanned room is drawn with its own booth (`scanBooth`), not the made-up one. */
  scanned: boolean;
  scanBooth: ScanBooth | null;
  trussRows: TrussRow[];
}

/** Provided round the scene's extras (the camera tour) when the venue is drawn with a room shell. */
export const SceneRoomContext = createContext<SceneRoom | null>(null);

/** How tall the speaker stacks either side of the made-up booth are drawn, near enough. */
const SPEAKER_TOP = 2.2;
/** A DJ standing at the decks, near enough. */
const DJ_HALF_WIDTH = 0.35;
const DJ_HALF_DEPTH = 0.3;
const DJ_TALL = 1.9;
/** The space kept round each fixture. */
const FIXTURE_HALF = 0.35;

const finite = (...values: unknown[]) => values.every((v) => typeof v === 'number' && Number.isFinite(v));

/** A shell box, square to the room; one at a heading is taken as the square round it. */
function shellBox(shape: RoomShellBox | null | undefined): TourSolid | null {
  if (!shape || !finite(shape.center_x, shape.center_z, shape.width, shape.depth, shape.height)) return null;
  if (!(shape.width > 0 && shape.depth > 0 && shape.height > 0)) return null;
  const base = typeof shape.base_height === 'number' && Number.isFinite(shape.base_height) ? shape.base_height : 0;
  const turned = typeof shape.heading_deg === 'number' && shape.heading_deg % 180 !== 0;
  const halfX = turned ? Math.hypot(shape.width, shape.depth) / 2 : shape.width / 2;
  const halfZ = turned ? halfX : shape.depth / 2;
  return {
    min: [shape.center_x - halfX, base, shape.center_z - halfZ],
    max: [shape.center_x + halfX, base + shape.height, shape.center_z + halfZ],
  };
}

export function tourRoomFromScene(scene: SceneRoom, fixtures: TourFixture[]): TourRoom {
  const { layout, outline, shell } = scene;
  const solids: TourSolid[] = [];
  const rings: TourRing[] = [];
  let booth: TourBooth | null = null;

  if (!scene.scanned) {
    // The booth the view makes up: against the upstage wall, the DJ behind the desk.
    const b = layout.booth;
    solids.push({ min: [-b.width / 2, 0, layout.backZ], max: [b.width / 2, b.deskTopY, b.fasciaZ] });
    solids.push({
      min: [-DJ_HALF_WIDTH, b.riserHeight, b.djZ - DJ_HALF_DEPTH],
      max: [DJ_HALF_WIDTH, b.riserHeight + DJ_TALL, b.djZ + DJ_HALF_DEPTH],
    });
    const s = layout.speakers;
    if (s.present) {
      for (const x of [-s.x, s.x]) {
        solids.push({ min: [x - s.width / 2, 0, s.z - s.depth / 2], max: [x + s.width / 2, SPEAKER_TOP, s.z + s.depth / 2] });
      }
    }
    booth = { x: 0, z: b.fasciaZ, faceX: 0, faceZ: 1, width: b.width, deskTopY: b.deskTopY, baseY: b.riserHeight };
  } else if (scene.scanBooth) {
    const b = scene.scanBooth;
    if (b.dj) {
      solids.push({
        min: [b.dj.x - DJ_HALF_WIDTH, b.dj.y, b.dj.z - DJ_HALF_WIDTH],
        max: [b.dj.x + DJ_HALF_WIDTH, b.dj.y + DJ_TALL, b.dj.z + DJ_HALF_WIDTH],
      });
    }
    booth = { x: b.x, z: b.z, faceX: b.faceX, faceZ: b.faceZ, width: b.width, deskTopY: b.deskTopY, baseY: b.baseY };
  }

  for (const shape of [
    shell.dj_booth, shell.rear_stage, ...(shell.led_walls ?? []), ...(shell.risers ?? []),
  ]) {
    const solid = shellBox(shape);
    if (solid) solids.push(solid);
  }

  const balcony = shell.balcony;
  if (balcony && finite(
    balcony.center_x, balcony.center_z, balcony.inner_radius, balcony.outer_radius,
    balcony.soffit_height, balcony.deck_height, balcony.start_deg, balcony.end_deg,
  ) && balcony.outer_radius > balcony.inner_radius) {
    rings.push({
      centerX: balcony.center_x,
      centerZ: balcony.center_z,
      inner: balcony.inner_radius,
      outer: balcony.outer_radius,
      yMin: balcony.soffit_height,
      // The upstand along its inner edge (roomShell.ts buildBalcony) is under a metre over the deck.
      yMax: balcony.deck_height + 0.95,
      startDeg: balcony.start_deg,
      endDeg: balcony.end_deg,
    });
  }

  // Truss and fixtures: never stood in, but seen past.
  for (const row of scene.trussRows) {
    solids.push({
      min: [row.xMin, row.chordY, row.z - 0.2],
      max: [row.xMax, row.chordY + 0.3, row.z + 0.2],
      blocksSight: false,
      truss: true,
    });
  }
  for (const f of fixtures) {
    if (!finite(f.position_x, f.position_y, f.position_z)) continue;
    solids.push({
      min: [f.position_x - FIXTURE_HALF, f.position_y - FIXTURE_HALF, f.position_z - FIXTURE_HALF],
      max: [f.position_x + FIXTURE_HALF, f.position_y + FIXTURE_HALF, f.position_z + FIXTURE_HALF],
      blocksSight: false,
    });
  }

  const dome = shell.dome && finite(
    shell.dome.radius, shell.dome.center_x, shell.dome.center_z, shell.dome.rim_height, shell.dome.apex_height,
  ) && shell.dome.radius > 0 && shell.dome.apex_height > shell.dome.rim_height ? shell.dome : null;

  const room = boxRoom(
    { xMin: -layout.wallX, xMax: layout.wallX, zMin: layout.backZ, zMax: layout.houseZ, ceiling: layout.ceilingY },
    dome,
    { solids, rings, booth },
  );
  if (outline && outline.length >= 3) {
    // A room that is not a box: its walls are the outline's.
    room.clearance = (x, z) => outlineClearance(outline, x, z);
  }
  return room;
}

/**
 * The tour for a rig: its views, and the room (null for none) and lift height
 * the way in from the live camera is planned with (planTourEntry).
 */
export interface TourPlan {
  views: TourView[];
  room: TourRoom | null;
  cruise: number;
}

export function tourPlanFor(sceneRoom: SceneRoom | null, fixtures: TourFixture[]): TourPlan {
  const { rig, movers } = rigTourBounds(fixtures);
  const fromFixtures = tourViews(rig, movers);
  const cruise = tourCruise(movers);
  if (!sceneRoom) return { views: fromFixtures, room: null, cruise };
  const room = tourRoomFromScene(sceneRoom, fixtures);
  return { views: roomTourViews(room, rig, movers, fromFixtures), room, cruise };
}

/**
 * The tour's five views for a rig: from the room when the scene draws one
 * (`sceneRoom`), from the fixtures alone when it does not.
 */
export function tourViewsFor(sceneRoom: SceneRoom | null, fixtures: TourFixture[]): TourView[] {
  return tourPlanFor(sceneRoom, fixtures).views;
}
