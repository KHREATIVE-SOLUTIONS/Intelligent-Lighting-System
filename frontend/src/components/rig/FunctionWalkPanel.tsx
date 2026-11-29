import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  LinearProgress,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import {
  ArrowBack as BackIcon,
  CheckCircle as PassIcon,
  Download as DownloadIcon,
  ErrorOutline as FailIcon,
  ManageSearch as FindIcon,
  PowerOff as NoResponseIcon,
  Replay as RetryIcon,
  SettingsSuggest as ModeIcon,
  SkipNext as SkipIcon,
  Stop as StopIcon,
} from '@mui/icons-material';
import { functionWalkApi } from '../../services/api';
import ModeCheckDialog, { type ModeCheckTarget } from './ModeCheckDialog';
import AddressFindDialog, { type AddressChange, type AddressFindTarget } from './AddressFindDialog';
import {
  failedFixtures,
  failedFunctions,
  isStepWalk,
  noResponseFixtures,
  progressLabel,
  progressPercent,
  releasedMessage,
  RESULT_LABEL,
  summaryLine,
  summaryRows,
  type WalkOrder,
  type WalkOthers,
  type WalkPayload,
  type WalkResult,
  type WalkStartOptions,
  type WalkState,
  type WalkTarget,
} from '../../utils/functionWalk';

/** How often the panel looks at the box while a walk runs. Reading does not keep it alive. */
const POLL_MS = 5000;

export interface FunctionWalkTarget {
  /** The fixture the walk was opened for. Absent for a group or whole-rig walk. */
  fixtureId?: number;
  label: string;
  /** The fixture's group (offered as "walk every light in it"), or the group to walk. */
  groupName?: string | null;
  /** Open on a group or the whole rig rather than one light. */
  scope?: 'group' | 'rig';
  /** For a group walk opened without a group: the groups to choose from. */
  groups?: string[];
}

interface FunctionWalkPanelProps {
  rigId: number;
  /** What the walk was opened for; the panel is open while this is set. */
  target: FunctionWalkTarget | null;
  onClose: () => void;
  /** After a walk saved answers, so the caller can refresh readiness or checks. */
  onFinished?: () => void;
}

type Scope = 'fixture' | 'group' | 'rig';

