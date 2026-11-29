/**
 * Owner demo mode: the "Record clip" row in the overlay.
 *
 * Idle: length (15, 30, 60 s), format (MP4 or WebM; one the browser cannot
 * record is greyed out with the reason), "Show overlay in clip", Record clip.
 * Recording: a red REC dot with the time left, and Stop.
 * Done: Download (ils-demo-<rig>-<YYYYMMDD-HHMM>.mp4 or .webm, from the type
 * the recorder really made) and Discard.
 * The countdown ticks inside RecCountdown only, so the page and the 3D view
 * are not re-rendered by it.
 */
import { useEffect, useState } from 'react';
import { Box, Button, Checkbox, FormControlLabel, NativeSelect, Typography } from '@mui/material';
import {
  CLIP_FORMATS, CLIP_FORMAT_LABELS, CLIP_LENGTHS_S, FORMAT_UNSUPPORTED_REASON, formatClock, formatSize,
} from './clipRecorder';
import type { ClipFormat, ClipLengthS } from './clipRecorder';
import type { ClipRecorder } from './useClipRecorder';

export const COUNTDOWN_EVERY_MS = 250;
export const VIDEO_ONLY_NOTE = 'Video only - the demo track plays on the PC';

export function RecCountdown({ startedAt, lengthMs }: { startedAt: number; lengthMs: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), COUNTDOWN_EVERY_MS);
    return () => window.clearInterval(timer);
  }, []);
  const left = lengthMs - (now - startedAt);
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }} data-testid="rec-indicator">
      <Box
        aria-hidden
        sx={{
          width: 10, height: 10, borderRadius: '50%', bgcolor: '#f22',
          animation: 'demoRecBlink 1s steps(2, start) infinite',
          '@keyframes demoRecBlink': { to: { visibility: 'hidden' } },
        }}
      />
      <Typography variant="body2" sx={{ fontWeight: 700, color: '#f66' }}>REC</Typography>
      <Typography variant="body2" data-testid="rec-time-left" sx={{ fontVariantNumeric: 'tabular-nums' }}>
        {formatClock(left)} left
      </Typography>
    </Box>
  );
}

export default function ClipRecorderControl({ recorder, hasAudio }: { recorder: ClipRecorder; hasAudio: boolean }) {
  const r = recorder;
  const audioNote = hasAudio ? null : VIDEO_ONLY_NOTE;

  if (r.phase === 'recording' && r.startedAt != null) {
    return (
      <Box sx={{ mt: 1 }}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1.5 }}>
          <RecCountdown startedAt={r.startedAt} lengthMs={r.lengthS * 1000} />
          <Button size="small" variant="contained" color="error" onClick={r.stop}>Stop</Button>
        </Box>
        <Typography variant="caption" component="div" sx={{ opacity: 0.7 }}>
          {r.burningIn ? 'Overlay in clip' : 'Overlay not in clip'}{audioNote ? ` · ${audioNote}` : ''} · Esc stops
        </Typography>
      </Box>
    );
  }

  return (
    <Box sx={{ mt: 1 }}>
      {r.phase === 'done' && r.clip && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, mb: 0.5, flexWrap: 'wrap' }}>
          <Button
            size="small"
            variant="contained"
            component="a"
            href={r.clip.url}
            download={r.clip.fileName}
            data-testid="clip-download"
          >
            Download clip ({formatSize(r.clip.size)})
          </Button>
          <Button size="small" color="inherit" onClick={r.discard}>Discard</Button>
          <Typography variant="caption" component="div" sx={{ opacity: 0.7, width: '100%' }}>
            {r.clip.fileName} · stays in this browser until you download it
          </Typography>
        </Box>
      )}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Button
          size="small"
          variant="outlined"
          color="inherit"
          onClick={r.start}
          disabled={!r.supported}
          sx={{ color: '#fff' }}
        >
          Record clip
        </Button>
        <NativeSelect
          variant="standard"
          value={r.lengthS}
          disabled={!r.supported}
          onChange={(e) => r.setLengthS(Number(e.target.value) as ClipLengthS)}
          inputProps={{ 'aria-label': 'Clip length' }}
          sx={{ color: '#fff', minWidth: 56, '& option': { color: '#000' } }}
        >
          {CLIP_LENGTHS_S.map((s) => <option key={s} value={s}>{s} s</option>)}
        </NativeSelect>
        <NativeSelect
          variant="standard"
          value={r.format}
          disabled={!r.supported}
          onChange={(e) => r.setFormat(e.target.value as ClipFormat)}
          inputProps={{ 'aria-label': 'Clip format' }}
          sx={{ color: '#fff', minWidth: 72, '& option': { color: '#000' }, '& option:disabled': { color: '#888' } }}
        >
          {CLIP_FORMATS.map((f) => {
            const can = !!r.formats[f];
            return (
              <option key={f} value={f} disabled={!can}>
                {can ? CLIP_FORMAT_LABELS[f] : `${CLIP_FORMAT_LABELS[f]} - ${FORMAT_UNSUPPORTED_REASON}`}
              </option>
            );
          })}
        </NativeSelect>
        <FormControlLabel
          control={(
            <Checkbox
              size="small"
              checked={r.overlayOn}
              disabled={!r.supported}
              onChange={(e) => r.setOverlayOn(e.target.checked)}
              sx={{ color: '#fff' }}
            />
          )}
          label="Show overlay in clip"
        />
      </Box>
      {!r.supported && r.unsupportedReason && (
        <Typography variant="caption" component="div" color="warning.light" data-testid="clip-unsupported">
          {r.unsupportedReason}
        </Typography>
      )}
      {r.supported && audioNote && (
        <Typography variant="caption" component="div" sx={{ opacity: 0.7 }}>{audioNote}</Typography>
      )}
      {r.error && <Typography variant="caption" component="div" color="error.light">{r.error}</Typography>}
    </Box>
  );
}
