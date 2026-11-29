import { useEffect, useState } from 'react';
import {
  Alert,
  Button,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { dmxApi, type UniverseShiftResult } from '../../services/api';

export type UniverseFix =
  | { kind: 'shift'; undoToken: string | null; moved: number }
  | { kind: 'offset'; offset: number; remembered: boolean; rememberError: string | null };

interface Props {
  open: boolean;
  shift: 1 | -1;
  // The offset Offset output would set (current offset plus the shift).
  offsetAfter: number;
  onClose: () => void;
  onFixed: (fix: UniverseFix) => void;
}

function detailOf(e: unknown, fallback: string): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}

const PROBLEM_LABEL: Record<string, string> = {
  below_minimum: 'No such universe',
  above_maximum: 'Past universe 15',
  collision: 'Overlaps a fixture',
};

// The two off-by-one fixes, side by side. Opening it only dry-runs the patch
// shift; nothing changes until one of the two buttons is pressed.
export default function UniverseFixDialog({ open, shift, offsetAfter, onClose, onFixed }: Props) {
  const [preview, setPreview] = useState<UniverseShiftResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState<'shift' | 'offset' | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    let live = true;
    setPreview(null);
    setError(null);
    setLoading(true);
    dmxApi
      .shiftPatch(shift, true)
      .then((p) => live && setPreview(p))
      .catch((e) => live && setError(detailOf(e, 'The patch shift could not be previewed.')))
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, [open, shift]);

  const way = shift === 1 ? 'up' : 'down';
  const offsetText = `${offsetAfter > 0 ? '+' : ''}${offsetAfter}`;

  const applyShift = async () => {
    setBusy('shift');
    setError(null);
    try {
      const done = await dmxApi.shiftPatch(shift, false);
      onFixed({ kind: 'shift', undoToken: done.undo_token ?? null, moved: done.moves.length });
    } catch (e) {
      setError(detailOf(e, 'The patch was not shifted.'));
    } finally {
      setBusy(null);
    }
  };

  const applyOffset = async () => {
    setBusy('offset');
    setError(null);
    try {
      const done = await dmxApi.offsetOutput(shift);
      onFixed({
        kind: 'offset',
        offset: done.universe_offset,
        remembered: done.remembered,
        rememberError: done.remember_error,
      });
    } catch (e) {
      setError(detailOf(e, 'The output was not changed.'));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Dialog open={open} onClose={busy ? undefined : onClose} maxWidth="sm" fullWidth data-testid="universe-fix-dialog">
      <DialogTitle>Fix the off-by-one universe</DialogTitle>
      <DialogContent>
        <Typography variant="body2" sx={{ mb: 1 }}>
          The rig and the node count universes one apart. Pick one fix; nothing changes until you press a button.
        </Typography>
        <Typography variant="body2" sx={{ mb: 0.5 }}>
          <strong>Shift patch</strong> moves every fixture one universe {way}. DMX addresses stay the same, and
          groups, positions, the 3D view and the exports follow. You can undo it afterwards.
        </Typography>
        <Typography variant="body2" sx={{ mb: 1 }}>
          <strong>Offset output</strong> leaves the patch alone and sends every universe one {way} on the network
          (universe offset {offsetText}). Use it when the patch must match the venue's paperwork. If the show is
          running, the lights go dark for one frame while it switches.
        </Typography>

        {loading && <CircularProgress size={20} data-testid="universe-fix-loading" />}
        {error && (
          <Alert severity="error" sx={{ mt: 1 }} data-testid="universe-fix-error">
            {error}
          </Alert>
        )}
        {preview && (
          <>
            {preview.problems.length > 0 && (
              <Alert severity="warning" sx={{ mt: 1 }} data-testid="universe-fix-problems">
                Shift patch cannot be used: {preview.problems.join(' ')}
              </Alert>
            )}
            <Table size="small" sx={{ mt: 1 }} data-testid="universe-fix-preview">
              <TableHead>
                <TableRow>
                  <TableCell>Fixture</TableCell>
                  <TableCell align="right">Address</TableCell>
                  <TableCell align="right">Universe now</TableCell>
                  <TableCell align="right">After shift</TableCell>
                  <TableCell>Problem</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {preview.moves.map((m) => (
                  <TableRow key={m.id} data-testid={`universe-fix-move-${m.id}`} data-problem={m.problem ?? ''}>
                    <TableCell>{m.name}</TableCell>
                    <TableCell align="right">{m.dmx_address}</TableCell>
                    <TableCell align="right">{m.old_universe}</TableCell>
                    <TableCell align="right">{m.new_universe}</TableCell>
                    <TableCell>{m.problem ? PROBLEM_LABEL[m.problem] ?? m.problem : ''}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </>
        )}
      </DialogContent>
      <DialogActions>
        <Button onClick={onClose} disabled={busy !== null} data-testid="universe-fix-cancel">
          Cancel
        </Button>
        <Button
          variant="outlined"
          onClick={() => void applyOffset()}
          disabled={busy !== null || Math.abs(offsetAfter) > 16}
          data-testid="universe-fix-offset"
        >
          {busy === 'offset' ? 'Switching…' : `Offset output (${offsetText})`}
        </Button>
        <Button
          variant="contained"
          onClick={() => void applyShift()}
          disabled={busy !== null || !preview?.ok}
          data-testid="universe-fix-shift"
        >
          {busy === 'shift' ? 'Shifting…' : `Shift patch ${way}`}
        </Button>
      </DialogActions>
    </Dialog>
  );
}