const errorText = (err: unknown, fallback: string): string => {
  const detail = (err as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  if (typeof detail === 'string' && detail) return detail;
  const message = (detail as { message?: unknown } | undefined)?.message;
  return typeof message === 'string' && message ? message : fallback;
};

/** A light whose DMX mode was changed from this panel: its earlier walk no longer counts. */
interface ModeChange {
  label: string;
  modeName: string;
  /** Spent by Undo, or null once undone elsewhere. */
  token: string | null;
}

const RESULT_COLOR: Record<WalkResult, 'success' | 'error' | 'warning' | 'default'> = {
  pass: 'success',
  fail: 'error',
  skip: 'default',
  no_response: 'warning',
};

const targetKey = (t: FunctionWalkTarget | null) =>
  t ? `${t.scope ?? 'fixture'}:${t.fixtureId ?? ''}:${t.groupName ?? ''}` : '';

/**
 * The fixture function walk. One light: one step at a time, a clear look held
 * until the operator says Pass, Fail or Skip. A group or the whole rig, step by
 * step: each step on every light that has it at once, and the operator ticks the
 * ones that did not do it. Stop, closing the panel, leaving the page or losing
 * the connection all give the lights back to the show.
 */
export default function FunctionWalkPanel({ rigId, target, onClose, onFinished }: FunctionWalkPanelProps) {
  const [walk, setWalk] = useState<WalkState | null>(null);
  const [blocked, setBlocked] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [scope, setScope] = useState<Scope>('fixture');
  const [group, setGroup] = useState<string | null>(null);
  const [order, setOrder] = useState<WalkOrder>('fixture');
  const [others, setOthers] = useState<WalkOthers>('dark');
  const [failedIds, setFailedIds] = useState<Set<number>>(new Set());
  // Step by step: the lights marked as not responding at all in this step.
  const [silentIds, setSilentIds] = useState<Set<number>>(new Set());
  // Check DMX mode: the light being checked, and the lights whose mode was changed
  // (their walk no longer counts, so Retry failed leaves them to a full re-walk).
  const [modeTarget, setModeTarget] = useState<ModeCheckTarget | null>(null);
  const [changes, setChanges] = useState<Record<number, ModeChange>>({});
  // Find address: the light being looked for, and the lights whose address was changed.
  const [addressTarget, setAddressTarget] = useState<AddressFindTarget | null>(null);
  const [moved, setMoved] = useState<Record<number, AddressChange>>({});
  const answeredRef = useRef(false);
  const holdingRef = useRef(false);
  holdingRef.current = walk?.holding ?? false;

  const key = targetKey(target);

  useEffect(() => {
    setWalk(null);
    setError(null);
    setNotice(null);
    setBlocked(null);
    setNote('');
    setScope(target?.scope ?? 'fixture');
    setGroup(target?.groupName ?? target?.groups?.[0] ?? null);
    // A group or the rig opened as such is walked step by step; a light's own
    // walk keeps one light at a time unless the operator chooses otherwise.
    setOrder(target?.scope ? 'step' : 'fixture');
    setModeTarget(null);
    setChanges({});
    answeredRef.current = false;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);

  // A new step: nothing ticked.
  const stageMark = `${walk?.walk_id ?? ''}:${walk?.stage?.index ?? -1}:${walk?.status ?? ''}`;
  useEffect(() => {
    setFailedIds(new Set());
    setSilentIds(new Set());
  }, [stageMark]);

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

  const start = async (retry = false, only?: number) => {
    if (!target) return;
    setNotice(null);
    let which: WalkTarget;
    if (only != null) which = { fixtureId: only };
    else if (retry && walk)
      which = { fixtureIds: walk.results.map((f) => f.fixture_id).filter((id) => !(id in changes)) };
    else if (scope === 'rig') which = { wholeRig: true };
    else if (scope === 'group' && group) which = { group };
    else if (target.fixtureId != null) which = { fixtureId: target.fixtureId };
    else return;
    const walkOrder: WalkOrder =
      only != null ? 'fixture' : retry && walk ? (walk.order ?? 'fixture') : scope === 'fixture' ? 'fixture' : order;
    const options: WalkStartOptions = {
      ...(walkOrder === 'step' ? { order: 'step' as const } : {}),
      ...(retry ? { retryFailed: true } : {}),
    };
    setBusy(true);
    setError(null);
    try {
      const payload = Object.keys(options).length
        ? await functionWalkApi.start(rigId, which, others, options)
        : await functionWalkApi.start(rigId, which, others);
      apply(payload);
      // Walked again on the new mode: its answers count from here, and so do its failures.
      const walked = new Set((payload.walk?.results ?? []).map((f) => f.fixture_id));
      setChanges((c) => Object.fromEntries(Object.entries(c).filter(([id]) => !walked.has(Number(id)))));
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

  const answered = () => {
    answeredRef.current = true;
    setNote('');
  };

  const mark = async (result: WalkResult) => {
    if (!walk) return;
    const ok = await run(() => functionWalkApi.mark(rigId, walk.walk_id, result, note.trim()), 'Could not save that answer.');
    if (ok) answered();
  };

  /**
   * Step by step: Pass for every light lit, Fail for the ticked ones, No response for the ones marked so
   * (the note goes with the lights named).
   */
  const markStage = async (result: WalkResult) => {
    if (!walk) return;
    const text = note.trim();
    const named = [
      ...[...failedIds].filter((id) => !silentIds.has(id)).map((id) => ({ fixture_id: id, result: 'fail' as const })),
      ...[...silentIds].map((id) => ({ fixture_id: id, result: 'no_response' as const })),
    ].map((a) => ({ ...a, note: text || null }));
    const ok =
      result === 'pass' && named.length
        ? await run(() => functionWalkApi.mark(rigId, walk.walk_id, 'pass', '', named), 'Could not save that answer.')
        : await run(() => functionWalkApi.mark(rigId, walk.walk_id, result, text), 'Could not save that answer.');
    if (ok) answered();
  };

  const toggleIn = (set: typeof setFailedIds, id: number) =>
    set((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleFailed = (id: number) => toggleIn(setFailedIds, id);
  const toggleSilent = (id: number) => toggleIn(setSilentIds, id);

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

  const downloadCsv = async () => {
    setError(null);
    try {
      await functionWalkApi.downloadSummaryCsv(rigId);
    } catch (err) {
      setError(errorText(err, 'Could not download the results.'));
    }
  };

  const handleClose = () => {
    if (holdingRef.current) void functionWalkApi.stop(rigId).catch(() => undefined);
    if (answeredRef.current) onFinished?.();
    onClose();
  };

  /** The mode was changed (or put back): the readiness view needs refreshing when the panel closes. */
  const modeChanged = (id: number, change: { label: string; modeName: string; token: string | null } | null) => {
    answeredRef.current = true;
    setChanges((c) => {
      const next = { ...c };
      if (change) next[id] = change;
      else delete next[id];
      return next;
    });
  };

  /** Undo from the panel's own row, so closing the dialog does not lose it. */
  const undoChange = async (id: number) => {
    const token = changes[id]?.token;
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const result = await functionWalkApi.undoModeChange(rigId, token);
      modeChanged(id, null);
      setNotice(result.message);
    } catch (err) {
      setError(errorText(err, 'Could not undo the mode change.'));
    } finally {
      setBusy(false);
    }
  };

  /** The address was changed (or put back) from Find address. */
  const addressChanged = (id: number, change: AddressChange | null) => {
    answeredRef.current = true;
    setMoved((c) => {
      const next = { ...c };
      if (change) next[id] = change;
      else delete next[id];
      return next;
    });
  };

  const undoMove = async (id: number) => {
    const token = moved[id]?.token;
    if (!token) return;
    setBusy(true);
    setError(null);
    try {
      const result = await functionWalkApi.undoAddressChange(rigId, token);
      addressChanged(id, null);
      setNotice(result.message);
    } catch (err) {
      setError(errorText(err, 'Could not undo the address change.'));
    } finally {
      setBusy(false);
    }
  };

  /** After a mode or address change: walk that light again, in full (its earlier answers no longer count). */
  const rewalk = (id: number) => {
    setModeTarget(null);
    setAddressTarget(null);
    void start(false, id);
  };

  const running = walk?.status === 'running' && walk.holding;
  const ended = walk !== null && !running;
  const released = releasedMessage(walk);
  const groups = target?.groups ?? (target?.groupName ? [target.groupName] : []);
  const many = (walk?.fixture_count ?? 0) > 1 || (walk === null && scope !== 'fixture');
  // A light whose mode was changed is left to Re-walk: its failure no longer counts, so a retry has nothing to retry.
  const anyFailed = walk
    ? walk.results.some(
        (f) =>
          !(f.fixture_id in changes) &&
          !(f.fixture_id in moved) &&
          !f.no_response &&
          f.steps.some((s) => s.result === 'fail')
      )
    : false;

  /** Each light whose mode was changed here: Undo, and Re-walk this fixture. */
  const renderChanges = () => {
    const ids = Object.keys(changes).map(Number);
    const movedIds = Object.keys(moved).map(Number);
    if (!ids.length && !movedIds.length) return null;
    return (
      <Stack spacing={1} data-testid="function-walk-mode-changes">
        {movedIds.map((id) => (
          <Alert
            key={`moved-${id}`}
            severity="info"
            data-testid={`function-walk-address-changed-${id}`}
            action={
              <Stack direction="row" spacing={0.5}>
                {moved[id].token && (
                  <Button size="small" disabled={busy} onClick={() => void undoMove(id)}>
                    Undo
                  </Button>
                )}
                <Button size="small" disabled={busy} onClick={() => rewalk(id)}>
                  Re-walk this fixture
                </Button>
              </Stack>
            }
          >
            {moved[id].label} is now patched at {moved[id].addressLabel}. Its earlier walk no longer counts: walk it
            again.
          </Alert>
        ))}
        {ids.map((id) => (
          <Alert
            key={id}
            severity="info"
            data-testid={`function-walk-mode-changed-${id}`}
            action={
              <Stack direction="row" spacing={0.5}>
                {changes[id].token && (
                  <Button size="small" disabled={busy} onClick={() => void undoChange(id)}>
                    Undo
                  </Button>
                )}
                <Button size="small" disabled={busy} onClick={() => rewalk(id)}>
                  Re-walk this fixture
                </Button>
              </Stack>
            }
          >
            {changes[id].label} is now patched in {changes[id].modeName}. Its earlier walk no longer counts: walk it
            again.
          </Alert>
        ))}
      </Stack>
    );
  };

  /**
   * A light that did not respond: Find address first (most often it sits at another address), then
   * Check DMX mode, and once the walk has ended Re-walk this fixture (its first answer replaces the record).
   */
  const renderNoResponseActions = (f: { fixture_id: number; label: string }, named: boolean, ended: boolean) => (
    <Stack
      key={`silent-${f.fixture_id}`}
      direction="row"
      spacing={1}
      flexWrap="wrap"
      useFlexGap
      data-testid={`function-walk-no-response-actions-${f.fixture_id}`}
    >
      <Button
        size="small"
        variant="contained"
        color="warning"
        startIcon={<FindIcon />}
        disabled={busy}
        onClick={() => setAddressTarget({ fixtureId: f.fixture_id, label: f.label })}
        data-testid={`function-walk-address-find-${f.fixture_id}`}
      >
        {named ? `Find address: ${f.label}` : 'Find address'}
      </Button>
      <Button
        size="small"
        variant="outlined"
        color="warning"
        startIcon={<ModeIcon />}
        disabled={busy}
        onClick={() => setModeTarget({ fixtureId: f.fixture_id, label: f.label })}
        data-testid={`function-walk-mode-check-${f.fixture_id}`}
      >
        Check DMX mode
      </Button>
      {ended && (
        <Button
          size="small"
          startIcon={<RetryIcon />}
          disabled={busy}
          onClick={() => rewalk(f.fixture_id)}
          data-testid={`function-walk-rewalk-${f.fixture_id}`}
        >
          Re-walk this fixture
        </Button>
      )}
    </Stack>
  );

  /**
   * Check DMX mode and Find address, for each light with a failed step so far; Find address first for a
   * light that did not respond (in the summary table those sit in its row). Never changes anything by itself.
   */
  const renderModeChecks = (w: WalkState, inTable = false) => {
    const failed = failedFixtures(w);
    const silent = inTable ? [] : noResponseFixtures(w);
    if (!failed.length && !silent.length) return null;
    const isEnded = !(w.status === 'running' && w.holding);
    return (
      <Stack spacing={1}>
        {silent.map((f) => renderNoResponseActions(f, silent.length > 1 || w.fixture_count > 1, isEnded))}
        {failed.length > 0 && renderFailedChecks(w, failed)}
      </Stack>
    );
  };

  const renderFailedChecks = (w: WalkState, failed: ReturnType<typeof failedFixtures>) => {
    return (
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap data-testid="function-walk-mode-checks">
        {failed.map((f) => (
          <Button
            key={f.fixture_id}
            size="small"
            variant="outlined"
            color="warning"
            startIcon={<ModeIcon />}
            disabled={busy}
            onClick={() => setModeTarget({ fixtureId: f.fixture_id, label: f.label })}
            data-testid={`function-walk-mode-check-${f.fixture_id}`}
          >
            {failed.length > 1 || w.fixture_count > 1 ? `Check DMX mode: ${f.label}` : 'Check DMX mode'}
          </Button>
        ))}
        {failed.map((f) => (
          <Button
            key={`find-${f.fixture_id}`}
            size="small"
            variant="outlined"
            color="warning"
            startIcon={<FindIcon />}
            disabled={busy}
            onClick={() => setAddressTarget({ fixtureId: f.fixture_id, label: f.label })}
            data-testid={`function-walk-address-find-${f.fixture_id}`}
          >
            {failed.length > 1 || w.fixture_count > 1 ? `Find address: ${f.label}` : 'Find address'}
          </Button>
        ))}
      </Stack>
    );
  };

  const renderSetup = () => (
    <Stack spacing={1.5}>
      <Typography variant="body2" color="text.secondary">
        {scope === 'fixture'
          ? 'The walk steps through every function this light’s DMX mode has, one at a time, and you say whether the light did what it should.'
          : 'The walk steps through every function the lights’ DMX modes have, and you say which lights did not do what they should.'}{' '}
        A failure usually means the unit is set to a different DMX mode than the patch.
      </Typography>
      {target?.fixtureId != null && target.groupName && (
        <ToggleButtonGroup
          size="small"
          exclusive
          value={scope}
          onChange={(_, v: Scope | null) => v && setScope(v)}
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
      {target?.fixtureId == null && scope === 'group' && groups.length === 0 && (
        <Alert severity="info" data-testid="function-walk-no-groups">
          This rig has no groups yet. Give the lights a group in the Rig Builder, or walk the whole rig.
        </Alert>
      )}
      {target?.fixtureId == null && scope === 'group' && groups.length > 1 && (
        <Box>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.5 }}>
            Group
          </Typography>
          <ToggleButtonGroup
            size="small"
            exclusive
            value={group}
            onChange={(_, v: string | null) => v && setGroup(v)}
            aria-label="Group"
            sx={{ flexWrap: 'wrap' }}
          >
            {groups.map((g) => (
              <ToggleButton key={g} value={g} sx={{ textTransform: 'none' }}>
                {g}
              </ToggleButton>
            ))}
          </ToggleButtonGroup>
        </Box>
      )}
      {scope !== 'fixture' && (
        <Box>
          <Typography variant="caption" color="text.secondary" display="block" sx={{ mb: 0.5 }}>
            How to walk them
          </Typography>
          <ToggleButtonGroup
            size="small"
            exclusive
            value={order}
            onChange={(_, v: WalkOrder | null) => v && setOrder(v)}
            aria-label="How to walk them"
          >
            <ToggleButton value="step" sx={{ textTransform: 'none' }}>
              All together, step by step
            </ToggleButton>
            <ToggleButton value="fixture" sx={{ textTransform: 'none' }}>
              One light at a time
            </ToggleButton>
          </ToggleButtonGroup>
        </Box>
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

  const renderProgress = (w: WalkState, suffix = '') => (
    <Box>
      <Typography variant="caption" color="text.secondary" data-testid="function-walk-progress">
        {progressLabel(w)}
        {suffix}
      </Typography>
      <LinearProgress variant="determinate" value={progressPercent(w)} sx={{ mt: 0.5 }} />
    </Box>
  );

  const renderNote = (label = 'Note (optional)') => (
    <TextField
      size="small"
      label={label}
      value={note}
      onChange={(e) => setNote(e.target.value)}
      inputProps={{ maxLength: 500 }}
    />
  );

  const renderStep = (w: WalkState) => {
    const step = w.step;
    if (!step || !w.fixture) return null;
    return (
      <Stack spacing={1.5} data-testid="function-walk-step">
        {renderProgress(w, w.fixture_count > 1 ? ` (${w.fixture.label})` : '')}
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
        {renderNote()}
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
            variant="contained"
            color="warning"
            startIcon={<NoResponseIcon />}
            disabled={busy}
            onClick={() => void mark('no_response')}
            sx={{ flex: 1, minHeight: 44 }}
            title="The light does not respond at all: its other steps are skipped and the walk moves on"
            data-testid="function-walk-no-response"
          >
            No response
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
        {renderModeChecks(w)}
      </Stack>
    );
  };

  /** Step by step: one step lit on several lights; tick the ones that did not do it. */
  const renderStage = (w: WalkState) => {
    const stage = w.stage;
    if (!stage) return null;
    const silent = silentIds.size;
    const ticked = [...failedIds].filter((id) => !silentIds.has(id)).length;
    const named = ticked + silent;
    const saveLabel = named
      ? `Save: ${[ticked ? `${ticked} failed` : '', silent ? `${silent} no response` : ''].filter(Boolean).join(', ')}, the rest passed`
      : 'Pass all';
    return (
      <Stack spacing={1.5} data-testid="function-walk-stage">
        {renderProgress(w)}
        <Typography variant="h6" component="h3">
          {stage.title}
        </Typography>
        <Alert severity="info" icon={false} data-testid="function-walk-expect">
          <Typography variant="body2" fontWeight={600}>
            Every light below should
          </Typography>
          {stage.expect}
        </Alert>
        <Box>
          <Typography variant="caption" color="text.secondary" display="block">
            Tick each light that did not do it. A light that does not respond at all: No response (the rest of its
            steps are skipped).
          </Typography>
          <Stack data-testid="function-walk-stage-fixtures" sx={{ maxHeight: 260, overflowY: 'auto' }}>
            {stage.fixtures.map((f) => (
              <Stack key={f.fixture_id} direction="row" alignItems="center" spacing={1}>
                <FormControlLabel
                  sx={{ minHeight: 36, flex: 1 }}
                  control={
                    <Checkbox
                      size="small"
                      checked={failedIds.has(f.fixture_id) && !silentIds.has(f.fixture_id)}
                      disabled={silentIds.has(f.fixture_id)}
                      onChange={() => toggleFailed(f.fixture_id)}
                      data-testid={`function-walk-fail-${f.fixture_id}`}
                    />
                  }
                  label={
                    <span>
                      {f.label}{' '}
                      <Typography component="span" variant="caption" color="text.secondary">
                        U{f.universe} @ {f.dmx_address}
                        {f.result ? `, was ${RESULT_LABEL[f.result]}` : ''}
                      </Typography>
                    </span>
                  }
                />
                <Button
                  size="small"
                  color="warning"
                  variant={silentIds.has(f.fixture_id) ? 'contained' : 'outlined'}
                  aria-pressed={silentIds.has(f.fixture_id)}
                  onClick={() => toggleSilent(f.fixture_id)}
                  data-testid={`function-walk-no-response-${f.fixture_id}`}
                  sx={{ textTransform: 'none', flexShrink: 0 }}
                >
                  No response
                </Button>
              </Stack>
            ))}
          </Stack>
        </Box>
        {renderNote(named ? 'Note for the ticked lights (optional)' : 'Note (optional)')}
        <Stack direction="row" spacing={1}>
          <Button
            variant="contained"
            color={named ? 'warning' : 'success'}
            startIcon={named ? <FailIcon /> : <PassIcon />}
            disabled={busy}
            onClick={() => void markStage('pass')}
            sx={{ flex: 2, minHeight: 44 }}
            data-testid="function-walk-save-stage"
          >
            {saveLabel}
          </Button>
          <Button
            variant="outlined"
            startIcon={<SkipIcon />}
            disabled={busy}
            onClick={() => void markStage('skip')}
            sx={{ flex: 1, minHeight: 44 }}
          >
            Skip step
          </Button>
        </Stack>
        {renderModeChecks(w)}
      </Stack>
    );
  };

  const renderTable = (w: WalkState) => (
    <Table size="small" data-testid="function-walk-summary-table">
      <TableHead>
        <TableRow>
          <TableCell>Light</TableCell>
          <TableCell>Address</TableCell>
          <TableCell align="right">Pass</TableCell>
          <TableCell align="right">Fail</TableCell>
          <TableCell align="right">Skip</TableCell>
          <TableCell>What failed</TableCell>
        </TableRow>
      </TableHead>
      <TableBody>
        {summaryRows(w).map((r) => (
          <TableRow key={r.fixture_id} data-testid={`function-walk-row-${r.fixture_id}`}>
            <TableCell>{r.label}</TableCell>
            <TableCell>{r.address}</TableCell>
            <TableCell align="right">{r.pass}</TableCell>
            <TableCell align="right" sx={{ color: r.fail ? 'error.main' : undefined, fontWeight: r.fail ? 700 : undefined }}>
              {r.fail}
            </TableCell>
            <TableCell align="right">{r.skip}</TableCell>
            <TableCell>
              {r.noResponse ? (
                <Stack spacing={0.5} alignItems="flex-start">
                  <Chip size="small" color="warning" label={r.noResponse} data-testid={`function-walk-row-no-response-${r.fixture_id}`} />
                  {renderNoResponseActions(r, false, true)}
                </Stack>
              ) : (
                <>
                  {r.failed.join('; ')}
                  {r.unanswered ? `${r.failed.length ? '; ' : ''}${r.unanswered} not answered` : ''}
                </>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );

  const renderSummary = (w: WalkState) => {
    const failed = failedFunctions(w);
    const silent = noResponseFixtures(w);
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
          w.counts.pass > 0 &&
          silent.length === 0 && <Alert severity="success">Every function that was answered passed.</Alert>
        )}
        {silent.length > 0 && (
          <Alert severity="warning" data-testid="function-walk-no-response-alert">
            No response: {silent.map((f) => (f.note ? `${f.label} (${f.note})` : f.label)).join(', ')}. The light did
            not respond at all: find its address first, check its DMX cable and power, then its DMX mode, then walk it
            again.
          </Alert>
        )}
        {w.results.length > 1
          ? renderTable(w)
          : w.results.map((f) => (
              <Box key={f.fixture_id}>
                <Stack direction="row" flexWrap="wrap" useFlexGap spacing={0.5}>
                  {f.steps.map((s) => (
                    <Chip
                      key={s.key}
                      size="small"
                      variant={s.result ? 'filled' : 'outlined'}
                      color={s.result ? RESULT_COLOR[s.result] : 'default'}
                      label={`${s.title}: ${
                        s.result ? RESULT_LABEL[s.result] : f.no_response ? 'not asked (no response)' : 'not answered'
                      }`}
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
        {w.results.length > 1 &&
          w.results.flatMap((f) =>
            f.left_out.map((l) => (
              <Typography key={`${f.fixture_id}-${l.function}`} variant="caption" color="text.secondary" display="block">
                {f.label}: {l.reason}
              </Typography>
            ))
          )}
        {renderModeChecks(w, w.results.length > 1)}
        {renderChanges()}
        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
          {anyFailed && (
            <Button
              variant="contained"
              color="warning"
              startIcon={<RetryIcon />}
              disabled={busy}
              onClick={() => void start(true)}
              data-testid="function-walk-retry"
            >
              Retry failed
            </Button>
          )}
          <Button variant="outlined" startIcon={<DownloadIcon />} onClick={() => void downloadCsv()}>
            Download CSV
          </Button>
        </Stack>
      </Stack>
    );
  };

  const title = walk?.fixture?.label ?? (walk && walk.fixture_count > 1 ? target?.label : null) ?? target?.label;

  return (
    <Dialog open={target !== null} onClose={handleClose} maxWidth={many ? 'sm' : 'xs'} fullWidth>
      {target && (
        <>
          <DialogTitle sx={{ pb: 0.5 }}>
            Function walk: {title}
            {walk?.fixture && (
              <Typography variant="caption" color="text.secondary" display="block">
                Universe {walk.fixture.universe}, address {walk.fixture.dmx_address}, {walk.fixture.channel_count}{' '}
                channels
              </Typography>
            )}
            {walk?.retry && (
              <Typography variant="caption" color="text.secondary" display="block">
                Walking again only what failed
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
            {walk && running && (isStepWalk(walk) ? renderStage(walk) : renderStep(walk))}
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
              <Button
                variant="contained"
                disabled={busy || (scope === 'group' && !group)}
                onClick={() => void start()}
              >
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
          <ModeCheckDialog
            rigId={rigId}
            target={modeTarget}
            walkRunning={walk !== null && walk.status !== 'released'}
            onStopWalk={stop}
            onClose={() => setModeTarget(null)}
            onChanged={modeChanged}
            onRewalk={rewalk}
          />
          <AddressFindDialog
            rigId={rigId}
            target={addressTarget}
            walkRunning={walk !== null && walk.status !== 'released'}
            onStopWalk={stop}
            onClose={() => setAddressTarget(null)}
            onChanged={addressChanged}
            onRewalk={rewalk}
          />
        </>
      )}
    </Dialog>
  );
}
