import { useMemo } from 'react';
import {
  Box,
  Button,
  Typography,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Chip,
  Tabs,
  Tab,
  IconButton,
  Tooltip,
} from '@mui/material';
import {
  Warning as WarningIcon,
  CheckCircle as PassedIcon,
  ErrorOutline as FailedIcon,
  RadioButtonUnchecked as UncheckedIcon,
  Adjust as PartialIcon,
  Block as BlockedIcon,
} from '@mui/icons-material';
import type { RigFixture, PatchConflict } from '../../types';
import {
  countOutstanding,
  summariseChecks,
  type CheckSummaryState,
  type SetupCheckFixture,
} from '../../utils/fixtureSetupChecks';
import { isPatchUnconfirmed } from '../../utils/readiness';

interface PatchTableProps {
  fixtures: RigFixture[];
  conflicts?: PatchConflict[];
  selectedUniverse?: number;
  onUniverseChange?: (universe: number) => void;
  /** Setup check records from the box. Absent until they have loaded. */
  setupChecks?: SetupCheckFixture[];
  /** Open the setup checks for one fixture. The column is hidden without it. */
  onCheckFixture?: (fixtureId: number) => void;
  /**
   * A person checked this fixture's photo-read patch against the sheet. The
   * Confirm button beside an Unconfirmed chip is left out without it.
   */
  onConfirmPatch?: (fixtureId: number) => void;
  /** Fixtures to pick out in the table, as the readiness link names them. */
  highlightIds?: number[];
}

const CHECK_ICONS: Record<CheckSummaryState, JSX.Element> = {
  passed: <PassedIcon fontSize="small" color="success" />,
  failed: <FailedIcon fontSize="small" color="error" />,
  partial: <PartialIcon fontSize="small" color="warning" />,
  unchecked: <UncheckedIcon fontSize="small" color="disabled" />,
  blocked: <BlockedIcon fontSize="small" color="disabled" />,
};

