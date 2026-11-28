// Venue file in the rig Import / Export dialog (docs/VENUE_FILE.md). "Save venue file" on the
// Export tab downloads the rig under the server's file name. "Load venue file" on the Import tab
// makes a new rig and keeps the summary on screen (what loaded, what was left out and why) until
// the operator presses "Open rig". On the rig list, each card opens that rig's Export tab.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { AxiosError } from 'axios';
import ImportExportDialog from '../components/rig/ImportExportDialog';
import RigList from '../components/rig/RigList';
import { importExportApi, rigsApi } from '../services/api';
import type { VenueFileImportResult } from '../services/api';
import { saveBlob } from '../utils/download';

vi.mock('../services/api', () => ({
  importExportApi: {
    importVenueFile: vi.fn(), exportVenueFile: vi.fn(),
    importMVR: vi.fn(), importConsolePatch: vi.fn(), exportJSON: vi.fn(), exportCSV: vi.fn(),
  },
  fixturesApi: { importGDTF: vi.fn(), get: vi.fn() },
  rigsApi: { list: vi.fn(), create: vi.fn(), delete: vi.fn() },
}));
vi.mock('../utils/download', () => ({ saveBlob: vi.fn() }));
// Its own tests cover it; here it would only add requests.
vi.mock('../components/rig/ConsoleExportSection', () => ({ ConsoleExportSection: () => null }));
vi.mock('../components/rig/ActivateRigButton', () => ({ default: () => null }));
vi.mock('../components/rig/TemplateGallery', () => ({ default: () => null }));
const navigate = vi.fn();
vi.mock('react-router-dom', () => ({ useNavigate: () => navigate }));

const api = vi.mocked(importExportApi);
const rigs = vi.mocked(rigsApi);
const save = vi.mocked(saveBlob);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

const LOADED: VenueFileImportResult = {
  rig_id: 21,
  rig_name: 'Club Nine (imported)',
  name_in_file: 'Club Nine',
  renamed: true,
  fixtures_in_file: 3,
  fixtures_imported: 2,
  fixtures_skipped: 1,
  profiles_matched: 1,
  profiles_added: 2,
  profiles_added_names: ['Acme Spot', 'Foo Wash'],
  groups: 1,
  focus_targets: 2,
  room_shell: true,
  stage_plot: true,
  stage_plot_calibrated: false,
  skipped: [{ index: 2, name: 'Spot 3', reason: 'no fixture profile Acme Spot in this fixture library' }],
  warnings: [{ index: 0, name: 'Wash 1', warning: "mode 'Ext' (16 ch) is not on Acme Wash in this library" }],
  format_version: 1,
  app_version: '0.9.0',
  exported_at: '2026-11-28T17:00:00+00:00',
};

function badRequest(detail: string) {
  return new AxiosError('Request failed with status code 400', 'ERR_BAD_REQUEST', undefined, undefined, {
    status: 400, statusText: 'Bad Request', data: { detail }, headers: {}, config: {},
  } as never);
}

function chooseVenueFile(name = 'Club_Nine.ilsvenue') {
  fireEvent.mouseDown(screen.getByRole('combobox'));
  fireEvent.click(screen.getByRole('option', { name: /Venue file/ }));
  const input = document.querySelector('input[type="file"]') as HTMLInputElement;
  expect(input.accept).toBe('.ilsvenue');
  const file = new File(['PK'], name, { type: 'application/zip' });
  fireEvent.change(input, { target: { files: [file] } });
  return file;
}

beforeEach(() => {
  vi.clearAllMocks();
  api.exportVenueFile.mockResolvedValue({ blob: new Blob(['PK']), filename: 'Club_Nine.ilsvenue' });
  api.importVenueFile.mockResolvedValue(LOADED);
  rigs.list.mockResolvedValue({
    items: [{ id: 7, name: 'Club Nine', venue: 'Downtown', is_active: false, stage_width: 10, stage_depth: 8, stage_height: 6, fixtures: [] }],
    pages: 1,
  } as never);
});
afterEach(cleanup);

describe('Save venue file', () => {
  it('downloads the rig under the name the server gives', async () => {
    render(<ImportExportDialog open onClose={() => {}} rigId={7} initialTab="export" />);

    fireEvent.click(screen.getByRole('button', { name: /Save venue file/ }));
    await flush();

    expect(api.exportVenueFile).toHaveBeenCalledWith(7);
    expect(save).toHaveBeenCalledTimes(1);
    expect(save.mock.calls[0][1]).toBe('Club_Nine.ilsvenue');
    expect(screen.getByText('Club_Nine.ilsvenue saved.')).toBeTruthy();
  });

  it('says so when the save fails, and downloads nothing', async () => {
    api.exportVenueFile.mockRejectedValueOnce(badRequest('Rig not found'));
    render(<ImportExportDialog open onClose={() => {}} rigId={7} initialTab="export" />);

    fireEvent.click(screen.getByRole('button', { name: /Save venue file/ }));
    await flush();

    expect(save).not.toHaveBeenCalled();
    expect(screen.getByText('Rig not found')).toBeTruthy();
  });

  it('opens on Import without a rig, even when asked for Export', () => {
    render(<ImportExportDialog open onClose={() => {}} initialTab="export" />);
    expect(screen.queryByRole('button', { name: /Save venue file/ })).toBeNull();
    expect(screen.getByRole('combobox')).toBeTruthy();
  });
});

