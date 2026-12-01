import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';

const status = vi.fn();
const stopAll = vi.fn();

vi.mock('../services/api', () => ({
  strobeSafetyApi: {
    status: (...a: unknown[]) => status(...a),
    stopAll: (...a: unknown[]) => stopAll(...a),
    set: vi.fn(),
  },
}));

import StrobeSafetyPanel, {
  StrobeSafetyView,
  strobeCapText,
  strobeStateText,
} from '../components/dashboard/StrobeSafetyPanel';
import type { StrobeSafetyStatus } from '../services/api';

const off: StrobeSafetyStatus = {
  enabled: false,
  armed: false,
  state: 'off',
  blocked_by: 'strobe is switched off',
  cap_hz: 10,
  effective_max_hz: 10,
  limits: { cap_hz: 10, hard_max_hz: 20, tick_half_hz: 20, venue_cap_hz: 18 },
  hard_max_hz: 20,
  min_cap_hz: 0.5,
  tick_hz: 40,
  strobing: false,
  active_hz: 0,
  shutter_fixtures: 0,
  dimmer_fixtures: 0,
};
const armed: StrobeSafetyStatus = { ...off, enabled: true, armed: true, state: 'armed', blocked_by: null };
const strobing: StrobeSafetyStatus = {
  ...armed,
  state: 'strobing',
  strobing: true,
  active_hz: 6.5,
  shutter_fixtures: 8,
  dimmer_fixtures: 4,
};

describe('strobe indicator text', () => {
  it('names the three states, with the rate while strobing', () => {
    expect(strobeStateText(off)).toBe('Strobe OFF');
    expect(strobeStateText(armed)).toBe('Strobe ARMED');
    expect(strobeStateText(strobing)).toBe('STROBING 6.5 Hz');
    expect(strobeStateText({ ...strobing, active_hz: 10 })).toBe('STROBING 10 Hz');
  });

  it('shows the cap, and the tighter limit when the venue holds it lower', () => {
    expect(strobeCapText(off)).toBe('cap 10 Hz');
    expect(strobeCapText({ ...armed, effective_max_hz: 3 })).toBe('cap 10 Hz · held to 3 Hz here');
  });
});

describe('StrobeSafetyView', () => {
  afterEach(() => cleanup());

  it('shows Strobe OFF with the cap by default', () => {
    render(<StrobeSafetyView status={off} onStopAll={() => {}} />);
    expect(screen.getByTestId('strobe-state').textContent).toBe('Strobe OFF');
    expect(screen.getByTestId('strobe-cap').textContent).toBe('cap 10 Hz');
    expect(screen.queryByTestId('strobe-where')).toBeNull();
    expect(screen.queryByTestId('strobe-blocked')).toBeNull();
  });

  it('shows ARMED, and STROBING with the rate and where it runs', () => {
    const { rerender } = render(<StrobeSafetyView status={armed} onStopAll={() => {}} />);
    expect(screen.getByTestId('strobe-state').textContent).toBe('Strobe ARMED');
    rerender(<StrobeSafetyView status={strobing} onStopAll={() => {}} />);
    expect(screen.getByTestId('strobe-state').textContent).toBe('STROBING 6.5 Hz');
    expect(screen.getByTestId('strobe-where').textContent).toBe('8 on shutters · 4 on dimmers');
    expect(screen.getByRole('status').getAttribute('aria-label')).toBe('Strobe status: STROBING 6.5 Hz');
  });

  it('says why a switched-on strobe is still off', () => {
    const blocked = { ...off, enabled: true, blocked_by: "the venue's safety profile is no_strobe" };
    render(<StrobeSafetyView status={blocked} onStopAll={() => {}} />);
    expect(screen.getByTestId('strobe-state').textContent).toBe('Strobe OFF');
    expect(screen.getByTestId('strobe-blocked').textContent).toContain('no_strobe');
  });

  it('keeps Stop All FX available when the status cannot be read', () => {
    const onStopAll = vi.fn();
    render(<StrobeSafetyView status={null} onStopAll={onStopAll} />);
    expect(screen.getByText('Strobe status not available.')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Stop All FX' }));
    expect(onStopAll).toHaveBeenCalledTimes(1);
  });

  it('has one button and no switch or slider: enabling is not done here', () => {
    render(<StrobeSafetyView status={armed} onStopAll={() => {}} />);
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Stop All FX']);
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.queryByRole('slider')).toBeNull();
  });
});

describe('StrobeSafetyPanel', () => {
  afterEach(() => cleanup());
  beforeEach(() => {
    status.mockReset();
    stopAll.mockReset();
  });

  it('loads the status and shows the indicator', async () => {
    status.mockResolvedValue(strobing);
    render(<StrobeSafetyPanel pollMs={60000} />);
    expect((await screen.findByTestId('strobe-state')).textContent).toBe('STROBING 6.5 Hz');
    expect(status).toHaveBeenCalled();
  });

  it('Stop All FX calls the stop-all route once and shows the result', async () => {
    status.mockResolvedValue(strobing);
    stopAll.mockResolvedValue({
      stopped_groups: ['Front', 'Spots'],
      auto_dimmer_was_on: true,
      auto_dimmer_enabled: false,
      strobe_was_enabled: true,
      blackout: false,
      strobe_safety: off,
    });
    render(<StrobeSafetyPanel pollMs={60000} />);
    await screen.findByTestId('strobe-state');

    fireEvent.click(screen.getByRole('button', { name: 'Stop All FX' }));

    await waitFor(() => expect(screen.getByTestId('strobe-state').textContent).toBe('Strobe OFF'));
    expect(stopAll).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('stop-all-message').textContent).toBe(
      'Stopped: 2 group effects, automatic dimmer off, strobe off.',
    );
  });

  it('says so when Stop All FX does not reach the engine', async () => {
    status.mockResolvedValue(armed);
    stopAll.mockRejectedValue(new Error('offline'));
    render(<StrobeSafetyPanel pollMs={60000} />);
    await screen.findByTestId('strobe-state');
    fireEvent.click(screen.getByRole('button', { name: 'Stop All FX' }));
    expect((await screen.findByTestId('stop-all-message')).textContent).toBe(
      'Stop All FX did not reach the engine.',
    );
    expect((screen.getByRole('button', { name: 'Stop All FX' }) as HTMLButtonElement).disabled).toBe(false);
  });
});
