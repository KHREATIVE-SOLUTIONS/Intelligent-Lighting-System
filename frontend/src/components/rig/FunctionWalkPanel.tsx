import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  LinearProgress,
  Stack,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import {
  ArrowBack as BackIcon,
  CheckCircle as PassIcon,
  ErrorOutline as FailIcon,
  SkipNext as SkipIcon,
  Stop as StopIcon,
} from '@mui/icons-material';
import { functionWalkApi } from '../../services/api';
import {
  failedFunctions,
  progressLabel,
  progressPercent,
  releasedMessage,
  RESULT_LABEL,
  summaryLine,
  type WalkOthers,
  type WalkPayload,
  type WalkResult,
  type WalkState,
} from '../../utils/functionWalk';

/** How often the panel looks at the box while a walk runs. Reading does not keep it alive. */
const POLL_MS = 5000;

export interface FunctionWalkTarget {
  fixtureId: number;
  label: string;
  /** The fixture's group, offered as "walk every light in it". */
  groupName?: string | null;
}

interface FunctionWalkPanelProps {
  rigId: number;
  /** The fixture the walk was opened for; the panel is open while this is set. */
  target: FunctionWalkTarget | null;
  onClose: () => void;
  /** After a walk saved answers, so the caller can refresh readiness or checks. */
  onFinished?: () => void;
}

const errorText = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' && detail ? detail : fallback;
};

const RESULT_COLOR: Record<WalkResult, 'success' | 'error' | 'default'> = {
  pass: 'success',
  fail: 'error',
  skip: 'default',
};

/**
 * The fixture function walk: one step at a time, a clear look held on one
 * fixture until the operator says Pass, Fail or Skip. Stop, closing the
 * panel, leaving the page or losing the connection all give the light back
 * to the show.
 */
