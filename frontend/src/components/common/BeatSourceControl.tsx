import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Alert,
  Box,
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
  auto: 'Auto',
};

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
  const bpm = linkLive ? link?.bpm : midiShown ? midi?.bpm : null;

  let label: string;
  if (linkLive) label = 'Following Pro DJ Link';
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
              color={live ? 'success' : 'default'}
              label={label}
            />
            {bpm != null && <Chip size="small" label={`${bpm.toFixed(1)} BPM`} />}
            {live && status?.phase_locked && (
              <Chip
                size="small"
                color="success"
                label="Phase locked"
                title={
                  linkLive
                    ? 'Effects land on the CDJ beat, not the beat heard in the audio'
                    : 'Effects land on the MIDI clock beat, not the beat heard in the audio'
                }
              />
            )}
            <BarDots
              beat={
                linkLive ? link?.beat_in_bar ?? null : midiLive ? midi?.beat_in_bar ?? null : null
              }
            />
          </>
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
      {mode !== 'audio' && (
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
