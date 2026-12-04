import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';

const status = vi.fn();
const start = vi.fn();
const stop = vi.fn();
const tap = vi.fn();

vi.mock('../services/api', () => ({
  groupDimmerApi: {
    status: (...a: unknown[]) => status(...a),
    start: (...a: unknown[]) => start(...a),
    stop: (...a: unknown[]) => stop(...a),
    tap: (...a: unknown[]) => tap(...a),
    setAuto: vi.fn(),
  },
  palettesApi: { set: vi.fn() },
}));

import GroupDimmerPanel from '../components/dashboard/GroupDimmerPanel';

const running = {
  effects: [
    {
      group: 'Spots',
      effect: 'beat_bump',
      decay_ms: 180,
      downbeat_only: false,
      order_mode: 'selection',
      seed: 0,
      floor: 0,
      level: 1,
      beat_source: 'auto',
      order: ['rf7', 'rf2', 'rf9'],
      beat_source_in_use: 'audio',
      stride_beats: 2,
      hits: 4,
      skipped_for_flash_limit: 0,
    },
  ],
  tap_bpm: null,
  available_effects: ['beat_bump'],
  groups: { Spots: ['rf7', 'rf2', 'rf9'] },
};

describe('GroupDimmerPanel', () => {
  afterEach(() => cleanup());
  beforeEach(() => {
    status.mockReset();
    start.mockReset();
    stop.mockReset();
    tap.mockReset();
  });

  it('shows the active effect and the fixture order as selected, not sorted', async () => {
    status.mockResolvedValue(running);
    render(<GroupDimmerPanel />);
    const active = await screen.findByTestId('group-dimmer-active');
    expect(active.textContent).toContain('beat bump on Spots');
    expect(active.textContent).toContain('every 2 beats (flash limit)');
    const chips = screen.getAllByText(/^\d+\. rf\d+$/).map((el) => el.textContent);
    expect(chips).toEqual(['1. rf7', '2. rf2', '3. rf9']);
  });

  it('starts a beat bump on the chosen group with the settings', async () => {
    status.mockResolvedValue({ ...running, effects: [] });
    start.mockResolvedValue(running);
    render(<GroupDimmerPanel />);
    await screen.findByRole('button', { name: 'Start beat bump' });
    await waitFor(() => expect((screen.getByRole('button', { name: 'Start beat bump' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: 'Start beat bump' }));
    await waitFor(() => expect(start).toHaveBeenCalled());
    expect(start.mock.calls[0][0]).toMatchObject({ group: 'Spots', effect: 'beat_bump', decay_ms: 180, downbeat_only: false, order_mode: 'selection' });
  });

  it('offers the odd/even effect with a split and starts it', async () => {
    status.mockResolvedValue({ ...running, effects: [] });
    start.mockResolvedValue(running);
    render(<GroupDimmerPanel />);
    await screen.findByRole('button', { name: 'Start beat bump' });
    expect(screen.queryByRole('combobox', { name: 'Split' })).toBeNull();

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Effect' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Odd / even' }));
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Split' }));
    await screen.findByRole('option', { name: 'Left / right' });
    fireEvent.click(await screen.findByRole('option', { name: 'Inside / outside' }));

    await waitFor(() => expect((screen.getByRole('button', { name: 'Start odd/even' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: 'Start odd/even' }));
    await waitFor(() => expect(start).toHaveBeenCalled());
    expect(start.mock.calls[0][0]).toMatchObject({ group: 'Spots', effect: 'odd_even', split: 'inside_outside' });
  });

  it('offers a chase with direction, speed in beats, width, fade, blocks and wings, and starts it', async () => {
    status.mockResolvedValue({ ...running, effects: [] });
    start.mockResolvedValue(running);
    render(<GroupDimmerPanel />);
    await screen.findByRole('button', { name: 'Start beat bump' });

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Effect' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Chase' }));
    // The bump's own settings go; the chase's come in.
    expect(screen.queryByLabelText('Decay ms')).toBeNull();
    expect(screen.queryByText('Downbeat only')).toBeNull();
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Direction' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Bounce' }));
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Speed' }));
    await screen.findByRole('option', { name: '1/4 beat' });
    // Only this menu's options: the Direction menu may still be closing.
    const speeds = screen.getAllByRole('option').map((o) => o.textContent).filter((t) => /beat/.test(t ?? ''));
    expect(speeds).toEqual(['1/4 beat', '1/2 beat', '1 beat', '2 beats', '4 beats']);
    fireEvent.click(screen.getByRole('option', { name: '1/2 beat' }));
    fireEvent.change(screen.getByLabelText('Width'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Fade'), { target: { value: '0.25' } });
    fireEvent.change(screen.getByLabelText('Blocks'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Wings'), { target: { value: '2' } });

    await waitFor(() => expect((screen.getByRole('button', { name: 'Start chase' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: 'Start chase' }));
    await waitFor(() => expect(start).toHaveBeenCalled());
    expect(start.mock.calls[0][0]).toEqual({
      group: 'Spots', effect: 'chase', order_mode: 'selection', direction: 'bounce',
      speed_beats: 0.5, width: 2, fade: 0.25, blocks: 2, wings: 2,
    });
  });

  it('shows a running chase, its steps in selection order, the flash limit, and no hit buttons', async () => {
    status.mockResolvedValue({
      ...running,
      effects: [{
        ...running.effects[0], effect: 'chase', stride_beats: null, direction: 'forward', speed_beats: 0.25,
        width: 1, fade: 0, blocks: 1, wings: 2, slots: [['rf7', 'rf9'], ['rf2']],
        step_beats_in_use: 0.5, flash_limit_multiplier: 2,
        reset: 'phrase', resets: 2, resets_skipped_for_flash_limit: 1, first_step_beat: 12,
      }],
    });
    render(<GroupDimmerPanel />);
    const active = await screen.findByTestId('group-dimmer-active');
    expect(active.textContent).toContain('chase (forward) on Spots');
    expect(active.textContent).toContain('1/4 beat per step');
    expect(active.textContent).toContain('2 wings');
    expect(active.textContent).toContain('steps every 1/2 beat (flash limit)');
    // D6, read only: the phase reset, a reset the flash limit held back, the downbeat wait.
    expect(active.textContent).toContain('restarts on each phrase (4 bars)');
    expect(active.textContent).toContain('1 reset held back (flash limit)');
    expect(active.textContent).toContain('starts on the next downbeat');
    expect(screen.queryByRole('combobox', { name: /reset/i })).toBeNull();
    const steps = Array.from(active.querySelectorAll('[data-slot]')).map((el) => el.textContent);
    expect(steps).toEqual(['1. rf7 + rf9', '2. rf2']);
    // A configure-and-observe card: the show is automated.
    const names = screen.getAllByRole('button').map((b) => b.textContent ?? '');
    expect(names.filter((n) => /\bhit\b|flash|bump now/i.test(n))).toEqual([]);
  });

  it('offers a wave with shape, speed in beats, phase spread, duty and direction, and starts it', async () => {
    status.mockResolvedValue({ ...running, effects: [] });
    start.mockResolvedValue(running);
    render(<GroupDimmerPanel />);
    await screen.findByRole('button', { name: 'Start beat bump' });

    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Effect' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Wave' }));
    expect(screen.queryByLabelText('Decay ms')).toBeNull();
    expect(screen.queryByText('Downbeat only')).toBeNull();
    expect(screen.queryByLabelText('Duty')).toBeNull(); // pulse only
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Shape' }));
    fireEvent.click(await screen.findByRole('option', { name: 'Pulse' }));
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Speed' }));
    await screen.findByRole('option', { name: '8 beats' });
    const speeds = screen.getAllByRole('option').map((o) => o.textContent).filter((t) => /beat/.test(t ?? ''));
    expect(speeds).toEqual(['1/4 beat', '1/2 beat', '1 beat', '2 beats', '4 beats', '8 beats']);
    fireEvent.click(screen.getByRole('option', { name: '2 beats' }));
    fireEvent.mouseDown(await screen.findByRole('combobox', { name: 'Direction' }));
    await screen.findByRole('option', { name: 'Bounce' });
    // A wave has no centre-out or random: those are chase directions.
    expect(screen.queryByRole('option', { name: 'Centre out' })).toBeNull();
    fireEvent.click(screen.getByRole('option', { name: 'Reverse' }));
    fireEvent.change(screen.getByLabelText('Phase spread °'), { target: { value: '180' } });
    fireEvent.change(screen.getByLabelText('Duty'), { target: { value: '0.4' } });

    await waitFor(() => expect((screen.getByRole('button', { name: 'Start wave' }) as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getByRole('button', { name: 'Start wave' }));
    await waitFor(() => expect(start).toHaveBeenCalled());
    expect(start.mock.calls[0][0]).toEqual({
      group: 'Spots', effect: 'wave', order_mode: 'selection', direction: 'reverse', shape: 'pulse',
      cycle_beats: 2, spread_deg: 180, duty: 0.4, groups: 0, blocks: 1, wings: 1,
    });
  });

  it('shows a running wave, each fixture with its phase in selection order, and no hit buttons', async () => {
    status.mockResolvedValue({
      ...running,
      effects: [{
        ...running.effects[0], effect: 'wave', stride_beats: null, shape: 'sine', direction: 'forward',
        cycle_beats: 1, spread_deg: 360, slots: [['rf7'], ['rf2'], ['rf9']], slot_phase_deg: [0, 120, 240],
        cycle_beats_in_use: 4, flash_limit_multiplier: 4, reset: 'bar', first_step_beat: null,
      }],
    });
    render(<GroupDimmerPanel />);
    const active = await screen.findByTestId('group-dimmer-active');
    expect(active.textContent).toContain('sine wave (forward) on Spots');
    expect(active.textContent).toContain('one cycle per 1 beat');
    expect(active.textContent).toContain('cycles every 4 beats (flash limit)');
    expect(active.textContent).toContain('restarts on each bar');
    expect(active.textContent).not.toContain('starts on the next downbeat');
    const phases = Array.from(active.querySelectorAll('[data-phase]')).map((el) => el.textContent);
    expect(phases).toEqual(['rf7 · 0°', 'rf2 · 120°', 'rf9 · 240°']);
    const chips = screen.getAllByText(/^\d+\. rf\d+$/).map((el) => el.textContent);
    expect(chips).toEqual(['1. rf7', '2. rf2', '3. rf9']);
    const names = screen.getAllByRole('button').map((b) => b.textContent ?? '');
    expect(names.filter((n) => /\bhit\b|flash|bump now/i.test(n))).toEqual([]);
  });

  it('names the dimmer curve when the curve is what forced the fit (D9b), read only', async () => {
    status.mockResolvedValue({
      ...running,
      effects: [{
        ...running.effects[0], effect: 'wave', stride_beats: null, shape: 'saw', direction: 'forward',
        cycle_beats: 1, spread_deg: 360, slots: [['rf7'], ['rf2'], ['rf9']], slot_phase_deg: [0, 120, 240],
        cycle_beats_in_use: 8, flash_limit_multiplier: 8, flash_limit_curves: ['Square law'],
        reset: 'none', first_step_beat: null,
      }],
    });
    render(<GroupDimmerPanel />);
    const active = await screen.findByTestId('group-dimmer-active');
    expect(active.textContent).toContain('cycles every 8 beats (flash limit: Square law dimmer)');
    const names = screen.getAllByRole('button').map((b) => b.textContent ?? '');
    expect(names.filter((n) => /curve/i.test(n))).toEqual([]);  // no new manual control
  });

  it('words the curve note for one curve, several, or none', async () => {
    const { flashLimitWhy } = await import('../components/dashboard/GroupDimmerPanel');
    expect(flashLimitWhy(undefined)).toBe('flash limit');
    expect(flashLimitWhy([])).toBe('flash limit');
    expect(flashLimitWhy(['S-curve'])).toBe('flash limit: S-curve dimmer');
    expect(flashLimitWhy(['Square law', 'S-curve'])).toBe('flash limit: Square law and S-curve dimmers');
  });

  it('tags each fixture of a running odd/even with its side, in selection order', async () => {
    status.mockResolvedValue({
      ...running,
      effects: [{ ...running.effects[0], effect: 'odd_even', split: 'odd_even', sides: { a: ['rf7', 'rf9'], b: ['rf2'] } }],
    });
    render(<GroupDimmerPanel />);
    const active = await screen.findByTestId('group-dimmer-active');
    expect(active.textContent).toContain('odd/even (odd / even) on Spots');
    // The fixture's stride is 2 (flash limit): the sides swap every 2 beats, not 1+3 / 2+4.
    expect(active.textContent).toContain('A and B swap every 2 beats');
    const sides = Array.from(active.querySelectorAll('[data-side]')).map((el) => `${el.textContent}:${el.getAttribute('data-side')}`);
    expect(sides).toEqual(['1. rf7:A', '2. rf2:B', '3. rf9:A']);
  });
});
