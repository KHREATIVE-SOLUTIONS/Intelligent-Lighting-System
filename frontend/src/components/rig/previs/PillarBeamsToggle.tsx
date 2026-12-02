/**
 * "Pillars block beams", next to the 3D view's room controls (docs/ROOM_SCAN.md,
 * slice 46). On by default: a beam ends on the first pillar in its way. Not
 * shown for a room with no pillars. While on, how many of the beams drawn a
 * pillar stops, read from a ref the fixtures write in the frame loop and
 * polled four times a second, so the view itself never re-renders for it.
 */
import { useEffect, useState } from 'react';
import type { MutableRefObject } from 'react';
import { Box, FormControlLabel, Switch, Tooltip, Typography } from '@mui/material';

/** How often the count is read, in milliseconds. */
export const BLOCKED_POLL_MS = 250;

interface PillarBeamsToggleProps {
  /** How many pillars the room has that can be drawn. */
  pillarCount: number;
  /** Pillars are drawn with the venue; hidden, they block nothing. */
  venueShown: boolean;
  on: boolean;
  onChange: (on: boolean) => void;
  /** Ids of fixtures whose drawn beam a pillar stops. */
  blocked: MutableRefObject<Set<number>>;
  /**
   * Slice 49: one plain line on what the crowd cannot see past the pillars
   * (crowdSightline.ts), or null when there is nothing to say. Read only.
   */
  sightline?: string | null;
}

/** "3 beams blocked by pillars". */
export function blockedWords(count: number): string {
  return `${count} beam${count === 1 ? '' : 's'} blocked by pillars`;
}

export default function PillarBeamsToggle({
  pillarCount, venueShown, on, onChange, blocked, sightline = null,
}: PillarBeamsToggleProps) {
  const counting = on && venueShown && pillarCount > 0;
  const [count, setCount] = useState(0);
  useEffect(() => {
    if (!counting) {
      setCount(0);
      return undefined;
    }
    const read = () => setCount(blocked.current.size);
    read();
    const timer = window.setInterval(read, BLOCKED_POLL_MS);
    return () => window.clearInterval(timer);
  }, [counting, blocked]);

  if (pillarCount <= 0) return null;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <Tooltip
        describeChild
        title={venueShown
          ? 'A beam ends on the first pillar in its way, and its pool lands on the pillar.'
          : 'Pillars are drawn with the venue: show the venue for them to block beams.'}
      >
        <FormControlLabel
          sx={{ mr: 0 }}
          control={<Switch size="small" checked={on} onChange={(event) => onChange(event.target.checked)} />}
          label={<Typography variant="body2">Pillars block beams</Typography>}
        />
      </Tooltip>
      {counting && (
        <Typography variant="caption" color="text.secondary" data-testid="pillar-blocked-count">
          {blockedWords(count)}
        </Typography>
      )}
      {sightline && (
        <Typography variant="caption" color="text.secondary" data-testid="pillar-crowd-sightline">
          {sightline}
        </Typography>
      )}
    </Box>
  );
}
