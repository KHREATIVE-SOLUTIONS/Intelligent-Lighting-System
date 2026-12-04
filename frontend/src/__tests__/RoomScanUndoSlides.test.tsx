/**
 * Backlog #74: the scan's Undo puts back the fixtures the scan slid out of its pillars.
 * The rig's undo record lists them in `pillar_slides`, so a scan that only slid still has an
 * Undo button, and the answer's slides left alone are named with the rest.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import RoomScanUndoButton from '../components/rig/RoomScanUndoButton';
import { roomScanApi } from '../services/api';
import { undoButtonText, undoCount, undoResultText } from '../utils/roomScan';
import type { RoomScanUndoResult } from '../utils/roomScan';

vi.mock('../services/api', () => ({
  roomScanApi: { undoMoves: vi.fn() },
}));

const api = vi.mocked(roomScanApi);
const flush = () => act(async () => {});

const from = { x: 2, y: 1, z: 1.5, rotation_y: null };
const to = { x: 2.4, y: 1, z: 1.5, rotation_y: null };
const slidOnly = {
  room_scan_undo: {
    moves: [],
    pillar_slides: [{ rig_fixture_id: 1, name: 'Spot 1', from, to, clear_of: 'Pillar 1' }],
  },
};

const answer: RoomScanUndoResult = {
  rig_id: 7,
  restored: 0,
  skipped: 0,
  restored_fixtures: [],
  skipped_fixtures: [],
  pillar_slides_restored: [{ rig_fixture_id: 1, name: 'Spot 1', from: to, to: from }],
  pillar_slides_skipped: [{ rig_fixture_id: 2, name: 'Spot 2', reason: 'it was moved since' }],
  message: '1 fixture the scan slid out of a pillar put back where it stood before it.',
};

describe('scan Undo with pillar slides', () => {
  beforeEach(() => { vi.clearAllMocks(); });
  afterEach(cleanup);

  it('counts the pillar slides with the moves', () => {
    expect(undoCount(slidOnly)).toBe(1);
    expect(undoCount({ room_scan_undo: { moves: [{}, {}], pillar_slides: [{}] } })).toBe(3);
    // A record from before #74, with no such list, counts as it did.
    expect(undoCount({ room_scan_undo: { moves: [{}] } })).toBe(1);
    expect(undoCount({ room_scan_undo: { moves: null, pillar_slides: null } })).toBe(0);
  });

  it('shows the Undo for a scan that only slid, and hands on what came back', async () => {
    api.undoMoves.mockResolvedValue(answer);
    const onDone = vi.fn();
    render(<RoomScanUndoButton rigId={7} moves={undoCount(slidOnly)} onDone={onDone} />);
    fireEvent.click(screen.getByRole('button', { name: undoButtonText(1) }));
    fireEvent.click(screen.getByRole('button', { name: 'Put them back' }));
    await flush();
    expect(api.undoMoves).toHaveBeenCalledWith(7);
    expect(onDone).toHaveBeenCalledWith(answer);
    const shown = undoResultText(onDone.mock.calls[0][0]);
    expect(shown).toContain('slid out of a pillar put back where it stood before it.');
    expect(shown).toContain('Left alone: Spot 2 (it was moved since).');
  });

  it('says an answer without slides as before', () => {
    const plain: RoomScanUndoResult = { ...answer, pillar_slides_restored: undefined, pillar_slides_skipped: undefined };
    expect(undoResultText(plain)).toBe(answer.message);
  });
});
