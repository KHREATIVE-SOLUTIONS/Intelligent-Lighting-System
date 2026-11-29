// GDTF library import (docs/GDTF_IMPORT.md): the button opens a picker for .gdtf files (several at
// once), sends them with the replace flag, and lists every imported profile with its modes and
// warnings, and every skipped file with its reason. A 400 (nothing written) shows the server's detail.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import GdtfImportButton from '../components/fixtures/GdtfImportButton';
import { fixturesApi } from '../services/api';
import type { GdtfLibraryImportResult } from '../services/api';

vi.mock('../services/api', () => ({
  fixturesApi: { importGDTFFiles: vi.fn(), rematchPreview: vi.fn(), rematchApply: vi.fn() },
}));

const api = vi.mocked(fixturesApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

const RESULT: GdtfLibraryImportResult = {
  created: [
    {
      file: 'par.gdtf', fixture_id: 21, manufacturer: 'Gdtfco', model: 'Gdtf Par 7',
      fixture_type: 'led_par', source_id: null, gdtf_id: 'aaaa-bbbb', replaced: false, warnings: [],
      modes: [{ name: '4ch', channel_count: 4 }, { name: '6ch', channel_count: 6 }],
    },
    {
      file: 'odd.gdtf', fixture_id: 22, manufacturer: 'Gdtfco', model: 'Gdtf Odd',
      fixture_type: 'other', source_id: null, gdtf_id: null, replaced: true,
      modes: [{ name: 'm', channel_count: 2 }],
      warnings: ["'Wobble' (mode 'm') could not be mapped to a channel type"],
    },
  ],
  skipped: [{
    file: 'spot.gdtf', manufacturer: 'Gdtfco', model: 'Gdtf Spot', fixture_id: 3,
    reason: 'already in the library; import with replace to overwrite it', warnings: [],
  }],
  total_created: 2,
  total_skipped: 1,
};

const gdtfFile = (name: string) => new File(['PK'], name, { type: 'application/octet-stream' });

const openAndChoose = (names: string[]) => {
  fireEvent.click(screen.getByRole('button', { name: /import gdtf fixture/i }));
  const input = screen.getByTestId('gdtf-file-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: names.map(gdtfFile) } });
  return input;
};

beforeEach(() => {
  vi.clearAllMocks();
  api.importGDTFFiles.mockResolvedValue(RESULT);
});
afterEach(cleanup);

describe('GdtfImportButton', () => {
  it('offers a multi-file .gdtf picker', () => {
    render(<GdtfImportButton />);
    const input = openAndChoose(['a.gdtf', 'b.gdtf']);
    expect(input.accept).toBe('.gdtf');
    expect(input.multiple).toBe(true);
    expect(screen.getByTestId('gdtf-file-count').textContent).toBe('2 files chosen');
  });

  it('imports the chosen files and lists imported profiles, warnings and skips', async () => {
    const onImported = vi.fn();
    render(<GdtfImportButton onImported={onImported} />);

    openAndChoose(['par.gdtf', 'odd.gdtf', 'spot.gdtf']);
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
    await flush();

    expect(api.importGDTFFiles).toHaveBeenCalledTimes(1);
    const [sent, options] = api.importGDTFFiles.mock.calls[0];
    expect(sent.map((f) => f.name)).toEqual(['par.gdtf', 'odd.gdtf', 'spot.gdtf']);
    expect(options).toEqual({ replace: true });
    expect(onImported).toHaveBeenCalledTimes(1);

    const result = screen.getByTestId('gdtf-import-result');
    expect(result.textContent).toContain('2 imported, 1 skipped');
    expect(screen.getByText('Imported: Gdtfco Gdtf Par 7')).toBeTruthy();
    expect(screen.getByText('Replaced: Gdtfco Gdtf Odd')).toBeTruthy();
    expect(result.textContent).toContain('4ch (4 ch), 6ch (6 ch)');
    expect(result.textContent).toContain("Warning: 'Wobble' (mode 'm')");
    expect(screen.getByText('Skipped: Gdtfco Gdtf Spot')).toBeTruthy();
    expect(result.textContent).toContain('already in the library');
  });

  it('does not refresh the library when nothing was written', async () => {
    api.importGDTFFiles.mockResolvedValue({ ...RESULT, created: [], total_created: 0 });
    const onImported = vi.fn();
    render(<GdtfImportButton onImported={onImported} />);
    openAndChoose(['spot.gdtf']);
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
    await flush();
    expect(onImported).not.toHaveBeenCalled();
    expect(screen.getByTestId('gdtf-import-result').textContent).toContain('0 imported, 1 skipped');
  });

  it('shows the server detail when the upload is refused', async () => {
    api.importGDTFFiles.mockRejectedValue({
      isAxiosError: true,
      response: { status: 400, data: { detail: 'broken.gdtf: not a valid GDTF file (a GDTF is a zip archive)' } },
    });
    const onImported = vi.fn();
    render(<GdtfImportButton onImported={onImported} />);
    openAndChoose(['broken.gdtf']);
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
    await flush();

    expect(screen.getByRole('alert').textContent).toContain('broken.gdtf: not a valid GDTF file');
    expect(screen.queryByTestId('gdtf-import-result')).toBeNull();
    expect(onImported).not.toHaveBeenCalled();
  });

  it('keeps Import disabled until a file is chosen, and can open on mount', () => {
    render(<GdtfImportButton defaultOpen />);
    expect(screen.getByText('Import GDTF fixture files')).toBeTruthy();
    expect((screen.getByRole('button', { name: /^import$/i }) as HTMLButtonElement).disabled).toBe(true);
  });
});
