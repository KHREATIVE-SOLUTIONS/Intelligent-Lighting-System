// Venue file (docs/VENUE_FILE.md): the two calls in services/api.ts, tested against a stub
// axios adapter, and the import summary in words (utils/venueFile.ts).
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AxiosRequestConfig, AxiosResponse } from 'axios';
import type { VenueFileImportResult } from '../services/api';
import { venueFileSummary } from '../utils/venueFile';

// api.ts builds its client with axios.create. Give that client a stub adapter, so each test
// sees exactly the request the app would send and chooses the reply.
const seen: AxiosRequestConfig[] = [];
let reply: (config: AxiosRequestConfig) => Partial<AxiosResponse> = () => ({ status: 200, data: {} });
vi.mock('axios', async (importOriginal) => {
  const real = await importOriginal<typeof import('axios')>();
  const realCreate = real.default.create.bind(real.default);
  const adapter = async (config: AxiosRequestConfig) => {
    seen.push(config);
    const r = reply(config);
    const response = { data: r.data, status: r.status ?? 200, statusText: '', headers: r.headers ?? {}, config, request: {} } as AxiosResponse;
    if (response.status >= 400) {
      throw new real.AxiosError('Request failed with status code ' + response.status, 'ERR_BAD_REQUEST', config as never, {}, response);
    }
    return response;
  };
  const create: typeof real.default.create = (config) => realCreate({ ...config, adapter: adapter as never });
  return { ...real, default: Object.assign(real.default, { create }) };
});

const { importExportApi } = await import('../services/api');

const CLEAN: VenueFileImportResult = {
  rig_id: 12,
  rig_name: 'Club Nine',
  name_in_file: 'Club Nine',
  renamed: false,
  fixtures_in_file: 3,
  fixtures_imported: 3,
  fixtures_skipped: 0,
  profiles_matched: 2,
  profiles_added: 0,
  profiles_added_names: [],
  groups: 2,
  focus_targets: 1,
  room_shell: true,
  stage_plot: true,
  stage_plot_calibrated: true,
  skipped: [],
  warnings: [],
  format_version: 1,
  app_version: '0.9.0',
  exported_at: '2026-11-28T17:00:00+00:00',
};

afterEach(() => {
  seen.length = 0;
  reply = () => ({ status: 200, data: {} });
});

describe('importExportApi.exportVenueFile', () => {
  it('GETs the rig venue file as a blob and takes the name from Content-Disposition', async () => {
    reply = () => ({ status: 200, data: new Blob(['PK']), headers: { 'content-disposition': 'attachment; filename="Club_Nine.ilsvenue"' } });

    const { blob, filename } = await importExportApi.exportVenueFile(12);

    expect(seen).toHaveLength(1);
    expect(seen[0].method).toBe('get');
    expect(seen[0].url).toBe('/rigs/12/export/venue-file');
    expect(seen[0].responseType).toBe('blob');
    expect(filename).toBe('Club_Nine.ilsvenue');
    expect(blob).toBeInstanceOf(Blob);
    expect(blob.size).toBe(2);
  });

  it('falls back to rig_<id>.ilsvenue with no Content-Disposition', async () => {
    reply = () => ({ status: 200, data: new Blob(['PK']), headers: {} });
    const { filename } = await importExportApi.exportVenueFile(4);
    expect(filename).toBe('rig_4.ilsvenue');
  });
});

describe('importExportApi.importVenueFile', () => {
  it('POSTs the file as multipart field file and returns the summary', async () => {
    reply = () => ({ status: 200, data: CLEAN });
    const file = new File(['PK'], 'Club_Nine.ilsvenue', { type: 'application/zip' });

    const result = await importExportApi.importVenueFile(file);

    expect(seen).toHaveLength(1);
    expect(seen[0].method).toBe('post');
    expect(seen[0].url).toBe('/rigs/import/venue-file');
    const body = seen[0].data as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect((body.get('file') as File).name).toBe('Club_Nine.ilsvenue');
    expect(result).toEqual(CLEAN);
  });

  it('rejects with the server detail on a 400', async () => {
    reply = () => ({ status: 400, data: { detail: 'This is not a venue file: it is not a readable zip.' } });
    const file = new File(['nope'], 'x.ilsvenue');

    await expect(importExportApi.importVenueFile(file)).rejects.toMatchObject({
      response: { status: 400, data: { detail: 'This is not a venue file: it is not a readable zip.' } },
    });
  });
});

describe('venueFileSummary', () => {
  it('says what a clean file brought in', () => {
    const text = venueFileSummary(CLEAN);
    expect(text.headline).toBe('Club Nine');
    expect(text.lines).toEqual([
      '3 of 3 fixtures loaded',
      '2 groups',
      '1 focus point',
      'Room loaded',
      'Stage plot loaded, calibrated',
    ]);
    expect(text.problems).toEqual([]);
  });

  it('leads with the new name when the name was taken', () => {
    const text = venueFileSummary({ ...CLEAN, rig_name: 'Club Nine (imported)', renamed: true });
    expect(text.headline).toBe('Club Nine (imported)');
    expect(text.lines[0]).toBe('Saved as "Club Nine (imported)": a rig named "Club Nine" already exists');
  });

  it('lists every fixture left out and every warning, and says what is absent', () => {
    const text = venueFileSummary({
      ...CLEAN,
      fixtures_in_file: 1,
      fixtures_imported: 0,
      fixtures_skipped: 1,
      groups: 0,
      focus_targets: 0,
      room_shell: false,
      stage_plot: false,
      stage_plot_calibrated: false,
      skipped: [{ index: 0, name: 'Spot 1', reason: 'no fixture profile Acme Spot in this fixture library' }],
      warnings: [{ index: 1, name: 'Wash 1', warning: "mode 'Ext' (16 ch) is not on Acme Wash in this library" }],
    });
    expect(text.lines).toEqual([
      '0 of 1 fixture loaded',
      '0 groups',
      '0 focus points',
      'No room in the file',
      'No stage plot in the file',
    ]);
    expect(text.problems).toEqual([
      'Not loaded: Spot 1: no fixture profile Acme Spot in this fixture library',
      "Wash 1: mode 'Ext' (16 ch) is not on Acme Wash in this library",
    ]);
  });

  it('names the fixture profiles added to this library, after the fixture count', () => {
    const text = venueFileSummary({
      ...CLEAN,
      profiles_matched: 0,
      profiles_added: 2,
      profiles_added_names: ['Acme Spot', 'Foo Wash'],
    });
    expect(text.lines.slice(0, 2)).toEqual([
      '3 of 3 fixtures loaded',
      '2 fixture profiles added to this library: Acme Spot, Foo Wash',
    ]);
    expect(venueFileSummary({ ...CLEAN, profiles_added: 1, profiles_added_names: ['Acme Spot'] }).lines[1]).toBe(
      '1 fixture profile added to this library: Acme Spot',
    );
  });

  it('says nothing about profiles when none were added', () => {
    expect(venueFileSummary(CLEAN).lines.some((line) => line.includes('fixture profile'))).toBe(false);
  });

  it('says a stage plot without calibration is not calibrated', () => {
    expect(venueFileSummary({ ...CLEAN, stage_plot_calibrated: false }).lines).toContain(
      'Stage plot loaded, not calibrated',
    );
  });
});

