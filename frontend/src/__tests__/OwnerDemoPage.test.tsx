// Owner demo mode (/demo): the overlay over a full-window visualizer, F for
// fullscreen through a mocked Fullscreen API, Exit back to the page before,
// the camera tour switch and the demo track toggle. The 3D view, the socket
// and the API are stand-ins: nothing here reaches a backend or a device.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import OwnerDemoPage from '../components/demo/OwnerDemoPage';
import { demoTrackApi } from '../services/api';
import { audioWebSocket } from '../services/websocket';
import { useDMXStore } from '../stores/dmxStore';

vi.mock('../services/api', () => ({
  demoTrackApi: { getStatus: vi.fn(), start: vi.fn(), stop: vi.fn() },
}));

vi.mock('../services/websocket', () => ({
  audioWebSocket: { on: vi.fn(), off: vi.fn() },
}));

vi.mock('../components/rig/RigVisualizer', async () => {
  const React = await import('react');
  return {
    default: function MockRigVisualizer({ onRigLoaded, chromeless, sceneExtras }: {
      onRigLoaded?: (rig: unknown) => void; chromeless?: boolean; sceneExtras?: unknown;
    }) {
      React.useEffect(() => {
        onRigLoaded?.({ id: 3, name: 'Main Room', venue: 'The Cellar', fixtures: [] });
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
const socket = vi.mocked(audioWebSocket);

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
  trackApi.getStatus.mockResolvedValue({ playing: false, available: true, feeding: 'live' });
  trackApi.start.mockResolvedValue({ status: 'started', playing: true, section: 'intro', feeding: 'demo' });
  trackApi.stop.mockResolvedValue({ status: 'stopped', playing: false, feeding: 'live' });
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
  vi.clearAllMocks();
});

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
