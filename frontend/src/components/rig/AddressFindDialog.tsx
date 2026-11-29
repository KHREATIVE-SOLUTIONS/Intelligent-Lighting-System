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
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Typography,
} from '@mui/material';
import {
  ArrowBack as BackIcon,
  ArrowForward as NextIcon,
  CheckCircle as LitIcon,
  Replay as RewalkIcon,
  Stop as StopIcon,
  Undo as UndoIcon,
} from '@mui/icons-material';
import { functionWalkApi } from '../../services/api';
import {
  ADDRESS_KIND_LABEL,
  addressReleasedMessage,
  type AddressChangePlan,
  type AddressFindPayload,
  type AddressFindState,
} from '../../utils/functionWalk';

export interface AddressFindTarget {
  fixtureId: number;
  label: string;
}

/** What the panel keeps about a change made here, for its own Undo row. */
export interface AddressChange {
  label: string;
  addressLabel: string;
  token: string | null;
}

interface AddressFindDialogProps {
  rigId: number;
  /** The light being looked for; the dialog is open while this is set. */
  target: AddressFindTarget | null;
  /** A walk with the light is not let go: it is stopped before the lights are taken or the patch changes. */
  walkRunning: boolean;
  onStopWalk: () => Promise<void>;
  onClose: () => void;
  /** After the address changed (with its undo token), or null once it was put back. */
  onChanged?: (fixtureId: number, change: AddressChange | null) => void;
  /** Walk this light again, in full. */
  onRewalk?: (fixtureId: number) => void;
}

type Phase = 'intro' | 'find' | 'review' | 'done';

const POLL_MS = 2000;

const errorText = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  const message = (detail as { message?: unknown } | undefined)?.message;
  return typeof message === 'string' && message ? message : fallback;
};

/**
 * Find address, for a light that stayed dark in the function walk. With the
 * room dark it lights the light's channels at one free start address at a
 * time, most likely first (off by one, digits swapped, ...), steady, and the
 * operator steps Next and Back until the light comes on. That one lit lets go
 * and shows the patch change; nothing is written until Change address. Undo
 * puts the old address back; Re-walk walks the light again in full. Stop,
 * closing the dialog or losing the connection let go of the light.
 */
