import { memo, useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { MouseEvent as ReactMouseEvent } from 'react';
import {
  Alert,
  Box,
  Button,
  Card,
  CardContent,
  Chip,
  FormControl,
  InputLabel,
  MenuItem,
  Select,
  ToggleButton,
  ToggleButtonGroup,
  Typography,
} from '@mui/material';
import { dmxMonitorApi } from '../../services/api';
import { dmxWebSocket } from '../../services/websocket';
import {
  COLUMNS,
  SLOTS,
  describeChannel,
  fixtureTint,
  formatValue,
  valueShade,
  type MonitorFrame,
  type MonitorPatch,
  type MonitorSnapshot,
  type MonitorUniverseRow,
  type ValueFormat,
} from '../../utils/dmxMonitor';

const EMPTY_VALUES: number[] = new Array(SLOTS).fill(0);

interface CellProps {
  channel: number;
  value: number;
  format: ValueFormat;
  tint: string | null;
  patched: boolean;
  faded: boolean;
  blockStart: boolean;
  conflict: boolean;
  selected: boolean;
}

// One channel. Memoised on primitives only, so a 10 Hz frame re-renders just
// the cells whose value changed. Mouse handling is delegated to the grid.
const Cell = memo(function Cell({
  channel, value, format, tint, patched, faded, blockStart, conflict, selected,
}: CellProps) {
  return (
    <div
      data-channel={channel}
      data-testid={`dmx-cell-${channel}`}
      data-patched={patched ? 'true' : 'false'}
      style={{
        position: 'relative',
        height: 26,
        fontSize: 10,
        lineHeight: '26px',
        textAlign: 'center',
        fontFamily: 'monospace',
        cursor: 'pointer',
        background: valueShade(value),
        color: value > 160 ? '#111' : '#eee',
        opacity: faded ? 0.22 : patched ? 1 : 0.45,
        borderTop: tint ? `3px solid ${tint}` : '3px solid transparent',
        borderLeft: blockStart && tint ? `2px solid ${tint}` : '1px solid rgba(255,255,255,0.06)',
        outline: selected ? '2px solid #fff' : conflict ? '2px solid #f44336' : undefined,
        outlineOffset: -2,
        boxSizing: 'border-box',
      }}
    >
      {formatValue(value, format)}
    </div>
  );
});

export default function DmxMonitor() {
  const [universes, setUniverses] = useState<MonitorUniverseRow[]>([]);
  const [universe, setUniverse] = useState<number>(0);
  const [values, setValues] = useState<number[]>(EMPTY_VALUES);
  const [patch, setPatch] = useState<MonitorPatch | null>(null);
  const [meta, setMeta] = useState<Pick<MonitorFrame, 'fps' | 'live' | 'sent' | 'frame_count' | 'last_send_time'>>({
    fps: 0, live: false, sent: false, frame_count: 0, last_send_time: null,
  });
  const [status, setStatus] = useState<Pick<MonitorSnapshot, 'blackout' | 'grand_master' | 'rig_held_off_wire' | 'connected'> | null>(null);
  const [format, setFormat] = useState<ValueFormat>('decimal');
  const [frozen, setFrozen] = useState(false);
  const [filter, setFilter] = useState<number | ''>('');
  const [hovered, setHovered] = useState<number | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);

  // Read inside the websocket handler without re-subscribing on every toggle.
  const frozenRef = useRef(frozen);
  frozenRef.current = frozen;
  const universeRef = useRef(universe);
  universeRef.current = universe;

  const applyFrame = useCallback((frame: MonitorFrame) => {
    if (frozenRef.current || frame.universe !== universeRef.current) return;
    if (Array.isArray(frame.values) && frame.values.length === SLOTS) setValues(frame.values);
    setMeta({
      fps: frame.fps, live: frame.live, sent: frame.sent,
      frame_count: frame.frame_count, last_send_time: frame.last_send_time,
    });
  }, []);

  // Universe list, once.
  useEffect(() => {
    let cancelled = false;
    dmxMonitorApi
      .universes()
      .then((list) => {
        if (cancelled) return;
        setUniverses(list.universes);
        const first = list.universes.find((u) => u.live) ?? list.universes.find((u) => u.patched);
        if (first && !list.universes.some((u) => u.universe === universeRef.current)) {
          setUniverse(first.universe);
        }
      })
      .catch(() => {
        if (!cancelled) setError('Could not list universes.');
      });
    return () => {
      cancelled = true;
    };
  }, []);

  // Values and patch map for the chosen universe.
  const loadSnapshot = useCallback((target: number) => {
    return dmxMonitorApi
      .get(target)
      .then((snap) => {
        if (target !== universeRef.current) return;
        setPatch(snap.patch);
        setStatus({
          blackout: snap.blackout, grand_master: snap.grand_master,
          rig_held_off_wire: snap.rig_held_off_wire, connected: snap.connected,
        });
        setError(null);
        if (!frozenRef.current) {
          setValues(snap.values?.length === SLOTS ? snap.values : EMPTY_VALUES);
          setMeta({
            fps: snap.fps, live: snap.live, sent: snap.sent,
            frame_count: snap.frame_count, last_send_time: snap.last_send_time,
          });
        }
      })
      .catch(() => setError('Could not read the DMX monitor.'));
  }, []);

  useEffect(() => {
    setFilter('');
    setSelected(null);
    void loadSnapshot(universe);
  }, [universe, loadSnapshot]);

  // The patch, blackout and grand master change rarely; re-read them every few
  // seconds rather than pushing them with every frame.
  useEffect(() => {
    if (frozen) return undefined;
    const id = setInterval(() => void loadSnapshot(universe), 5000);
    return () => clearInterval(id);
  }, [universe, frozen, loadSnapshot]);

  // Live frames over /ws/dmx, only while this view is open.
  useEffect(() => {
    const handler = (data: unknown) => applyFrame(data as MonitorFrame);
    const subscribe = () => dmxWebSocket.send({ type: 'monitor_subscribe', universe: universeRef.current });
    dmxWebSocket.on('dmx_monitor', handler);
    // The server forgets a subscription when the socket drops; ask again.
    const offState = dmxWebSocket.onStateChange((state) => {
      if (state === 'connected') subscribe();
    });
    if (dmxWebSocket.isConnected) {
      subscribe();
    } else {
      dmxWebSocket.connect().catch(() => {
        // The state listener subscribes once a retry gets through.
      });
    }
    return () => {
      offState();
      dmxWebSocket.off('dmx_monitor', handler);
      // Unsubscribe, but leave the shared socket alone: disconnecting it mid-
      // connect (a remount, StrictMode) would leave it closed for good.
      if (dmxWebSocket.isConnected) dmxWebSocket.send({ type: 'monitor_unsubscribe' });
    };
  }, [applyFrame]);

  // Switching universe re-subscribes the open socket.
  useEffect(() => {
    if (dmxWebSocket.isConnected) dmxWebSocket.send({ type: 'monitor_subscribe', universe });
  }, [universe]);

  const cellFromEvent = (event: ReactMouseEvent<HTMLDivElement>): number | null => {
    const target = (event.target as HTMLElement).closest('[data-channel]') as HTMLElement | null;
    const channel = target ? Number(target.dataset.channel) : NaN;
    return Number.isFinite(channel) ? channel : null;
  };

  const tints = useMemo(
    () => (patch?.fixtures ?? []).map((f) => fixtureTint(f.index)),
    [patch],
  );
  const conflicts = useMemo(() => new Set(patch?.conflicts ?? []), [patch]);

  const universeOptions = useMemo(() => {
    const rows = [...universes];
    if (!rows.some((u) => u.universe === universe)) {
      rows.push({
        universe, patched: false, fixtures: 0, sent: false, live: false,
        fps: 0, last_send_time: null, driven: false,
      });
    }
    return rows.sort((a, b) => a.universe - b.universe);
  }, [universes, universe]);

  const info = hovered ?? selected;
  const overflowing = (patch?.fixtures ?? []).filter((f) => f.overflow);

  return (
    <Box component="div">
      <Typography variant="h4" gutterBottom>
        DMX Monitor
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        What this box is sending right now, after grand master, blackout and flash limiting.
        Read-only: nothing here changes the output.
      </Typography>

      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {status?.rig_held_off_wire && (
        <Alert severity="info" sx={{ mb: 2 }}>
          The loaded rig is held off the wire (demo). The patch below is the rig&apos;s, not what is plugged in.
        </Alert>
      )}
      {overflowing.length > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }} data-testid="dmx-overflow">
          {overflowing.map((f) => `${f.name} runs ${f.overflow_channels} channel(s) past 512`).join('; ')}.
        </Alert>
      )}
      {conflicts.size > 0 && (
        <Alert severity="warning" sx={{ mb: 2 }}>
          {conflicts.size} channel(s) patched to more than one fixture (outlined red).
        </Alert>
      )}

      <Card>
        <CardContent>
          <Box component="div" sx={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 2, mb: 2 }}>
            <FormControl size="small" sx={{ minWidth: 160 }}>
              <InputLabel id="dmx-monitor-universe">Universe</InputLabel>
              <Select
                labelId="dmx-monitor-universe"
                label="Universe"
                value={universe}
                onChange={(e) => setUniverse(Number(e.target.value))}
                inputProps={{ 'data-testid': 'dmx-universe-select' }}
              >
                {universeOptions.map((row) => (
                  <MenuItem key={row.universe} value={row.universe}>
                    {`Universe ${row.universe}`}
                    {row.patched ? ` · ${row.fixtures} fixtures` : ''}
                    {row.live ? ' · live' : row.sent ? ' · idle' : ''}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel id="dmx-monitor-filter">Fixture</InputLabel>
              <Select
                labelId="dmx-monitor-filter"
                label="Fixture"
                value={filter}
                onChange={(e) => setFilter(e.target.value === '' ? '' : Number(e.target.value))}
              >
                <MenuItem value="">All fixtures</MenuItem>
                {(patch?.fixtures ?? []).map((f) => (
                  <MenuItem key={f.id} value={f.index}>
                    {`${f.name} (${f.start}-${f.end})`}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <ToggleButtonGroup
              size="small"
              exclusive
              value={format}
              onChange={(_, next) => next && setFormat(next)}
            >
              <ToggleButton value="decimal">0-255</ToggleButton>
              <ToggleButton value="percent">%</ToggleButton>
            </ToggleButtonGroup>

            <Button
              variant={frozen ? 'contained' : 'outlined'}
              color={frozen ? 'warning' : 'primary'}
              aria-pressed={frozen}
              onClick={() => setFrozen((v) => !v)}
            >
              {frozen ? 'Frozen' : 'Freeze display'}
            </Button>

            <Button variant="text" onClick={() => void loadSnapshot(universe)}>
              Refresh patch
            </Button>

            <Box component="div" sx={{ flexGrow: 1 }} />
            <Chip
              size="small"
              color={meta.live ? 'success' : 'default'}
              label={meta.live ? `${meta.fps.toFixed(1)} fps` : meta.sent ? 'not sending' : 'never sent'}
              data-testid="dmx-monitor-rate"
            />
            {status?.blackout && <Chip size="small" color="error" label="BLACKOUT" />}
            {status?.grand_master != null && status.grand_master < 1 && (
              <Chip size="small" label={`GM ${Math.round(status.grand_master * 100)}%`} />
            )}
          </Box>

          <Typography
            variant="body2"
            sx={{ mb: 1, minHeight: 20, fontFamily: 'monospace' }}
            data-testid="dmx-monitor-info"
          >
            {info != null
              ? `${describeChannel(info, patch)} = ${values[info - 1] ?? 0} (${formatValue(values[info - 1] ?? 0, 'percent')}%)`
              : 'Hover or click a channel to see who owns it.'}
          </Typography>

          <Box component="div" sx={{ display: 'flex', overflowX: 'auto' }}>
            <div style={{ display: 'grid', gridTemplateRows: `repeat(${SLOTS / COLUMNS}, 26px)`, marginRight: 4 }}>
              {Array.from({ length: SLOTS / COLUMNS }, (_, row) => (
                <div key={row} style={{ fontSize: 10, lineHeight: '26px', color: '#888', textAlign: 'right', fontFamily: 'monospace' }}>
                  {row * COLUMNS + 1}
                </div>
              ))}
            </div>
            <div
              data-testid="dmx-monitor-grid"
              style={{
                display: 'grid',
                gridTemplateColumns: `repeat(${COLUMNS}, minmax(30px, 1fr))`,
                flexGrow: 1,
                minWidth: COLUMNS * 30,
              }}
              onMouseOver={(e) => setHovered(cellFromEvent(e))}
              onMouseLeave={() => setHovered(null)}
              onClick={(e) => {
                const channel = cellFromEvent(e);
                setSelected((current) => (current === channel ? null : channel));
              }}
            >
              {values.map((value, i) => {
                const channel = i + 1;
                const cell = patch?.channels[i] ?? null;
                return (
                  <Cell
                    key={channel}
                    channel={channel}
                    value={value}
                    format={format}
                    tint={cell ? tints[cell.fixture] ?? null : null}
                    patched={!!cell}
                    faded={filter !== '' && cell?.fixture !== filter}
                    blockStart={cell?.offset === 1}
                    conflict={conflicts.has(channel)}
                    selected={selected === channel}
                  />
                );
              })}
            </div>
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
