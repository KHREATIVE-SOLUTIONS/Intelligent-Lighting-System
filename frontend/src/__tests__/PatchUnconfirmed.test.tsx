// A patch read off a photo (docs/PATCH_SHEET_IMPORT.md): each fixture tagged patch_unconfirmed shows an
// Unconfirmed chip in the patch table with a Confirm beside it; the readiness row "Patch read from a
// photo" offers Confirm all, which asks first and then confirms every fixture on the rig (not just the
// 50 listed), and Open patch editor, which hands the named fixtures to the editor.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import PatchTable from '../components/rig/PatchTable';
import ReadinessDialog from '../components/rig/ReadinessDialog';
import { readinessApi } from '../services/api';
import type { ConfirmPatchResult, ReadinessCheck, ReadinessReport } from '../utils/readiness';
import type { RigFixture } from '../types';

vi.mock('../services/api', () => ({
  readinessApi: {
    get: vi.fn(), autoGroups: vi.fn(), readdress: vi.fn(), setModes: vi.fn(), undoFix: vi.fn(),
    confirmPatch: vi.fn(), handoffPack: vi.fn(), patchSheet: vi.fn(),
  },
}));

const api = vi.mocked(readinessApi);
const flush = () => act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

function fixture(id: number, address: number, tags: string[]): RigFixture {
  return {
    id, rig_id: 7, fixture_id: 1, name: `Spot ${id}`, universe: 0, dmx_address: address, mode_id: null,
    position_x: 0, position_y: 5, position_z: 0, rotation_x: 0, rotation_y: 0, rotation_z: 0,
    tags, is_active: true, is_inverted: false, is_address_locked: false,
  } as unknown as RigFixture;
}

describe('the patch table', () => {
  afterEach(cleanup);

  const FIXTURES = [
    fixture(1, 1, ['position_source:template', 'patch_unconfirmed']),
    fixture(2, 17, ['position_source:csv']),
  ];

  it('shows Unconfirmed only on fixtures read off a photo, and counts them', () => {
    render(<PatchTable fixtures={FIXTURES} onConfirmPatch={() => {}} />);

    expect(screen.getByTestId('patch-unconfirmed-1').textContent).toBe('Unconfirmed');
    expect(screen.queryByTestId('patch-unconfirmed-2')).toBeNull();
    expect(screen.getByTestId('patch-unconfirmed-summary').textContent).toContain('1 fixture patched from a photo');
  });

  it('Confirm hands that one fixture to the editor', () => {
    const onConfirmPatch = vi.fn();
    render(<PatchTable fixtures={FIXTURES} onConfirmPatch={onConfirmPatch} />);

    fireEvent.click(screen.getByRole('button', { name: 'Confirm the patch of Spot 1' }));

    expect(onConfirmPatch).toHaveBeenCalledWith(1);
    expect(screen.queryByTestId('patch-confirm-2')).toBeNull();
  });

  it('leaves Confirm out without a handler, and shows no summary when none is unconfirmed', () => {
    const { rerender } = render(<PatchTable fixtures={FIXTURES} />);
    expect(screen.getByTestId('patch-unconfirmed-1')).toBeTruthy();
    expect(screen.queryByTestId('patch-confirm-1')).toBeNull();

    rerender(<PatchTable fixtures={[FIXTURES[1]]} />);
    expect(screen.queryByTestId('patch-unconfirmed-summary')).toBeNull();
  });
});

describe('Confirm all in the Readiness dialog', () => {
  // 60 fixtures, of which the backend lists 50: Confirm all must not send only those.
  const PATCH: ReadinessCheck = {
    id: 'patch_unconfirmed', title: 'Patch read from a photo', status: 'warn',
    message: '60 fixtures were patched from a photo of a patch sheet.',
    fixture_ids: Array.from({ length: 50 }, (_, i) => i + 1), fixture_count: 60, fix: 'confirm-patch',
    fixture_names: [{ id: 1, name: 'Spot 1' }],
  };
  const DONE: ReadinessCheck = { ...PATCH, status: 'ok', message: 'Nothing waiting.', fixture_ids: [], fixture_count: 0, fix: null };
  const report = (check: ReadinessCheck): ReadinessReport => ({
    rig_id: 7, rig_name: 'Club', status: check.status, operator_guide: 'docs/READINESS.md',
    counts: { ok: check.status === 'ok' ? 1 : 0, warn: check.status === 'warn' ? 1 : 0, fail: 0 }, checks: [check],
  });
  const CONFIRMED: ConfirmPatchResult = {
    rig_id: 7, confirmed: Array.from({ length: 60 }, (_, i) => ({ id: i + 1, name: `Spot ${i + 1}` })),
    not_found: [], remaining: 0, message: 'Confirmed the patch of 60 fixtures.',
  };

  beforeEach(() => {
    vi.clearAllMocks();
    api.get.mockResolvedValueOnce(report(PATCH)).mockResolvedValue(report(DONE));
    api.confirmPatch.mockResolvedValue(CONFIRMED);
  });
  afterEach(cleanup);

  it('asks first, then confirms every fixture on the rig and reads the checks again', async () => {
    const onChanged = vi.fn();
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} onChanged={onChanged} />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: 'Confirm all' }));
    expect(api.confirmPatch).not.toHaveBeenCalled();
    expect(screen.getByTestId('readiness-confirm-patch-ask').textContent).toContain('all 60');

    fireEvent.click(screen.getByTestId('readiness-confirm-confirm-patch'));
    await flush();

    expect(api.confirmPatch).toHaveBeenCalledWith(7, 'all');
    expect(onChanged).toHaveBeenCalled();
    expect(api.get).toHaveBeenCalledTimes(2);
    expect(screen.getByTestId('readiness-fix-note').textContent).toContain('Confirmed the patch of 60 fixtures.');
  });

  it('Cancel confirms nothing', async () => {
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} />);
    await flush();

    fireEvent.click(screen.getByRole('button', { name: 'Confirm all' }));
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    await flush();

    expect(api.confirmPatch).not.toHaveBeenCalled();
    expect(screen.queryByTestId('readiness-confirm-patch-ask')).toBeNull();
  });

  it('Open patch editor hands the named fixtures over, and is left out without a handler', async () => {
    const onOpenPatch = vi.fn();
    const { unmount } = render(
      <ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} onOpenPatch={onOpenPatch} />,
    );
    await flush();

    fireEvent.click(screen.getByTestId('readiness-open-patch'));
    expect(onOpenPatch).toHaveBeenCalledWith(PATCH.fixture_ids);
    unmount();

    api.get.mockResolvedValueOnce(report(PATCH));
    render(<ReadinessDialog open rigId={7} rigName="Club" onClose={() => {}} />);
    await flush();
    expect(screen.queryByTestId('readiness-open-patch')).toBeNull();
  });
});
