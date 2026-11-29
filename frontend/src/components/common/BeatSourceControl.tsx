import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  ButtonGroup,
  Chip,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  Stack,
  Typography,
} from '@mui/material';
import { beatSourceApi, type BeatSourceMode, type BeatSourceStatus } from '../../services/api';

const MODE_LABELS: Record<BeatSourceMode, string> = {
  audio: 'Audio',
  prodjlink: 'Pro DJ Link',
  midiclock: 'MIDI clock',
  tap: 'Tap',
  auto: 'Auto',
};

// The T key taps unless the operator is typing somewhere.
export function isTypingTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  const tag = target.tagName;
  if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
  if (target.isContentEditable) return true;
  // An open MUI menu uses the letter keys to jump between options. A closed
  // select keeps focus after a choice (Tap, say), and T must work there.
  return !!target.closest('[role="listbox"], [role="menu"]');
}

// The port picker's value for "no MIDI input chosen".
const NO_PORT = '';

// Fast enough for the beat-in-bar dots to read as a count at club tempos.
const POLL_LINK_MS = 500;
const POLL_IDLE_MS = 5000;

function BarDots({ beat }: { beat: number | null }) {
  return (
    <Box
      component="span"
      role="img"
      aria-label={beat ? `Beat ${beat} of 4` : 'No beat'}
      sx={{ display: 'inline-flex', gap: 0.5, alignItems: 'center' }}
    >
      {[1, 2, 3, 4].map((n) => (
        <Box
          key={n}
          component="span"
          data-testid={`bar-dot-${n}`}
          data-on={beat === n ? 'true' : 'false'}
          sx={{
            width: 10,
            height: 10,
            borderRadius: '50%',
            bgcolor: beat === n ? (n === 1 ? 'error.main' : 'success.main') : 'action.disabledBackground',
          }}
        />
      ))}
    </Box>
  );
}

export function describeLink(status: BeatSourceStatus | null): string {
  if (!status || status.beat_source === 'audio') return 'Beats from the audio input';
  if (status.error) return 'Not listening';
  const link = status.link;
  if (!link || link.devices.length === 0) {
    if (status.beat_source !== 'auto') return 'Listening: no players heard yet';
    return status.midi_clock?.active
      ? 'No players heard: following MIDI clock'
      : 'No players heard: beats from the audio input';
  }
  const seen = `${link.devices.length} device${link.devices.length === 1 ? '' : 's'} seen`;
  const master = link.master != null ? `master ${link.master}` : 'master unknown';
  return `${seen}, ${master}`;
}

export function describeMidi(status: BeatSourceStatus | null): string {
  const midi = status?.midi_clock;
  if (!midi) return 'MIDI clock is not supported by this backend';
  if (!midi.available) return midi.error || 'MIDI is not installed on this computer';
  const port = status?.midi_clock_port ?? midi.port;
  if (!port) return 'Pick the MIDI input the mixer or DJ software sends clock on';
  if (midi.error) return midi.error;
  if (!midi.connected) return `Opening ${port}`;
  if (!midi.ticking) return `Listening on ${port}: no clock yet`;
  return `MIDI clock ${midi.running ? 'running' : 'stopped'} on ${port}`;
}

