/**
 * "Scanned room", next to the 3D view's other controls (docs/ROOM_SCAN.md,
 * slice 38): draws the applied scan as it looks. Not shown for a rig with no
 * display copy. While on, an opacity slider, so the beams stay readable.
 */
import { Box, CircularProgress, FormControlLabel, Slider, Switch, Typography } from '@mui/material';
import type { ScannedRoomStatus } from './useScannedRoom';

export const SCANNED_ROOM_FAILED = 'The scanned room could not be loaded';

interface ScannedRoomToggleProps {
  available: boolean;
  on: boolean;
  onChange: (on: boolean) => void;
  status: ScannedRoomStatus;
  opacity: number;
  onOpacity: (opacity: number) => void;
}

export default function ScannedRoomToggle({ available, on, onChange, status, opacity, onOpacity }: ScannedRoomToggleProps) {
  if (!available) return null;
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
      <FormControlLabel
        sx={{ mr: 0 }}
        control={<Switch size="small" checked={on} onChange={(event) => onChange(event.target.checked)} />}
        label={<Typography variant="body2">Scanned room</Typography>}
      />
      {on && status === 'loading' && <CircularProgress size={14} aria-label="Loading the scanned room" />}
      {on && status === 'error' && (
        <Typography variant="caption" color="error.main">{SCANNED_ROOM_FAILED}</Typography>
      )}
      {on && (
        <Slider
          size="small"
          sx={{ width: 90 }}
          min={0.1}
          max={1}
          step={0.05}
          value={opacity}
          onChange={(_event, value) => onOpacity(Array.isArray(value) ? value[0] : value)}
          aria-label="Scanned room opacity"
        />
      )}
    </Box>
  );
}
