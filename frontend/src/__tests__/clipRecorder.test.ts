// Owner demo "Record clip": the pure parts (WebM type, file name, support
// check) and one recording session, with a stand-in MediaRecorder and stream.
// Nothing here records, uploads or reaches a backend.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  CANVAS_WATCH_MS, MIME_PREFERENCE, STOP_GRACE_MS, clipFileName, clipOverlayLines, formatClock,
  pickMimeType, recordingSupport, safeFilePart, startClip,
} from '../components/demo/clipRecorder';
import type { ClipResult, RecorderCtor } from '../components/demo/clipRecorder';

// ---- stand-ins --------------------------------------------------------------

type FakeTrack = {
  kind: 'video' | 'audio';
  stop: ReturnType<typeof vi.fn>;
  clone: () => FakeTrack;
  addEventListener: (type: string, fn: () => void) => void;
  removeEventListener: (type: string, fn: () => void) => void;
  fireEnded: () => void;
  listenerCount: () => number;
};

function fakeTrack(kind: 'video' | 'audio' = 'video'): FakeTrack {
  const listeners = new Set<() => void>();
  const track: FakeTrack = {
    kind,
    stop: vi.fn(),
    clone: vi.fn(() => fakeTrack(kind)),
    addEventListener: (_: string, fn: () => void) => { listeners.add(fn); },
    removeEventListener: (_: string, fn: () => void) => { listeners.delete(fn); },
    fireEnded: () => listeners.forEach((fn) => fn()),
    listenerCount: () => listeners.size,
  };
  return track;
}

function fakeStream() {
  const tracks: FakeTrack[] = [fakeTrack('video')];
  const stream = {
    tracks,
    getTracks: () => tracks,
    getVideoTracks: () => tracks.filter((t) => t.kind === 'video'),
    getAudioTracks: () => tracks.filter((t) => t.kind === 'audio'),
    addTrack: vi.fn((t: FakeTrack) => { tracks.push(t); }),
  };
  return stream;
}

type TestCanvas = HTMLCanvasElement & { captureStream: ReturnType<typeof vi.fn> };
/** A canvas whose captureStream hands out `stream`. */
function withCapture(canvas: HTMLCanvasElement, stream: ReturnType<typeof fakeStream>): TestCanvas {
  const c = canvas as unknown as TestCanvas;
  (c as unknown as { captureStream: unknown }).captureStream = vi.fn(() => stream);
  return c;
}

class FakeRecorder {
  static instances: FakeRecorder[] = [];
  /** When false, stop() never fires 'stop' (a broken recorder). */
  static firesStop = true;
  state: 'inactive' | 'recording' = 'inactive';
  mimeType: string;
  ondataavailable: ((e: { data: Blob }) => void) | null = null;
  onstop: (() => void) | null = null;
  onerror: (() => void) | null = null;
  start = vi.fn(() => { this.state = 'recording'; });
  stop = vi.fn(() => {
    if (this.state === 'inactive') throw new Error('InvalidStateError');
    this.state = 'inactive';
    if (!FakeRecorder.firesStop) return;
    // Like a browser: the last chunk, then 'stop', after stop() has returned.
    void Promise.resolve().then(() => {
      this.ondataavailable?.({ data: new Blob(['frame-data'], { type: this.mimeType }) });
      this.onstop?.();
    });
  });
  constructor(public stream: unknown, options?: { mimeType?: string }) {
    this.mimeType = options?.mimeType ?? '';
    FakeRecorder.instances.push(this);
  }
}
const Recorder = FakeRecorder as unknown as RecorderCtor;

function glCanvas() {
  const stream = fakeStream();
  const canvas = withCapture(document.createElement('canvas'), stream);
  canvas.width = 1600;
  canvas.height = 900;
  document.body.appendChild(canvas);
  return { canvas, stream };
}

const flush = async () => { await Promise.resolve(); await Promise.resolve(); };

beforeEach(() => {
  FakeRecorder.instances = [];
  FakeRecorder.firesStop = true;
});

afterEach(() => {
  vi.useRealTimers();
  document.body.innerHTML = '';
});

// ---- pure parts -------------------------------------------------------------

