import { Box, Chip, Typography } from '@mui/material';
import type { GroupDimmerLinkedEffect, GroupDimmerMoveLinkStatus } from '../../services/api';

/** "2 beats", "1/2 beat". */
export function beatsText(beats: number): string {
  if (Math.abs(beats - 0.5) < 1e-6) return '1/2 beat';
  if (Math.abs(beats - 0.25) < 1e-6) return '1/4 beat';
  const rounded = Math.round(beats * 100) / 100;
  return `${rounded} ${rounded === 1 ? 'beat' : 'beats'}`;
}

/** One linked effect: its group, the order it takes from the movement, and where it is in its lap. */
export function linkText(row: GroupDimmerLinkedEffect): string {
  const state = row.state === 'linked' ? 'Linked to movement' : row.state === 'holding'
    ? 'Linked to movement (movement stopped, running on)' : 'Linked to movement (waiting for one)';
  const parts = [`${state}: group ${row.group}`];
  if (row.order.length) parts.push(`order ${row.order.join(' → ')}`);
  if (row.phase !== null) parts.push(`phase ${Math.round(row.phase * 100)}%`);
  if (row.lap_beats) parts.push(`lap ${beatsText(row.lap_beats)}`);
  return parts.join(' · ');
}

/** Move in black on or off, with its wait, and how many heads are waiting dark right now. */
export function mibText(status: GroupDimmerMoveLinkStatus): string {
  const { mib } = status;
  if (!mib.enabled) return 'Move in black: off';
  const waiting = mib.waiting === 1 ? '1 fixture waiting in black' : `${mib.waiting} fixtures waiting in black`;
  return `Move in black: on (waits up to ${beatsText(mib.max_wait_beats)}) · ${waiting}`;
}

// D10, read only: move in black and the dimmer effects that roll with the heads'
// movement. Settings go through the API; there is nothing to hit, flash or bump here.
export default function MoveLinkStatusView({ status }: { status: GroupDimmerMoveLinkStatus | undefined }) {
  if (!status) return null;
  return (
    <Box component="div" data-testid="move-link" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Typography variant="body2" data-testid="mib-line">
        {mibText(status)}
      </Typography>
      {status.linked.map((row) => (
        <Typography variant="body2" key={row.group} data-testid={`link-${row.group}`}>
          {linkText(row)}
        </Typography>
      ))}
      {status.auto_linked && (
        <Typography variant="body2" data-testid="auto-link">
          Automatic chase linked to movement
        </Typography>
      )}
      <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
        <Chip
          size="small"
          variant="outlined"
          data-testid="movement-chip"
          label={status.movement.running && status.movement.look
            ? `Movement ${status.movement.look} · ${status.movement.phases} phases`
            : 'No movement wave'}
        />
        {!status.link_enabled && <Chip size="small" variant="outlined" label="Link off" />}
      </Box>
    </Box>
  );
}
