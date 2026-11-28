/**
 * Owner demo mode: the small pure pieces behind the overlay.
 *
 * Kept apart from the page so the readings and the fullscreen calls can be
 * tested without a canvas, a socket or a real browser.
 */

export type LiveReadout = {
  /** Tempo from the analysis, or null while none has arrived. */
  bpm: number | null;
  /** Input level, 0 to 1. */
  level: number;
};

export const emptyReadout = (): LiveReadout => ({ bpm: null, level: 0 });

const clamp01 = (v: number) => Math.min(1, Math.max(0, v));

/**
 * Fold one `analysis` message into the readout. Anything missing or malformed
 * is left as it was. The level prefers the analyser's normalised energy (what
 * the engine drives the show from) and falls back to the raw RMS, scaled.
 */
export function ingestReadout(readout: LiveReadout, message: unknown): void {
  const msg = message as {
    beat?: { bpm?: unknown };
    frequency?: { normalized_energy?: unknown; rms_energy?: unknown };
  } | null;
  if (!msg || typeof msg !== 'object') return;

  const bpm = Number(msg.beat?.bpm);
  if (Number.isFinite(bpm) && bpm >= 40 && bpm <= 260) readout.bpm = bpm;

  const normalised = Number(msg.frequency?.normalized_energy);
  const rms = Number(msg.frequency?.rms_energy);
  if (msg.frequency?.normalized_energy != null && Number.isFinite(normalised)) {
    readout.level = clamp01(normalised);
  } else if (msg.frequency?.rms_energy != null && Number.isFinite(rms)) {
    // Programme material peaks around 0.3 RMS; scale so a loud record fills the bar.
    readout.level = clamp01(rms * 3);
  }
}

/** "build_up" -> "Build up"; '' when there is no section. */
export function sectionLabel(section: string | null | undefined): string {
  const s = String(section ?? '').trim().replace(/[_-]+/g, ' ');
  // The store starts at UNKNOWN before the engine names a section.
  if (!s || s.toLowerCase() === 'unknown') return '';
  return s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
}

/** The parts of `document` the fullscreen toggle needs. */
export type FullscreenDoc = {
  fullscreenEnabled?: boolean;
  fullscreenElement?: Element | null;
  documentElement: { requestFullscreen?: () => Promise<void> };
  exitFullscreen?: () => Promise<void>;
};

export function canFullscreen(doc: FullscreenDoc): boolean {
  return Boolean(doc.fullscreenEnabled && typeof doc.documentElement.requestFullscreen === 'function');
}

/** Enter fullscreen, or leave it if already in. Resolves to whether it is now fullscreen. */
export async function toggleFullscreen(doc: FullscreenDoc): Promise<boolean> {
  if (!canFullscreen(doc)) return false;
  try {
    if (doc.fullscreenElement) {
      await doc.exitFullscreen?.();
      return false;
    }
    await doc.documentElement.requestFullscreen!();
    return true;
  } catch {
    // Refused (no user gesture, or a kiosk policy): stay as we are.
    return Boolean(doc.fullscreenElement);
  }
}
