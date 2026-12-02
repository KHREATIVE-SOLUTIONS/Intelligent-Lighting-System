// Edit Room's Pillars section (slice 45, backlog #55): the pillars listed with
// a Delete each, and an Add pillar form. The API is a stand-in: nothing here
// reaches a backend. docs/ROOM_SCAN.md.
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import RoomShellEditDialog from '../components/rig/RoomShellEditDialog';
import { roomScanApi } from '../services/api';
import type { RoomShell, RoomShellPillar } from '../types';

vi.mock('../services/api', () => ({
  roomScanApi: {
    editShellItem: vi.fn(), deleteShellItem: vi.fn(), addShellItem: vi.fn(), undoShellEdit: vi.fn(),
    getOutline: vi.fn(async () => null), addPillar: vi.fn(), deletePillar: vi.fn(),
  },
}));

const api = vi.mocked(roomScanApi);
const flush = () => act(async () => {});

const ROUND = { name: 'Pillar 1', shape: 'round' as const, center_x: 2, center_z: 1, radius: 0.25 };

const shell = (pillars: RoomShellPillar[] = [ROUND]): RoomShell => ({
  source: 'scan', room: { width: 12, depth: 10, height: 5 }, risers: [], truss_lines: [], truss_rings: [], pillars,
});

function Harness({ initial }: { initial: RoomShell }) {
  const [stored, setStored] = useState<RoomShell>(initial);
  return (
    <RoomShellEditDialog open rigId={7} rigName="Club" shell={stored} onClose={() => {}} onChanged={(next) => setStored(next)} />
  );
}

const undo = { available: 1, label: 'Pillar 2 added' };

describe('Edit Room pillars', () => {
  beforeEach(() => { vi.clearAllMocks(); });
  afterEach(cleanup);

  it('lists each pillar and deletes one', async () => {
    api.deletePillar.mockResolvedValue({
      rig_id: 7, kind: 'pillars', index: 0, room_shell: shell([]), undo, fixtures_moved: [],
      message: 'Pillar 1 was taken out of the stored room. No fixture was moved.',
    });
    render(<Harness initial={shell()} />);
    expect(screen.getAllByTestId('room-shell-pillar-row').map((row) => row.textContent)).toEqual([
      'Pillar 1 · round, 0.5 m acrossDelete',
    ]);
    fireEvent.click(screen.getByRole('button', { name: 'Delete Pillar 1' }));
    await flush();
    expect(api.deletePillar).toHaveBeenCalledWith(7, 0);
    expect(screen.queryAllByTestId('room-shell-pillar-row')).toHaveLength(0);
    expect(screen.getByText('Pillar 1 was taken out of the stored room. No fixture was moved.')).toBeTruthy();
  });

  it('adds a box pillar with what is typed, and holds the button while a field cannot be sent', async () => {
    const added = { name: 'Pillar 2', shape: 'box' as const, center_x: -1, center_z: 2, width: 0.6, depth: 0.5, added_by_hand: true };
    api.addPillar.mockResolvedValue({
      rig_id: 7, kind: 'pillars', index: 1, item: added, room_shell: shell([ROUND, added]), undo, fixtures_moved: [],
      message: 'Pillar 2 was added to the stored room as a pillar. No fixture was moved.',
    });
    render(<Harness initial={shell()} />);
    fireEvent.change(screen.getByLabelText('Pillar shape'), { target: { value: 'box' } });
    fireEvent.change(screen.getByLabelText('Pillar Across (m)'), { target: { value: '-1' } });
    fireEvent.change(screen.getByLabelText('Pillar Depth (m)'), { target: { value: '2' } });
    fireEvent.change(screen.getByLabelText('Pillar Width (m)'), { target: { value: '9' } });
    const add = screen.getByTestId('room-shell-add-pillar') as HTMLButtonElement;
    expect(add.disabled).toBe(true);
    expect(screen.getByText('Width must be between 0.1 m and 3 m.')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('Pillar Width (m)'), { target: { value: '0.6' } });
    expect(add.disabled).toBe(false);
    fireEvent.click(add);
    await flush();
    expect(api.addPillar).toHaveBeenCalledWith(7, { shape: 'box', center_x: -1, center_z: 2, width: 0.6, depth: 0.5 });
    expect(screen.getAllByTestId('room-shell-pillar-row')).toHaveLength(2);
  });

  it('slice 49: a pillar added on a fixture says so and has the rig read again; one on nothing does not', async () => {
    const added = { name: 'Pillar 2', shape: 'round' as const, center_x: -1, center_z: 2, radius: 0.25, added_by_hand: true };
    const message = 'Pillar 2 was added to the stored room as a pillar. '
      + 'Pillar 2: 1 fixture standing inside it was slid clear of it: Spot 1.';
    api.addPillar.mockResolvedValueOnce({
      rig_id: 7, kind: 'pillars', index: 1, item: added, room_shell: shell([ROUND, added]), undo,
      fixtures_moved: [{ rig_fixture_id: 3, name: 'Spot 1', clear_of: 'Pillar 2' }], message,
    });
    const moved = vi.fn();
    render(
      <RoomShellEditDialog open rigId={7} rigName="Club" shell={shell()} onClose={() => {}} onChanged={() => {}}
        onFixturesMoved={moved} />,
    );
    fireEvent.change(screen.getByLabelText('Pillar Across (m)'), { target: { value: '-1' } });
    fireEvent.change(screen.getByLabelText('Pillar Depth (m)'), { target: { value: '2' } });
    fireEvent.click(screen.getByTestId('room-shell-add-pillar'));
    await flush();
    expect(screen.getByText(message)).toBeTruthy();
    expect(moved).toHaveBeenCalledTimes(1);

    api.deletePillar.mockResolvedValueOnce({
      rig_id: 7, kind: 'pillars', index: 0, room_shell: shell([]), undo, fixtures_moved: [],
      message: 'Pillar 1 was taken out of the stored room. No fixture was moved.',
    });
    fireEvent.click(screen.getByRole('button', { name: 'Delete Pillar 1' }));
    await flush();
    expect(moved).toHaveBeenCalledTimes(1);
  });
});
