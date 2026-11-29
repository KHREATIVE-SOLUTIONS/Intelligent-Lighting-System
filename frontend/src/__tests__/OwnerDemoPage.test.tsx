// Owner demo mode (/demo): the overlay over a full-window visualizer, F for
// fullscreen through a mocked Fullscreen API, Exit back to the page before,
// the camera tour switch, the demo track toggle, the look showcase, and the
// overlay ticking without re-rendering the 3D view. The 3D view, the socket
// and the API are stand-ins: nothing here reaches a backend or a device.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import OwnerDemoPage from '../components/demo/OwnerDemoPage';
import { demoTrackApi, dmxApi, effectsApi, lookLibraryApi, proLightingApi } from '../services/api';
import { audioWebSocket } from '../services/websocket';
import { useDMXStore } from '../stores/dmxStore';

vi.mock('../services/api', () => ({
  demoTrackApi: { getStatus: vi.fn(), start: vi.fn(), stop: vi.fn() },
  lookLibraryApi: { list: vi.fn(), hold: vi.fn(), release: vi.fn() },
  // The switches that put light on a real network. The demo must never touch them.
  dmxApi: { connect: vi.fn(), restore: vi.fn() },
  proLightingApi: { enable: vi.fn() },
  effectsApi: { start: vi.fn(), setAutoMode: vi.fn(), setLayerEnabled: vi.fn() },
}));

const visualizer = vi.hoisted(() => ({ renders: 0, loadRig: true }));

vi.mock('../services/websocket', () => ({
  audioWebSocket: { on: vi.fn(), off: vi.fn() },
}));

vi.mock('../components/rig/RigVisualizer', async () => {
  const React = await import('react');
  return {
    default: function MockRigVisualizer({ onRigLoaded, chromeless, sceneExtras }: {
      onRigLoaded?: (rig: unknown) => void; chromeless?: boolean; sceneExtras?: unknown;
    }) {
      visualizer.renders += 1;
      React.useEffect(() => {
        if (visualizer.loadRig) onRigLoaded?.({ id: 3, name: 'Main Room', venue: 'The Cellar', fixtures: [] });
      }, []);
      // The tour is a scene extra; it is not rendered here (no Canvas in jsdom).
      return React.createElement('div', {
        'data-testid': 'visualizer',
        'data-chromeless': String(chromeless),
        'data-tour': String(Boolean(sceneExtras)),
      });
    },
  };
});

const trackApi = vi.mocked(demoTrackApi);
const looks = vi.mocked(lookLibraryApi);
const socket = vi.mocked(audioWebSocket);

const LOOK_STATE = { look: 'warm_wash', look_movement: 'sweep', look_held: null, look_hold_seconds_left: 0 };

function expectNoOutputSwitched() {
  expect(dmxApi.connect).not.toHaveBeenCalled();
  expect(dmxApi.restore).not.toHaveBeenCalled();
  expect(proLightingApi.enable).not.toHaveBeenCalled();
  expect(effectsApi.start).not.toHaveBeenCalled();
  expect(effectsApi.setAutoMode).not.toHaveBeenCalled();
  expect(effectsApi.setLayerEnabled).not.toHaveBeenCalled();
}

const requestFullscreen = vi.fn();
const exitFullscreen = vi.fn();
let fullscreenElement: Element | null = null;

function renderAt(entries: string[]) {
  return render(
    <MemoryRouter initialEntries={entries} initialIndex={entries.length - 1}>
      <Routes>
        <Route path="/demo" element={<OwnerDemoPage />} />
        <Route path="/rigs" element={<div>Rigs page</div>} />
        <Route path="/" element={<div>Dashboard page</div>} />
      </Routes>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  // A test that ends with the showcase running releases its hold on unmount,
  // a microtask after the last afterEach clear: clear again here.
  vi.clearAllMocks();
  visualizer.loadRig = true;
  trackApi.getStatus.mockResolvedValue({ playing: false, available: true, feeding: 'live' });
  trackApi.start.mockResolvedValue({ status: 'started', playing: true, section: 'intro', feeding: 'demo' });
  trackApi.stop.mockResolvedValue({ status: 'stopped', playing: false, feeding: 'live' });
  looks.list.mockResolvedValue({
    ...LOOK_STATE,
    looks: [
      { name: 'warm_wash', sections: ['verse'], movement: 'sweep' },
      { name: 'fan_sweep', sections: ['chorus'], movement: 'fan' },
      { name: 'strobe_hit', sections: ['drop'], movement: 'still' },
    ],
  });
  looks.hold.mockImplementation(async (name: string) => ({ ...LOOK_STATE, status: 'held', look: name, look_held: name }));
  looks.release.mockResolvedValue({ ...LOOK_STATE, status: 'released' });
  visualizer.renders = 0;
  fullscreenElement = null;
  requestFullscreen.mockImplementation(async () => { fullscreenElement = document.documentElement; });
  exitFullscreen.mockImplementation(async () => { fullscreenElement = null; });
  Object.defineProperty(document, 'fullscreenEnabled', { configurable: true, get: () => true });
  Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => fullscreenElement });
  Object.defineProperty(document, 'exitFullscreen', { configurable: true, value: exitFullscreen });
  Object.defineProperty(document.documentElement, 'requestFullscreen', { configurable: true, value: requestFullscreen });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.clearAllMocks();
});

