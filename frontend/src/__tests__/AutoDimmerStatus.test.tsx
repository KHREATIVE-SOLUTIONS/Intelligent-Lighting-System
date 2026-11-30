import { describe, expect, it, vi, afterEach } from 'vitest';
import { render, screen, fireEvent, cleanup } from '@testing-library/react';
import AutoDimmerStatusView, { autoRateText, resetText } from '../components/dashboard/AutoDimmerStatus';
import type { GroupDimmerAutoStatus } from '../services/api';

const engaged: GroupDimmerAutoStatus = {
  enabled: true,
  engaged: true,
  yielding_to_drop: false,
  section: 'buildup',
  family: 'build',
  energy_tier: 'mid',
  bar_energy: 0.6,
  build_stage: 1,
  loudness_gain: 0.86,
  group: 'all',
  fixture_count: 4,
  effect: 'chase',
  description: 'chase, 1/4 beat a step',
  situation: 'build1',
  rate_beats: 0.25,
  order_mode: 'centre_out',
  reset: 'phrase',
  order: ['rf9', 'rf2', 'rf7', 'rf4'],
  layers: [
    {
      effect: 'chase',
      rate_beats: 0.25,
      rate_beats_in_use: 0.5,
      flash_limit_multiplier: 2,
      high: 0.9,
      shape: null,
      direction: 'forward',
      downbeat_only: null,
    },
  ],
  since_bar: 33,
  orders_available: ['left_to_right', 'centre_out'],
  history: [],
};

describe('AutoDimmerStatusView', () => {
  afterEach(() => cleanup());

  it('shows the automatic effect, its rate, group and order, read only', () => {
    render(<AutoDimmerStatusView auto={engaged} onToggle={() => {}} />);
    const line = screen.getByTestId('auto-dimmer-active').textContent ?? '';
    expect(line).toContain('chase, 1/4 beat a step');
    expect(line).toContain('1/4 beat a step (running 1/2 beat: flash limit)');
    expect(line).toContain('group all (4 fixtures)');
    expect(line).toContain('order centre out');
    // D6: the phase reset, read only.
    expect(line).toContain('restarts on each phrase (4 bars)');
    const chips = screen.getAllByText(/^\d+\. rf\d+$/).map((el) => el.textContent);
    expect(chips).toEqual(['1. rf9', '2. rf2', '3. rf7', '4. rf4']);
    // Nothing to hit, flash or bump: the only control is the on/off setting.
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  });

  it('says when it is waiting for playback and when it is off, and the switch sets it', () => {
    const onToggle = vi.fn();
    const { rerender } = render(<AutoDimmerStatusView auto={{ ...engaged, engaged: false }} onToggle={onToggle} />);
    expect(screen.getByText(/Waiting for playback/)).toBeTruthy();
    expect(screen.queryByTestId('auto-dimmer-active')).toBeNull();
    fireEvent.click(screen.getByRole('checkbox'));
    expect(onToggle).toHaveBeenCalledWith(false);
    rerender(<AutoDimmerStatusView auto={{ ...engaged, enabled: false }} onToggle={onToggle} />);
    expect(screen.getByText(/the look's own intensity runs/)).toBeTruthy();
  });

  it('states a rate the flash limit did not change plainly', () => {
    const wave = { ...engaged.layers[0], effect: 'wave' as const, rate_beats: 4, rate_beats_in_use: 4 };
    expect(autoRateText({ ...engaged, layers: [wave] })).toBe('4 beats a cycle');
  });

  it('names the phase reset, and says nothing of one for hits alone', () => {
    expect(resetText('bar')).toBe('restarts on each bar');
    expect(resetText('none')).toBe('no phase reset');
    expect(resetText(undefined)).toBe('');
    render(<AutoDimmerStatusView auto={{ ...engaged, reset: 'none' }} onToggle={() => {}} />);
    expect(screen.queryByTestId('auto-dimmer-reset')).toBeNull();
  });
});
