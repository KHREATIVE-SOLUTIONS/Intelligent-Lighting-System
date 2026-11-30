// The Room Scan dialog's chooser takes several files at once: an OBJ with its
// .mtl and image, not zipped (docs/ROOM_SCAN.md, slice 41). One file is sent as it always was.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import RoomScanDialog from '../components/rig/RoomScanDialog';
import { roomScanApi } from '../services/api';
import type { RoomScanPreview } from '../utils/roomScan';
import { ROOM_SCAN_MAX_BYTES } from '../utils/roomScan';

vi.mock('../services/api', () => ({
  roomScanApi: { preview: vi.fn(), apply: vi.fn(), remove: vi.fn(), undoMoves: vi.fn() },
}));

const api = vi.mocked(roomScanApi);
const flush = () => act(async () => {});

function scan(applied: RoomScanPreview['applied'] = null): RoomScanPreview {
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
    assumptions: ["Read 'club.obj' from the files sent."],
    warnings: [],
    fixtures: { total: 0, unconfirmed: 0, would_move: 0, moves: [] },
    operator_guide: 'docs/ROOM_SCAN.md',
    applied,
  };
}

function open() {
  render(<RoomScanDialog open rigId={7} rigName="Club" hasRoom={false} onClose={vi.fn()} onChanged={vi.fn()} />);
  // The dialog is drawn in a portal on the body, not in the render's container.
  return document.querySelector('input[type="file"]') as HTMLInputElement;
}

function sized(name: string, size: number): File {
  const file = new File(['x'], name);
  Object.defineProperty(file, 'size', { value: size });
  return file;
}

const OBJ = new File(['v 0 0 0'], 'club.obj');
const MTL = new File(['newmtl wall\nmap_Kd wall.png'], 'club.mtl');
const PNG = new File([new Uint8Array([0x89, 0x50, 0x4e, 0x47])], 'wall.png');

describe('choosing several files in the Room Scan dialog', () => {
  beforeEach(() => { vi.clearAllMocks(); });
  afterEach(cleanup);

  it('lets the chooser take several files, and an OBJ\'s .mtl and images', () => {
    const input = open();
    expect(input.multiple).toBe(true);
    expect(input.accept.split(',')).toEqual(expect.arrayContaining(['.obj', '.mtl', '.png', '.jpg', '.jpeg', '.zip', '.gltf', '.bin']));
  });

  it('sends the files chosen together, names them, and applies the same files', async () => {
    api.preview.mockResolvedValue(scan());
    const input = open();
    fireEvent.change(input, { target: { files: [OBJ, MTL, PNG] } });
    await flush();

    expect(api.preview).toHaveBeenCalledTimes(1);
    expect(api.preview.mock.calls[0][1]).toEqual([OBJ, MTL, PNG]);
    expect(screen.getByTestId('room-scan-chosen').textContent).toMatch(/^club\.obj, club\.mtl and wall\.png \(\d+\.\d MB\)$/);

    api.apply.mockResolvedValue(scan({
      room_shell_stored: true, fixtures_moved: 0, fixtures_still_unconfirmed: 0, message: 'Stored.',
    }));
    fireEvent.click(screen.getByRole('button', { name: 'Store the room' }));
    await flush();
    expect(api.apply).toHaveBeenCalledTimes(1);
    expect(api.apply.mock.calls[0][1]).toEqual([OBJ, MTL, PNG]);
  });

  it('sends one file chosen alone as the file itself, as before', async () => {
    api.preview.mockResolvedValue(scan());
    const input = open();
    fireEvent.change(input, { target: { files: [OBJ] } });
    await flush();

    expect(api.preview).toHaveBeenCalledTimes(1);
    expect(api.preview.mock.calls[0][1]).toBe(OBJ);
    expect(screen.getByTestId('room-scan-chosen').textContent).toBe('club.obj (0.0 MB)');
    expect(screen.getByRole('button', { name: 'Choose another file' })).toBeTruthy();
  });

  it('refuses files over the limit together before sending them', async () => {
    const input = open();
    const half = ROOM_SCAN_MAX_BYTES / 2;
    fireEvent.change(input, { target: { files: [sized('club.obj', half), sized('wall.png', half + 1)] } });
    await flush();

    expect(api.preview).not.toHaveBeenCalled();
    expect(screen.getByText(/The 2 files come to 200 MB together/)).toBeTruthy();
    expect(screen.queryByTestId('room-scan-chosen')).toBeNull();
  });
});

describe('the upload a room scan is sent in', () => {
  it('puts one file in `file` and several in repeated `files`', async () => {
    const { roomScanFormData } = await vi.importActual<typeof import('../services/api')>('../services/api');
    const one = roomScanFormData(OBJ);
    expect(one.getAll('file')).toHaveLength(1);
    expect(one.getAll('files')).toHaveLength(0);
    const alone = roomScanFormData([OBJ]);
    expect(alone.getAll('file')).toHaveLength(1);
    expect(alone.getAll('files')).toHaveLength(0);
    const three = roomScanFormData([OBJ, MTL, PNG]);
    expect(three.getAll('file')).toHaveLength(0);
    expect((three.getAll('files') as File[]).map((file) => file.name)).toEqual(['club.obj', 'club.mtl', 'wall.png']);
  });
});
