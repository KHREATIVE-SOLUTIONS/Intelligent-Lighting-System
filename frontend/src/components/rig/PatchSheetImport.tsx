/**
 * Patch sheet import: a CSV, spreadsheet, text table, PDF or a photo of a
 * printed sheet, previewed before anything is written.
 *
 * A photo is read by the server's local OCR. Its table comes back cell by
 * cell; cells the engine was unsure of are highlighted and every cell can be
 * corrected here. Import then sends the corrected table as CSV with
 * from_photo=true, so the new rig's fixtures stay marked unconfirmed: fixing a
 * cell on screen is not the same as checking it against the sheet.
 */
import { useMemo, useRef, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  LinearProgress,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  TextField,
  Tooltip,
  Typography,
} from '@mui/material';
import {
  PhotoCamera as CameraIcon,
  UploadFile as UploadFileIcon,
  Upload as UploadIcon,
} from '@mui/icons-material';
import axios from 'axios';
import { importExportApi, type PatchSheetPreview } from '../../services/api';

export const SHEET_ACCEPT = '.csv,.tsv,.xlsx,.txt,.pdf,image/*';

/** A CSV of the (corrected) OCR grid, header first. */
export function gridToCsv(rows: string[][]): string {
  const quote = (text: string) => (/[",\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text);
  return rows.map((row) => row.map(quote).join(',')).join('\n') + '\n';
}

/** "row:column" of every cell to check, from the server's list. */
export function doubtfulKeys(preview: PatchSheetPreview | null): Map<string, string> {
  const keys = new Map<string, string>();
  for (const cell of preview?.ocr?.doubtful ?? []) keys.set(`${cell.row}:${cell.column}`, cell.reason);
  return keys;
}

interface PatchSheetImportProps {
  onImported?: (rigId: number) => void;
}

function errorText(err: unknown, fallback: string): string {
  if (axios.isAxiosError(err)) return err.response?.data?.detail || fallback;
  return fallback;
}

export default function PatchSheetImport({ onImported }: PatchSheetImportProps) {
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<PatchSheetPreview | null>(null);
  const [grid, setGrid] = useState<string[][]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const cameraRef = useRef<HTMLInputElement>(null);

  const doubtful = useMemo(() => doubtfulKeys(preview), [preview]);
  const edited = useMemo(() => {
    const original = preview?.ocr?.rows;
    if (!original) return 0;
    let count = 0;
    grid.forEach((row, r) => row.forEach((text, c) => {
      if (text !== (original[r]?.[c]?.text ?? '')) count += 1;
    }));
    return count;
  }, [grid, preview]);

  const read = async (picked: File) => {
    setFile(picked);
    setPreview(null);
    setGrid([]);
    setError(null);
    setDone(null);
    setBusy(true);
    try {
      const result = await importExportApi.previewPatchSheet(picked);
      setPreview(result);
      setGrid(result.ocr ? result.ocr.rows.map((row) => row.map((cell) => cell.text)) : []);
    } catch (err) {
      setError(errorText(err, 'The patch sheet could not be read.'));
    } finally {
      setBusy(false);
    }
  };

  const onPick = (e: React.ChangeEvent<HTMLInputElement>) => {
    const picked = e.target.files?.[0];
    e.target.value = '';
    if (picked) void read(picked);
  };

  const editCell = (r: number, c: number, text: string) =>
    setGrid((rows) => rows.map((row, i) => (i === r ? row.map((cell, j) => (j === c ? text : cell)) : row)));

  const importSheet = async () => {
    if (!file || !preview) return;
    setBusy(true);
    setError(null);
    try {
      const fromPhoto = preview.ocr !== null;
      const upload = fromPhoto
        ? new File([gridToCsv(grid)], `${file.name.replace(/\.[^.]+$/, '')}.csv`, { type: 'text/csv' })
        : file;
      const result = await importExportApi.applyPatchSheet(upload, { fromPhoto });
      if (result.applied) {
        setDone(
          `Created rig "${result.applied.rig_name}" with ${result.applied.fixtures_created} fixtures (not active).` +
            (fromPhoto ? ' Every fixture is marked unconfirmed until checked against the sheet.' : '')
        );
        onImported?.(result.applied.rig_id);
      }
    } catch (err) {
      setError(errorText(err, 'Import failed.'));
    } finally {
      setBusy(false);
    }
  };

  const header = grid[0] ?? [];

  return (
    <Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        A patch list as CSV, XLSX, a text table, a PDF or a photo of a printed sheet. You see what was
        read before anything is written.
      </Typography>

      <Stack direction="row" spacing={1} sx={{ mb: 2 }}>
        <Button variant="outlined" startIcon={<UploadFileIcon />} onClick={() => fileRef.current?.click()} disabled={busy}>
          Choose file
        </Button>
        <Button variant="outlined" startIcon={<CameraIcon />} onClick={() => cameraRef.current?.click()} disabled={busy}>
          Take photo
        </Button>
        <input ref={fileRef} data-testid="patch-sheet-file" type="file" accept={SHEET_ACCEPT} onChange={onPick} hidden />
        {/* capture opens the rear camera on a phone; the picker above still offers the gallery. */}
        <input
          ref={cameraRef}
          data-testid="patch-sheet-photo"
          type="file"
          accept="image/*"
          capture="environment"
          onChange={onPick}
          hidden
        />
      </Stack>

      {file && (
        <Typography variant="body2" sx={{ mb: 1 }}>
          {file.name}
        </Typography>
      )}
      {busy && <LinearProgress sx={{ mb: 2 }} />}
      {error && <Alert severity="error" sx={{ mb: 2 }}>{error}</Alert>}
      {done && <Alert severity="success" sx={{ mb: 2 }}>{done}</Alert>}

      {preview && (
        <Box>
          <Typography variant="subtitle2" sx={{ mb: 1 }}>
            {preview.summary.fixtures} fixtures read, {preview.summary.importable} can be patched
          </Typography>

          {preview.ocr && (
            <Box sx={{ mb: 2 }}>
              <Alert severity="warning" sx={{ mb: 1 }}>
                {preview.ocr.source === 'pdf' ? 'Read off a scanned PDF.' : 'Read off a photo.'} Check every
                row against the sheet; highlighted cells were hard to read.
                {doubtful.size > 0 && ` ${doubtful.size} to check.`}
                {edited > 0 && ` ${edited} corrected.`}
              </Alert>
              <Box sx={{ overflowX: 'auto' }}>
                <Table size="small" aria-label="Table read off the photo">
                  <TableHead>
                    <TableRow>
                      {header.map((text, c) => (
                        <TableCell key={c} sx={{ fontWeight: 'bold', whiteSpace: 'nowrap' }}>{text}</TableCell>
                      ))}
                    </TableRow>
                  </TableHead>
                  <TableBody>
                    {grid.slice(1).map((row, i) => {
                      const r = i + 1;
                      return (
                        <TableRow key={r}>
                          {row.map((text, c) => {
                            const reason = doubtful.get(`${r}:${c}`);
                            const field = (
                              <TextField
                                value={text}
                                onChange={(e) => editCell(r, c, e.target.value)}
                                size="small"
                                variant="standard"
                                inputProps={{
                                  'aria-label': `Row ${r} ${header[c] ?? ''}`,
                                  'data-doubtful': reason ? 'true' : 'false',
                                }}
                                sx={{ minWidth: 64 }}
                              />
                            );
                            return (
                              <TableCell
                                key={c}
                                sx={reason ? { bgcolor: 'warning.light', '& input': { fontWeight: 'bold' } } : undefined}
                              >
                                {reason ? <Tooltip title={reason}>{field}</Tooltip> : field}
                              </TableCell>
                            );
                          })}
                        </TableRow>
                      );
                    })}
                  </TableBody>
                </Table>
              </Box>
            </Box>
          )}

          {preview.warnings.length > 0 && (
            <Box component="ul" sx={{ pl: 2, my: 1 }}>
              {preview.warnings.slice(0, 8).map((w) => (
                <Typography component="li" variant="caption" key={w}>{w}</Typography>
              ))}
            </Box>
          )}

          <Button
            variant="contained"
            startIcon={<UploadIcon />}
            onClick={importSheet}
            // The count is from the uncorrected read: after fixing a misread a photo's
            // table may well be importable, and the server says why if it is not.
            disabled={busy || done !== null || (!preview.ocr && preview.summary.importable === 0)}
          >
            {preview.ocr ? 'Import corrected table as new rig' : 'Import as new rig'}
          </Button>
        </Box>
      )}
    </Box>
  );
}
