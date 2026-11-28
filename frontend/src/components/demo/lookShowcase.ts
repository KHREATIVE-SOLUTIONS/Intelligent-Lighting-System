/**
 * Owner demo mode: the look showcase.
 *
 * Steps through the look library the autopilot chooses from, one look every
 * eight bars at the detected tempo (16 s while there is none), by holding each
 * look on the backend (POST /api/effects/look). That is the same look the live
 * renderer would run had the library chosen it; nothing else changes, and no
 * output is switched on. Stopping releases the hold, and the backend puts back
 * the look that ran before the showcase began. See docs/OWNER_DEMO_MODE.md.
 *
 * Kept free of React so the timing can be tested with fake timers alone.
 */

export const SHOWCASE_BARS = 8;
export const BEATS_PER_BAR = 4;
export const SHOWCASE_FALLBACK_MS = 16_000;
/** The backend's longest hold (EffectsEngine.LOOK_HOLD_MAX_S). */
export const HOLD_MAX_S = 600;

/** How long one look runs: eight bars at `bpm`, or 16 s with no usable tempo. */
export function showcaseStepMs(bpm: number | null | undefined): number {
  if (bpm == null || !Number.isFinite(bpm) || bpm <= 0) return SHOWCASE_FALLBACK_MS;
  return (SHOWCASE_BARS * BEATS_PER_BAR * 60_000) / bpm;
}

/**
 * How long to ask the backend to hold a look shown for `stepMs`: past the next
 * step with room to spare, so the hold never lapses mid-step, yet short enough
 * that a closed laptop lets the room go back to the autopilot by itself.
 */
export function holdSecondsFor(stepMs: number): number {
  return Math.min(HOLD_MAX_S, Math.max(1, Math.ceil((2 * stepMs) / 1000) + 5));
}

export type ShowcaseApi = {
  list: () => Promise<{ looks: { name: string }[]; look?: string | null }>;
  hold: (name: string, seconds: number) => Promise<unknown>;
  release: () => Promise<unknown>;
};

export type LookShowcase = { start: () => void; stop: () => void };

export function createLookShowcase(
  api: ShowcaseApi,
  getBpm: () => number | null,
  onLook: (name: string | null) => void,
): LookShowcase {
  // Each start/stop bumps the generation, so a list or step from an earlier run
  // that lands late does nothing.
  let generation = 0;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let held = false;
  // Requests go out in order: a release never overtakes the hold before it.
  let queue: Promise<unknown> = Promise.resolve();
  const send = (call: () => Promise<unknown>) => {
    queue = queue.then(call).catch(() => undefined);
  };

  const stop = () => {
    generation += 1;
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (held) {
      held = false;
      send(() => api.release());
    }
    onLook(null);
  };

  const start = () => {
    stop();
    const mine = generation;
    void api.list().then(({ looks, look }) => {
      if (mine !== generation) return;
      const names = looks.map((l) => l.name);
      if (names.length === 0) return;
      // Begin with the look after the one running now, so the first step shows something new.
      let i = Math.max(0, names.indexOf(look ?? '') + 1);
      const step = () => {
        if (mine !== generation) return;
        const name = names[i % names.length];
        i += 1;
        const ms = showcaseStepMs(getBpm());
        held = true;
        send(() => api.hold(name, holdSecondsFor(ms)));
        onLook(name);
        timer = setTimeout(step, ms);
      };
      step();
    }).catch(() => undefined);
  };

  return { start, stop };
}
