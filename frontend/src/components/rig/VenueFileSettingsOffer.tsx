// The output target and audio input a loaded venue file carries (docs/VENUE_FILE.md). They are
// this PC's settings, not the rig's, so loading never applies them: the operator ticks the box
// (off by default) and presses Apply. The server sends nothing to any device on the way.
import { useState } from 'react';
import { Alert, Box, Button, Checkbox, FormControlLabel, List, ListItem, ListItemText, Typography } from '@mui/material';
import { importExportApi } from '../../services/api';
import type { VenueFileImportResult } from '../../services/api';
import axios from 'axios';
import { venueFileSettings, venueSettingsApplied } from '../../utils/venueFile';

export const APPLY_LABEL = 'Apply output target and audio input from this file';

export default function VenueFileSettingsOffer({ result }: { result: VenueFileImportResult }) {
  const { lines, notes, toApply } = venueFileSettings(result);
  const [chosen, setChosen] = useState(false);
  const [applying, setApplying] = useState(false);
  const [applied, setApplied] = useState<string[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  if (lines.length === 0 && notes.length === 0) return null;

  const apply = async () => {
    if (!toApply) return;
    setApplying(true);
    setError(null);
    try {
      setApplied(venueSettingsApplied(await importExportApi.applyVenueFileSettings(toApply)));
    } catch (e) {
      const detail = axios.isAxiosError(e) ? e.response?.data?.detail : undefined;
      setError(typeof detail === 'string' ? detail : 'The settings could not be applied.');
    } finally {
      setApplying(false);
    }
  };

  return (
    <Box sx={{ mt: 1 }} data-testid="venue-file-settings">
      <Typography variant="body2" fontWeight="bold">This PC&apos;s settings</Typography>
      <List dense disablePadding>
        {[...lines, ...notes].map((line) => (
          <ListItem key={line} disableGutters sx={{ py: 0 }}>
            <ListItemText primaryTypographyProps={{ variant: 'body2' }} primary={line} />
          </ListItem>
        ))}
      </List>
      {toApply && applied === null && (
        <>
          <FormControlLabel
            control={<Checkbox checked={chosen} onChange={(e) => setChosen(e.target.checked)} />}
            label={APPLY_LABEL}
          />
          <Button size="small" variant="outlined" disabled={!chosen || applying} onClick={apply}>
            Apply
          </Button>
        </>
      )}
      {applied && (
        <Alert severity="info" sx={{ mt: 1 }} data-testid="venue-file-settings-applied">
          {applied.map((line) => (
            <Typography key={line} variant="body2">{line}</Typography>
          ))}
        </Alert>
      )}
      {error && <Alert severity="error" sx={{ mt: 1 }}>{error}</Alert>}
    </Box>
  );
}
