import { Box, Chip, FormControlLabel, Switch, Typography } from '@mui/material';
import type { GroupDimmerAutoStatus, GroupDimmerOrderMode, GroupDimmerReset } from '../../services/api';

const ORDER_NAMES: Partial<Record<GroupDimmerOrderMode, string>> = {
  left_to_right: 'left to right',
  centre_out: 'centre out',
  front_to_back: 'front to back',
};

const FAMILY_NAMES: Record<string, string> = {
  calm: 'calm / breakdown',
  verse: 'verse',
  chorus: 'chorus',
  build: 'build',
  drop: 'drop',
};

export const beatsText = (beats: number | null | undefined) => {
  if (beats == null) return '';
  if (beats === 0.25) return '1/4 beat';
  if (beats === 0.5) return '1/2 beat';
  if (beats === 1) return '1 beat';
  return `${beats} beats`;
};

/** D6, read only: where a chase or wave restarts its lap. Empty for effects with no lap. */
export function resetText(reset: GroupDimmerReset | null | undefined): string {
  if (reset === 'phrase') return 'restarts on each phrase (4 bars)';
  if (reset === 'bar') return 'restarts on each bar';
  if (reset === 'none') return 'no phase reset';
  return '';
}

/** One line on the rate: what the table asked for, and what the flash limit let it run at. */
export function autoRateText(auto: GroupDimmerAutoStatus): string {
  const layer = auto.layers[0];
  if (!layer) return '';
  const unit = layer.effect === 'wave' ? 'a cycle' : layer.effect === 'chase' ? 'a step' : 'between hits';
  const asked = `${beatsText(layer.rate_beats)} ${unit}`;
  const used = layer.rate_beats_in_use;
  return used != null && used !== layer.rate_beats ? `${asked} (running ${beatsText(used)}: flash limit)` : asked;
}

// D5, read only: the show picks the group dimmer effect itself from the section
// and the energy. This shows what it picked, at what rate, on which fixtures and
// in what order, and why. The switch is the on/off setting; there is nothing to
// hit or flash here.
export default function AutoDimmerStatusView({
  auto,
  onToggle,
}: {
  auto: GroupDimmerAutoStatus | undefined;
  onToggle: (enabled: boolean) => void;
}) {
  if (!auto) return null;
  const engaged = auto.engaged;
  return (
    <Box component="div" data-testid="auto-dimmer" sx={{ display: 'flex', flexDirection: 'column', gap: 0.5 }}>
      <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
        <FormControlLabel
          control={<Switch checked={auto.enabled} onChange={(e) => onToggle(e.target.checked)} />}
          label="Automatic dimmer effects"
          title="During playback the show picks dimmer effects from the section and energy"
        />
        {!auto.enabled ? (
          <Typography variant="body2" color="text.secondary">
            Off: the look's own intensity runs.
          </Typography>
        ) : !engaged ? (
          <Typography variant="body2" color="text.secondary">
            Waiting for playback (music and a locked beat).
          </Typography>
        ) : null}
      </Box>
      {auto.enabled && engaged && (
        <>
          <Typography variant="body2" data-testid="auto-dimmer-active">
            Auto: <b>{auto.description}</b> · {autoRateText(auto)} · group <b>{auto.group}</b> ({auto.fixture_count}{' '}
            fixtures) · order <b>{ORDER_NAMES[auto.order_mode ?? 'left_to_right'] ?? auto.order_mode}</b>
            {auto.reset && auto.reset !== 'none' ? (
              <span data-testid="auto-dimmer-reset"> · {resetText(auto.reset)}</span>
            ) : null}
          </Typography>
          <Typography variant="body2" color="text.secondary">
            Section {FAMILY_NAMES[auto.family ?? ''] ?? auto.family}, energy {auto.energy_tier}
            {auto.build_stage != null ? `, build stage ${auto.build_stage + 1}` : ''}
            {auto.since_bar != null ? `, since bar ${auto.since_bar}` : ''}
            {auto.yielding_to_drop ? ' · the look has the drop’s first seconds' : ''}
          </Typography>
          <Box component="div" sx={{ display: 'flex', gap: 0.5, flexWrap: 'wrap' }} aria-label="Automatic order">
            {auto.order.map((id, i) => (
              <Chip key={id} size="small" variant="outlined" label={`${i + 1}. ${id}`} />
            ))}
          </Box>
        </>
      )}
    </Box>
  );
}
