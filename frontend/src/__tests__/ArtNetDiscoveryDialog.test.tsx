import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import ArtNetDiscoveryDialog from '../components/dashboard/ArtNetDiscoveryDialog';
import {
  dmxApi,
  type ArtNetDiscoveryResult,
  type ArtNetNode,
  type ArtNetTargetInfo,
} from '../services/api';

vi.mock('../services/api', () => ({
  dmxApi: {
    discoverArtNetNodes: vi.fn(),
    useArtNetNode: vi.fn(),
    forgetSavedArtNetTarget: vi.fn(),
    universeCheck: vi.fn(),
  },
}));

const api = vi.mocked(dmxApi);

const port = (index: number, address: number, appUniverse: number | null) => ({
  index,
  port_address: address,
  label: `0:${address >> 4}:${address & 15}`,
  can_output: true,
  can_input: false,
  outputting: true,
  protocol: 'DMX512',
  app_universe: appUniverse,
});

const node = (ip: string, extra: Partial<ArtNetNode> = {}): ArtNetNode => ({
  ip,
  reported_ip: ip,
  short_name: 'Node',
  long_name: 'A node',
  node_report: '#0001 [0001] OK',
  firmware_text: '1.2',
  num_ports: 1,
  ports: [port(0, 0, 0)],
  universes_out: [0],
  port_addresses_out: [0],
  drives_live_universes: [],
  is_current_target: false,
  is_local: false,
  bind_index: 1,
  mac: null,
  oem_hex: '0x0000',
  esta_hex: '0x0000',
  ...extra,
});

const MA = node('2.0.0.50', {
  short_name: 'MA NODE4',
  long_name: 'MA Lighting grandMA2 NODE4 1K',
  firmware_text: '3.5',
  num_ports: 4,
  ports: [port(0, 16, 0), port(1, 17, 1), port(2, 18, 2), port(3, 19, 3)],
  universes_out: [0, 1, 2, 3],
  port_addresses_out: [16, 17, 18, 19],
});
const ODE = node('10.0.0.20', { short_name: 'ODE Mk2' });

const found = (nodes: ArtNetNode[], extra: Partial<ArtNetDiscoveryResult> = {}): ArtNetDiscoveryResult => ({
  nodes,
  warnings: [],
  timeout: 2,
  listen_port: 6454,
  current_target: '255.255.255.255',
  engine_net: 0,
  engine_subnet: 1,
  ...extra,
});

