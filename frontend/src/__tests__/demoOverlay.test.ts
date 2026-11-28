import { describe, expect, it, vi } from 'vitest';
import { canFullscreen, emptyReadout, ingestReadout, sectionLabel, toggleFullscreen } from '../components/demo/demoOverlay';
import type { FullscreenDoc } from '../components/demo/demoOverlay';

describe('demo overlay readout', () => {
  it('takes tempo and normalised level, ignoring junk', () => {
    const r = emptyReadout();
    ingestReadout(r, { beat: { bpm: 128 }, frequency: { normalized_energy: 1.4 } });
    expect(r).toEqual({ bpm: 128, level: 1 });
    ingestReadout(r, { beat: { bpm: 'fast' }, frequency: {} });
    expect(r).toEqual({ bpm: 128, level: 1 });
    ingestReadout(r, null);
    ingestReadout(r, { beat: { bpm: 999 } });
    expect(r.bpm).toBe(128);
  });

  it('falls back to RMS, scaled', () => {
    const r = emptyReadout();
    ingestReadout(r, { frequency: { rms_energy: 0.1 } });
    expect(r.level).toBeCloseTo(0.3);
  });

  it('labels sections', () => {
    expect(sectionLabel('build_up')).toBe('Build up');
    expect(sectionLabel('DROP')).toBe('Drop');
    expect(sectionLabel(null)).toBe('');
    expect(sectionLabel('UNKNOWN')).toBe('');
  });
});

describe('fullscreen toggle', () => {
  const makeDoc = (enabled = true): FullscreenDoc & { fullscreenElement: Element | null } => {
    const doc: FullscreenDoc & { fullscreenElement: Element | null } = {
      fullscreenEnabled: enabled,
      fullscreenElement: null,
      documentElement: { requestFullscreen: vi.fn(async () => { doc.fullscreenElement = {} as Element; }) },
      exitFullscreen: vi.fn(async () => { doc.fullscreenElement = null; }),
    };
    return doc;
  };

  it('enters, then leaves', async () => {
    const doc = makeDoc();
    expect(await toggleFullscreen(doc)).toBe(true);
    expect(await toggleFullscreen(doc)).toBe(false);
    expect(doc.exitFullscreen).toHaveBeenCalledTimes(1);
  });

  it('does nothing without the API', async () => {
    const doc = makeDoc(false);
    expect(canFullscreen(doc)).toBe(false);
    expect(await toggleFullscreen(doc)).toBe(false);
    expect(doc.documentElement.requestFullscreen).not.toHaveBeenCalled();
  });

  it('stays put when the browser refuses', async () => {
    const doc = makeDoc();
    doc.documentElement.requestFullscreen = vi.fn(async () => { throw new Error('denied'); });
    expect(await toggleFullscreen(doc)).toBe(false);
  });
});
