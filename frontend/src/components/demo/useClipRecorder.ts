/**
 * Owner demo mode: the clip recorder as React state.
 *
 * The page re-renders only when the recorder changes phase (idle, recording,
 * done), never on the REC countdown: the countdown is its own small component
 * that reads `startedAt` and ticks by itself. The visualizer is memoized and
 * gets no new props from here, so recording never re-renders the 3D view.
 *
 * Leaving the page (unmount), hiding the tab or closing it stops a recording;
 * the object URL of a finished clip is revoked on unmount or Discard.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { addAfterEffect } from '@react-three/fiber';
import {
  DEFAULT_CLIP_S, chooseFormat, clipFileName, extensionForMime, recordingSupport, startClip,
} from './clipRecorder';
import type {
  ClipFormat, ClipLengthS, ClipResult, ClipSession, FormatTypes, RecordEnv, RecorderCtor, StopReason,
} from './clipRecorder';

export type ClipPhase = 'idle' | 'recording' | 'done';

/** localStorage key for the remembered clip format. */
export const CLIP_FORMAT_KEY = 'ils.demo.clipFormat';

type FormatStorage = Pick<Storage, 'getItem' | 'setItem'>;

function defaultStorage(): FormatStorage | null {
  try {
    return globalThis.localStorage ?? null;
  } catch {
    return null; // Storage blocked (private mode, sandboxed frame).
  }
}

const storageOf = (d: { storage?: FormatStorage | null }) => (d.storage !== undefined ? d.storage : defaultStorage());

const NO_FORMATS: FormatTypes = { mp4: null, webm: null };

export type FinishedClip = {
  url: string;
  fileName: string;
  /** What the recorder really produced; the extension follows it. */
  mimeType: string;
  size: number;
  reason: StopReason;
  burnedIn: boolean;
  hasAudio: boolean;
};

export type ClipRecorderDeps = {
  /** The 3D view's canvas, or null while it is not on the page. */
  getCanvas: () => HTMLCanvasElement | null;
  /** The overlay text to burn in, read every frame. */
  getOverlayLines: () => string[];
  /** Rig name for the file name, read when the clip is done. */
  getRigName: () => string | null | undefined;
  /** Audio the browser plays, to mix in; null when the demo track plays on the backend. */
  getAudio?: () => MediaStream | null;
  /** Stand-ins for tests; the real browser by default. */
  env?: RecordEnv;
  MediaRecorder?: RecorderCtor;
  onFrame?: (draw: () => void) => () => void;
  createCanvas?: () => HTMLCanvasElement;
  now?: () => Date;
  createObjectURL?: (blob: Blob) => string;
  revokeObjectURL?: (url: string) => void;
  /** Where the format choice is remembered; localStorage by default. */
  storage?: FormatStorage | null;
};

export type ClipRecorder = {
  supported: boolean;
  /** Why the control is disabled, when it is. */
  unsupportedReason: string | null;
  phase: ClipPhase;
  lengthS: ClipLengthS;
  setLengthS: (s: ClipLengthS) => void;
  /** The chosen format; always one this browser can record while supported. */
  format: ClipFormat;
  /** The type each format asks for, null where this browser cannot record it. */
  formats: FormatTypes;
  /** Ignored for a format the browser cannot record; remembered otherwise. */
  setFormat: (f: ClipFormat) => void;
  overlayOn: boolean;
  setOverlayOn: (on: boolean) => void;
  /** Date.now() start time of the running recording, for the countdown. */
  startedAt: number | null;
  /** Whether the running recording has the overlay burned in. */
  burningIn: boolean;
  clip: FinishedClip | null;
  error: string | null;
  start: () => void;
  stop: () => void;
  discard: () => void;
  /** Read in event handlers (Esc) without re-rendering on it. */
  isRecording: () => boolean;
};

const afterFrame = (draw: () => void) => addAfterEffect(() => draw());
const makeCanvas = () => document.createElement('canvas');

