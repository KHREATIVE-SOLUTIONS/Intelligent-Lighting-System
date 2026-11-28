/**
 * Owner demo mode (/demo): the 3D visualizer full window, no editing chrome.
 *
 * Built for standing next to a venue owner with a laptop: the rig and room,
 * moving to the music, with a small overlay naming the venue and saying what
 * the show is doing. F toggles fullscreen, Esc (or Exit) goes back.
 *
 * The page opens no socket of its own: the visualizer connects the shared
 * audio socket, and the overlay adds one listener to it whose readings land in
 * a ref, copied to the screen four times a second. See docs/OWNER_DEMO_MODE.md.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Box, Button, FormControlLabel, LinearProgress, Switch, Typography } from '@mui/material';
import RigVisualizer from '../rig/RigVisualizer';
import CameraTour from './CameraTour';
import { demoTrackApi } from '../../services/api';
import type { DemoTrackStatus } from '../../services/api';
import { audioWebSocket } from '../../services/websocket';
import { useDMXStore } from '../../stores/dmxStore';
import type { Rig } from '../../types';
import { emptyReadout, ingestReadout, sectionLabel, toggleFullscreen } from './demoOverlay';
import type { FullscreenDoc, LiveReadout } from './demoOverlay';

const READOUT_EVERY_MS = 250;

export default function OwnerDemoPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [rig, setRig] = useState<Rig | null>(null);
  const section = useDMXStore((state) => state.proLighting.section);

  // Live readings: written per message into a ref, shown at 4 Hz.
  const live = useRef<LiveReadout>(emptyReadout());
  const [readout, setReadout] = useState<LiveReadout>(emptyReadout());
  useEffect(() => {
    const onAnalysis = (msg: unknown) => ingestReadout(live.current, msg);
    audioWebSocket.on('analysis', onAnalysis);
    const timer = window.setInterval(() => {
      const next = live.current;
      setReadout((prev) => (prev.bpm === next.bpm && prev.level === next.level ? prev : { ...next }));
    }, READOUT_EVERY_MS);
    return () => {
      audioWebSocket.off('analysis', onAnalysis);
      window.clearInterval(timer);
    };
  }, []);

  // Camera tour: on by default.
  const [tourOn, setTourOn] = useState(true);

  // Built-in demo track, for a venue with no DJ feed plugged in yet.
  const [track, setTrack] = useState<DemoTrackStatus | null>(null);
  const [trackBusy, setTrackBusy] = useState(false);
  const [trackError, setTrackError] = useState<string | null>(null);
  const startedTrack = useRef(false);
  useEffect(() => {
    let cancelled = false;
    demoTrackApi.getStatus()
      .then((status) => { if (!cancelled) setTrack(status); })
      .catch(() => { if (!cancelled) setTrack(null); });
    return () => {
      cancelled = true;
      // Leaving demo mode hands the analysis back to the live input, so a DJ
      // who plugs in later is not drowned out by a demo nobody can see.
      if (startedTrack.current) {
        startedTrack.current = false;
        demoTrackApi.stop().catch(() => undefined);
      }
    };
  }, []);

  const toggleTrack = useCallback(async () => {
    setTrackBusy(true);
    setTrackError(null);
    try {
      const next = track?.playing ? await demoTrackApi.stop() : await demoTrackApi.start();
      startedTrack.current = Boolean(next.playing);
      setTrack(next);
    } catch {
      setTrackError('Could not reach the demo track');
    } finally {
      setTrackBusy(false);
    }
  }, [track]);

  // Fullscreen and leaving.
  const doc = document as unknown as FullscreenDoc;
  const [fullscreen, setFullscreen] = useState(Boolean(doc.fullscreenElement));
  useEffect(() => {
    const onChange = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, []);

  const flipFullscreen = useCallback(() => {
    void toggleFullscreen(document as unknown as FullscreenDoc).then(setFullscreen);
  }, []);

  const leave = useCallback(() => {
    if (document.fullscreenElement) void document.exitFullscreen?.().catch(() => undefined);
    // Back where the operator came from; straight to the dashboard when the
    // page was opened on its own (a bookmark, a fresh tab): react-router keys
    // the first location of a session 'default'.
    if (location.key !== 'default') navigate(-1);
    else navigate('/');
  }, [navigate, location.key]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (target && (target.tagName === 'INPUT' || target.tagName === 'TEXTAREA' || target.isContentEditable)) return;
      if (event.key === 'f' || event.key === 'F') {
        event.preventDefault();
        flipFullscreen();
      } else if (event.key === 'Escape' && !document.fullscreenElement) {
        // In fullscreen the browser takes Esc to leave fullscreen first.
        leave();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [flipFullscreen, leave]);

  const venue = rig?.venue && rig.venue !== rig.name ? rig.venue : null;
  const sectionText = sectionLabel(section);
  const trackSection = track?.playing ? sectionLabel(track.section) : '';

  return (
    <Box sx={{ position: 'fixed', inset: 0, bgcolor: '#000', zIndex: 1300 }} data-testid="owner-demo">
      <RigVisualizer
        chromeless
        onRigLoaded={setRig}
        sceneExtras={tourOn && rig ? <CameraTour rig={rig} /> : null}
      />

      <Box
        role="region"
        aria-label="Demo overlay"
        sx={{
          position: 'absolute', top: 16, left: 16, maxWidth: 360, p: 1.5, borderRadius: 2,
          bgcolor: 'rgba(0,0,0,0.55)', color: '#fff', backdropFilter: 'blur(4px)',
          pointerEvents: 'auto',
        }}
      >
        <Typography variant="h6" sx={{ lineHeight: 1.2 }}>{rig?.name ?? 'Loading rig…'}</Typography>
        {venue && <Typography variant="body2" sx={{ opacity: 0.8 }}>{venue}</Typography>}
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
        <Box sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', mt: 1, columnGap: 1 }}>
          <FormControlLabel
            control={<Switch size="small" checked={tourOn} onChange={(e) => setTourOn(e.target.checked)} />}
            label="Camera tour"
          />
          <FormControlLabel
            control={(
              <Switch
                size="small"
                checked={Boolean(track?.playing)}
                disabled={trackBusy || track === null}
                onChange={() => void toggleTrack()}
              />
            )}
            label={trackSection ? `Play demo track (${trackSection})` : 'Play demo track'}
          />
        </Box>
        {trackError && <Typography variant="caption" color="error.light">{trackError}</Typography>}
        <Typography variant="caption" component="div" sx={{ mt: 0.5, opacity: 0.7 }}>
          Press F for fullscreen, Esc to exit
        </Typography>
      </Box>

      <Box sx={{ position: 'absolute', top: 16, right: 16, display: 'flex', gap: 1 }}>
        <Button variant="outlined" color="inherit" size="small" onClick={flipFullscreen} sx={{ color: '#fff' }}>
          {fullscreen ? 'Leave fullscreen' : 'Fullscreen'}
        </Button>
        <Button variant="contained" size="small" onClick={leave}>Exit</Button>
      </Box>
    </Box>
  );
}
