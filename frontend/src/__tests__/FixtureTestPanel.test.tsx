import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import FixtureTestPanel from '../components/rig/FixtureTestPanel';
import { rigsApi } from '../services/api';
import { useDMXStore } from '../stores/dmxStore';
import type { RigFixture } from '../types';

vi.mock('../services/api', () => ({
  rigsApi: { testFixture: vi.fn(), stopFixtureTest: vi.fn(), setFixtureChannels: vi.fn() },
}));

const api = vi.mocked(rigsApi);

const FIXTURE = { id: 3, rig_id: 7, name: 'Spot 3', universe: 1, dmx_address: 41 } as unknown as RigFixture;
const BLACKOUT = 'Blackout is on, so a test light would stay dark. Release the blackout, then try again.';

const renderPanel = () => {
  const anchor = document.createElement('div');
  document.body.appendChild(anchor);
  render(<FixtureTestPanel rigId={7} fixture={FIXTURE} anchorEl={anchor} onClose={vi.fn()} />);
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
  useDMXStore.getState().setBlackout(false);
});

const disabled = (name: string) => (screen.getByText(name).closest('button') as HTMLButtonElement).disabled;

describe('FixtureTestPanel', () => {
  it('shows the box refusing Identify, in its words, and leaves the buttons usable', async () => {
    api.testFixture.mockRejectedValue({ response: { status: 409, data: { detail: BLACKOUT } } });
    renderPanel();
    await act(async () => {
      fireEvent.click(screen.getByText('Identify'));
    });
    expect(api.testFixture).toHaveBeenCalledWith(7, 3, 'identify');
    expect(screen.getByTestId('fixture-test-refusal').textContent).toBe(BLACKOUT);
    // Nothing is running: no Stop, and every test can be tried again.
    expect(screen.queryByText('Stop')).toBeNull();
    for (const name of ['Identify', 'Colors', 'Movement', 'Full']) {
      expect((screen.getByText(name).closest('button') as HTMLButtonElement).disabled).toBe(false);
    }
  });

  it('switches the tests off, and says why, while the blackout MasterControl read is on', () => {
    act(() => useDMXStore.getState().setBlackout(true));
    renderPanel();
    for (const name of ['Identify', 'Colors', 'Movement', 'Full']) expect(disabled(name)).toBe(true);
    expect(screen.getByTestId('fixture-test-refusal').textContent).toMatch(/Blackout is on/);
    fireEvent.click(screen.getByText('Identify'));
    expect(api.testFixture).not.toHaveBeenCalled();
    act(() => useDMXStore.getState().setBlackout(false));
    for (const name of ['Identify', 'Colors', 'Movement', 'Full']) expect(disabled(name)).toBe(false);
    expect(screen.queryByTestId('fixture-test-refusal')).toBeNull();
  });

  it('says a walk holds the output when that is the reason', async () => {
    const detail = 'A function walk has the output. Stop the walk first, then try again.';
    api.testFixture.mockRejectedValue({ response: { status: 409, data: { detail } } });
    renderPanel();
    await act(async () => {
      fireEvent.click(screen.getByText('Full'));
    });
    expect(screen.getByTestId('fixture-test-refusal').textContent).toBe(detail);
  });

  it('falls back to plain words when the box gives no reason, and clears it on success', async () => {
    api.testFixture.mockRejectedValueOnce(new Error('Network Error'));
    renderPanel();
    await act(async () => {
      fireEvent.click(screen.getByText('Identify'));
    });
    expect(screen.getByTestId('fixture-test-refusal').textContent).toMatch(/could not start/);
    api.testFixture.mockResolvedValueOnce({ message: 'Started identify test' });
    await act(async () => {
      fireEvent.click(screen.getByText('Identify'));
    });
    expect(screen.queryByTestId('fixture-test-refusal')).toBeNull();
    expect(screen.getByText('Stop')).toBeTruthy();
  });
});
