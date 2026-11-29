import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { createRef } from 'react';
import FixtureCard3d from '../components/rig/FixtureCard3d';
import type { FixtureCard3dProps } from '../components/rig/FixtureCard3d';
import FixtureActions3d from '../components/rig/FixtureActions3d';
import { useFixtureCardStore } from '../components/rig/previs/fixtureCardStore';
import type { FixtureWalkStatus } from '../components/rig/previs/walkTint';
import { functionWalkApi, rigsApi } from '../services/api';
import type { Rig } from '../types';
import type { WalkSummary } from '../utils/functionWalk';

vi.mock('../services/api', () => ({
  rigsApi: { testFixture: vi.fn() },
  functionWalkApi: { stop: vi.fn(), summary: vi.fn() },
}));

// The existing panel and dialogs: recorded, not rendered, so the test sees
// exactly which light each was opened on.
const opened = vi.hoisted(() => ({}) as Record<string, unknown>);
vi.mock('../components/rig/FunctionWalkPanel', () => ({
  default: (props: { target: unknown }) => {
    opened.walk = props.target;
    return null;
  },
}));
vi.mock('../components/rig/AddressFindDialog', () => ({
  default: (props: { target: unknown }) => {
    opened.address = props.target;
    return null;
  },
}));
vi.mock('../components/rig/ModeCheckDialog', () => ({
  default: (props: { target: unknown }) => {
    opened.mode = props.target;
    return null;
  },
}));

const api = vi.mocked(rigsApi);
const walkApi = vi.mocked(functionWalkApi);

const handlers = () => ({
  onIdentify: vi.fn(),
  onWalk: vi.fn(),
  onFindAddress: vi.fn(),
  onCheckMode: vi.fn(),
  onClose: vi.fn(),
});

const renderCard = (status: FixtureWalkStatus | null, over: Partial<FixtureCard3dProps> = {}) => {
  const h = handlers();
  render(
    <FixtureCard3d
      name="Spot 3"
      kind="Acme Spot 200 (spot)"
      address="1.41"
      mode="16ch"
      status={status}
      canAct
      left={10}
      top={10}
      {...h}
      {...over}
    />,
  );
  return h;
};

const buttons = () => screen.queryAllByRole('button').map((b) => b.textContent);

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  useFixtureCardStore.getState().close();
  for (const k of Object.keys(opened)) delete opened[k];
});

describe('FixtureCard3d', () => {
  it('shows the fixture, its patch and its walk status in words', () => {
    renderCard('no_response');
    expect(screen.getByText('Spot 3')).toBeTruthy();
    expect(screen.getByText('Acme Spot 200 (spot)')).toBeTruthy();
    expect(screen.getByText(/1\.41 · 16ch/)).toBeTruthy();
    expect(screen.getByTestId('fixture-card-status').textContent).toContain('No response');
  });

  it.each([
    ['passed', ['Identify', 'Walk this fixture']],
    ['not_walked', ['Identify', 'Walk this fixture']],
    ['stale', ['Identify', 'Walk this fixture']],
    ['skipped', ['Identify', 'Walk this fixture']],
    ['no_response', ['Identify', 'Walk this fixture', 'Find address']],
    ['failed', ['Identify', 'Walk this fixture', 'Find address', 'Check DMX mode']],
  ] as const)('offers the right actions when %s', (status, expected) => {
    renderCard(status);
    expect(buttons().filter((t) => t !== '')).toEqual(expected);
  });

  it('says stale and not walked plainly', () => {
    renderCard('stale');
    expect(screen.getByTestId('fixture-card-status').textContent).toMatch(/Stale.*walk it again/);
    cleanup();
    renderCard('not_walked');
    expect(screen.getByTestId('fixture-card-status').textContent).toContain('Not walked');
  });

  it('calls each handler from its button', () => {
    const h = renderCard('failed');
    fireEvent.click(screen.getByText('Identify'));
    fireEvent.click(screen.getByText('Walk this fixture'));
    fireEvent.click(screen.getByText('Find address'));
    fireEvent.click(screen.getByText('Check DMX mode'));
    expect(h.onIdentify).toHaveBeenCalledTimes(1);
    expect(h.onWalk).toHaveBeenCalledTimes(1);
    expect(h.onFindAddress).toHaveBeenCalledTimes(1);
    expect(h.onCheckMode).toHaveBeenCalledTimes(1);
  });

  it('closes on Escape, but not while a dialog from it is open', () => {
    const h = renderCard('passed');
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(h.onClose).toHaveBeenCalledTimes(1);
    cleanup();
    const h2 = renderCard('passed', { escapeCloses: false });
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(h2.onClose).not.toHaveBeenCalled();
  });

  it('only describes a light on a rig that is not stored', () => {
    renderCard(null, { canAct: false });
    expect(buttons()).toEqual(['']); // just the close icon
    expect(screen.getByTestId('fixture-card-status').textContent).toContain('not available');
  });
});

