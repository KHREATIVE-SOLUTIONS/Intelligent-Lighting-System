import { Box, Chip, Typography } from '@mui/material';
import type { GroupDimmerMixLayer, GroupDimmerMixStatus } from '../../services/api';

export const percent = (level: number) => `${Math.round(level * 100)}%`;

/** A level, and where it is gliding to when it is still on its way. */
export function levelText(level: number, target: number): string {
  return Math.abs(level - target) > 1e-4 ? `${percent(level)} → ${percent(target)}` : percent(level);
}

/** How one layer meets the layers under it. */
export function modeText(layer: GroupDimmerMixLayer): string {
  if (layer.mode === 'base') return 'base';
  if (layer.mode === 'stop') return layer.blackout ? 'blackout on' : 'always wins';
  return layer.mode === 'ltp' ? 'LTP: replaces below' : 'HTP: highest wins';
}

// D7, read only: the intensity layers bottom to top, how each one combines with
// the layers below it, the playback and group levels, and the grand master after them.
// The levels are set through the API; there is nothing to hit, flash or bump here.
export default function DimmerLayerMixView({ mix }: { mix: GroupDimmerMixStatus | undefined }) {
  if (!mix) return null;
  const groups = Object.entries(mix.groups).filter(([, g]) => g.running || g.target !== 1);
  return (
    <Box component="div" data-testid="dimmer-layer-mix" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Typography variant="body2" color="text.secondary">
        Intensity layers, bottom to top
      </Typography>
      <Box component="ol" aria-label="Layer precedence" sx={{ m: 0, pl: 3 }}>
        {mix.layers.map((layer) => (
          <Typography component="li" variant="body2" key={layer.layer} data-testid={`layer-${layer.layer}`}>
            {layer.name} · {modeText(layer)}
            {layer.configurable ? ` · level ${levelText(layer.level, layer.target)}` : ''}
          </Typography>
        ))}
      </Box>
      {groups.length > 0 && (
        <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }} aria-label="Group levels">
          {groups.map(([name, g]) => (
            <Chip key={name} size="small" variant="outlined" label={`${name} ${levelText(g.level, g.target)}`} />
          ))}
        </Box>
      )}
      <Typography variant="body2" data-testid="dimmer-masters">
        Grand master <b>{percent(mix.grand_master)}</b>
        {mix.audience_cap < 1 ? ` · audience cap ${percent(mix.audience_cap)}` : ''}
        {mix.blackout ? ' · BLACKOUT' : ''}
      </Typography>
    </Box>
  );
}