export default function PatchTable({
  fixtures,
  conflicts = [],
  selectedUniverse = 0,
  onUniverseChange,
  setupChecks,
  onCheckFixture,
  onConfirmPatch,
  highlightIds,
}: PatchTableProps) {
  const highlighted = useMemo(() => new Set(highlightIds ?? []), [highlightIds]);
  const unconfirmedCount = useMemo(() => fixtures.filter(isPatchUnconfirmed).length, [fixtures]);
  const checksById = useMemo(
    () => new Map((setupChecks ?? []).map((f) => [f.fixture_id, f])),
    [setupChecks]
  );
  const outstanding = useMemo(() => countOutstanding(setupChecks ?? []), [setupChecks]);

  // Get unique universes
  const universes = useMemo(() => {
    const unis = new Set(fixtures.map((f) => f.universe));
    if (unis.size === 0) unis.add(0);
    return Array.from(unis).sort();
  }, [fixtures]);

  // Fixtures in selected universe
  const uniFixtures = useMemo(
    () =>
      fixtures
        .filter((f) => f.universe === selectedUniverse)
        .sort((a, b) => a.dmx_address - b.dmx_address),
    [fixtures, selectedUniverse]
  );

  // Build address bar segments
  const addressBar = useMemo(() => {
    const segments: Array<{ start: number; width: number; color: string; name: string; conflict: boolean }> = [];
    const conflictIds = new Set<number>();
    conflicts.forEach((c) => {
      if (c.universe === selectedUniverse) {
        conflictIds.add(c.fixture_a_id);
        conflictIds.add(c.fixture_b_id);
      }
    });

    for (const f of uniFixtures) {
      const channelCount = f.fixture?.modes?.find((m) => m.id === f.mode_id)?.channel_count || 16;
      segments.push({
        start: f.dmx_address,
        width: channelCount,
        color: conflictIds.has(f.id) ? '#f44336' : '#4caf50',
        name: f.name || `${f.dmx_address}`,
        conflict: conflictIds.has(f.id),
      });
    }
    return segments;
  }, [uniFixtures, conflicts, selectedUniverse]);

  // Calculate usage
  const usedChannels = addressBar.reduce((sum, s) => sum + s.width, 0);

  return (
    <Box sx={{ height: '100%', overflow: 'auto' }}>
      <Typography variant="subtitle2" sx={{ px: 1, pt: 1 }}>
        DMX Patch
      </Typography>

      {universes.length > 1 && (
        <Tabs
          value={selectedUniverse}
          onChange={(_, v) => onUniverseChange?.(v)}
          variant="scrollable"
          scrollButtons="auto"
          sx={{ minHeight: 32 }}
        >
          {universes.map((u) => (
            <Tab key={u} label={`U${u}`} value={u} sx={{ minHeight: 32, minWidth: 48, py: 0 }} />
          ))}
        </Tabs>
      )}

      {/* Visual address bar */}
      <Box sx={{ px: 1, py: 0.5 }}>
        <Box
          sx={{
            width: '100%',
            height: 20,
            bgcolor: '#1a1a2e',
            borderRadius: 0.5,
            position: 'relative',
            overflow: 'hidden',
          }}
        >
          {addressBar.map((seg, i) => (
            <Box
              key={i}
              sx={{
                position: 'absolute',
                left: `${((seg.start - 1) / 512) * 100}%`,
                width: `${(seg.width / 512) * 100}%`,
                height: '100%',
                bgcolor: seg.color,
                opacity: 0.8,
                '&:hover': { opacity: 1 },
              }}
              title={`${seg.name}: ${seg.start}-${seg.start + seg.width - 1}`}
            />
          ))}
        </Box>
        <Typography variant="caption" color="text.secondary">
          {usedChannels}/512 channels used ({((usedChannels / 512) * 100).toFixed(0)}%)
        </Typography>
        {onCheckFixture && setupChecks && setupChecks.length > 0 && (
          <Typography
            variant="caption"
            display="block"
            color={outstanding.failed > 0 ? 'error' : 'text.secondary'}
            data-testid="patch-check-summary"
          >
            {outstanding.failed > 0
              ? `${outstanding.failed} light${outstanding.failed === 1 ? '' : 's'} failed a check`
              : outstanding.unchecked > 0
                ? `${outstanding.unchecked} light${outstanding.unchecked === 1 ? '' : 's'} still to check`
                : 'Every light checked'}
          </Typography>
        )}
        {unconfirmedCount > 0 && (
          <Typography
            variant="caption"
            display="block"
            color="warning.main"
            data-testid="patch-unconfirmed-summary"
          >
            {unconfirmedCount} fixture{unconfirmedCount === 1 ? '' : 's'} patched from a photo: check each
            against the paper sheet
          </Typography>
        )}
      </Box>

      {/* Fixture table */}
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>Addr</TableCell>
              <TableCell>Name</TableCell>
              <TableCell>Ch</TableCell>
              {onCheckFixture && <TableCell padding="none">Check</TableCell>}
              <TableCell></TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {uniFixtures.map((f) => {
              const mode = f.fixture?.modes?.find((m) => m.id === f.mode_id);
              const isConflict = conflicts.some(
                (c) =>
                  c.universe === selectedUniverse &&
                  (c.fixture_a_id === f.id || c.fixture_b_id === f.id)
              );
              const unconfirmed = isPatchUnconfirmed(f);
              const label = f.name || f.fixture?.model || `Fixture ${f.id}`;
              const rowSx = isConflict
                ? { bgcolor: 'rgba(244,67,54,0.08)' }
                : highlighted.has(f.id) ? { bgcolor: 'rgba(255,152,0,0.10)' } : {};
              return (
                <TableRow key={f.id} sx={rowSx} data-testid={`patch-row-${f.id}`}>
                  <TableCell>{f.dmx_address}</TableCell>
                  <TableCell sx={{ maxWidth: 140 }}>
                    <Typography variant="body2" noWrap>
                      {label}
                    </Typography>
                    {unconfirmed && (
                      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, mt: 0.25 }}>
                        <Tooltip title="Patched from a photo of a patch sheet. Check the address against the paper sheet, or find it with flash-and-tap.">
                          <Chip
                            size="small"
                            color="warning"
                            variant="outlined"
                            label="Unconfirmed"
                            data-testid={`patch-unconfirmed-${f.id}`}
                            sx={{ height: 18, fontSize: '0.65rem' }}
                          />
                        </Tooltip>
                        {onConfirmPatch && (
                          <Button
                            size="small"
                            sx={{ minWidth: 0, py: 0, px: 0.5, fontSize: '0.65rem' }}
                            aria-label={`Confirm the patch of ${label}`}
                            data-testid={`patch-confirm-${f.id}`}
                            onClick={() => onConfirmPatch(f.id)}
                          >
                            Confirm
                          </Button>
                        )}
                      </Box>
                    )}
                  </TableCell>
                  <TableCell>{mode?.channel_count || '?'}</TableCell>
                  {onCheckFixture && (() => {
                    const summary = summariseChecks(checksById.get(f.id));
                    const name = f.name || f.fixture?.model || `Fixture ${f.id}`;
                    return (
                      <TableCell padding="none">
                        <Tooltip title={`${summary.label}. Click to check this light.`}>
                          <IconButton
                            size="small"
                            aria-label={`Check ${name}: ${summary.label}`}
                            data-testid={`patch-check-${f.id}`}
                            data-check-state={summary.state}
                            onClick={() => onCheckFixture(f.id)}
                          >
                            {CHECK_ICONS[summary.state]}
                          </IconButton>
                        </Tooltip>
                      </TableCell>
                    );
                  })()}
                  <TableCell>
                    {isConflict && <WarningIcon color="error" fontSize="small" />}
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </TableContainer>
    </Box>
  );
}