const RIG = {
  id: 7,
  name: 'Club',
  stage_width: 10,
  stage_depth: 8,
  stage_height: 5,
  fixtures: [
    {
      id: 3,
      rig_id: 7,
      fixture_id: 1,
      name: 'Spot 3',
      universe: 1,
      dmx_address: 41,
      position_x: 0,
      position_y: 4,
      position_z: 0,
      fixture: { id: 1, manufacturer: 'Acme', model: 'Spot 200', fixture_type: 'spot' },
    },
  ],
} as unknown as Rig;

const statuses = (status: FixtureWalkStatus) => new Map<number, FixtureWalkStatus>([[3, status]]);

const SUMMARY = {
  rig_id: 7,
  rig_name: 'Club',
  counts: { pass: 0, fail: 0, skip: 0 },
  walked: 1,
  with_failures: [],
  fixtures: [{
    fixture_id: 3, label: 'Spot 3', universe: 1, dmx_address: 41, mode: '16ch', group: null,
    walked: true, walked_at: null, current: true, steps: [], counts: { pass: 0, fail: 0, skip: 0 }, failed: [],
  }],
} as WalkSummary;

const renderActions = (
  status: FixtureWalkStatus,
  stored = true,
  summary: WalkSummary | null = SUMMARY,
  walkFailed = false,
) => {
  const onRefreshWalk = vi.fn();
  const onChanged = vi.fn();
  render(
    <FixtureActions3d
      rig={RIG}
      stored={stored}
      summary={summary}
      walkFailed={walkFailed}
      statuses={statuses(status)}
      viewRef={createRef<HTMLElement>()}
      onRefreshWalk={onRefreshWalk}
      onChanged={onChanged}
    />,
  );
  return { onRefreshWalk, onChanged };
};

