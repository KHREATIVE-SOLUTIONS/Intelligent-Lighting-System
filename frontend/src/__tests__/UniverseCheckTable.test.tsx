import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import UniverseCheckTable from '../components/dashboard/UniverseCheckTable';
import { dmxApi, type UniverseCheckResult } from '../services/api';

vi.mock('../services/api', () => ({
  dmxApi: {
    universeCheck: vi.fn(),
    shiftPatch: vi.fn(),
    undoShift: vi.fn(),
    offsetOutput: vi.fn(),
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

const ALL_OK = result({
  universes: [
    { universe: 1, fixtures: 8, node_outputs: true, status: 'ok', art_net: '0:0:1' },
    { universe: 2, fixtures: 4, node_outputs: true, status: 'ok', art_net: '0:0:2' },
  ],
});

const PREVIEW = {
  rig: { id: 7, name: 'Venue rig' },
  shift: 1,
  ok: true,
  dry_run: true,
  problems: [],
  moves: [
    { id: 11, name: 'Spot 1', dmx_address: 1, old_universe: 0, new_universe: 1, problem: null, detail: null },
    { id: 12, name: 'Spot 2', dmx_address: 17, old_universe: 1, new_universe: 2, problem: null, detail: null },
  ],
};

async function openFix() {
  render(<UniverseCheckTable />);
  fireEvent.click(await screen.findByTestId('universe-fix-open'));
  return screen.findByTestId('universe-fix-dialog');
}

describe('UniverseCheckTable: the off-by-one Fix', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });
  afterEach(cleanup);

  it('offers Fix only when the check has an off-by-one hint', async () => {
    api.universeCheck.mockResolvedValue(ALL_OK);
    render(<UniverseCheckTable />);
    await screen.findByTestId('universe-row-1');
    expect(screen.queryByTestId('universe-fix-open')).toBeNull();
    expect(api.shiftPatch).not.toHaveBeenCalled();
  });

  it('opening the dialog only dry-runs and shows one preview row per fixture', async () => {
    api.universeCheck.mockResolvedValue(OFF_BY_ONE);
    api.shiftPatch.mockResolvedValue(PREVIEW);

    await openFix();

    const row = await screen.findByTestId('universe-fix-move-11');
    expect(api.shiftPatch).toHaveBeenCalledTimes(1);
    expect(api.shiftPatch).toHaveBeenCalledWith(1, true);
    expect(within(row).getAllByRole('cell').map((c) => c.textContent)).toEqual(['Spot 1', '1', '0', '1', '']);
    expect(screen.getByTestId('universe-fix-move-12')).toBeTruthy();
    expect(screen.getByTestId('universe-fix-dialog').textContent).toContain('DMX addresses stay the same');
    expect(api.offsetOutput).not.toHaveBeenCalled();
  });

  it('a preview with a problem says why and disables Shift patch, not Offset output', async () => {
    api.universeCheck.mockResolvedValue(OFF_BY_ONE);
    api.shiftPatch.mockResolvedValue({
      ...PREVIEW,
      ok: false,
      problems: ['Spot 1 would land on channels 1-4 of universe 1, over Spare (3-6).'],
      moves: [{ ...PREVIEW.moves[0], problem: 'collision', detail: 'over Spare' }],
    });

    await openFix();

    expect((await screen.findByTestId('universe-fix-problems')).textContent).toContain('over Spare');
    expect(screen.getByTestId('universe-fix-move-11').getAttribute('data-problem')).toBe('collision');
    expect((screen.getByTestId('universe-fix-shift') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId('universe-fix-offset') as HTMLButtonElement).disabled).toBe(false);
  });

  it('Shift patch applies, re-runs the check, and Undo puts it back', async () => {
    api.universeCheck
      .mockResolvedValueOnce(OFF_BY_ONE)
      .mockResolvedValueOnce(ALL_OK)
      .mockResolvedValueOnce(OFF_BY_ONE);
    api.shiftPatch.mockResolvedValueOnce(PREVIEW).mockResolvedValueOnce({
      ...PREVIEW,
      dry_run: false,
      applied: true,
      undo_token: 'tok-1',
    });
    api.undoShift.mockResolvedValue({ undone: true, moves: [], live_rig_version: 2, check: OFF_BY_ONE });
    const onChanged = vi.fn();

    render(<UniverseCheckTable onChanged={onChanged} />);
    fireEvent.click(await screen.findByTestId('universe-fix-open'));
    await screen.findByTestId('universe-fix-move-11');
    fireEvent.click(screen.getByTestId('universe-fix-shift'));

    await waitFor(() => expect(api.shiftPatch).toHaveBeenLastCalledWith(1, false));
    expect(api.offsetOutput).not.toHaveBeenCalled();
    await waitFor(() => expect(screen.getByTestId('universe-check').getAttribute('data-status')).toBe('ok'));
    expect(api.universeCheck).toHaveBeenCalledTimes(2);
    expect(api.universeCheck).toHaveBeenLastCalledWith(false);
    expect(screen.getByTestId('universe-fix-notice').textContent).toContain('2 fixtures moved');
    expect(onChanged).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTestId('universe-fix-undo'));
    await waitFor(() => expect(api.undoShift).toHaveBeenCalledWith('tok-1'));
    await waitFor(() => expect(screen.getByTestId('universe-check').getAttribute('data-status')).toBe('mismatch'));
    expect(api.universeCheck).toHaveBeenCalledTimes(3);
    expect(screen.queryByTestId('universe-fix-undo')).toBeNull();
    expect(screen.getByTestId('universe-fix-notice').textContent).toContain('undone');
    expect(onChanged).toHaveBeenCalledTimes(2);
  });

  it('a refused Undo says why and keeps the patch as it is', async () => {
    api.universeCheck.mockResolvedValueOnce(OFF_BY_ONE).mockResolvedValue(ALL_OK);
    api.shiftPatch.mockResolvedValueOnce(PREVIEW).mockResolvedValueOnce({ ...PREVIEW, undo_token: 'tok-1' });
    api.undoShift.mockRejectedValue({ response: { data: { detail: 'The patch has changed since the shift.' } } });

    await openFix();
    await screen.findByTestId('universe-fix-move-11');
    fireEvent.click(screen.getByTestId('universe-fix-shift'));
    fireEvent.click(await screen.findByTestId('universe-fix-undo'));

    expect((await screen.findByTestId('universe-undo-error')).textContent).toContain('changed since');
    expect(api.universeCheck).toHaveBeenCalledTimes(2);
  });

  it('Offset output calls the offset endpoint, not the patch shift, and offers no Undo', async () => {
    api.universeCheck.mockResolvedValueOnce(OFF_BY_ONE).mockResolvedValueOnce({ ...ALL_OK, universe_offset: 1 });
    api.shiftPatch.mockResolvedValue(PREVIEW);
    api.offsetOutput.mockResolvedValue({
      universe_offset: 1,
      previous_offset: 0,
      switching: true,
      remembered: true,
      remember_error: null,
      check: ALL_OK,
    });

    await openFix();
    await screen.findByTestId('universe-fix-move-11');
    expect(screen.getByTestId('universe-fix-offset').textContent).toContain('+1');
    fireEvent.click(screen.getByTestId('universe-fix-offset'));

    await waitFor(() => expect(api.offsetOutput).toHaveBeenCalledWith(1));
    expect(api.shiftPatch).toHaveBeenCalledTimes(1); // the dry run only
    await waitFor(() => expect(screen.getByTestId('universe-check').getAttribute('data-status')).toBe('ok'));
    expect(screen.getByTestId('universe-fix-notice').textContent).toContain('offset set to +1');
    expect(screen.queryByTestId('universe-fix-undo')).toBeNull();
  });

  it('Cancel closes the dialog and changes nothing', async () => {
    api.universeCheck.mockResolvedValue(OFF_BY_ONE);
    api.shiftPatch.mockResolvedValue(PREVIEW);

    await openFix();
    await screen.findByTestId('universe-fix-move-11');
    fireEvent.click(screen.getByTestId('universe-fix-cancel'));

    await waitFor(() => expect(screen.queryByTestId('universe-fix-dialog')).toBeNull());
    expect(api.shiftPatch).toHaveBeenCalledTimes(1);
    expect(api.shiftPatch).toHaveBeenCalledWith(1, true);
    expect(api.offsetOutput).not.toHaveBeenCalled();
    expect(api.universeCheck).toHaveBeenCalledTimes(1);
  });
});
