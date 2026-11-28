import { useState } from 'react';
import { Alert, Box, Button, Checkbox, CircularProgress, FormControlLabel, Typography } from '@mui/material';
import { Download as DownloadIcon } from '@mui/icons-material';
import axios from 'axios';
import { readinessApi } from '../../services/api';
import { saveBlob } from '../../utils/download';
import { handoffWarning } from '../../utils/readiness';
import PatchSheetButton from './PatchSheetButton';

interface HandoffPackButtonProps {
  rigId: number;
  /** How many readiness checks fail. Any shows a warning line first; it never blocks. */
  failCount?: number | null;
}

/**
 * "Download handoff pack": one zip with the patch, groups, readiness report and the
 * grandMA2 and MVR files (GET /api/rigs/{id}/handoff-pack, docs/HANDOFF_PACK.md).
 * Reads only. One press, no confirm step.
 */
export default function HandoffPackButton({ rigId, failCount }: HandoffPackButtonProps) {
  const [busy, setBusy] = useState(false);
  const [starterPresets, setStarterPresets] = useState(true);
  const [starterCues, setStarterCues] = useState(true);
  const [starterEffects, setStarterEffects] = useState(true);
  const [lookEffects, setLookEffects] = useState(true);
  const [note, setNote] = useState<{ severity: 'success' | 'error'; text: string } | null>(null);
  const warning = handoffWarning(failCount);

  const download = async () => {
    setBusy(true);
    setNote(null);
    try {
      // Cue lists need the presets: with the presets off, both are left out (the cue flag is then
      // left at its default). Both effects files use no preset and go their own way. Trailing
      // defaults (true) are not passed.
      const flags: [boolean?, boolean?, boolean?, boolean?] = [
        starterPresets, !starterPresets || starterCues, starterEffects, lookEffects,
      ];
      while (flags.length && flags[flags.length - 1]) flags.pop();
      const file = await readinessApi.handoffPack(rigId, ...flags);
      saveBlob(file.blob, file.filename);
      setNote({ severity: 'success', text: `${file.filename} downloaded.` });
    } catch (err) {
      const status = axios.isAxiosError(err) ? err.response?.status : undefined;
      setNote({
        severity: 'error',
        text: status === 404 ? 'This rig is no longer there.' : 'The handoff pack did not download. Try again.',
      });
    } finally {
      setBusy(false);
    }
  };

  return (
    <Box data-testid="handoff-pack">
      {warning && (
        <Alert severity="warning" data-testid="handoff-pack-warning" sx={{ mb: 1 }}>
          {warning}
        </Alert>
      )}
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <Button
          variant="outlined"
          size="small"
          startIcon={busy ? <CircularProgress size={14} /> : <DownloadIcon />}
          disabled={busy}
          onClick={() => { void download(); }}
        >
          Download handoff pack
        </Button>
        <PatchSheetButton rigId={rigId} />
        <FormControlLabel
          control={
            <Checkbox
              size="small"
              checked={starterPresets}
              onChange={(event) => setStarterPresets(event.target.checked)}
              inputProps={{ 'aria-label': 'Starter presets (colour, dimmer, beam)' }}
            />
          }
          label={<Typography variant="caption">Starter presets (colour, dimmer, beam)</Typography>}
        />
        <FormControlLabel
          disabled={!starterPresets}
          title={starterPresets ? undefined : 'The cue lists use the starter presets: tick those first.'}
          control={
            <Checkbox
              size="small"
              checked={starterPresets && starterCues}
              onChange={(event) => setStarterCues(event.target.checked)}
              inputProps={{ 'aria-label': 'Starter cue lists (colour and dimmer per group)' }}
            />
          }
          label={<Typography variant="caption">Starter cue lists (colour and dimmer per group)</Typography>}
        />
        <FormControlLabel
          title="Effects use no preset: they come with or without the starter presets."
          control={
            <Checkbox
              size="small"
              checked={starterEffects}
              onChange={(event) => setStarterEffects(event.target.checked)}
              inputProps={{ 'aria-label': 'Starter effects (dimmer wave, circle, tilt wave)' }}
            />
          }
          label={<Typography variant="caption">Starter effects (dimmer wave, circle, tilt wave)</Typography>}
        />
        <FormControlLabel
          title="The app's own named looks as grandMA2 effects, from Effect 501. They use no preset."
          control={
            <Checkbox
              size="small"
              checked={lookEffects}
              onChange={(event) => setLookEffects(event.target.checked)}
              inputProps={{ 'aria-label': 'Look library effects (named looks, per group)' }}
            />
          }
          label={<Typography variant="caption">Look library effects (named looks, per group)</Typography>}
        />
        <Typography variant="caption" color="text.secondary">
          Patch, groups, this report, a printable patch sheet, grandMA2 and MVR files, in one zip.
        </Typography>
      </Box>
      {note && (
        <Alert severity={note.severity} data-testid="handoff-pack-note" sx={{ mt: 1 }} onClose={() => setNote(null)}>
          {note.text}
        </Alert>
      )}
    </Box>
  );
}
