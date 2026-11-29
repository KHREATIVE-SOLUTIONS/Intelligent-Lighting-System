/**
 * Owner demo mode: record a short clip of the 3D view to send a venue owner.
 *
 * The pure parts (which WebM type to ask for, the file name, whether this
 * browser can record at all) and one recording session with every way it can
 * end. Nothing here imports React or three: the canvas, the recorder class,
 * the per-frame hook and the 2D canvas factory are passed in, so the tests can
 * hand in stand-ins. Nothing is uploaded: the clip is a Blob in the browser
 * until the user downloads it. See docs/OWNER_DEMO_MODE.md, "Record a clip".
 */

export const CLIP_LENGTHS_S = [15, 30, 60] as const;
export type ClipLengthS = (typeof CLIP_LENGTHS_S)[number];
export const DEFAULT_CLIP_S: ClipLengthS = 30;
export const CLIP_FPS = 30;
/** Composite (burned-in overlay) frames are scaled down to at most this width. */
export const MAX_COMPOSITE_WIDTH = 1920;
/** How often the session checks the canvas is still on the page. */
export const CANVAS_WATCH_MS = 500;
/** If a recorder never says it has stopped, give up waiting after this long. */
export const STOP_GRACE_MS = 3000;

/** Best first. All WebM, so the file is always .webm. */
export const MIME_PREFERENCE = ['video/webm;codecs=vp9', 'video/webm;codecs=vp8', 'video/webm'] as const;

/** The first type the browser says it can record, or null for none. */
export function pickMimeType(isTypeSupported: ((type: string) => boolean) | undefined): string | null {
  if (typeof isTypeSupported !== 'function') return null;
  for (const type of MIME_PREFERENCE) {
    try {
      if (isTypeSupported(type)) return type;
    } catch {
      // A browser that throws on the question cannot answer it: try the next.
    }
  }
  return null;
}

const pad = (n: number) => String(n).padStart(2, '0');

/** Rig name to safe file name characters: letters, digits, '-' and '_' only. */
export function safeFilePart(text: string | null | undefined, fallback = 'rig'): string {
  const cleaned = String(text ?? '')
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .replace(/[^A-Za-z0-9_-]+/g, '-')
    .replace(/-{2,}/g, '-')
    .replace(/^[-_]+|[-_]+$/g, '')
    .slice(0, 60)
    .replace(/[-_]+$/g, '');
  return cleaned || fallback;
}

/** ils-demo-<rig name>-<YYYYMMDD-HHMM>.webm, in local time. */
export function clipFileName(rigName: string | null | undefined, when: Date): string {
  const stamp = `${when.getFullYear()}${pad(when.getMonth() + 1)}${pad(when.getDate())}`
    + `-${pad(when.getHours())}${pad(when.getMinutes())}`;
  return `ils-demo-${safeFilePart(rigName)}-${stamp}.webm`;
}

/** "0:30", "1:00". */
export function formatClock(ms: number): string {
  const s = Math.max(0, Math.ceil(ms / 1000));
  return `${Math.floor(s / 60)}:${pad(s % 60)}`;
}