export default function AddressFindDialog({
  rigId,
  target,
  walkRunning,
  onStopWalk,
  onClose,
  onChanged,
  onRewalk,
}: AddressFindDialogProps) {
  const [phase, setPhase] = useState<Phase>('intro');
  const [find, setFind] = useState<AddressFindState | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);
  const [otherUniverse, setOtherUniverse] = useState('');
  const [plan, setPlan] = useState<AddressChangePlan | null>(null);
  const [applied, setApplied] = useState<AddressChangePlan | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);

  const fixtureId = target?.fixtureId ?? null;

  useEffect(() => {
    setPhase('intro');
    setFind(null);
    setBlocked(null);
    setOtherUniverse('');
    setPlan(null);
    setApplied(null);
    setError(null);
    setNotice(null);
  }, [rigId, fixtureId]);

  const take = (payload: AddressFindPayload) => {
    setFind(payload.find);
    setBlocked(payload.output_blocked_reason);
  };

  // Liveness: the box lets go of the light when this socket closes.
  const findId = find?.holding ? find.find_id : null;
  useEffect(() => {
    if (!findId || typeof WebSocket === 'undefined') return undefined;
    let socket: WebSocket | null = null;
    try {
      socket = new WebSocket(functionWalkApi.addressFindSocketUrl(rigId, findId));
    } catch {
      // The idle timeout on the box is the guarantee.
    }
    return () => {
      try {
        socket?.close();
      } catch {
        // already closed
      }
    };
  }, [rigId, findId]);

  // Notice when the box let go by itself (two minutes idle, another test took over).
  useEffect(() => {
    if (!findId) return undefined;
    const timer = setInterval(() => {
      functionWalkApi
        .addressFind(rigId)
        .then((payload) => {
          if (!payload.find || payload.find.find_id !== findId) {
            setFind((f) => (f ? { ...f, holding: false, status: 'released', released_reason: 'taken' } : f));
          } else {
            take(payload);
          }
        })
        .catch(() => undefined);
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [rigId, findId]);

  const universeChoice = (): number | null | 'bad' => {
    const text = otherUniverse.trim();
    if (!text) return null;
    const n = Number(text);
    return Number.isInteger(n) && n >= 1 && n <= 32768 ? n - 1 : 'bad';
  };

  const start = async () => {
    if (fixtureId == null) return;
    const other = universeChoice();
    if (other === 'bad') {
      setError('Type a universe number from 1 up, or leave it empty.');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      if (walkRunning) await onStopWalk();
      take(await functionWalkApi.startAddressFind(rigId, fixtureId, other));
      setPhase('find');
    } catch (err) {
      setError(errorText(err, 'Could not start Find address.'));
    } finally {
      setBusy(false);
    }
  };

  const step = async (delta: 1 | -1) => {
    if (!find) return;
    setBusy(true);
    setError(null);
    try {
      take(
        delta > 0
          ? await functionWalkApi.addressFindNext(rigId, find.find_id)
          : await functionWalkApi.addressFindBack(rigId, find.find_id)
      );
    } catch (err) {
      setError(errorText(err, 'Could not move to that address.'));
    } finally {
      setBusy(false);
    }
  };

  const stop = async () => {
    setBusy(true);
    try {
      // The answer has no find once it is stopped: keep the one shown, marked let go.
      await functionWalkApi.stopAddressFind(rigId);
    } catch {
      // The socket closing and the idle timeout are the guarantee.
    } finally {
      setFind((f) => (f ? { ...f, holding: false, status: 'released', released_reason: f.released_reason ?? 'stopped' } : f));
      setBlocked(null);
      setBusy(false);
    }
  };

  const lit = async () => {
    if (!find) return;
    setBusy(true);
    setError(null);
    try {
      const payload = await functionWalkApi.addressFindLit(rigId, find.find_id);
      take(payload);
      if (payload.plan) {
        setPlan(payload.plan);
        setPhase('review');
      }
    } catch (err) {
      setError(errorText(err, 'Could not check that address.'));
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
      const done = await functionWalkApi.changeAddress(rigId, fixtureId, plan.after.universe, plan.after.dmx_address, false);
      setApplied(done);
      setNotice(done.message);
      setPhase('done');
      onChanged?.(fixtureId, { label: done.label, addressLabel: done.after.address_label, token: done.undo?.token ?? null });
    } catch (err) {
      setError(errorText(err, 'Could not change the address.'));
    } finally {
      setBusy(false);
    }
  };

  const undo = async () => {
    if (fixtureId == null || !applied?.undo) return;
    setBusy(true);
    setError(null);
    try {
      const result = await functionWalkApi.undoAddressChange(rigId, applied.undo.token);
      setApplied({ ...applied, undo: null });
      setNotice(result.message);
      onChanged?.(fixtureId, null);
    } catch (err) {
      setError(errorText(err, 'Could not undo the address change.'));
    } finally {
      setBusy(false);
    }
  };

  const close = () => {
    if (find?.holding) void functionWalkApi.stopAddressFind(rigId).catch(() => undefined);
    onClose();
  };

  const holding = find?.holding ?? false;

  const renderIntro = () => (
    <Stack spacing={1.5} data-testid="address-find-intro">
      <Typography variant="body2">
        The room goes dark and this light’s channels are lit at one free address at a time, steady, most likely first.
        Watch for the light to come on, then press That one lit.
      </Typography>
      <Typography variant="body2" color="text.secondary">
        Only addresses where no other light is patched are tried, so nothing else in the rig will come on.
        {walkRunning ? ' The running walk will be stopped first.' : ''}
      </Typography>
      <TextField
        size="small"
        label="Also try universe (optional)"
        value={otherUniverse}
        onChange={(e) => setOtherUniverse(e.target.value)}
        inputProps={{ inputMode: 'numeric', 'data-testid': 'address-find-universe' }}
        helperText="If the light may be on another universe, type its number."
        sx={{ maxWidth: 260 }}
      />
    </Stack>
  );

  const renderFind = (f: AddressFindState) => {
    const c = f.candidate;
    const released = addressReleasedMessage(f);
    return (
      <Stack spacing={1.5} data-testid="address-find-step">
        <Typography variant="body2" color="text.secondary">
          Patched at {f.patched.footprint}, {f.channel_count} channels.
        </Typography>
        {c && (
          <Box sx={{ p: 1.5, borderRadius: 1, border: 1, borderColor: holding ? 'warning.main' : 'divider' }}>
            <Stack direction="row" spacing={1} alignItems="center">
              <Typography variant="h5" component="span" data-testid="address-find-address">
                {c.address_label}
              </Typography>
              <Chip size="small" color={c.likely ? 'warning' : 'default'} label={ADDRESS_KIND_LABEL[c.kind]} />
            </Stack>
            {holding && (
              <Typography variant="caption" color="text.secondary" data-testid="address-find-lit-now">
                Lit now: {c.footprint}
              </Typography>
            )}
            <Typography variant="body2" sx={{ mt: 0.5 }} data-testid="address-find-reason">
              {c.reason}
            </Typography>
          </Box>
        )}
        <Typography variant="caption" color="text.secondary" data-testid="address-find-progress">
          Address {f.index + 1} of {f.count}
          {f.index < f.likely_count ? ` (one of the ${f.likely_count} likeliest)` : ' (the likeliest have all been tried)'}.
        </Typography>
        {blocked && holding && <Alert severity="warning">{blocked}</Alert>}
        {released && (
          <Alert severity="info" data-testid="address-find-released">
            {released}
          </Alert>
        )}
      </Stack>
    );
  };

  const renderReview = (p: AddressChangePlan) => (
    <Stack spacing={1.5} data-testid="address-find-review">
      <Table size="small">
        <TableHead>
          <TableRow>
            <TableCell />
            <TableCell>Address</TableCell>
            <TableCell>Channels</TableCell>
          </TableRow>
        </TableHead>
        <TableBody>
          <TableRow>
            <TableCell>Now</TableCell>
            <TableCell data-testid="address-find-before">{p.before.address_label}</TableCell>
            <TableCell>{p.before.footprint}</TableCell>
          </TableRow>
          <TableRow>
            <TableCell>After</TableCell>
            <TableCell data-testid="address-find-after">{p.after.address_label}</TableCell>
            <TableCell>{p.after.footprint}</TableCell>
          </TableRow>
        </TableBody>
      </Table>
      {p.refused ? (
        <Alert severity="error" data-testid="address-find-refused">
          {p.message}
        </Alert>
      ) : (
        <Alert severity="info" icon={false} data-testid="address-find-collisions">
          No other light is patched on those channels.
          {p.walk_goes_stale ? ' This light’s walk results will no longer count: walk it again after the change.' : ''}
          {walkRunning ? ' The running walk will be stopped first.' : ''}
        </Alert>
      )}
      <Typography variant="caption" color="text.secondary">
        This changes the patch to where the unit already answers. Nothing on the unit needs to change.
      </Typography>
    </Stack>
  );

  return (
    <Dialog open={target !== null} onClose={close} maxWidth="sm" fullWidth>
      {target && (
        <>
          <DialogTitle sx={{ pb: 0.5 }}>Find address: {target.label}</DialogTitle>
          <DialogContent>
            {error && (
              <Alert severity="error" sx={{ mb: 1 }} onClose={() => setError(null)} data-testid="address-find-error">
                {error}
              </Alert>
            )}
            {phase === 'intro' && renderIntro()}
            {phase === 'find' && (find ? renderFind(find) : <CircularProgress size={24} />)}
            {phase === 'review' && plan && renderReview(plan)}
            {phase === 'done' && notice && (
              <Alert severity="success" data-testid="address-find-done">
                {notice}
              </Alert>
            )}
          </DialogContent>
          <DialogActions sx={{ flexWrap: 'wrap', gap: 0.5 }}>
            {phase === 'find' && holding && (
              <>
                <Button startIcon={<BackIcon />} disabled={busy || (find?.index ?? 0) === 0} onClick={() => void step(-1)}>
                  Back
                </Button>
                <Button
                  startIcon={<NextIcon />}
                  disabled={busy || (find ? find.index >= find.count - 1 : true)}
                  onClick={() => void step(1)}
                  data-testid="address-find-next"
                >
                  Next
                </Button>
                <Button color="error" startIcon={<StopIcon />} disabled={busy} onClick={() => void stop()}>
                  Stop
                </Button>
              </>
            )}
            {phase === 'find' && !holding && (
              <Button disabled={busy} onClick={() => setPhase('intro')}>
                Start again
              </Button>
            )}
            {phase === 'done' && applied?.undo && (
              <Button startIcon={<UndoIcon />} disabled={busy} onClick={() => void undo()} data-testid="address-find-undo">
                Undo
              </Button>
            )}
            <Box sx={{ flexGrow: 1 }} />
            {phase === 'intro' && (
              <Button variant="contained" disabled={busy} onClick={() => void start()} data-testid="address-find-start">
                Light the first address
              </Button>
            )}
            {phase === 'find' && holding && (
              <Button
                variant="contained"
                color="success"
                startIcon={<LitIcon />}
                disabled={busy}
                onClick={() => void lit()}
                data-testid="address-find-lit"
              >
                That one lit
              </Button>
            )}
            {phase === 'review' && plan && (
              <Button
                variant="contained"
                color="warning"
                disabled={busy || plan.refused}
                onClick={() => void confirm()}
                data-testid="address-find-apply"
              >
                Change address
              </Button>
            )}
            {phase === 'done' && onRewalk && (
              <Button
                variant="contained"
                startIcon={<RewalkIcon />}
                disabled={busy}
                onClick={() => onRewalk(target.fixtureId)}
                data-testid="address-find-rewalk"
              >
                Re-walk this fixture
              </Button>
            )}
            <Button onClick={close}>{holding ? 'Stop and close' : 'Close'}</Button>
          </DialogActions>
        </>
      )}
    </Dialog>
  );
}