describe('Load venue file', () => {
  it('loads the file and keeps the summary on screen until Open rig', async () => {
    const onImported = vi.fn();
    render(<ImportExportDialog open onClose={() => {}} onImported={onImported} />);

    const file = chooseVenueFile();
    fireEvent.click(screen.getByRole('button', { name: 'Load venue file' }));
    await flush();

    expect(api.importVenueFile).toHaveBeenCalledWith(file);
    // The list behind refreshes; nothing navigates yet.
    expect(onImported).toHaveBeenCalledTimes(1);
    expect(onImported).toHaveBeenCalledWith({ kind: 'venue', rigId: 21 });

    expect(screen.getByText('Club Nine (imported)')).toBeTruthy();
    expect(screen.getByText('Saved as "Club Nine (imported)": a rig named "Club Nine" already exists')).toBeTruthy();
    expect(screen.getByText('2 of 3 fixtures loaded')).toBeTruthy();
    expect(screen.getByText('2 fixture profiles added to this library: Acme Spot, Foo Wash')).toBeTruthy();
    expect(screen.getByText('Stage plot loaded, not calibrated')).toBeTruthy();

    const problems = within(screen.getByTestId('venue-file-problems'));
    expect(problems.getByText('2 fixtures to check')).toBeTruthy();
    expect(problems.getByText('Not loaded: Spot 3: no fixture profile Acme Spot in this fixture library')).toBeTruthy();
    expect(problems.getByText("Wash 1: mode 'Ext' (16 ch) is not on Acme Wash in this library")).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Open rig/ }));
    expect(onImported).toHaveBeenLastCalledWith({ kind: 'rig', rigId: 21 });
  });

  it('shows no problem list for a clean file', async () => {
    api.importVenueFile.mockResolvedValueOnce({
      ...LOADED, rig_name: 'Club Nine', renamed: false, fixtures_imported: 3, fixtures_skipped: 0, skipped: [], warnings: [],
      profiles_added: 0, profiles_added_names: [],
    });
    render(<ImportExportDialog open onClose={() => {}} />);

    chooseVenueFile();
    fireEvent.click(screen.getByRole('button', { name: 'Load venue file' }));
    await flush();

    expect(screen.getByText('3 of 3 fixtures loaded')).toBeTruthy();
    expect(screen.queryByTestId('venue-file-problems')).toBeNull();
    expect(screen.queryByText(/already exists/)).toBeNull();
    expect(screen.queryByText(/added to this library/)).toBeNull();
  });

  it('shows why the server refused the file', async () => {
    api.importVenueFile.mockRejectedValueOnce(
      badRequest('This venue file was written by a newer version of the app (format version 2; this app reads up to 1). Update the app to load it.'),
    );
    const onImported = vi.fn();
    render(<ImportExportDialog open onClose={() => {}} onImported={onImported} />);

    chooseVenueFile();
    fireEvent.click(screen.getByRole('button', { name: 'Load venue file' }));
    await flush();

    expect(screen.getByText(/written by a newer version of the app/)).toBeTruthy();
    expect(onImported).not.toHaveBeenCalled();
    expect(screen.queryByRole('button', { name: /Open rig/ })).toBeNull();
  });
});

describe('Rig list', () => {
  it("opens a rig's Export tab from its card", async () => {
    render(<RigList />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: 'Export Club Nine' }));
    fireEvent.click(screen.getByRole('button', { name: /Save venue file/ }));
    await flush();

    expect(api.exportVenueFile).toHaveBeenCalledWith(7);
    expect(save.mock.calls[0][1]).toBe('Club_Nine.ilsvenue');
  });

  it('stays on the summary after loading a venue file, and opens the rig on Open rig', async () => {
    render(<RigList />);
    await flush();
    expect(rigs.list).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole('button', { name: /New Rig/ }));
    fireEvent.click(screen.getByText('Import File'));
    chooseVenueFile();
    fireEvent.click(screen.getByRole('button', { name: 'Load venue file' }));
    await flush();

    expect(rigs.list).toHaveBeenCalledTimes(2);
    expect(navigate).not.toHaveBeenCalled();
    expect(screen.getByText('2 of 3 fixtures loaded')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Open rig/ }));
    expect(navigate).toHaveBeenCalledWith('/rigs/21');
  });
});
