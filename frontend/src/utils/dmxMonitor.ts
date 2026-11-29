// Types and pure helpers for the DMX output monitor. No React here, so the
// formatting and colouring can be tested on their own.

export interface MonitorFixture {
  index: number;
  id: string;
  name: string;
  fixture_type: string;
  mode: string | null;
  profile: string | null;
  start: number;
  end: number;
  span: number;
  overflow: boolean;
  overflow_channels: number;
}

export interface MonitorChannel {
  fixture: number;
  attribute: string;
  key: string | null;
  offset: number;
  also?: number[];
}

export interface MonitorPatch {
  fixtures: MonitorFixture[];
  channels: (MonitorChannel | null)[];
  conflicts: number[];
  patched_channels: number;
}

export interface MonitorFrame {
  universe: number;
  sent: boolean;
  values: number[];
  frame_count: number;
  fps: number;
  last_send_time: number | null;
  age_seconds: number | null;
  live: boolean;
}

export interface MonitorSnapshot extends MonitorFrame {
  connected: boolean;
  grand_master: number | null;
  blackout: boolean;
  rig_held_off_wire: boolean;
  patch: MonitorPatch;
}

export interface MonitorUniverseRow {
  universe: number;
  patched: boolean;
  fixtures: number;
  sent: boolean;
  live: boolean;
  fps: number;
  last_send_time: number | null;
  driven: boolean;
}

export interface MonitorUniverseList {
  universes: MonitorUniverseRow[];
  connected: boolean;
  rig_held_off_wire: boolean;
}

export type ValueFormat = 'decimal' | 'percent';

export const COLUMNS = 32;
export const ROWS = 16;
export const SLOTS = COLUMNS * ROWS;

/** A DMX byte the way the operator asked to read it. */
export function formatValue(value: number, format: ValueFormat): string {
  const v = Math.max(0, Math.min(255, Math.round(value || 0)));
  if (format === 'percent') return `${Math.round((v / 255) * 100)}`;
  return `${v}`;
}

/** Background for a cell: brighter for higher values, so a lit rig reads at a glance. */
export function valueShade(value: number): string {
  const v = Math.max(0, Math.min(255, value || 0));
  const alpha = v === 0 ? 0 : 0.12 + (v / 255) * 0.78;
  return `rgba(255, 196, 0, ${alpha.toFixed(3)})`;
}

/** A stable tint per fixture block, so neighbouring fixtures can be told apart. */
export function fixtureTint(index: number): string {
  const hue = (index * 137.508) % 360;
  return `hsl(${hue.toFixed(0)}, 70%, 55%)`;
}

/** One line saying who owns a channel, for hover and click. */
export function describeChannel(channel: number, patch: MonitorPatch | null): string {
  const cell = patch?.channels[channel - 1] ?? null;
  if (!cell) return `Ch ${channel}: not patched`;
  const fixture = patch!.fixtures[cell.fixture];
  const mode = fixture?.mode ? ` (${fixture.mode})` : '';
  let text = `Ch ${channel}: ${fixture?.name ?? '?'}${mode}, ${cell.attribute}`;
  if (cell.also?.length) {
    const others = cell.also.map((i) => patch!.fixtures[i]?.name ?? '?').join(', ');
    text += `. Also patched here: ${others}`;
  }
  return text;
}

/** Is this cell the first channel of its fixture's block (for an outline)? */
export function isBlockStart(channel: number, patch: MonitorPatch | null): boolean {
  const cell = patch?.channels[channel - 1];
  return !!cell && cell.offset === 1;
}
