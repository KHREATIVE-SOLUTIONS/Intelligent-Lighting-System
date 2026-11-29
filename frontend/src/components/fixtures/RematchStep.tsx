// After an OFL or GDTF library import: rig fixtures still on a venue import's stand-in profile whose
// type name matches a newly imported profile are offered a move onto it (docs/OFL_IMPORT.md,
// "Re-match"). One mode choice per stand-in type, preselected only when every fixture of that type
// fits the same mode; nothing moves until Apply. A refused batch (address clash) moves nothing.
import { useEffect, useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  FormControl,
  FormControlLabel,
  InputLabel,
  MenuItem,
  Select,
  Typography,
} from '@mui/material';
import axios from 'axios';
import { fixturesApi } from '../../services/api';
import type { RematchApplyResult, RematchFixture, RematchPreview } from '../../services/api';

interface Props {
  /** Library profile ids the import just wrote (`created[].fixture_id`). */
  libraryProfileIds: number[];
  /** Called after at least one rig fixture moved. */
  onApplied?: () => void;
}

interface TypeGroup {
  key: string;
  preview: RematchPreview;
  typeName: string;
  fixtures: RematchFixture[];
  /** The one mode every fixture of the type fits, or null. */
  proposed: number | null;
}

const groupsOf = (previews: RematchPreview[]): TypeGroup[] => {
  const groups: TypeGroup[] = [];
  for (const preview of previews) {
    const byType = new Map<string, RematchFixture[]>();
    for (const fixture of preview.fixtures) {
      const list = byType.get(fixture.type_name) ?? [];
      list.push(fixture);
      byType.set(fixture.type_name, list);
    }
    byType.forEach((fixtures, typeName) => {
      const ids = new Set(fixtures.map((f) => f.proposed_mode_id));
      const only = ids.size === 1 ? fixtures[0].proposed_mode_id : null;
      groups.push({ key: `${preview.profile.id}|${typeName}`, preview, typeName, fixtures, proposed: only });
    });
  }
  return groups;
};

const detailOf = (err: unknown): string =>
  (axios.isAxiosError(err) && typeof err.response?.data?.detail === 'string' ? err.response.data.detail : '') ||
  'The re-match failed. No fixture was moved.';

export default function RematchStep({ libraryProfileIds, onApplied }: Props) {
  const [previews, setPreviews] = useState<RematchPreview[]>([]);
  const [modes, setModes] = useState<Record<string, number | ''>>({});
  const [included, setIncluded] = useState<Record<string, boolean>>({});
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [results, setResults] = useState<RematchApplyResult[] | null>(null);
  const idsKey = libraryProfileIds.join(',');

  useEffect(() => {
    let live = true;
    setPreviews([]);
    setResults(null);
    setError('');
    Promise.all(
      // A failed preview just offers nothing: the import itself already succeeded.
      libraryProfileIds.map((id) =>
        Promise.resolve()
          .then(() => fixturesApi.rematchPreview(id))
          .catch(() => null)
      )
    ).then((found) => {
      if (!live) return;
      const withMatches = found.filter((p): p is RematchPreview => !!p && p.fixtures.length > 0);
      setPreviews(withMatches);
      const firstModes: Record<string, number | ''> = {};
      const on: Record<string, boolean> = {};
      for (const group of groupsOf(withMatches)) {
        firstModes[group.key] = group.proposed ?? '';
        on[group.key] = true;
      }
      setModes(firstModes);
      setIncluded(on);
    });
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [idsKey]);

  const groups = useMemo(() => groupsOf(previews), [previews]);
  if (groups.length === 0 && !results) return null;

  const chosen = groups.filter((g) => included[g.key]);
  const ready = chosen.length > 0 && chosen.every((g) => modes[g.key] !== '' && modes[g.key] !== undefined);

  const apply = async () => {
    setBusy(true);
    setError('');
    const done: RematchApplyResult[] = [];
    try {
      for (const preview of previews) {
        const moves = chosen
          .filter((g) => g.preview === preview)
          .flatMap((g) => g.fixtures.map((f) => ({ rig_fixture_id: f.id, mode_id: Number(modes[g.key]) })));
        if (moves.length > 0) done.push(await fixturesApi.rematchApply(preview.profile.id, moves));
      }
    } catch (err) {
      setError(detailOf(err));
    } finally {
      setBusy(false);
      if (done.length > 0) {
        setResults(done);
        onApplied?.();
      }
    }
  };

  if (results) {
    return (
      <Box sx={{ mt: 2 }} data-testid="rematch-result">
        {results.map((r) => (
          <Alert key={r.profile_id} severity="success" sx={{ mb: 1 }}>
            {r.message} Address, position and group were kept.
          </Alert>
        ))}
        {error && <Alert severity="error">{error}</Alert>}
      </Box>
    );
  }

  return (
    <Box sx={{ mt: 2 }} data-testid="rematch-step">
      <Typography variant="subtitle2">Rig fixtures on a stand-in for these types</Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>
        Move them onto the imported profile. Their DMX address, position and group stay as they are.
      </Typography>
      {groups.map((group) => {
        const modeChoices = group.preview.modes;
        const label = `${group.typeName}: ${group.fixtures.length} fixture${group.fixtures.length === 1 ? '' : 's'} to ${group.preview.profile.manufacturer} ${group.preview.profile.model}`;
        const reason = group.proposed === null ? group.fixtures.find((f) => f.reason)?.reason : null;
        return (
          <Box key={group.key} sx={{ display: 'flex', alignItems: 'center', gap: 2, mb: 1, flexWrap: 'wrap' }}>
            <FormControlLabel
              control={
                <Checkbox
                  checked={!!included[group.key]}
                  onChange={(e) => setIncluded({ ...included, [group.key]: e.target.checked })}
                />
              }
              label={label}
            />
            <FormControl size="small" sx={{ minWidth: 200 }}>
              <InputLabel id={`mode-${group.key}`}>Mode</InputLabel>
              <Select
                labelId={`mode-${group.key}`}
                label="Mode"
                value={modes[group.key] ?? ''}
                onChange={(e) => setModes({ ...modes, [group.key]: e.target.value as number })}
                inputProps={{ 'data-testid': `rematch-mode-${group.typeName}` }}
              >
                {modeChoices.map((m) => (
                  <MenuItem key={m.id} value={m.id}>{`${m.name} (${m.channel_count} ch)`}</MenuItem>
                ))}
              </Select>
            </FormControl>
            {reason && (
              <Typography variant="body2" color="warning.main">
                {reason}
              </Typography>
            )}
          </Box>
        );
      })}
      {error && (
        <Alert severity="error" sx={{ mt: 1 }}>
          {error}
        </Alert>
      )}
      <Button variant="contained" onClick={apply} disabled={busy || !ready} sx={{ mt: 1 }}>
        {busy ? 'Moving...' : 'Apply re-match'}
      </Button>
    </Box>
  );
}
