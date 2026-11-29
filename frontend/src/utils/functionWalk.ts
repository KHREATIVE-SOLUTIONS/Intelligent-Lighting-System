// The fixture function walk: what the box sends, and the words the panel uses.
// Kept free of React so the wording can be tested. See docs/FUNCTION_WALK.md.

/**
 * 'no_response': the light did not respond at all (wrong address, no DMX, no power). Given on one
 * step, it stands for the light's whole walk: its later steps are not asked. Not a fail.
 */
export type WalkResult = 'pass' | 'fail' | 'skip' | 'no_response';

/** Answers per result. `no_response` is absent from older boxes: read it as 0. */
export type WalkCounts = Record<'pass' | 'fail' | 'skip', number> & { no_response?: number };

/** The step a light was marked no response on, and the note. */
export interface WalkNoResponse {
  key: string;
  title: string;
  note: string | null;
}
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
  /** Set when this walk marked the light no response: its unanswered steps were not asked. */
  no_response?: WalkNoResponse | null;
}

/** "fixture": each light's steps in turn. "step": each step on every light that has it, at once. */
export type WalkOrder = 'fixture' | 'step';

/** One light in the step being shown. */
export interface WalkStageFixture extends WalkFixtureInfo {
  title: string;
  expect: string;
  result: WalkResult | null;
  note: string | null;
}

/** What is lit, and answered, at once. */
export interface WalkStage extends WalkStepInfo {
  index: number;
  count: number;
  fixtures: WalkStageFixture[];
}

