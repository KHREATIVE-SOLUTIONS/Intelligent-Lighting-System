import { useCallback, useEffect, useRef, useState } from 'react';
import {
  Box,
  Button,
  Chip,
  Paper,
  Slider,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import {
  AcUnit as FreezeIcon,
  FlashOn as FlashIcon,
  FormatColorReset as ClearColourIcon,
  PowerSettingsNew as BlackoutIcon,
  RestartAlt as ResetIcon,
  Bolt as StrobeIcon,
} from '@mui/icons-material';
import { buskingApi, type BuskingHoldKind, type BuskingState, type BuskingSwatch } from '../../services/api';
import { audioWebSocket } from '../../services/websocket';
import { claimBlackoutKey, isTypingTarget } from './operatorKeys';
import MidiBuskingSection from './MidiBuskingSection';

export const BUSKING_POLL_MS = 1000;
// Well inside the backend's two-second dead-man.
export const BUSKING_KEEPALIVE_MS = 500;
// After a local fader move, ignore polled levels for a moment.
const LOCAL_HOLD_MS = 1500;

const swatchCss = (s: BuskingSwatch) =>
  `rgb(${Math.round(s.red * 255)}, ${Math.round(s.green * 255)}, ${Math.round(s.blue * 255)})`;

/**
 * The operator's hands-on fallback while the automatic show runs.
 *
 * Everything here is mirrored from the server: the panel sends a request and
 * shows what comes back, plus what the audio socket and a 1 s poll say, so a
 * second screen or a dead-man release shows up. Blackout is never disabled.
 *
 * Flash and strobe are held: pointer down presses, pointer up, leave or
 * cancel lets go, and a keepalive goes every 500 ms while held. If this page
 * vanishes mid-press, the server lets go within two seconds by itself.
 *
 * Keys: B blackout, F freeze, Space held flash. Ignored while typing.
 *
 * A USB MIDI controller can be mapped to the same controls in the MIDI
 * section at the bottom (docs/MIDI_BUSKING.md).
 */
export default function BuskingPanel() {
  const [state, setState] = useState<BuskingState | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [level, setLevel] = useState(100);
  const [group, setGroup] = useState<string>('all');
  const [held, setHeld] = useState<{ flash: boolean; strobe: boolean }>({ flash: false, strobe: false });

  const lastLocalLevel = useRef(0);
  const sendTimer = useRef<number | undefined>(undefined);
  const keepalives = useRef<Partial<Record<BuskingHoldKind, number>>>({});
  const holding = useRef<Record<BuskingHoldKind, boolean>>({ flash: false, strobe: false });
  const spaceDown = useRef(false);
  const groupRef = useRef(group);
  groupRef.current = group;

  const take = useCallback((next: BuskingState | null | undefined) => {
    if (!next || typeof next !== 'object' || !next.blackout) return;
    setState(next);
    setError(null);
    if (Date.now() - lastLocalLevel.current > LOCAL_HOLD_MS && typeof next.grand_master_percent === 'number') {
      setLevel(next.grand_master_percent);
    }
  }, []);

  const send = useCallback(
    (action: Promise<BuskingState>, failure: string) =>
      action.then(take).catch(() => setError(failure)),
    [take]
  );

  // State from the server: first load, a poll, and every busking broadcast.
  useEffect(() => {
    const refresh = () =>
      buskingApi
        .get()
        .then(take)
        .catch(() => setError('Engine not reachable'));
    void refresh();
    const timer = window.setInterval(refresh, BUSKING_POLL_MS);
    const onBusking = (message: unknown) => take((message as { busking?: BuskingState })?.busking);
    audioWebSocket.on('busking', onBusking);
    return () => {
      window.clearInterval(timer);
      window.clearTimeout(sendTimer.current);
      audioWebSocket.off('busking', onBusking);
    };
  }, [take]);

  // ---- Held controls ----------------------------------------------------

  const startHold = useCallback(
    (kind: BuskingHoldKind) => {
      if (holding.current[kind]) return;
      holding.current[kind] = true;
      setHeld((h) => ({ ...h, [kind]: true }));
      const target = groupRef.current === 'all' ? null : groupRef.current;
      void send(buskingApi.press(kind, target), `${kind === 'flash' ? 'Flash' : 'Strobe'} failed`);
      window.clearInterval(keepalives.current[kind]);
      keepalives.current[kind] = window.setInterval(() => {
        buskingApi.keepalive(kind).then(take).catch(() => undefined);
      }, BUSKING_KEEPALIVE_MS);
    },
    [send, take]
  );

  const stopHold = useCallback(
    (kind: BuskingHoldKind) => {
      window.clearInterval(keepalives.current[kind]);
      keepalives.current[kind] = undefined;
      if (!holding.current[kind]) return;
      holding.current[kind] = false;
      setHeld((h) => ({ ...h, [kind]: false }));
      void send(buskingApi.release(kind), 'Release failed');
    },
    [send]
  );

  // Let go of everything when the page loses focus, is hidden, or unmounts.
  useEffect(() => {
    const releaseAll = () => {
      spaceDown.current = false;
      stopHold('flash');
      stopHold('strobe');
    };
    const onVisibility = () => {
      if (document.visibilityState === 'hidden') releaseAll();
    };
    window.addEventListener('blur', releaseAll);
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      window.removeEventListener('blur', releaseAll);
      document.removeEventListener('visibilitychange', onVisibility);
      releaseAll();
    };
  }, [stopHold]);

  const holdHandlers = (kind: BuskingHoldKind) => ({
    onPointerDown: (event: React.PointerEvent) => {
      event.preventDefault();
      startHold(kind);
    },
    onPointerUp: () => stopHold(kind),
    onPointerLeave: () => stopHold(kind),
    onPointerCancel: () => stopHold(kind),
    // A long press on a touch screen must not open a context menu.
    onContextMenu: (event: React.MouseEvent) => event.preventDefault(),
  });

  // ---- Latched controls -------------------------------------------------

  const blackoutOn = state?.blackout.active ?? false;
  const frozen = state?.freeze.active ?? false;

  const toggleBlackout = useCallback(() => {
    // Unknown state means the box was unreachable: the safe guess is dark.
    const next = state ? !state.blackout.active : true;
    void send(buskingApi.setBlackout(next), next ? 'Blackout failed, try again' : 'Release failed, try again');
  }, [state, send]);

  const toggleFreeze = useCallback(() => {
    void send(buskingApi.setFreeze(!frozen), 'Freeze failed');
  }, [frozen, send]);

  const handleLevel = (_: Event, value: number | number[]) => {
    const next = Array.isArray(value) ? value[0] : value;
    setLevel(next);
    lastLocalLevel.current = Date.now();
    window.clearTimeout(sendTimer.current);
    sendTimer.current = window.setTimeout(() => {
      void send(buskingApi.setGrandMaster(next), 'Could not set the grand master');
    }, 40);
  };

  const pickColour = (name: string) =>
    void send(buskingApi.setColour(name, group === 'all' ? null : group), 'Colour failed');

  // ---- Keyboard ---------------------------------------------------------

  useEffect(() => claimBlackoutKey(), []);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      if (isTypingTarget(event.target)) return;
      if (event.key === ' ' || event.code === 'Space') {
        // A focused control that took the space bar itself (the TAP button)
        // keeps it.
        if (event.defaultPrevented) return;
        // Also stops a focused button from being clicked by the space bar.
        event.preventDefault();
        if (event.repeat || spaceDown.current) return;
        spaceDown.current = true;
        startHold('flash');
        return;
      }
      if (event.repeat) return;
      if (event.key === 'b' || event.key === 'B') {
        event.preventDefault();
        toggleBlackout();
      } else if (event.key === 'f' || event.key === 'F') {
        event.preventDefault();
        toggleFreeze();
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key !== ' ' && event.code !== 'Space') return;
      if (!spaceDown.current) return;
      event.preventDefault();
      spaceDown.current = false;
      stopHold('flash');
    };
    window.addEventListener('keydown', onKeyDown);
    window.addEventListener('keyup', onKeyUp);
    return () => {
      window.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('keyup', onKeyUp);
    };
  }, [startHold, stopHold, toggleBlackout, toggleFreeze]);

  // ---- Render -----------------------------------------------------------

  const flashOn = held.flash || (state?.flash.active ?? false);
  const strobeOn = held.strobe || (state?.strobe.active ?? false);
  const strobeBlocked = Boolean(state?.strobe.blocked);
  const colour = state?.colour;
  const groups = state?.groups ?? [{ id: 'all', name: 'All fixtures', count: 0 }];
  const active: string[] = [];
  if (blackoutOn) active.push('Blackout');
  if (frozen) active.push('Freeze');
  if (colour?.active) active.push(`Colour ${colour.name ?? 'RGB'}`);
  if (flashOn) active.push('Flash');
  if (strobeOn) active.push('Strobe');

  return (
    <Paper
      sx={{
        p: 2,
        border: 2,
        borderColor: blackoutOn ? 'error.main' : active.length ? 'warning.main' : 'divider',
      }}
      data-testid="busking-panel"
    >
      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mb: 1.5 }}>
        <Typography variant="h6" sx={{ mr: 1 }}>
          Live busking
        </Typography>
        {active.length === 0 ? (
          <Chip size="small" label="Show running, no overrides" />
        ) : (
          active.map((label) => (
            <Chip key={label} size="small" color={label === 'Blackout' ? 'error' : 'warning'} label={label} />
          ))
        )}
        <Box component="div" sx={{ flex: 1 }} />
        <Button
          size="small"
          variant="outlined"
          startIcon={<ResetIcon />}
          onClick={() => void send(buskingApi.reset(), 'Reset failed')}
          title="Freeze, colour, flash and strobe off. Blackout and the grand master stay."
        >
          Reset all
        </Button>
      </Box>

      <Box component="div" sx={{ display: 'flex', gap: 2, flexWrap: 'wrap', alignItems: 'stretch' }}>
        <Button
          variant={blackoutOn ? 'contained' : 'outlined'}
          color="error"
          size="large"
          startIcon={<BlackoutIcon />}
          onClick={toggleBlackout}
          aria-pressed={blackoutOn}
          aria-keyshortcuts="B"
          title="Blackout (B)"
          sx={{ minWidth: 200, minHeight: 72, fontSize: '1.2rem', fontWeight: 800, borderWidth: 2 }}
        >
          {blackoutOn ? 'Release blackout' : 'BLACKOUT'}
        </Button>
        <Button
          variant={frozen ? 'contained' : 'outlined'}
          color="info"
          size="large"
          startIcon={<FreezeIcon />}
          onClick={toggleFreeze}
          aria-pressed={frozen}
          aria-keyshortcuts="F"
          title="Freeze the current look (F)"
          sx={{ minWidth: 150, minHeight: 72, fontWeight: 700, borderWidth: 2 }}
        >
          {frozen ? 'Frozen' : 'Freeze'}
        </Button>
        <Button
          variant={flashOn ? 'contained' : 'outlined'}
          color="warning"
          size="large"
          startIcon={<FlashIcon />}
          aria-pressed={flashOn}
          aria-keyshortcuts="Space"
          title="Hold to flash (Space)"
          sx={{ minWidth: 150, minHeight: 72, fontWeight: 700, touchAction: 'none', userSelect: 'none' }}
          {...holdHandlers('flash')}
        >
          Hold flash
        </Button>
        <Button
          variant={strobeOn ? 'contained' : 'outlined'}
          color="secondary"
          size="large"
          startIcon={<StrobeIcon />}
          aria-pressed={strobeOn}
          title={
            strobeBlocked
              ? 'Strobing is switched off for this venue: holding does nothing'
              : `Hold to strobe, ${state ? state.strobe.rate_hz.toFixed(1) : '…'} flashes a second at most`
          }
          sx={{ minWidth: 150, minHeight: 72, fontWeight: 700, touchAction: 'none', userSelect: 'none' }}
          {...holdHandlers('strobe')}
        >
          {strobeBlocked ? 'Strobe off (venue)' : 'Hold strobe'}
        </Button>

        <Box component="div" sx={{ flex: 1, minWidth: 220, px: 1 }}>
          <Box component="div" sx={{ display: 'flex', alignItems: 'baseline', gap: 1 }}>
            <Typography variant="subtitle2" color="text.secondary">
              Grand master
            </Typography>
            <Typography variant="h5" fontWeight={700} data-testid="busking-grand-master">
              {level}%
            </Typography>
          </Box>
          <Slider
            value={level}
            onChange={handleLevel}
            min={0}
            max={100}
            aria-label="Busking grand master"
            sx={{ height: 10, '& .MuiSlider-thumb': { width: 28, height: 28 } }}
          />
        </Box>
      </Box>

      <Box component="div" sx={{ mt: 2, display: 'flex', gap: 2, flexWrap: 'wrap', alignItems: 'center' }}>
        <Typography variant="subtitle2" color="text.secondary">
          Group
        </Typography>
        <ToggleButtonGroup
          exclusive
          size="small"
          value={group}
          onChange={(_, value: string | null) => value && setGroup(value)}
          aria-label="Group for colour, flash and strobe"
        >
          {groups.map((g) => (
            <ToggleButton key={g.id} value={g.id} aria-label={`Group ${g.name}`}>
              {g.name}
            </ToggleButton>
          ))}
        </ToggleButtonGroup>
      </Box>

      <Box component="div" sx={{ mt: 2, display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
        <Typography variant="subtitle2" color="text.secondary" sx={{ mr: 1 }}>
          Colour
        </Typography>
        {(state?.palette ?? []).map((swatch) => {
          const picked = Boolean(colour?.active && colour.name === swatch.name);
          return (
            <Button
              key={swatch.name}
              onClick={() => pickColour(swatch.name)}
              aria-label={`Colour ${swatch.label}`}
              aria-pressed={picked}
              title={swatch.label}
              sx={{
                minWidth: 44,
                width: 44,
                height: 44,
                p: 0,
                bgcolor: swatchCss(swatch),
                border: picked ? 4 : 1,
                borderColor: picked ? 'common.white' : 'divider',
                boxShadow: picked ? 6 : 0,
                '&:hover': { bgcolor: swatchCss(swatch), opacity: 0.85 },
              }}
            />
          );
        })}
        <Button
          size="small"
          variant={colour?.active ? 'contained' : 'outlined'}
          startIcon={<ClearColourIcon />}
          onClick={() => void send(buskingApi.clearColour(), 'Clear failed')}
          disabled={!colour?.active}
        >
          Clear colour
        </Button>
        {colour?.active && (
          <Typography variant="body2" color="warning.main" fontWeight={700}>
            {colour.name ?? 'RGB'} on {groups.find((g) => g.id === (colour.group ?? 'all'))?.name ?? colour.group}
          </Typography>
        )}
      </Box>

      {error && (
        <Typography role="alert" variant="body2" color="error.main" fontWeight={700} sx={{ mt: 1 }}>
          {error}
        </Typography>
      )}

      <MidiBuskingSection group={group} groups={groups} palette={state?.palette ?? []} />
    </Paper>
  );
}
