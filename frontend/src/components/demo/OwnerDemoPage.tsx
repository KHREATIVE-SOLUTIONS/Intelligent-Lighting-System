/**
 * Owner demo mode (/demo): the 3D visualizer full window, no editing chrome.
 *
 * Built for standing next to a venue owner with a laptop: the rig and room,
 * moving to the music, with a small overlay naming the venue and saying what
 * the show is doing. F toggles fullscreen, Esc (or Exit) goes back.
 *
 * The page opens no socket of its own: the visualizer connects the shared
 * audio socket, and the page adds one listener to it whose readings land in a
 * ref. OverlayReadings copies them to the screen four times a second; only it
 * re-renders on a reading, and the visualizer is memoized, so the 3D view is
 * not re-rendered by the overlay. See docs/OWNER_DEMO_MODE.md.
 */
import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { Box, Button, FormControlLabel, Switch, Typography } from '@mui/material';
import RigVisualizer from '../rig/RigVisualizer';
import CameraTour from './CameraTour';
import OverlayReadings from './OverlayReadings';
import { useLookShowcase } from './useLookShowcase';
import ClipRecorderControl from './ClipRecorderControl';
import { useClipRecorder } from './useClipRecorder';
import { clipOverlayLines } from './clipRecorder';
import { useDMXStore } from '../../stores/dmxStore';
import { demoTrackApi } from '../../services/api';
import type { DemoTrackStatus } from '../../services/api';
import { audioWebSocket } from '../../services/websocket';
import type { Rig } from '../../types';
import { emptyReadout, ingestReadout, sectionLabel, toggleFullscreen } from './demoOverlay';
import type { FullscreenDoc, LiveReadout } from './demoOverlay';

// Re-rendered only when its own props change (the rig loading, the tour switch).
const DemoVisualizer = memo(RigVisualizer);

export default function OwnerDemoPage() {
  const navigate = useNavigate();
  const location = useLocation();
  const [rig, setRig] = useState<Rig | null>(null);

  // Live readings: written per message into a ref (no state, no re-render here).
  const live = useRef<LiveReadout>(emptyReadout());
  useEffect(() => {
    const onAnalysis = (msg: unknown) => ingestReadout(live.current, msg);
    audioWebSocket.on('analysis', onAnalysis);
    return () => audioWebSocket.off('analysis', onAnalysis);
  }, []);

  // Camera tour: on by default.
  const [tourOn, setTourOn] = useState(true);
  const sceneExtras = useMemo(() => (tourOn && rig ? <CameraTour rig={rig} /> : null), [tourOn, rig]);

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

  // Look showcase: follows the demo track (on when it starts, off when it
  // stops), and the switch overrides it either way in between. Leaving the
  // page unmounts the hook, which stops it and puts back the look from before.
  const playing = Boolean(track?.playing);
  const [showcaseFollows, setShowcaseFollows] = useState(playing);
  const [showcaseOn, setShowcaseOn] = useState(playing);
  if (showcaseFollows !== playing) {
    setShowcaseFollows(playing);
    setShowcaseOn(playing);
  }
  const getBpm = useCallback(() => live.current.bpm, []);
  const showcaseLook = useLookShowcase(showcaseOn, getBpm);

  // Record clip: the 3D canvas (and the overlay text, burned in) to a WebM
  // file in the browser. The demo track plays on the backend, so the browser
  // has no audio of it to mix in: clips are video only.
  const pageRef = useRef<HTMLDivElement | null>(null);
  const overlayParts = useRef({ rigName: '', venue: '', look: '' });
  const getCanvas = useCallback(() => pageRef.current?.querySelector('canvas') ?? null, []);
  const getOverlayLines = useCallback(() => clipOverlayLines({
    ...overlayParts.current,
    section: sectionLabel(useDMXStore.getState().proLighting.section),
    bpm: live.current.bpm,
  }), []);
  const getRigName = useCallback(() => overlayParts.current.rigName, []);
  const recorder = useClipRecorder({ getCanvas, getOverlayLines, getRigName });
  const { isRecording, stop: stopRecording } = recorder;

  // Fullscreen and leaving.
  const doc = document as unknown as FullscreenDoc;
  const [fullscreen, setFullscreen] = useState(Boolean(doc.fullscreenElement));
  useEffect(() => {
    const onChange = () => {
      setFullscreen(Boolean(document.fullscreenElement));
      // In fullscreen the browser keeps Esc to itself; leaving fullscreen
      // (Esc or F) mid-clip stops the clip, which also keeps one frame size.
      if (!document.fullscreenElement && isRecording()) stopRecording();
    };
    document.addEventListener('fullscreenchange', onChange);
    return () => document.removeEventListener('fullscreenchange', onChange);
  }, [isRecording, stopRecording]);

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
      } else if (event.key === 'Escape' && isRecording()) {
        // Esc while recording stops the clip and stays, so it can be downloaded.
        event.preventDefault();
        stopRecording();
      } else if (event.key === 'Escape' && !document.fullscreenElement) {
        // In fullscreen the browser takes Esc to leave fullscreen first.
        leave();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [flipFullscreen, leave, isRecording, stopRecording]);

  const venue = rig?.venue && rig.venue !== rig.name ? rig.venue : null;
  const trackSection = track?.playing ? sectionLabel(track.section) : '';
  overlayParts.current = { rigName: rig?.name ?? '', venue: venue ?? '', look: showcaseLook ? sectionLabel(showcaseLook) : '' };

  return (
    <Box sx={{ position: 'fixed', inset: 0, bgcolor: '#000', zIndex: 1300 }} data-testid="owner-demo" ref={pageRef}>
      <DemoVisualizer chromeless onRigLoaded={setRig} sceneExtras={sceneExtras} />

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
        <OverlayReadings live={live} />
        {showcaseLook && (
          <Typography variant="body2" sx={{ mt: 0.75 }} data-testid="demo-look">
            Look: {sectionLabel(showcaseLook)}
          </Typography>
        )}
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
          <FormControlLabel
            control={<Switch size="small" checked={showcaseOn} onChange={(e) => setShowcaseOn(e.target.checked)} />}
            label="Showcase looks"
          />
        </Box>
        <ClipRecorderControl recorder={recorder} hasAudio={false} />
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
