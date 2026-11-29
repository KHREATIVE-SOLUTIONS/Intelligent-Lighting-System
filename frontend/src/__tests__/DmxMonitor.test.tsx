import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import DmxMonitor from '../components/dmx/DmxMonitor';
import { dmxMonitorApi } from '../services/api';
import { dmxWebSocket } from '../services/websocket';
import type { MonitorPatch, MonitorSnapshot } from '../utils/dmxMonitor';

vi.mock('../services/api', () => ({
  dmxMonitorApi: {
    universes: vi.fn(),
    get: vi.fn(),
  },
}));

// A stand-in for the shared /ws/dmx socket: records what was sent and lets a
// test push a frame as the server would.
vi.mock('../services/websocket', () => {
  const handlers = new Map<string, Set<(data: unknown) => void>>();
  return {
    dmxWebSocket: {
      isConnected: true,
      sent: [] as unknown[],
      on: vi.fn((type: string, handler: (data: unknown) => void) => {
        if (!handlers.has(type)) handlers.set(type, new Set());
        handlers.get(type)!.add(handler);
      }),
      off: vi.fn((type: string, handler: (data: unknown) => void) => {
        handlers.get(type)?.delete(handler);
      }),
      send: vi.fn(),
      connect: vi.fn(() => Promise.resolve()),
      disconnect: vi.fn(),
      onStateChange: vi.fn(() => () => {}),
      emit: (type: string, data: unknown) => handlers.get(type)?.forEach((h) => h(data)),
    },
  };
});

const api = vi.mocked(dmxMonitorApi);
const ws = dmxWebSocket as unknown as {
  send: ReturnType<typeof vi.fn>;
  disconnect: ReturnType<typeof vi.fn>;
  emit: (type: string, data: unknown) => void;
};
const flush = () => act(async () => {});

function patchFor(universe: number): MonitorPatch {
  const channels: MonitorPatch['channels'] = new Array(512).fill(null);
  if (universe === 0) {
    channels[0] = { fixture: 0, attribute: 'Pan', key: 'pan', offset: 1 };
    channels[1] = { fixture: 0, attribute: 'Tilt', key: 'tilt', offset: 2 };
    channels[2] = { fixture: 0, attribute: 'Dimmer', key: 'dimmer', offset: 3 };
    return {
      fixtures: [{
        index: 0, id: 'rf1', name: 'Spot 1', fixture_type: 'mover', mode: '16ch', profile: 'Acme Spot',
        start: 1, end: 3, span: 3, overflow: false, overflow_channels: 0,
      }],
      channels, conflicts: [], patched_channels: 3,
    };
  }
  channels[510] = { fixture: 0, attribute: 'Red', key: 'red', offset: 1 };
  channels[511] = { fixture: 0, attribute: 'Green', key: 'green', offset: 2 };
  return {
    fixtures: [{
      index: 0, id: 'rf9', name: 'Edge Par', fixture_type: 'par', mode: '3ch', profile: null,
      start: 511, end: 512, span: 3, overflow: true, overflow_channels: 1,
    }],
    channels, conflicts: [], patched_channels: 2,
  };
}

function snapshot(universe: number, first: number[]): MonitorSnapshot {
  const values = new Array(512).fill(0);
  first.forEach((v, i) => { values[i] = v; });
  return {
    universe, sent: true, values, frame_count: 10, fps: 40, last_send_time: 1, age_seconds: 0,
    live: true, connected: true, grand_master: 1, blackout: false, rig_held_off_wire: false,
    patch: patchFor(universe),
  };
}

