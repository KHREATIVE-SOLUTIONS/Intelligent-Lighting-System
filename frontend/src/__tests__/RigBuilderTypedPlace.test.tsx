// The rig editor's properties panel and the room's pillars (slice 48,
// docs/ROOM_SCAN.md). Typing saves each keystroke as it always did; when a
// position field is left, a place inside a pillar is slid beside it, and in a
// room with pillars the place on screen is written once more, so a keystroke
// the server slid on the way cannot leave the stored place apart from it.
// The API is a stand-in: nothing reaches a backend or a light.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import RigBuilder from '../components/rig/RigBuilder';
import { rigsApi } from '../services/api';
import { useRigEditorStore } from '../stores/rigEditorStore';
import type { Rig } from '../types';

vi.mock('../services/api', () => ({
  rigsApi: {
    get: vi.fn(),
    getConflicts: vi.fn(),
    batchUpdateFixtures: vi.fn(),
    update: vi.fn(),
    updateFixture: vi.fn(),
    autoPatch: vi.fn(),
    testAll: vi.fn(),
    getNextAddress: vi.fn(),
    addFixture: vi.fn(),
  },
  fixturesApi: { get: vi.fn() },
}));

vi.mock('../components/rig/FixturePalette', () => ({ default: () => null }));
vi.mock('../components/rig/PatchTable', () => ({ default: () => null }));
vi.mock('../components/rig/IdentifyWalkthrough', () => ({ default: () => null }));
vi.mock('../components/rig/RoomScanDialog', () => ({ default: () => null }));

const api = vi.mocked(rigsApi);
const flush = () => act(async () => {});

const SPOT = {
  id: 1, rig_id: 7, fixture_id: 1, name: 'Spot 1', universe: 0, dmx_address: 1,
  position_x: 0, position_y: 3, position_z: -2, rotation_x: 0, rotation_y: 0, rotation_z: 0,
  tags: [], is_active: true, is_inverted: false, is_address_locked: false,
};

const rigWith = (pillars: unknown[] | null) => ({
  id: 7, name: 'Test Rig', stage_width: 10, stage_depth: 8, stage_height: 5, universes: [],
  created_at: '', updated_at: '', is_active: true, fixtures: [{ ...SPOT }],
  room_shell: pillars === null ? null : {
    source: 'scan', room: { width: 12, depth: 10, height: 6 }, pillars,
  },
}) as unknown as Rig;

const PILLAR = { name: 'Pillar 1', shape: 'round', center_x: 0, center_z: 1, radius: 0.3 };

async function editor(rig: Rig) {
  api.get.mockResolvedValue(rig);
  render(
    <MemoryRouter initialEntries={['/rigs/7']}>
      <Routes>
        <Route path="/rigs/:id" element={<RigBuilder />} />
      </Routes>
    </MemoryRouter>,
  );
  await screen.findByText('Spot 1');
  act(() => { useRigEditorStore.getState().selectFixtures([1]); });
  return screen.getByLabelText('Z (Depth)');
}

const lastUpdate = () => api.updateFixture.mock.calls[api.updateFixture.mock.calls.length - 1];

describe('RigBuilder: a place typed into the properties panel', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getConflicts.mockResolvedValue({ conflicts: [] });
    api.updateFixture.mockResolvedValue(undefined as never);
    useRigEditorStore.setState({
      viewMode: '2d', snapMode: 'grid', gridSize: 0.5,
      selectedFixtureIds: new Set(), undoStack: [], redoStack: [],
    });
  });
  afterEach(cleanup);

  it('saves each keystroke as typed and, once the field is left, slides a place inside a pillar beside it', async () => {
    const z = await editor(rigWith([PILLAR]));
    fireEvent.change(z, { target: { value: '1' } });
    await flush();
    expect(lastUpdate()).toEqual([7, 1, { position_z: 1 }]);

    fireEvent.blur(z);
    await flush();
    const [, , body] = lastUpdate();
    // The editor's rule takes the nearest clear place any way round (the server's
    // goes along X first); what is written is what is on screen, so they agree.
    const x = body.position_x as number;
    const placed = body.position_z as number;
    expect(Math.hypot(x - 0, placed - 1)).toBeGreaterThanOrEqual(0.45);
    expect((screen.getByLabelText('X') as HTMLInputElement).value).toBe(String(x));
    expect((screen.getByLabelText('Z (Depth)') as HTMLInputElement).value).toBe(String(placed));
    expect(screen.getByText('Moved clear of Pillar 1.')).toBeTruthy();
  });

  it('writes the place on screen when left, so a keystroke the server slid on the way is put right', async () => {
    // Typing "1.5" sends Z = 1 on the way, inside the pillar: the server may slide X then.
    const z = await editor(rigWith([PILLAR]));
    fireEvent.change(z, { target: { value: '1' } });
    fireEvent.change(z, { target: { value: '1.5' } });
    await flush();
    fireEvent.blur(z);
    await flush();
    expect(lastUpdate()).toEqual([7, 1, { position_x: 0, position_z: 1.5 }]);
    expect(screen.queryByText('Moved clear of Pillar 1.')).toBeNull();
  });

  it('in a room with no pillars, leaving the field sends nothing more', async () => {
    const z = await editor(rigWith(null));
    fireEvent.change(z, { target: { value: '1' } });
    await flush();
    const calls = api.updateFixture.mock.calls.length;
    fireEvent.blur(z);
    await flush();
    expect(api.updateFixture.mock.calls.length).toBe(calls);
  });
});
