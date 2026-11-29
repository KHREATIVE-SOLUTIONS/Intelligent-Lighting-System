// Owner demo "Record clip" on /demo: the control, the REC countdown, Stop,
// Esc, leaving the page, the canvas going away, the unsupported-browser state,
// and that the REC ticks do not re-render the 3D view. MediaRecorder,
// captureStream, the 2D context and object URLs are stand-ins: nothing is
// recorded, uploaded or sent to a backend or device.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import OwnerDemoPage from '../components/demo/OwnerDemoPage';
import { VIDEO_ONLY_NOTE } from '../components/demo/ClipRecorderControl';
import { demoTrackApi } from '../services/api';

vi.mock('../services/api', () => ({
  demoTrackApi: { getStatus: vi.fn(), start: vi.fn(), stop: vi.fn() },
  lookLibraryApi: { list: vi.fn(), hold: vi.fn(), release: vi.fn() },
  dmxApi: { connect: vi.fn(), restore: vi.fn() },
  proLightingApi: { enable: vi.fn() },
  effectsApi: { start: vi.fn(), setAutoMode: vi.fn(), setLayerEnabled: vi.fn() },
}));

vi.mock('../services/websocket', () => ({
  audioWebSocket: { on: vi.fn(), off: vi.fn() },
}));

const frames = vi.hoisted(() => ({ unsubscribe: null as null | (() => void) }));
vi.mock('@react-three/fiber', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@react-three/fiber')>()),
  addAfterEffect: vi.fn(() => frames.unsubscribe!),
}));

const visualizer = vi.hoisted(() => ({ renders: 0 }));
vi.mock('../components/rig/RigVisualizer', async () => {
  const React = await import('react');
  return {
    default: function MockRigVisualizer({ onRigLoaded }: { onRigLoaded?: (rig: unknown) => void }) {
      visualizer.renders += 1;
      React.useEffect(() => {
        onRigLoaded?.({ id: 3, name: 'Main Room', venue: 'The Cellar', fixtures: [] });
      }, []);
      // A plain canvas stands in for the WebGL one.
      return React.createElement('div', { 'data-testid': 'visualizer' },
        React.createElement('canvas', { 'data-testid': 'gl', width: 1280, height: 720 }));
    },
  };
});

// ---- browser stand-ins ------------------------------------------------------

type Track = { stop: ReturnType<typeof vi.fn>; addEventListener: () => void; removeEventListener: () => void };
const streams: { source: HTMLCanvasElement; tracks: Track[] }[] = [];

class FakeRecorder {
  static instances: FakeRecorder[] = [];
  /** What this "browser" can record; VP9 WebM only unless a test says otherwise. */
  static supports: (type: string) => boolean = (type) => type === 'video/webm;codecs=vp9';
  static isTypeSupported = (type: string) => FakeRecorder.supports(type);
  /** When set, the recorder makes this type whatever it was asked for (browsers may). */
  static makes: string | null = null;
  state: 'inactive' | 'recording' = 'inactive';
  mimeType: string;
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;
  start = vi.fn(() => { this.state = 'recording'; });
  stop = vi.fn(() => {
    if (this.state === 'inactive') throw new Error('InvalidStateError');
    this.state = 'inactive';
    void Promise.resolve().then(() => {
      this.ondataavailable?.({ data: new Blob(['x'.repeat(2048)], { type: this.mimeType }) });
      this.onstop?.();
    });
  });
  constructor(_stream: unknown, options?: { mimeType?: string }) {
    this.mimeType = FakeRecorder.makes ?? options?.mimeType ?? '';
    FakeRecorder.instances.push(this);
  }
}

const BOTH = (type: string) => type.startsWith('video/mp4') || type.startsWith('video/webm');

const proto = HTMLCanvasElement.prototype as unknown as Record<string, unknown>;
const originalGetContext = proto.getContext;
let objectUrls = 0;
const createObjectURL = vi.fn((_: Blob): string => { objectUrls += 1; return `blob:clip-${objectUrls}`; });
const revokeObjectURL = vi.fn();

