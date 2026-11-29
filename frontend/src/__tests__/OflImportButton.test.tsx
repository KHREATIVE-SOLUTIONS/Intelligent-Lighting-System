// OFL file import (docs/OFL_IMPORT.md): the button opens a picker for .json files (several at once),
// sends them with the optional manufacturer and replace flag, and lists every created profile with
// its modes and warnings, and every skipped file with its reason. A 400 shows the server's detail.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import OflImportButton from '../components/fixtures/OflImportButton';
import { fixturesApi } from '../services/api';
import type { OflImportResult } from '../services/api';

vi.mock('../services/api', () => ({
  fixturesApi: { importOFL: vi.fn(), rematchPreview: vi.fn(), rematchApply: vi.fn() },
}));

const api = vi.mocked(fixturesApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

const RESULT: OflImportResult = {
  created: [
    {
      file: 'ofltest-spot-300.json', fixture_id: 11, manufacturer: 'Testco', model: 'OFLTest Spot 300',
      fixture_type: 'moving_head', source_id: null, replaced: false, warnings: [],
      modes: [{ name: '9-channel', channel_count: 9 }, { name: '5-channel', channel_count: 5 }],
    },
    {
      file: 'ofltest-odd-effect.json', fixture_id: 12, manufacturer: 'Testco', model: 'OFLTest Odd Effect',
      fixture_type: 'effect', source_id: null, replaced: false,
      modes: [{ name: '5-channel', channel_count: 5 }],
      warnings: ["Channel 'Teleport' (DMX 0-127): capability type 'Teleporter' is not understood"],
    },
  ],
  skipped: [{
    file: 'ofltest-rgbw-par.json', manufacturer: 'Testco', model: 'OFLTest RGBW Par', fixture_id: 3,
    reason: 'already in the library; import with replace to overwrite it', warnings: [],
  }],
  total_created: 2,
  total_skipped: 1,
};

const jsonFile = (name: string) => new File(['{}'], name, { type: 'application/json' });

const openAndChoose = (names: string[]) => {
  fireEvent.click(screen.getByRole('button', { name: /import ofl fixture/i }));
  const input = screen.getByTestId('ofl-file-input') as HTMLInputElement;
  fireEvent.change(input, { target: { files: names.map(jsonFile) } });
  return input;
};

beforeEach(() => {
  vi.clearAllMocks();
  api.importOFL.mockResolvedValue(RESULT);
  api.rematchPreview.mockImplementation(async (id: number) => ({
    profile: { id, manufacturer: 'Testco', model: 'X' }, modes: [], fixtures: [], fixture_count: 0,
  }));
});
afterEach(cleanup);

describe('OflImportButton', () => {
  it('offers a multi-file .json picker', () => {
    render(<OflImportButton />);
    const input = openAndChoose(['a.json', 'b.json']);
    expect(input.accept).toContain('.json');
    expect(input.multiple).toBe(true);
    expect(screen.getByTestId('ofl-file-count').textContent).toBe('2 files chosen');
  });

  it('imports the chosen files and lists created profiles, warnings and skips', async () => {
    const onImported = vi.fn();
    render(<OflImportButton onImported={onImported} />);
    expect(screen.getByRole('button', { name: /import ofl fixture/i })).toBeTruthy();

    openAndChoose(['ofltest-spot-300.json', 'ofltest-odd-effect.json', 'ofltest-rgbw-par.json']);
    fireEvent.change(screen.getByLabelText('Manufacturer'), { target: { value: 'Testco' } });
    fireEvent.click(screen.getByRole('checkbox'));
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
    await flush();

    expect(api.importOFL).toHaveBeenCalledTimes(1);
    const [sent, options] = api.importOFL.mock.calls[0];
    expect(sent.map((f) => f.name)).toEqual([
      'ofltest-spot-300.json', 'ofltest-odd-effect.json', 'ofltest-rgbw-par.json',
    ]);
    expect(options).toEqual({ manufacturer: 'Testco', replace: true });
    expect(onImported).toHaveBeenCalledTimes(1);

    const result = screen.getByTestId('ofl-import-result');
    expect(result.textContent).toContain('2 created, 1 skipped');
    expect(screen.getByText('Created: Testco OFLTest Spot 300')).toBeTruthy();
    expect(result.textContent).toContain('9-channel (9 ch), 5-channel (5 ch)');
    expect(result.textContent).toContain("Warning: Channel 'Teleport' (DMX 0-127)");
    expect(screen.getByText('Skipped: Testco OFLTest RGBW Par')).toBeTruthy();
    expect(result.textContent).toContain('already in the library');
  });

  it('shows the server detail when the upload is refused', async () => {
    api.importOFL.mockRejectedValue({
      isAxiosError: true,
      response: { status: 400, data: { detail: "broken.json: invalid JSON (Expecting value at line 1 column 1)" } },
    });
    const onImported = vi.fn();
    render(<OflImportButton onImported={onImported} />);
    openAndChoose(['broken.json']);
    fireEvent.click(screen.getByRole('button', { name: /^import$/i }));
    await flush();

    expect(screen.getByRole('alert').textContent).toContain('broken.json: invalid JSON');
    expect(screen.queryByTestId('ofl-import-result')).toBeNull();
    expect(onImported).not.toHaveBeenCalled();
  });

  it('keeps Import disabled until a file is chosen', () => {
    render(<OflImportButton />);
    fireEvent.click(screen.getByRole('button', { name: /import ofl fixture/i }));
    expect((screen.getByRole('button', { name: /^import$/i }) as HTMLButtonElement).disabled).toBe(true);
  });
});
