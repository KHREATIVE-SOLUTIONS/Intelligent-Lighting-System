import { describe, expect, it } from 'vitest';

import { followIntensity } from '../components/rig/previs/intensityFollow';

describe('followIntensity (previs beam level)', () => {
  it('snaps a rise straight to the sent level, so a bump shows its peak', () => {
    expect(followIntensity(0, 1, 0.25)).toBe(1);
    expect(followIntensity(0.2, 0.7, 0.25)).toBe(0.7);
  });

  it('draws zero as exactly zero, with no tail', () => {
    expect(followIntensity(1, 0, 0.25)).toBe(0);
    expect(followIntensity(0.003, 0, 0.25)).toBe(0);
    expect(followIntensity(0.5, Number.NaN, 0.25)).toBe(0);
    expect(followIntensity(0.5, -1, 0.25)).toBe(0);
  });

  it('eases a fall to a level above zero', () => {
    expect(followIntensity(1, 0.5, 0.25)).toBeCloseTo(0.875);
    expect(followIntensity(1, 0.5, 1)).toBe(0.5);
  });

  it('a decaying bump reaches black on the frame the output does', () => {
    const sent = [1, 0.6, 0.3, 0.1, 0.02, 0, 0];
    let level = 0;
    const drawn = sent.map((target) => (level = followIntensity(level, target, 0.25)));
    expect(drawn[0]).toBe(1);
    expect(drawn[5]).toBe(0);
    expect(drawn[6]).toBe(0);
  });
});
