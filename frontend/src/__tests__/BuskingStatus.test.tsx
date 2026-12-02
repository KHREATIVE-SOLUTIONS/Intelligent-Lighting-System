import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import BuskingStatusView, { governorText, restraintText, venueText } from '../components/dashboard/BuskingStatus';
import type { BuskingStatus } from '../services/api';

const status = (over: Partial<BuskingStatus> = {}): BuskingStatus => ({
  governor: {
    state: 'holding',
    min_hold_bars: 2,
    bars_since_change: 1,
    last_change: {
      kind: 'colour', bar: 17, section: 'verse', ago_s: 3.2, recalled: false, reason: 'phrase 2', density: 'normal',
    },
    density: 'normal',
    deferred: 0,
    recalls: 1,
    identities: { verse: 'stagger_subtle', chorus: 'bass_heavy_bump' },
    history: [],
    energy_tier: 'mid',
    bar_energy: 0.5,
    clock_locked: true,
  },
  venue: {
    style: 'club', styles: ['club', 'stage'], default: 'club', full_black_allowed: true,
    blackouts: true, shutter_fx: true, fade_s: 0, key_floor: 0,
  },
  restraint: {
    level: 0.35,
    open: [],
    reserved: ['blinders', 'fast_chase', 'strobe', 'full_rig'],
    opens_at: { blinders: 0.45, fast_chase: 0.6, strobe: 0.75, full_rig: 0.85 },
    music_s: 12,
    energy_tier: 'mid',
    withheld: { blinders: 0, fast_chase: 0, strobe: 2, full_rig: 0 },
  },
  ...over,
});

describe('BuskingStatusView', () => {
  afterEach(() => cleanup());

  it('words the governor, the venue and the budget', () => {
    const s = status();
    expect(governorText(s)).toBe('Look changes: holding (1 of 2 bars) · last: colour on bar 17, 3 s ago · energy mid');
    expect(venueText(s)).toBe('Venue: club · full black allowed');
    expect(restraintText(s)).toBe('Reserve: 35% · held: blinders, fastest chases, strobe, full rig');
  });

  it('words stage mode and a recalled section look', () => {
    const s = status({
      venue: { ...status().venue, style: 'stage', full_black_allowed: false, blackouts: false, shutter_fx: false,
        fade_s: 0.6, key_floor: 0.3 },
    });
    s.governor.last_change = { ...s.governor.last_change!, kind: 'section', recalled: true };
    expect(venueText(s)).toBe('Venue: stage · fades 0.6 s · key light 30% · no strobe or blackout');
    expect(governorText(s)).toContain('last: section look (recalled) on bar 17');
  });

  it('is read only: no buttons, switches or sliders', () => {
    const { container } = render(<BuskingStatusView status={status()} />);
    expect(screen.getByTestId('busking-governor')).toBeTruthy();
    expect(screen.getByText('verse: stagger_subtle')).toBeTruthy();
    expect(container.querySelectorAll('button, input, [role="slider"], [role="switch"]').length).toBe(0);
  });

  it('renders nothing without a status', () => {
    const { container } = render(<BuskingStatusView status={undefined} />);
    expect(container.innerHTML).toBe('');
  });
});
