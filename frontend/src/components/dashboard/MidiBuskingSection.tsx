import { useCallback, useEffect, useState } from 'react';
import {
  Box,
  Button,
  FormControl,
  FormControlLabel,
  IconButton,
  InputLabel,
  MenuItem,
  Select,
  Switch,
  Typography,
} from '@mui/material';
import { Delete as DeleteIcon, Tune as MidiIcon } from '@mui/icons-material';
import {
  midiBuskingApi,
  type BuskingGroup,
  type BuskingSwatch,
  type MidiBuskingAction,
  type MidiBuskingMapping,
  type MidiBuskingParams,
  type MidiBuskingStatus,
} from '../../services/api';

export const MIDI_POLL_MS = 1000;
// Faster while a learn waits, so the binding shows up at once.
export const MIDI_LEARN_POLL_MS = 250;
// The activity dot stays lit this long after a message (about one poll).
export const MIDI_ACTIVITY_MS = 1500;

// The port picker's value for "no MIDI input chosen".
const NO_PORT = '';

const LABELS: Record<MidiBuskingAction, string> = {
  grandmaster: 'Grand master',
  blackout: 'Blackout',
  freeze: 'Freeze',
  flash: 'Flash',
  strobe: 'Strobe',
  colour: 'Colour',
  colour_clear: 'Clear colour',
  reset_all: 'Reset all',
};

// The controls Learn is offered for, in panel order. Colour pads are per swatch.
const LEARNABLE: MidiBuskingAction[] = ['grandmaster', 'blackout', 'freeze', 'flash', 'strobe', 'colour_clear', 'reset_all'];
const GROUPED: MidiBuskingAction[] = ['flash', 'strobe', 'colour'];

export function describeMapping(m: MidiBuskingMapping, groups: BuskingGroup[], palette: BuskingSwatch[]): string {
  let what: string = LABELS[m.action] ?? m.action;
  if (m.action === 'colour' && m.params.name) {
    what = palette.find((s) => s.name === m.params.name)?.label ?? m.params.name;
  }
  if (m.params.group) {
    what += ` (${groups.find((g) => g.id === m.params.group)?.name ?? m.params.group})`;
  }
  return what;
}

export function describeControl(m: Pick<MidiBuskingMapping, 'channel' | 'type' | 'number'>): string {
  return `Ch ${m.channel} ${m.type === 'cc' ? 'CC' : 'note'} ${m.number}`;
}

export function describeMidiStatus(s: MidiBuskingStatus | null): string {
  if (!s) return 'MIDI controller: not reachable';
  if (!s.available) return s.error || 'MIDI is not installed on this computer';
  if (!s.port) return 'Pick the controller under MIDI setup';
  if (!s.enabled) return `${s.port}: off`;
  if (s.error) return s.error;
  if (!s.connected) return `Opening ${s.port}`;
  return `${s.opened ?? s.port}${s.shared_with_clock ? ' (shared with MIDI clock)' : ''}`;
}

interface Props {
  /** The panel's chosen group: what Learn binds flash, strobe and colour pads to. */
  group: string;
  groups: BuskingGroup[];
  palette: BuskingSwatch[];
}

/**
 * The MIDI controller side of the busking panel. Receive only: nothing is
 * ever sent to the controller, so pads do not light.
 *
 * The status line and activity dot are always shown. Port, Learn and the
 * mapping list are under "MIDI setup", which starts closed, so the busking
 * buttons stay the only ones named Blackout, Freeze and so on.
 */