describe('DmxMonitor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.universes.mockResolvedValue({
      universes: [
        { universe: 0, patched: true, fixtures: 1, sent: true, live: true, fps: 40, last_send_time: 1, driven: true },
        { universe: 3, patched: true, fixtures: 1, sent: false, live: false, fps: 0, last_send_time: null, driven: false },
      ],
      connected: true,
      rig_held_off_wire: false,
    });
    api.get.mockImplementation(async (u: number) => snapshot(u, u === 0 ? [10, 128, 255] : []));
  });
  afterEach(cleanup);

  it('renders the sent values and subscribes to the universe', async () => {
    render(<DmxMonitor />);
    await flush();
    expect(screen.getByTestId('dmx-cell-1').textContent).toBe('10');
    expect(screen.getByTestId('dmx-cell-3').textContent).toBe('255');
    expect(screen.getByTestId('dmx-cell-3').getAttribute('data-patched')).toBe('true');
    expect(screen.getByTestId('dmx-cell-4').getAttribute('data-patched')).toBe('false');
    expect(screen.getAllByTestId(/^dmx-cell-/)).toHaveLength(512);
    expect(ws.send).toHaveBeenCalledWith({ type: 'monitor_subscribe', universe: 0 });
    expect(screen.getByTestId('dmx-monitor-rate').textContent).toMatch(/40\.0 fps/);
  });

  it('switches between decimal and percent', async () => {
    render(<DmxMonitor />);
    await flush();
    fireEvent.click(screen.getByRole('button', { name: '%' }));
    expect(screen.getByTestId('dmx-cell-2').textContent).toBe('50');
    expect(screen.getByTestId('dmx-cell-3').textContent).toBe('100');
    fireEvent.click(screen.getByRole('button', { name: '0-255' }));
    expect(screen.getByTestId('dmx-cell-2').textContent).toBe('128');
  });

  it('says which fixture and attribute owns a hovered channel', async () => {
    render(<DmxMonitor />);
    await flush();
    fireEvent.mouseOver(screen.getByTestId('dmx-cell-3'));
    const info = screen.getByTestId('dmx-monitor-info').textContent ?? '';
    expect(info).toContain('Spot 1');
    expect(info).toContain('Dimmer');
    expect(info).toContain('16ch');
    fireEvent.mouseOver(screen.getByTestId('dmx-cell-40'));
    expect(screen.getByTestId('dmx-monitor-info').textContent).toContain('not patched');
  });

  it('updates from pushed frames, and holds them while frozen', async () => {
    render(<DmxMonitor />);
    await flush();
    const frame = (v: number) => ({
      universe: 0, sent: true, values: [v, ...new Array(511).fill(0)], frame_count: 11,
      fps: 40, last_send_time: 2, age_seconds: 0, live: true,
    });
    act(() => ws.emit('dmx_monitor', frame(77)));
    expect(screen.getByTestId('dmx-cell-1').textContent).toBe('77');

    fireEvent.click(screen.getByRole('button', { name: /freeze display/i }));
    act(() => ws.emit('dmx_monitor', frame(200)));
    expect(screen.getByTestId('dmx-cell-1').textContent).toBe('77');

    // A frame for some other universe is never drawn here.
    fireEvent.click(screen.getByRole('button', { name: /frozen/i }));
    act(() => ws.emit('dmx_monitor', { ...frame(5), universe: 3 }));
    expect(screen.getByTestId('dmx-cell-1').textContent).toBe('77');
  });

  it('switches universe, reloads the map and re-subscribes', async () => {
    render(<DmxMonitor />);
    await flush();
    fireEvent.mouseDown(screen.getAllByRole('combobox')[0]);
    const listbox = await screen.findByRole('listbox');
    fireEvent.click(within(listbox).getByText(/Universe 3/));
    await flush();

    expect(api.get).toHaveBeenLastCalledWith(3);
    expect(ws.send).toHaveBeenCalledWith({ type: 'monitor_subscribe', universe: 3 });
    expect(screen.getByTestId('dmx-cell-1').textContent).toBe('0');
    expect(screen.getByTestId('dmx-cell-512').getAttribute('data-patched')).toBe('true');
    expect(screen.getByTestId('dmx-overflow').textContent).toContain('Edge Par');
  });

  it('unsubscribes when the view closes', async () => {
    const { unmount } = render(<DmxMonitor />);
    await flush();
    unmount();
    expect(ws.send).toHaveBeenCalledWith({ type: 'monitor_unsubscribe' });
    // The socket is shared; the view only drops its subscription.
    expect(ws.disconnect).not.toHaveBeenCalled();
  });
});
