import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import BuskingStatusView, { governorText, palettesText } from '../components/dashboard/BuskingStatus';
import type { BuskingStatus, PaletteStatus } from '../services/api';

const palettes = (over: Partial<PaletteStatus> = {}): PaletteStatus => ({
  settings: { colour: 'designed', gobo: 'off', position: 'looks' },
  defaults: { colour: 'designed', gobo: 'off', position: 'looks' },
  colour: { mode: 'designed', scheme: null, label: null, kind: null, turn: null, colours: null },
  gobo: { mode: 'off', palette: null, label: null, fixtures: 0, waiting: 0, changes_dark: 0, changes_phrase: 0 },
  position: { mode: 'looks', palette: null, label: null, room_targets: [] },
  ...over,
});

const busking = (p?: PaletteStatus): BuskingStatus => ({
  governor: {
    state: 'holding', min_hold_bars: 2, bars_since_change: 1,
    last_change: { kind: 'beam', bar: 9, section: 'verse', ago_s: 1, recalled: false, reason: 'phrase 1',
      density: 'normal' },
    density: 'normal', deferred: 0, recalls: 0, identities: {}, history: [], energy_tier: 'mid', bar_energy: 0.5,
    clock_locked: true,
  },
  venue: { style: 'club', styles: ['club', 'stage'], default: 'club', full_black_allowed: true, blackouts: true,
    shutter_fx: true, fade_s: 0, key_floor: 0 },
  restraint: { level: 0.5, open: ['blinders'], reserved: ['fast_chase', 'strobe', 'full_rig'],
    opens_at: { blinders: 0.45, fast_chase: 0.6, strobe: 0.7, full_rig: 0.85 }, music_s: 30, energy_tier: 'mid',
    withheld: { blinders: 0, fast_chase: 0, strobe: 0, full_rig: 0 } },
  palettes: p,
});

describe('palette status line', () => {
  afterEach(() => cleanup());

  it('words the defaults: the show as it was', () => {
    expect(palettesText(palettes())).toBe('Palettes: colour designed (default) · gobo off · position from the looks');
  });

  it('words the libraries in use: scheme, gobo palette with heads waiting for black, focus point', () => {
    const p = palettes({
      settings: { colour: 'library', gobo: 'auto', position: 'focus' },
      colour: { mode: 'library', scheme: 'purple_gold', label: 'purple / gold', kind: 'pair', turn: 1,
        colours: [[0.8, 0.1, 1], [1, 0.75, 0], [0.8, 0.1, 1]] },
      gobo: { mode: 'auto', palette: 'soft_texture', label: 'soft texture', fixtures: 6, waiting: 2,
        changes_dark: 4, changes_phrase: 1 },
      position: { mode: 'focus', palette: 'audience', label: 'audience', room_targets: ['audience', 'floor'] },
    });
    expect(palettesText(p)).toBe(
      'Palettes: colour purple / gold (pair) · gobo soft texture on 6 heads, 2 waiting for black · '
      + 'position audience (room)',
    );
  });

  it('names the profiles own gobo slots in use, and only when there are some', () => {
    const gobo = { mode: 'auto' as const, palette: 'soft_texture', label: 'soft texture', fixtures: 6, waiting: 0,
      changes_dark: 4, changes_phrase: 1, tabled: 4 };
    expect(palettesText(palettes({ gobo: { ...gobo, slots: ['Dots', 'Leaves breakup'] } })))
      .toContain('gobo soft texture (Dots, Leaves breakup) on 6 heads');
    expect(palettesText(palettes({ gobo: { ...gobo, slots: [] } }))).toContain('gobo soft texture on 6 heads');
  });

  it('says when a library waits for the next change point, and a rig with no gobo wheels', () => {
    const p = palettes({
      colour: { mode: 'library', scheme: null, label: null, kind: null, turn: null, colours: null },
      gobo: { mode: 'auto', palette: null, label: null, fixtures: 0, waiting: 0, changes_dark: 0, changes_phrase: 0 },
      position: { mode: 'focus', palette: null, label: null, room_targets: [] },
    });
    expect(palettesText(p)).toBe('Palettes: colour library, from the next change · gobo: no gobo wheels in this rig'
      + ' · position focus, from the next change');
  });

  it('names a gobo palette change in the governor line', () => {
    expect(governorText(busking(palettes()))).toContain('last: gobo palette on bar 9');
  });

  it('is read only, and absent on a backend without palettes', () => {
    const { container } = render(<BuskingStatusView status={busking(palettes())} />);
    expect(screen.getByTestId('busking-palettes').textContent).toContain('Palettes: colour designed (default)');
    expect(container.querySelectorAll('button, input, select, [role="slider"], [role="switch"]').length).toBe(0);
    cleanup();
    render(<BuskingStatusView status={busking(undefined)} />);
    expect(screen.queryByTestId('busking-palettes')).toBeNull();
  });
});
