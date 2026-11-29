import { useCallback, useEffect, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Dialog,
  DialogActions,
  DialogContent,
  DialogTitle,
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import {
  dmxApi,
  type ArtNetDiscoveryResult,
  type ArtNetNode,
  type ArtNetTargetInfo,
} from '../../services/api';
import UniverseCheckTable from './UniverseCheckTable';

interface Props {
  open: boolean;
  onClose: () => void;
  // Where Art-Net goes now, as /dmx/status reports it.
  currentTarget?: string | null;
  onTargetChanged?: (ip: string) => void;
}

function errorText(e: unknown, fallback: string): string {
  const detail = (e as { response?: { data?: { detail?: unknown } } })?.response?.data?.detail;
  return typeof detail === 'string' ? detail : fallback;
}

function universesText(node: ArtNetNode): string {
  if (node.universes_out.length) return node.universes_out.join(', ');
  return node.port_addresses_out.length ? 'out of reach' : 'none';
}

// One line on where the current target came from and whether it survives a restart.
function sourceText(info: ArtNetTargetInfo | null | undefined): string | null {
  if (!info?.source) return null;
  switch (info.source) {
    case 'saved':
      return `Saved${info.node_name ? ` (${info.node_name})` : ''}: kept after a restart.`;
    case 'env':
      return 'From ARTNET_IP in the config. Nothing saved.';
    case 'default':
      return 'The default broadcast. Nothing saved.';
    case 'session':
      return info.saved
        ? `Changed for now, not saved: a restart goes back to ${info.saved.ip}.`
        : `Changed for now, not saved: a restart goes back to ${info.fallback.ip}.`;
    default:
      return null;
  }
}

function portsText(node: ArtNetNode): string {
  const outs = node.ports.filter((p) => p.can_output).length;
  const ins = node.ports.filter((p) => p.can_input).length;
  const parts = [`${outs} out`];
  if (ins) parts.push(`${ins} in`);
  return parts.join(' / ');
}

// Find Art-Net nodes with an ArtPoll and send the show to one with a tap.
// Scanning only listens: it changes nothing on any node.
export default function ArtNetDiscoveryDialog({ open, onClose, currentTarget, onTargetChanged }: Props) {
  const [scanning, setScanning] = useState(false);
  const [result, setResult] = useState<ArtNetDiscoveryResult | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [target, setTarget] = useState<string | null>(currentTarget ?? null);
  const [applying, setApplying] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [targetInfo, setTargetInfo] = useState<ArtNetTargetInfo | null>(null);
  const [forgetting, setForgetting] = useState(false);
  // 0 until a node is chosen here; then each change of target checks the universes again.
  const [checkKey, setCheckKey] = useState(0);

  useEffect(() => {
    setTarget(currentTarget ?? null);
  }, [currentTarget]);

  const scan = useCallback(async () => {
    setScanning(true);
    setError(null);
    setNotice(null);
    try {
      const found = await dmxApi.discoverArtNetNodes(2);
      setResult(found);
      if (found.current_target) setTarget(found.current_target);
      if (found.target_info) setTargetInfo(found.target_info);
      // A table already showing would still be reading the scan before this one.
      setCheckKey((k) => (k > 0 ? k + 1 : k));
    } catch (e) {
      setError(errorText(e, 'The scan failed. Is the lighting box reachable?'));
    } finally {
      setScanning(false);
    }
  }, []);

  useEffect(() => {
    if (open) void scan();
  }, [open, scan]);

  const chooseNode = async (node: ArtNetNode) => {
    setApplying(node.ip);
    setError(null);
    try {
      const applied = await dmxApi.useArtNetNode(node.ip, node.short_name || undefined);
      setTarget(applied.target);
      if (applied.target_info) setTargetInfo(applied.target_info);
      setNotice(
        applied.output_held
          ? `Art-Net will go to ${applied.target} once the venue's rig is patched and activated.`
          : `Art-Net now goes to ${applied.target}.`
      );
      // The backend also lists a failed save in target_info.warnings, which
      // already shows as an alert: only add it here when it is not there.
      const alreadyShown = Boolean(
        applied.remember_error && applied.target_info?.warnings.includes(applied.remember_error)
      );
      if (applied.remembered === false && !alreadyShown) {
        setError(applied.remember_error ?? 'The choice could not be saved: a restart goes back to the config.');
      }
      onTargetChanged?.(applied.target);
      setCheckKey((k) => k + 1);
    } catch (e) {
      setError(errorText(e, `Could not send Art-Net to ${node.ip}.`));
    } finally {
      setApplying(null);
    }
  };

  const forgetSaved = async () => {
    setForgetting(true);
    setError(null);
    setNotice(null);
    try {
      const after = await dmxApi.forgetSavedArtNetTarget();
      setTargetInfo(after);
      if (after.target) {
        setTarget(after.target);
        onTargetChanged?.(after.target);
      }
      const where = after.source === 'env' ? 'ARTNET_IP from the config' : 'the default broadcast';
      setNotice(`Saved target forgotten. Art-Net now goes to ${after.target ?? 'unknown'} (${where}).`);
      setCheckKey((k) => (k > 0 ? k + 1 : k));
    } catch (e) {
      setError(errorText(e, 'Could not forget the saved target.'));
    } finally {
      setForgetting(false);
    }
  };

  const nodes = result?.nodes ?? [];
  const source = sourceText(targetInfo);
  // A file that was ignored as unreadable can be forgotten too.
  const canForget = Boolean(targetInfo?.saved) || Boolean(targetInfo?.warnings.length);

  return (
    <Dialog open={open} onClose={onClose} maxWidth="md" fullWidth>
      <DialogTitle>Art-Net nodes on this network</DialogTitle>
      <DialogContent>
        <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
          Sending to: <strong data-testid="artnet-current-target">{target ?? 'unknown'}</strong>.
          Universes are this app's numbers
          {result ? ` (engine Net ${result.engine_net}, Sub-Net ${result.engine_subnet})` : ''}.
        </Typography>
        {source && (
          <Typography variant="body2" color="text.secondary" sx={{ mt: -1.5, mb: 2 }} data-testid="artnet-target-source">
            {source}
          </Typography>
        )}
        {targetInfo?.warnings.map((w) => (
          <Alert severity="warning" key={`target-${w}`} sx={{ mb: 1 }} data-testid="artnet-target-warning">
            {w}
          </Alert>
        ))}

        {scanning && (
          <Box component="div" data-testid="artnet-scanning" sx={{ display: 'flex', alignItems: 'center', gap: 1.5, py: 3 }}>
            <CircularProgress size={24} />
            <Typography>Scanning for Art-Net nodes…</Typography>
          </Box>
        )}

        {error && (
          <Alert severity="error" sx={{ mb: 2 }}>
            {error}
          </Alert>
        )}
        {notice && (
          <Alert severity="success" sx={{ mb: 2 }}>
            {notice}
          </Alert>
        )}
        {!scanning &&
          result?.warnings.map((w) => (
            <Alert severity="warning" key={w} sx={{ mb: 1 }}>
              {w}
            </Alert>
          ))}

        {!scanning && result && nodes.length === 0 && (
          <Box component="div" data-testid="artnet-empty" sx={{ py: 2 }}>
            <Typography variant="subtitle1" fontWeight={700}>
              No Art-Net nodes answered.
            </Typography>
            <Typography variant="body2" component="ul" sx={{ pl: 2, mt: 1 }}>
              <li>Plug this computer into the same network (and subnet) as the lighting nodes.</li>
              <li>Art-Net usually lives on 2.x.x.x or 10.x.x.x addresses with a 255.0.0.0 mask; give this computer an address in that range.</li>
              <li>Allow UDP port 6454 through Windows Firewall (inbound and outbound) for this app.</li>
              <li>Some nodes only answer once they have finished booting, so wait a moment and scan again.</li>
              <li>Wi-Fi often blocks broadcasts: use a cable if you can.</li>
            </Typography>
          </Box>
        )}

        {!scanning && nodes.length > 0 && (
          <Table size="small" data-testid="artnet-nodes">
            <TableHead>
              <TableRow>
                <TableCell>Name</TableCell>
                <TableCell>IP</TableCell>
                <TableCell>Universes out</TableCell>
                <TableCell>Ports</TableCell>
                <TableCell>Firmware</TableCell>
                <TableCell>Status</TableCell>
                <TableCell />
              </TableRow>
            </TableHead>
            <TableBody>
              {nodes.map((node) => {
                const isTarget = node.ip === target;
                return (
                  <TableRow
                    key={`${node.ip}-${node.bind_index}`}
                    data-testid={`artnet-node-${node.ip}`}
                    selected={isTarget}
                  >
                    <TableCell>
                      <Typography variant="body2" fontWeight={700}>
                        {node.short_name || '(no name)'}
                      </Typography>
                      <Typography variant="caption" color="text.secondary">
                        {node.long_name}
                      </Typography>
                    </TableCell>
                    <TableCell>
                      {node.ip}
                      {node.is_local && <Chip size="small" label="this computer" sx={{ ml: 1 }} />}
                    </TableCell>
                    <TableCell
                      title={node.ports
                        .filter((p) => p.can_output)
                        .map((p) => `Art-Net ${p.label}`)
                        .join(', ')}
                    >
                      {universesText(node)}
                    </TableCell>
                    <TableCell>{portsText(node)}</TableCell>
                    <TableCell>{node.firmware_text}</TableCell>
                    <TableCell sx={{ maxWidth: 200 }}>
                      <Typography variant="caption">{node.node_report}</Typography>
                    </TableCell>
                    <TableCell align="right">
                      {isTarget ? (
                        <Chip color="success" label="Current target" data-testid="artnet-current-chip" />
                      ) : (
                        <Button
                          variant="contained"
                          size="small"
                          disabled={applying !== null}
                          onClick={() => void chooseNode(node)}
                          sx={{ minHeight: 40, whiteSpace: 'nowrap' }}
                        >
                          {applying === node.ip ? 'Switching…' : 'Use this node'}
                        </Button>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        )}

        {checkKey > 0 && (
          <Box component="div" sx={{ mt: 2 }} data-testid="artnet-universe-check">
            <UniverseCheckTable refreshKey={checkKey} />
          </Box>
        )}
      </DialogContent>
      <DialogActions>
        {canForget && (
          <Button
            color="warning"
            onClick={() => void forgetSaved()}
            disabled={forgetting || applying !== null}
            data-testid="artnet-forget-saved"
            title={`Output goes back to ${targetInfo?.fallback.ip ?? 'the config'} now and after a restart`}
            sx={{ mr: 'auto' }}
          >
            {forgetting ? 'Forgetting…' : 'Forget saved target'}
          </Button>
        )}
        <Button onClick={() => void scan()} disabled={scanning}>
          Scan again
        </Button>
        <Button onClick={onClose}>Close</Button>
      </DialogActions>
    </Dialog>
  );
}
