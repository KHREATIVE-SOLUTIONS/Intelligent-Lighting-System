import { useState, useCallback, useRef } from 'react';
import {
  Dialog,
  DialogTitle,
  DialogContent,
  DialogActions,
  Button,
  Box,
  Typography,
  Tabs,
  Tab,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  LinearProgress,
  Alert,
  Paper,
  Stack,
  Divider,
  List,
  ListItem,
  ListItemIcon,
  ListItemText,
} from '@mui/material';
import {
  Upload as UploadIcon,
  Download as DownloadIcon,
  CloudUpload as CloudUploadIcon,
  Description as FileIcon,
  CheckCircle as CheckIcon,
  WarningAmber as WarningIcon,
  InsertDriveFile as JsonIcon,
  TableChart as CsvIcon,
  Close as CloseIcon,
  Inventory2 as VenueFileIcon,
  OpenInNew as OpenIcon,
} from '@mui/icons-material';
import { importExportApi, fixturesApi } from '../../services/api';
import type { VenueFileImportResult } from '../../services/api';
import { saveBlob } from '../../utils/download';
import { venueFileSummary } from '../../utils/venueFile';
import VenueFileSettingsOffer from './VenueFileSettingsOffer';
import { ConsoleExportSection } from './ConsoleExportSection';
import axios from 'axios';

export type ImportOutcome =
  | { kind: 'fixture'; fixtureId: number }
  | { kind: 'rig'; rigId: number }
  /** A venue file made a new rig. The dialog stays on its summary; "Open rig" then sends `rig`. */
  | { kind: 'venue'; rigId: number };

interface ImportExportDialogProps {
  open: boolean;
  onClose: () => void;
  rigId?: number;
  onImported?: (outcome: ImportOutcome) => void;
  /** Open on the Export tab. Needs a rigId; read when the dialog mounts. */
  initialTab?: 'import' | 'export';
}

type ImportFormat = 'venue' | 'gdtf' | 'mvr' | 'console';

interface ParsedFixture {
  title: string;
  subtitle: string;
  modes: Array<{ name: string; channelCount: number }>;
}

interface ImportSummary {
  headline: string;
  lines: string[];
  fixture?: ParsedFixture;
  /** Set when the server matched an existing profile instead of writing one. */
  notice?: string;
  /** Fixtures a venue file left out or loaded with a warning, one line each. */
  problems?: string[];
  /** The rig a venue file made, for the "Open rig" button. */
  openRigId?: number;
  /** The venue file's answer, for its output target and audio input offer. */
  venueResult?: VenueFileImportResult;
}

