import { describe, expect, it, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import SmartHitsStatusView, { agoText, lastHitText, nextDropText } from '../components/dashboard/SmartHitsStatus';
import type { SmartHitsStatus } from '../services/api';

const status = (over: Partial<SmartHitsStatus> = {}): SmartHitsStatus => ({
  enabled: true,
  sensitivity: 0.5,
  engaged: true,
  last_hit: {
    type: 'drop', time: 30.3, ago_s: 2.04, beat: 64, at: { bar: 16, beat: 1 },
    fixtures: ['rf0', 'rf1'], fixture_count: 18, source: 'build', late_ms: 12.4,
  },
  next_drop: {
    source: 'predicted', phase: 'drain', confidence: 0.82, beat: 96, at: { bar: 24, beat: 1 },
    in_beats: 2.5, in_s: 1.17,
  },
  build: { watching: true, anchor_bar: 16, confidence: 0.9, rise: 1, riser: 0.4, roll: 1 },
  counts: { drop: 1, impact: 0, accent: 7, pop: 0 },
  debounced: 5,
  skipped_for_flash_limit: 2,
  cancelled_drops: 0,
  history: [],
  accent_order: ['rf7', 'rf2'],
  ...over,
});

describe('SmartHitsStatusView', () => {
  afterEach(() => cleanup());

  it('shows the last hit with its type, time, place in the bar and size', () => {
    render(<SmartHitsStatusView status={status()} />);
    expect(screen.getByTestId('hits-state').textContent).toBe('Smart hits: on · sensitivity 50%');
    expect(screen.getByTestId('hits-last').textContent).toBe(
      'Last hit: Drop hit (whole rig) · 2 s ago · on bar 17 beat 1 · 18 fixtures · 12 ms after the beat');
  });

  it('shows the next anticipated drop and whether the rig is draining for it', () => {
    render(<SmartHitsStatusView status={status()} />);
    expect(screen.getByTestId('hits-next').textContent).toBe(
      'Next drop: in 2.5 beats (1.2 s) on bar 25 beat 1 · predicted 82% · draining');
    expect(screen.getByTestId('hits-skipped').textContent).toBe('2 skipped (flash limit)');
  });

  it('words a quiet state, a build being watched and off', () => {
    expect(lastHitText(status({ last_hit: null }))).toBe('Last hit: none yet');
    expect(nextDropText(status({ next_drop: null }))).toBe('Next drop: watching a build (90%)');
    expect(nextDropText(status({ next_drop: null, build: { ...status().build, watching: false } })))
      .toBe('Next drop: none anticipated');
    expect(agoText(0.2)).toBe('just now');
    render(<SmartHitsStatusView status={status({ enabled: false })} />);
    expect(screen.getByTestId('hits-state').textContent).toBe('Smart hits: off');
    expect(screen.queryByTestId('hits-last')).toBeNull();
  });

  it('is read only: no buttons, switches or sliders', () => {
    render(<SmartHitsStatusView status={status()} />);
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.queryAllByRole('slider')).toHaveLength(0);
  });

  it('renders nothing without a status', () => {
    const { container } = render(<SmartHitsStatusView status={undefined} />);
    expect(container.textContent).toBe('');
  });
});
