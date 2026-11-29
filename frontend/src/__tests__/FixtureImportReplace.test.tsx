/**
 * /fixtures?import=ofl|gdtf&replace=1: the readiness modes check links here for a fuller
 * profile over one in use, and the import dialog opens with Replace existing ticked.
 * Without replace=1 it opens unticked, as before.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import FixtureLibrary from '../components/fixtures/FixtureLibrary';
import { fixturesApi } from '../services/api';

vi.mock('../services/api', () => ({
  fixturesApi: {
    getManufacturers: vi.fn(), list: vi.fn(), importOFL: vi.fn(), importGDTFFiles: vi.fn(),
    rematchPreview: vi.fn(), rematchApply: vi.fn(),
  },
}));

const api = vi.mocked(fixturesApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

async function openAt(url: string) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <FixtureLibrary />
    </MemoryRouter>,
  );
  await flush();
}

const replaceBox = () =>
  screen.getByRole('checkbox', { name: /Replace existing/ }) as HTMLInputElement;

beforeEach(() => {
  api.getManufacturers.mockResolvedValue([]);
  api.list.mockResolvedValue({ items: [], total: 0, page: 1, size: 24, pages: 1 } as never);
});
afterEach(cleanup);

describe('Fixture Library import links with replace=1', () => {
  it('opens the GDTF import with Replace ticked', async () => {
    await openAt('/fixtures?import=gdtf&replace=1');
    expect(screen.getByText('Import GDTF fixture files')).toBeTruthy();
    expect(replaceBox().checked).toBe(true);
  });

  it('opens the OFL import with Replace ticked', async () => {
    await openAt('/fixtures?import=ofl&replace=1');
    expect(replaceBox().checked).toBe(true);
  });

  it('leaves Replace unticked without replace=1', async () => {
    await openAt('/fixtures?import=gdtf');
    expect(screen.getByText('Import GDTF fixture files')).toBeTruthy();
    expect(replaceBox().checked).toBe(false);
  });
});
