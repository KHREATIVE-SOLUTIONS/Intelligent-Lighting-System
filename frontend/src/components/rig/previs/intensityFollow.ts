/**
 * How the drawn beam follows the level in the output frame.
 *
 * Frames arrive about 45 times a second and the view draws at 60, so a fall
 * is eased a little to hide the steps. Two things are never eased:
 *
 * - a rise: a bump or a flash snaps on in the room, so it snaps on here. The
 *   old 15/s ease took a 0-to-full bump about 130 ms to reach 90%, longer
 *   than many bumps last, so the peak never showed.
 * - zero: a fixture at 0 is off, with no beam and no lens glow. An ease
 *   only approaches zero and never gets there, which left every dark lens
 *   faintly lit.
 *
 * See docs/DIMMER_EFFECTS.md.
 */
export function followIntensity(current: number, target: number, ease: number): number {
  const goal = Number.isFinite(target) && target > 0 ? Math.min(1, target) : 0;
  if (goal === 0) return 0;
  if (goal >= current) return goal;
  const k = Math.max(0, Math.min(1, ease));
  return current + (goal - current) * k;
}
