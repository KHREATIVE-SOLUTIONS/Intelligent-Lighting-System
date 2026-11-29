import { useEffect, useState } from 'react';
import { Alert, Box, Button, CircularProgress, Typography } from '@mui/material';
import { Download as DownloadIcon, FactCheck as WalkIcon } from '@mui/icons-material';
import axios from 'axios';
import { functionWalkApi, readinessApi } from '../../services/api';
import { saveBlob } from '../../utils/download';
import { functionWalkPath, walkNeedsAttention, walkSummaryLine } from '../../utils/functionWalk';
import { handoffWarning } from '../../utils/readiness';
import PatchSheetButton from './PatchSheetButton';

interface HandoffPackButtonProps {
  rigId: number;
  /** How many readiness checks fail. Any shows a warning line first; it never blocks. */
  failCount?: number | null;
  /**
   * Opens the function walk. Without it, "Open function walk" links to the rig
   * builder, which opens the whole-rig walk (nothing is lit until Start there).
   */
  onOpenWalk?: () => void;
}

/**
 * "Download handoff pack": one zip with the patch, groups, readiness report, the
 * function walk results and the grandMA2 and MVR files (GET /api/rigs/{id}/handoff-pack,
 * docs/HANDOFF_PACK.md). Shows the function walk summary line the pack carries, with a
 * way to open the walk. Reads only. One press, no confirm step; the walk summary not
 * loading never holds the download up.
 */
export default function HandoffPackButton({ rigId, failCount, onOpenWalk }: HandoffPackButtonProps) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<{ severity: 'success' | 'error'; text: string } | null>(null);
  const [walk, setWalk] = useState<{ line: string; attention: boolean } | null>(null);
  const warning = handoffWarning(failCount);

  useEffect(() => {
    let live = true;
    setWalk(null);
    void (async () => {
      try {
        const summary = await functionWalkApi.summary(rigId);
        if (live) setWalk({ line: walkSummaryLine(summary), attention: walkNeedsAttention(summary) });
      } catch {
        // The pack still carries the walk; the line is only a preview.
      }
    })();
    return () => { live = false; };
  }, [rigId]);

  const download = async () => {
    setBusy(true);
    setNote(null);
    try {
      const file = await readinessApi.handoffPack(rigId);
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
        <Typography variant="caption" color="text.secondary">
          Patch, groups, this report, the function walk, a printable patch sheet, grandMA2 and MVR files, in one zip.
        </Typography>
      </Box>
      {walk && (
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', mt: 1 }}>
          <Typography
            variant="body2"
            data-testid="handoff-walk-summary"
            color={walk.attention ? 'warning.main' : 'text.secondary'}
          >
            Function walk: {walk.line}
          </Typography>
          {onOpenWalk ? (
            <Button size="small" startIcon={<WalkIcon />} onClick={onOpenWalk}>
              Open function walk
            </Button>
          ) : (
            <Button size="small" startIcon={<WalkIcon />} component="a" href={functionWalkPath(rigId)}>
              Open function walk
            </Button>
          )}
        </Box>
      )}
      {note && (
        <Alert severity={note.severity} data-testid="handoff-pack-note" sx={{ mt: 1 }} onClose={() => setNote(null)}>
          {note.text}
        </Alert>
      )}
    </Box>
  );
}
