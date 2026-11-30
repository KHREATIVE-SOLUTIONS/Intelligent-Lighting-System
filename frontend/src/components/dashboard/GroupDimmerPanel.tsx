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
  type GroupDimmerOrderMode,
  type GroupDimmerStatus,
} from '../../services/api';

export const GROUP_DIMMER_POLL_MS = 2000;

const ORDER_LABELS: Record<GroupDimmerOrderMode, string> = {
  selection: 'As selected',
  reverse: 'Reverse',
  left_to_right: 'Left to right',
  front_to_back: 'Front to back',
  centre_out: 'Centre out',
  shuffle: 'Shuffle',
};

// D1 beat bump on one group: start, stop, decay, downbeat only, order, tap.
// Shows what is running and the order the group is walked in. The previs
// shows the bump itself, from the same frames the console gets.
export default function GroupDimmerPanel() {
  const [status, setStatus] = useState<GroupDimmerStatus | null>(null);
  const [group, setGroup] = useState('');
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
    act(groupDimmerApi.start({ group: chosen, effect: 'beat_bump', decay_ms: decayMs, downbeat_only: downbeatOnly, order_mode: orderMode }));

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
          {running ? 'Update bump' : 'Start beat bump'}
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
            Active: beat bump on <b>{running.group}</b>, {running.decay_ms} ms decay
            {running.downbeat_only ? ', downbeats only' : ''}
            {running.stride_beats && running.stride_beats > (running.downbeat_only ? 4 : 1)
              ? `, every ${running.stride_beats} beats (flash limit)`
              : ''}
            {running.beat_source_in_use ? ` · ${running.beat_source_in_use}` : ' · no beat yet'}
          </Typography>
          <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap', mt: 0.5 }} aria-label="Fixture order">
            {running.order.map((id, i) => (
              <Chip key={id} size="small" label={`${i + 1}. ${id}`} />
            ))}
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
