import { describe, expect, it, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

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
  },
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
});