export default function ImportExportDialog({
  open,
  onClose,
  rigId,
  onImported,
  initialTab = 'import',
}: ImportExportDialogProps) {
  const [tab, setTab] = useState(initialTab === 'export' && rigId !== undefined ? 1 : 0);
  const [importFormat, setImportFormat] = useState<ImportFormat>('mvr');
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [importing, setImporting] = useState(false);
  const [exporting, setExporting] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [summary, setSummary] = useState<ImportSummary | null>(null);
  const [isDragging, setIsDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const formatOptions: Array<{
    value: ImportFormat;
    label: string;
    extension: string;
    description: string;
  }> = [
    {
      value: 'venue',
      label: 'Venue file',
      extension: '.ilsvenue',
      description:
        'Loads a venue saved with Save venue file: rig, fixtures, groups, room, focus points and stage plot. It always becomes a new rig; no existing rig is changed.',
    },
    {
      value: 'gdtf',
      label: 'GDTF',
      extension: '.gdtf',
      description: 'Adds one fixture profile to your library.',
    },
    {
      value: 'mvr',
      label: 'MVR',
      extension: '.mvr',
      description: 'Creates a rig with positions and patch from the MVR scene.',
    },
    {
      value: 'console',
      label: 'Console Patch',
      extension: '.xml,.csv',
      description: 'grandMA XML, Hog CSV or Eos CSV. Format is detected from the file.',
    },
  ];

  const activeFormat = formatOptions.find((f) => f.value === importFormat) ?? formatOptions[0];

  const resetState = () => {
    setSelectedFile(null);
    setSummary(null);
    setError(null);
    setSuccess(null);
    setImporting(false);
    setExporting(null);
  };

  const handleTabChange = (_: React.SyntheticEvent, newValue: number) => {
    setTab(newValue);
    resetState();
  };

  const handleFileSelect = (file: File) => {
    setSelectedFile(file);
    setError(null);
    setSuccess(null);
    setSummary(null);
  };

  const handleDragOver = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(true);
  }, []);

  const handleDragLeave = useCallback((e: React.DragEvent) => {
    e.preventDefault();
    e.stopPropagation();
    setIsDragging(false);
  }, []);

  const handleDrop = useCallback(
    (e: React.DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      setIsDragging(false);

      const files = e.dataTransfer.files;
      if (files.length > 0) {
        handleFileSelect(files[0]);
      }
    },
    [importFormat]
  );

  const handleFileInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const files = e.target.files;
    if (files && files.length > 0) {
      handleFileSelect(files[0]);
    }
    e.target.value = '';
  };

  const importGdtf = async (file: File): Promise<{ summary: ImportSummary; outcome: ImportOutcome }> => {
    const result = await fixturesApi.importGDTF(file);
    const fixture = await fixturesApi.get(result.fixture_id);
    const modes = (fixture.modes || []).map((mode) => ({
      name: mode.name,
      channelCount: mode.channel_count,
    }));

    // pan_range/tilt_range fall back to the profile column defaults when the file
    // declares no travel, so they are only worth showing for a head that moves.
    const movesOn = (axis: 'pan' | 'tilt') =>
      (fixture.modes || []).some((mode) =>
        (mode.channels || []).some((channel) => channel.channel_type === axis)
      );
    const travel = [
      movesOn('pan') ? `pan ${fixture.pan_range}°` : null,
      movesOn('tilt') ? `tilt ${fixture.tilt_range}°` : null,
    ].filter(Boolean);

    const created = result.created !== false;

    return {
      summary: {
        headline: result.message,
        notice: created
          ? undefined
          : 'This GDTF ID is already in the library. Nothing was written - what you see below is the profile already stored, not this file.',
        lines: [
          `Fixture type: ${fixture.fixture_type}`,
          ...(travel.length > 0 ? [`Travel: ${travel.join(' / ')}`] : []),
          `${modes.length} mode${modes.length === 1 ? '' : 's'} parsed`,
        ],
        fixture: {
          title: `${fixture.manufacturer} ${fixture.model}`,
          subtitle: fixture.gdtf_id ? `GDTF ID ${fixture.gdtf_id}` : 'Parsed from GDTF',
          modes,
        },
      },
      outcome: { kind: 'fixture', fixtureId: fixture.id },
    };
  };

  const handleImport = async () => {
    if (!selectedFile) return;

    setImporting(true);
    setError(null);
    setSuccess(null);
    setSummary(null);

    try {
      let imported: { summary: ImportSummary; outcome: ImportOutcome };

      switch (importFormat) {
        case 'venue': {
          const result = await importExportApi.importVenueFile(selectedFile);
          imported = {
            summary: { ...venueFileSummary(result), openRigId: result.rig_id, venueResult: result },
            outcome: { kind: 'venue', rigId: result.rig_id },
          };
          break;
        }
        case 'gdtf':
          imported = await importGdtf(selectedFile);
          break;
        case 'mvr': {
          const result = await importExportApi.importMVR(selectedFile);
          imported = {
            summary: {
              headline: result.rig_name,
              lines: [
                `${result.fixtures_imported} fixture${result.fixtures_imported === 1 ? '' : 's'} placed`,
                `${result.gdtf_fixtures_parsed ?? 0} GDTF profile${result.gdtf_fixtures_parsed === 1 ? '' : 's'} parsed`,
              ],
            },
            outcome: { kind: 'rig', rigId: result.rig_id },
          };
          break;
        }
        case 'console': {
          const result = await importExportApi.importConsolePatch(selectedFile);
          imported = {
            summary: {
              headline: result.rig_name,
              lines: [
                `${result.fixtures_imported} fixture${result.fixtures_imported === 1 ? '' : 's'} patched`,
              ],
            },
            outcome: { kind: 'rig', rigId: result.rig_id },
          };
          break;
        }
      }

      setSummary(imported.summary);
      setSuccess(
        imported.summary.notice
          ? `${selectedFile.name} was not imported`
          : `Imported ${selectedFile.name}`
      );
      setSelectedFile(null);
      onImported?.(imported.outcome);
    } catch (err) {
      if (axios.isAxiosError(err)) {
        setError(err.response?.data?.detail || 'Import failed. Please check the file format and try again.');
      } else {
        setError('Import failed. An unexpected error occurred.');
      }
    } finally {
      setImporting(false);
    }
  };

  const triggerDownload = (data: Blob | string, filename: string, mimeType: string) => {
    const blob = typeof data === 'string' ? new Blob([data], { type: mimeType }) : data;
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = filename;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  const handleSaveVenueFile = async () => {
    if (!rigId) return;
    setExporting('venue');
    setError(null);
    setSuccess(null);
    try {
      const { blob, filename } = await importExportApi.exportVenueFile(rigId);
      saveBlob(blob, filename);
      setSuccess(`${filename} saved.`);
    } catch (err) {
      if (axios.isAxiosError(err)) {
        setError(err.response?.data?.detail || 'The venue file did not save.');
      } else {
        setError('The venue file did not save.');
      }
    } finally {
      setExporting(null);
    }
  };

  const handleExportJSON = async () => {
    if (!rigId) return;
    setExporting('json');
    setError(null);
    try {
      const data = await importExportApi.exportJSON(rigId);
      triggerDownload(JSON.stringify(data, null, 2), `rig_${rigId}.json`, 'application/json');
      setSuccess('JSON export downloaded successfully.');
    } catch (err) {
      if (axios.isAxiosError(err)) {
        setError(err.response?.data?.detail || 'JSON export failed.');
      } else {
        setError('JSON export failed.');
      }
    } finally {
      setExporting(null);
    }
  };

  const handleExportCSV = async () => {
    if (!rigId) return;
    setExporting('csv');
    setError(null);
    try {
      const data = await importExportApi.exportCSV(rigId);
      triggerDownload(data, `rig_${rigId}.csv`, 'text/csv');
      setSuccess('CSV export downloaded successfully.');
    } catch (err) {
      if (axios.isAxiosError(err)) {
        setError(err.response?.data?.detail || 'CSV export failed.');
      } else {
        setError('CSV export failed.');
      }
    } finally {
      setExporting(null);
    }
  };

  return (
    <Dialog open={open} onClose={onClose} maxWidth="sm" fullWidth>
      <DialogTitle sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
        Import / Export
      </DialogTitle>

      <Tabs
        value={tab}
        onChange={handleTabChange}
        sx={{ px: 3, borderBottom: 1, borderColor: 'divider' }}
      >
        <Tab icon={<UploadIcon />} iconPosition="start" label="Import" />
        {rigId !== undefined && (
          <Tab icon={<DownloadIcon />} iconPosition="start" label="Export" />
        )}
      </Tabs>

      <DialogContent sx={{ minHeight: 320 }}>
        {error && (
          <Alert severity="error" sx={{ mb: 2 }} onClose={() => setError(null)}>
            {error}
          </Alert>
        )}
        {success && (
          <Alert severity="success" sx={{ mb: 2 }} onClose={() => setSuccess(null)}>
            {success}
          </Alert>
        )}

        {/* Import Tab */}
        {tab === 0 && (
          <Box>
            <FormControl fullWidth sx={{ mb: 3 }}>
              <InputLabel>Import Format</InputLabel>
              <Select
                value={importFormat}
                onChange={(e) => {
                  setImportFormat(e.target.value as ImportFormat);
                  setSelectedFile(null);
                  setSummary(null);
                }}
                label="Import Format"
              >
                {formatOptions.map((opt) => (
                  <MenuItem key={opt.value} value={opt.value}>
                    {opt.label} ({opt.extension})
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
              {activeFormat.description}
            </Typography>

            {/* Drag-and-drop area */}
            <Paper
              variant="outlined"
              onDragOver={handleDragOver}
              onDragLeave={handleDragLeave}
              onDrop={handleDrop}
              onClick={() => fileInputRef.current?.click()}
              sx={{
                p: 4,
                textAlign: 'center',
                cursor: 'pointer',
                borderStyle: 'dashed',
                borderWidth: 2,
                borderColor: isDragging ? 'primary.main' : 'divider',
                bgcolor: isDragging ? 'action.hover' : 'background.default',
                transition: 'all 0.2s',
                '&:hover': {
                  borderColor: 'primary.light',
                  bgcolor: 'action.hover',
                },
              }}
            >
              <input
                ref={fileInputRef}
                type="file"
                accept={activeFormat.extension}
                onChange={handleFileInputChange}
                style={{ display: 'none' }}
              />
              <CloudUploadIcon sx={{ fontSize: 48, color: 'text.secondary', mb: 1 }} />
              <Typography variant="body1" gutterBottom>
                {selectedFile
                  ? selectedFile.name
                  : 'Drag and drop a file here, or click to browse'}
              </Typography>
              <Typography variant="caption" color="text.secondary">
                Accepted format: {activeFormat.extension}
              </Typography>
            </Paper>

            {/* File info */}
            {selectedFile && (
              <Box sx={{ mt: 2 }}>
                <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }}>
                  <FileIcon color="primary" fontSize="small" />
                  <Typography variant="body2" fontWeight="bold">
                    {selectedFile.name}
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    ({(selectedFile.size / 1024).toFixed(1)} KB)
                  </Typography>
                </Stack>
                <Typography variant="caption" color="text.secondary">
                  The file is parsed by the server on import; what it found is shown here
                  afterwards.
                </Typography>
              </Box>
            )}

            {/* Server-side parse result */}
            {summary && (
              <Box sx={{ mt: 2 }}>
                <Divider sx={{ mb: 2 }} />
                <Stack direction="row" alignItems="center" spacing={1}>
                  {summary.notice ? (
                    <WarningIcon color="warning" fontSize="small" />
                  ) : (
                    <CheckIcon color="success" fontSize="small" />
                  )}
                  <Typography variant="subtitle2">{summary.headline}</Typography>
                </Stack>

                {summary.notice && (
                  <Alert severity="warning" sx={{ mt: 1 }}>
                    {summary.notice}
                  </Alert>
                )}

                {summary.fixture && (
                  <Box sx={{ mt: 1 }}>
                    <Typography variant="body2" fontWeight="bold">
                      {summary.fixture.title}
                    </Typography>
                    <Typography variant="caption" color="text.secondary">
                      {summary.fixture.subtitle}
                    </Typography>
                  </Box>
                )}

                <List dense>
                  {summary.lines.map((line) => (
                    <ListItem key={line} disableGutters sx={{ py: 0 }}>
                      <ListItemText primaryTypographyProps={{ variant: 'body2' }} primary={line} />
                    </ListItem>
                  ))}
                </List>

                {summary.problems && summary.problems.length > 0 && (
                  <Alert severity="warning" sx={{ mt: 1 }} data-testid="venue-file-problems">
                    <Typography variant="body2" fontWeight="bold">
                      {summary.problems.length} fixture{summary.problems.length === 1 ? '' : 's'} to check
                    </Typography>
                    <List dense disablePadding>
                      {summary.problems.map((line, i) => (
                        <ListItem key={i} disableGutters sx={{ py: 0 }}>
                          <ListItemText primaryTypographyProps={{ variant: 'body2' }} primary={line} />
                        </ListItem>
                      ))}
                    </List>
                  </Alert>
                )}

                {summary.venueResult && <VenueFileSettingsOffer result={summary.venueResult} />}

                {summary.openRigId !== undefined && (
                  <Button
                    sx={{ mt: 1 }}
                    variant="outlined"
                    startIcon={<OpenIcon />}
                    onClick={() => onImported?.({ kind: 'rig', rigId: summary.openRigId as number })}
                  >
                    Open rig
                  </Button>
                )}

                {summary.fixture && summary.fixture.modes.length > 0 && (
                  <List dense>
                    {summary.fixture.modes.map((mode) => (
                      <ListItem key={mode.name} disableGutters>
                        <ListItemIcon sx={{ minWidth: 36 }}>
                          <FileIcon fontSize="small" color="disabled" />
                        </ListItemIcon>
                        <ListItemText
                          primary={mode.name}
                          secondary={`${mode.channelCount} channels`}
                        />
                      </ListItem>
                    ))}
                  </List>
                )}

                {summary.fixture && summary.fixture.modes.length === 0 && (
                  <Alert severity="warning" sx={{ mt: 1 }}>
                    The server parsed no modes from this file, so the profile has no channels.
                  </Alert>
                )}
              </Box>
            )}

            {importing && <LinearProgress sx={{ mt: 2 }} />}
          </Box>
        )}

        {/* Export Tab */}
        {tab === 1 && rigId !== undefined && (
          <Box>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 3 }}>
              Export rig #{rigId} in your preferred format. The export will include all fixtures,
              patch assignments, positions, and configuration data.
            </Typography>

            <Stack spacing={2}>
              <Button
                variant="outlined"
                size="large"
                fullWidth
                startIcon={<VenueFileIcon />}
                onClick={handleSaveVenueFile}
                disabled={exporting !== null}
                sx={{ justifyContent: 'flex-start', py: 2 }}
              >
                <Box sx={{ textAlign: 'left' }}>
                  <Typography variant="body1" fontWeight="bold">
                    Save venue file
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    The whole venue as one .ilsvenue file, to load on another PC or after a reinstall
                  </Typography>
                </Box>
              </Button>

              <Button
                variant="outlined"
                size="large"
                fullWidth
                startIcon={<JsonIcon />}
                onClick={handleExportJSON}
                disabled={exporting !== null}
                sx={{ justifyContent: 'flex-start', py: 2 }}
              >
                <Box sx={{ textAlign: 'left' }}>
                  <Typography variant="body1" fontWeight="bold">
                    Export as JSON
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Full rig data for backup or transfer between systems
                  </Typography>
                </Box>
              </Button>

              <Button
                variant="outlined"
                size="large"
                fullWidth
                startIcon={<CsvIcon />}
                onClick={handleExportCSV}
                disabled={exporting !== null}
                sx={{ justifyContent: 'flex-start', py: 2 }}
              >
                <Box sx={{ textAlign: 'left' }}>
                  <Typography variant="body1" fontWeight="bold">
                    Export as CSV
                  </Typography>
                  <Typography variant="caption" color="text.secondary">
                    Spreadsheet-compatible patch sheet for documentation
                  </Typography>
                </Box>
              </Button>
            </Stack>

            {exporting && <LinearProgress sx={{ mt: 2 }} />}

            <Divider sx={{ my: 3 }} />
            <ConsoleExportSection target={{ rigId }} />
          </Box>
        )}
      </DialogContent>

      <DialogActions>
        <Button onClick={onClose} startIcon={<CloseIcon />}>
          Close
        </Button>
        {tab === 0 && (
          <Button
            variant="contained"
            onClick={handleImport}
            disabled={!selectedFile || importing}
            startIcon={<UploadIcon />}
          >
            {importing ? 'Importing...' : importFormat === 'venue' ? 'Load venue file' : 'Import'}
          </Button>
        )}
      </DialogActions>
    </Dialog>
  );
}
