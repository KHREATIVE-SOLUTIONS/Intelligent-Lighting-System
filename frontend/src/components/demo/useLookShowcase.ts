/**
 * Owner demo mode: run the look showcase while `enabled`, and say which look
 * is showing (null when off). Turning it off, or unmounting, stops it and puts
 * back the look from before. See lookShowcase.ts.
 */
import { useEffect, useRef, useState } from 'react';
import { lookLibraryApi } from '../../services/api';
import { createLookShowcase } from './lookShowcase';

export function useLookShowcase(enabled: boolean, getBpm: () => number | null): string | null {
  const [look, setLook] = useState<string | null>(null);
  const bpm = useRef(getBpm);
  useEffect(() => {
    bpm.current = getBpm;
  }, [getBpm]);

  useEffect(() => {
    if (!enabled) return undefined;
    const showcase = createLookShowcase(lookLibraryApi, () => bpm.current(), setLook);
    showcase.start();
    return () => showcase.stop();
  }, [enabled]);

  return enabled ? look : null;
}
