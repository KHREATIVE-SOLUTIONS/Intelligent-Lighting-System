// Import Open Fixture Library .json files from disk (docs/OFL_IMPORT.md). For a venue patch that
// names a fixture the library lacks when no GDTF exists. Works offline: the files are the
// definitions. Every created profile is listed with its modes and warnings; skipped files say why.
import { useRef, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  FormControlLabel,
  List,
  ListItem,
  ListItemText,
  TextField,
  Typography,
} from '@mui/material';
import { UploadFile as UploadFileIcon } from '@mui/icons-material';
import axios from 'axios';
import { fixturesApi } from '../../services/api';
import RematchStep from './RematchStep';
import type { OflImportResult } from '../../services/api';

interface Props {
  /** Called after an import wrote at least one profile, so the library can refresh. */
  onImported?: () => void;
  /** Open the dialog on mount (the readiness check links here for a fixture with no profile). */
  defaultOpen?: boolean;
  /** Start with Replace existing ticked (/fixtures?replace=1: a fuller file for a profile in use). */
  defaultReplace?: boolean;
}

const modeSummary = (modes: Array<{ name: string; channel_count: number }>): string =>
  modes.map((m) => `${m.name} (${m.channel_count} ch)`).join(', ');

export default function OflImportButton({ onImported, defaultOpen = false, defaultReplace = false }: Props) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [open, setOpen] = useState(defaultOpen);
  const [files, setFiles] = useState<File[]>([]);
  const [manufacturer, setManufacturer] = useState('');
  const [replace, setReplace] = useState(defaultReplace);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<OflImportResult | null>(null);

  const close = () => {
    if (busy) return;
    setOpen(false);
    setFiles([]);
    setError('');
    setResult(null);
  };

  const handleImport = async () => {
    if (files.length === 0) return;
    setBusy(true);
    setError('');
    setResult(null);
    try {
      const data = await fixturesApi.importOFL(files, { manufacturer, replace });
      setResult(data);
      if (data.created.length > 0) onImported?.();
    } catch (err) {
      setError(
        (axios.isAxiosError(err) && typeof err.response?.data?.detail === 'string'
          ? err.response.data.detail
          : '') || 'The import failed. Nothing was added to the library.'
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <Button variant="outlined" startIcon={<UploadFileIcon />} onClick={() => setOpen(true)}>
        Import OFL fixture
      </Button>

      <Dialog open={open} onClose={close} maxWidth="sm" fullWidth>
        <DialogTitle>Import Open Fixture Library files</DialogTitle>
        <DialogContent>
          <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
            Pick one or more fixture .json files downloaded from open-fixture-library.org or its
            GitHub repository. Nothing is fetched online.
          </Typography>

          <input
            ref={inputRef}
            type="file"
            accept=".json,application/json"
            multiple
            hidden
            data-testid="ofl-file-input"
            onChange={(e) => {
              setFiles(Array.from(e.target.files ?? []));
              setResult(null);
              setError('');
            }}
          />
          <Box sx={{ display: 'flex', alignItems: 'center', gap: 2, mb: 2 }}>
            <Button variant="outlined" onClick={() => inputRef.current?.click()} disabled={busy}>
              Choose files
            </Button>
            <Typography variant="body2" data-testid="ofl-file-count">
              {files.length === 0
                ? 'No files chosen'
                : files.length === 1
                  ? files[0].name
                  : `${files.length} files chosen`}
            </Typography>
          </Box>

          <TextField
            size="small"
            fullWidth
            label="Manufacturer"
            helperText="Used only for files that do not name their manufacturer"
            value={manufacturer}
            onChange={(e) => setManufacturer(e.target.value)}
            sx={{ mb: 1 }}
          />
          <FormControlLabel
            control={<Checkbox checked={replace} onChange={(e) => setReplace(e.target.checked)} />}
            label="Replace existing profiles with the same manufacturer and name"
          />

          {error && (
            <Alert severity="error" sx={{ mt: 2 }}>
              {error}
            </Alert>
          )}

          {result && (
            <Box sx={{ mt: 2 }} data-testid="ofl-import-result">
              <Typography variant="subtitle2">
                {result.created.length} created, {result.skipped.length} skipped
              </Typography>
              <List dense>
                {result.created.map((entry) => (
                  <ListItem key={`created-${entry.file}`} alignItems="flex-start" disableGutters>
                    <ListItemText
                      primary={`${entry.replaced ? 'Replaced' : 'Created'}: ${entry.manufacturer} ${entry.model}`}
                      secondary={
                        <>
                          {`${entry.file} - ${modeSummary(entry.modes)}`}
                          {entry.warnings.map((warning, index) => (
                            <Typography
                              key={`${index}-${warning}`}
                              component="span"
                              variant="body2"
                              color="warning.main"
                              display="block"
                            >
                              Warning: {warning}
                            </Typography>
                          ))}
                        </>
                      }
                    />
                  </ListItem>
                ))}
                {result.skipped.map((entry) => (
                  <ListItem key={`skipped-${entry.file}`} alignItems="flex-start" disableGutters>
                    <ListItemText
                      primary={`Skipped: ${entry.manufacturer} ${entry.model}`}
                      secondary={`${entry.file} - ${entry.reason}`}
                    />
                  </ListItem>
                ))}
              </List>
            </Box>
          )}
          {result && result.created.length > 0 && (
            <RematchStep libraryProfileIds={result.created.map((entry) => entry.fixture_id)} />
          )}
        </DialogContent>
        <DialogActions>
          <Button onClick={close} disabled={busy}>
            Close
          </Button>
          <Button variant="contained" onClick={handleImport} disabled={busy || files.length === 0}>
            {busy ? 'Importing...' : 'Import'}
          </Button>
        </DialogActions>
      </Dialog>
    </>
  );
}
