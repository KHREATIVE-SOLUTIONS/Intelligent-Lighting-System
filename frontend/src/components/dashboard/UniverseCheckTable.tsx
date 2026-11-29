import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import {
  dmxApi,
  type UniverseCheckResult,
  type UniverseCheckStatus,
  type UniverseRowStatus,
} from '../../services/api';
import UniverseFixDialog, { type UniverseFix } from './UniverseFixDialog';

interface Props {
  // Change it to load the check again (after a new node is chosen, say).
  refreshKey?: number;
  // Called after a fix or an undo changed the patch or the output, once the
  // check has been run again. The table reloads itself either way.
  onChanged?: () => void;
}

function fixMessage(fix: UniverseFix): string {
  if (fix.kind === 'shift') {
    return `Patch shifted: ${fix.moved} fixture${fix.moved === 1 ? '' : 's'} moved. The check was run again.`;
  }
  const offset = `${fix.offset > 0 ? '+' : ''}${fix.offset}`;
  const saved = fix.remembered ? 'and saved with the Art-Net target' : `but not saved (${fix.rememberError ?? 'unknown error'})`;
  return `Output universe offset set to ${offset}, ${saved}. The check was run again.`;
}

const ROW_CHIP: Record<UniverseRowStatus, { label: string; color: 'success' | 'error' | 'default' | 'info' }> = {
  ok: { label: 'OK', color: 'success' },
  not_output_by_node: { label: 'Not output', color: 'error' },
  node_only: { label: 'Nothing patched', color: 'info' },
  unknown: { label: 'Unknown', color: 'default' },
};

const SEVERITY: Record<UniverseCheckStatus, 'success' | 'warning' | 'info'> = {
  ok: 'success',
  mismatch: 'warning',
  unknown: 'info',
  no_patch: 'info',
};

function outputsText(value: boolean | null): string {
  if (value === null) return '?';
  return value ? 'yes' : 'no';
}

// The rig's universes against what the Art-Net output node outputs. Loading
// uses the last discovery scan and sends nothing; only Re-check ArtPolls.
export default function UniverseCheckTable({ refreshKey = 0, onChanged }: Props) {
  const [result, setResult] = useState<UniverseCheckResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [fixOpen, setFixOpen] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [undoToken, setUndoToken] = useState<string | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [undoError, setUndoError] = useState<string | null>(null);

  const load = useCallback(async (scan: boolean) => {
    setLoading(true);
    setError(null);
    try {
      setResult(await dmxApi.universeCheck(scan));
    } catch {
      setError('The universe check could not be read.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(false);
  }, [load, refreshKey]);

  const fixed = async (fix: UniverseFix) => {
    setFixOpen(false);
    setUndoError(null);
    setUndoToken(fix.kind === 'shift' ? fix.undoToken : null);
    setNotice(fixMessage(fix));
    await load(false);
    onChanged?.();
  };

  const undo = async () => {
    if (!undoToken) return;
    setUndoing(true);
    setUndoError(null);
    try {
      await dmxApi.undoShift(undoToken);
      setUndoToken(null);
      setNotice('Patch shift undone: every fixture is back on its universe. The check was run again.');
      await load(false);
      onChanged?.();
    } catch (e) {
      const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
      setUndoError(typeof detail === 'string' ? detail : 'The shift could not be undone.');
    } finally {
      setUndoing(false);
    }
  };

  const rows = result?.universes ?? [];
  const hint = result?.off_by_one ?? null;

  return (
    <Box component="div" data-testid="universe-check" data-status={result?.status ?? ''} sx={{ mt: 1 }}>
      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
        <Typography variant="subtitle2" sx={{ flexGrow: 1 }}>
          Universe check
        </Typography>
        <Button
          size="small"
          variant="outlined"
          onClick={() => void load(true)}
          disabled={loading}
          data-testid="universe-recheck"
          sx={{ minHeight: 36 }}
        >
          {loading ? 'Checking…' : 'Re-check'}
        </Button>
      </Box>

      {error && (
        <Alert severity="error" sx={{ mt: 1 }}>
          {error}
        </Alert>
      )}

      {notice && (
        <Alert
          severity="success"
          sx={{ mt: 1 }}
          data-testid="universe-fix-notice"
          onClose={() => setNotice(null)}
          action={
            undoToken ? (
              <Button
                color="inherit"
                size="small"
                onClick={() => void undo()}
                disabled={undoing}
                data-testid="universe-fix-undo"
              >
                {undoing ? 'Undoing…' : 'Undo'}
              </Button>
            ) : undefined
          }
        >
          {notice}
        </Alert>
      )}
      {undoError && (
        <Alert severity="error" sx={{ mt: 1 }} data-testid="universe-undo-error">
          {undoError}
        </Alert>
      )}

      {result && (
        <>
          <Alert severity={SEVERITY[result.status]} sx={{ mt: 1 }} data-testid="universe-check-reason">
            {result.reason}
          </Alert>
          {hint && (
            <Alert
              severity="warning"
              sx={{ mt: 1 }}
              data-testid="universe-off-by-one"
              action={
                <Button
                  color="inherit"
                  size="small"
                  onClick={() => setFixOpen(true)}
                  data-testid="universe-fix-open"
                  sx={{ minHeight: 36 }}
                >
                  Fix…
                </Button>
              }
            >
              {hint.message}
            </Alert>
          )}
          {hint && (
            <UniverseFixDialog
              open={fixOpen}
              shift={hint.shift === -1 ? -1 : 1}
              offsetAfter={hint.offset_after ?? (result.universe_offset ?? 0) + hint.shift}
              onClose={() => setFixOpen(false)}
              onFixed={(fix) => void fixed(fix)}
            />
          )}
          {result.scan_warnings?.map((w) => (
            <Alert severity="warning" key={w} sx={{ mt: 1 }}>
              {w}
            </Alert>
          ))}
          {rows.length > 0 && (
            <Table size="small" sx={{ mt: 1 }} data-testid="universe-check-table">
              <TableHead>
                <TableRow>
                  <TableCell>Universe</TableCell>
                  <TableCell>Art-Net</TableCell>
                  <TableCell align="right">Fixtures patched</TableCell>
                  <TableCell>Node outputs it</TableCell>
                  <TableCell>Status</TableCell>
                </TableRow>
              </TableHead>
              <TableBody>
                {rows.map((row) => {
                  const chip = ROW_CHIP[row.status];
                  return (
                    <TableRow key={row.universe} data-testid={`universe-row-${row.universe}`} data-status={row.status}>
                      <TableCell>{row.universe}</TableCell>
                      <TableCell>{row.art_net}</TableCell>
                      <TableCell align="right">{row.fixtures}</TableCell>
                      <TableCell>{outputsText(row.node_outputs)}</TableCell>
                      <TableCell>
                        <Chip size="small" label={chip.label} color={chip.color} />
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
          {result.rig?.name && (
            <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.5 }} data-testid="universe-check-rig">
              Patch of {result.rig.demo ? `the demo rig (${result.rig.name})` : `"${result.rig.name}"`}.
            </Typography>
          )}
          <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 0.5 }}>
            Universes are this app's numbers, counted from 0; Art-Net is the Net:Sub-Net:Universe each goes out as.
            {result.universe_offset ? ` Output universe offset: ${result.universe_offset > 0 ? '+' : ''}${result.universe_offset}.` : ''}
          </Typography>
        </>
      )}
    </Box>
  );
}
