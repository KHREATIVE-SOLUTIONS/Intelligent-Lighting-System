import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import FunctionWalkPanel from '../components/rig/FunctionWalkPanel';
import PatchTable from '../components/rig/PatchTable';
import { functionWalkApi } from '../services/api';
import type { RigFixture } from '../types';
import {
  failedFunctions,
  progressLabel,
  progressPercent,
  releasedMessage,
  summaryLine,
  summaryRows,
  type ModeChangePlan,
  type WalkPayload,
  type WalkResult,
  type WalkState,
} from '../utils/functionWalk';

vi.mock('../services/api', () => ({
  functionWalkApi: {
    start: vi.fn(),
    current: vi.fn(),
    mark: vi.fn(),
    back: vi.fn(),
    next: vi.fn(),
    stop: vi.fn(),
    stopOnUnload: vi.fn(),
    socketUrl: vi.fn(() => 'ws://test/ws/function-walk/3'),
    summary: vi.fn(),
    downloadSummaryCsv: vi.fn(),
    modeCheck: vi.fn(),
    changeMode: vi.fn(),
    undoModeChange: vi.fn(),
    startAddressFind: vi.fn(),
    addressFind: vi.fn(),
    addressFindNext: vi.fn(),
    addressFindBack: vi.fn(),
    stopAddressFind: vi.fn(),
    addressFindLit: vi.fn(),
    changeAddress: vi.fn(),
    undoAddressChange: vi.fn(),
    addressFindSocketUrl: vi.fn(() => 'ws://test/ws/function-walk/3/address-find'),
  },
}));

const api = vi.mocked(functionWalkApi);
const flush = () => act(async () => {});

const STEPS = [
  { key: 'intensity_full', function: 'intensity', title: 'Intensity: full', expect: 'The light comes on bright and stays steady.', moving: false },
  { key: 'colour_red', function: 'colour', title: 'Colour: Red', expect: 'The beam turns red.', moving: false },
  { key: 'pan_sweep', function: 'pan', title: 'Pan sweep', expect: 'The head turns slowly left and right of centre, and back.', moving: true },
];

const FIXTURE = { fixture_id: 7, label: 'Spot 1', universe: 0, dmx_address: 1, channel_count: 16 };

const walkAt = (index: number, over: Partial<WalkState> = {}, results: Array<string | null> = [null, null, null]): WalkState => ({
  walk_id: 'w1',
  rig_id: 3,
  others: 'dark',
  status: 'running',
  released_reason: null,
  holding: true,
  fixture_index: 0,
  fixture_count: 1,
  fixture: FIXTURE,
  step: index < STEPS.length ? { ...STEPS[index], index, count: STEPS.length, result: null } : null,
  position: index,
  total_steps: STEPS.length,
  counts: {
    pass: results.filter((r) => r === 'pass').length,
    fail: results.filter((r) => r === 'fail').length,
    skip: results.filter((r) => r === 'skip').length,
  },
  results: [
    {
      ...FIXTURE,
      steps: STEPS.map((s, i) => ({ ...s, result: (results[i] as 'pass' | 'fail' | 'skip' | null) ?? null, note: null })),
      left_out: [],
    },
  ],
  idle_timeout_s: 120,
  idle_seconds_left: 120,
  ...over,
});

const payload = (walk: WalkState | null, over: Partial<WalkPayload> = {}): WalkPayload => ({
  rig_id: 3,
  walk,
  output_blocked_reason: null,
  idle_timeout_s: 120,
  ...over,
});

class FakeSocket {
  static opened: string[] = [];
  static closed = 0;
  constructor(url: string) {
    FakeSocket.opened.push(url);
  }
  close() {
    FakeSocket.closed += 1;
  }
}

const target = { fixtureId: 7, label: 'Spot 1', groupName: 'Front spots' };