function installRecorder() {
  vi.stubGlobal('MediaRecorder', FakeRecorder);
  Object.defineProperty(proto, 'captureStream', {
    configurable: true,
    writable: true,
    value: function captureStream(this: HTMLCanvasElement) {
      const tracks: Track[] = [{ stop: vi.fn(), addEventListener: () => undefined, removeEventListener: () => undefined }];
      streams.push({ source: this, tracks });
      return { getTracks: () => tracks, getVideoTracks: () => tracks, getAudioTracks: () => [], addTrack: vi.fn() };
    },
  });
}

const trackApi = vi.mocked(demoTrackApi);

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

const settle = async (ms = 0) => { await act(async () => { await vi.advanceTimersByTimeAsync(ms); }); };
const recordButton = () => screen.getByRole('button', { name: 'Record clip' }) as HTMLButtonElement;
const timeLeft = () => screen.getByTestId('rec-time-left').textContent;
const formatSelect = () => screen.getByLabelText('Clip format') as HTMLSelectElement;
const formatOption = (name: string) => screen.getByRole('option', { name }) as HTMLOptionElement;
/** Record, Stop, and return the download file name. */
const recordOne = async () => {
  fireEvent.click(recordButton());
  await settle(2000);
  fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
  await settle();
  return screen.getByTestId('clip-download').getAttribute('download');
};

beforeEach(() => {
  vi.clearAllMocks();
  vi.useFakeTimers();
  FakeRecorder.instances = [];
  FakeRecorder.supports = (type) => type === 'video/webm;codecs=vp9';
  FakeRecorder.makes = null;
  localStorage.clear();
  streams.length = 0;
  objectUrls = 0;
  visualizer.renders = 0;
  frames.unsubscribe = vi.fn();
  trackApi.getStatus.mockResolvedValue({ playing: false, available: true, feeding: 'live' });
  trackApi.stop.mockResolvedValue({ status: 'stopped', playing: false, feeding: 'live' });
  proto.getContext = function getContext() {
    return {
      drawImage: vi.fn(), fillRect: vi.fn(), fillText: vi.fn(),
      measureText: (s: string) => ({ width: s.length * 8 }),
      font: '', fillStyle: '', textBaseline: 'alphabetic',
    };
  };
  // jsdom has no object URLs.
  Object.assign(URL, { createObjectURL, revokeObjectURL });
  Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => null });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  delete proto.captureStream;
  proto.getContext = originalGetContext;
});

