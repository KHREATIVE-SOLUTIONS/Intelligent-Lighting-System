import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import BuskingPanel, { BUSKING_KEEPALIVE_MS } from '../components/dashboard/BuskingPanel';
import MasterControl from '../components/dashboard/MasterControl';
import { buskingApi, masterApi, type BuskingState } from '../services/api';

vi.mock('../services/api', () => ({
  buskingApi: {
    get: vi.fn(),
    setGrandMaster: vi.fn(),
    setBlackout: vi.fn(),
    setFreeze: vi.fn(),
    setColour: vi.fn(),
    clearColour: vi.fn(),
    press: vi.fn(),
    keepalive: vi.fn(),
    release: vi.fn(),
    reset: vi.fn(),
  },
  masterApi: {
    get: vi.fn(),
    setGrandMaster: vi.fn(),
    blackout: vi.fn(),
    restore: vi.fn(),
  },
}));

vi.mock('../services/websocket', () => ({
  audioWebSocket: { on: vi.fn(), off: vi.fn() },
}));

const api = vi.mocked(buskingApi);
const master = vi.mocked(masterApi);
const flush = () => act(async () => {});

const makeState = (overrides: Partial<BuskingState> = {}): BuskingState => ({
  grand_master: 0.8,
  grand_master_percent: 80,
  blackout: { active: false, level: 1, latched: false, fade_s: 0.2 },
  freeze: { active: false, releasing: false, release_s: 0.5 },
  colour: { active: false, name: null, rgb: null, group: null, fade_s: 0.3 },
  flash: { active: false, group: null },
  strobe: { active: false, group: null, cap_hz: 3, rate_hz: 2.727 },
  deadman_s: 2,
  auto_releases: 0,
  palette: [
    { name: 'red', label: 'Red', red: 1, green: 0, blue: 0 },
    { name: 'blue', label: 'Blue', red: 0, green: 0, blue: 1 },
  ],
  groups: [
    { id: 'all', name: 'All fixtures', count: 4 },
    { id: 'left', name: 'Left Side', count: 2 },
  ],
  any_active: false,
  ...overrides,
});

