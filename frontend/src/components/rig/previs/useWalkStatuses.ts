/**
 * Every fixture's latest function walk, for the 3D view's fixture card and
 * walk status overlay. Read from GET /function-walk/summary, the rows the
 * handoff pack and readiness go by. Read when the rig opens and again when
 * asked (a dialog changed something, the overlay was switched on, a card
 * opened); never polled. Reading lights nothing.
 */
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { functionWalkApi } from '../../../services/api';
import type { WalkSummary } from '../../../utils/functionWalk';
import { walkStatusMap } from './walkTint';
import type { FixtureWalkStatus } from './walkTint';

export interface WalkStatuses {
  summary: WalkSummary | null;
  statuses: Map<number, FixtureWalkStatus>;
  /** The summary could not be read. */
  failed: boolean;
  refresh: () => void;
}

/** `rigId` null: a rig that is not stored, which has no walks. */
export default function useWalkStatuses(rigId: number | null): WalkStatuses {
  const [summary, setSummary] = useState<WalkSummary | null>(null);
  const [failed, setFailed] = useState(false);
  const asked = useRef(0);

  const refresh = useCallback(() => {
    if (rigId === null) return;
    const seq = ++asked.current;
    functionWalkApi
      .summary(rigId)
      .then((next) => {
        if (seq !== asked.current) return;
        setSummary(next);
        setFailed(false);
      })
      .catch(() => {
        if (seq === asked.current) setFailed(true);
      });
  }, [rigId]);

  useEffect(() => {
    asked.current += 1;
    setSummary(null);
    setFailed(false);
    refresh();
  }, [refresh]);

  const statuses = useMemo(() => walkStatusMap(summary), [summary]);
  return { summary, statuses, failed, refresh };
}