describe('pickMimeType', () => {
  it('prefers VP9, then VP8, then plain WebM', () => {
    expect(pickMimeType(() => true)).toBe('video/webm;codecs=vp9');
    expect(pickMimeType((t) => t !== 'video/webm;codecs=vp9')).toBe('video/webm;codecs=vp8');
    expect(pickMimeType((t) => t === 'video/webm')).toBe('video/webm');
    expect(MIME_PREFERENCE[0]).toBe('video/webm;codecs=vp9');
  });

  it('is null when nothing is supported or the question cannot be asked', () => {
    expect(pickMimeType(() => false)).toBeNull();
    expect(pickMimeType(undefined)).toBeNull();
  });

  it('skips a type the browser throws on', () => {
    expect(pickMimeType((t) => { if (t.includes('vp9')) throw new Error('nope'); return true; }))
      .toBe('video/webm;codecs=vp8');
  });
});

describe('clipFileName', () => {
  // Local-time dates, so the test does not depend on the time zone.
  const when = new Date(2026, 10, 28, 18, 5);

  it('is ils-demo-<rig>-<YYYYMMDD-HHMM>.webm', () => {
    expect(clipFileName('Main Room', when)).toBe('ils-demo-Main-Room-20261128-1805.webm');
    expect(clipFileName('LIV Miami (approx.)', new Date(2027, 0, 3, 9, 41)))
      .toBe('ils-demo-LIV-Miami-approx-20270103-0941.webm');
  });

  it('keeps only safe file name characters', () => {
    expect(clipFileName('../../etc/passwd', when)).toBe('ils-demo-etc-passwd-20261128-1805.webm');
    expect(clipFileName('Café: "Club" <A|B>?*', when)).toBe('ils-demo-Cafe-Club-A-B-20261128-1805.webm');
    expect(clipFileName('a   --  b__c', when)).toBe('ils-demo-a-b__c-20261128-1805.webm');
    const name = clipFileName('x'.repeat(200), when);
    expect(name).toMatch(/^ils-demo-x{60}-20261128-1805\.webm$/);
    expect(name).toMatch(/^[A-Za-z0-9._-]+$/);
  });

  it('falls back to "rig" when nothing is left', () => {
    expect(clipFileName('', when)).toBe('ils-demo-rig-20261128-1805.webm');
    expect(clipFileName(null, when)).toBe('ils-demo-rig-20261128-1805.webm');
    expect(safeFilePart('???')).toBe('rig');
  });
});

describe('recordingSupport', () => {
  const proto = { captureStream: () => undefined };
  const MR = { isTypeSupported: (t: string) => t === 'video/webm;codecs=vp8' };

  it('says why when the browser has no MediaRecorder', () => {
    expect(recordingSupport({ MediaRecorder: undefined, canvasPrototype: proto }))
      .toEqual({ ok: false, reason: 'This browser cannot record video' });
  });

  it('says why when canvases cannot be captured', () => {
    expect(recordingSupport({ MediaRecorder: MR, canvasPrototype: {} }))
      .toEqual({ ok: false, reason: 'This browser cannot capture the 3D view' });
  });

  it('says why when no WebM type is supported', () => {
    expect(recordingSupport({ MediaRecorder: { isTypeSupported: () => false }, canvasPrototype: proto }))
      .toEqual({ ok: false, reason: 'This browser cannot record WebM video' });
  });

  it('picks the type when it can record', () => {
    expect(recordingSupport({ MediaRecorder: MR, canvasPrototype: proto }))
      .toEqual({ ok: true, mimeType: 'video/webm;codecs=vp8' });
  });

  it('jsdom (no MediaRecorder, no captureStream) is unsupported', () => {
    expect(recordingSupport().ok).toBe(false);
  });
});

describe('small formatting', () => {
  it('formats the time left', () => {
    expect(formatClock(30_000)).toBe('0:30');
    expect(formatClock(29_001)).toBe('0:30');
    expect(formatClock(60_000)).toBe('1:00');
    expect(formatClock(-5)).toBe('0:00');
  });

  it('builds the burned-in overlay lines', () => {
    expect(clipOverlayLines({ rigName: 'Main Room', venue: 'The Cellar', section: 'Drop', bpm: 127.6, look: 'Fan sweep' }))
      .toEqual(['Main Room', 'The Cellar', 'Drop   128 BPM', 'Look: Fan sweep']);
    expect(clipOverlayLines({ rigName: 'Main Room' })).toEqual(['Main Room', '—   — BPM']);
  });
});