describe('Owner demo: Record clip', () => {
  it('records 30 s by default, counts down without re-rendering the 3D view, and offers the file', async () => {
    installRecorder();
    renderAt(['/demo']);
    await settle();
    expect(screen.getByText(VIDEO_ONLY_NOTE)).toBeTruthy();
    expect((screen.getByLabelText('Clip length') as HTMLSelectElement).value).toBe('30');
    expect((screen.getByRole('checkbox', { name: 'Show overlay in clip' }) as HTMLInputElement).checked).toBe(true);
    const rendersBefore = visualizer.renders;

    fireEvent.click(recordButton());
    expect(screen.getByTestId('rec-indicator').textContent).toContain('REC');
    expect(timeLeft()).toBe('0:30 left');
    const rec = FakeRecorder.instances[0];
    expect(rec.mimeType).toBe('video/webm;codecs=vp9');
    // Overlay burned in: the recorded stream comes from the 2D composite, not the page's canvas.
    expect(streams).toHaveLength(1);
    expect(streams[0].source).not.toBe(screen.getByTestId('gl'));
    expect(screen.getByText(/Overlay in clip/)).toBeTruthy();

    for (let s = 1; s <= 10; s += 1) await settle(1000);
    expect(timeLeft()).toBe('0:20 left');
    expect(rec.stop).not.toHaveBeenCalled();
    expect(visualizer.renders).toBe(rendersBefore);

    await settle(20_000);
    expect(rec.stop).toHaveBeenCalledTimes(1);
    await settle();
    expect(screen.queryByTestId('rec-indicator')).toBeNull();
    const link = screen.getByTestId('clip-download');
    expect(link.getAttribute('href')).toBe('blob:clip-1');
    expect(link.getAttribute('download')).toMatch(/^ils-demo-Main-Room-\d{8}-\d{4}\.webm$/);
    expect(link.textContent).toBe('Download clip (2 KB)');
    expect(streams[0].tracks[0].stop).toHaveBeenCalled();
    expect(frames.unsubscribe).toHaveBeenCalledTimes(1);
    expect(visualizer.renders).toBe(rendersBefore);
  });

  it('records the chosen length, with no overlay when it is unticked', async () => {
    installRecorder();
    renderAt(['/demo']);
    await settle();
    fireEvent.change(screen.getByLabelText('Clip length'), { target: { value: '15' } });
    fireEvent.click(screen.getByRole('checkbox', { name: 'Show overlay in clip' }));
    fireEvent.click(recordButton());
    expect(timeLeft()).toBe('0:15 left');
    expect(streams[0].source).toBe(screen.getByTestId('gl'));
    expect(screen.getByText(/Overlay not in clip/)).toBeTruthy();

    await settle(14_999);
    expect(FakeRecorder.instances[0].stop).not.toHaveBeenCalled();
    await settle(1);
    await settle();
    expect(screen.getByTestId('clip-download')).toBeTruthy();
  });

  it('Stop ends it early; Discard drops the clip', async () => {
    installRecorder();
    renderAt(['/demo']);
    await settle();
    fireEvent.click(recordButton());
    await settle(5000);
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }));
    await settle();
    expect(FakeRecorder.instances[0].stop).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('clip-download').getAttribute('href')).toBe('blob:clip-1');

    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:clip-1');
    expect(screen.queryByTestId('clip-download')).toBeNull();
    await settle(60_000);
    expect(FakeRecorder.instances).toHaveLength(1);
  });

  it('Esc stops the recording and stays; Esc again leaves', async () => {
    installRecorder();
    renderAt(['/rigs', '/demo']);
    await settle();
    fireEvent.click(recordButton());
    fireEvent.keyDown(window, { key: 'Escape' });
    await settle();
    expect(FakeRecorder.instances[0].stop).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('owner-demo')).toBeTruthy();
    expect(screen.getByTestId('clip-download')).toBeTruthy();

    fireEvent.keyDown(window, { key: 'Escape' });
    await settle();
    expect(screen.getByText('Rigs page')).toBeTruthy();
    expect(revokeObjectURL).toHaveBeenCalledWith('blob:clip-1');
  });

  it('leaving fullscreen mid-recording (the browser keeps Esc there) stops the clip and stays', async () => {
    installRecorder();
    let fullscreenElement: Element | null = document.documentElement;
    Object.defineProperty(document, 'fullscreenElement', { configurable: true, get: () => fullscreenElement });
    renderAt(['/rigs', '/demo']);
    await settle();
    fireEvent.click(recordButton());
    await settle(4000);
    fullscreenElement = null;
    act(() => { document.dispatchEvent(new Event('fullscreenchange')); });
    await settle();
    expect(FakeRecorder.instances[0].stop).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('owner-demo')).toBeTruthy();
    expect(screen.getByTestId('clip-download')).toBeTruthy();
  });

  it('leaving the page mid-recording stops the recorder and keeps nothing', async () => {
    installRecorder();
    renderAt(['/rigs', '/demo']);
    await settle();
    fireEvent.click(recordButton());
    await settle(3000);
    fireEvent.click(screen.getByRole('button', { name: 'Exit' }));
    await settle();
    expect(screen.getByText('Rigs page')).toBeTruthy();
    const rec = FakeRecorder.instances[0];
    expect(rec.stop).toHaveBeenCalledTimes(1);
    expect(rec.state).toBe('inactive');
    expect(streams[0].tracks[0].stop).toHaveBeenCalled();
    expect(frames.unsubscribe).toHaveBeenCalledTimes(1);
    expect(createObjectURL).not.toHaveBeenCalled();
    await settle(60_000);
    expect(rec.stop).toHaveBeenCalledTimes(1);
  });

  it('stops when the 3D view loses its WebGL context, and says so', async () => {
    installRecorder();
    renderAt(['/demo']);
    await settle();
    fireEvent.click(recordButton());
    await settle(2000);
    act(() => { screen.getByTestId('gl').dispatchEvent(new Event('webglcontextlost')); });
    await settle();
    expect(FakeRecorder.instances[0].stop).toHaveBeenCalledTimes(1);
    expect(screen.getByText('The 3D view went away; the clip stops there')).toBeTruthy();
    expect(screen.getByTestId('clip-download')).toBeTruthy();
  });

  it('is disabled with a reason where the browser has no MediaRecorder', async () => {
    Object.defineProperty(proto, 'captureStream', { configurable: true, writable: true, value: () => undefined });
    renderAt(['/demo']);
    await settle();
    expect(recordButton().disabled).toBe(true);
    expect(screen.getByTestId('clip-unsupported').textContent).toBe('This browser cannot record video');
    expect((screen.getByLabelText('Clip length') as HTMLSelectElement).disabled).toBe(true);
    fireEvent.click(recordButton());
    expect(screen.queryByTestId('rec-indicator')).toBeNull();
  });

  it('is disabled with a reason where canvases cannot be captured', async () => {
    vi.stubGlobal('MediaRecorder', FakeRecorder);
    renderAt(['/demo']);
    await settle();
    expect(recordButton().disabled).toBe(true);
    expect(screen.getByTestId('clip-unsupported').textContent).toBe('This browser cannot capture the 3D view');
    expect(FakeRecorder.instances).toHaveLength(0);
  });
});