describe('FixtureActions3d', () => {
  beforeEach(() => {
    api.testFixture.mockResolvedValue({ message: 'Started identify test' });
  });

  it('shows no card and sends nothing until a fixture is picked', () => {
    renderActions('failed');
    expect(screen.queryByTestId('fixture-card-3d')).toBeNull();
    expect(api.testFixture).not.toHaveBeenCalled();
    expect(walkApi.stop).not.toHaveBeenCalled();
  });

  it('opens the card on a pick, re-reads the walk, and sends nothing by opening', () => {
    const { onRefreshWalk } = renderActions('failed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 20, y: 30 }));
    expect(screen.getByTestId('fixture-card-3d')).toBeTruthy();
    expect(screen.getByText(/1\.41 · 16ch/)).toBeTruthy();
    expect(screen.getByTestId('fixture-card-status').textContent).toContain('Failed');
    expect(onRefreshWalk).toHaveBeenCalledTimes(1);
    expect(api.testFixture).not.toHaveBeenCalled();
    expect(walkApi.stop).not.toHaveBeenCalled();
  });

  it('Identify is the fixture test identify flash on that light', async () => {
    renderActions('passed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    await act(async () => {
      fireEvent.click(screen.getByText('Identify'));
    });
    expect(api.testFixture).toHaveBeenCalledWith(7, 3, 'identify');
    expect(screen.getByTestId('fixture-card-message').textContent).toMatch(/3 seconds/);
    expect(screen.getByText('Identifying…')).toBeTruthy();
  });

  it('says why when Identify is refused', async () => {
    const detail = 'Fixture has no mode assigned - cannot determine channel layout';
    api.testFixture.mockRejectedValue({ response: { data: { detail } } });
    renderActions('passed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    await act(async () => {
      fireEvent.click(screen.getByText('Identify'));
    });
    expect(screen.getByTestId('fixture-card-message').textContent).toBe(detail);
    expect(screen.getByText('Identify')).toBeTruthy();
  });

  it('shows the box refusing Identify during a blackout or while a walk holds the output', async () => {
    renderActions('passed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    for (const detail of [
      'Blackout is on, so a test light would stay dark. Release the blackout, then try again.',
      'A function walk has the output. Stop the walk first, then try again.',
    ]) {
      api.testFixture.mockRejectedValueOnce({ response: { status: 409, data: { detail } } });
      await act(async () => {
        fireEvent.click(screen.getByText('Identify'));
      });
      expect(screen.getByTestId('fixture-card-message').textContent).toBe(detail);
      expect((screen.getByText('Identify').closest('button') as HTMLButtonElement).disabled).toBe(false);
    }
  });

  it('switches Identify off, and says why, while the view already shows a blackout', () => {
    const { rerender } = render(
      <FixtureActions3d
        rig={RIG}
        stored
        summary={SUMMARY}
        statuses={statuses('passed')}
        viewRef={createRef<HTMLElement>()}
        onRefreshWalk={vi.fn()}
        onChanged={vi.fn()}
        blackout
      />,
    );
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    const button = () => screen.getByText('Identify').closest('button') as HTMLButtonElement;
    expect(button().disabled).toBe(true);
    expect(screen.getByTestId('fixture-card-message').textContent).toMatch(/Blackout is on/);
    fireEvent.click(button());
    expect(api.testFixture).not.toHaveBeenCalled();
    // Released: on again, with nothing said.
    rerender(
      <FixtureActions3d
        rig={RIG}
        stored
        summary={SUMMARY}
        statuses={statuses('passed')}
        viewRef={createRef<HTMLElement>()}
        onRefreshWalk={vi.fn()}
        onChanged={vi.fn()}
        blackout={false}
      />,
    );
    expect(button().disabled).toBe(false);
    expect(screen.queryByTestId('fixture-card-message')).toBeNull();
  });

  it('does not claim "not walked" before the walk is read, or when it cannot be', () => {
    renderActions('failed', true, null);
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    expect(screen.getByTestId('fixture-card-status').textContent).toContain('reading');
    expect(screen.queryByText('Find address')).toBeNull();
    expect(screen.queryByText(/16ch/)).toBeNull();
    cleanup();
    renderActions('failed', true, null, true);
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    expect(screen.getByTestId('fixture-card-status').textContent).toContain('could not be read');
    expect(screen.getByText('Walk this fixture')).toBeTruthy();
  });

  it('Walk this fixture opens the walk panel on that light', () => {
    renderActions('passed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    expect(opened.walk).toBeNull();
    fireEvent.click(screen.getByText('Walk this fixture'));
    expect(opened.walk).toMatchObject({ fixtureId: 3, label: 'Spot 3' });
  });

  it('Find address and Check DMX mode open their dialogs on that light', () => {
    renderActions('failed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    fireEvent.click(screen.getByText('Find address'));
    expect(opened.address).toEqual({ fixtureId: 3, label: 'Spot 3' });
    fireEvent.click(screen.getByText('Check DMX mode'));
    expect(opened.mode).toEqual({ fixtureId: 3, label: 'Spot 3' });
    expect(walkApi.stop).not.toHaveBeenCalled();
  });

  it('a rig that is not stored gets a card with no actions and no dialogs', () => {
    renderActions('failed', false);
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    expect(screen.queryByText('Identify')).toBeNull();
    expect(opened.walk).toBeUndefined();
  });

  it('closes from the card and on Escape', () => {
    renderActions('passed');
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(screen.queryByTestId('fixture-card-3d')).toBeNull();
    act(() => useFixtureCardStore.getState().open({ fixtureId: 3, x: 0, y: 0 }));
    fireEvent.click(screen.getByLabelText('Close'));
    expect(screen.queryByTestId('fixture-card-3d')).toBeNull();
  });
});
