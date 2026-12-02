/**
 * How the drawn beam follows the level in the output frame (D9).
 *
 * The previs draws what the lamp does with its byte, not a generic ease. Each
 * fixture's profile says how fast its light follows (`realism.rise_ms` and
 * `fall_ms`, from the backend's `fixture_realism.py`):
 *
 * - an LED is instant both ways: a 0-to-full snap reads full on the next
 *   frame, and a fall reads its new level on the next frame. Nothing softens
 *   it. (The old fall ease hid frame steps that an LED really shows.)
 * - a tungsten or discharge lamp slews at a fixed rate: a full-scale rise
 *   takes its rise time and a full-scale fall its fall time, and it arrives
 *   at the sent level exactly. So a dark lamp reaches exactly 0, with no
 *   faint tail on the lens.
 *
 * It is a model of the fixture for the view. The DMX output is never slowed:
 * the console and the wire get the step on the frame it is sent.
 *
 * Cheap enough for the frame loop: a few comparisons per fixture, no
 * allocation. See docs/DIMMER_EFFECTS.md.
 */
import type { FixtureRealismData } from '../../../types';

/** How a fixture's light follows its level. Milliseconds for a full-scale change. */
export interface LampResponse {
  riseMs: number;
  fallMs: number;
  lampType: string;
  dimmerCurve: string;
}

export type { FixtureRealismData };

/** An LED: the light is the byte. Also what a fixture with no data is drawn as. */
export const INSTANT_RESPONSE: LampResponse = Object.freeze({
  riseMs: 0,
  fallMs: 0,
  lampType: 'led',
  dimmerCurve: 'linear',
});

function ms(value: unknown): number {
  const n = Number(value);
  return Number.isFinite(n) && n > 0 ? n : 0;
}

/**
 * A fixture's response, read from the backend's realism block. There is no
 * second table of defaults here: the backend fills them in, and a fixture it
 * sent none for is drawn as sent (instant).
 */
export function lampResponseOf(realism: FixtureRealismData | null | undefined): LampResponse {
  if (!realism) return INSTANT_RESPONSE;
  return {
    riseMs: ms(realism.rise_ms),
    fallMs: ms(realism.fall_ms),
    lampType: realism.lamp_type || 'led',
    dimmerCurve: realism.dimmer_curve || 'linear',
  };
}

/**
 * The level to draw this frame. `current` is what was drawn last frame,
 * `target` the level in the output frame, `dtSec` the frame's length.
 *
 * A change the lamp completes within one frame (an LED's 0 ms, or any
 * response at or under the frame time) is taken exactly as sent.
 */
export function followIntensity(
  current: number,
  target: number,
  dtSec: number,
  response: LampResponse = INSTANT_RESPONSE,
): number {
  const goal = Number.isFinite(target) && target > 0 ? Math.min(1, target) : 0;
  const from = Number.isFinite(current) ? Math.max(0, Math.min(1, current)) : goal;
  if (goal === from) return goal;
  const dtMs = Number.isFinite(dtSec) && dtSec > 0 ? dtSec * 1000 : 0;
  if (goal > from) {
    if (response.riseMs <= dtMs) return goal;
    return Math.min(goal, from + dtMs / response.riseMs);
  }
  if (response.fallMs <= dtMs) return goal;
  return Math.max(goal, from - dtMs / response.fallMs);
}

const CURVE_LABELS: Record<string, string> = {
  none: 'None (raw)',
  linear: 'Linear',
  square: 'Square law',
  inverse_square: 'Inverse square',
  s_curve: 'S-curve',
};
const LAMP_LABELS: Record<string, string> = { led: 'LED', tungsten: 'Tungsten', discharge: 'Discharge' };

/**
 * One line for the fixture details: "Dimmer curve: Square law · Tungsten,
 * rises in 200 ms, falls in 350 ms", or "LED, instant". Null with no data.
 */
export function describeRealism(realism: FixtureRealismData | null | undefined): string | null {
  if (!realism) return null;
  const response = lampResponseOf(realism);
  const curve = realism.dimmer_curve_label || CURVE_LABELS[response.dimmerCurve] || response.dimmerCurve;
  const lamp = realism.lamp_label || LAMP_LABELS[response.lampType] || response.lampType;
  const timing = response.riseMs <= 0 && response.fallMs <= 0
    ? 'instant'
    : `rises in ${Math.round(response.riseMs)} ms, falls in ${Math.round(response.fallMs)} ms`;
  return `Dimmer curve: ${curve} · ${lamp}, ${timing}`;
}

/** What a beam's colour says, split into a level and a hue. */
export interface BeamLight {
  /** 0-1: the fixture's light, dimmer times the brightest colour where colour carries level. */
  level: number;
  /** The hue at full, 0-1 each. Kept from before while the light is dark. */
  r: number;
  g: number;
  b: number;
}

/**
 * Split what the frame says into level and hue, in place.
 *
 * A fixture whose colour carries its level (an RGB par with no dimmer, the
 * virtual dimmer) is dimmed through its colours. Its level is the brightest
 * of them, so the lamp response applies to it too, and the hue snaps as sent
 * instead of being eased from black, which used to soften every snap on such
 * fixtures. A dark fixture keeps its last hue, so a lamp fading down does not
 * turn black-coloured on the way.
 */
export function splitBeamLight(
  intensity: number,
  r: number,
  g: number,
  b: number,
  colourCarriesLevel: boolean,
  out: BeamLight,
): BeamLight {
  const level = Number.isFinite(intensity) && intensity > 0 ? Math.min(1, intensity) : 0;
  if (!colourCarriesLevel) {
    out.level = level;
    out.r = r;
    out.g = g;
    out.b = b;
    return out;
  }
  const peak = Math.max(r, g, b);
  if (!(peak > 0)) {
    out.level = 0;
    return out;
  }
  out.level = level * Math.min(1, peak);
  out.r = r / peak;
  out.g = g / peak;
  out.b = b / peak;
  return out;
}
