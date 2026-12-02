import { Box, Chip, Typography } from '@mui/material';
import type { BuskingReserveTool, BuskingStatus, PaletteStatus } from '../../services/api';

const TOOL_NAMES: Record<BuskingReserveTool, string> = {
  blinders: 'blinders',
  fast_chase: 'fastest chases',
  strobe: 'strobe',
  full_rig: 'full rig',
};

const KIND_NAMES: Record<string, string> = {
  section: 'section look',
  position: 'position',
  colour: 'colour',
  density: 'movement density',
  beam: 'gobo palette',
};

/** "Look changes: holding (1 of 2 bars) · last: colour on bar 17, 3 s ago". */
export function governorText(status: BuskingStatus): string {
  const g = status.governor;
  const last = g.last_change;
  const parts: string[] = [];
  if (g.state === 'holding' && g.bars_since_change !== null) {
    parts.push(`holding (${g.bars_since_change} of ${g.min_hold_bars} bars)`);
  } else {
    parts.push(g.state);
  }
  if (last) {
    const name = KIND_NAMES[last.kind] ?? last.kind;
    parts.push(`last: ${name}${last.recalled ? ' (recalled)' : ''} on bar ${last.bar}, ${Math.round(last.ago_s)} s ago`);
  }
  parts.push(`energy ${g.energy_tier}`);
  return `Look changes: ${parts.join(' · ')}`;
}

/** "Venue: club · full black allowed" or "Venue: stage · fades 0.6 s · key light 30% · no strobe". */
export function venueText(status: BuskingStatus): string {
  const v = status.venue;
  if (v.style === 'club') return 'Venue: club · full black allowed';
  return `Venue: stage · fades ${v.fade_s} s · key light ${Math.round(v.key_floor * 100)}% · no strobe or blackout`;
}

/** "Reserve: 35% · open: blinders · held: fastest chases, strobe, full rig". */
export function restraintText(status: BuskingStatus): string {
  const r = status.restraint;
  const names = (tools: BuskingReserveTool[]) => tools.map((t) => TOOL_NAMES[t] ?? t).join(', ');
  const parts = [`Reserve: ${Math.round(r.level * 100)}%`];
  if (r.open.length) parts.push(`open: ${names(r.open)}`);
  if (r.reserved.length) parts.push(`held: ${names(r.reserved)}`);
  return parts.join(' · ');
}

/**
 * D12b: "Palettes: colour designed (default) · gobo off · position from the looks", or with the
 * libraries on "Palettes: colour purple / gold (pair) · gobo soft texture on 6 heads, 2 waiting
 * for black · position audience (room)". D12c: where the heads' profiles name their gobo slots,
 * the slots in use follow the palette: "gobo soft texture (Dots, Leaves) on 6 heads".
 */
export function palettesText(p: PaletteStatus): string {
  const parts: string[] = [];
  if (p.colour.mode === 'library') {
    parts.push(p.colour.label ? `colour ${p.colour.label} (${p.colour.kind})` : 'colour library, from the next change');
  } else {
    parts.push('colour designed (default)');
  }
  if (p.gobo.mode === 'auto') {
    if (!p.gobo.fixtures) parts.push('gobo: no gobo wheels in this rig');
    else if (!p.gobo.label) parts.push(`gobo on ${p.gobo.fixtures} heads, from the next change`);
    else {
      const waiting = p.gobo.waiting ? `, ${p.gobo.waiting} waiting for black` : '';
      const slots = p.gobo.slots?.length ? ` (${p.gobo.slots.join(', ')})` : '';
      parts.push(`gobo ${p.gobo.label}${slots} on ${p.gobo.fixtures} heads${waiting}`);
    }
  } else {
    parts.push('gobo off');
  }
  if (p.position.mode === 'focus') {
    const room = p.position.room_targets.length ? ' (room)' : '';
    parts.push(p.position.label ? `position ${p.position.label}${room}` : 'position focus, from the next change');
  } else {
    parts.push('position from the looks');
  }
  return `Palettes: ${parts.join(' · ')}`;
}

// D12, read only: the anti-nervous change governor, the venue style and the
// restraint budget. The venue style is set through the API; nothing here fires
// a hit, a flash or a bump.
export default function BuskingStatusView({ status }: { status: BuskingStatus | undefined }) {
  if (!status) return null;
  const recalled = Object.keys(status.governor.identities);
  return (
    <Box component="div" data-testid="busking" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Typography variant="body2" data-testid="busking-governor">{governorText(status)}</Typography>
      <Typography variant="body2" data-testid="busking-venue">{venueText(status)}</Typography>
      <Typography variant="body2" data-testid="busking-restraint">{restraintText(status)}</Typography>
      {status.palettes && (
        <Typography variant="body2" data-testid="busking-palettes">{palettesText(status.palettes)}</Typography>
      )}
      {recalled.length > 0 && (
        <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }}>
          {recalled.map((section) => (
            <Chip key={section} size="small" variant="outlined"
              label={`${section}: ${status.governor.identities[section] ?? 'default'}`} />
          ))}
        </Box>
      )}
    </Box>
  );
}
