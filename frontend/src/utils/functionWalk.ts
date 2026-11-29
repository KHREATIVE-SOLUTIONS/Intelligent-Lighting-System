// The fixture function walk: what the box sends, and the words the panel uses.
// Kept free of React so the wording can be tested. See docs/FUNCTION_WALK.md.

export type WalkResult = 'pass' | 'fail' | 'skip';
export type WalkOthers = 'dark' | 'current';
export type WalkStatus = 'running' | 'complete' | 'released';

export interface WalkFixtureInfo {
  fixture_id: number;
  label: string;
  universe: number;
  dmx_address: number;
  channel_count: number;
}

export interface WalkStepInfo {
  key: string;
  function: string;
  title: string;
  /** What the operator should see, in plain words. */
  expect: string;
  moving: boolean;
}

export interface WalkCurrentStep extends WalkStepInfo {
  index: number;
  count: number;
  result: WalkResult | null;
}

export interface WalkFixtureResults extends WalkFixtureInfo {
  steps: Array<WalkStepInfo & { result: WalkResult | null; note: string | null }>;
  left_out: Array<{ function: string; reason: string }>;
}

export interface WalkState {
  walk_id: string;
  rig_id: number;
  others: WalkOthers;
  status: WalkStatus;
  released_reason: string | null;
  holding: boolean;
  fixture_index: number;
  fixture_count: number;
  fixture: WalkFixtureInfo | null;
  step: WalkCurrentStep | null;
  position: number;
  total_steps: number;
  counts: Record<WalkResult, number>;
  results: WalkFixtureResults[];
  idle_timeout_s: number;
  idle_seconds_left: number | null;
}

export interface WalkPayload {
  rig_id: number;
  walk: WalkState | null;
  output_blocked_reason: string | null;
  idle_timeout_s: number;
  passed_over?: Array<{ fixture_id: number; label: string; reason: string }>;
  stopped?: boolean;
  summary?: WalkState | null;
}

export type WalkTarget = { fixtureId: number } | { group: string };

export const RESULT_LABEL: Record<WalkResult, string> = {
  pass: 'Pass',
  fail: 'Fail',
  skip: 'Skipped',
};

/** "Step 3 of 8" for the fixture, plus the fixture count in a group walk. */
export function progressLabel(walk: WalkState): string {
  if (walk.status === 'complete') return `All ${walk.total_steps} steps done`;
  const step = walk.step;
  const parts: string[] = [];
  if (step) parts.push(`Step ${step.index + 1} of ${step.count}`);
  if (walk.fixture_count > 1) parts.push(`light ${walk.fixture_index + 1} of ${walk.fixture_count}`);
  return parts.join(', ');
}

/** 0-100 across the whole walk. */
export function progressPercent(walk: WalkState): number {
  if (walk.total_steps <= 0) return 0;
  return Math.round((Math.min(walk.position, walk.total_steps) / walk.total_steps) * 100);
}

/** Why the walk let go, in words, or null while it is still running. */
export function releasedMessage(walk: WalkState | null): string | null {
  if (!walk || walk.status !== 'released') return null;
  switch (walk.released_reason) {
    case 'idle':
      return 'The walk let go of the light after two minutes with no answer. The show has it back.';
    case 'disconnected':
      return 'The connection to the box dropped, so the walk let go of the light.';
    case 'taken':
      return 'Another check took over the lights, so the walk stopped.';
    default:
      return 'The walk stopped and the light is back with the show.';
  }
}

/** The one-line summary at the end: "6 passed, 1 failed, 1 skipped". */
export function summaryLine(walk: WalkState): string {
  const { pass, fail, skip } = walk.counts;
  const unanswered = Math.max(0, walk.total_steps - pass - fail - skip);
  const parts = [`${pass} passed`, `${fail} failed`];
  if (skip) parts.push(`${skip} skipped`);
  if (unanswered) parts.push(`${unanswered} not answered`);
  return parts.join(', ');
}

/** Fixtures with at least one failed step, with the titles that failed. */
export function failedFunctions(walk: WalkState): Array<{ label: string; titles: string[] }> {
  return walk.results
    .map((f) => ({ label: f.label, titles: f.steps.filter((s) => s.result === 'fail').map((s) => s.title) }))
    .filter((f) => f.titles.length > 0);
}