describe('ArtNetDiscoveryDialog', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.universeCheck.mockResolvedValue({
      status: 'ok', reason: 'Every patched universe (0) goes out of MA NODE4.', target: '2.0.0.50',
      target_mode: 'unicast', node: null, patched_universes: [0], node_universes: [0, 1, 2, 3],
      missing: [], node_only: [1, 2, 3], off_by_one: null, engine_net: 0, engine_subnet: 1,
      numbering: '', scanned_at: 1,
      universes: [{ universe: 0, fixtures: 4, node_outputs: true, status: 'ok', art_net: '0:1:0' }],
    });
  });
  afterEach(cleanup);

  it('shows a scanning state, then the nodes it found', async () => {
    let finish: (r: ArtNetDiscoveryResult) => void = () => {};
    api.discoverArtNetNodes.mockReturnValue(new Promise((resolve) => (finish = resolve)));

    render(<ArtNetDiscoveryDialog open onClose={() => {}} currentTarget="255.255.255.255" />);

    expect(screen.getByTestId('artnet-scanning')).toBeTruthy();
    expect(api.discoverArtNetNodes).toHaveBeenCalledTimes(1);

    finish(found([MA, ODE]));
    const table = await screen.findByTestId('artnet-nodes');
    expect(screen.queryByTestId('artnet-scanning')).toBeNull();
    const row = within(table).getByTestId('artnet-node-2.0.0.50');
    expect(within(row).getByText('MA NODE4')).toBeTruthy();
    expect(within(row).getByText('0, 1, 2, 3')).toBeTruthy();
    expect(within(row).getByText('4 out')).toBeTruthy();
    expect(within(row).getByText('3.5')).toBeTruthy();
    expect(within(row).getByText('#0001 [0001] OK')).toBeTruthy();
    expect(within(table).getAllByRole('button', { name: 'Use this node' })).toHaveLength(2);
  });

  it('marks the node that is the current target', async () => {
    api.discoverArtNetNodes.mockResolvedValue(found([MA, ODE], { current_target: '2.0.0.50' }));

    render(<ArtNetDiscoveryDialog open onClose={() => {}} currentTarget="2.0.0.50" />);

    const row = await screen.findByTestId('artnet-node-2.0.0.50');
    expect(within(row).getByTestId('artnet-current-chip')).toBeTruthy();
    expect(within(row).queryByRole('button', { name: 'Use this node' })).toBeNull();
    const other = screen.getByTestId('artnet-node-10.0.0.20');
    expect(within(other).getByRole('button', { name: 'Use this node' })).toBeTruthy();
  });

  it('Use this node sends output there and moves the current-target mark', async () => {
    api.discoverArtNetNodes.mockResolvedValue(found([MA, ODE]));
    api.useArtNetNode.mockResolvedValue({
      status: 'configured', target: '2.0.0.50', port: 6454, connected: true, output_held: false,
    });
    const onTargetChanged = vi.fn();

    render(
      <ArtNetDiscoveryDialog open onClose={() => {}} currentTarget="255.255.255.255" onTargetChanged={onTargetChanged} />
    );

    const row = await screen.findByTestId('artnet-node-2.0.0.50');
    fireEvent.click(within(row).getByRole('button', { name: 'Use this node' }));

    await waitFor(() => expect(api.useArtNetNode).toHaveBeenCalledWith('2.0.0.50', 'MA NODE4'));
    await waitFor(() => expect(within(row).getByTestId('artnet-current-chip')).toBeTruthy());
    expect(screen.getByTestId('artnet-current-target').textContent).toBe('2.0.0.50');
    expect(screen.getByText('Art-Net now goes to 2.0.0.50.')).toBeTruthy();
    expect(onTargetChanged).toHaveBeenCalledWith('2.0.0.50');
  });

  it('checks the universes against the node once one is chosen, from the scan it just did', async () => {
    api.discoverArtNetNodes.mockResolvedValue(found([MA, ODE]));
    api.useArtNetNode.mockResolvedValue({
      status: 'configured', target: '2.0.0.50', port: 6454, connected: true, output_held: false,
    });

    render(<ArtNetDiscoveryDialog open onClose={() => {}} currentTarget="255.255.255.255" />);

    const row = await screen.findByTestId('artnet-node-2.0.0.50');
    expect(screen.queryByTestId('artnet-universe-check')).toBeNull();
    expect(api.universeCheck).not.toHaveBeenCalled();

    fireEvent.click(within(row).getByRole('button', { name: 'Use this node' }));

    expect(await screen.findByTestId('universe-row-0')).toBeTruthy();
    expect(screen.getByTestId('artnet-universe-check')).toBeTruthy();
    // No second ArtPoll: the dialog's own scan is what the check reads.
    expect(api.universeCheck).toHaveBeenCalledWith(false);
    expect(api.discoverArtNetNodes).toHaveBeenCalledTimes(1);
  });

  it('explains what to check when no node answers', async () => {
    api.discoverArtNetNodes.mockResolvedValue(found([]));

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    const empty = await screen.findByTestId('artnet-empty');
    expect(empty.textContent).toContain('No Art-Net nodes answered');
    expect(empty.textContent).toContain('same network');
    expect(empty.textContent).toContain('UDP port 6454');
    expect(empty.textContent).toContain('Windows Firewall');
    expect(empty.textContent).toContain('2.x.x.x');
    expect(empty.textContent).toContain('10.x.x.x');
  });

  it('shows scan warnings and errors, and scans again on request', async () => {
    api.discoverArtNetNodes.mockResolvedValueOnce(
      found([], { warnings: ['Port 6454 is in use by another program on this computer'] })
    );
    api.discoverArtNetNodes.mockRejectedValueOnce({ response: { data: { detail: 'Could not open a network socket' } } });

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    expect(await screen.findByText(/Port 6454 is in use/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Scan again' }));
    expect(await screen.findByText('Could not open a network socket')).toBeTruthy();
    expect(api.discoverArtNetNodes).toHaveBeenCalledTimes(2);
  });

  it('shows why a node could not be used', async () => {
    api.discoverArtNetNodes.mockResolvedValue(found([ODE]));
    api.useArtNetNode.mockRejectedValue({ response: { data: { detail: '10.0.0.255 looks like a broadcast address' } } });

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Use this node' }));
    expect(await screen.findByText('10.0.0.255 looks like a broadcast address')).toBeTruthy();
  });

  const info = (extra: Partial<ArtNetTargetInfo> = {}): ArtNetTargetInfo => ({
    target: '2.0.0.50',
    mode: 'unicast',
    source: 'saved',
    node_name: 'MA NODE4',
    saved: { ip: '2.0.0.50', mode: 'unicast', node_name: 'MA NODE4', saved_at: 1 },
    fallback: { ip: '127.0.0.1', source: 'env' },
    warnings: [],
    rule: 'saved target file, else ARTNET_IP, else the default',
    ...extra,
  });

  it('says a saved target is kept after a restart, and Forget sends output back to the config', async () => {
    api.discoverArtNetNodes.mockResolvedValue(
      found([MA, ODE], { current_target: '2.0.0.50', target_info: info() })
    );
    api.forgetSavedArtNetTarget.mockResolvedValue({
      ...info({ target: '127.0.0.1', source: 'env', node_name: null, saved: null }),
      status: 'forgotten',
      output_held: false,
    });
    const onTargetChanged = vi.fn();

    render(<ArtNetDiscoveryDialog open onClose={() => {}} currentTarget="2.0.0.50" onTargetChanged={onTargetChanged} />);

    const source = await screen.findByTestId('artnet-target-source');
    expect(source.textContent).toContain('Saved (MA NODE4)');
    expect(source.textContent).toContain('kept after a restart');

    fireEvent.click(screen.getByTestId('artnet-forget-saved'));

    await waitFor(() => expect(api.forgetSavedArtNetTarget).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(/Saved target forgotten\. Art-Net now goes to 127\.0\.0\.1/)).toBeTruthy();
    expect(screen.getByTestId('artnet-current-target').textContent).toBe('127.0.0.1');
    expect(screen.getByTestId('artnet-target-source').textContent).toContain('From ARTNET_IP');
    expect(screen.queryByTestId('artnet-forget-saved')).toBeNull();
    expect(onTargetChanged).toHaveBeenCalledWith('127.0.0.1');
  });

  it('hides Forget when nothing is saved', async () => {
    api.discoverArtNetNodes.mockResolvedValue(
      found([MA], { target_info: info({ target: '255.255.255.255', source: 'default', node_name: null, saved: null }) })
    );

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    expect((await screen.findByTestId('artnet-target-source')).textContent).toContain('default broadcast');
    expect(screen.queryByTestId('artnet-forget-saved')).toBeNull();
  });

  it('shows an ignored saved file and lets it be forgotten', async () => {
    api.discoverArtNetNodes.mockResolvedValue(
      found([], {
        target_info: info({
          target: '127.0.0.1', source: 'env', node_name: null, saved: null,
          warnings: ['Ignored the saved Art-Net target in artnet_target.json: not a JSON object'],
        }),
      })
    );

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    expect((await screen.findByTestId('artnet-target-warning')).textContent).toContain('Ignored the saved Art-Net target');
    expect(screen.getByTestId('artnet-forget-saved')).toBeTruthy();
  });

  it('warns when the chosen node could not be saved', async () => {
    api.discoverArtNetNodes.mockResolvedValue(found([MA]));
    api.useArtNetNode.mockResolvedValue({
      status: 'configured', target: '2.0.0.50', port: 6454, connected: true, output_held: false,
      remembered: false, remember_error: 'Could not save the Art-Net target: read-only disk',
    });

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Use this node' }));
    expect(await screen.findByText('Could not save the Art-Net target: read-only disk')).toBeTruthy();
  });

  it('shows a failed save once when the backend also lists it as a target warning', async () => {
    const message = 'Could not save the Art-Net target: read-only disk';
    api.discoverArtNetNodes.mockResolvedValue(found([MA]));
    api.useArtNetNode.mockResolvedValue({
      status: 'configured', target: '2.0.0.50', port: 6454, connected: true, output_held: false,
      remembered: false, remember_error: message,
      target_info: info({ source: 'session', saved: null, node_name: null, warnings: [message] }),
    });

    render(<ArtNetDiscoveryDialog open onClose={() => {}} />);

    fireEvent.click(await screen.findByRole('button', { name: 'Use this node' }));
    await screen.findByTestId('artnet-target-warning');
    expect(screen.getAllByText(message)).toHaveLength(1);
  });

  it('does not scan while closed', () => {
    render(<ArtNetDiscoveryDialog open={false} onClose={() => {}} />);
    expect(api.discoverArtNetNodes).not.toHaveBeenCalled();
  });
});
