/**
 * Adding and deleting a pillar in Edit Room (slice 45, docs/ROOM_SCAN.md):
 * the Add pillar form as typed, what it sends, and the paths. No React.
 *
 * The server holds the limits (services/room_scan/pillars.py) and refuses a
 * pillar outside the walls; this only catches what cannot be sent at all, and
 * the plainest range mistakes, so the button can say why before a round trip.
 */
import type { RoomShellPillar } from '../types';

export const PILLAR_LIMITS = { radiusMin: 0.05, radiusMax: 1.5, sideMin: 0.1, sideMax: 3 } as const;

/** The Add pillar form: text, as typed. Only the sizes of the chosen shape are read. */
export interface PillarDraft {
  shape: 'round' | 'box';
  name: string;
  x: string;
  z: string;
  radius: string;
  width: string;
  depth: string;
  heading_deg: string;
}

/** What is sent to add a pillar. No height: it reaches the ceiling. */
export interface PillarAdd {
  shape: 'round' | 'box';
  name?: string;
  center_x: number;
  center_z: number;
  radius?: number;
  width?: number;
  depth?: number;
  heading_deg?: number;
}

export function newPillarDraft(shape: 'round' | 'box' = 'round'): PillarDraft {
  return { shape, name: '', x: '0', z: '0', radius: '0.25', width: '0.5', depth: '0.5', heading_deg: '0' };
}

function typed(text: string): number | null {
  const trimmed = text.trim();
  if (trimmed === '') return null;
  const value = Number(trimmed);
  return Number.isFinite(value) ? value : null;
}

/** What the form would add, or the first problem with it. */
export function readNewPillar(draft: PillarDraft): { body: PillarAdd | null; problem: string | null } {
  const refuse = (problem: string) => ({ body: null, problem });
  const x = typed(draft.x);
  if (x === null) return refuse('Across must be a number of metres, such as -1.5.');
  const z = typed(draft.z);
  if (z === null) return refuse('Depth must be a number of metres, such as -1.5.');
  const body: PillarAdd = { shape: draft.shape, center_x: x, center_z: z };
  const name = draft.name.split(/\s+/).filter(Boolean).join(' ');
  if (name) body.name = name;
  const inRange = (label: string, value: number | null, least: number, most: number) =>
    value === null || value < least || value > most ? `${label} must be between ${least} m and ${most} m.` : null;
  if (draft.shape === 'round') {
    const radius = typed(draft.radius);
    const problem = inRange('Radius', radius, PILLAR_LIMITS.radiusMin, PILLAR_LIMITS.radiusMax);
    if (problem) return refuse(problem);
    body.radius = radius!;
  } else {
    for (const [key, label] of [['width', 'Width'], ['depth', 'Thickness']] as const) {
      const value = typed(draft[key]);
      const problem = inRange(label, value, PILLAR_LIMITS.sideMin, PILLAR_LIMITS.sideMax);
      if (problem) return refuse(problem);
      body[key] = value!;
    }
    const heading = draft.heading_deg.trim() === '' ? 0 : typed(draft.heading_deg);
    if (heading === null || Math.abs(heading) > 360) return refuse('Heading must be a number of degrees, -360 to 360.');
    if (heading !== 0) body.heading_deg = heading;
  }
  return { body, problem: null };
}

export function pillarListPath(rigId: number): string {
  return `/rigs/${rigId}/room-shell/pillars`;
}

export function pillarPath(rigId: number, index: number): string {
  return `${pillarListPath(rigId)}/${index}`;
}

/** A pillar's row in the list: "Pillar 1 · round, 0.5 m across" or "... · box 0.6 × 0.4 m". */
export function pillarRowText(pillar: RoomShellPillar, index: number): string {
  const name = pillar.name?.trim() || `Pillar ${index + 1}`;
  const round = (value: number | undefined) => (typeof value === 'number' ? Math.round(value * 100) / 100 : '?');
  const size = pillar.shape === 'round'
    ? `round, ${round(typeof pillar.radius === 'number' ? pillar.radius * 2 : undefined)} m across`
    : `box ${round(pillar.width)} × ${round(pillar.depth)} m`;
  return `${name} · ${size}${pillar.added_by_hand ? ' (added by hand)' : ''}`;
}
