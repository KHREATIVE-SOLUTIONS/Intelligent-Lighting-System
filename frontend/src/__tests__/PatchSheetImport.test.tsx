// Patch sheet photo import (docs/PATCH_SHEET_IMPORT.md, "Photo import"): a photo picked
// with the camera input is previewed as the table OCR read, cells the engine was unsure of are
// highlighted, any cell can be corrected, and Import sends the corrected table back as CSV with
// from_photo so every fixture stays unconfirmed.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import PatchSheetImport, { SHEET_ACCEPT, gridToCsv } from '../components/rig/PatchSheetImport';
import { importExportApi, type PatchSheetPreview } from '../services/api';

vi.mock('../services/api', () => ({
  importExportApi: { previewPatchSheet: vi.fn(), applyPatchSheet: vi.fn() },
}));

const api = vi.mocked(importExportApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

const cell = (text: string, confidence: number | null = 0.99) => ({ text, confidence });

const PHOTO_PREVIEW: PatchSheetPreview = {
  format: 'image',
  source_file: 'sheet.jpg',
  summary: { fixtures: 2, importable: 2, not_importable: 0 },
  fixtures: [],
  warnings: ['This patch was read off a photo by OCR. Check every address against the sheet.'],
  ocr: {
    engine: 'rapidocr',
    threshold: 0.85,
    header_index: 1,
    rows: [
      [cell('Label'), cell('Type'), cell('Universe'), cell('Address')],
      [cell('Spot 1'), cell('Acme Beam 300'), cell('1'), cell('17', 0.61)],
      [cell('Wash 1'), cell('Acme Wash 7'), cell('2'), cell('I5')],
    ],
    doubtful: [
      { row: 1, column: 3, header: 'Address', text: '17', reason: 'read with 61% confidence' },
      { row: 2, column: 3, header: 'Address', text: 'I5', reason: 'is not a number' },
    ],
  },
  applied: null,
};

function readFile(file: Blob): Promise<string> {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.readAsText(file);
  });
}

beforeEach(() => {
  vi.clearAllMocks();
  api.previewPatchSheet.mockResolvedValue(PHOTO_PREVIEW);
  api.applyPatchSheet.mockResolvedValue({
    ...PHOTO_PREVIEW,
    applied: { rig_id: 42, rig_name: 'sheet (imported)', fixtures_created: 2 },
  });
});
afterEach(cleanup);

describe('PatchSheetImport', () => {
  it('offers a file picker for sheets and photos and a camera input for phones', () => {
    render(<PatchSheetImport />);
    const picker = screen.getByTestId('patch-sheet-file');
    const camera = screen.getByTestId('patch-sheet-photo');
    expect(picker.getAttribute('accept')).toBe(SHEET_ACCEPT);
    expect(SHEET_ACCEPT).toContain('image/*');
    expect(picker.hasAttribute('capture')).toBe(false);
    expect(camera.getAttribute('accept')).toBe('image/*');
    expect(camera.getAttribute('capture')).toBe('environment');
  });

  it('shows the OCR table with doubtful cells highlighted, and imports the corrected table', async () => {
    const onImported = vi.fn();
    render(<PatchSheetImport onImported={onImported} />);
    const photo = new File(['jpeg'], 'sheet.jpg', { type: 'image/jpeg' });

    fireEvent.change(screen.getByTestId('patch-sheet-photo'), { target: { files: [photo] } });
    await flush();

    expect(api.previewPatchSheet).toHaveBeenCalledWith(photo);
    expect(screen.getByText(/Read off a photo/)).toBeTruthy();
    expect(screen.getByText(/2 to check/)).toBeTruthy();

    const doubtful = screen.getByLabelText('Row 2 Address') as HTMLInputElement;
    expect(doubtful.value).toBe('I5');
    expect(doubtful.getAttribute('data-doubtful')).toBe('true');
    expect(screen.getByLabelText('Row 1 Type').getAttribute('data-doubtful')).toBe('false');

    fireEvent.change(doubtful, { target: { value: '15' } });
    expect(screen.getByText(/1 corrected/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /Import corrected table/ }));
    await flush();

    expect(api.applyPatchSheet).toHaveBeenCalledTimes(1);
    const [sent, options] = api.applyPatchSheet.mock.calls[0];
    expect(options).toEqual({ fromPhoto: true });
    expect(sent.name).toBe('sheet.csv');
    expect(await readFile(sent)).toBe(
      'Label,Type,Universe,Address\nSpot 1,Acme Beam 300,1,17\nWash 1,Acme Wash 7,2,15\n'
    );
    expect(onImported).toHaveBeenCalledWith(42);
    expect(screen.getByText(/marked unconfirmed/)).toBeTruthy();
  });

  it('lets a photo nothing could be patched from be corrected and imported', async () => {
    api.previewPatchSheet.mockResolvedValue({
      ...PHOTO_PREVIEW,
      summary: { fixtures: 2, importable: 0, not_importable: 2 },
    });
    render(<PatchSheetImport />);
    fireEvent.change(screen.getByTestId('patch-sheet-photo'), {
      target: { files: [new File(['jpeg'], 'sheet.jpg', { type: 'image/jpeg' })] },
    });
    await flush();
    const button = screen.getByRole('button', { name: /Import corrected table/ }) as HTMLButtonElement;
    expect(button.disabled).toBe(false);
  });

  it('previews a scanned PDF like a photo and imports its corrected table as CSV', async () => {
    api.previewPatchSheet.mockResolvedValue({
      ...PHOTO_PREVIEW,
      format: 'pdf',
      source_file: 'scan.pdf',
      ocr: { ...PHOTO_PREVIEW.ocr!, source: 'pdf', pages: [1, 2] },
    });
    render(<PatchSheetImport />);
    const pdf = new File(['%PDF-1.7'], 'scan.pdf', { type: 'application/pdf' });

    fireEvent.change(screen.getByTestId('patch-sheet-file'), { target: { files: [pdf] } });
    await flush();
    expect(screen.getByText(/Read off a scanned PDF/)).toBeTruthy();
    expect(screen.queryByText(/Read off a photo/)).toBeNull();
    expect((screen.getByLabelText('Row 2 Address') as HTMLInputElement).value).toBe('I5');

    fireEvent.click(screen.getByRole('button', { name: /Import corrected table/ }));
    await flush();
    const [sent, options] = api.applyPatchSheet.mock.calls[0];
    expect(options).toEqual({ fromPhoto: true });
    expect(sent.name).toBe('scan.csv');
  });

  it('sends a CSV sheet back as it is, with no OCR table', async () => {
    api.previewPatchSheet.mockResolvedValue({ ...PHOTO_PREVIEW, format: 'csv', ocr: null });
    render(<PatchSheetImport />);
    const csv = new File(['Name,Type,Address\n'], 'patch.csv', { type: 'text/csv' });

    fireEvent.change(screen.getByTestId('patch-sheet-file'), { target: { files: [csv] } });
    await flush();
    expect(screen.queryByText(/Read off a photo/)).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Import as new rig' }));
    await flush();
    expect(api.applyPatchSheet).toHaveBeenCalledWith(csv, { fromPhoto: false });
  });

  it('quotes cells that hold commas or quotes', () => {
    expect(gridToCsv([['a,b', 'say "hi"', 'plain']])).toBe('"a,b","say ""hi""",plain\n');
  });
});
