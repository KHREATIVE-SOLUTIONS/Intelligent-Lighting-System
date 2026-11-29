import { useMemo } from 'react';
import {
  Box,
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
  Button,
} from '@mui/material';
import {
  Warning as WarningIcon,
  CheckCircle as PassedIcon,
  ErrorOutline as FailedIcon,
  RadioButtonUnchecked as UncheckedIcon,
  Adjust as PartialIcon,
  Block as BlockedIcon,
  DirectionsWalk as WalkIcon,
} from '@mui/icons-material';
import type { RigFixture, PatchConflict } from '../../types';
import {
  countOutstanding,
  summariseChecks,
  type CheckSummaryState,
  type SetupCheckFixture,
} from '../../utils/fixtureSetupChecks';

interface PatchTableProps {
  fixtures: RigFixture[];
  conflicts?: PatchConflict[];
  selectedUniverse?: number;
  onUniverseChange?: (universe: number) => void;
  /** Setup check records from the box. Absent until they have loaded. */
  setupChecks?: SetupCheckFixture[];
  /** Open the setup checks for one fixture. The column is hidden without it. */
  onCheckFixture?: (fixtureId: number) => void;
  /** Start a function walk on one fixture. The button is hidden without it. */
  onWalkFixture?: (fixtureId: number) => void;
  /** Walk a group: called with the rig's groups, in patch order. Hidden without it. */
  onWalkGroup?: (groups: string[]) => void;
  /** Walk every light in the rig. Hidden without it. */
  onWalkRig?: () => void;
}

/** The rig's group names, in patch order, each once. */
export function patchGroups(fixtures: RigFixture[]): string[] {
  const seen = new Map<string, string>();
  [...fixtures]
    .sort((a, b) => a.universe - b.universe || a.dmx_address - b.dmx_address)
    .forEach((f) => {
      const name = (f.group_name ?? '').trim();
      if (name && !seen.has(name.toLowerCase())) seen.set(name.toLowerCase(), name);
    });
  return [...seen.values()];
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
  onWalkFixture,
  onWalkGroup,
  onWalkRig,
}: PatchTableProps) {
  const groups = useMemo(() => patchGroups(fixtures), [fixtures]);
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
      <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.5, px: 1, pt: 1, flexWrap: 'wrap' }}>
        <Typography variant="subtitle2" sx={{ flexGrow: 1 }}>
          DMX Patch
        </Typography>
        {onWalkGroup && (
          <Tooltip title={groups.length ? 'Function walk every light in a group, step by step' : 'No groups in this rig yet'}>
            <span>
              <Button
                size="small"
                startIcon={<WalkIcon fontSize="small" />}
                disabled={groups.length === 0 || fixtures.length === 0}
                onClick={() => onWalkGroup(groups)}
                data-testid="patch-walk-group"
                sx={{ textTransform: 'none' }}
              >
                Walk group
              </Button>
            </span>
          </Tooltip>
        )}
        {onWalkRig && (
          <Tooltip title="Function walk every light in the rig, step by step">
            <span>
              <Button
                size="small"
                startIcon={<WalkIcon fontSize="small" />}
                disabled={fixtures.length === 0}
                onClick={() => onWalkRig()}
                data-testid="patch-walk-rig"
                sx={{ textTransform: 'none' }}
              >
                Walk whole rig
              </Button>
            </span>
          </Tooltip>
        )}
      </Box>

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
              {onWalkFixture && <TableCell padding="none">Walk</TableCell>}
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
              return (
                <TableRow key={f.id} sx={isConflict ? { bgcolor: 'rgba(244,67,54,0.08)' } : {}}>
                  <TableCell>{f.dmx_address}</TableCell>
                  <TableCell sx={{ maxWidth: 100 }}>
                    <Typography variant="body2" noWrap>
                      {f.name || f.fixture?.model || `Fixture ${f.id}`}
                    </Typography>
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
                  {onWalkFixture && (
                    <TableCell padding="none">
                      <Tooltip title="Function walk: step this light through every function its DMX mode has">
                        <IconButton
                          size="small"
                          aria-label={`Function walk ${f.name || f.fixture?.model || `Fixture ${f.id}`}`}
                          data-testid={`patch-walk-${f.id}`}
                          onClick={() => onWalkFixture(f.id)}
                        >
                          <WalkIcon fontSize="small" />
                        </IconButton>
                      </Tooltip>
                    </TableCell>
                  )}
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
