/**
 * Owner demo mode: the overlay's changing readings (section, BPM, level).
 *
 * The page's socket listener writes each analysis message into `live`; this
 * component copies it to the screen four times a second, and subscribes to the
 * show section itself. Keeping both subscriptions here means a reading only
 * re-renders this small box, never the page or the 3D view under it.
 */
import { useEffect, useState } from 'react';
import type { RefObject } from 'react';
import { Box, LinearProgress, Typography } from '@mui/material';
import { useDMXStore } from '../../stores/dmxStore';
import { emptyReadout, sectionLabel } from './demoOverlay';
import type { LiveReadout } from './demoOverlay';

export const READOUT_EVERY_MS = 250;

export default function OverlayReadings({ live }: { live: RefObject<LiveReadout | null> }) {
  const section = useDMXStore((state) => state.proLighting.section);
  const [readout, setReadout] = useState<LiveReadout>(emptyReadout());
  useEffect(() => {
    const timer = window.setInterval(() => {
      const next = live.current;
      if (!next) return;
      setReadout((prev) => (prev.bpm === next.bpm && prev.level === next.level ? prev : { ...next }));
    }, READOUT_EVERY_MS);
    return () => window.clearInterval(timer);
  }, [live]);

  const sectionText = sectionLabel(section);
  return (
    <>
      <Box sx={{ display: 'flex', gap: 2, mt: 1, alignItems: 'baseline' }}>
        <Typography variant="body1" data-testid="demo-section">{sectionText || '—'}</Typography>
        <Typography variant="body1" data-testid="demo-bpm">
          {readout.bpm != null ? `${Math.round(readout.bpm)} BPM` : '— BPM'}
        </Typography>
      </Box>
      <LinearProgress
        variant="determinate"
        value={Math.round(readout.level * 100)}
        aria-label="Input level"
        sx={{ mt: 0.75, height: 6, borderRadius: 3, bgcolor: 'rgba(255,255,255,0.15)' }}
      />
    </>
  );
}
