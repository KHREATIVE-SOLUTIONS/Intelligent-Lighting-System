/**
 * Fades the demo's controls down while the camera tour runs and nobody is
 * touching the laptop, so the owner sees the rig unobstructed.
 *
 * Renders nothing. It writes `style.opacity` straight onto the elements it is
 * given, from a timer and window listeners, so the idle timer never sets React
 * state: neither the page nor the 3D view re-renders on fading or waking.
 *
 * Fading only: no display, visibility, pointer-events or aria change, so a
 * keyboard user still reaches every control (and focusing one wakes them all).
 * The transition (600 ms ease on the way down only, none under
 * prefers-reduced-motion) is in the containers' own styles; see DEMO_FADE_SX.
 */
import { useEffect } from 'react';
import type { RefObject } from 'react';

export const IDLE_FADE_MS = 4000;
export const FADED_OPACITY = '0.15';

/**
 * Style for a container IdleFade drives. The ease applies only while it is
 * marked faded, so fading down eases and waking (the mark removed in the same
 * style change) is instant. Reduced motion: no ease either way.
 */
export const DEMO_FADE_SX = {
  '&[data-faded="true"]': {
    transition: 'opacity 600ms ease',
    '@media (prefers-reduced-motion: reduce)': { transition: 'none' },
  },
} as const;

const WAKE_EVENTS = ['pointermove', 'pointerdown', 'touchstart', 'keydown', 'wheel'] as const;

export const AUTO_HIDE_STORAGE_KEY = 'ownerDemo.autoHideControls';

/** The Auto-hide controls setting, default on; storage errors read as on. */
export function readAutoHide(): boolean {
  try {
    return window.localStorage.getItem(AUTO_HIDE_STORAGE_KEY) !== 'false';
  } catch {
    return true;
  }
}

export function writeAutoHide(on: boolean): void {
  try {
    window.localStorage.setItem(AUTO_HIDE_STORAGE_KEY, on ? 'true' : 'false');
  } catch {
    // Private mode or storage full: the setting just isn't remembered.
  }
}

interface IdleFadeProps {
  /** Fade only while this is true (auto-hide on and the tour running). */
  active: boolean;
  targets: ReadonlyArray<RefObject<HTMLElement | null>>;
}

export default function IdleFade({ active, targets }: IdleFadeProps) {
  useEffect(() => {
    const setFaded = (faded: boolean) => {
      for (const ref of targets) {
        const el = ref.current;
        if (!el) continue;
        if (faded) el.dataset.faded = 'true';
        else delete el.dataset.faded;
        el.style.opacity = faded ? FADED_OPACITY : '1';
      }
    };
    if (!active) {
      setFaded(false);
      return undefined;
    }

    let timer: ReturnType<typeof setTimeout> | undefined;
    const wake = () => {
      setFaded(false);
      if (timer !== undefined) clearTimeout(timer);
      timer = setTimeout(() => setFaded(true), IDLE_FADE_MS);
    };
    wake();

    for (const name of WAKE_EVENTS) window.addEventListener(name, wake, { passive: true });
    const focusTargets = targets.map((ref) => ref.current).filter((el): el is HTMLElement => el !== null);
    for (const el of focusTargets) el.addEventListener('focusin', wake);

    return () => {
      if (timer !== undefined) clearTimeout(timer);
      for (const name of WAKE_EVENTS) window.removeEventListener(name, wake);
      for (const el of focusTargets) el.removeEventListener('focusin', wake);
      setFaded(false);
    };
  }, [active, targets]);

  return null;
}