export default function FunctionWalkPanel({ rigId, target, onClose, onFinished }: FunctionWalkPanelProps) {
  const [walk, setWalk] = useState<WalkState | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [scope, setScope] = useState<'fixture' | 'group'>('fixture');
  const [others, setOthers] = useState<WalkOthers>('dark');
  const answeredRef = useRef(false);
  const holdingRef = useRef(false);
  holdingRef.current = walk?.holding ?? false;

  const fixtureId = target?.fixtureId ?? null;

  useEffect(() => {
    setWalk(null);
    setError(null);
    setNotice(null);
    setBlocked(null);
    setNote('');
    setScope('fixture');
    answeredRef.current = false;
  }, [fixtureId]);

  const apply = useCallback((payload: WalkPayload) => {
    setWalk(payload.walk);
    setBlocked(payload.output_blocked_reason);
  }, []);

  // Liveness: the box stops the walk when this socket closes.
  const walkId = walk?.holding ? walk.walk_id : null;
  useEffect(() => {
    if (!walkId || typeof WebSocket === 'undefined') return undefined;
    let socket: WebSocket | null = null;
    try {
      socket = new WebSocket(functionWalkApi.socketUrl(rigId, walkId));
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
  }, [rigId, walkId]);

  // Notice when the box let go by itself (idle, another check took over).
  useEffect(() => {
    if (!walkId) return undefined;
    const timer = setInterval(() => {
      functionWalkApi
        .current(rigId)
        .then((payload) => {
          if (!payload.walk || payload.walk.walk_id !== walkId) {
            setWalk((w) => (w ? { ...w, holding: false, status: 'released', released_reason: 'taken' } : w));
          } else {
            apply(payload);
          }
        })
        .catch(() => undefined);
    }, POLL_MS);
    return () => clearInterval(timer);
  }, [apply, rigId, walkId]);

  // A tab that goes away must not leave a fixture taken over.
  useEffect(() => {
    const onPageHide = () => {
      if (holdingRef.current) functionWalkApi.stopOnUnload(rigId);
    };
    window.addEventListener('pagehide', onPageHide);
    return () => {
      window.removeEventListener('pagehide', onPageHide);
      if (holdingRef.current) functionWalkApi.stopOnUnload(rigId);
    };
  }, [rigId]);

  const run = async (action: () => Promise<WalkPayload>, fallback: string) => {
    setBusy(true);
    setError(null);
    try {
      apply(await action());
      return true;
    } catch (err) {
      setError(errorText(err, fallback));
      return false;
    } finally {
      setBusy(false);
    }
  };

  const start = async () => {
    if (!target) return;
    setNotice(null);
    const scoped =
      scope === 'group' && target.groupName ? { group: target.groupName } : { fixtureId: target.fixtureId };
    setBusy(true);
    setError(null);
    try {
      const payload = await functionWalkApi.start(rigId, scoped, others);
      apply(payload);
      const passed = payload.passed_over ?? [];
      if (passed.length) {
        setNotice(`Left out: ${passed.map((p) => `${p.label} (${p.reason})`).join('; ')}`);
      }
    } catch (err) {
      setError(errorText(err, 'Could not start the walk. Check the connection to the box.'));
    } finally {
      setBusy(false);
    }
  };

  const mark = async (result: WalkResult) => {
    if (!walk) return;
    const ok = await run(() => functionWalkApi.mark(rigId, walk.walk_id, result, note.trim()), 'Could not save that answer.');
    if (ok) {
      answeredRef.current = true;
      setNote('');
    }
  };

  const back = () => walk && run(() => functionWalkApi.back(rigId, walk.walk_id), 'Could not go back.');

  const stop = async () => {
    setBusy(true);
    try {
      const payload = await functionWalkApi.stop(rigId);
      setWalk(payload.summary ?? (walk ? { ...walk, holding: false, status: 'released' } : null));
    } catch {
      setWalk((w) => (w ? { ...w, holding: false, status: 'released' } : w));
    } finally {
      setBusy(false);
    }
  };

  const handleClose = () => {
    if (holdingRef.current) void functionWalkApi.stop(rigId).catch(() => undefined);
    if (answeredRef.current) onFinished?.();
    onClose();
  };

  const running = walk?.status === 'running' && walk.holding;
  const ended = walk !== null && !running;
  const released = releasedMessage(walk);

  const renderSetup = () => (
    <Stack spacing={1.5}>
      <Typography variant="body2" color="text.secondary">
        The walk steps through every function this light&apos;s DMX mode has, one at a time, and you say
        whether the light did what it should. A failure usually means the unit is set to a different DMX
        mode than the patch.
      </Typography>
      {target?.groupName && (
        <ToggleButtonGroup
          size="small"
          exclusive
          value={scope}
          onChange={(_, v: 'fixture' | 'group' | null) => v && setScope(v)}
          aria-label="Which lights"
        >
          <ToggleButton value="fixture" sx={{ textTransform: 'none' }}>
            This light only
          </ToggleButton>
          <ToggleButton value="group" sx={{ textTransform: 'none' }}>
            Every light in {target.groupName}
          </ToggleButton>
        </ToggleButtonGroup>
      )}
      <Box>
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.5 }}>
          The other lights
        </Typography>
        <ToggleButtonGroup
          size="small"
          exclusive
          value={others}
          onChange={(_, v: WalkOthers | null) => v && setOthers(v)}
          aria-label="The other lights"
        >
          <ToggleButton value="dark" sx={{ textTransform: 'none' }}>
            Dark (show paused)
          </ToggleButton>
          <ToggleButton value="current" sx={{ textTransform: 'none' }}>
            Leave as they are
          </ToggleButton>
        </ToggleButtonGroup>
      </Box>
    </Stack>
  );

  const renderStep = (w: WalkState) => {
    const step = w.step;
    if (!step || !w.fixture) return null;
    return (
      <Stack spacing={1.5} data-testid="function-walk-step">
        <Box>
          <Typography variant="caption" color="text.secondary" data-testid="function-walk-progress">
            {progressLabel(w)}
            {w.fixture_count > 1 ? ` (${w.fixture.label})` : ''}
          </Typography>
          <LinearProgress variant="determinate" value={progressPercent(w)} sx={{ mt: 0.5 }} />
        </Box>
        <Stack direction="row" alignItems="center" spacing={1}>
          <Typography variant="h6" component="h3">
            {step.title}
          </Typography>
          {step.result && (
            <Chip size="small" color={RESULT_COLOR[step.result]} label={`Was: ${RESULT_LABEL[step.result]}`} />
          )}
        </Stack>
        <Alert severity="info" icon={false} data-testid="function-walk-expect">
          <Typography variant="body2" fontWeight={600}>
            You should see
          </Typography>
          {step.expect}
        </Alert>
        <TextField
          size="small"
          label="Note (optional)"
          value={note}
          onChange={(e) => setNote(e.target.value)}
          inputProps={{ maxLength: 500 }}
        />
        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            color="success"
            startIcon={<PassIcon />}
            disabled={busy}
            onClick={() => void mark('pass')}
            sx={{ flex: 1, minHeight: 44 }}
          >
            Pass
          </Button>
          <Button
            variant="contained"
            color="error"
            startIcon={<FailIcon />}
            disabled={busy}
            onClick={() => void mark('fail')}
            sx={{ flex: 1, minHeight: 44 }}
          >
            Fail
          </Button>
          <Button
            variant="outlined"
            startIcon={<SkipIcon />}
            disabled={busy}
            onClick={() => void mark('skip')}
            sx={{ flex: 1, minHeight: 44 }}
          >
            Skip
          </Button>
        </Stack>
      </Stack>
    );
  };

  const renderSummary = (w: WalkState) => {
    const failed = failedFunctions(w);
    return (
      <Stack spacing={1.5} data-testid="function-walk-summary">
        <Typography variant="subtitle1" fontWeight={700}>
          {w.status === 'complete' ? 'Walk finished' : 'Walk stopped'}
        </Typography>
        <Typography variant="body2" data-testid="function-walk-summary-line">
          {summaryLine(w)}
        </Typography>
        {failed.length > 0 ? (
          <Alert severity="warning" data-testid="function-walk-failed">
            {failed.map((f) => `${f.label}: ${f.titles.join(', ')}`).join('. ')}. Check that the DMX mode set on
            the unit matches the mode in the patch, then walk it again.
          </Alert>
        ) : (
          w.counts.pass > 0 && (
            <Alert severity="success">Every function that was answered passed.</Alert>
          )
        )}
        {w.results.map((f) => (
          <Box key={f.fixture_id}>
            {w.results.length > 1 && (
              <Typography variant="caption" color="text.secondary">
                {f.label}
              </Typography>
            )}
            <Stack direction="row" flexWrap="wrap" useFlexGap spacing={0.5}>
              {f.steps.map((s) => (
                <Chip
                  key={s.key}
                  size="small"
                  variant={s.result ? 'filled' : 'outlined'}
                  color={s.result ? RESULT_COLOR[s.result] : 'default'}
                  label={`${s.title}: ${s.result ? RESULT_LABEL[s.result] : 'not answered'}`}
                  title={s.note ?? undefined}
                />
              ))}
            </Stack>
            {f.left_out.map((l) => (
              <Typography key={l.function + l.reason} variant="caption" color="text.secondary" display="block">
                {l.reason}
              </Typography>
            ))}
          </Box>
        ))}
      </Stack>
    );
  };

  return (
    <Dialog open={target !== null} onClose={handleClose} maxWidth="xs" fullWidth>
      {target && (
        <>
          <DialogTitle sx={{ pb: 0.5 }}>
            Function walk: {walk?.fixture?.label ?? target.label}
            {walk?.fixture && (
              <Typography variant="caption" color="text.secondary" display="block">
                Universe {walk.fixture.universe}, address {walk.fixture.dmx_address}, {walk.fixture.channel_count}{' '}
                channels
              </Typography>
            )}
          </DialogTitle>
          <DialogContent>
            {blocked && (
              <Alert severity="warning" sx={{ mb: 1 }} data-testid="function-walk-blocked">
                {blocked}
              </Alert>
            )}
            {error && (
              <Alert severity="error" sx={{ mb: 1 }} onClose={() => setError(null)}>
                {error}
              </Alert>
            )}
            {notice && (
              <Alert severity="info" sx={{ mb: 1 }} onClose={() => setNotice(null)}>
                {notice}
              </Alert>
            )}
            {released && walk?.status === 'released' && (
              <Alert severity="info" sx={{ mb: 1 }} data-testid="function-walk-released">
                {released}
              </Alert>
            )}
            {!walk && renderSetup()}
            {walk && running && renderStep(walk)}
            {walk && ended && renderSummary(walk)}
          </DialogContent>
          <DialogActions>
            {running && (
              <>
                <Button startIcon={<BackIcon />} disabled={busy || walk?.position === 0} onClick={() => void back()}>
                  Back
                </Button>
                <Button color="error" startIcon={<StopIcon />} disabled={busy} onClick={() => void stop()}>
                  Stop
                </Button>
              </>
            )}
            {walk?.status === 'complete' && (
              <Button startIcon={<BackIcon />} disabled={busy} onClick={() => void back()}>
                Back
              </Button>
            )}
            <Box sx={{ flexGrow: 1 }} />
            {!walk && (
              <Button variant="contained" disabled={busy} onClick={() => void start()}>
                Start walk
              </Button>
            )}
            {ended && (
              <Button variant="outlined" disabled={busy} onClick={() => void start()}>
                Walk again
              </Button>
            )}
            <Button onClick={handleClose}>{running ? 'Stop and close' : 'Close'}</Button>
          </DialogActions>
        </>
      )}
    </Dialog>
  );
}
