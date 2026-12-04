import { useEffect, useState } from 'react';
import { Box, Button, MenuItem, TextField, Typography } from '@mui/material';
import type {
  ColourSourceAdapter,
  ColourSourceSetting,
  ColourSourceStatus,
  EnergySourceSetting,
} from '../../services/api';

export const SOURCE_LABELS: Record<ColourSourceSetting, string> = {
  lead: 'Lead: own palette (default)',
  follow_vj: 'Follow the AI VJ app',
  follow_external: 'Follow an external VJ (Resolume, Spout, NDI)',
  manual: 'Manual palette',
};
const SOURCE_ORDER: ColourSourceSetting[] = ['lead', 'follow_vj', 'follow_external', 'manual'];

export const ENERGY_LABELS: Record<EnergySourceSetting, string> = {
  local: 'Local audio (default)',
  follow_source: 'Follow the colour source',
};
const ENERGY_ORDER: EnergySourceSetting[] = ['local', 'follow_source'];

const ADAPTER_LABELS: Record<string, string> = { spout: 'Spout', ndi: 'NDI', resolume_osc: 'Resolume OSC' };
const adapterLabel = (name: string) => ADAPTER_LABELS[name] ?? name;

/** #73: where the colours and the energy come from now, in words. */
export function colourSourceText(s: ColourSourceStatus): string {
  let colours: string;
  switch (s.colour_source) {
    case 'follow_vj':
      colours = s.following ? 'Colours: following the AI VJ app' : 'Colours: no AI VJ app heard, own palette meanwhile';
      break;
    case 'follow_external':
      colours = s.following
        ? `Colours: following the external VJ via ${adapterLabel(s.external.via ?? '') || 'frames'}`
        : 'Colours: no external VJ heard, own palette meanwhile';
      break;
    case 'manual':
      colours = 'Colours: manual palette';
      break;
    default:
      colours = "Colours: the Lighting app's own palette";
  }
  let energy: string;
  if (s.energy_source === 'local') energy = 'energy from the local audio';
  else if (s.energy_following && s.source_level !== null)
    energy = `energy leaning toward the source (${s.source_level.toFixed(2)})`;
  else energy = 'energy from the local audio (the source has none now)';
  return `${colours} · ${energy}`;
}

/** #73: each capture adapter of follow_external, with why it is off. */
export function adapterText(adapters: ColourSourceAdapter[]): string {
  if (adapters.length === 0) return 'No capture adapters';
  return adapters
    .map((a) => {
      const label = adapterLabel(a.name);
      if (!a.enabled) return `${label} off: ${a.reason ?? 'unavailable'}`;
      if (a.error) return `${label} error: ${a.error}`;
      if (a.running) return `${label} on${a.detail ? ` (${a.detail})` : ''}`;
      return `${label} ready`;
    })
    .join(' · ');
}

const swatch = (rgb: number[]) => `rgb(${rgb.map((c) => Math.round(Math.max(0, Math.min(255, c)))).join(', ')})`;

// #73: the colour source and energy source selectors, beside "Colours at once".
// Settings, not cues: a followed or manual palette still lands only where #71
// allows (a section or drop downbeat; a new manual pick on the next downbeat).
export default function ColourSourceView({
  source,
  onChange,
  busy = false,
}: {
  source: ColourSourceStatus | undefined;
  onChange: (body: {
    colour_source?: ColourSourceSetting;
    energy_source?: EnergySourceSetting;
    manual_colours?: string[];
  }) => void;
  busy?: boolean;
}) {
  const [draft, setDraft] = useState<string[]>(source?.manual_colours ?? []);
  const saved = (source?.manual_colours ?? []).join(',');
  useEffect(() => {
    setDraft(saved ? saved.split(',') : []);
  }, [saved]);

  if (!source) return null;
  const dirty = draft.join(',') !== saved;
  const setAt = (i: number, value: string) => setDraft((d) => d.map((c, j) => (j === i ? value : c)));

  return (
    <Box component="div" data-testid="colour-source" sx={{ display: 'flex', flexDirection: 'column', gap: 0.75 }}>
      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}>
        <TextField
          select
          size="small"
          label="Colour source"
          value={source.colour_source}
          disabled={busy}
          onChange={(e) => onChange({ colour_source: e.target.value as ColourSourceSetting })}
          sx={{ minWidth: 220 }}
        >
          {SOURCE_ORDER.map((value) => (
            <MenuItem key={value} value={value}>
              {SOURCE_LABELS[value]}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          select
          size="small"
          label="Energy"
          value={source.energy_source}
          disabled={busy}
          onChange={(e) => onChange({ energy_source: e.target.value as EnergySourceSetting })}
          sx={{ minWidth: 190 }}
        >
          {ENERGY_ORDER.map((value) => (
            <MenuItem key={value} value={value}>
              {ENERGY_LABELS[value]}
            </MenuItem>
          ))}
        </TextField>
        {source.colour_source === 'manual' && (
          <Box component="div" data-testid="manual-colours" sx={{ display: 'flex', alignItems: 'center', gap: 0.5 }}>
            {draft.map((c, i) => (
              <input
                key={i}
                type="color"
                aria-label={`Manual colour ${i + 1}`}
                value={c}
                disabled={busy}
                onChange={(e) => setAt(i, e.target.value)}
                style={{ width: 32, height: 28, padding: 0, border: 'none', background: 'none' }}
              />
            ))}
            {draft.length < 3 ? (
              <Button size="small" disabled={busy} onClick={() => setDraft((d) => [...d, '#ffbf00'])}>
                Add a third
              </Button>
            ) : (
              <Button size="small" disabled={busy} onClick={() => setDraft((d) => d.slice(0, 2))}>
                Two only
              </Button>
            )}
            <Button size="small" variant="outlined" disabled={busy || !dirty} onClick={() => onChange({ manual_colours: draft })}>
              Use these colours
            </Button>
          </Box>
        )}
        {source.keys && source.colour_source !== 'lead' && (
          <Box component="div" sx={{ display: 'flex', gap: 0.5 }} aria-hidden>
            {source.keys.map((k, i) => (
              <Box key={i} component="span" data-source-swatch sx={{ width: 14, height: 14, borderRadius: '3px', bgcolor: swatch(k) }} />
            ))}
          </Box>
        )}
      </Box>
      <Typography variant="body2" data-testid="colour-source-text">
        {colourSourceText(source)}
      </Typography>
      {source.colour_source === 'follow_external' && (
        <Typography variant="caption" color="text.secondary" data-testid="colour-source-adapters">
          {adapterText(source.external.adapters)}
        </Typography>
      )}
    </Box>
  );
}
