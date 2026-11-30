/**
 * "Scanned room", next to the 3D view's other controls (docs/ROOM_SCAN.md,
 * slice 38): draws the applied scan as it looks. Not shown for a rig with no
 * display copy. While on, an opacity slider, so the beams stay readable, and
 * for a point cloud's copy (slice 39) a point size slider.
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
  /** A point cloud's copy (slice 39): offer a point size slider, in metres. */
  points?: boolean;
  pointSize?: number;
  onPointSize?: (size: number) => void;
}

/** The point size slider's range, metres. three scales it with distance, so the top end is generous. */
export const POINT_SIZE_MIN = 0.005;
export const POINT_SIZE_MAX = 0.15;

export default function ScannedRoomToggle({
  available, on, onChange, status, opacity, onOpacity, points = false, pointSize, onPointSize,
}: ScannedRoomToggleProps) {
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
      {on && points && onPointSize && pointSize != null && (
        <Slider
          size="small"
          sx={{ width: 90 }}
          min={POINT_SIZE_MIN}
          max={POINT_SIZE_MAX}
          step={0.005}
          value={pointSize}
          onChange={(_event, value) => onPointSize(Array.isArray(value) ? value[0] : value)}
          aria-label="Scanned room point size"
          valueLabelDisplay="auto"
          valueLabelFormat={(value) => `${Math.round(value * 1000) / 10} cm`}
        />
      )}
    </Box>
  );
}