export default function MidiBuskingSection({ group, groups, palette }: Props) {
  const [status, setStatus] = useState<MidiBuskingStatus | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const take = useCallback((next: MidiBuskingStatus | null | undefined) => {
    if (!next || typeof next !== 'object' || !next.learn) return;
    setStatus(next);
    setError(null);
  }, []);

  const send = useCallback(
    (action: Promise<MidiBuskingStatus>, failure: string) => action.then(take).catch(() => setError(failure)),
    [take]
  );

  const learning = status?.learn.learning ?? false;
  useEffect(() => {
    const refresh = () =>
      midiBuskingApi
        .get()
        .then(take)
        .catch(() => setStatus(null));
    void refresh();
    const timer = window.setInterval(refresh, learning ? MIDI_LEARN_POLL_MS : MIDI_POLL_MS);
    return () => window.clearInterval(timer);
  }, [take, learning]);

  const age = status?.activity.last_age_ms;
  const active = typeof age === 'number' && age < MIDI_ACTIVITY_MS;
  const params = (action: MidiBuskingAction, extra: MidiBuskingParams = {}): MidiBuskingParams =>
    GROUPED.includes(action) && group !== 'all' ? { ...extra, group } : extra;

  const waitingFor = (action: MidiBuskingAction, name?: string) =>
    learning && status?.learn.action === action && (action !== 'colour' || status?.learn.params?.name === name);

  const learnButton = (action: MidiBuskingAction, label: string, name?: string) => {
    const waiting = waitingFor(action, name);
    return (
      <Button
        key={`${action}-${name ?? ''}`}
        size="small"
        variant={waiting ? 'contained' : 'outlined'}
        color={waiting ? 'warning' : 'primary'}
        data-testid={`midi-learn-${action}${name ? `-${name}` : ''}`}
        aria-label={`MIDI learn ${label}`}
        onClick={() =>
          waiting
            ? void send(midiBuskingApi.cancelLearn(), 'Could not cancel learn')
            : void send(midiBuskingApi.learn(action, params(action, name ? { name } : {})), 'Learn failed')
        }
        title={
          action === 'grandmaster' ? 'Click, then move a fader or knob' : 'Click, then press a pad or button'
        }
      >
        {waiting ? 'Waiting for MIDI…' : label}
      </Button>
    );
  };

  const ports = status?.ports ?? [];
  const port = status?.port ?? NO_PORT;
  const portOptions = port && !ports.includes(port) ? [port, ...ports] : ports;
  const learned = status?.learn.learned;

  return (
    <Box component="div" sx={{ mt: 2, pt: 1.5, borderTop: 1, borderColor: 'divider' }} data-testid="midi-busking">
      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        <MidiIcon fontSize="small" color="action" />
        <Typography variant="subtitle2" color="text.secondary">
          MIDI
        </Typography>
        <Box
          component="span"
          data-testid="midi-activity"
          data-active={active ? 'true' : 'false'}
          title={
            status?.activity.last
              ? `Last: ${describeControl(status.activity.last)} value ${status.activity.last.value}`
              : 'Nothing received yet'
          }
          sx={{
            width: 10,
            height: 10,
            borderRadius: '50%',
            bgcolor: active ? 'success.main' : 'action.disabled',
            boxShadow: active ? 2 : 0,
          }}
        />
        <Typography variant="body2" color={status?.error ? 'warning.main' : 'text.secondary'} data-testid="midi-status">
          {describeMidiStatus(status)}
        </Typography>
        <Box component="div" sx={{ flex: 1 }} />
        <FormControlLabel
          control={
            <Switch
              size="small"
              checked={status?.enabled ?? false}
              disabled={!status}
              onChange={(_, checked) => void send(midiBuskingApi.setEnabled(checked), 'Could not switch MIDI')}
              inputProps={{ 'aria-label': 'MIDI controller on' }}
            />
          }
          label="On"
        />
        <Button size="small" onClick={() => setOpen((o) => !o)} aria-expanded={open} data-testid="midi-setup-toggle">
          {open ? 'Close MIDI setup' : 'MIDI setup'}
        </Button>
      </Box>

      {open && (
        <Box component="div" sx={{ mt: 1.5, display: 'flex', flexDirection: 'column', gap: 1.5 }}>
          {status?.available && (
            <FormControl size="small" sx={{ maxWidth: 320 }}>
              <InputLabel id="midi-busking-port-label">Controller input</InputLabel>
              <Select
                labelId="midi-busking-port-label"
                value={port}
                label="Controller input"
                data-testid="midi-port"
                onChange={(event) =>
                  void send(midiBuskingApi.setPort((event.target.value as string) || null), 'Could not change the input')
                }
              >
                <MenuItem value={NO_PORT}>
                  <em>None</em>
                </MenuItem>
                {portOptions.map((p) => (
                  <MenuItem key={p} value={p}>
                    {ports.includes(p) ? p : `${p} (not connected)`}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>
          )}

          <Typography variant="body2" color="text.secondary">
            Learn: click a control here, then press the pad or move the fader. Flash, strobe and colour pads
            {group === 'all' ? ' work on the whole rig' : ` bind to the group ${groups.find((g) => g.id === group)?.name ?? group}`}.
            Listens only: nothing is sent to the controller.
          </Typography>
          <Box component="div" sx={{ display: 'flex', gap: 1, flexWrap: 'wrap' }}>
            {LEARNABLE.map((action) => learnButton(action, LABELS[action]))}
          </Box>
          <Box component="div" sx={{ display: 'flex', gap: 1, flexWrap: 'wrap', alignItems: 'center' }}>
            <Typography variant="body2" color="text.secondary">
              Colour pads
            </Typography>
            {palette.map((s) => learnButton('colour', s.label, s.name))}
          </Box>
          {learned && !learning && (
            <Typography variant="body2" color="success.main" data-testid="midi-learned">
              Learned {describeControl(learned)}: {describeMapping(learned, groups, palette)}
            </Typography>
          )}

          <Box component="div" data-testid="midi-mappings">
            {(status?.mappings ?? []).length === 0 ? (
              <Typography variant="body2" color="text.secondary">
                No controls mapped yet.
              </Typography>
            ) : (
              (status?.mappings ?? []).map((m) => (
                <Box
                  component="div"
                  key={`${m.channel}-${m.type}-${m.number}`}
                  data-testid="midi-mapping"
                  sx={{ display: 'flex', alignItems: 'center', gap: 1 }}
                >
                  <Typography variant="body2" sx={{ minWidth: 130, fontFamily: 'monospace' }}>
                    {describeControl(m)}
                  </Typography>
                  <Typography variant="body2" sx={{ flex: 1 }}>
                    {describeMapping(m, groups, palette)}
                  </Typography>
                  <IconButton
                    size="small"
                    aria-label={`Remove mapping ${describeControl(m)}`}
                    onClick={() => void send(midiBuskingApi.remove(m), 'Could not remove the mapping')}
                  >
                    <DeleteIcon fontSize="small" />
                  </IconButton>
                </Box>
              ))
            )}
          </Box>
        </Box>
      )}

      {error && (
        <Typography role="alert" variant="body2" color="error.main" sx={{ mt: 1 }}>
          {error}
        </Typography>
      )}
    </Box>
  );
}