async function startTrack() {
  const toggle = await screen.findByRole('checkbox', { name: 'Play demo track' }) as HTMLInputElement;
  await waitFor(() => expect(toggle.disabled).toBe(false));
  fireEvent.click(toggle);
  return await screen.findByRole('checkbox', { name: 'Play demo track (Intro)' }) as HTMLInputElement;
}

const showcaseSwitch = () => screen.getByRole('checkbox', { name: 'Showcase looks' }) as HTMLInputElement;

describe('Owner demo mode', () => {
  it('draws the visualizer chromeless with the overlay over it', async () => {
    useDMXStore.getState().setSection('drop', 0.9);
    renderAt(['/demo']);

    expect(screen.getByTestId('visualizer').dataset.chromeless).toBe('true');
    expect(await screen.findByText('Main Room')).toBeTruthy();
    expect(screen.getByText('The Cellar')).toBeTruthy();
    expect(screen.getByTestId('demo-section').textContent).toBe('Drop');
    expect(screen.getByText('Press F for fullscreen, Esc to exit')).toBeTruthy();
    expect(screen.getByLabelText('Input level')).toBeTruthy();
  });

  it('shows BPM and level from the shared socket, with no socket of its own', async () => {
    renderAt(['/demo']);
    expect(socket.on).toHaveBeenCalledWith('analysis', expect.any(Function));
    const handler = socket.on.mock.calls.find(([event]) => event === 'analysis')![1];

    act(() => handler({ beat: { bpm: 127.6 }, frequency: { normalized_energy: 0.5 } }));
    await waitFor(() => expect(screen.getByTestId('demo-bpm').textContent).toBe('128 BPM'));
    expect(screen.getByLabelText('Input level').getAttribute('aria-valuenow')).toBe('50');
  });

  it('F toggles fullscreen through the Fullscreen API', async () => {
    renderAt(['/demo']);
    fireEvent.keyDown(window, { key: 'f' });
    await waitFor(() => expect(requestFullscreen).toHaveBeenCalledTimes(1));
    fireEvent.keyDown(window, { key: 'F' });
    await waitFor(() => expect(exitFullscreen).toHaveBeenCalledTimes(1));
  });

  it('leaves fullscreen alone where the browser has no Fullscreen API', async () => {
    Object.defineProperty(document, 'fullscreenEnabled', { configurable: true, get: () => false });
    renderAt(['/demo']);
    fireEvent.keyDown(window, { key: 'f' });
    await act(async () => {});
    expect(requestFullscreen).not.toHaveBeenCalled();
  });

  it('Exit goes back to the page before', async () => {
    renderAt(['/rigs', '/demo']);
    fireEvent.click(screen.getByRole('button', { name: 'Exit' }));
    expect(await screen.findByText('Rigs page')).toBeTruthy();
  });

  it('Esc goes back too, and to the dashboard when there is no page before', async () => {
    renderAt(['/demo']);
    fireEvent.keyDown(window, { key: 'Escape' });
    expect(await screen.findByText('Dashboard page')).toBeTruthy();
  });

  it('the camera tour starts on and can be switched off', async () => {
    renderAt(['/demo']);
    const tour = screen.getByRole('checkbox', { name: 'Camera tour' }) as HTMLInputElement;
    expect(tour.checked).toBe(true);
    await waitFor(() => expect(screen.getByTestId('visualizer').dataset.tour).toBe('true'));
    fireEvent.click(tour);
    expect(tour.checked).toBe(false);
    expect(screen.getByTestId('visualizer').dataset.tour).toBe('false');
  });

  it('plays the demo track, stops it, and stops it on leaving', async () => {
    renderAt(['/rigs', '/demo']);
    const toggle = await screen.findByRole('checkbox', { name: 'Play demo track' }) as HTMLInputElement;
    await waitFor(() => expect(toggle.disabled).toBe(false));

    fireEvent.click(toggle);
    await waitFor(() => expect(trackApi.start).toHaveBeenCalledTimes(1));
    const playing = await screen.findByRole('checkbox', { name: 'Play demo track (Intro)' }) as HTMLInputElement;
    expect(playing.checked).toBe(true);

    fireEvent.click(screen.getByRole('button', { name: 'Exit' }));
    await screen.findByText('Rigs page');
    expect(trackApi.stop).toHaveBeenCalledTimes(1);
  });
});