beforeEach(() => {
  vi.clearAllMocks();
  FakeSocket.opened = [];
  FakeSocket.closed = 0;
  vi.stubGlobal('WebSocket', FakeSocket as unknown as typeof WebSocket);
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe('function walk wording', () => {
  it('says where the walk is and how far along', () => {
    expect(progressLabel(walkAt(1))).toBe('Step 2 of 3');
    expect(progressLabel(walkAt(0, { fixture_count: 2, fixture_index: 1 }))).toBe('Step 1 of 3, light 2 of 2');
    expect(progressPercent(walkAt(1))).toBe(33);
    expect(progressLabel(walkAt(3, { status: 'complete' }))).toBe('All 3 steps done');
  });

  it('sums up the answers and names what failed', () => {
    const done = walkAt(3, { status: 'complete', holding: false }, ['pass', 'fail', null]);
    expect(summaryLine(done)).toBe('1 passed, 1 failed, 1 not answered');
    expect(failedFunctions(done)).toEqual([{ label: 'Spot 1', titles: ['Colour: Red'] }]);
  });

  it('explains a walk that let go by itself', () => {
    expect(releasedMessage(walkAt(0, { status: 'released', released_reason: 'idle' }))).toMatch(/two minutes/);
    expect(releasedMessage(walkAt(0))).toBeNull();
  });
});

describe('FunctionWalkPanel', () => {
  it('starts a walk for the fixture, or its group, with the chosen treatment of the other lights', async () => {
    api.start.mockResolvedValue(payload(walkAt(0)));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);

    fireEvent.click(screen.getByRole('button', { name: 'Leave as they are' }));
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(api.start).toHaveBeenCalledWith(3, { fixtureId: 7 }, 'current');

    expect(screen.getByRole('heading', { name: 'Intensity: full' })).toBeTruthy();
    expect(screen.getByTestId('function-walk-expect').textContent).toContain('The light comes on bright');
    expect(screen.getByTestId('function-walk-progress').textContent).toContain('Step 1 of 3');
    // Liveness socket opened for this walk.
    expect(FakeSocket.opened).toHaveLength(1);
  });

  it('offers the group when the fixture has one', async () => {
    api.start.mockResolvedValue(payload(walkAt(0, { fixture_count: 2 })));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Every light in Front spots' }));
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(api.start).toHaveBeenCalledWith(3, { group: 'Front spots' }, 'dark');
  });

  it('Pass, Fail and Skip answer the step (with the note) and move on; Back goes back', async () => {
    api.start.mockResolvedValue(payload(walkAt(0)));
    api.mark
      .mockResolvedValueOnce(payload(walkAt(1)))
      .mockResolvedValueOnce(payload(walkAt(2)));
    api.back.mockResolvedValue(payload(walkAt(1)));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();

    fireEvent.click(screen.getByRole('button', { name: 'Pass' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w1', 'pass', '');
    expect(screen.getByRole('heading', { name: 'Colour: Red' })).toBeTruthy();

    fireEvent.change(screen.getByLabelText('Note (optional)'), { target: { value: 'came up green' } });
    fireEvent.click(screen.getByRole('button', { name: 'Fail' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w1', 'fail', 'came up green');
    expect(screen.getByRole('heading', { name: 'Pan sweep' })).toBeTruthy();
    expect((screen.getByLabelText('Note (optional)') as HTMLInputElement).value).toBe('');

    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    await flush();
    expect(api.back).toHaveBeenCalledWith(3, 'w1');
    expect(screen.getByRole('heading', { name: 'Colour: Red' })).toBeTruthy();

    api.mark.mockResolvedValueOnce(payload(walkAt(2)));
    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w1', 'skip', '');
  });

  it('shows a summary at the end, naming the failed functions', async () => {
    api.start.mockResolvedValue(payload(walkAt(2, {}, ['pass', 'fail', null])));
    api.mark.mockResolvedValue(
      payload(walkAt(3, { status: 'complete', holding: false, step: null, fixture: null }, ['pass', 'fail', 'skip']))
    );
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    await flush();

    expect(screen.getByTestId('function-walk-summary')).toBeTruthy();
    expect(screen.getByTestId('function-walk-summary-line').textContent).toBe('1 passed, 1 failed, 1 skipped');
    expect(screen.getByTestId('function-walk-failed').textContent).toContain('Spot 1: Colour: Red');
    expect(screen.getByTestId('function-walk-failed').textContent).toContain('DMX mode');
    expect(screen.queryByRole('button', { name: 'Pass' })).toBeNull();
    // The light is no longer held, so the liveness socket closes.
    expect(FakeSocket.closed).toBe(1);
  });

  it('Stop gives the light back and shows what was answered', async () => {
    api.start.mockResolvedValue(payload(walkAt(1, {}, ['pass', null, null])));
    api.stop.mockResolvedValue(
      payload(null, { stopped: true, summary: walkAt(1, { status: 'released', released_reason: 'stopped', holding: false }, ['pass', null, null]) })
    );
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await flush();
    expect(api.stop).toHaveBeenCalledWith(3);
    expect(screen.getByText('Walk stopped')).toBeTruthy();
    expect(screen.getByTestId('function-walk-summary-line').textContent).toBe('1 passed, 0 failed, 2 not answered');
  });

  it('closing while a light is held stops the walk', async () => {
    api.start.mockResolvedValue(payload(walkAt(0)));
    api.stop.mockResolvedValue(payload(null, { stopped: true }));
    const onClose = vi.fn();
    render(<FunctionWalkPanel rigId={3} target={target} onClose={onClose} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Stop and close' }));
    await flush();
    expect(api.stop).toHaveBeenCalledWith(3);
    expect(onClose).toHaveBeenCalled();
  });

  it('says why a walk could not start', async () => {
    api.start.mockRejectedValue({ response: { data: { detail: 'Blackout is on, so a test light would stay dark.' } } });
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(screen.getByText(/Blackout is on/)).toBeTruthy();
  });
});

// ---------------------------------------------------------------------------
// Group and whole rig, step by step
// ---------------------------------------------------------------------------

const WASH_A = { fixture_id: 7, label: 'Wash 1', universe: 0, dmx_address: 1, channel_count: 7 };
const WASH_B = { fixture_id: 8, label: 'Wash 2', universe: 0, dmx_address: 21, channel_count: 7 };
const PAR = { fixture_id: 9, label: 'Par', universe: 0, dmx_address: 41, channel_count: 1 };

/** Stages: intensity on all three, then red on the two washes. */
const STAGES = [
  { step: STEPS[0], fixtures: [WASH_A, WASH_B, PAR] },
  { step: STEPS[1], fixtures: [WASH_A, WASH_B] },
];

type Answers = Record<number, Array<WalkResult | null>>;

const stepWalkAt = (index: number, over: Partial<WalkState> = {}, answers: Answers = {}): WalkState => {
  const stage = STAGES[index];
  const resultsFor = (id: number) => answers[id] ?? [null, null];
  const all = [WASH_A, WASH_B, PAR];
  const flat = all.flatMap((f) => resultsFor(f.fixture_id).slice(0, f === PAR ? 1 : 2));
  return {
    walk_id: 'w2',
    rig_id: 3,
    others: 'dark',
    order: 'step',
    retry: false,
    status: 'running',
    released_reason: null,
    holding: true,
    fixture_index: 0,
    fixture_count: 3,
    fixture: null,
    step: stage ? { ...stage.step, index, count: STAGES.length, result: null } : null,
    stage: stage
      ? {
          ...stage.step,
          index,
          count: STAGES.length,
          fixtures: stage.fixtures.map((f) => ({ ...f, title: stage.step.title, expect: stage.step.expect, result: null, note: null })),
        }
      : null,
    stage_count: STAGES.length,
    position: STAGES.slice(0, index).reduce((n, s) => n + s.fixtures.length, 0),
    total_steps: 5,
    counts: {
      pass: flat.filter((r) => r === 'pass').length,
      fail: flat.filter((r) => r === 'fail').length,
      skip: flat.filter((r) => r === 'skip').length,
    },
    results: all.map((f) => ({
      ...f,
      steps: (f === PAR ? STEPS.slice(0, 1) : STEPS.slice(0, 2)).map((s, i) => ({
        ...s,
        result: resultsFor(f.fixture_id)[i] ?? null,
        note: f === WASH_B && i === 1 && resultsFor(f.fixture_id)[i] === 'fail' ? 'came up green' : null,
      })),
      left_out: [],
    })),
    idle_timeout_s: 120,
    idle_seconds_left: 120,
    ...over,
  };
};

const DONE: Answers = { 7: ['pass', 'pass'], 8: ['pass', 'fail'], 9: ['pass'] };

describe('step-by-step wording', () => {
  it('counts the step and the lights lit, and sums up each light', () => {
    expect(progressLabel(stepWalkAt(0))).toBe('Step 1 of 2, 3 lights lit');
    expect(progressLabel(stepWalkAt(1))).toBe('Step 2 of 2, 2 lights lit');
    expect(progressPercent(stepWalkAt(1))).toBe(60);
    const done = stepWalkAt(2, { status: 'complete', holding: false }, DONE);
    expect(summaryLine(done)).toBe('4 passed, 1 failed');
    const rows = summaryRows(done);
    expect(rows.map((r) => [r.label, r.pass, r.fail])).toEqual([
      ['Wash 1', 2, 0],
      ['Wash 2', 1, 1],
      ['Par', 1, 0],
    ]);
    expect(rows[1].failed).toEqual(['Colour: Red (came up green)']);
  });
});

describe('FunctionWalkPanel, group and whole rig', () => {
  const rigTarget = { label: 'whole rig', scope: 'rig' as const };

  it('starts the whole rig step by step, or one light at a time if chosen', async () => {
    api.start.mockResolvedValue(payload(stepWalkAt(0)));
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    expect(screen.getByRole('button', { name: 'All together, step by step' }).getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(api.start).toHaveBeenCalledWith(3, { wholeRig: true }, 'dark', { order: 'step' });
    expect(screen.getByTestId('function-walk-stage')).toBeTruthy();
    cleanup();

    api.start.mockClear();
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'One light at a time' }));
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(api.start).toHaveBeenCalledWith(3, { wholeRig: true }, 'dark');
  });

  it('lets the operator pick the group to walk', async () => {
    api.start.mockResolvedValue(payload(stepWalkAt(0)));
    render(
      <FunctionWalkPanel
        rigId={3}
        target={{ label: 'a group', scope: 'group', groupName: 'Front', groups: ['Front', 'Back'] }}
        onClose={() => {}}
      />
    );
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(api.start).toHaveBeenCalledWith(3, { group: 'Back' }, 'dark', { order: 'step' });
  });

  it('says so when a rig has no groups to walk', () => {
    render(<FunctionWalkPanel rigId={3} target={{ label: 'a group', scope: 'group', groups: [] }} onClose={() => {}} />);
    expect(screen.getByTestId('function-walk-no-groups').textContent).toMatch(/no groups/);
    expect((screen.getByRole('button', { name: 'Start walk' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('shows the step with every light lit; ticked lights fail, the rest pass', async () => {
    api.start.mockResolvedValue(payload(stepWalkAt(0)));
    api.mark.mockResolvedValueOnce(payload(stepWalkAt(1, {}, { 7: ['pass'], 8: ['pass'], 9: ['fail'] })));
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();

    expect(screen.getByRole('heading', { name: 'Intensity: full' })).toBeTruthy();
    expect(screen.getByTestId('function-walk-progress').textContent).toBe('Step 1 of 2, 3 lights lit');
    const list = screen.getByTestId('function-walk-stage-fixtures');
    expect(list.textContent).toContain('Wash 1');
    expect(list.textContent).toContain('Wash 2');
    expect(list.textContent).toContain('Par');
    expect(screen.getByRole('button', { name: 'Pass all' })).toBeTruthy();

    fireEvent.click(screen.getByLabelText(/^Par/));
    fireEvent.change(screen.getByLabelText('Note for the ticked lights (optional)'), { target: { value: 'stays dark' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save: 1 failed, the rest passed' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w2', 'pass', '', [
      { fixture_id: 9, result: 'fail', note: 'stays dark' },
    ]);

    // The next step: two lights, nothing ticked, the note cleared.
    expect(screen.getByRole('heading', { name: 'Colour: Red' })).toBeTruthy();
    expect(screen.getByTestId('function-walk-stage-fixtures').textContent).not.toContain('Par');
    expect(screen.getByRole('button', { name: 'Pass all' })).toBeTruthy();
    expect((screen.getByLabelText('Note (optional)') as HTMLInputElement).value).toBe('');

    api.mark.mockResolvedValueOnce(payload(stepWalkAt(1)));
    fireEvent.click(screen.getByRole('button', { name: 'Pass all' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w2', 'pass', '');
    fireEvent.click(screen.getByRole('button', { name: 'Skip step' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w2', 'skip', '');
  });

  it('ends with a table per light, Retry failed and Download CSV', async () => {
    api.start.mockResolvedValueOnce(payload(stepWalkAt(1, {}, { 7: ['pass'], 8: ['pass'], 9: ['pass'] })));
    api.mark.mockResolvedValueOnce(
      payload(stepWalkAt(2, { status: 'complete', holding: false }, DONE))
    );
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByLabelText(/^Wash 2/));
    fireEvent.click(screen.getByRole('button', { name: 'Save: 1 failed, the rest passed' }));
    await flush();

    expect(screen.getByTestId('function-walk-summary-table')).toBeTruthy();
    expect(screen.getByTestId('function-walk-row-8').textContent).toContain('Colour: Red (came up green)');
    expect(screen.getByTestId('function-walk-row-7').textContent).not.toContain('Colour');
    expect(screen.getByTestId('function-walk-failed').textContent).toContain('Wash 2: Colour: Red');

    api.start.mockResolvedValueOnce(payload(stepWalkAt(1, { retry: true })));
    fireEvent.click(screen.getByRole('button', { name: 'Retry failed' }));
    await flush();
    expect(api.start).toHaveBeenLastCalledWith(3, { fixtureIds: [7, 8, 9] }, 'dark', { order: 'step', retryFailed: true });
    expect(screen.getByText('Walking again only what failed')).toBeTruthy();
  });

  it('downloads the CSV, and offers no retry when nothing failed', async () => {
    api.start.mockResolvedValue(payload(stepWalkAt(1)));
    api.stop.mockResolvedValue(
      payload(null, { stopped: true, summary: stepWalkAt(1, { status: 'released', holding: false }, { 7: ['pass'], 8: ['pass'], 9: ['pass'] }) })
    );
    api.downloadSummaryCsv.mockResolvedValue(undefined);
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await flush();
    expect(screen.queryByRole('button', { name: 'Retry failed' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Download CSV' }));
    await flush();
    expect(api.downloadSummaryCsv).toHaveBeenCalledWith(3);
  });
});

describe('PatchTable walk toolbar', () => {
  const fixtures = [
    { id: 2, name: 'Back 1', universe: 0, dmx_address: 41, group_name: 'Back', mode_id: null, fixture: null },
    { id: 1, name: 'Front 1', universe: 0, dmx_address: 1, group_name: 'Front', mode_id: null, fixture: null },
    { id: 3, name: 'Front 2', universe: 0, dmx_address: 21, group_name: 'front', mode_id: null, fixture: null },
  ] as unknown as RigFixture[];

  it('walks a group (groups in patch order) or the whole rig', () => {
    const onWalkGroup = vi.fn();
    const onWalkRig = vi.fn();
    render(<PatchTable fixtures={fixtures} onWalkGroup={onWalkGroup} onWalkRig={onWalkRig} />);
    fireEvent.click(screen.getByRole('button', { name: 'Walk group' }));
    expect(onWalkGroup).toHaveBeenCalledWith(['Front', 'Back']);
    fireEvent.click(screen.getByRole('button', { name: 'Walk whole rig' }));
    expect(onWalkRig).toHaveBeenCalled();
  });

  it('cannot walk a group in a rig with no groups', () => {
    const plain = fixtures.map((f) => ({ ...f, group_name: null })) as unknown as RigFixture[];
    render(<PatchTable fixtures={plain} onWalkGroup={() => {}} onWalkRig={() => {}} />);
    expect((screen.getByTestId('patch-walk-group') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId('patch-walk-rig') as HTMLButtonElement).disabled).toBe(false);
  });
});

describe('PatchTable walk button', () => {
  it('sits beside Check and opens the walk for that fixture', () => {
    const onWalk = vi.fn();
    const fixtures = [
      { id: 7, name: 'Spot 1', universe: 0, dmx_address: 1, mode_id: null, fixture: null } as unknown as RigFixture,
    ];
    render(<PatchTable fixtures={fixtures} setupChecks={[]} onCheckFixture={() => {}} onWalkFixture={onWalk} />);
    fireEvent.click(screen.getByTestId('patch-walk-7'));
    expect(onWalk).toHaveBeenCalledWith(7);
  });
});

describe('Check DMX mode from a failed step', () => {
  const CHECK = {
    rig_id: 3,
    fixture_id: 7,
    label: 'Spot 1',
    universe: 0,
    dmx_address: 1,
    current: { id: 11, name: '16ch', channel_count: 16 },
    failed: [{ function: 'colour', titles: ['Colour: Red'] }],
    next_fixture: null,
    message: 'Pick the mode the unit is actually set to (check its display), then confirm.',
    candidates: [
      {
        id: 12, name: '18ch', channel_count: 18, score: 5, likelihood: 'likely' as const,
        reason: 'Colour failed, and in this mode the red channel is channel 9, not 7.',
        evidence: [], collides: false, collisions: [], footprint: '1.001-018',
      },
      {
        id: 13, name: '24ch', channel_count: 24, score: 5, likelihood: 'likely' as const,
        reason: 'Would collide: Spot 1 would overlap Spot 2.',
        evidence: [], collides: true,
        collisions: [{ kind: 'overlap' as const, fixture_ids: [7, 8], names: ['Spot 1', 'Spot 2'], message: 'Spot 1 would overlap Spot 2.' }],
        footprint: '1.001-024',
      },
    ],
  };

  const plan = (over: Partial<ModeChangePlan> = {}): ModeChangePlan => ({
    rig_id: 3, dry_run: true, fixture_id: 7, label: 'Spot 1', universe: 0, dmx_address: 1,
    before: { id: 11, name: '16ch', channel_count: 16, footprint: '1.001-016' },
    after: { id: 12, name: '18ch', channel_count: 18, footprint: '1.001-018' },
    collisions: [], refused: false, walk_goes_stale: true, undo: null,
    message: 'Would set Spot 1 to 18ch (1.001-018).',
    ...over,
  });

  const ended = () => walkAt(3, { status: 'complete', holding: false, step: null, fixture: null }, ['pass', 'fail', 'skip']);

  const openSummary = async () => {
    api.start.mockResolvedValue(payload(walkAt(2, {}, ['pass', 'fail', null])));
    api.mark.mockResolvedValue(payload(ended()));
    api.stop.mockResolvedValue(payload(null, { stopped: true, summary: { ...ended(), status: 'released', released_reason: 'stopped' } }));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Skip' }));
    await flush();
  };

  const pick = async (modeId: number) => {
    fireEvent.click(screen.getByTestId('function-walk-mode-check-7'));
    await flush();
    fireEvent.click(screen.getByTestId(`mode-check-candidate-${modeId}`));
    fireEvent.click(screen.getByRole('button', { name: 'Review change' }));
    await flush();
  };

  it('is offered on a failed step while the walk runs, and not before anything failed', async () => {
    api.start.mockResolvedValue(payload(walkAt(0)));
    api.mark.mockResolvedValueOnce(payload(walkAt(2, {}, ['pass', 'fail', null])));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    expect(screen.queryByTestId('function-walk-mode-checks')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Fail' }));
    await flush();
    expect(screen.getByTestId('function-walk-mode-check-7').textContent).toBe('Check DMX mode');
  });

  it('lists the ranked modes with their reasons and changes nothing until confirmed', async () => {
    api.modeCheck.mockResolvedValue(CHECK);
    api.changeMode.mockResolvedValueOnce(plan());
    await openSummary();
    fireEvent.click(screen.getByTestId('function-walk-mode-check-7'));
    await flush();
    expect(api.modeCheck).toHaveBeenCalledWith(3, 7);

    const list = screen.getByTestId('mode-check-candidates');
    expect(list.textContent).toContain('18ch (18 channels)');
    expect(list.textContent).toContain('red channel is channel 9, not 7');
    expect(list.textContent).toContain('Would collide');
    expect(api.changeMode).not.toHaveBeenCalled();
    expect((screen.getByRole('button', { name: 'Review change' }) as HTMLButtonElement).disabled).toBe(true);

    fireEvent.click(screen.getByTestId('mode-check-candidate-12'));
    fireEvent.click(screen.getByRole('button', { name: 'Review change' }));
    await flush();
    // The review is a dry run.
    expect(api.changeMode).toHaveBeenCalledWith(3, 7, 12, true);
    expect(screen.getByTestId('mode-check-before').textContent).toBe('16ch (16 ch)');
    expect(screen.getByTestId('mode-check-after').textContent).toBe('18ch (18 ch)');
    expect(screen.getByTestId('mode-check-confirm').textContent).toContain('1.001-018');
    expect(screen.getByTestId('mode-check-collisions').textContent).toContain('No address collisions');
    expect(api.changeMode).toHaveBeenCalledTimes(1);
  });

  it('refuses a change that would collide, with the reason', async () => {
    api.modeCheck.mockResolvedValue(CHECK);
    api.changeMode.mockResolvedValueOnce(
      plan({
        after: { id: 13, name: '24ch', channel_count: 24, footprint: '1.001-024' },
        refused: true,
        collisions: CHECK.candidates[1].collisions,
        message: 'Cannot set Spot 1 to 24ch: Spot 1 would overlap Spot 2. Nothing was changed.',
      })
    );
    await openSummary();
    await pick(13);
    expect(screen.getByTestId('mode-check-refused').textContent).toContain('would overlap Spot 2');
    expect((screen.getByRole('button', { name: 'Change mode' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('applies on confirm, offers Undo and Re-walk this fixture, and leaves it out of Retry failed', async () => {
    api.modeCheck.mockResolvedValue(CHECK);
    api.changeMode
      .mockResolvedValueOnce(plan())
      .mockResolvedValueOnce(plan({ dry_run: false, undo: { token: 'tok1', label: 'Undo mode change' }, message: 'Set Spot 1 to 18ch.' }));
    api.undoModeChange.mockResolvedValue({ rig_id: 3, restored: [], message: 'Undid the mode change.' });
    await openSummary();
    expect(screen.getByTestId('function-walk-retry')).toBeTruthy();

    await pick(12);
    fireEvent.click(screen.getByRole('button', { name: 'Change mode' }));
    await flush();
    // The finished walk could still step Back into the old mode, so it is stopped first.
    expect(api.stop).toHaveBeenCalledWith(3);
    expect(api.changeMode).toHaveBeenLastCalledWith(3, 7, 12, false);
    expect(screen.getByTestId('mode-check-done').textContent).toContain('Set Spot 1 to 18ch.');
    // Its old walk no longer counts, so Retry failed has nothing to retry for it.
    expect(screen.queryByTestId('function-walk-retry')).toBeNull();
    expect(screen.getByTestId('function-walk-mode-changed-7').textContent).toContain('now patched in 18ch');

    fireEvent.click(screen.getByTestId('mode-check-undo'));
    await flush();
    expect(api.undoModeChange).toHaveBeenCalledWith(3, 'tok1');
    expect(screen.getByTestId('mode-check-done').textContent).toContain('Undid the mode change.');
    expect(screen.queryByTestId('mode-check-undo')).toBeNull();
    expect(screen.queryByTestId('function-walk-mode-changed-7')).toBeNull();
    expect(screen.getByTestId('function-walk-retry')).toBeTruthy();

    api.start.mockResolvedValueOnce(payload(walkAt(0)));
    fireEvent.click(screen.getByTestId('mode-check-rewalk'));
    await flush();
    expect(api.start).toHaveBeenLastCalledWith(3, { fixtureId: 7 }, 'dark');
    expect(screen.getByRole('heading', { name: 'Intensity: full', hidden: true })).toBeTruthy();
  });

  it('keeps Undo and Re-walk on the panel after the dialog is closed; a re-walk counts again', async () => {
    api.modeCheck.mockResolvedValue(CHECK);
    api.changeMode
      .mockResolvedValueOnce(plan())
      .mockResolvedValueOnce(plan({ dry_run: false, undo: { token: 'tok1', label: 'Undo mode change' } }));
    await openSummary();
    await pick(12);
    fireEvent.click(screen.getByRole('button', { name: 'Change mode' }));
    await flush();
    fireEvent.click(screen.getAllByRole('button', { name: 'Close', hidden: true }).slice(-1)[0]);
    await flush();

    const row = screen.getByTestId('function-walk-mode-changed-7');
    expect(row.textContent).toContain('Undo');
    // Walk it again: it fails again, on the new mode, so Retry failed is back.
    api.start.mockResolvedValueOnce(payload(walkAt(2, {}, ['pass', 'fail', null])));
    api.mark.mockResolvedValueOnce(payload(ended()));
    fireEvent.click(within(row).getByText('Re-walk this fixture'));
    await flush();
    expect(api.start).toHaveBeenLastCalledWith(3, { fixtureId: 7 }, 'dark');
    fireEvent.click(screen.getByRole('button', { name: 'Skip', hidden: true }));
    await flush();
    expect(screen.queryByTestId('function-walk-mode-changed-7')).toBeNull();
    expect(screen.getByTestId('function-walk-retry')).toBeTruthy();
  });

  it('shows a refused undo without putting anything back', async () => {
    api.modeCheck.mockResolvedValue(CHECK);
    api.changeMode
      .mockResolvedValueOnce(plan())
      .mockResolvedValueOnce(plan({ dry_run: false, undo: { token: 'tok1', label: 'Undo mode change' } }));
    api.undoModeChange.mockRejectedValue({
      response: { data: { detail: { message: 'Cannot undo the mode change: Spot 1 has been re-patched since.' } } },
    });
    await openSummary();
    await pick(12);
    fireEvent.click(screen.getByRole('button', { name: 'Change mode' }));
    await flush();
    fireEvent.click(screen.getByTestId('mode-check-undo'));
    await flush();
    expect(screen.getByTestId('mode-check-error').textContent).toContain('re-patched since');
    // The change stays on the panel: it was not put back.
    expect(screen.getByTestId('function-walk-mode-changed-7')).toBeTruthy();
  });

  it('stops a running walk before changing the mode', async () => {
    api.start.mockResolvedValue(payload(walkAt(2, {}, ['pass', 'fail', null])));
    api.stop.mockResolvedValue(payload(null, { stopped: true, summary: ended() }));
    api.modeCheck.mockResolvedValue(CHECK);
    api.changeMode
      .mockResolvedValueOnce(plan())
      .mockResolvedValueOnce(plan({ dry_run: false, undo: { token: 'tok1', label: 'Undo mode change' } }));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    await pick(12);
    expect(screen.getByTestId('mode-check-collisions').textContent).toContain('running walk will be stopped first');
    fireEvent.click(screen.getByRole('button', { name: 'Change mode' }));
    await flush();
    expect(api.stop).toHaveBeenCalledWith(3);
    expect(api.stop.mock.invocationCallOrder[0]).toBeLessThan(api.changeMode.mock.invocationCallOrder[1]);
  });
});

describe('No response (backlog #43)', () => {
  const rigTarget = { label: 'whole rig', scope: 'rig' as const };
  const GONE = { key: 'intensity_full', title: 'Intensity: full', note: 'no DMX light' };

  /** The step walk at its end: Wash 2 did not respond, Wash 1 and the par passed. */
  const silentDone = () => {
    const base = stepWalkAt(2, { status: 'complete', holding: false }, { 7: ['pass', 'pass'], 8: ['no_response'], 9: ['pass'] });
    return {
      ...base,
      total_steps: 4,
      counts: { pass: 3, fail: 0, skip: 0, no_response: 1 },
      no_response_fixtures: [8],
      results: base.results.map((r) => (r.fixture_id === 8 ? { ...r, no_response: GONE } : { ...r, no_response: null })),
    };
  };

  it('sums a no response light up apart, and its other steps are not "not answered"', () => {
    const done = silentDone();
    expect(summaryLine(done)).toBe('3 passed, 0 failed, 1 light no response');
    const rows = summaryRows(done);
    expect(rows[1]).toMatchObject({ label: 'Wash 2', fail: 0, unanswered: 0, noResponse: 'No response (no DMX light)' });
    expect(rows[0].noResponse).toBeNull();
    expect(failedFunctions(done)).toEqual([]);
  });

  it('No response sits next to Fail and answers the step for the light', async () => {
    api.start.mockResolvedValue(payload(walkAt(0)));
    api.mark.mockResolvedValueOnce(payload(walkAt(3, { status: 'complete', holding: false }, ['no_response', null, null])));
    render(<FunctionWalkPanel rigId={3} target={target} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();

    const buttons = within(screen.getByTestId('function-walk-step')).getAllByRole('button').map((b) => b.textContent);
    expect(buttons.indexOf('No response')).toBe(buttons.indexOf('Fail') + 1);
    fireEvent.change(screen.getByLabelText('Note (optional)'), { target: { value: 'no DMX light' } });
    fireEvent.click(screen.getByTestId('function-walk-no-response'));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w1', 'no_response', 'no DMX light');
  });

  it('in a step walk, marks a light no response alongside the ticked failures', async () => {
    api.start.mockResolvedValue(payload(stepWalkAt(0)));
    api.mark.mockResolvedValueOnce(payload(stepWalkAt(1)));
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();

    fireEvent.click(screen.getByLabelText(/^Par/));
    fireEvent.click(screen.getByTestId('function-walk-no-response-8'));
    expect(screen.getByTestId('function-walk-no-response-8').getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Save: 1 failed, 1 no response, the rest passed' }));
    await flush();
    expect(api.mark).toHaveBeenLastCalledWith(3, 'w2', 'pass', '', [
      { fixture_id: 9, result: 'fail', note: null },
      { fixture_id: 8, result: 'no_response', note: null },
    ]);
  });

  it('the summary row offers Find address first, then Check DMX mode, and Re-walk this fixture', async () => {
    api.start.mockResolvedValueOnce(payload(stepWalkAt(1)));
    api.stop.mockResolvedValue(payload(null, { stopped: true, summary: silentDone() }));
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await flush();

    const row = screen.getByTestId('function-walk-row-8');
    expect(within(row).getByTestId('function-walk-row-no-response-8').textContent).toBe('No response (no DMX light)');
    const actions = within(row).getAllByRole('button').map((b) => b.textContent);
    expect(actions).toEqual(['Find address', 'Check DMX mode', 'Re-walk this fixture']);
    expect(screen.getByTestId('function-walk-no-response-alert').textContent).toContain('Wash 2 (no DMX light)');
    // Not a failure: no Retry failed, and the other rows offer nothing.
    expect(screen.queryByRole('button', { name: 'Retry failed' })).toBeNull();
    expect(within(screen.getByTestId('function-walk-row-7')).queryAllByRole('button')).toHaveLength(0);

    fireEvent.click(within(row).getByRole('button', { name: 'Find address' }));
    await flush();
    expect(screen.getByText('Find address: Wash 2')).toBeTruthy();
    expect(api.startAddressFind).not.toHaveBeenCalled();
    cleanup();
  });

  it('Re-walk this fixture walks just that light again, in full', async () => {
    api.start.mockResolvedValueOnce(payload(stepWalkAt(1)));
    api.stop.mockResolvedValue(payload(null, { stopped: true, summary: silentDone() }));
    render(<FunctionWalkPanel rigId={3} target={rigTarget} onClose={() => {}} />);
    fireEvent.click(screen.getByRole('button', { name: 'Start walk' }));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await flush();
    api.start.mockResolvedValueOnce(payload(walkAt(0)));
    fireEvent.click(screen.getByTestId('function-walk-rewalk-8'));
    await flush();
    expect(api.start).toHaveBeenLastCalledWith(3, { fixtureId: 8 }, 'dark');
  });
});