export function useClipRecorder(deps: ClipRecorderDeps): ClipRecorder {
  const depsRef = useRef(deps);
  depsRef.current = deps;

  const support = useMemo(() => recordingSupport(deps.env), [deps.env]);
  const [phase, setPhase] = useState<ClipPhase>('idle');
  const [lengthS, setLengthS] = useState<ClipLengthS>(DEFAULT_CLIP_S);
  const formats = support.ok ? support.formats : NO_FORMATS;
  const [storedFormat, setStoredFormat] = useState<string | null>(() => {
    try { return storageOf(deps)?.getItem(CLIP_FORMAT_KEY) ?? null; } catch { return null; }
  });
  // A remembered format this browser cannot record falls back to the preferred one.
  const format: ClipFormat = support.ok ? chooseFormat(storedFormat, formats, support.preferred) : 'webm';
  const setFormat = useCallback((f: ClipFormat) => {
    if (!formats[f]) return;
    setStoredFormat(f);
    try { storageOf(depsRef.current)?.setItem(CLIP_FORMAT_KEY, f); } catch { /* not remembered, still used */ }
  }, [formats]);
  const [overlayOn, setOverlayOn] = useState(true);
  const [startedAt, setStartedAt] = useState<number | null>(null);
  const [burningIn, setBurningIn] = useState(false);
  const [clip, setClip] = useState<FinishedClip | null>(null);
  const [error, setError] = useState<string | null>(null);

  const session = useRef<ClipSession | null>(null);
  const mounted = useRef(true);
  const clipUrl = useRef<string | null>(null);
  const askedFormat = useRef<ClipFormat>('webm');

  const revoke = useCallback(() => {
    if (clipUrl.current) {
      (depsRef.current.revokeObjectURL ?? URL.revokeObjectURL)(clipUrl.current);
      clipUrl.current = null;
    }
  }, []);

  const onDone = useCallback((result: ClipResult) => {
    session.current = null;
    if (!mounted.current) return;
    const d = depsRef.current;
    setStartedAt(null);
    setBurningIn(false);
    if (!result.blob) {
      setPhase('idle');
      setError(result.reason === 'canvas-lost'
        ? 'The 3D view went away before anything was recorded'
        : 'Nothing was recorded');
      return;
    }
    revoke();
    const url = (d.createObjectURL ?? URL.createObjectURL)(result.blob);
    clipUrl.current = url;
    // The recorder may have made another type than was asked for: name the file for what it made.
    const ext = extensionForMime(result.mimeType, askedFormat.current);
    setClip({
      url,
      fileName: clipFileName(d.getRigName(), (d.now ?? (() => new Date()))(), ext),
      mimeType: result.mimeType,
      size: result.blob.size,
      reason: result.reason,
      burnedIn: result.burnedIn,
      hasAudio: result.hasAudio,
    });
    setError(result.reason === 'canvas-lost' ? 'The 3D view went away; the clip stops there' : null);
    setPhase('done');
  }, [revoke]);

  const start = useCallback(() => {
    if (!support.ok || session.current) return;
    const mimeType = support.formats[format];
    if (!mimeType) return;
    const d = depsRef.current;
    const canvas = d.getCanvas();
    if (!canvas) {
      setError('The 3D view is not ready yet');
      return;
    }
    const Recorder = d.MediaRecorder ?? (globalThis as unknown as { MediaRecorder: RecorderCtor }).MediaRecorder;
    revoke();
    setClip(null);
    setError(null);
    try {
      const s = startClip({
        canvas,
        lengthMs: lengthS * 1000,
        mimeType,
        MediaRecorder: Recorder,
        audio: d.getAudio?.() ?? null,
        overlay: overlayOn
          ? { getLines: () => depsRef.current.getOverlayLines(), createCanvas: d.createCanvas ?? makeCanvas, onFrame: d.onFrame ?? afterFrame }
          : null,
        onDone,
      });
      session.current = s;
      askedFormat.current = format;
      setStartedAt(Date.now());
      setBurningIn(s.burnedIn);
      setPhase('recording');
    } catch {
      setError('Could not start recording');
      setPhase('idle');
    }
  }, [support, format, lengthS, overlayOn, onDone, revoke]);

  const stop = useCallback(() => session.current?.stop('stopped'), []);

  const discard = useCallback(() => {
    revoke();
    setClip(null);
    setError(null);
    setPhase('idle');
  }, [revoke]);

  const isRecording = useCallback(() => session.current !== null, []);

  // A hidden tab stops drawing frames, and a closing tab takes the recorder with it.
  useEffect(() => {
    const onHide = () => session.current?.stop('hidden');
    const onVisibility = () => { if (document.visibilityState === 'hidden') onHide(); };
    document.addEventListener('visibilitychange', onVisibility);
    window.addEventListener('pagehide', onHide);
    return () => {
      document.removeEventListener('visibilitychange', onVisibility);
      window.removeEventListener('pagehide', onHide);
    };
  }, []);

  // Leaving the page: stop the recorder, drop the clip.
  useEffect(() => {
    mounted.current = true;
    return () => {
      mounted.current = false;
      session.current?.stop('left-page');
      session.current = null;
      revoke();
    };
  }, [revoke]);

  return {
    supported: support.ok,
    unsupportedReason: support.ok ? null : support.reason,
    phase,
    lengthS,
    setLengthS,
    format,
    formats,
    setFormat,
    overlayOn,
    setOverlayOn,
    startedAt,
    burningIn,
    clip,
    error,
    start,
    stop,
    discard,
    isRecording,
  };
}
