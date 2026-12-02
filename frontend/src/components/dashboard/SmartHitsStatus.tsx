import { Box, Chip, Typography } from '@mui/material';
import type { SmartHitRecord, SmartHitsStatus, SmartHitType } from '../../services/api';

export const HIT_LABELS: Record<SmartHitType, string> = {
  drop: 'Drop hit (whole rig)',
  impact: 'Impact bump',
  accent: 'Accent bump',
  pop: 'Audience pop',
};

/** "bar 12 beat 1", or '' without a position. */
function atText(at: SmartHitRecord['at']): string {
  return at ? `bar ${at.bar + 1} beat ${at.beat}` : '';
}

/** "1.2 s ago", "just now". */
export function agoText(seconds: number): string {
  if (seconds < 0.5) return 'just now';
  if (seconds < 60) return `${Math.round(seconds * 10) / 10} s ago`;
  return `${Math.round(seconds / 60)} min ago`;
}

/** The last hit: its type, when, where in the bar, and on how many fixtures. */
export function lastHitText(status: SmartHitsStatus): string {
  const hit = status.last_hit;
  if (!hit) return 'Last hit: none yet';
  const parts = [`Last hit: ${HIT_LABELS[hit.type] ?? hit.type}`, agoText(hit.ago_s)];
  const at = atText(hit.at);
  if (at) parts.push(`on ${at}`);
  parts.push(hit.fixture_count === 1 ? '1 fixture' : `${hit.fixture_count} fixtures`);
  if (hit.type === 'drop' && hit.late_ms !== null) parts.push(`${Math.round(hit.late_ms)} ms after the beat`);
  return parts.join(' · ');
}

/** The next anticipated drop: when, from what, and whether the rig is draining for it. */
export function nextDropText(status: SmartHitsStatus): string {
  const next = status.next_drop;
  if (!next) {
    return status.build.watching
      ? `Next drop: watching a build (${Math.round(status.build.confidence * 100)}%)`
      : 'Next drop: none anticipated';
  }
  const source = next.source === 'predicted' ? 'predicted' : next.source === 'build' ? 'from the build' : 'detected';
  const phase = next.phase === 'drain' ? ' · draining' : next.phase === 'black' ? ' · blackout' : '';
  const when = next.in_beats > 0
    ? `in ${Math.round(next.in_beats * 10) / 10} beats (${Math.round(next.in_s * 10) / 10} s)`
    : 'now';
  const at = atText(next.at);
  return `Next drop: ${when}${at ? ` on ${at}` : ''} · ${source} ${Math.round(next.confidence * 100)}%${phase}`;
}

// D11, read only: the hits the show places by itself. Settings go through the
// API; there is nothing to hit, flash or bump here.
export default function SmartHitsStatusView({ status }: { status: SmartHitsStatus | undefined }) {
  if (!status) return null;
  return (
    <Box component="div" data-testid="smart-hits" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Typography variant="body2" data-testid="hits-state">
        {status.enabled
          ? `Smart hits: on · sensitivity ${Math.round(status.sensitivity * 100)}%`
          : 'Smart hits: off'}
      </Typography>
      {status.enabled && (
        <>
          <Typography variant="body2" data-testid="hits-last">{lastHitText(status)}</Typography>
          <Typography variant="body2" data-testid="hits-next">{nextDropText(status)}</Typography>
          <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
            {(Object.keys(HIT_LABELS) as SmartHitType[]).map((type) => (
              <Chip key={type} size="small" variant="outlined" label={`${type} ${status.counts[type] ?? 0}`} />
            ))}
            {status.skipped_for_flash_limit > 0 && (
              <Chip size="small" variant="outlined" data-testid="hits-skipped"
                label={`${status.skipped_for_flash_limit} skipped (flash limit)`} />
            )}
            {status.debounced > 0 && (
              <Chip size="small" variant="outlined" label={`${status.debounced} debounced`} />
            )}
          </Box>
        </>
      )}
    </Box>
  );
}
