import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Box, Button, Card, CardContent, Collapse, Typography } from '@mui/material';
import {
  CheckCircle as DoneIcon,
  RadioButtonUnchecked as TodoIcon,
  Warning as WarnIcon,
} from '@mui/icons-material';
import { rigsApi } from '../../services/api';
import { useHealthStore } from '../../stores/healthStore';
import { readAudioHealth, readDmxHealth } from '../../utils/showHealth';
import ArtNetDiscoveryDialog from './ArtNetDiscoveryDialog';
import UniverseCheckTable from './UniverseCheckTable';
import {
  buildSetupSteps,
  isReadyForShow,
  type ActiveRigSummary,
  type StepState,
} from '../../utils/setupChecklist';

const STATE_ICON: Record<StepState, JSX.Element> = {
  done: <DoneIcon color="success" />,
  todo: <TodoIcon color="disabled" />,
  warn: <WarnIcon color="warning" />,
};

// "Can this box run tonight on its own?" Rig, light output, audio feed and
// autopilot, each with its fix one tap away. Shrinks to one line once all four
// are good so it stays out of the way during a show.
export default function SetupChecklist() {
  const navigate = useNavigate();
  const { effects, dmx, capture, box, reachable, lastAnalysisAt } = useHealthStore();
  const [activeRig, setActiveRig] = useState<ActiveRigSummary | null>(null);
  const [expanded, setExpanded] = useState(false);
  // Finding the venue's Art-Net node: the one place the output target is picked.
  const [discoverOpen, setDiscoverOpen] = useState(false);
  const [checkKey, setCheckKey] = useState(0);

  useEffect(() => {
    let cancelled = false;
    rigsApi
      .list(1, 100)
      .then((page) => {
        if (cancelled) return;
        const rig = page.items.find((r) => r.is_active);
        setActiveRig(rig ? { id: rig.id, name: rig.name } : null);
      })
      .catch(() => {
        // The rig step falls back to what the engine reports.
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const steps = buildSetupSteps({
    effects,
    activeRig,
    dmx: readDmxHealth(dmx, reachable, box),
    audio: readAudioHealth(capture, reachable, lastAnalysisAt, Date.now(), box),
    database: reachable ? box?.services?.database ?? null : null,
  });
  const ready = isReadyForShow(steps);
  const open = !ready || expanded;

  return (
    <Card sx={{ mb: 3 }} data-testid="setup-checklist">
      <CardContent>
        <Box component="div" sx={{ display: 'flex', alignItems: 'center', gap: 1 }}>
          {ready ? <DoneIcon color="success" /> : <WarnIcon color="warning" />}
          <Typography variant="h6" sx={{ flexGrow: 1 }}>
            {ready ? 'Ready for the show' : 'Before the show'}
          </Typography>
          {ready && (
            <Button size="small" onClick={() => setExpanded((v) => !v)}>
              {expanded ? 'Hide' : 'Details'}
            </Button>
          )}
        </Box>
        <Collapse in={open}>
          <Box component="div" sx={{ display: 'flex', flexDirection: 'column', gap: 1.5, mt: 2 }}>
            {steps.map((step) => (
              <Box component="div" key={step.key}>
              <Box
                component="div"
                data-testid={`setup-step-${step.key}`}
                data-state={step.state}
                sx={{ display: 'flex', alignItems: 'center', gap: 1.5, minHeight: 48 }}
              >
                {STATE_ICON[step.state]}
                <Box component="div" sx={{ flexGrow: 1 }}>
                  <Typography variant="subtitle1" fontWeight={700}>
                    {step.title}
                  </Typography>
                  <Typography variant="body2" color="text.secondary">
                    {step.detail}
                  </Typography>
                </Box>
                {step.key === 'dmx' && (
                  <Button
                    variant="outlined"
                    onClick={() => setDiscoverOpen(true)}
                    sx={{ minHeight: 44 }}
                    data-testid="discover-artnet-nodes"
                  >
                    Discover nodes
                  </Button>
                )}
                {step.link && step.state !== 'done' && (
                  <Button variant="outlined" onClick={() => navigate(step.link!.to)} sx={{ minHeight: 44 }}>
                    {step.link.label}
                  </Button>
                )}
              </Box>
              {step.key === 'dmx' && (
                <Box component="div" sx={{ pl: 4.5 }}>
                  <UniverseCheckTable refreshKey={checkKey} />
                </Box>
              )}
              </Box>
            ))}
          </Box>
        </Collapse>
        <ArtNetDiscoveryDialog
          open={discoverOpen}
          onClose={() => {
            setDiscoverOpen(false);
            // The dialog may have scanned or changed the target: check again from that.
            setCheckKey((k) => k + 1);
          }}
          currentTarget={dmx?.target_ip ?? null}
        />
      </CardContent>
    </Card>
  );
}
