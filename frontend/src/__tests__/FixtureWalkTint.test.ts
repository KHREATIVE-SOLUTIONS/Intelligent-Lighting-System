import { describe, expect, it } from 'vitest';
import {
  WALK_LEGEND,
  WALK_STALE_DIM,
  WALK_STATUS_WORDS,
  walkFixesFor,
  walkStatusMap,
  walkStatusOf,
  walkTintRgb,
  type WalkSummaryFixture,
} from '../components/rig/previs/walkTint';
import { pickFixture, isClick } from '../components/rig/previs/fixturePick';

const row = (over: Partial<WalkSummaryFixture>): WalkSummaryFixture => ({
  fixture_id: 1,
  label: 'Spot 1',
  universe: 0,
  dmx_address: 1,
  mode: '16ch',
  group: null,
  walked: true,
  walked_at: '2026-11-28T20:00:00Z',
  current: true,
  steps: [],
  counts: { pass: 0, fail: 0, skip: 0 },
  failed: [],
  ...over,
});

describe('walkStatusOf', () => {
  it('reads each outcome', () => {
    expect(walkStatusOf(row({ outcome: 'pass' }))).toBe('passed');
    expect(walkStatusOf(row({ outcome: 'fail', failed: ['Dimmer'] }))).toBe('failed');
    expect(walkStatusOf(row({ outcome: 'no response' }))).toBe('no_response');
    expect(walkStatusOf(row({ outcome: 'skipped' }))).toBe('skipped');
    expect(walkStatusOf(row({ walked: false, outcome: 'not walked' }))).toBe('not_walked');
  });

  it('calls a fixture missing from the summary not walked', () => {
    expect(walkStatusOf(undefined)).toBe('not_walked');
    expect(walkStatusOf(null)).toBe('not_walked');
  });

  it('calls a walk from before a re-patch stale, whatever it found', () => {
    expect(walkStatusOf(row({ outcome: 'fail', failed: ['Pan'], current: false, stale: true }))).toBe('stale');
    expect(walkStatusOf(row({ outcome: 'pass', current: false }))).toBe('stale');
    expect(walkStatusOf(row({ outcome: 'no response', stale: true }))).toBe('stale');
  });

  it('falls back to walked, current and failed when the box gives no outcome', () => {
    expect(walkStatusOf(row({ failed: [] }))).toBe('passed');
    expect(walkStatusOf(row({ failed: ['Gobo'] }))).toBe('failed');
    expect(walkStatusOf(row({ no_response: { key: 'dimmer', title: 'Dimmer', note: null } }))).toBe('no_response');
    expect(walkStatusOf(row({ walked: false }))).toBe('not_walked');
  });

  it('maps a whole summary by fixture id', () => {
    const map = walkStatusMap({
      rig_id: 1, rig_name: 'R', counts: {} as never, walked: 2, with_failures: [2],
      fixtures: [row({ fixture_id: 1, outcome: 'pass' }), row({ fixture_id: 2, outcome: 'fail', failed: ['Tilt'] })],
    });
    expect(map.get(1)).toBe('passed');
    expect(map.get(2)).toBe('failed');
    expect(map.get(3)).toBeUndefined();
    expect(walkStatusMap(null).size).toBe(0);
  });
});

describe('overlay colours', () => {
  it('is green, red, amber and grey, with stale dim', () => {
    const [pr, pg, pb] = walkTintRgb('passed');
    expect(pg).toBeGreaterThan(pr);
    expect(pg).toBeGreaterThan(pb);
    const [fr, fg, fb] = walkTintRgb('failed');
    expect(fr).toBeGreaterThan(fg);
    expect(fr).toBeGreaterThan(fb);
    const [ar, ag, ab] = walkTintRgb('no_response');
    expect(ar).toBeGreaterThan(ab);
    expect(ag).toBeGreaterThan(ab);
    const grey = walkTintRgb('not_walked');
    expect(grey[0]).toBeCloseTo(grey[1]);
    expect(grey[1]).toBeCloseTo(grey[2]);
    const stale = walkTintRgb('stale');
    stale.forEach((c, i) => expect(c).toBeCloseTo(grey[i] * WALK_STALE_DIM));
  });

  it('has a colour and words for every legend entry', () => {
    for (const status of WALK_LEGEND) {
      expect(WALK_STATUS_WORDS[status]).toBeTruthy();
      walkTintRgb(status).forEach((c) => {
        expect(c).toBeGreaterThanOrEqual(0);
        expect(c).toBeLessThanOrEqual(1);
      });
    }
  });
});

describe('walkFixesFor', () => {
  it('offers Find address on failed or no response, Check DMX mode on failed only', () => {
    expect(walkFixesFor('failed')).toEqual({ findAddress: true, checkMode: true });
    expect(walkFixesFor('no_response')).toEqual({ findAddress: true, checkMode: false });
    for (const s of ['passed', 'skipped', 'not_walked', 'stale'] as const) {
      expect(walkFixesFor(s)).toEqual({ findAddress: false, checkMode: false });
    }
  });
});

describe('pickFixture', () => {
  const down = { origin: { x: 0, y: 10, z: 0 }, direction: { x: 0, y: -1, z: 0 } };

  it('picks the fixture the ray passes through, nearest the camera', () => {
    const points = [
      { id: 1, x: 0, y: 2, z: 0 },
      { id: 2, x: 0, y: 6, z: 0.1 },
      { id: 3, x: 3, y: 6, z: 0 },
    ];
    expect(pickFixture(down, points)).toBe(2);
  });

  it('returns null for empty space and for fixtures behind the camera', () => {
    expect(pickFixture(down, [{ id: 1, x: 2, y: 5, z: 0 }])).toBeNull();
    expect(pickFixture(down, [{ id: 1, x: 0, y: 12, z: 0 }])).toBeNull();
    expect(pickFixture(down, [])).toBeNull();
  });

  it('tells a click from an orbit drag', () => {
    expect(isClick({ x: 10, y: 10 }, { x: 13, y: 12 })).toBe(true);
    expect(isClick({ x: 10, y: 10 }, { x: 40, y: 10 })).toBe(false);
  });
});
