import { useCallback, useEffect, useState } from 'react';
import {
  Box,
  Button,
  Chip,
  FormControlLabel,
  MenuItem,
  Switch,
  TextField,
  Typography,
} from '@mui/material';
import {
  groupDimmerApi,
  palettesApi,
  type GroupDimmerCycle,
  type GroupDimmerDirection,
  type GroupDimmerEffect,
  type GroupDimmerEffectName,
  type GroupDimmerOrderMode,
  type GroupDimmerShape,
  type GroupDimmerSpeed,
  type GroupDimmerSplit,
  type GroupDimmerStatus,
} from '../../services/api';
import AutoDimmerStatusView, { resetText } from './AutoDimmerStatus';
import DimmerLayerMixView from './DimmerLayerMix';
import MoveLinkStatusView from './MoveLinkStatus';
import SmartHitsStatusView from './SmartHitsStatus';
import BuskingStatusView from './BuskingStatus';
import PaletteCapView from './PaletteCapControl';
import ColourSourceView from './ColourSourceControl';

export const EFFECT_LABELS: Record<GroupDimmerEffectName, string> = {
  beat_bump: 'Beat bump',
  odd_even: 'Odd / even',
  chase: 'Chase',
  wave: 'Wave',
};

export const SHAPE_LABELS: Record<GroupDimmerShape, string> = {
  sine: 'Sine',
  saw: 'Saw (triangle)',
  ramp: 'Ramp (rising)',
  square: 'Square',
  pulse: 'Pulse',
};

// A wave travels forward, backward, or out and back; centre-out and random are chase-only.
const WAVE_DIRECTIONS: GroupDimmerDirection[] = ['forward', 'reverse', 'bounce'];
// Beats per cycle, in menu order (see SPEED_ORDER for why the order is explicit).
const CYCLE_ORDER = ['0.25', '0.5', '1', '2', '4', '8'];

export const DIRECTION_LABELS: Record<GroupDimmerDirection, string> = {
  forward: 'Forward',
  reverse: 'Reverse',
  bounce: 'Bounce',
  centre_out: 'Centre out',
  random: 'Random (seeded)',
};

// Beats per step: the chase is always tied to the beat, never a fixed rate.
export const SPEED_LABELS: Record<string, string> = {
  '0.25': '1/4 beat',
  '0.5': '1/2 beat',
  '1': '1 beat',
  '2': '2 beats',
  '4': '4 beats',
  '8': '8 beats',
};

// Explicit: object keys that look like integers ('1', '2', '4') iterate before '0.25'.
const SPEED_ORDER = ['0.25', '0.5', '1', '2', '4'];
const beatsLabel =(beats: number) => SPEED_LABELS[String(beats)] ?? `${beats} beats`;
// D9b, read only: why a fit slowed the effect. "flash limit", or, when the
// fixtures' own dimmer curve is what forced it, "flash limit: Square law dimmer".
export const flashLimitWhy = (curves?: string[] | null): string => {
  if (!curves || curves.length === 0) return 'flash limit';
  const names = curves.length === 1 ? curves[0] : `${curves.slice(0, -1).join(', ')} and ${curves[curves.length - 1]}`;
  return `flash limit: ${names} ${curves.length === 1 ? 'dimmer' : 'dimmers'}`;
};
// D6, read only: the chase's or wave's phase reset, and resets the flash limit held back.
export const phaseParts = (r: GroupDimmerEffect): string[] => {
  const parts: string[] = [];
  const text = resetText(r.reset);
  if (text) parts.push(text);
  if ((r.resets_skipped_for_flash_limit ?? 0) > 0) {
    parts.push(`${r.resets_skipped_for_flash_limit} reset${r.resets_skipped_for_flash_limit === 1 ? '' : 's'} held back (flash limit)`);
  }
  return parts;
};
const clampInt = (value: number, lo: number, hi: number) =>
  Math.min(hi, Math.max(lo, Math.round(Number.isFinite(value) ? value : lo)));

export const SPLIT_LABELS: Record<GroupDimmerSplit, string> = {
  odd_even: 'Odd / even',
  left_right: 'Left / right',
  inside_outside: 'Inside / outside',
};

export const GROUP_DIMMER_POLL_MS = 2000;

const ORDER_LABELS: Record<GroupDimmerOrderMode, string> = {
  selection: 'As selected',
  reverse: 'Reverse',
  left_to_right: 'Left to right',
  front_to_back: 'Front to back',
  centre_out: 'Centre out',
  shuffle: 'Shuffle',
};