describe('Owner demo: the overlay does not re-render the 3D view', () => {
  it('renders the visualizer no more across several overlay ticks', async () => {
    vi.useFakeTimers();
    // No rig reported, so the tour never joins the scene: the one legitimate
    // prop change is ruled out and the count should stay at exactly 1.
    visualizer.loadRig = false;
    renderAt(['/demo']);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(visualizer.renders).toBe(1);

    const handler = socket.on.mock.calls.find(([event]) => event === 'analysis')![1];
    for (let i = 0; i < 6; i += 1) {
      // A new reading each tick, so the overlay really does re-render.
      act(() => handler({ beat: { bpm: 120 + i }, frequency: { normalized_energy: 0.1 * (i + 1) } }));
      await act(async () => { await vi.advanceTimersByTimeAsync(250); });
      expect(screen.getByTestId('demo-bpm').textContent).toBe(`${120 + i} BPM`);
      expect(screen.getByLabelText('Input level').getAttribute('aria-valuenow')).toBe(String(10 * (i + 1)));
    }
    act(() => useDMXStore.getState().setSection('chorus', 0.8));
    expect(screen.getByTestId('demo-section').textContent).toBe('Chorus');

    expect(visualizer.renders).toBe(1);
  });
});

describe('Owner demo: auto-hide controls', () => {
  const overlay = () => screen.getByTestId('demo-overlay');
  const buttons = () => screen.getByTestId('demo-buttons');
  const opacities = () => [overlay().style.opacity, buttons().style.opacity];
  const advance = (ms: number) => act(async () => { await vi.advanceTimersByTimeAsync(ms); });

  async function renderLoaded() {
    vi.useFakeTimers();
    renderAt(['/demo']);
    await advance(0);
    expect(screen.getByText('Main Room')).toBeTruthy();
  }

  beforeEach(() => { window.localStorage.clear(); });

  it('fades the overlay and the buttons after 4 s still with the tour on', async () => {
    await renderLoaded();
    expect(opacities()).toEqual(['1', '1']);
    await advance(3999);
    expect(opacities()).toEqual(['1', '1']);
    await advance(1);
    expect(opacities()).toEqual(['0.15', '0.15']);
    // The marker that turns the 600 ms ease on (down only).
    expect([overlay().dataset.faded, buttons().dataset.faded]).toEqual(['true', 'true']);
    // Faded only: every control is still there to reach.
    for (const el of [overlay(), buttons()]) {
      expect(el.style.display).not.toBe('none');
      expect(el.style.visibility).not.toBe('hidden');
      expect(el.style.pointerEvents).not.toBe('none');
    }
    expect(screen.getByRole('button', { name: 'Exit' })).toBeTruthy();
  });

  it('comes back at once on pointer move, key press and focus, and fades again after', async () => {
    await renderLoaded();
    await advance(4000);
    expect(opacities()).toEqual(['0.15', '0.15']);

    fireEvent.pointerMove(window);
    expect(opacities()).toEqual(['1', '1']);
    // Marker gone with the opacity change, so the return has no ease.
    expect([overlay().dataset.faded, buttons().dataset.faded]).toEqual([undefined, undefined]);
    await advance(4000);
    expect(opacities()).toEqual(['0.15', '0.15']);

    // Not F or Esc: those have their own jobs on this page.
    fireEvent.keyDown(window, { key: 'a' });
    expect(opacities()).toEqual(['1', '1']);
    expect([overlay().dataset.faded, buttons().dataset.faded]).toEqual([undefined, undefined]);
    await advance(4000);

    fireEvent.touchStart(window);
    expect(opacities()).toEqual(['1', '1']);
    await advance(4000);

    fireEvent.focusIn(screen.getByRole('button', { name: 'Exit' }));
    expect(opacities()).toEqual(['1', '1']);
  });

  it('stays visible with the tour off', async () => {
    await renderLoaded();
    await advance(4000);
    expect(opacities()).toEqual(['0.15', '0.15']);
    fireEvent.click(screen.getByRole('checkbox', { name: 'Camera tour' }));
    expect(opacities()).toEqual(['1', '1']);
    await advance(20_000);
    expect(opacities()).toEqual(['1', '1']);
  });

  it('never fades with Auto-hide controls off, and remembers that', async () => {
    await renderLoaded();
    const toggle = screen.getByRole('checkbox', { name: 'Auto-hide controls' }) as HTMLInputElement;
    expect(toggle.checked).toBe(true);
    fireEvent.click(toggle);
    expect(toggle.checked).toBe(false);
    expect(window.localStorage.getItem('ownerDemo.autoHideControls')).toBe('false');
    await advance(20_000);
    expect(opacities()).toEqual(['1', '1']);

    cleanup();
    renderAt(['/demo']);
    await advance(0);
    expect((screen.getByRole('checkbox', { name: 'Auto-hide controls' }) as HTMLInputElement).checked).toBe(false);
    await advance(20_000);
    expect(opacities()).toEqual(['1', '1']);
  });

  it('fading and waking do not re-render the 3D view', async () => {
    await renderLoaded();
    const before = visualizer.renders;
    await advance(4000);
    fireEvent.pointerMove(window);
    await advance(4000);
    fireEvent.keyDown(window, { key: 'a' });
    expect(visualizer.renders).toBe(before);
  });

  it('fades only the two control boxes, so a REC indicator beside them stays fully visible', async () => {
    // No clip recording on this branch yet: this pins the structure a REC dot
    // relies on. The page root is never faded, and anything marked demo-rec
    // has no faded ancestor.
    await renderLoaded();
    await advance(4000);
    expect(opacities()).toEqual(['0.15', '0.15']);
    const root = screen.getByTestId('owner-demo');
    expect(root.style.opacity).toBe('');
    for (const rec of Array.from(root.querySelectorAll('[data-testid="demo-rec"]'))) {
      for (let el: HTMLElement | null = rec as HTMLElement; el; el = el.parentElement) {
        expect(el.style.opacity === '' || el.style.opacity === '1').toBe(true);
      }
    }
    expect(overlay().parentElement).toBe(root);
    expect(buttons().parentElement).toBe(root);
  });
});

