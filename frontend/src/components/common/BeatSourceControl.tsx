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
  auto: 'Auto',
};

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
    return status.beat_source === 'auto'
      ? 'No players heard: beats from the audio input'
      : 'Listening: no players heard yet';
  }
  const seen = `${link.devices.length} device${link.devices.length === 1 ? '' : 's'} seen`;
  const master = link.master != null ? `master ${link.master}` : 'master unknown';
  return `${seen}, ${master}`;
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

  const choose = async (next: BeatSourceMode) => {
    setSaving(true);
    setError('');
    generation.current += 1;
    try {
      setStatus(await beatSourceApi.set(next));
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      setError(typeof detail === 'string' ? detail : 'Could not change the beat source.');
    } finally {
      setSaving(false);
    }
  };

  const link = status?.link;
  const live = status?.beat_source !== 'audio' && !!link?.active;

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

        {mode !== 'audio' && (
          <>
            <Chip
              size="small"
              variant="outlined"
              color={live ? 'success' : 'default'}
              label={
                live
                  ? 'Following Pro DJ Link'
                  : mode === 'auto'
                  ? 'Following audio'
                  : 'Waiting for players'
              }
            />
            {live && link?.bpm != null && (
              <Chip size="small" label={`${link.bpm.toFixed(1)} BPM`} />
            )}
            {live && status?.phase_locked && (
              <Chip
                size="small"
                color="success"
                label="Phase locked"
                title="Effects land on the CDJ beat, not the beat heard in the audio"
              />
            )}
            <BarDots beat={live ? link?.beat_in_bar ?? null : null} />
          </>
        )}
      </Box>

      {mode !== 'audio' && (
        <Typography variant="body2" color="text.secondary">
          {describeLink(status)}
          {status?.prodjlink_bind ? ` (on ${status.prodjlink_bind})` : ''}
        </Typography>
      )}
      {mode !== 'audio' && (
        <Typography variant="caption" color="text.secondary">
          Listens only: it never sends anything to the DJ network. Energy and intensity
          still come from the audio input.
        </Typography>
      )}

      {error || status?.error ? (
        <Alert severity="error">{error || status?.error}</Alert>
      ) : null}
    </Stack>
  );
}
