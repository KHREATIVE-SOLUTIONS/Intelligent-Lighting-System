import { useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  List,
  ListItemButton,
  ListItemText,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import { Replay as RewalkIcon, Undo as UndoIcon } from '@mui/icons-material';
import { functionWalkApi } from '../../services/api';
import {
  LIKELIHOOD_LABEL,
  type ModeCandidate,
  type ModeChangePlan,
  type ModeCheck,
} from '../../utils/functionWalk';

export interface ModeCheckTarget {
  fixtureId: number;
  label: string;
}

interface ModeCheckDialogProps {
  rigId: number;
  /** The light whose mode is being checked; the dialog is open while this is set. */
  target: ModeCheckTarget | null;
  /** A walk is running: it is stopped before a mode is changed (the change is refused while it runs). */
  /** A walk with the light is not let go (running, or finished but still able to step Back). */
  walkRunning: boolean;
  onStopWalk: () => Promise<void>;
  onClose: () => void;
  /** After the mode changed (with its undo token, kept by the panel), or null once it was put back. */
  onChanged?: (fixtureId: number, change: { label: string; modeName: string; token: string | null } | null) => void;
  /** Walk this light again, in full. */
  onRewalk?: (fixtureId: number) => void;
}

type Phase = 'pick' | 'confirm' | 'done';

const errorText = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  const message = (detail as { message?: unknown } | undefined)?.message;
  return typeof message === 'string' && message ? message : fallback;
};

const LIKELIHOOD_COLOR: Record<ModeCandidate['likelihood'], 'warning' | 'info' | 'default'> = {
  likely: 'warning',
  possible: 'info',
  unlikely: 'default',
};

/**
 * Check DMX mode, from a failed function walk step. Lists the profile's other
 * modes, most likely to explain the failure first, each with one plain reason.
 * Nothing changes until the operator picks one and confirms the old and new
 * mode, footprint and any collisions; a change that would collide is refused.
 * Undo puts the old mode back; Re-walk walks the light again in full.
 */