describe('BuskingPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    const state = makeState();
    api.get.mockResolvedValue(state);
    for (const fn of [
      api.setGrandMaster, api.setBlackout, api.setFreeze, api.setColour, api.clearColour,
      api.press, api.keepalive, api.release, api.reset,
    ]) {
      fn.mockResolvedValue(state);
    }
    master.get.mockResolvedValue({ grand_master: 1, blackout: false, output_master: 1 });
    master.blackout.mockResolvedValue(undefined);
  });
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('sends blackout, freeze, colour, clear and reset to the API', async () => {
    render(<BuskingPanel />);
    await flush();
    expect(screen.getByTestId('busking-grand-master').textContent).toBe('80%');

    fireEvent.click(screen.getByRole('button', { name: /blackout/i }));
    expect(api.setBlackout).toHaveBeenCalledWith(true);

    fireEvent.click(screen.getByRole('button', { name: /freeze/i }));
    expect(api.setFreeze).toHaveBeenCalledWith(true);

    fireEvent.click(screen.getByRole('button', { name: 'Colour Red' }));
    expect(api.setColour).toHaveBeenCalledWith('red', null);

    fireEvent.click(screen.getByRole('button', { name: 'Group Left Side' }));
    fireEvent.click(screen.getByRole('button', { name: 'Colour Blue' }));
    expect(api.setColour).toHaveBeenLastCalledWith('blue', 'left');

    fireEvent.click(screen.getByRole('button', { name: /reset all/i }));
    expect(api.reset).toHaveBeenCalledTimes(1);
    await flush();
  });

  it('goes dark when the engine state is unknown', async () => {
    api.get.mockRejectedValue(new Error('offline'));
    render(<BuskingPanel />);
    await flush();
    const button = screen.getByRole('button', { name: /blackout/i }) as HTMLButtonElement;
    expect(button.disabled).toBe(false);
    fireEvent.click(button);
    expect(api.setBlackout).toHaveBeenCalledWith(true);
    await flush();
  });

  it('holds flash with keepalives and releases on pointer up', async () => {
    vi.useFakeTimers();
    render(<BuskingPanel />);
    await flush();
    const flash = screen.getByRole('button', { name: /hold flash/i });

    fireEvent.pointerDown(flash);
    expect(api.press).toHaveBeenCalledWith('flash', null);
    await act(async () => {
      vi.advanceTimersByTime(BUSKING_KEEPALIVE_MS * 2 + 10);
    });
    expect(api.keepalive).toHaveBeenCalledTimes(2);
    expect(api.keepalive).toHaveBeenCalledWith('flash');

    fireEvent.pointerUp(flash);
    expect(api.release).toHaveBeenCalledWith('flash');
    await act(async () => {
      vi.advanceTimersByTime(BUSKING_KEEPALIVE_MS * 4);
    });
    expect(api.keepalive).toHaveBeenCalledTimes(2);
  });

  it('releases a held strobe when the pointer leaves or is cancelled, on the chosen group', async () => {
    render(<BuskingPanel />);
    await flush();
    fireEvent.click(screen.getByRole('button', { name: 'Group Left Side' }));
    const strobe = screen.getByRole('button', { name: /hold strobe/i });

    fireEvent.pointerDown(strobe);
    expect(api.press).toHaveBeenCalledWith('strobe', 'left');
    fireEvent.pointerLeave(strobe);
    expect(api.release).toHaveBeenCalledWith('strobe');

    fireEvent.pointerDown(strobe);
    fireEvent.pointerCancel(strobe);
    expect(api.release).toHaveBeenCalledTimes(2);
    // A second leave with nothing held sends nothing.
    fireEvent.pointerLeave(strobe);
    expect(api.release).toHaveBeenCalledTimes(2);
    await flush();
  });

  it('lets go of a held flash when the window loses focus', async () => {
    render(<BuskingPanel />);
    await flush();
    fireEvent.pointerDown(screen.getByRole('button', { name: /hold flash/i }));
    fireEvent.blur(window);
    expect(api.release).toHaveBeenCalledWith('flash');
    await flush();
  });

  it('answers B, F and a held space bar', async () => {
    render(<BuskingPanel />);
    await flush();

    fireEvent.keyDown(window, { key: 'b' });
    expect(api.setBlackout).toHaveBeenCalledWith(true);
    fireEvent.keyDown(window, { key: 'f' });
    expect(api.setFreeze).toHaveBeenCalledWith(true);

    fireEvent.keyDown(window, { key: ' ', code: 'Space' });
    fireEvent.keyDown(window, { key: ' ', code: 'Space', repeat: true });
    expect(api.press).toHaveBeenCalledTimes(1);
    expect(api.press).toHaveBeenCalledWith('flash', null);
    fireEvent.keyUp(window, { key: ' ', code: 'Space' });
    expect(api.release).toHaveBeenCalledWith('flash');
    await flush();
  });

  it('ignores the shortcuts while typing in a text field', async () => {
    render(
      <>
        <input aria-label="notes" />
        <textarea aria-label="more notes" />
        <BuskingPanel />
      </>
    );
    await flush();
    for (const label of ['notes', 'more notes']) {
      const field = screen.getByLabelText(label);
      fireEvent.keyDown(field, { key: 'b' });
      fireEvent.keyDown(field, { key: 'F' });
      fireEvent.keyDown(field, { key: ' ', code: 'Space' });
      fireEvent.keyUp(field, { key: ' ', code: 'Space' });
    }
    expect(api.setBlackout).not.toHaveBeenCalled();
    expect(api.setFreeze).not.toHaveBeenCalled();
    expect(api.press).not.toHaveBeenCalled();
    expect(api.release).not.toHaveBeenCalled();
  });

  it('still answers the keys after the grand master slider has focus', async () => {
    render(<BuskingPanel />);
    await flush();
    const slider = screen.getByRole('slider', { name: /busking grand master/i });
    slider.focus();
    fireEvent.keyDown(slider, { key: 'b' });
    expect(api.setBlackout).toHaveBeenCalledWith(true);
    fireEvent.keyDown(slider, { key: 'f' });
    expect(api.setFreeze).toHaveBeenCalledWith(true);
    await flush();
  });

  it('says so when the venue has strobing switched off', async () => {
    api.get.mockResolvedValue(
      makeState({ strobe: { active: false, group: null, cap_hz: 0, rate_hz: 0, blocked: true } })
    );
    render(<BuskingPanel />);
    await flush();
    expect(screen.getByRole('button', { name: /strobe off \(venue\)/i })).toBeTruthy();
  });

  it('takes B from the header blackout while it is on screen, so one press toggles once', async () => {
    const { unmount } = render(
      <>
        <MasterControl />
        <BuskingPanel />
      </>
    );
    await flush();
    fireEvent.keyDown(window, { key: 'b' });
    await flush();
    expect(api.setBlackout).toHaveBeenCalledTimes(1);
    expect(master.blackout).not.toHaveBeenCalled();
    unmount();

    // Without the panel the header has B back.
    render(<MasterControl />);
    await flush();
    fireEvent.keyDown(window, { key: 'b' });
    await flush();
    expect(master.blackout).toHaveBeenCalledTimes(1);
  });

  it('shows every active override', async () => {
    api.get.mockResolvedValue(
      makeState({
        blackout: { active: true, level: 0, latched: true, fade_s: 0.2 },
        freeze: { active: true, releasing: false, release_s: 0.5 },
        colour: { active: true, name: 'red', rgb: [255, 0, 0], group: 'left', fade_s: 0.3 },
        flash: { active: true, group: null },
        strobe: { active: true, group: 'left', cap_hz: 3, rate_hz: 2.7 },
        any_active: true,
      })
    );
    render(<BuskingPanel />);
    await flush();
    expect(screen.getByRole('button', { name: /release blackout/i }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: /frozen/i }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: 'Colour Red' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: 'Colour Blue' }).getAttribute('aria-pressed')).toBe('false');
    expect(screen.getByRole('button', { name: /hold flash/i }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: /hold strobe/i }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByText(/red on left side/i)).toBeTruthy();

    // Released here: blackout off is what it sends.
    fireEvent.click(screen.getByRole('button', { name: /release blackout/i }));
    expect(api.setBlackout).toHaveBeenCalledWith(false);
    await flush();
  });
});