/** "2.4 MB", "640 KB". */
export function formatSize(bytes: number): string {
  if (bytes >= 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** What the support check looks at; defaults to the real browser globals. */
export type RecordEnv = {
  MediaRecorder?: { isTypeSupported?: (type: string) => boolean } | undefined;
  canvasPrototype?: { captureStream?: unknown } | undefined;
};

export type RecordSupport =
  | { ok: true; mimeType: string }
  | { ok: false; reason: string };

export function browserRecordEnv(): RecordEnv {
  const g = globalThis as unknown as { MediaRecorder?: RecordEnv['MediaRecorder']; HTMLCanvasElement?: { prototype: unknown } };
  return {
    MediaRecorder: typeof g.MediaRecorder === 'function' ? g.MediaRecorder : undefined,
    canvasPrototype: g.HTMLCanvasElement?.prototype as RecordEnv['canvasPrototype'],
  };
}

/** Can this browser record the 3D view, and in which type? The reason is short, for the UI. */
export function recordingSupport(env: RecordEnv = browserRecordEnv()): RecordSupport {
  if (!env.MediaRecorder) return { ok: false, reason: 'This browser cannot record video' };
  if (typeof env.canvasPrototype?.captureStream !== 'function') {
    return { ok: false, reason: 'This browser cannot capture the 3D view' };
  }
  const mimeType = pickMimeType(env.MediaRecorder.isTypeSupported?.bind(env.MediaRecorder));
  if (!mimeType) return { ok: false, reason: 'This browser cannot record WebM video' };
  return { ok: true, mimeType };
}

/** The overlay text burned into the clip, one entry per line (empty lines dropped). */
export function clipOverlayLines(parts: {
  rigName?: string | null; venue?: string | null; section?: string | null; bpm?: number | null; look?: string | null;
}): string[] {
  const reading = `${parts.section || '—'}   ${parts.bpm != null ? `${Math.round(parts.bpm)} BPM` : '— BPM'}`;
  return [
    parts.rigName || '',
    parts.venue || '',
    reading,
    parts.look ? `Look: ${parts.look}` : '',
  ].filter(Boolean);
}

/** The bits of a 2D context the overlay draws with. */
type Ctx2D = Pick<CanvasRenderingContext2D,
  'drawImage' | 'fillRect' | 'fillText' | 'measureText'> & {
  font: string; fillStyle: string | CanvasGradient | CanvasPattern; textBaseline: CanvasTextBaseline;
};

/** Draw the overlay panel top left, sized to the frame (designed at 1280 wide). */
export function drawOverlay(ctx: Ctx2D, lines: string[], frameWidth: number): void {
  if (!lines.length) return;
  const k = Math.max(0.5, frameWidth / 1280);
  const pad = 12 * k;
  const sizes = lines.map((_, i) => (i === 0 ? 20 : 14) * k);
  const gap = 6 * k;
  let width = 0;
  lines.forEach((line, i) => {
    ctx.font = `${i === 0 ? '600 ' : ''}${sizes[i]}px system-ui, sans-serif`;
    width = Math.max(width, ctx.measureText(line).width);
  });
  const height = sizes.reduce((a, b) => a + b, 0) + gap * (lines.length - 1);
  const x = 16 * k;
  const y = 16 * k;
  ctx.fillStyle = 'rgba(0,0,0,0.55)';
  ctx.fillRect(x, y, width + pad * 2, height + pad * 2);
  ctx.fillStyle = '#fff';
  ctx.textBaseline = 'top';
  let lineY = y + pad;
  lines.forEach((line, i) => {
    ctx.font = `${i === 0 ? '600 ' : ''}${sizes[i]}px system-ui, sans-serif`;
    ctx.fillText(line, x + pad, lineY);
    lineY += sizes[i] + gap;
  });
}

export type StopReason = 'length' | 'stopped' | 'canvas-lost' | 'hidden' | 'left-page' | 'error';

export type ClipResult = {
  blob: Blob | null;
  reason: StopReason;
  mimeType: string;
  /** Whether the overlay really was drawn into the frames. */
  burnedIn: boolean;
  hasAudio: boolean;
};

type CapturableCanvas = HTMLCanvasElement & { captureStream?: (fps?: number) => MediaStream };

export type RecorderCtor = new (stream: MediaStream, options?: MediaRecorderOptions) => MediaRecorder;

export type ClipSessionOptions = {
  canvas: HTMLCanvasElement;
  lengthMs: number;
  mimeType: string;
  MediaRecorder: RecorderCtor;
  onDone: (result: ClipResult) => void;
  fps?: number;
  /** Audio to mix in, if the browser itself plays it. Its tracks are cloned, never stopped. */
  audio?: MediaStream | null;
  /** Burn the overlay in: draw the 3D frame and the text onto a 2D canvas every rendered frame. */
  overlay?: {
    getLines: () => string[];
    createCanvas: () => HTMLCanvasElement;
    /** Run `draw` after each 3D frame is rendered (three-fiber's addAfterEffect); returns an unsubscribe. */
    onFrame: (draw: () => void) => () => void;
  } | null;
};

export type ClipSession = {
  readonly lengthMs: number;
  readonly burnedIn: boolean;
  readonly hasAudio: boolean;
  /** Ends the recording. Safe to call any number of times; only the first reason counts. */
  stop: (reason?: StopReason) => void;
  readonly stopped: boolean;
};

/**
 * Start recording. Ends by itself at `lengthMs`, when the canvas leaves the
 * page or loses its WebGL context, or on `stop()`. Every ending clears the
 * timers and listeners and stops the stream's tracks; `onDone` is called
 * exactly once, with the clip (null if no data came).
 * Throws if the recording cannot start (nothing is left running).
 */
export function startClip(opts: ClipSessionOptions): ClipSession {
  const { canvas, lengthMs, mimeType, onDone } = opts;
  const fps = opts.fps ?? CLIP_FPS;
  // Frames, timers and listeners: undone the moment the recording stops.
  const cleanups: Array<() => void> = [];
  const runCleanups = () => {
    while (cleanups.length) {
      try { cleanups.pop()!(); } catch { /* keep tearing down */ }
    }
  };
  // The stream's tracks: stopped once the recorder has handed over its data.
  let releaseTracks = () => {};

  let burnedIn = false;
  let source: CapturableCanvas = canvas;
  if (opts.overlay) {
    const comp = opts.overlay.createCanvas() as CapturableCanvas;
    const ctx = comp.getContext?.('2d') as Ctx2D | null | undefined;
    if (ctx) {
      const { getLines } = opts.overlay;
      const fit = () => {
        const w = canvas.width;
        const h = canvas.height;
        if (!w || !h) return false;
        const scale = Math.min(1, MAX_COMPOSITE_WIDTH / w);
        const cw = Math.round(w * scale);
        const ch = Math.round(h * scale);
        // Even sizes: some encoders refuse odd frame sizes.
        const ew = cw - (cw % 2);
        const eh = ch - (ch % 2);
        if (comp.width !== ew || comp.height !== eh) {
          comp.width = ew;
          comp.height = eh;
        }
        return true;
      };
      // Copied only from inside the render loop, right after three draws the
      // frame: with no preserveDrawingBuffer the WebGL canvas may read back
      // blank at any other moment.
      const draw = () => {
        if (!fit()) return;
        ctx.drawImage(canvas, 0, 0, comp.width, comp.height);
        drawOverlay(ctx, getLines(), comp.width);
      };
      fit();
      cleanups.push(opts.overlay.onFrame(draw));
      source = comp;
      burnedIn = true;
    }
  }

  let stream: MediaStream;
  let recorder: MediaRecorder;
  let hasAudio = false;
  try {
    if (typeof source.captureStream !== 'function') throw new Error('captureStream is not available');
    stream = source.captureStream(fps);
    const captured = stream;
    releaseTracks = () => captured.getTracks().forEach((t) => t.stop());
    for (const track of opts.audio?.getAudioTracks?.() ?? []) {
      stream.addTrack(track.clone());
      hasAudio = true;
    }
    recorder = new opts.MediaRecorder(stream, { mimeType });
  } catch (err) {
    runCleanups();
    releaseTracks();
    throw err;
  }

  const chunks: Blob[] = [];
  let stopped = false;
  let finished = false;
  let reason: StopReason = 'stopped';

  const finish = () => {
    if (finished) return;
    finished = true;
    runCleanups();
    try { releaseTracks(); } catch { /* already stopped */ }
    const type = recorder.mimeType || mimeType;
    const blob = chunks.length ? new Blob(chunks, { type }) : null;
    onDone({ blob, reason, mimeType: type, burnedIn, hasAudio });
  };

  recorder.ondataavailable = (event: BlobEvent) => {
    if (event.data && event.data.size > 0) chunks.push(event.data);
  };
  // The clip is complete only once the recorder says so: the last chunk
  // arrives just before 'stop', after recorder.stop() has returned.
  recorder.onstop = () => finish();
  recorder.onerror = () => stop('error');

  function stop(why: StopReason = 'stopped') {
    if (stopped) return;
    stopped = true;
    reason = why;
    // No more frames, timers or listeners; the tracks stop in finish().
    runCleanups();
    if (recorder.state !== 'inactive') {
      try {
        recorder.stop();
        const grace = setTimeout(finish, STOP_GRACE_MS);
        cleanups.push(() => clearTimeout(grace));
        return;
      } catch {
        // Fall through: finish with what there is.
      }
    }
    finish();
  }

  try {
    recorder.start(1000);
  } catch (err) {
    finished = true;
    stopped = true;
    runCleanups();
    releaseTracks();
    throw err;
  }

  const lengthTimer = setTimeout(() => stop('length'), lengthMs);
  cleanups.push(() => clearTimeout(lengthTimer));
  const watch = setInterval(() => {
    if (!canvas.isConnected) stop('canvas-lost');
  }, CANVAS_WATCH_MS);
  cleanups.push(() => clearInterval(watch));
  const onLost = () => stop('canvas-lost');
  canvas.addEventListener('webglcontextlost', onLost);
  cleanups.push(() => canvas.removeEventListener('webglcontextlost', onLost));
  for (const track of stream.getVideoTracks?.() ?? []) {
    track.addEventListener?.('ended', onLost);
    cleanups.push(() => track.removeEventListener?.('ended', onLost));
  }

  return {
    lengthMs,
    burnedIn,
    hasAudio,
    stop,
    get stopped() { return stopped; },
  };
}
