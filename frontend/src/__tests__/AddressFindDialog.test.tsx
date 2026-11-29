import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import AddressFindDialog from '../components/rig/AddressFindDialog';
import { functionWalkApi } from '../services/api';
import type { AddressCandidate, AddressChangePlan, AddressFindPayload, AddressFindState } from '../utils/functionWalk';

vi.mock('../services/api', () => ({
  functionWalkApi: {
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

const CANDIDATES: AddressCandidate[] = [
  {
    universe: 0, dmx_address: 2, kind: 'off_by_one', likely: true,
    reason: 'One above the patched address 1: an off-by-one when it was set.',
    address_label: '1.002', footprint: '1.002-008',
  },
  {
    universe: 0, dmx_address: 10, kind: 'swapped_digits', likely: true,
    reason: 'The patched address 001 with its digits swapped (010).',
    address_label: '1.010', footprint: '1.010-016',
  },
];

const state = (index: number, over: Partial<AddressFindState> = {}): AddressFindState => ({
  find_id: 'f1',
  rig_id: 3,
  fixture_id: 7,
  label: 'Wash 1',
  status: 'running',
  released_reason: null,
  holding: true,
  patched: { universe: 0, dmx_address: 1, address_label: '1.001', footprint: '1.001-007' },
  channel_count: 7,
  index,
  count: 500,
  likely_count: 12,
  candidate: CANDIDATES[index],
  chosen: null,
  idle_timeout_s: 120,
  idle_seconds_left: 120,
  ...over,
});

const payload = (find: AddressFindState | null, over: Partial<AddressFindPayload> = {}): AddressFindPayload => ({
  rig_id: 3,
  find,
  output_blocked_reason: null,
  idle_timeout_s: 120,
  ...over,
});

const PLAN: AddressChangePlan = {
  rig_id: 3,
  dry_run: true,
  fixture_id: 7,
  label: 'Wash 1',
  channel_count: 7,
  before: { universe: 0, dmx_address: 1, address_label: '1.001', footprint: '1.001-007' },
  after: { universe: 0, dmx_address: 10, address_label: '1.010', footprint: '1.010-016' },
  collisions: [],
  refused: false,
  locked: false,
  walk_goes_stale: true,
  undo: null,
  message: 'Would move Wash 1 from 1.001-007 to 1.010-016.',
};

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

const TARGET = { fixtureId: 7, label: 'Wash 1' };

const renderDialog = (props: Partial<Parameters<typeof AddressFindDialog>[0]> = {}) => {
  const handlers = {
    onStopWalk: vi.fn(async () => undefined),
    onClose: vi.fn(),
    onChanged: vi.fn(),
    onRewalk: vi.fn(),
  };
  render(<AddressFindDialog rigId={3} target={TARGET} walkRunning={false} {...handlers} {...props} />);
  return handlers;
};

describe('AddressFindDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    FakeSocket.opened = [];
    FakeSocket.closed = 0;
    vi.stubGlobal('WebSocket', FakeSocket);
    api.addressFind.mockResolvedValue(payload(state(0)));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('lights nothing until asked, then shows the likeliest address and why', async () => {
    api.startAddressFind.mockResolvedValue(payload(state(0)));
    const handlers = renderDialog({ walkRunning: true });
    expect(screen.getByTestId('address-find-intro')).toBeTruthy();
    expect(api.startAddressFind).not.toHaveBeenCalled();
    expect(screen.getByText(/running walk will be stopped first/)).toBeTruthy();

    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();
    expect(handlers.onStopWalk).toHaveBeenCalled();
    expect(api.startAddressFind).toHaveBeenCalledWith(3, 7, null);
    expect(screen.getByTestId('address-find-address').textContent).toBe('1.002');
    expect(screen.getByTestId('address-find-reason').textContent).toMatch(/off-by-one/);
    expect(screen.getByText('Off by one')).toBeTruthy();
    expect(screen.getByTestId('address-find-progress').textContent).toMatch(/Address 1 of 500/);
    // Held while the dialog is open: the dead-man socket is up.
    expect(FakeSocket.opened[0]).toContain('address-find');
  });

  it('passes another universe counted from 1 as 0-based, and refuses a bad one', async () => {
    api.startAddressFind.mockResolvedValue(payload(state(0)));
    renderDialog();
    fireEvent.change(screen.getByTestId('address-find-universe'), { target: { value: 'two' } });
    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();
    expect(api.startAddressFind).not.toHaveBeenCalled();
    expect(screen.getByTestId('address-find-error')).toBeTruthy();
    fireEvent.change(screen.getByTestId('address-find-universe'), { target: { value: '2' } });
    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();
    expect(api.startAddressFind).toHaveBeenCalledWith(3, 7, 1);
  });

  it('steps Next and Back, then That one lit, Change address, Undo and Re-walk', async () => {
    api.startAddressFind.mockResolvedValue(payload(state(0)));
    api.addressFindNext.mockResolvedValue(payload(state(1)));
    api.addressFindBack.mockResolvedValue(payload(state(0)));
    const handlers = renderDialog();
    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();

    fireEvent.click(screen.getByTestId('address-find-next'));
    await flush();
    expect(api.addressFindNext).toHaveBeenCalledWith(3, 'f1');
    expect(screen.getByTestId('address-find-address').textContent).toBe('1.010');
    fireEvent.click(screen.getByRole('button', { name: 'Back' }));
    await flush();
    expect(screen.getByTestId('address-find-address').textContent).toBe('1.002');
    fireEvent.click(screen.getByTestId('address-find-next'));
    await flush();

    api.addressFindLit.mockResolvedValue(
      payload(state(1, { status: 'released', released_reason: 'found', holding: false, chosen: CANDIDATES[1] }), { plan: PLAN })
    );
    fireEvent.click(screen.getByTestId('address-find-lit'));
    await flush();
    expect(api.addressFindLit).toHaveBeenCalledWith(3, 'f1');
    expect(screen.getByTestId('address-find-before').textContent).toBe('1.001');
    expect(screen.getByTestId('address-find-after').textContent).toBe('1.010');
    expect(screen.getByTestId('address-find-collisions').textContent).toMatch(/walk it again/);
    // Let go: the socket closed with the hold.
    expect(FakeSocket.closed).toBeGreaterThan(0);
    expect(api.changeAddress).not.toHaveBeenCalled();

    api.changeAddress.mockResolvedValue({
      ...PLAN,
      dry_run: false,
      undo: { token: 'tok', label: 'Undo address change' },
      message: 'Moved Wash 1 to 1.010-016.',
    });
    fireEvent.click(screen.getByTestId('address-find-apply'));
    await flush();
    expect(api.changeAddress).toHaveBeenCalledWith(3, 7, 0, 10, false);
    expect(screen.getByTestId('address-find-done').textContent).toMatch(/Moved Wash 1/);
    expect(handlers.onChanged).toHaveBeenCalledWith(7, { label: 'Wash 1', addressLabel: '1.010', token: 'tok' });

    api.undoAddressChange.mockResolvedValue({ rig_id: 3, restored: [], message: 'Undid the address change.' });
    fireEvent.click(screen.getByTestId('address-find-undo'));
    await flush();
    expect(api.undoAddressChange).toHaveBeenCalledWith(3, 'tok');
    expect(handlers.onChanged).toHaveBeenLastCalledWith(7, null);
    expect(screen.queryByTestId('address-find-undo')).toBeNull();

    fireEvent.click(screen.getByTestId('address-find-rewalk'));
    expect(handlers.onRewalk).toHaveBeenCalledWith(7);
  });

  it('shows a refused move and does not offer Change address', async () => {
    api.startAddressFind.mockResolvedValue(payload(state(0)));
    api.addressFindLit.mockResolvedValue(
      payload(state(0, { status: 'released', released_reason: 'found', holding: false }), {
        plan: { ...PLAN, refused: true, locked: true, message: "Wash 1's address is locked. Nothing was changed." },
      })
    );
    renderDialog();
    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();
    fireEvent.click(screen.getByTestId('address-find-lit'));
    await flush();
    expect(screen.getByTestId('address-find-refused').textContent).toMatch(/locked/);
    expect((screen.getByTestId('address-find-apply') as HTMLButtonElement).disabled).toBe(true);
  });

  it('Stop lets go and offers to start again; closing while held stops it', async () => {
    api.startAddressFind.mockResolvedValue(payload(state(0)));
    api.stopAddressFind.mockResolvedValue(payload(null, { stopped: true }));
    const handlers = renderDialog();
    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await flush();
    expect(api.stopAddressFind).toHaveBeenCalledWith(3);
    expect(screen.getByRole('button', { name: 'Start again' })).toBeTruthy();
    // The stop answer has no find: the last address stays on screen, marked let go.
    expect(screen.getByTestId('address-find-released').textContent).toMatch(/stopped/);
    expect(screen.getByTestId('address-find-address').textContent).toBe('1.002');
    expect(screen.queryByTestId('address-find-lit-now')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Start again' }));
    fireEvent.click(screen.getByTestId('address-find-start'));
    await flush();
    api.stopAddressFind.mockClear();
    fireEvent.click(screen.getByRole('button', { name: 'Stop and close' }));
    expect(api.stopAddressFind).toHaveBeenCalledWith(3);
    expect(handlers.onClose).toHaveBeenCalled();
  });

  it('says so when the box let go after two minutes idle', async () => {
    vi.useFakeTimers();
    try {
      api.startAddressFind.mockResolvedValue(payload(state(0)));
      api.addressFind.mockResolvedValue(
        payload(state(0, { status: 'released', released_reason: 'idle', holding: false }))
      );
      renderDialog();
      fireEvent.click(screen.getByTestId('address-find-start'));
      await flush();
      await act(async () => {
        vi.advanceTimersByTime(2100);
      });
      await flush();
      expect(screen.getByTestId('address-find-released').textContent).toMatch(/two minutes/);
      expect(screen.queryByTestId('address-find-lit')).toBeNull();
    } finally {
      vi.useRealTimers();
    }
  });
});