// ---- a recording session ----------------------------------------------------

describe('startClip', () => {
  it('stops by itself at the chosen length and hands over the clip', async () => {
    vi.useFakeTimers();
    const { canvas, stream } = glCanvas();
    const onDone = vi.fn();
    startClip({ canvas, lengthMs: 30_000, mimeType: 'video/webm;codecs=vp9', MediaRecorder: Recorder, onDone });
    const rec = FakeRecorder.instances[0];
    expect(canvas.captureStream).toHaveBeenCalledWith(30);
    expect(rec.start).toHaveBeenCalledTimes(1);
    expect(rec.state).toBe('recording');

    await vi.advanceTimersByTimeAsync(29_999);
    expect(rec.stop).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(rec.stop).toHaveBeenCalledTimes(1);
    await flush();

    expect(onDone).toHaveBeenCalledTimes(1);
    const result = onDone.mock.calls[0][0] as ClipResult;
    expect(result.reason).toBe('length');
    expect(result.blob?.size).toBeGreaterThan(0);
    expect(result.blob?.type).toBe('video/webm;codecs=vp9');
    expect(result.burnedIn).toBe(false);
    expect(result.hasAudio).toBe(false);
    expect(stream.tracks[0].stop).toHaveBeenCalled();
    expect(stream.tracks[0].listenerCount()).toBe(0);
  });

  it('Stop ends it once, and no timer fires afterwards', async () => {
    vi.useFakeTimers();
    const { canvas, stream } = glCanvas();
    const onDone = vi.fn();
    const session = startClip({ canvas, lengthMs: 15_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone });
    await vi.advanceTimersByTimeAsync(4_000);
    session.stop();
    session.stop('length');
    expect(session.stopped).toBe(true);
    await flush();
    await vi.advanceTimersByTimeAsync(120_000);

    const rec = FakeRecorder.instances[0];
    expect(rec.stop).toHaveBeenCalledTimes(1);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onDone.mock.calls[0][0].reason).toBe('stopped');
    expect(stream.tracks[0].stop).toHaveBeenCalled();
    expect(vi.getTimerCount()).toBe(0);
  });

  it('stops when the canvas leaves the page', async () => {
    vi.useFakeTimers();
    const { canvas } = glCanvas();
    const onDone = vi.fn();
    startClip({ canvas, lengthMs: 60_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone });
    canvas.remove();
    await vi.advanceTimersByTimeAsync(CANVAS_WATCH_MS);
    await flush();
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onDone.mock.calls[0][0].reason).toBe('canvas-lost');
    expect(vi.getTimerCount()).toBe(0);
  });

  it('stops when the WebGL context is lost or the video track ends', async () => {
    const a = glCanvas();
    const doneA = vi.fn();
    startClip({ canvas: a.canvas, lengthMs: 60_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone: doneA });
    a.canvas.dispatchEvent(new Event('webglcontextlost'));
    await flush();
    expect(doneA.mock.calls[0][0].reason).toBe('canvas-lost');

    const b = glCanvas();
    const doneB = vi.fn();
    startClip({ canvas: b.canvas, lengthMs: 60_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone: doneB });
    b.stream.tracks[0].fireEnded();
    await flush();
    expect(doneB.mock.calls[0][0].reason).toBe('canvas-lost');
  });

  it('gives up waiting for a recorder that never says it stopped', async () => {
    vi.useFakeTimers();
    FakeRecorder.firesStop = false;
    const { canvas, stream } = glCanvas();
    const onDone = vi.fn();
    const session = startClip({ canvas, lengthMs: 30_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone });
    session.stop();
    await vi.advanceTimersByTimeAsync(STOP_GRACE_MS - 1);
    expect(onDone).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(onDone).toHaveBeenCalledTimes(1);
    expect(onDone.mock.calls[0][0].blob).toBeNull();
    expect(stream.tracks[0].stop).toHaveBeenCalled();
  });

  it('cleans up and throws when the recorder cannot start', () => {
    const { canvas, stream } = glCanvas();
    const Broken = function Broken() { throw new Error('NotSupportedError'); } as unknown as RecorderCtor;
    const unsubscribe = vi.fn();
    expect(() => startClip({
      canvas, lengthMs: 30_000, mimeType: 'video/webm', MediaRecorder: Broken, onDone: vi.fn(),
      overlay: {
        getLines: () => ['x'],
        createCanvas: () => {
          const c = withCapture(document.createElement('canvas'), stream);
          (c as unknown as { getContext: () => unknown }).getContext = () => fakeCtx();
          return c;
        },
        onFrame: () => unsubscribe,
      },
    })).toThrow('NotSupportedError');
    expect(unsubscribe).toHaveBeenCalledTimes(1);
    expect(stream.tracks[0].stop).toHaveBeenCalled();
  });

  it('burns the overlay in: draws each 3D frame and the text onto a 2D canvas, and records that', async () => {
    const { canvas } = glCanvas();
    const ctx = fakeCtx();
    const compStream = fakeStream();
    const comp = withCapture(document.createElement('canvas'), compStream);
    (comp as unknown as { getContext: () => unknown }).getContext = () => ctx;
    let draw: (() => void) | null = null;
    const unsubscribe = vi.fn();
    const onDone = vi.fn();
    const session = startClip({
      canvas, lengthMs: 30_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone,
      overlay: { getLines: () => ['Main Room', 'Drop   128 BPM'], createCanvas: () => comp, onFrame: (fn) => { draw = fn; return unsubscribe; } },
    });
    expect(session.burnedIn).toBe(true);
    expect(canvas.captureStream).not.toHaveBeenCalled();
    expect(comp.captureStream).toHaveBeenCalledWith(30);
    expect([comp.width, comp.height]).toEqual([1600, 900]);
    // Nothing is copied outside the render loop (it could read back blank).
    expect(ctx.drawImage).not.toHaveBeenCalled();

    draw!();
    expect(ctx.drawImage).toHaveBeenCalledWith(canvas, 0, 0, 1600, 900);
    expect(ctx.fillText).toHaveBeenCalledWith('Main Room', expect.any(Number), expect.any(Number));
    expect(ctx.fillText).toHaveBeenCalledWith('Drop   128 BPM', expect.any(Number), expect.any(Number));

    // A big hi-DPI canvas is scaled down to 1920 wide (even sizes).
    canvas.width = 3841;
    canvas.height = 2161;
    draw!();
    expect([comp.width, comp.height]).toEqual([1920, 1080]);

    session.stop();
    expect(unsubscribe).toHaveBeenCalledTimes(1);
    await flush();
    expect(onDone.mock.calls[0][0].burnedIn).toBe(true);
    expect(compStream.tracks[0].stop).toHaveBeenCalled();
  });

  it('records the plain 3D canvas when no 2D context is available', () => {
    const { canvas } = glCanvas();
    const comp = document.createElement('canvas');
    (comp as unknown as { getContext: () => unknown }).getContext = () => null;
    const session = startClip({
      canvas, lengthMs: 30_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone: vi.fn(),
      overlay: { getLines: () => ['x'], createCanvas: () => comp, onFrame: () => () => undefined },
    });
    expect(session.burnedIn).toBe(false);
    expect(canvas.captureStream).toHaveBeenCalledWith(30);
    session.stop();
  });

  it('mixes in audio the browser plays, as clones it never stops', async () => {
    const { canvas, stream } = glCanvas();
    const audioTrack = fakeTrack('audio');
    const audio = { getAudioTracks: () => [audioTrack] } as unknown as MediaStream;
    const onDone = vi.fn();
    const session = startClip({ canvas, lengthMs: 30_000, mimeType: 'video/webm', MediaRecorder: Recorder, onDone, audio });
    expect(session.hasAudio).toBe(true);
    expect(stream.addTrack).toHaveBeenCalledTimes(1);
    session.stop();
    await flush();
    expect(audioTrack.stop).not.toHaveBeenCalled();
    expect(stream.tracks[1].stop).toHaveBeenCalled();
    expect(onDone.mock.calls[0][0].hasAudio).toBe(true);
  });
});

function fakeCtx() {
  return {
    drawImage: vi.fn(),
    fillRect: vi.fn(),
    fillText: vi.fn(),
    measureText: vi.fn((s: string) => ({ width: s.length * 8 })),
    font: '',
    fillStyle: '',
    textBaseline: 'alphabetic',
  };
}
