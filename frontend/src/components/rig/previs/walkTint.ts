/**
 * What a fixture's latest function walk says, in one word, and the colour the
 * 3D view's walk status overlay marks it with (docs/FUNCTION_WALK.md, From the
 * 3D view).
 *
 * Read from the walk summary (GET /function-walk/summary), the same rows the
 * handoff pack and readiness go by. Nothing here is drawn into a beam or sent
 * anywhere: the overlay only colours a marker around the housing.
 */
import type { WalkSummary } from '../../../utils/functionWalk';

export type WalkSummaryFixture = WalkSummary['fixtures'][number];

/**
 * - passed: walked for the patch as it is now, nothing failed.
 * - failed: a step failed.
 * - no_response: the operator said the light did nothing at all.
 * - skipped: walked, but every step was skipped, so it says nothing either way.
 * - not_walked: never walked (or not in the summary).
 * - stale: walked, then re-addressed or its mode changed: walk it again.
 */
export type FixtureWalkStatus = 'passed' | 'failed' | 'no_response' | 'skipped' | 'not_walked' | 'stale';

/** The status in plain words, for the fixture card and the legend. */
export const WALK_STATUS_WORDS: Record<FixtureWalkStatus, string> = {
  passed: 'Passed',
  failed: 'Failed',
  no_response: 'No response',
  skipped: 'Walked, every step skipped',
  not_walked: 'Not walked',
  stale: 'Stale: re-patched since the walk, walk it again',
};

/** Overlay colours: green, red, amber, grey; a stale walk is drawn dim (WALK_STALE_DIM). */
export const WALK_STATUS_COLOR: Record<FixtureWalkStatus, string> = {
  passed: '#43a047',
  failed: '#e53935',
  no_response: '#ffb300',
  skipped: '#9e9e9e',
  not_walked: '#9e9e9e',
  stale: '#9e9e9e',
};

/** How bright a stale walk's marker is next to a current one. */
export const WALK_STALE_DIM = 0.35;

/** The legend, in the order it is read. Skipped shares not walked's grey and is left out. */
export const WALK_LEGEND: FixtureWalkStatus[] = ['passed', 'failed', 'no_response', 'not_walked', 'stale'];

/**
 * One summary row's status. A row with no `outcome` (an older box) is read the
 * way walkSummaryLine reads it: walked, current, and what failed.
 */
export function walkStatusOf(row: WalkSummaryFixture | null | undefined): FixtureWalkStatus {
  if (!row || !row.walked) return 'not_walked';
  if (row.current === false || row.stale) return 'stale';
  switch (row.outcome) {
    case 'no response':
      return 'no_response';
    case 'fail':
      return 'failed';
    case 'pass':
      return 'passed';
    case 'skipped':
      return 'skipped';
    case 'not walked':
      return 'not_walked';
    default:
      if (row.no_response) return 'no_response';
      if ((row.failed ?? []).length > 0) return 'failed';
      return 'passed';
  }
}

/** Every fixture's status, by fixture id. A fixture not in the map is not walked. */
export function walkStatusMap(summary: WalkSummary | null | undefined): Map<number, FixtureWalkStatus> {
  const map = new Map<number, FixtureWalkStatus>();
  for (const row of summary?.fixtures ?? []) map.set(row.fixture_id, walkStatusOf(row));
  return map;
}

/**
 * The marker colour as linear-ish RGB in 0..1, ready for an instance colour
 * attribute. A stale walk is its grey, dimmed.
 */
export function walkTintRgb(status: FixtureWalkStatus): [number, number, number] {
  const hex = WALK_STATUS_COLOR[status];
  const n = parseInt(hex.slice(1), 16);
  const scale = status === 'stale' ? WALK_STALE_DIM : 1;
  return [((n >> 16) & 255) / 255 * scale, ((n >> 8) & 255) / 255 * scale, (n & 255) / 255 * scale];
}

/** Which fixes the fixture card offers for a status. */
export function walkFixesFor(status: FixtureWalkStatus): { findAddress: boolean; checkMode: boolean } {
  return {
    findAddress: status === 'failed' || status === 'no_response',
    checkMode: status === 'failed',
  };
}
