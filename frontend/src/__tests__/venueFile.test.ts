// Venue file (docs/VENUE_FILE.md): the two calls in services/api.ts, tested against a stubbed
// fetch, and the import summary in words (utils/venueFile.ts).
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { VenueFileImportResult } from '../services/api';
import { venueFileSummary } from '../utils/venueFile';

// api.ts builds its client with axios.create. Make that client go through fetch, so a stubbed
// global fetch sees exactly the request the app would send.
vi.mock('axios', async (importOriginal) => {
  const real = await importOriginal<typeof import('axios')>();
  const create: typeof real.default.create = (config) => real.default.create({ ...config, adapter: 'fetch' });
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
  vi.unstubAllGlobals();
});

function stubFetch(response: Response) {
  const fetchMock = vi.fn(async (_input: RequestInfo | URL, _init?: RequestInit) => response);
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

function requestOf(fetchMock: ReturnType<typeof stubFetch>) {
  const [input, init] = fetchMock.mock.calls[0];
  const request = input instanceof Request ? input : new Request(String(input), init);
  return { request, init };
}

describe('importExportApi.exportVenueFile', () => {
  it('GETs the rig venue file and takes the name from Content-Disposition', async () => {
    const fetchMock = stubFetch(new Response(new Blob(['PK']), {
      status: 200,
      headers: { 'Content-Type': 'application/zip', 'Content-Disposition': 'attachment; filename="Club_Nine.ilsvenue"' },
    }));

    const { blob, filename } = await importExportApi.exportVenueFile(12);

    const { request } = requestOf(fetchMock);
    expect(request.method).toBe('GET');
    expect(new URL(request.url, 'http://x').pathname).toBe('/api/rigs/12/export/venue-file');
    expect(filename).toBe('Club_Nine.ilsvenue');
    expect(await blob.text()).toBe('PK');
  });

  it('falls back to rig_<id>.ilsvenue with no Content-Disposition', async () => {
    stubFetch(new Response(new Blob(['PK']), { status: 200, headers: { 'Content-Type': 'application/zip' } }));
    const { filename } = await importExportApi.exportVenueFile(4);
    expect(filename).toBe('rig_4.ilsvenue');
  });
});

describe('importExportApi.importVenueFile', () => {
  it('POSTs the file as multipart field "file" and returns the summary', async () => {
    const fetchMock = stubFetch(new Response(JSON.stringify(CLEAN), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    }));
    const file = new File(['PK'], 'Club_Nine.ilsvenue', { type: 'application/zip' });

    const result = await importExportApi.importVenueFile(file);

    const { request, init } = requestOf(fetchMock);
    expect(request.method).toBe('POST');
    expect(new URL(request.url, 'http://x').pathname).toBe('/api/rigs/import/venue-file');
    const body = (init?.body ?? (await request.formData())) as FormData;
    expect(body).toBeInstanceOf(FormData);
    expect((body.get('file') as File).name).toBe('Club_Nine.ilsvenue');
    expect(result).toEqual(CLEAN);
  });

  it('rejects with the server detail on a 400', async () => {
    stubFetch(new Response(JSON.stringify({ detail: 'This is not a venue file: it is not a readable zip.' }), {
      status: 400,
      headers: { 'Content-Type': 'application/json' },
    }));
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

  it('says a stage plot without calibration is not calibrated', () => {
    expect(venueFileSummary({ ...CLEAN, stage_plot_calibrated: false }).lines).toContain(
      'Stage plot loaded, not calibrated',
    );
  });
});
