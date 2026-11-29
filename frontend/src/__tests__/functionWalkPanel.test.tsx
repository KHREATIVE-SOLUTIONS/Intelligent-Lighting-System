import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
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
  type WalkPayload,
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