// Group dimmer effects on one group: D1 beat bump, D2 odd/even (sides
// alternate, A on beats 1 and 3, B on 2 and 4, split by selection order) and
// D3 chase (steps through the selection order on the beat) and D4 wave (a
// shape on intensity, rolled across the selection order by a phase spread). A configure and
// observe card: the show runs itself, so there are no hit or flash buttons.
// Shows what is running and the order the group is walked in, each fixture
// tagged with its side or its chase step. The previs shows the effect itself,
// from the same frames the console gets.
export default function GroupDimmerPanel() {
  const [status, setStatus] = useState<GroupDimmerStatus | null>(null);
  const [group, setGroup] = useState('');
  const [effect, setEffect] = useState<GroupDimmerEffectName>('beat_bump');
  const [split, setSplit] = useState<GroupDimmerSplit>('odd_even');
  const [decayMs, setDecayMs] = useState(180);
  const [downbeatOnly, setDownbeatOnly] = useState(false);
  const [orderMode, setOrderMode] = useState<GroupDimmerOrderMode>('selection');
  const [direction, setDirection] = useState<GroupDimmerDirection>('forward');
  const [speed, setSpeed] = useState<GroupDimmerSpeed>(1);
  const [width, setWidth] = useState(1);
  const [fade, setFade] = useState(0);
  const [blocks, setBlocks] = useState(1);
  const [wings, setWings] = useState(1);
  const [shape, setShape] = useState<GroupDimmerShape>('sine');
  const [cycle, setCycle] = useState<GroupDimmerCycle>(1);
  const [spread, setSpread] = useState(360);
  const [duty, setDuty] = useState(0.25);
  const [waveGroups, setWaveGroups] = useState(0);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(
    () =>
      groupDimmerApi
        .status()
        .then((s) => {
          setStatus(s);
          setError(null);
        })
        .catch(() => setError('Engine not reachable')),
    [],
  );

  useEffect(() => {
    void refresh();
    const timer = window.setInterval(refresh, GROUP_DIMMER_POLL_MS);
    return () => window.clearInterval(timer);
  }, [refresh]);

  const groups = Object.keys(status?.groups ?? {});
  const chosen = group || groups[0] || '';
  const running = status?.effects.find((e) => e.group === chosen);

  const act = (call: Promise<unknown>) =>
    call.then(refresh).catch((e) => setError(e?.response?.data?.detail ?? 'Request failed'));

  const isChase = effect === 'chase';
  const isWave = effect === 'wave';
  const waveDirection = WAVE_DIRECTIONS.includes(direction) ? direction : 'forward';
  const start = () =>
    act(
      groupDimmerApi.start(
        isChase
          ? { group: chosen, effect, order_mode: orderMode, direction, speed_beats: speed, width, fade, blocks, wings }
          : isWave
            ? {
                group: chosen,
                effect,
                order_mode: orderMode,
                direction: waveDirection,
                shape,
                cycle_beats: cycle,
                spread_deg: spread,
                ...(shape === 'pulse' ? { duty } : {}),
                groups: waveGroups,
                blocks,
                wings,
              }
            : {
              group: chosen,
              effect,
              decay_ms: decayMs,
              downbeat_only: downbeatOnly,
              order_mode: orderMode,
              ...(effect === 'odd_even' ? { split } : {}),
            },
      ),
    );

  const runningName = running
    ? running.effect === 'wave'
      ? `${SHAPE_LABELS[running.shape ?? 'sine'].toLowerCase()} wave (${DIRECTION_LABELS[running.direction ?? 'forward'].toLowerCase()})`
      : running.effect === 'chase'
      ? `chase (${DIRECTION_LABELS[running.direction ?? 'forward'].toLowerCase()})`
      : running.effect === 'odd_even'
        ? `odd/even (${SPLIT_LABELS[running.split ?? 'odd_even'].toLowerCase()})`
        : 'beat bump'
    : '';
  const sideOf = (id: string) => (running?.sides?.a.includes(id) ? 'A' : running?.sides?.b.includes(id) ? 'B' : null);
  const verb = isChase ? 'chase' : isWave ? 'wave' : effect === 'odd_even' ? 'odd/even' : 'beat bump';

  const waveDetail = (r: NonNullable<typeof running>) => {
    const parts = [`one cycle per ${beatsLabel(r.cycle_beats ?? 1)}`, `spread ${r.spread_deg ?? 360}°`];
    if (r.shape === 'pulse') parts.push(`duty ${Math.round((r.duty ?? 0.25) * 100)}%`);
    if ((r.groups ?? 0) > 1) parts.push(`groups of ${r.groups}`);
    if ((r.blocks ?? 1) > 1) parts.push(`blocks of ${r.blocks}`);
    if ((r.wings ?? 1) > 1) parts.push(`${r.wings} wings`);
    if ((r.flash_limit_multiplier ?? 1) > 1 && r.cycle_beats_in_use) {
      parts.push(`cycles every ${beatsLabel(r.cycle_beats_in_use)} (${flashLimitWhy(r.flash_limit_curves)})`);
    } else if (r.flash_limit_multiplier === null) {
      parts.push(`held dark: no cycle fits the ${flashLimitWhy(r.flash_limit_curves)}`);
    }
    parts.push(...phaseParts(r));
    return `, ${parts.join(', ')}`;
  };

  const chaseDetail = (r: NonNullable<typeof running>) => {
    const parts = [`${beatsLabel(r.speed_beats ?? 1)} per step`, `width ${r.width ?? 1}`];
    if (r.fade) parts.push(`fade ${Math.round(r.fade * 100)}% of a step`);
    if ((r.blocks ?? 1) > 1) parts.push(`blocks of ${r.blocks}`);
    if ((r.wings ?? 1) > 1) parts.push(`${r.wings} wings`);
    if ((r.flash_limit_multiplier ?? 1) > 1 && r.step_beats_in_use) {
      parts.push(`steps every ${beatsLabel(r.step_beats_in_use)} (${flashLimitWhy(r.flash_limit_curves)})`);
    } else if (r.flash_limit_multiplier === null) {
      parts.push(`held dark: no step fits the ${flashLimitWhy(r.flash_limit_curves)}`);
    }
    parts.push(...phaseParts(r));
    return `, ${parts.join(', ')}`;
  };

  return (
    <Box component="div" sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
      <AutoDimmerStatusView auto={status?.auto} onToggle={(enabled) => act(groupDimmerApi.setAuto(enabled))} />
      <DimmerLayerMixView mix={status?.mix} />
      <MoveLinkStatusView status={status?.move_link} />
      <SmartHitsStatusView status={status?.hits} />
      <BuskingStatusView status={status?.busking} />
      <PaletteCapView cap={status?.busking?.palettes?.cap} onChange={(cap) => act(palettesApi.set({ cap }))} />
      <ColourSourceView source={status?.busking?.palettes?.source} onChange={(body) => act(palettesApi.set(body))} />
      <Box component="div" sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
        <TextField select size="small" label="Group" value={chosen} onChange={(e) => setGroup(e.target.value)} sx={{ minWidth: 140 }}>
          {groups.map((name) => (
            <MenuItem key={name} value={name}>
              {name}
            </MenuItem>
          ))}
        </TextField>
        <TextField select size="small" label="Effect" value={effect} onChange={(e) => setEffect(e.target.value as GroupDimmerEffectName)} sx={{ minWidth: 130 }}>
          {(Object.keys(EFFECT_LABELS) as GroupDimmerEffectName[]).map((name) => (
            <MenuItem key={name} value={name}>
              {EFFECT_LABELS[name]}
            </MenuItem>
          ))}
        </TextField>
        {effect === 'odd_even' && (
          <TextField select size="small" label="Split" value={split} onChange={(e) => setSplit(e.target.value as GroupDimmerSplit)} sx={{ minWidth: 150 }}>
            {(Object.keys(SPLIT_LABELS) as GroupDimmerSplit[]).map((name) => (
              <MenuItem key={name} value={name}>
                {SPLIT_LABELS[name]}
              </MenuItem>
            ))}
          </TextField>
        )}
        {isWave ? (
          <>
            <TextField select size="small" label="Shape" value={shape} onChange={(e) => setShape(e.target.value as GroupDimmerShape)} sx={{ minWidth: 140 }}>
              {(Object.keys(SHAPE_LABELS) as GroupDimmerShape[]).map((name) => (
                <MenuItem key={name} value={name}>
                  {SHAPE_LABELS[name]}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              size="small"
              label="Speed"
              value={String(cycle)}
              onChange={(e) => setCycle(Number(e.target.value) as GroupDimmerCycle)}
              sx={{ minWidth: 120 }}
              title="Beats per cycle: the wave follows the tempo"
            >
              {CYCLE_ORDER.map((beats) => (
                <MenuItem key={beats} value={beats}>
                  {SPEED_LABELS[beats]}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              size="small"
              type="number"
              label="Phase spread °"
              value={spread}
              onChange={(e) => setSpread(Math.min(3600, Math.max(0, Number(e.target.value) || 0)))}
              inputProps={{ min: 0, max: 3600, step: 15 }}
              sx={{ width: 120 }}
              title="Phase across the fixtures in order: 360 rolls the wave once across them, 0 moves them together"
            />
            {shape === 'pulse' && (
              <TextField
                size="small"
                type="number"
                label="Duty"
                value={duty}
                onChange={(e) => setDuty(Math.min(0.95, Math.max(0.05, Number(e.target.value) || 0.05)))}
                inputProps={{ min: 0.05, max: 0.95, step: 0.05 }}
                sx={{ width: 80 }}
                title="Lit part of each cycle"
              />
            )}
            <TextField select size="small" label="Direction" value={waveDirection} onChange={(e) => setDirection(e.target.value as GroupDimmerDirection)} sx={{ minWidth: 130 }}>
              {WAVE_DIRECTIONS.map((name) => (
                <MenuItem key={name} value={name}>
                  {DIRECTION_LABELS[name]}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              size="small"
              type="number"
              label="Groups"
              value={waveGroups}
              onChange={(e) => setWaveGroups(clampInt(Number(e.target.value), 0, 64))}
              inputProps={{ min: 0, max: 64, step: 1 }}
              sx={{ width: 80 }}
              title="Repeat the spread every this many fixtures; 0 is off"
            />
            <TextField
              size="small"
              type="number"
              label="Blocks"
              value={blocks}
              onChange={(e) => setBlocks(clampInt(Number(e.target.value), 1, 64))}
              inputProps={{ min: 1, max: 64, step: 1 }}
              sx={{ width: 80 }}
              title="Adjacent fixtures that share one phase"
            />
            <TextField
              size="small"
              type="number"
              label="Wings"
              value={wings}
              onChange={(e) => setWings(clampInt(Number(e.target.value), 1, 16))}
              inputProps={{ min: 1, max: 16, step: 1 }}
              sx={{ width: 80 }}
              title="Mirrored parts that run together"
            />
          </>
        ) : isChase ? (
          <>
            <TextField select size="small" label="Direction" value={direction} onChange={(e) => setDirection(e.target.value as GroupDimmerDirection)} sx={{ minWidth: 150 }}>
              {(Object.keys(DIRECTION_LABELS) as GroupDimmerDirection[]).map((name) => (
                <MenuItem key={name} value={name}>
                  {DIRECTION_LABELS[name]}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              select
              size="small"
              label="Speed"
              value={String(speed)}
              onChange={(e) => setSpeed(Number(e.target.value) as GroupDimmerSpeed)}
              sx={{ minWidth: 120 }}
              title="Beats per step: the chase follows the tempo"
            >
              {SPEED_ORDER.map((beats) => (
                <MenuItem key={beats} value={beats}>
                  {SPEED_LABELS[beats]}
                </MenuItem>
              ))}
            </TextField>
            <TextField
              size="small"
              type="number"
              label="Width"
              value={width}
              onChange={(e) => setWidth(clampInt(Number(e.target.value), 1, 64))}
              inputProps={{ min: 1, max: 64, step: 1 }}
              sx={{ width: 80 }}
              title="How many steps are lit at once"
            />
            <TextField
              size="small"
              type="number"
              label="Fade"
              value={fade}
              onChange={(e) => setFade(Math.min(1, Math.max(0, Number(e.target.value) || 0)))}
              inputProps={{ min: 0, max: 1, step: 0.05 }}
              sx={{ width: 80 }}
              title="Fraction of a step a change takes; 0 snaps"
            />
            <TextField
              size="small"
              type="number"
              label="Blocks"
              value={blocks}
              onChange={(e) => setBlocks(clampInt(Number(e.target.value), 1, 64))}
              inputProps={{ min: 1, max: 64, step: 1 }}
              sx={{ width: 80 }}
              title="Adjacent fixtures that step as one"
            />
            <TextField
              size="small"
              type="number"
              label="Wings"
              value={wings}
              onChange={(e) => setWings(clampInt(Number(e.target.value), 1, 16))}
              inputProps={{ min: 1, max: 16, step: 1 }}
              sx={{ width: 80 }}
              title="Mirrored parts that run together"
            />
          </>
        ) : (
          <TextField
            size="small"
            type="number"
            label="Decay ms"
            value={decayMs}
            onChange={(e) => setDecayMs(Number(e.target.value))}
            inputProps={{ min: 30, max: 2000, step: 10 }}
            sx={{ width: 110 }}
          />
        )}
        <TextField select size="small" label="Order" value={orderMode} onChange={(e) => setOrderMode(e.target.value as GroupDimmerOrderMode)} sx={{ minWidth: 140 }}>
          {(Object.keys(ORDER_LABELS) as GroupDimmerOrderMode[]).map((mode) => (
            <MenuItem key={mode} value={mode}>
              {ORDER_LABELS[mode]}
            </MenuItem>
          ))}
        </TextField>
        {!isChase && !isWave && (
          <FormControlLabel
            control={<Switch checked={downbeatOnly} onChange={(e) => setDownbeatOnly(e.target.checked)} />}
            label="Downbeat only"
          />
        )}
      </Box>
      <Box component="div" sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
        <Button variant="contained" onClick={start} disabled={!chosen}>
          {running ? `Update ${verb}` : `Start ${verb}`}
        </Button>
        <Button variant="outlined" onClick={() => act(groupDimmerApi.stop(chosen))} disabled={!running}>
          Stop
        </Button>
        <Button variant="outlined" onClick={() => act(groupDimmerApi.tap())} title="Tap tempo, used when no audio arrives">
          Tap{status?.tap_bpm ? ` (${Math.round(status.tap_bpm)} BPM)` : ''}
        </Button>
      </Box>
      {running ? (
        <Box component="div" data-testid="group-dimmer-active">
          {running.effect === 'wave' ? (
            <>
              <Typography variant="body2">
                Active: {runningName} on <b>{running.group}</b>
                {waveDetail(running)}
                {running.beat_source_in_use ? ` · ${running.beat_source_in_use}` : ' · no beat yet'}
                {running.first_step_beat != null ? ' · starts on the next downbeat' : ''}
              </Typography>
              <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.5 }} aria-label="Wave phases">
                {(running.slots ?? running.order.map((id) => [id])).map((slot, i) => (
                  <Chip
                    key={slot.join('+')}
                    size="small"
                    variant="outlined"
                    label={`${slot.join(' + ')} · ${Math.round(running.slot_phase_deg?.[i] ?? 0)}°`}
                    data-phase={running.slot_phase_deg?.[i] ?? 0}
                  />
                ))}
              </Box>
            </>
          ) : running.effect === 'chase' ? (
            <>
              <Typography variant="body2">
                Active: {runningName} on <b>{running.group}</b>
                {chaseDetail(running)}
                {running.beat_source_in_use ? ` · ${running.beat_source_in_use}` : ' · no beat yet'}
                {running.first_step_beat != null ? ' · starts on the next downbeat' : ''}
              </Typography>
              <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.5 }} aria-label="Chase steps">
                {(running.slots ?? running.order.map((id) => [id])).map((slot, i) => (
                  <Chip key={slot.join('+')} size="small" variant="outlined" label={`${i + 1}. ${slot.join(' + ')}`} data-slot={i + 1} />
                ))}
              </Box>
            </>
          ) : (
          <Typography variant="body2">
            Active: {runningName} on <b>{running.group}</b>, {running.decay_ms} ms decay
            {running.sides
              ? (running.stride_beats ?? 1) <= 1 && !running.downbeat_only
                ? ', A on beats 1 and 3, B on 2 and 4'
                : `, A and B swap every ${running.stride_beats ?? 4} beats`
              : ''}
            {running.downbeat_only ? ', downbeats only' : ''}
            {running.stride_beats && running.stride_beats > (running.downbeat_only ? 4 : 1)
              ? `, every ${running.stride_beats} beats (flash limit)`
              : ''}
            {running.beat_source_in_use ? ` · ${running.beat_source_in_use}` : ' · no beat yet'}
                {running.first_step_beat != null ? ' · starts on the next downbeat' : ''}
          </Typography>
          )}
          <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.5 }} aria-label="Fixture order">
            {running.order.map((id, i) => {
              const side = sideOf(id);
              return (
                <Chip
                  key={id}
                  size="small"
                  label={`${i + 1}. ${id}`}
                  color={side === 'A' ? 'primary' : side === 'B' ? 'secondary' : 'default'}
                  title={side ? `Side ${side}` : undefined}
                  data-side={side ?? undefined}
                />
              );
            })}
          </Box>
        </Box>
      ) : (
        <Typography variant="body2" color="text.secondary">
          No dimmer effect running{status && status.effects.length ? ` on ${chosen}` : ''}.
        </Typography>
      )}
      {error && (
        <Typography role="alert" variant="body2" color="error.main">
          {error}
        </Typography>
      )}
    </Box>
  );
}