export default function BeatSourceControl() {
  const [status, setStatus] = useState<BeatSourceStatus | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');

  // Bumped by every change, so a poll sent before it cannot land after it
  // and put the old choice back on screen.
  const generation = useRef(0);

  const refresh = useCallback(async () => {
    const asked = generation.current;
    try {
      const next = await beatSourceApi.get();
      if (asked === generation.current) setStatus(next);
    } catch {
      // The status line just goes stale; the picker still works.
    }
  }, []);

  const mode = status?.beat_source ?? 'audio';

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, mode === 'audio' ? POLL_IDLE_MS : POLL_LINK_MS);
    return () => clearInterval(interval);
  }, [refresh, mode]);

  const send = async (call: () => Promise<BeatSourceStatus>, failed: string) => {
    setSaving(true);
    setError('');
    generation.current += 1;
    try {
      setStatus(await call());
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : failed);
    } finally {
      setSaving(false);
    }
  };

  // Nudge, resync, half/double and clear: pressed in quick runs, so they do
  // not lock the controls while a request is out.
  const quick = async (call: () => Promise<BeatSourceStatus>, failed: string) => {
    generation.current += 1;
    try {
      setStatus(await call());
      setError('');
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : failed);
    }
  };

  // Taps go one at a time, in order. Each is stamped when it happened, so
  // waiting in this queue (or on the network) does not move it.
  const tapQueue = useRef<Promise<void>>(Promise.resolve());
  const tap = useCallback((stampMs: number) => {
    generation.current += 1;
    tapQueue.current = tapQueue.current.then(async () => {
      try {
        const next = await beatSourceApi.tap(stampMs);
        generation.current += 1;
        setStatus(next);
        setError('');
      } catch (e: any) {
        const detail = e?.response?.data?.detail;
        setError(typeof detail === 'string' ? detail : 'Could not send the tap.');
      }
    });
  }, []);

  useEffect(() => {
    if (mode !== 'tap') return undefined;
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== 't' && e.key !== 'T') return;
      if (e.repeat || e.ctrlKey || e.metaKey || e.altKey) return;
      if (isTypingTarget(e.target)) return;
      const stamp = performance.now();
      e.preventDefault();
      tap(stamp);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [mode, tap]);

  const choose = (next: BeatSourceMode) =>
    send(() => beatSourceApi.set(next), 'Could not change the beat source.');

  const choosePort = (port: string) =>
    send(() => beatSourceApi.set(mode, undefined, port), 'Could not change the MIDI input.');

  const link = status?.link;
  const midi = status?.midi_clock ?? null;
  const usesLink = mode === 'prodjlink' || mode === 'auto';
  const usesMidi = mode === 'midiclock' || mode === 'auto';
  // Auto takes the booth first, so the clock is live only without it.
  const linkLive = usesLink && !!link?.active;
  const midiLive = usesMidi && !linkLive && !!midi?.active;
  const live = linkLive || midiLive;
  const midiPort = status?.midi_clock_port ?? midi?.port ?? NO_PORT;
  const midiPorts = midi?.ports ?? [];
  // A saved port that is unplugged still shows, so the choice is visible.
  const portOptions = midiPort && !midiPorts.includes(midiPort) ? [midiPort, ...midiPorts] : midiPorts;
  // The clock's tempo is shown even while it is stopped (ticks keep coming).
  const midiShown = usesMidi && !linkLive && (mode === 'midiclock' || !!midiPort);
  const tapState = status?.tap ?? null;
  const isTap = mode === 'tap';
  const tapLive = isTap && !!tapState?.running;
  const bpm = isTap ? tapState?.bpm : linkLive ? link?.bpm : midiShown ? midi?.bpm : null;
  const nudgeMs = status?.nudge_ms ?? 0;

  let label: string;
  if (isTap) label = tapLive ? 'Following tap tempo' : 'Tap the beat: audio until then';
  else if (linkLive) label = 'Following Pro DJ Link';
  else if (midiLive) label = 'Following MIDI clock';
  else if (mode === 'auto') label = 'Following audio';
  else if (mode === 'prodjlink') label = 'Waiting for players';
  else if (midi?.ticking && midi.transport === 'stopped') label = 'MIDI clock stopped';
  else label = 'Waiting for MIDI clock';

  return (
    <Stack spacing={1}>
      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        <FormControl sx={{ minWidth: 180 }} disabled={saving}>
          <InputLabel id="beat-source-label">Beat source</InputLabel>
          <Select
            labelId="beat-source-label"
            value={mode}
            label="Beat source"
            onChange={(e) => choose(e.target.value as BeatSourceMode)}
          >
            {(Object.keys(MODE_LABELS) as BeatSourceMode[]).map((m) => (
              <MenuItem key={m} value={m}>
                {MODE_LABELS[m]}
              </MenuItem>
            ))}
          </Select>
        </FormControl>

        {usesMidi && midi?.available && (
          <FormControl size="small" sx={{ minWidth: 200 }} disabled={saving}>
            <InputLabel id="midi-port-label">MIDI clock input</InputLabel>
            <Select
              labelId="midi-port-label"
              value={midiPort}
              label="MIDI clock input"
              onChange={(e) => choosePort(String(e.target.value))}
            >
              <MenuItem value={NO_PORT}>
                <em>None</em>
              </MenuItem>
              {portOptions.map((p) => (
                <MenuItem key={p} value={p}>
                  {midiPorts.includes(p) ? p : `${p} (not connected)`}
                </MenuItem>
              ))}
            </Select>
          </FormControl>
        )}

        {mode !== 'audio' && (
          <>
            <Chip
              size="small"
              variant="outlined"
              color={live || tapLive ? 'success' : 'default'}
              label={label}
            />
            {bpm != null && <Chip size="small" label={`${bpm.toFixed(1)} BPM`} />}
            {(live || tapLive) && status?.phase_locked && (
              <Chip
                size="small"
                color="success"
                label="Phase locked"
                title={
                  tapLive
                    ? 'Effects land on the tapped beat, not the beat heard in the audio'
                    : linkLive
                      ? 'Effects land on the CDJ beat, not the beat heard in the audio'
                      : 'Effects land on the MIDI clock beat, not the beat heard in the audio'
                }
              />
            )}
            <BarDots
              beat={
                tapLive
                  ? tapState?.beat_in_bar ?? null
                  : linkLive
                    ? link?.beat_in_bar ?? null
                    : midiLive
                      ? midi?.beat_in_bar ?? null
                      : null
              }
            />
          </>
        )}
      </Box>

      {isTap && (
        <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
          <Button
            variant="contained"
            size="large"
            data-testid="tap-button"
            title="Tap the beat (or press T)"
            sx={{ minWidth: 112, minHeight: 56, fontSize: '1.25rem', fontWeight: 700 }}
            onPointerDown={() => tap(performance.now())}
            onKeyDown={(e) => {
              // A focused button tapped from the keyboard; T is the window's.
              if ((e.key === 'Enter' || e.key === ' ') && !e.repeat) {
                e.preventDefault();
                tap(performance.now());
              }
            }}
          >
            TAP
          </Button>
          <ButtonGroup size="small" variant="outlined" disabled={!tapLive}>
            <Button
              onClick={() => quick(() => beatSourceApi.tempo('half'), 'Could not halve the tempo.')}
            >
              ÷2
            </Button>
            <Button
              onClick={() =>
                quick(() => beatSourceApi.tempo('double'), 'Could not double the tempo.')
              }
            >
              ×2
            </Button>
          </ButtonGroup>
          <Button
            size="small"
            disabled={!tapState?.running && !tapState?.taps}
            onClick={() => quick(() => beatSourceApi.clearTap(), 'Could not clear the tempo.')}
          >
            Clear
          </Button>
          <Typography variant="caption" color="text.secondary">
            {tapState?.taps ? `${tapState.taps} tap${tapState.taps === 1 ? '' : 's'}` : 'Press T to tap'}
          </Typography>
        </Box>
      )}

      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <ButtonGroup size="small" variant="outlined" disabled={isTap && !tapLive}>
          <Button
            title="Move the beat 10 ms earlier"
            onClick={() => quick(() => beatSourceApi.nudge('earlier'), 'Could not nudge the beat.')}
          >
            ◀ Earlier
          </Button>
          <Button
            title="Move the beat 10 ms later"
            onClick={() => quick(() => beatSourceApi.nudge('later'), 'Could not nudge the beat.')}
          >
            Later ▶
          </Button>
          <Button
            title="Make the next beat beat 1"
            onClick={() => quick(() => beatSourceApi.resync(), 'Could not resync the downbeat.')}
          >
            Resync 1
          </Button>
        </ButtonGroup>
        {!isTap && nudgeMs !== 0 && (
          <Chip
            size="small"
            variant="outlined"
            data-testid="nudge-offset"
            label={`Beat ${nudgeMs > 0 ? '+' : ''}${nudgeMs.toFixed(0)} ms`}
            title="Offset on the beat clock (positive: earlier). Click to reset."
            onClick={() =>
              quick(() => beatSourceApi.nudge('earlier', undefined, true), 'Could not reset.')
            }
          />
        )}
      </Box>

      {usesLink && (
        <Typography variant="body2" color="text.secondary">
          {describeLink(status)}
          {status?.prodjlink_bind ? ` (on ${status.prodjlink_bind})` : ''}
        </Typography>
      )}
      {usesMidi && (mode === 'midiclock' || !!midiPort || midi?.available === false) && (
        <Typography variant="body2" color="text.secondary" data-testid="midi-clock-status">
          {describeMidi(status)}
        </Typography>
      )}
      {(usesLink || usesMidi) && (
        <Typography variant="caption" color="text.secondary">
          Listens only: it never sends anything to the DJ network or over MIDI. Energy and
          intensity still come from the audio input.
        </Typography>
      )}

      {error || status?.error ? (
        <Alert severity="error">{error || status?.error}</Alert>
      ) : null}
    </Stack>
  );
}
