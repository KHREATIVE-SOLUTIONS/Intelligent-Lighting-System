/**
 * The small card a fixture clicked in the 3D view opens: what it is, where it
 * is patched, what its latest function walk said, and the setup actions that
 * fit that answer. Ordinary DOM over the canvas; it sends nothing by being
 * open. Each button hands off to an existing dialog or path
 * (FixtureActions3d), docs/FUNCTION_WALK.md, From the 3D view.
 */
import { useEffect } from 'react';
import { Box, Button, IconButton, Paper, Stack, Typography } from '@mui/material';
import { Close as CloseIcon } from '@mui/icons-material';
import { WALK_STATUS_COLOR, WALK_STATUS_WORDS, walkFixesFor } from './previs/walkTint';
import type { FixtureWalkStatus } from './previs/walkTint';

export interface FixtureCard3dProps {
  name: string;
  /** Model and type, in words. */
  kind: string;
  /** universe.address */
  address: string;
  mode: string | null;
  /** Null where the walk is not known: a rig not stored, or the summary not read (yet). */
  status: FixtureWalkStatus | null;
  /** What to say in place of a status that is null. */
  statusText?: string;
  /** Whether the actions can run here: a stored rig. Without, the card only describes. */
  canAct: boolean;
  /** The identify flash is running, or its request is on its way. */
  identifying?: boolean;
  /** Identify would be refused (the view shows a blackout): the button is off. */
  identifyBlocked?: boolean;
  /** A line under the buttons: what Identify did, or why it could not. */
  message?: string | null;
  /** Escape closes the card; off while a dialog opened from it is on top. */
  escapeCloses?: boolean;
  /** Where to stand, in pixels from the top left of the view. */
  left: number;
  top: number;
  onIdentify: () => void;
  onWalk: () => void;
  onFindAddress: () => void;
  onCheckMode: () => void;
  onClose: () => void;
}

export default function FixtureCard3d({
  name,
  kind,
  address,
  mode,
  status,
  statusText = 'not available for this rig',
  canAct,
  identifying = false,
  identifyBlocked = false,
  message = null,
  escapeCloses = true,
  left,
  top,
  onIdentify,
  onWalk,
  onFindAddress,
  onCheckMode,
  onClose,
}: FixtureCard3dProps) {
  useEffect(() => {
    if (!escapeCloses) return undefined;
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape') onClose();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [escapeCloses, onClose]);

  const fixes = status ? walkFixesFor(status) : { findAddress: false, checkMode: false };

  return (
    <Paper
      role="dialog"
      aria-label={`Fixture ${name}`}
      data-testid="fixture-card-3d"
      elevation={8}
      sx={{
        position: 'absolute',
        left,
        top,
        width: 270,
        p: 1.25,
        zIndex: 5,
        bgcolor: 'rgba(18,20,26,0.94)',
        border: '1px solid rgba(255,255,255,0.14)',
      }}
    >
      <Box sx={{ display: 'flex', alignItems: 'flex-start', gap: 1 }}>
        <Box sx={{ flexGrow: 1, minWidth: 0 }}>
          <Typography variant="subtitle2" noWrap title={name}>{name}</Typography>
          <Typography variant="caption" color="text.secondary" component="div" noWrap title={kind}>
            {kind}
          </Typography>
        </Box>
        <IconButton size="small" aria-label="Close" onClick={onClose} sx={{ mt: -0.5, mr: -0.5 }}>
          <CloseIcon fontSize="small" />
        </IconButton>
      </Box>

      <Typography variant="body2" sx={{ mt: 0.5, fontFamily: 'Consolas, monospace' }}>
        {address}{mode ? ` · ${mode}` : ''}
      </Typography>

      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75, mt: 0.5 }} data-testid="fixture-card-status">
        <Box
          sx={{
            width: 10,
            height: 10,
            borderRadius: '50%',
            flexShrink: 0,
            bgcolor: status ? WALK_STATUS_COLOR[status] : 'transparent',
            opacity: status === 'stale' ? 0.45 : 1,
            border: status === 'stale' ? '1px dashed #bdbdbd' : 'none',
          }}
        />
        <Typography variant="body2">
          {status ? `Walk: ${WALK_STATUS_WORDS[status]}` : `Walk: ${statusText}`}
        </Typography>
      </Box>

      {canAct ? (
        <Stack direction="row" flexWrap="wrap" gap={0.75} sx={{ mt: 1 }}>
          <Button size="small" variant="outlined" disabled={identifying || identifyBlocked} onClick={onIdentify}>
            {identifying ? 'Identifying…' : 'Identify'}
          </Button>
          <Button size="small" variant="outlined" onClick={onWalk}>Walk this fixture</Button>
          {fixes.findAddress && (
            <Button size="small" variant="outlined" color="warning" onClick={onFindAddress}>Find address</Button>
          )}
          {fixes.checkMode && (
            <Button size="small" variant="outlined" color="warning" onClick={onCheckMode}>Check DMX mode</Button>
          )}
        </Stack>
      ) : (
        <Typography variant="caption" color="text.secondary" component="div" sx={{ mt: 1 }}>
          Open a saved rig to identify, walk or fix this light.
        </Typography>
      )}

      {message && (
        <Typography variant="caption" component="div" sx={{ mt: 0.75 }} data-testid="fixture-card-message">
          {message}
        </Typography>
      )}
    </Paper>
  );
}
