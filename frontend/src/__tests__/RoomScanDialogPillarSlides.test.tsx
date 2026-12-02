// A scan whose only fixture change is sliding a fixture out of a pillar (slice
// 49, docs/ROOM_SCAN.md): the Room Scan dialog still sends the fixtures along,
// so what the preview warned of is what the apply does, and shows the server's
// words. A scan with nothing to move or slide sends none, as before.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import RoomScanDialog from '../components/rig/RoomScanDialog';
import { roomScanApi } from '../services/api';
import type { RoomScanPreview } from '../utils/roomScan';

vi.mock('../services/api', () => ({
  roomScanApi: { preview: vi.fn(), apply: vi.fn(), remove: vi.fn(), undoMoves: vi.fn() },
}));

const api = vi.mocked(roomScanApi);
const flush = () => act(async () => {});

const SLID = 'Pillar 1: 1 fixture standing inside it was slid clear of it: Spot 1.';

function scan(slides: boolean, applied: RoomScanPreview['applied'] = null): RoomScanPreview {
  return {
    rig_id: 7,
    rig_name: 'Club',
    file: 'club.obj',
    format: 'obj',
    room_shell: { room: { width: 12, depth: 9, height: 5 }, risers: [], truss_lines: [] } as RoomScanPreview['room_shell'],
    replaces_existing_shell: false,
    summary: {
      width: 12, depth: 9, height: 5, raised_areas: 0, overhead_lines: 0,
      hanging_heights: [], units: 'm', up_axis: 'y',
    },
    assumptions: [],
    warnings: slides ? [SLID] : [],
    fixtures: {
      total: 6, unconfirmed: 0, would_move: 0, moves: [],
      ...(slides ? { pillar_slides: [{ rig_fixture_id: 3, name: 'Spot 1', clear_of: 'Pillar 1' }] } : {}),
    },
    operator_guide: 'docs/ROOM_SCAN.md',
    applied,
  };
}

async function applyScan(slides: boolean) {
  const message = `The room is stored on the rig as a suggestion. No fixture was moved.${slides ? ` ${SLID}` : ''}`;
  api.preview.mockResolvedValue(scan(slides));
  api.apply.mockResolvedValue(scan(slides, {
    room_shell_stored: true, fixtures_moved: 0, fixtures_still_unconfirmed: 0, message,
  }));
  const changed = vi.fn();
  render(<RoomScanDialog open rigId={7} rigName="Club" hasRoom={false} onClose={vi.fn()} onChanged={changed} />);
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  fireEvent.change(input, { target: { files: [new File(['v 0 0 0'], 'club.obj')] } });
  await flush();
  fireEvent.click(screen.getByRole('button', { name: 'Store the room' }));
  await flush();
  return { message, changed };
}

describe('a scan that slides a fixture out of a pillar', () => {
  beforeEach(() => { vi.clearAllMocks(); });
  afterEach(cleanup);

  it('sends the fixtures along with nothing else to move, shows the words and reads the rig again', async () => {
    const { message, changed } = await applyScan(true);
    expect(api.apply).toHaveBeenCalledTimes(1);
    expect(api.apply.mock.calls[0][3]).toBe(true);
    expect(screen.getByText(message)).toBeTruthy();
    expect(changed).toHaveBeenCalled();
  });

  it('sends none when there is nothing to move or slide, as before', async () => {
    await applyScan(false);
    expect(api.apply.mock.calls[0][3]).toBe(false);
  });
});
