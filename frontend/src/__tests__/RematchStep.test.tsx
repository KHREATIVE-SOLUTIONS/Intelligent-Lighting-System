// Re-match after a library import (docs/OFL_IMPORT.md, "Re-match"): when the preview finds rig
// fixtures on a stand-in for an imported type, the dialog lists them with a mode per type
// (preselected only when every fixture fits the same one) and Apply moves exactly those, then
// shows the summary. No match: no step. A refused apply shows the server's clash and no summary.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import GdtfImportButton from '../components/fixtures/GdtfImportButton';
import OflImportButton from '../components/fixtures/OflImportButton';
import { fixturesApi } from '../services/api';
import type { GdtfLibraryImportResult, OflImportResult, RematchFixture, RematchPreview } from '../services/api';

vi.mock('../services/api', () => ({
  fixturesApi: { importOFL: vi.fn(), importGDTFFiles: vi.fn(), rematchPreview: vi.fn(), rematchApply: vi.fn() },
}));

const api = vi.mocked(fixturesApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

const IMPORTED: OflImportResult = {
  created: [{
    file: 'robe-megapointe.json', fixture_id: 77, manufacturer: 'Robe', model: 'MegaPointe',
    fixture_type: 'moving_head', source_id: null, replaced: false, warnings: [],
    modes: [{ name: 'Mode 1', channel_count: 34 }, { name: 'Mode 2', channel_count: 39 }],
  }],
  skipped: [], total_created: 1, total_skipped: 0,
};

const fixture = (id: number, proposed: number | null): RematchFixture => ({
  id, name: `Mover ${id}`, rig_id: 1, rig_name: 'Club', universe: 1, dmx_address: id * 40, footprint: 34,
  type_name: 'Robe MegaPointe', current_profile: { id: 5, manufacturer: 'Unmatched import', model: 'Robe MegaPointe', stand_in: true },
  proposed_mode_id: proposed, candidate_modes: [], reason: proposed ? null : 'No mode has 34 channels; pick one.',
});

const preview = (fixtures: RematchFixture[]): RematchPreview => ({
  profile: { id: 77, manufacturer: 'Robe', model: 'MegaPointe' },
  modes: [{ id: 901, name: 'Mode 1', channel_count: 34 }, { id: 902, name: 'Mode 2', channel_count: 39 }],
  fixtures, fixture_count: fixtures.length,
});

const importOne = async () => {
  render(<OflImportButton />);
  fireEvent.click(screen.getByRole('button', { name: /import ofl fixture/i }));
  fireEvent.change(screen.getByTestId('ofl-file-input'), {
    target: { files: [new File(['{}'], 'robe-megapointe.json', { type: 'application/json' })] },
  });
  fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
  await flush();
  await flush();
};

beforeEach(() => {
  vi.clearAllMocks();
  api.importOFL.mockResolvedValue(IMPORTED);
});
afterEach(cleanup);

describe('RematchStep in the import dialog', () => {
  it('shows nothing when no rig fixture matches', async () => {
    api.rematchPreview.mockResolvedValue(preview([]));
    await importOne();
    expect(api.rematchPreview).toHaveBeenCalledWith(77);
    expect(screen.queryByTestId('rematch-step')).toBeNull();
    expect(screen.getByTestId('ofl-import-result')).toBeTruthy();
  });

  it('preselects the fitting mode, applies the listed fixtures and shows the summary', async () => {
    api.rematchPreview.mockResolvedValue(preview([fixture(1, 901), fixture(2, 901)]));
    api.rematchApply.mockResolvedValue({
      profile_id: 77, moved: [], moved_count: 2, message: 'Moved 2 fixtures to Robe MegaPointe.',
    });
    await importOne();
    const step = screen.getByTestId('rematch-step');
    expect(within(step).getByText(/Robe MegaPointe: 2 fixtures to Robe MegaPointe/)).toBeTruthy();
    expect((screen.getByTestId('rematch-mode-Robe MegaPointe') as HTMLInputElement).value).toBe('901');

    fireEvent.click(within(step).getByRole('button', { name: /apply re-match/i }));
    await flush();
    expect(api.rematchApply).toHaveBeenCalledWith(77, [
      { rig_fixture_id: 1, mode_id: 901 },
      { rig_fixture_id: 2, mode_id: 901 },
    ]);
    expect(screen.getByTestId('rematch-result').textContent).toContain('Moved 2 fixtures to Robe MegaPointe.');
  });

  it('keeps Apply disabled until a mode is picked when none was proposed', async () => {
    api.rematchPreview.mockResolvedValue(preview([fixture(1, null)]));
    await importOne();
    const apply = screen.getByRole('button', { name: /apply re-match/i }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    expect(screen.getByText(/No mode has 34 channels/)).toBeTruthy();
  });

  it('offers no mode when fixtures of a type disagree, and applies the one picked to all of them', async () => {
    api.rematchPreview.mockResolvedValue(preview([fixture(1, 901), fixture(2, null)]));
    api.rematchApply.mockResolvedValue({ profile_id: 77, moved: [], moved_count: 2, message: 'Moved 2 fixtures.' });
    await importOne();
    const select = screen.getByTestId('rematch-mode-Robe MegaPointe') as HTMLInputElement;
    expect(select.value).toBe('');
    const apply = screen.getByRole('button', { name: /apply re-match/i }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);

    // Pick through the menu: the hidden input's change event carries a string, and MUI matches
    // it against the numeric MenuItem values strictly, so a synthetic change picks nothing.
    fireEvent.mouseDown(within(screen.getByTestId('rematch-step')).getByRole('combobox'));
    fireEvent.click(await screen.findByRole('option', { name: 'Mode 2 (39 ch)' }));
    expect(select.value).toBe('902');
    expect(apply.disabled).toBe(false);
    fireEvent.click(apply);
    await flush();
    expect(api.rematchApply).toHaveBeenCalledWith(77, [
      { rig_fixture_id: 1, mode_id: 902 },
      { rig_fixture_id: 2, mode_id: 902 },
    ]);
  });

  it('leaves out a type that is unticked', async () => {
    const other = { ...fixture(3, 901), type_name: 'MegaPointe Spare' };
    api.rematchPreview.mockResolvedValue(preview([fixture(1, 901), other]));
    api.rematchApply.mockResolvedValue({ profile_id: 77, moved: [], moved_count: 1, message: 'Moved 1 fixture.' });
    await importOne();
    fireEvent.click(screen.getByRole('checkbox', { name: /MegaPointe Spare/ }));
    fireEvent.click(screen.getByRole('button', { name: /apply re-match/i }));
    await flush();
    expect(api.rematchApply).toHaveBeenCalledTimes(1);
    expect(api.rematchApply).toHaveBeenCalledWith(77, [{ rig_fixture_id: 1, mode_id: 901 }]);
  });

  it('offers nothing when the preview fails, and the import still reads as done', async () => {
    api.rematchPreview.mockRejectedValue(new Error('500'));
    await importOne();
    expect(screen.queryByTestId('rematch-step')).toBeNull();
    expect(screen.getByTestId('ofl-import-result')).toBeTruthy();
    expect(screen.queryByText(/import failed/i)).toBeNull();
  });

  it('is offered by the GDTF dialog too', async () => {
    api.importGDTFFiles.mockResolvedValue({
      ...IMPORTED,
      created: [{ ...IMPORTED.created[0], file: 'robe-megapointe.gdtf', gdtf_id: null }],
    } as unknown as GdtfLibraryImportResult);
    api.rematchPreview.mockResolvedValue(preview([fixture(1, 901)]));
    render(<GdtfImportButton />);
    fireEvent.click(screen.getByRole('button', { name: /import gdtf fixture/i }));
    fireEvent.change(screen.getByTestId('gdtf-file-input'), {
      target: { files: [new File(['x'], 'robe-megapointe.gdtf')] },
    });
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
    await flush();
    await flush();
    expect(api.rematchPreview).toHaveBeenCalledWith(77);
    expect(screen.getByTestId('rematch-step')).toBeTruthy();
  });

  it('shows the clash a refused apply names, and no summary', async () => {
    api.rematchPreview.mockResolvedValue(preview([fixture(1, 901)]));
    api.rematchApply.mockRejectedValue(Object.assign(new Error('400'), {
      isAxiosError: true,
      response: { data: { detail: 'Mover 1 in Mode 1 (34 ch) would span 1.40-73, overlapping Spot 3 at 1.60-75.' } },
    }));
    await importOne();
    fireEvent.click(screen.getByRole('button', { name: /apply re-match/i }));
    await flush();
    expect(screen.getByText(/overlapping Spot 3/)).toBeTruthy();
    expect(screen.queryByTestId('rematch-result')).toBeNull();
  });
});