describe('Owner demo: look showcase', () => {
  it('is off with no demo track, and can be switched on by hand', async () => {
    renderAt(['/demo']);
    await waitFor(() => expect(trackApi.getStatus).toHaveBeenCalled());
    expect(showcaseSwitch().checked).toBe(false);
    expect(looks.list).not.toHaveBeenCalled();

    fireEvent.click(showcaseSwitch());
    await waitFor(() => expect(looks.hold).toHaveBeenCalledWith('fan_sweep', 37));
    expect((await screen.findByTestId('demo-look')).textContent).toBe('Look: Fan sweep');
    expectNoOutputSwitched();
  });

  it('comes on with the demo track, and stopping the track puts the look back', async () => {
    renderAt(['/demo']);
    const playing = await startTrack();
    await waitFor(() => expect(showcaseSwitch().checked).toBe(true));
    await waitFor(() => expect(looks.hold).toHaveBeenCalledTimes(1));
    expect(looks.release).not.toHaveBeenCalled();

    fireEvent.click(playing);
    await waitFor(() => expect(trackApi.stop).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(looks.release).toHaveBeenCalledTimes(1));
    expect(showcaseSwitch().checked).toBe(false);
    expect(screen.queryByTestId('demo-look')).toBeNull();
    expectNoOutputSwitched();
  });

  it('switching it off while the track plays puts the look back, and the track plays on', async () => {
    renderAt(['/demo']);
    await startTrack();
    await waitFor(() => expect(looks.hold).toHaveBeenCalledTimes(1));
    fireEvent.click(showcaseSwitch());
    await waitFor(() => expect(looks.release).toHaveBeenCalledTimes(1));
    expect(trackApi.stop).not.toHaveBeenCalled();
    expectNoOutputSwitched();
  });

  it('leaving demo mode puts the look back', async () => {
    renderAt(['/rigs', '/demo']);
    await startTrack();
    await waitFor(() => expect(looks.hold).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: 'Exit' }));
    await screen.findByText('Rigs page');
    await waitFor(() => expect(looks.release).toHaveBeenCalledTimes(1));
    expectNoOutputSwitched();
  });

  it('steps to the next look after 8 bars at the detected BPM', async () => {
    vi.useFakeTimers();
    renderAt(['/demo']);
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    const handler = socket.on.mock.calls.find(([event]) => event === 'analysis')![1];
    act(() => handler({ beat: { bpm: 128 } }));

    fireEvent.click(showcaseSwitch());
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(looks.hold).toHaveBeenLastCalledWith('fan_sweep', 35);
    await act(async () => { await vi.advanceTimersByTimeAsync(14_999); });
    expect(looks.hold).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(1); });
    expect(looks.hold).toHaveBeenLastCalledWith('strobe_hit', 35);
    expect(screen.getByTestId('demo-look').textContent).toBe('Look: Strobe hit');

    fireEvent.click(showcaseSwitch());
    await act(async () => { await vi.advanceTimersByTimeAsync(0); });
    expect(looks.release).toHaveBeenCalledTimes(1);
    await act(async () => { await vi.advanceTimersByTimeAsync(60_000); });
    expect(looks.hold).toHaveBeenCalledTimes(2);
    expectNoOutputSwitched();
  });
});