export default function ModeCheckDialog({
  rigId,
  target,
  walkRunning,
  onStopWalk,
  onClose,
  onChanged,
  onRewalk,
}: ModeCheckDialogProps) {
  const [check, setCheck] = useState<ModeCheck | null>(null);
  const [picked, setPicked] = useState<number | null>(null);
  const [plan, setPlan] = useState<ModeChangePlan | null>(null);
  const [applied, setApplied] = useState<ModeChangePlan | null>(null);
  const [phase, setPhase] = useState<Phase>('pick');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const fixtureId = target?.fixtureId ?? null;

  useEffect(() => {
    setCheck(null);
    setPicked(null);
    setPlan(null);
    setApplied(null);
    setPhase('pick');
    setError(null);
    setNotice(null);
    if (fixtureId == null) return undefined;
    let live = true;
    setBusy(true);
    functionWalkApi
      .modeCheck(rigId, fixtureId)
      .then((body) => {
        if (live) setCheck(body);
      })
      .catch((err) => {
        if (live) setError(errorText(err, 'Could not read this light’s DMX modes.'));
      })
      .finally(() => {
        if (live) setBusy(false);
      });
    return () => {
      live = false;
    };
  }, [rigId, fixtureId]);

  const review = async () => {
    if (fixtureId == null || picked == null) return;
    setBusy(true);
    setError(null);
    try {
      setPlan(await functionWalkApi.changeMode(rigId, fixtureId, picked, true));
      setPhase('confirm');
    } catch (err) {
      setError(errorText(err, 'Could not check that mode.'));
    } finally {
      setBusy(false);
    }
  };

  const confirm = async () => {
    if (fixtureId == null || !plan || plan.refused) return;
    setBusy(true);
    setError(null);
    try {
      if (walkRunning) await onStopWalk();
      const done = await functionWalkApi.changeMode(rigId, fixtureId, plan.after.id, false);
      setApplied(done);
      setNotice(done.message);
      setPhase('done');
      onChanged?.(fixtureId, { label: done.label, modeName: done.after.name, token: done.undo?.token ?? null });
    } catch (err) {
      setError(errorText(err, 'Could not change the mode.'));
    } finally {
      setBusy(false);
    }
  };

  const undo = async () => {
    if (fixtureId == null || !applied?.undo) return;
    setBusy(true);
    setError(null);
    try {
      const result = await functionWalkApi.undoModeChange(rigId, applied.undo.token);
      setApplied({ ...applied, undo: null });
      setNotice(result.message);
      onChanged?.(fixtureId, null);
    } catch (err) {
      setError(errorText(err, 'Could not undo the mode change.'));
    } finally {
      setBusy(false);
    }
  };

  const renderPick = () => {
    if (!check) return busy ? <CircularProgress size={24} /> : null;
    return (
      <Stack spacing={1.5}>
        <Typography variant="body2" color="text.secondary">
          Patched as {check.current ? `${check.current.name} (${check.current.channel_count} channels)` : 'no DMX mode'}
          {check.failed.length > 0 && `; failed: ${check.failed.flatMap((f) => f.titles).join(', ')}`}.
        </Typography>
        <Typography variant="body2" data-testid="mode-check-message">
          {check.message}
        </Typography>
        {check.candidates.length > 0 && (
          <List dense disablePadding data-testid="mode-check-candidates">
            {check.candidates.map((c) => (
              <ListItemButton
                key={c.id}
                selected={picked === c.id}
                onClick={() => setPicked(c.id)}
                data-testid={`mode-check-candidate-${c.id}`}
                sx={{ borderRadius: 1, alignItems: 'flex-start' }}
              >
                <ListItemText
                  primary={
                    <Stack direction="row" spacing={1} alignItems="center">
                      <span>
                        {c.name} ({c.channel_count} channels)
                      </span>
                      <Chip
                        size="small"
                        color={c.collides ? 'error' : LIKELIHOOD_COLOR[c.likelihood]}
                        label={c.collides ? 'Would collide' : LIKELIHOOD_LABEL[c.likelihood]}
                      />
                    </Stack>
                  }
                  secondary={c.reason}
                />
              </ListItemButton>
            ))}
          </List>
        )}
      </Stack>
    );
  };

  const renderConfirm = (p: ModeChangePlan) => (
    <Stack spacing={1.5} data-testid="mode-check-confirm">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell />
            <TableCell>DMX mode</TableCell>
            <TableCell>Footprint</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          <TableRow>
            <TableCell>Now</TableCell>
            <TableCell data-testid="mode-check-before">
              {p.before ? `${p.before.name} (${p.before.channel_count} ch)` : 'none'}
            </TableCell>
            <TableCell>{p.before?.footprint ?? '-'}</TableCell>
          </TableRow>
          <TableRow>
            <TableCell>After</TableCell>
            <TableCell data-testid="mode-check-after">
              {p.after.name} ({p.after.channel_count} ch)
            </TableCell>
            <TableCell>{p.after.footprint}</TableCell>
          </TableRow>
        </TableBody>
      </Table>
      {p.refused ? (
        <Alert severity="error" data-testid="mode-check-refused">
          {p.message}
        </Alert>
      ) : (
        <Alert severity="info" icon={false} data-testid="mode-check-collisions">
          No address collisions with the new footprint.
          {p.walk_goes_stale ? ' This light’s walk results will no longer count: walk it again after the change.' : ''}
          {walkRunning ? ' The running walk will be stopped first.' : ''}
        </Alert>
      )}
      <Typography variant="caption" color="text.secondary">
        This changes the patch only. Set the same mode on the unit itself.
      </Typography>
    </Stack>
  );

  const renderDone = () => (
    <Stack spacing={1.5} data-testid="mode-check-done">
      {notice && <Alert severity="success">{notice}</Alert>}
    </Stack>
  );

  return (
    <Dialog open={target !== null} onClose={onClose} maxWidth="sm" fullWidth>
      {target && (
        <>
          <DialogTitle sx={{ pb: 0.5 }}>Check DMX mode: {target.label}</DialogTitle>
          <DialogContent>
            {error && (
              <Alert severity="error" sx={{ mb: 1 }} onClose={() => setError(null)} data-testid="mode-check-error">
                {error}
              </Alert>
            )}
            {phase === 'pick' && renderPick()}
            {phase === 'confirm' && plan && renderConfirm(plan)}
            {phase === 'done' && renderDone()}
          </DialogContent>
          <DialogActions>
            {phase === 'confirm' && (
              <Button disabled={busy} onClick={() => setPhase('pick')}>
                Back
              </Button>
            )}
            {phase === 'done' && applied?.undo && (
              <Button startIcon={<UndoIcon />} disabled={busy} onClick={() => void undo()} data-testid="mode-check-undo">
                Undo
              </Button>
            )}
            <Box sx={{ flexGrow: 1 }} />
            {phase === 'pick' && (
              <Button variant="contained" disabled={busy || picked == null} onClick={() => void review()}>
                Review change
              </Button>
            )}
            {phase === 'confirm' && plan && (
              <Button variant="contained" color="warning" disabled={busy || plan.refused} onClick={() => void confirm()}>
                Change mode
              </Button>
            )}
            {phase === 'done' && onRewalk && (
              <Button
                variant="contained"
                startIcon={<RewalkIcon />}
                disabled={busy}
                onClick={() => onRewalk(target.fixtureId)}
                data-testid="mode-check-rewalk"
              >
                Re-walk this fixture
              </Button>
            )}
            <Button onClick={onClose}>Close</Button>
          </DialogActions>
        </>
      )}
    </Dialog>
  );
}
