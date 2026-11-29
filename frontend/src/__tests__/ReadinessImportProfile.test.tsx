/**
 * The Fixture profiles check, for a fixture the venue patch named that has no
 * profile: it names the type and links to the Fixture Library's OFL and GDTF import.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen, within } from '@testing-library/react';
import ReadinessDialog from '../components/rig/ReadinessDialog';
import { readinessApi } from '../services/api';
import { fixtureImportPath, missingTypeText } from '../utils/readiness';
import type { ReadinessCheck, ReadinessReport } from '../utils/readiness';

vi.mock('../services/api', () => ({
  readinessApi: { get: vi.fn(), autoGroups: vi.fn(), readdress: vi.fn(), setModes: vi.fn(), undoFix: vi.fn() },
}));

const api = vi.mocked(readinessApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

const PROFILES: ReadinessCheck = {
  id: 'profiles',
  title: 'Fixture profiles',
  status: 'fail',
  message: '2 fixtures have no fixture profile that matched (Mega 1 and Mega 2).',
  fixture_ids: [11, 12],
  fixture_count: 2,
  fix: 'import-profile',
  missing_types: [{ type: 'Robe MegaPointe', fixture_ids: [11, 12], fixture_count: 2 }],
};
const GROUPS: ReadinessCheck = {
  id: 'groups', title: 'Groups', status: 'ok', message: 'Every fixture is in a group.',
  fixture_ids: [], fixture_count: 0, fix: null,
};

function report(checks: ReadinessCheck[]): ReadinessReport {
  const counts = { ok: 0, warn: 0, fail: 0 };
  checks.forEach((c) => { counts[c.status] += 1; });
  const status = counts.fail ? 'fail' : counts.warn ? 'warn' : 'ok';
  return { rig_id: 7, rig_name: 'Club', status, counts, checks, operator_guide: 'docs/READINESS.md' };
}

beforeEach(() => { api.get.mockReset(); });
afterEach(cleanup);

describe('ReadinessDialog: a fixture with no profile', () => {
  it('names the venue type and links to the OFL and GDTF import', async () => {
    api.get.mockResolvedValue(report([PROFILES, GROUPS]));
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} />);
    await flush();

    const row = screen.getByTestId('readiness-check-profiles');
    expect(within(row).getByText('Robe MegaPointe (2 fixtures)')).toBeTruthy();

    const ofl = within(row).getByRole('link', { name: 'Import OFL file' });
    const gdtf = within(row).getByRole('link', { name: 'Import GDTF file' });
    expect(ofl.getAttribute('href')).toBe('/fixtures?import=ofl');
    expect(gdtf.getAttribute('href')).toBe('/fixtures?import=gdtf');
    // A new tab: the rig editor and this panel stay open for Check again.
    expect(ofl.getAttribute('target')).toBe('_blank');
    expect(gdtf.getAttribute('target')).toBe('_blank');
    // Links, not a fix that writes: nothing else is offered to press for it.
    expect(within(row).queryByRole('button', { name: /Make groups|Re-address|Set modes/ })).toBeNull();
  });

  it('offers no import links when every fixture has a profile', async () => {
    api.get.mockResolvedValue(report([
      { ...PROFILES, status: 'ok', message: 'Every fixture has a matched profile.', fixture_ids: [], fixture_count: 0, fix: null, missing_types: [] },
    ]));
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} />);
    await flush();

    expect(screen.queryByTestId('readiness-import-profile')).toBeNull();
    expect(screen.queryByRole('link', { name: /Import (OFL|GDTF) file/ })).toBeNull();
  });
});

const MODES: ReadinessCheck = {
  id: 'modes',
  title: 'DMX modes',
  status: 'warn',
  message: '1 fixture have no DMX mode set (Old Par), so each one\'s footprint is only guessed as 16 channels.',
  fixture_ids: [21],
  fixture_count: 1,
  fix: 'set-modes',
  import_fix: 'import-profile',
  incomplete_types: [{ type: 'Acme Old Par', fixture_ids: [21], fixture_count: 1 }],
  import_message: '1 fixture (Old Par) may be on an incomplete profile.',
};

describe('ReadinessDialog: a fixture whose profile may be incomplete', () => {
  it('shows the type on the modes row with Replace import links beside Set modes', async () => {
    api.get.mockResolvedValue(report([MODES, GROUPS]));
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} />);
    await flush();

    const row = screen.getByTestId('readiness-check-modes');
    const block = within(row).getByTestId('readiness-import-fuller');
    expect(within(block).getByText('Acme Old Par (1 fixture)')).toBeTruthy();
    expect(within(block).getByText('1 fixture (Old Par) may be on an incomplete profile.')).toBeTruthy();
    expect(block.textContent).toContain('Tick Replace existing');

    const ofl = within(block).getByRole('link', { name: 'Import OFL file' });
    const gdtf = within(block).getByRole('link', { name: 'Import GDTF file' });
    expect(ofl.getAttribute('href')).toBe('/fixtures?import=ofl&replace=1');
    expect(gdtf.getAttribute('href')).toBe('/fixtures?import=gdtf&replace=1');
    expect(ofl.getAttribute('target')).toBe('_blank');
    expect(gdtf.getAttribute('target')).toBe('_blank');
    // Set modes stays the row's fix.
    expect(within(row).getByRole('button', { name: /Set modes/ })).toBeTruthy();
    // The profiles row's wording is not reused here.
    expect(within(row).queryByTestId('readiness-import-profile')).toBeNull();
  });

  it('offers no Replace links when no profile is suspect', async () => {
    api.get.mockResolvedValue(report([
      { ...MODES, import_fix: null, incomplete_types: [], import_message: null },
    ]));
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} />);
    await flush();

    expect(screen.queryByTestId('readiness-import-fuller')).toBeNull();
    expect(screen.queryByRole('link', { name: /Import (OFL|GDTF) file/ })).toBeNull();
  });
});

describe('import profile helpers', () => {
  it('builds the Fixture Library import URLs and words a type', () => {
    expect(fixtureImportPath('ofl')).toBe('/fixtures?import=ofl');
    expect(fixtureImportPath('gdtf')).toBe('/fixtures?import=gdtf');
    expect(fixtureImportPath('gdtf', true)).toBe('/fixtures?import=gdtf&replace=1');
    expect(missingTypeText({ type: 'Par 64', fixture_ids: [1], fixture_count: 1 })).toBe('Par 64 (1 fixture)');
  });
});
