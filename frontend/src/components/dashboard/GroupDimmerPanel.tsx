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
  type GroupDimmerEffectName,
  type GroupDimmerOrderMode,
  type GroupDimmerSplit,
  type GroupDimmerStatus,
} from '../../services/api';

export const EFFECT_LABELS: Record<GroupDimmerEffectName, string> = {
  beat_bump: 'Beat bump',
  odd_even: 'Odd / even',
};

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

// Group dimmer effects on one group: D1 beat bump and D2 odd/even (sides
// alternate, A on beats 1 and 3, B on 2 and 4, split by selection order).
// Start, stop, decay, downbeat only, order, split, tap. Shows what is running
// and the order the group is walked in, each fixture tagged with its side.
// The previs shows the effect itself, from the same frames the console gets.
export default function GroupDimmerPanel() {
  const [status, setStatus] = useState<GroupDimmerStatus | null>(null);
  const [group, setGroup] = useState('');
  const [effect, setEffect] = useState<GroupDimmerEffectName>('beat_bump');
  const [split, setSplit] = useState<GroupDimmerSplit>('odd_even');
  const [decayMs, setDecayMs] = useState(180);
  const [downbeatOnly, setDownbeatOnly] = useState(false);
  const [orderMode, setOrderMode] = useState<GroupDimmerOrderMode>('selection');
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

  const start = () =>
    act(
      groupDimmerApi.start({
        group: chosen,
        effect,
        decay_ms: decayMs,
        downbeat_only: downbeatOnly,
        order_mode: orderMode,
        ...(effect === 'odd_even' ? { split } : {}),
      }),
    );

  const runningName = running
    ? running.effect === 'odd_even'
      ? `odd/even (${SPLIT_LABELS[running.split ?? 'odd_even'].toLowerCase()})`
      : 'beat bump'
    : '';
  const sideOf = (id: string) => (running?.sides?.a.includes(id) ? 'A' : running?.sides?.b.includes(id) ? 'B' : null);
  const verb = effect === 'odd_even' ? 'odd/even' : 'beat bump';

  return (
    <Box component="div" sx={{ display: 'flex', flexDirection: 'column', gap: 1.5 }}>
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
        <TextField
          size="small"
          type="number"
          label="Decay ms"
          value={decayMs}
          onChange={(e) => setDecayMs(Number(e.target.value))}
          inputProps={{ min: 30, max: 2000, step: 10 }}
          sx={{ width: 110 }}
        />
        <TextField select size="small" label="Order" value={orderMode} onChange={(e) => setOrderMode(e.target.value as GroupDimmerOrderMode)} sx={{ minWidth: 140 }}>
          {(Object.keys(ORDER_LABELS) as GroupDimmerOrderMode[]).map((mode) => (
            <MenuItem key={mode} value={mode}>
              {ORDER_LABELS[mode]}
            </MenuItem>
          ))}
        </TextField>
        <FormControlLabel
          control={<Switch checked={downbeatOnly} onChange={(e) => setDownbeatOnly(e.target.checked)} />}
          label="Downbeat only"
        />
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
          </Typography>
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
