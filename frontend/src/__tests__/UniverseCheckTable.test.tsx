import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import UniverseCheckTable from '../components/dashboard/UniverseCheckTable';
import { dmxApi, type UniverseCheckResult } from '../services/api';

vi.mock('../services/api', () => ({
  dmxApi: {
    universeCheck: vi.fn(),
  },
}));

const api = vi.mocked(dmxApi);

const result = (extra: Partial<UniverseCheckResult> = {}): UniverseCheckResult => ({
  status: 'ok',
  reason: 'Every patched universe (0 and 1) goes out of DOCK.',
  target: '2.0.0.50',
  target_mode: 'unicast',
  node: null,
  universes: [],
  patched_universes: [],
  node_universes: [],
  missing: [],
  node_only: [],
  off_by_one: null,
  engine_net: 0,
  engine_subnet: 0,
  numbering: '',
  scanned_at: 1,
  ...extra,
});

// Patched on 0 and 1, the node outputs 1 and 2: the classic count-from-1 slip.
const OFF_BY_ONE = result({
  status: 'mismatch',
  reason: 'DOCK does not output universe 0, where 8 fixtures are patched: it outputs universes 1 and 2.',
  universes: [
    { universe: 0, fixtures: 8, node_outputs: false, status: 'not_output_by_node', art_net: '0:0:0' },
    { universe: 1, fixtures: 4, node_outputs: true, status: 'ok', art_net: '0:0:1' },
    { universe: 2, fixtures: 0, node_outputs: true, status: 'node_only', art_net: '0:0:2' },
  ],
  missing: [0],
  node_only: [2],
  off_by_one: {
    shift: 1,
    both_ways: false,
    suggested_universes: [1, 2],
    message: 'Probably off by one: every patched universe is exactly one below one the node outputs.',
  },
});

describe('UniverseCheckTable', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });
  afterEach(cleanup);

  it('loads from the last scan without scanning, one row per universe', async () => {
    api.universeCheck.mockResolvedValue(OFF_BY_ONE);

    render(<UniverseCheckTable />);

    const missing = await screen.findByTestId('universe-row-0');
    expect(api.universeCheck).toHaveBeenCalledTimes(1);
    expect(api.universeCheck).toHaveBeenCalledWith(false);
    expect(missing.getAttribute('data-status')).toBe('not_output_by_node');
    const cells = within(missing).getAllByRole('cell').map((c) => c.textContent);
    expect(cells).toEqual(['0', '0:0:0', '8', 'no', 'Not output']);
    expect(within(screen.getByTestId('universe-row-1')).getByText('OK')).toBeTruthy();
    expect(within(screen.getByTestId('universe-row-1')).getByText('yes')).toBeTruthy();
    expect(within(screen.getByTestId('universe-row-2')).getByText('Nothing patched')).toBeTruthy();
    expect(screen.getByTestId('universe-check').getAttribute('data-status')).toBe('mismatch');
    expect(screen.getByTestId('universe-check-reason').textContent).toContain('does not output universe 0');
    expect(screen.getByTestId('universe-off-by-one').textContent).toContain('Probably off by one');
  });

  it('Re-check asks for a fresh scan and shows the new answer', async () => {
    api.universeCheck.mockResolvedValueOnce(OFF_BY_ONE).mockResolvedValueOnce(
      result({
        universes: [
          { universe: 0, fixtures: 8, node_outputs: true, status: 'ok', art_net: '0:0:0' },
          { universe: 1, fixtures: 4, node_outputs: true, status: 'ok', art_net: '0:0:1' },
        ],
        scan_warnings: ['Port 6454 is in use by another program on this computer.'],
      })
    );

    render(<UniverseCheckTable />);
    await screen.findByTestId('universe-off-by-one');

    fireEvent.click(screen.getByTestId('universe-recheck'));

    await waitFor(() => expect(api.universeCheck).toHaveBeenLastCalledWith(true));
    await waitFor(() =>
      expect(screen.getByTestId('universe-row-0').getAttribute('data-status')).toBe('ok')
    );
    expect(screen.queryByTestId('universe-off-by-one')).toBeNull();
    expect(screen.queryByTestId('universe-row-2')).toBeNull();
    expect(screen.getByText('Port 6454 is in use by another program on this computer.')).toBeTruthy();
  });

  it('shows an unknown answer with its reason and question marks', async () => {
    api.universeCheck.mockResolvedValue(
      result({
        status: 'unknown',
        target: '255.255.255.255',
        target_mode: 'broadcast',
        reason: 'Output is a broadcast (255.255.255.255), so there is no single node to compare with.',
        universes: [{ universe: 0, fixtures: 3, node_outputs: null, status: 'unknown', art_net: '0:0:0' }],
      })
    );

    render(<UniverseCheckTable />);

    const row = await screen.findByTestId('universe-row-0');
    expect(within(row).getByText('?')).toBeTruthy();
    expect(within(row).getByText('Unknown')).toBeTruthy();
    expect(screen.getByTestId('universe-check-reason').textContent).toContain('broadcast');
  });

  it('a changed refreshKey loads again; a failure says so without breaking', async () => {
    api.universeCheck.mockRejectedValueOnce(new Error('offline')).mockResolvedValueOnce(OFF_BY_ONE);

    const { rerender } = render(<UniverseCheckTable refreshKey={1} />);
    expect(await screen.findByText('The universe check could not be read.')).toBeTruthy();

    rerender(<UniverseCheckTable refreshKey={2} />);

    expect(await screen.findByTestId('universe-row-0')).toBeTruthy();
    expect(api.universeCheck).toHaveBeenCalledTimes(2);
    expect(screen.queryByText('The universe check could not be read.')).toBeNull();
  });
});