describe('Owner demo: Record clip format', () => {
  it('defaults to MP4 where the browser can record it, and saves a .mp4', async () => {
    FakeRecorder.supports = BOTH;
    installRecorder();
    renderAt(['/demo']);
    await settle();
    expect(formatSelect().value).toBe('mp4');
    expect(formatOption('MP4 (plays on iPhone)').disabled).toBe(false);
    expect(formatOption('WebM').disabled).toBe(false);

    const name = await recordOne();
    expect(FakeRecorder.instances[0].mimeType).toBe('video/mp4;codecs=avc1.42E01E,mp4a.40.2');
    expect(name).toMatch(/^ils-demo-Main-Room-\d{8}-\d{4}\.mp4$/);
  });

  it('falls back to WebM where MP4 cannot be recorded; MP4 is greyed out with the reason and cannot be picked', async () => {
    installRecorder(); // VP9 WebM only
    renderAt(['/demo']);
    await settle();
    expect(formatSelect().value).toBe('webm');
    const mp4 = formatOption('MP4 (plays on iPhone) - not in this browser');
    expect(mp4.disabled).toBe(true);
    expect(formatOption('WebM').disabled).toBe(false);

    fireEvent.change(formatSelect(), { target: { value: 'mp4' } });
    expect(formatSelect().value).toBe('webm');
    expect(localStorage.getItem('ils.demo.clipFormat')).toBeNull();

    const name = await recordOne();
    expect(FakeRecorder.instances[0].mimeType).toBe('video/webm;codecs=vp9');
    expect(name).toMatch(/\.webm$/);
  });

  it('remembers the chosen format across visits', async () => {
    FakeRecorder.supports = BOTH;
    installRecorder();
    renderAt(['/demo']);
    await settle();
    fireEvent.change(formatSelect(), { target: { value: 'webm' } });
    expect(formatSelect().value).toBe('webm');
    expect(localStorage.getItem('ils.demo.clipFormat')).toBe('webm');
    cleanup();

    renderAt(['/demo']);
    await settle();
    expect(formatSelect().value).toBe('webm');
    const name = await recordOne();
    expect(FakeRecorder.instances[0].mimeType).toBe('video/webm;codecs=vp9');
    expect(name).toMatch(/\.webm$/);
  });

  it('a remembered MP4 on a browser that cannot record it uses WebM', async () => {
    localStorage.setItem('ils.demo.clipFormat', 'mp4');
    installRecorder(); // VP9 WebM only
    renderAt(['/demo']);
    await settle();
    expect(formatSelect().value).toBe('webm');
  });

  it('names the file for the type the recorder really made', async () => {
    FakeRecorder.supports = BOTH;
    FakeRecorder.makes = 'video/webm;codecs=vp8';
    installRecorder();
    renderAt(['/demo']);
    await settle();
    expect(formatSelect().value).toBe('mp4');
    expect(await recordOne()).toMatch(/\.webm$/);
    fireEvent.click(screen.getByRole('button', { name: 'Discard' }));

    FakeRecorder.makes = 'video/mp4';
    fireEvent.change(formatSelect(), { target: { value: 'webm' } });
    expect(await recordOne()).toMatch(/\.mp4$/);
  });
});
