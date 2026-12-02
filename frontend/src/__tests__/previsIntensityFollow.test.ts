import { describe, expect, it } from 'vitest';

import {
  INSTANT_RESPONSE,
  describeRealism,
  followIntensity,
  lampResponseOf,
  splitBeamLight,
} from '../components/rig/previs/intensityFollow';
import type { BeamLight, LampResponse } from '../components/rig/previs/intensityFollow';

const DT = 1 / 60;
const TUNGSTEN: LampResponse = lampResponseOf({ lamp_type: 'tungsten', dimmer_curve: 'square', rise_ms: 200, fall_ms: 350 });
const DISCHARGE: LampResponse = lampResponseOf({ lamp_type: 'discharge', rise_ms: 50, fall_ms: 50 });
const LED: LampResponse = lampResponseOf({ lamp_type: 'led', rise_ms: 0, fall_ms: 0, instant: true });

/** Draw `frames` frames of a held target from `start`; every drawn level. */
function run(start: number, target: number, frames: number, response: LampResponse): number[] {
  const drawn: number[] = [];
  let level = start;
  for (let i = 0; i < frames; i += 1) {
    level = followIntensity(level, target, DT, response);
    drawn.push(level);
  }
  return drawn;
}

describe('lamp response model (D9 previs)', () => {
  it('an LED snap 0 -> 1 reads 1 on the next frame', () => {
    expect(followIntensity(0, 1, DT, LED)).toBe(1);
    expect(followIntensity(0.2, 0.7, DT, LED)).toBe(0.7);
  });

  it('an LED fall is not eased either: the next frame reads the new level', () => {
    expect(followIntensity(1, 0.5, DT, LED)).toBe(0.5);
    expect(followIntensity(1, 0, DT, LED)).toBe(0);
  });

  it('a fixture with no realism data is drawn as sent (instant)', () => {
    expect(lampResponseOf(undefined)).toBe(INSTANT_RESPONSE);
    expect(followIntensity(0, 1, DT)).toBe(1);
    expect(followIntensity(1, 0.3, DT)).toBe(0.3);
  });

  it('a tungsten lamp ramps up over its rise time and arrives exactly', () => {
    const drawn = run(0, 1, 20, TUNGSTEN);
    expect(drawn[0]).toBeCloseTo(DT * 1000 / 200, 6); // one frame's share of 200 ms
    expect(drawn[0]).toBeLessThan(0.1);
    // Still rising before 200 ms has passed, full exactly once it has.
    const framesToFull = Math.ceil(200 / (DT * 1000));
    expect(drawn[framesToFull - 2]).toBeLessThan(1);
    expect(drawn[framesToFull - 1]).toBe(1);
    expect(drawn.slice(framesToFull - 1).every((v) => v === 1)).toBe(true);
    for (let i = 1; i < drawn.length; i += 1) expect(drawn[i]).toBeGreaterThanOrEqual(drawn[i - 1]);
  });

  it('a tungsten lamp falls over its fall time and reaches exactly 0, with no tail', () => {
    const drawn = run(1, 0, 30, TUNGSTEN);
    expect(drawn[0]).toBeGreaterThan(0.9);
    const framesToDark = Math.ceil(350 / (DT * 1000));
    expect(drawn[framesToDark - 2]).toBeGreaterThan(0);
    expect(drawn[framesToDark - 1]).toBe(0);
    expect(drawn[drawn.length - 1]).toBe(0);
  });

  it('a discharge lamp takes a few frames, slower than an LED, faster than tungsten', () => {
    const drawn = run(0, 1, 5, DISCHARGE);
    expect(drawn[0]).toBeGreaterThan(0.3);
    expect(drawn[0]).toBeLessThan(1);
    expect(drawn[2]).toBe(1);
  });

  it('a response at or under the frame time is taken as sent', () => {
    const fast = lampResponseOf({ rise_ms: 5, fall_ms: 5 });
    expect(followIntensity(0, 1, DT, fast)).toBe(1);
    expect(followIntensity(1, 0, DT, fast)).toBe(0);
  });

  it('bad input reads as dark, never NaN', () => {
    expect(followIntensity(0.5, Number.NaN, DT, LED)).toBe(0);
    expect(followIntensity(0.5, -1, DT, LED)).toBe(0);
    expect(followIntensity(Number.NaN, 1, DT, TUNGSTEN)).toBe(1);
    expect(followIntensity(0.5, 2, DT, LED)).toBe(1);
  });
});

describe('previs does not smooth LED snaps', () => {
  it('a bump on an LED with a dimmer is drawn frame for frame as sent', () => {
    const sent = [0, 1, 0.6, 0.3, 0, 1, 0];
    let level = 0;
    const drawn = sent.map((target) => (level = followIntensity(level, target, DT, LED)));
    expect(drawn).toEqual(sent);
  });

  it('an RGB par with no dimmer snaps to full colour on the next frame', () => {
    // The colour carries the level. It used to be eased from black at 15/s,
    // so a 0 -> full step read about a quarter on the next frame.
    const light: BeamLight = { level: 0, r: 1, g: 1, b: 1 };
    let level = 0;
    splitBeamLight(1, 0, 0, 0, true, light);
    level = followIntensity(level, light.level, DT, LED);
    expect(level).toBe(0);
    splitBeamLight(1, 1, 0.5, 0, true, light);
    level = followIntensity(level, light.level, DT, LED);
    expect(level).toBe(1);
    expect([light.r, light.g, light.b]).toEqual([1, 0.5, 0]);
    splitBeamLight(1, 0, 0, 0, true, light);
    expect(followIntensity(level, light.level, DT, LED)).toBe(0);
  });
});

describe('splitBeamLight', () => {
  it('takes a virtual dimmer level from the brightest colour and keeps the hue', () => {
    const light = splitBeamLight(1, 0.5, 0.25, 0, true, { level: 0, r: 1, g: 1, b: 1 });
    expect(light.level).toBe(0.5);
    expect([light.r, light.g, light.b]).toEqual([1, 0.5, 0]);
  });

  it('keeps the last hue while dark, so a fading lamp keeps its colour', () => {
    const light = splitBeamLight(1, 0, 0.8, 0.8, true, { level: 0, r: 1, g: 1, b: 1 });
    splitBeamLight(1, 0, 0, 0, true, light);
    expect(light.level).toBe(0);
    expect([light.r, light.g, light.b]).toEqual([0, 1, 1]);
  });

  it('leaves a fixture whose colour does not carry level alone', () => {
    const light = splitBeamLight(0.4, 0.2, 0.3, 1, false, { level: 0, r: 1, g: 1, b: 1 });
    expect(light).toEqual({ level: 0.4, r: 0.2, g: 0.3, b: 1 });
  });
});

describe('describeRealism', () => {
  it('names the curve and the lamp response', () => {
    expect(describeRealism({ dimmer_curve: 'linear', lamp_type: 'led', rise_ms: 0, fall_ms: 0 }))
      .toBe('Dimmer curve: Linear · LED, instant');
    expect(describeRealism({ dimmer_curve: 'square', lamp_type: 'tungsten', rise_ms: 200, fall_ms: 350 }))
      .toBe('Dimmer curve: Square law · Tungsten, rises in 200 ms, falls in 350 ms');
    expect(describeRealism(undefined)).toBeNull();
  });
});
