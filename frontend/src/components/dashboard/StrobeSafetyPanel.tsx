import { useCallback, useEffect, useState } from 'react';
import { Box, Button, Chip, Typography } from '@mui/material';
import { strobeSafetyApi } from '../../services/api';
import type { StrobeSafetyStatus } from '../../services/api';

const hz = (value: number) => `${Number(value.toFixed(1))} Hz`;

/** The indicator's words: Strobe OFF, Strobe ARMED, or STROBING at a rate. */
export function strobeStateText(status: StrobeSafetyStatus): string {
  if (status.state === 'strobing') return `STROBING ${hz(status.active_hz)}`;
  if (status.state === 'armed') return 'Strobe ARMED';
  return 'Strobe OFF';
}

/** The cap, and the lower limit actually in force when something else is tighter. */
export function strobeCapText(status: StrobeSafetyStatus): string {
  const cap = `cap ${hz(status.cap_hz)}`;
  return status.effective_max_hz < status.cap_hz - 1e-6
    ? `${cap} · held to ${hz(status.effective_max_hz)} here`
    : cap;
}

const STATE_COLOR = { off: 'default', armed: 'warning', strobing: 'error' } as const;

// D8, read only apart from one safety control. Strobes are off unless they
// have been switched on through the API; this shows whether they are off,
// armed or strobing, at what rate, and the cap. Stop All FX is the one button:
// it stops every dimmer effect and strobe and leaves the base look, with no
// blackout. There is nothing here to start, hit or flash.
export function StrobeSafetyView({
  status,
  onStopAll,
  busy = false,
  message = null,
}: {
  status: StrobeSafetyStatus | null | undefined;
  onStopAll: () => void;
  busy?: boolean;
  message?: string | null;
}) {
  return (
    <Box
      component="div"
      data-testid="strobe-safety"
      sx={{ display: 'flex', alignItems: 'center', gap: 1.5, flexWrap: 'wrap' }}
    >
      {status ? (
        <>
          <Chip
            data-testid="strobe-state"
            color={STATE_COLOR[status.state] ?? 'default'}
            variant={status.state === 'off' ? 'outlined' : 'filled'}
            label={strobeStateText(status)}
            role="status"
            aria-label={`Strobe status: ${strobeStateText(status)}`}
          />
          <Typography variant="body2" data-testid="strobe-cap">
            {strobeCapText(status)}
          </Typography>
          {status.state === 'strobing' && (
            <Typography variant="body2" color="text.secondary" data-testid="strobe-where">
              {status.shutter_fixtures} on shutters
              {status.dimmer_fixtures > 0 ? ` · ${status.dimmer_fixtures} on dimmers` : ''}
            </Typography>
          )}
          {status.state === 'off' && status.enabled && status.blocked_by && (
            <Typography variant="body2" color="text.secondary" data-testid="strobe-blocked">
              Switched on, but {status.blocked_by}.
            </Typography>
          )}
        </>
      ) : (
        <Typography variant="body2" color="text.secondary">
          Strobe status not available.
        </Typography>
      )}
      <Box component="div" sx={{ flexGrow: 1 }} />
      {message && (
        <Typography variant="body2" color="text.secondary" data-testid="stop-all-message">
          {message}
        </Typography>
      )}
      <Button
        variant="contained"
        color="error"
        onClick={onStopAll}
        disabled={busy}
        title="Stops every dimmer effect and strobe and keeps the base look. Not a blackout."
      >
        Stop All FX
      </Button>
    </Box>
  );
}

export default function StrobeSafetyPanel({ pollMs = 1000 }: { pollMs?: number }) {
  const [status, setStatus] = useState<StrobeSafetyStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState<string | null>(null);

  const refresh = useCallback(
    () =>
      strobeSafetyApi
        .status()
        .then(setStatus)
        .catch(() => setStatus(null)),
    [],
  );

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, pollMs);
    return () => clearInterval(timer);
  }, [refresh, pollMs]);

  const stopAll = useCallback(() => {
    setBusy(true);
    strobeSafetyApi
      .stopAll()
      .then((result) => {
        setStatus(result.strobe_safety);
        const count = result.stopped_groups.length;
        setMessage(`Stopped: ${count} group effect${count === 1 ? '' : 's'}, automatic dimmer off, strobe off.`);
      })
      .catch(() => setMessage('Stop All FX did not reach the engine.'))
      .finally(() => setBusy(false));
  }, []);

  return <StrobeSafetyView status={status} onStopAll={stopAll} busy={busy} message={message} />;
}
