// Owner demo mode: the look showcase's timing and its hand-back, on fake
// timers with a stand-in look API. Nothing here reaches a backend or a device.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  createLookShowcase,
  holdSecondsFor,
  showcaseStepMs,
  SHOWCASE_FALLBACK_MS,
} from '../components/demo/lookShowcase';

const LOOKS = ['warm_wash', 'fan_sweep', 'strobe_hit'];

function makeApi(current = 'warm_wash') {
  return {
    list: vi.fn(async () => ({ looks: LOOKS.map((name) => ({ name })), look: current })),
    hold: vi.fn(async (_name: string, _seconds: number) => ({})),
    release: vi.fn(async () => ({})),
  };
}

const flush = () => vi.advanceTimersByTimeAsync(0);
const held = (api: ReturnType<typeof makeApi>) => api.hold.mock.calls.map(([name]) => name);

beforeEach(() => { vi.useFakeTimers(); });
afterEach(() => { vi.useRealTimers(); });

describe('showcase step length', () => {
  it('is eight bars at the tempo, 16 s with none', () => {
    expect(showcaseStepMs(128)).toBe(15_000); // 32 beats at 128 BPM
    expect(showcaseStepMs(120)).toBe(16_000);
    expect(showcaseStepMs(null)).toBe(SHOWCASE_FALLBACK_MS);
    expect(showcaseStepMs(0)).toBe(SHOWCASE_FALLBACK_MS);
    expect(showcaseStepMs(Number.NaN)).toBe(SHOWCASE_FALLBACK_MS);
  });

  it('asks for a hold that outlasts the step, within the backend cap', () => {
    expect(holdSecondsFor(15_000)).toBe(35);
    expect(holdSecondsFor(16_000)).toBe(37);
    expect(holdSecondsFor(showcaseStepMs(40))).toBe(101);
    expect(holdSecondsFor(10_000_000)).toBe(600);
    expect(holdSecondsFor(0)).toBe(5);
  });
});

describe('the look showcase', () => {
  it('starts on the look after the running one and steps every 8 bars at the BPM', async () => {
    const api = makeApi('warm_wash');
    const onLook = vi.fn();
    const showcase = createLookShowcase(api, () => 128, onLook);
    showcase.start();
    await flush();
    expect(held(api)).toEqual(['fan_sweep']);
    expect(api.hold).toHaveBeenLastCalledWith('fan_sweep', 35);
    expect(onLook).toHaveBeenLastCalledWith('fan_sweep');

    await vi.advanceTimersByTimeAsync(14_999);
    expect(held(api)).toEqual(['fan_sweep']);
    await vi.advanceTimersByTimeAsync(1);
    expect(held(api)).toEqual(['fan_sweep', 'strobe_hit']);
    await vi.advanceTimersByTimeAsync(15_000);
    expect(held(api)).toEqual(['fan_sweep', 'strobe_hit', 'warm_wash']);
    expect(onLook).toHaveBeenLastCalledWith('warm_wash');
    showcase.stop();
  });

  it('falls back to 16 s with no BPM, and takes a new BPM at the next step', async () => {
    let bpm: number | null = null;
    const api = makeApi();
    const showcase = createLookShowcase(api, () => bpm, vi.fn());
    showcase.start();
    await flush();
    expect(api.hold).toHaveBeenLastCalledWith('fan_sweep', 37);

    await vi.advanceTimersByTimeAsync(15_999);
    expect(api.hold).toHaveBeenCalledTimes(1);
    bpm = 160; // 8 bars = 12 s, from the next step on
    await vi.advanceTimersByTimeAsync(1);
    expect(api.hold).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(11_999);
    expect(api.hold).toHaveBeenCalledTimes(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(api.hold).toHaveBeenCalledTimes(3);
    showcase.stop();
  });

  it('stopping releases the hold once, after the last hold, and steps no more', async () => {
    const api = makeApi();
    const onLook = vi.fn();
    const showcase = createLookShowcase(api, () => 128, onLook);
    showcase.start();
    await flush();
    await vi.advanceTimersByTimeAsync(15_000);
    showcase.stop();
    await flush();

    expect(api.release).toHaveBeenCalledTimes(1);
    const lastHold = Math.max(...api.hold.mock.invocationCallOrder);
    expect(api.release.mock.invocationCallOrder[0]).toBeGreaterThan(lastHold);
    expect(onLook).toHaveBeenLastCalledWith(null);

    await vi.advanceTimersByTimeAsync(120_000);
    expect(api.hold).toHaveBeenCalledTimes(2);
    showcase.stop();
    await flush();
    expect(api.release).toHaveBeenCalledTimes(1);
  });

  it('stopped before the library list arrives, it holds nothing and releases nothing', async () => {
    const api = makeApi();
    const showcase = createLookShowcase(api, () => 128, vi.fn());
    showcase.start();
    showcase.stop();
    await flush();
    await vi.advanceTimersByTimeAsync(60_000);
    expect(api.hold).not.toHaveBeenCalled();
    expect(api.release).not.toHaveBeenCalled();
  });

  it('a failed request does not stop the steps or block the release', async () => {
    const api = makeApi();
    api.hold.mockRejectedValueOnce(new Error('offline'));
    const showcase = createLookShowcase(api, () => 128, vi.fn());
    showcase.start();
    await flush();
    await vi.advanceTimersByTimeAsync(15_000);
    expect(api.hold).toHaveBeenCalledTimes(2);
    showcase.stop();
    await flush();
    expect(api.release).toHaveBeenCalledTimes(1);
  });
});