export interface WalkState {
  walk_id: string;
  rig_id: number;
  others: WalkOthers;
  /** Absent from older boxes: read as "fixture". */
  order?: WalkOrder;
  retry?: boolean;
  stage?: WalkStage | null;
  stage_count?: number;
  status: WalkStatus;
  released_reason: string | null;
  holding: boolean;
  fixture_index: number;
  fixture_count: number;
  fixture: WalkFixtureInfo | null;
  step: WalkCurrentStep | null;
  position: number;
  total_steps: number;
  counts: WalkCounts;
  /** Lights marked no response in this walk. */
  no_response_fixtures?: number[];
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

export type WalkTarget =
  | { fixtureId: number }
  | { fixtureIds: number[] }
  | { group: string }
  | { wholeRig: true };

export interface WalkStartOptions {
  order?: WalkOrder;
  /** Only the steps that failed last time, on the lights that have a failure. */
  retryFailed?: boolean;
}

/** An answer for one named light in a step-by-step walk, overriding the step's answer. */
export interface WalkFixtureAnswer {
  fixture_id: number;
  result: WalkResult;
  note?: string | null;
}

/** GET /function-walk/summary: every light in the rig, from the saved walks. */
export interface WalkSummary {
  rig_id: number;
  rig_name: string;
  counts: WalkCounts;
  walked: number;
  with_failures: number[];
  fixtures: Array<{
    fixture_id: number;
    label: string;
    universe: number;
    dmx_address: number;
    mode: string | null;
    group: string | null;
    walked: boolean;
    walked_at: string | null;
    /** False once the light was re-addressed or its mode changed since the walk. */
    current: boolean;
    steps: Array<{ key: string; function: string | null; title: string; result: WalkResult | null; note: string | null }>;
    counts: WalkCounts;
    /** Failed functions that still count. Empty for a light marked no response. */
    failed: string[];
    /** no response, pass, fail, skipped (every step skipped) or not walked. Stale walks keep their outcome. */
    outcome?: 'pass' | 'fail' | 'skipped' | 'no response' | 'not walked';
    /** Walked before the light was re-patched: shown, but not counted. */
    stale?: boolean;
    no_response?: WalkNoResponse | null;
  }>;
  /** Lights in the rig. */
  total?: number;
  /** Lights whose walk, for the patch as it is now, failed a step. */
  failed_fixtures?: number;
  /** Lights whose walk, for the patch as it is now, says they did not respond. */
  no_response?: number;
  no_response_fixtures?: number[];
  not_walked?: number;
  stale?: number;
  /** "Walked X of Y, N failed, M not walked", or that no walk was done. */
  line?: string;
}

export const NO_WALK_LINE = 'No function walk was done on this rig.';

/** The walk summary line the handoff pack carries, worked out here if the backend gave none. */
export function walkSummaryLine(summary: WalkSummary): string {
  if (summary.line) return summary.line;
  const fixtures = summary.fixtures ?? [];
  if (!fixtures.some((f) => f.walked)) return NO_WALK_LINE;
  const walked = fixtures.filter((f) => f.walked && f.current);
  const gone = walked.filter((f) => f.outcome === 'no response').length;
  const failed = walked.filter((f) => f.outcome !== 'no response' && f.failed.length > 0).length;
  const notWalked = fixtures.filter((f) => !f.walked).length;
  const stale = fixtures.filter((f) => f.walked && !f.current).length;
  return `Walked ${walked.length} of ${fixtures.length}, ${failed} failed, ${gone} no response, ${notWalked} not walked`
    + (stale ? `, ${stale} stale (re-patched since the walk, walk again)` : '') + '.';
}

/** Whether the walk summary has something to look at before handing over: a failure, no response or a stale walk. */
export function walkNeedsAttention(summary: WalkSummary): boolean {
  const fixtures = summary.fixtures ?? [];
  return fixtures.some((f) => f.walked && (!f.current || f.failed.length > 0 || f.outcome === 'no response'));
}

/** The rig builder, opening the whole-rig function walk (the setup checklist links the same way). */
export const functionWalkPath = (rigId: number) => `/rigs/${rigId}/builder?walk=rig`;

/** True when the walk shows one step on several lights at once. */
export const isStepWalk = (walk: WalkState | null): boolean => walk?.order === 'step';

/** The light rows of the end-of-walk table: counts and what failed, with notes. */
export function summaryRows(walk: WalkState): Array<{
  fixture_id: number;
  label: string;
  address: string;
  pass: number;
  fail: number;
  skip: number;
  unanswered: number;
  failed: string[];
  /** The light did not respond: "No response" (with the note); its other steps were not asked. */
  noResponse: string | null;
}> {
  return walk.results.map((f) => {
    const count = (r: WalkResult) => f.steps.filter((s) => s.result === r).length;
    const gone = f.no_response ?? null;
    return {
      fixture_id: f.fixture_id,
      label: f.label,
      address: `${f.universe}.${f.dmx_address}`,
      pass: count('pass'),
      fail: count('fail'),
      skip: count('skip'),
      // A no response light's other steps were never asked, so they are not "not answered".
      unanswered: gone ? 0 : f.steps.filter((s) => !s.result).length,
      failed: f.steps.filter((s) => s.result === 'fail').map((s) => (s.note ? `${s.title} (${s.note})` : s.title)),
      noResponse: gone ? (gone.note ? `No response (${gone.note})` : 'No response') : null,
    };
  });
}

export const RESULT_LABEL: Record<WalkResult, string> = {
  pass: 'Pass',
  fail: 'Fail',
  skip: 'Skipped',
  no_response: 'No response',
};

/** "Step 3 of 8" for the fixture, plus the fixture count in a group walk. */
export function progressLabel(walk: WalkState): string {
  if (walk.status === 'complete') return `All ${walk.total_steps} steps done`;
  if (isStepWalk(walk) && walk.stage) {
    const lights = walk.stage.fixtures.length;
    return `Step ${walk.stage.index + 1} of ${walk.stage.count}, ${lights} light${lights === 1 ? '' : 's'} lit`;
  }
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

/** The one-line summary at the end: "6 passed, 1 failed, 1 skipped, 1 light no response". */
export function summaryLine(walk: WalkState): string {
  const { pass, fail, skip } = walk.counts;
  const noResponse = walk.counts.no_response ?? 0;
  const unanswered = Math.max(0, walk.total_steps - pass - fail - skip - noResponse);
  const parts = [`${pass} passed`, `${fail} failed`];
  if (skip) parts.push(`${skip} skipped`);
  if (noResponse) parts.push(`${noResponse} light${noResponse === 1 ? '' : 's'} no response`);
  if (unanswered) parts.push(`${unanswered} not answered`);
  return parts.join(', ');
}

/** Fixtures with at least one failed step, with the titles that failed. A no response light is not among them. */
export function failedFunctions(walk: WalkState): Array<{ label: string; titles: string[] }> {
  return failedFixtures(walk).map(({ label, titles }) => ({ label, titles }));
}

/** The same, with each fixture's id: the lights Check DMX mode (then Find address) is offered for. */
export function failedFixtures(walk: WalkState): Array<{ fixture_id: number; label: string; titles: string[] }> {
  return walk.results
    .filter((f) => !f.no_response)
    .map((f) => ({
      fixture_id: f.fixture_id,
      label: f.label,
      titles: f.steps.filter((s) => s.result === 'fail').map((s) => s.title),
    }))
    .filter((f) => f.titles.length > 0);
}

/** Lights this walk marked no response: Find address is offered first for them, then Check DMX mode. */
export function noResponseFixtures(walk: WalkState): Array<{ fixture_id: number; label: string; note: string | null }> {
  return walk.results
    .filter((f) => f.no_response)
    .map((f) => ({ fixture_id: f.fixture_id, label: f.label, note: f.no_response?.note ?? null }));
}

// ---------------------------------------------------------------------------
// Check DMX mode (GET/POST /rigs/{id}/function-walk/mode-check/...)
// ---------------------------------------------------------------------------

export interface ModeInfo {
  id: number;
  name: string;
  channel_count: number;
}

export interface ModeCollision {
  kind: 'overlap' | 'past_end';
  fixture_ids: number[];
  names: string[];
  message: string;
}

export interface ModeCandidate extends ModeInfo {
  score: number;
  likelihood: 'likely' | 'possible' | 'unlikely';
  /** One plain line: why this mode would (or would not) explain the failure. */
  reason: string;
  evidence: string[];
  collides: boolean;
  collisions: ModeCollision[];
  footprint: string;
}

export interface ModeCheck {
  rig_id: number;
  fixture_id: number;
  label: string;
  universe: number;
  dmx_address: number;
  current: ModeInfo | null;
  failed: Array<{ function: string; titles: string[] }>;
  next_fixture: { id: number; name: string | null; address: string } | null;
  /** Most likely first; a mode that would collide is last. */
  candidates: ModeCandidate[];
  message: string;
}

export interface ModeChangePlan {
  rig_id: number;
  dry_run: boolean;
  fixture_id: number;
  label: string;
  universe: number;
  dmx_address: number;
  before: (ModeInfo & { footprint: string }) | null;
  after: ModeInfo & { footprint: string };
  collisions: ModeCollision[];
  /** The change would collide, so it is refused. */
  refused: boolean;
  walk_goes_stale?: boolean;
  undo: { token: string; label: string } | null;
  message: string;
}

export interface ModeUndoResult {
  rig_id: number;
  restored: Array<{ id: number; name: string | null; from: { mode_id: number | null }; to: { mode_id: number | null } }>;
  message: string;
}

export const LIKELIHOOD_LABEL: Record<ModeCandidate['likelihood'], string> = {
  likely: 'Likely',
  possible: 'Possible',
  unlikely: 'Unlikely',
};

// ---------------------------------------------------------------------------
// Find address (POST /rigs/{id}/function-walk/address-find/...)
// ---------------------------------------------------------------------------

export type AddressCandidateKind =
  | 'off_by_one'
  | 'swapped_digits'
  | 'same_type_neighbour'
  | 'round_number'
  | 'other_universe'
  | 'free';

export interface AddressCandidate {
  universe: number;
  dmx_address: number;
  kind: AddressCandidateKind;
  likely: boolean;
  /** One plain line: why this address is worth trying. */
  reason: string;
  /** "1.002": universe counted from 1. */
  address_label: string;
  footprint: string;
}

export interface AddressSpot {
  universe: number;
  dmx_address: number;
  address_label: string;
  footprint: string;
}

export interface AddressFindState {
  find_id: string;
  rig_id: number;
  fixture_id: number;
  label: string;
  status: 'running' | 'released';
  released_reason: string | null;
  holding: boolean;
  patched: AddressSpot;
  channel_count: number;
  index: number;
  count: number;
  likely_count: number;
  candidate: AddressCandidate | null;
  chosen: AddressCandidate | null;
  idle_timeout_s: number;
  idle_seconds_left: number | null;
}

export interface AddressChangePlan {
  rig_id: number;
  dry_run: boolean;
  fixture_id: number;
  label: string;
  channel_count: number;
  before: AddressSpot;
  after: AddressSpot;
  collisions: ModeCollision[];
  /** Would collide, or the address is locked: refused. */
  refused: boolean;
  locked: boolean;
  walk_goes_stale: boolean;
  undo: { token: string; label: string } | null;
  message: string;
}

export interface AddressFindPayload {
  rig_id: number;
  find: AddressFindState | null;
  output_blocked_reason: string | null;
  idle_timeout_s: number;
  stopped?: boolean;
  /** Only from "That one lit": the change it would take (nothing written yet). */
  plan?: AddressChangePlan;
}

export interface AddressUndoResult {
  rig_id: number;
  restored: Array<{
    id: number;
    name: string | null;
    from: { universe: number; dmx_address: number };
    to: { universe: number; dmx_address: number };
  }>;
  message: string;
}

export const ADDRESS_KIND_LABEL: Record<AddressCandidateKind, string> = {
  off_by_one: 'Off by one',
  swapped_digits: 'Digits swapped',
  same_type_neighbour: 'Next to its twin',
  round_number: 'Round number',
  other_universe: 'Other universe',
  free: 'Free address',
};

/** Why Find address let go of the light, in plain words; null while it holds it. */
export const addressReleasedMessage = (find: AddressFindState | null): string | null => {
  if (!find || find.holding) return null;
  switch (find.released_reason) {
    case 'idle':
      return 'The light was let go after two minutes with nothing pressed. Start again to carry on.';
    case 'taken':
      return 'Another test took over the lights, so this one was let go.';
    case 'found':
      return null;
    case 'disconnected':
      return 'The connection was lost, so the light was let go.';
    default:
      return 'Find address has stopped and the light is back with the show.';
  }
};
