import { Box, MenuItem, TextField, Typography } from '@mui/material';
import type { PaletteCapSetting, PaletteCapStatus } from '../../services/api';

export const CAP_LABELS: Record<PaletteCapSetting, string> = {
  '2': '2 colours',
  '3': '3 colours (default)',
  off: 'Off: no cap',
};
const CAP_ORDER: PaletteCapSetting[] = ['2', '3', 'off'];

/** #71: what the cap is holding the rig to, in words. */
export function paletteCapText(cap: PaletteCapStatus): string {
  if (cap.setting === 'off') return 'Colour cap off: every colour source shows as designed';
  const parts = [`Colour cap: ${cap.colours} at a time`];
  if (cap.label) parts.push(cap.label);
  else parts.push('palette from the first frame');
  if (cap.crossfading) parts.push('crossfading');
  else if (cap.waiting) parts.push(`next ${cap.waiting === 'turn' ? 'turn' : 'palette'} on the downbeat`);
  return parts.join(' · ');
}

const swatch = (rgb: number[]) =>
  `rgb(${rgb.map((c) => Math.round(Math.max(0, Math.min(1, c)) * 255)).join(', ')})`;

// #71: the one palette setting with a control: how many key colours the rig
// shows at once. A setting, not a cue: a new palette still lands only on a
// section change or a drop, on the downbeat.
export default function PaletteCapView({
  cap,
  onChange,
  busy = false,
}: {
  cap: PaletteCapStatus | undefined;
  onChange: (setting: PaletteCapSetting) => void;
  busy?: boolean;
}) {
  if (!cap) return null;
  return (
    <Box component="div" data-testid="palette-cap" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
      <TextField
        select
        size="small"
        label="Colours at once"
        value={cap.setting}
        disabled={busy}
        onChange={(e) => onChange(e.target.value as PaletteCapSetting)}
        sx={{ minWidth: 170 }}
      >
        {CAP_ORDER.map((value) => (
          <MenuItem key={value} value={value}>
            {CAP_LABELS[value]}
          </MenuItem>
        ))}
      </TextField>
      {cap.keys && cap.setting !== 'off' && (
        <Box component="div" sx={{ display: 'flex', gap: 0.5 }} aria-hidden>
          {cap.keys.map((k, i) => (
            <Box key={i} component="span" data-swatch sx={{ width: 14, height: 14, borderRadius: '3px', bgcolor: swatch(k) }} />
          ))}
        </Box>
      )}
      <Typography variant="body2" data-testid="palette-cap-text">
        {paletteCapText(cap)}
      </Typography>
    </Box>
  );
}
