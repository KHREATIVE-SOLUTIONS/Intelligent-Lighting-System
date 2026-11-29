import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import BeatSourceControl, { describeLink } from '../components/common/BeatSourceControl';
import { beatSourceApi, type BeatSourceStatus, type MidiClockStatus } from '../services/api';

vi.mock('../services/api', () => ({
  beatSourceApi: {
    get: vi.fn(),
    set: vi.fn(),
    tap: vi.fn(),
    nudge: vi.fn(),
    resync: vi.fn(),
    tempo: vi.fn(),
    clearTap: vi.fn(),
  },
}));

const api = vi.mocked(beatSourceApi);

const audioOnly: BeatSourceStatus = {
  beat_source: 'audio',
  prodjlink_bind: '0.0.0.0',
  listening: false,
  error: null,
  status_error: null,
  in_use: 'audio',
  phase_locked: false,
  receive_only: true,
  link: {
    active: false,
    following: null,
    master: null,
    bpm: null,
    beat_in_bar: null,
    phase_locked: false,
    devices: [],
    packets: 0,
    ignored: 0,
  },
};

const booth: BeatSourceStatus = {
  ...audioOnly,
  beat_source: 'auto',
  listening: true,
  in_use: 'prodjlink',
  link: {
    active: true,
    following: 2,
    master: 2,
    bpm: 128.0,
    beat_in_bar: 3,
    phase_locked: false,
    devices: [
      { device: 2, name: 'CDJ-3000', bpm: 128, beat_in_bar: 3, is_master: true, age_s: 0.1 },
      { device: 3, name: 'CDJ-3000', bpm: 124, beat_in_bar: 1, is_master: false, age_s: 0.3 },
    ],
    packets: 40,
    ignored: 0,
  },
};

afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('BeatSourceControl', () => {
  it('switches to Auto through the menu and shows the booth', async () => {
    api.get.mockResolvedValue(audioOnly);
    api.set.mockImplementation(async () => {
      api.get.mockResolvedValue(booth); // the box now reports the new choice
      return booth;
    });
    render(<BeatSourceControl />);

    await waitFor(() => expect(api.get).toHaveBeenCalled());
    fireEvent.mouseDown(screen.getByRole('combobox'));
    const listbox = await screen.findByRole('listbox');
    fireEvent.click(within(listbox).getByRole('option', { name: 'Auto' }));

    await waitFor(() => expect(api.set).toHaveBeenCalledWith('auto'));
    expect(await screen.findByText('128.0 BPM')).toBeTruthy();
    expect(screen.getByText(/2 devices seen, master 2/)).toBeTruthy();
    expect(screen.getByText(/never sends anything/i)).toBeTruthy();
    expect(screen.getByTestId('bar-dot-3').getAttribute('data-on')).toBe('true');
    expect(screen.getByTestId('bar-dot-1').getAttribute('data-on')).toBe('false');
  });

  it('shows nothing extra on audio', async () => {
    api.get.mockResolvedValue(audioOnly);
    render(<BeatSourceControl />);

    await waitFor(() => expect(api.get).toHaveBeenCalled());
    expect(screen.queryByText(/never sends anything/i)).toBeNull();
    expect(screen.queryByTestId('bar-dot-1')).toBeNull();
  });

  it('says Pro DJ Link is waiting, not on audio, when no players are heard', async () => {
    api.get.mockResolvedValue({ ...audioOnly, beat_source: 'prodjlink', listening: true });
    render(<BeatSourceControl />);

    expect(await screen.findByText('Waiting for players')).toBeTruthy();
    expect(screen.queryByText('Following audio')).toBeNull();
  });

  it('marks the beat clock phase locked only while the booth steers it', async () => {
    const locked: BeatSourceStatus = {
      ...booth,
      phase_locked: true,
      link: { ...booth.link!, phase_locked: true },
    };
    api.get.mockResolvedValue(locked);
    render(<BeatSourceControl />);
    expect(await screen.findByText('Phase locked')).toBeTruthy();
    cleanup();

    // On the booth's tempo but not locked (a deck just stopped): no marker.
    api.get.mockResolvedValue(booth);
    render(<BeatSourceControl />);
    expect(await screen.findByText('128.0 BPM')).toBeTruthy();
    expect(screen.queryByText('Phase locked')).toBeNull();
    cleanup();

    // Audio never shows it, whatever the network last said.
    api.get.mockClear();
    api.get.mockResolvedValue({ ...locked, beat_source: 'audio' });
    render(<BeatSourceControl />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    await new Promise((resolve) => setTimeout(resolve, 0)); // let the status land
    expect(screen.queryByText('Phase locked')).toBeNull();
  });

  it('reports a listener that could not bind', async () => {
    api.get.mockResolvedValue({
      ...audioOnly,
      beat_source: 'prodjlink',
      error: 'Could not listen on 0.0.0.0:50001: in use',
    });
    render(<BeatSourceControl />);

    expect(await screen.findByText(/Could not listen on 0.0.0.0:50001/)).toBeTruthy();
  });
});

const idleClock: MidiClockStatus = {
  available: true,
  ports: ['DJM-900NXS2 0', 'Xone:96 1'],
  ports_error: null,
  port: 'DJM-900NXS2 0',
  listening: true,
  connected: true,
  error: null,
  ticking: false,
  running: false,
  transport: 'free',
  active: false,
  bpm: null,
  beat_in_bar: null,
  phase_locked: false,
  messages: 0,
  ignored: 0,
};

const onClock: BeatSourceStatus = {
  ...audioOnly,
  beat_source: 'midiclock',
  in_use: 'midiclock',
  phase_locked: true,
  midi_clock_port: 'DJM-900NXS2 0',
  midi_clock: {
    ...idleClock,
    ticking: true,
    running: true,
    transport: 'playing',
    active: true,
    bpm: 124.0,
    beat_in_bar: 2,
    phase_locked: true,
    messages: 2400,
  },
};

describe('BeatSourceControl with MIDI clock', () => {
  it('offers MIDI clock in the menu', async () => {
    api.get.mockResolvedValue(audioOnly);
    api.set.mockResolvedValue({ ...onClock, midi_clock: idleClock, phase_locked: false });
    render(<BeatSourceControl />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    fireEvent.mouseDown(screen.getByRole('combobox'));
    const listbox = await screen.findByRole('listbox');
    fireEvent.click(within(listbox).getByRole('option', { name: 'MIDI clock' }));
    await waitFor(() => expect(api.set).toHaveBeenCalledWith('midiclock'));
  });

  it('shows the BPM, running, the beat dot and phase lock while the clock runs', async () => {
    api.get.mockResolvedValue(onClock);
    render(<BeatSourceControl />);
    expect(await screen.findByText('Following MIDI clock')).toBeTruthy();
    expect(screen.getByText('124.0 BPM')).toBeTruthy();
    expect(screen.getByText('Phase locked')).toBeTruthy();
    expect(screen.getByTestId('midi-clock-status').textContent).toBe(
      'MIDI clock running on DJM-900NXS2 0'
    );
    expect(screen.getByTestId('bar-dot-2').getAttribute('data-on')).toBe('true');
    // No Pro DJ Link line in MIDI clock mode.
    expect(screen.queryByText(/players heard/)).toBeNull();
  });

  it('says stopped and shows no beat when a Stop arrived', async () => {
    api.get.mockResolvedValue({
      ...onClock,
      phase_locked: false,
      midi_clock: {
        ...onClock.midi_clock!,
        running: false,
        transport: 'stopped',
        active: false,
        beat_in_bar: null,
        phase_locked: false,
      },
    });
    render(<BeatSourceControl />);
    expect(await screen.findByText('MIDI clock stopped')).toBeTruthy();
    expect(screen.getByText('124.0 BPM')).toBeTruthy(); // the tempo is still known
    expect(screen.queryByText('Phase locked')).toBeNull();
    expect(screen.getByTestId('midi-clock-status').textContent).toBe(
      'MIDI clock stopped on DJM-900NXS2 0'
    );
    for (const n of [1, 2, 3, 4]) {
      expect(screen.getByTestId(`bar-dot-${n}`).getAttribute('data-on')).toBe('false');
    }
  });

  it('picks a MIDI port and keeps the mode', async () => {
    api.get.mockResolvedValue({ ...onClock, midi_clock: idleClock, phase_locked: false });
    api.set.mockResolvedValue({ ...onClock, midi_clock_port: 'Xone:96 1' });
    render(<BeatSourceControl />);
    expect(await screen.findByText('Waiting for MIDI clock')).toBeTruthy();
    const pickers = screen.getAllByRole('combobox');
    expect(pickers).toHaveLength(2);
    fireEvent.mouseDown(pickers[1]);
    const listbox = await screen.findByRole('listbox');
    fireEvent.click(within(listbox).getByRole('option', { name: 'Xone:96 1' }));
    await waitFor(() =>
      expect(api.set).toHaveBeenCalledWith('midiclock', undefined, 'Xone:96 1')
    );
  });

  it('shows an unplugged saved port and the retry message', async () => {
    api.get.mockResolvedValue({
      ...onClock,
      phase_locked: false,
      midi_clock_port: 'Rane Seventy 0',
      midi_clock: {
        ...idleClock,
        ports: [],
        port: 'Rane Seventy 0',
        connected: false,
        error: "MIDI input 'Rane Seventy 0' not found",
      },
    });
    render(<BeatSourceControl />);
    expect(await screen.findByText("MIDI input 'Rane Seventy 0' not found")).toBeTruthy();
    expect(screen.getByText('Rane Seventy 0 (not connected)')).toBeTruthy();
  });

  it('explains when MIDI is not installed, without a port picker', async () => {
    api.get.mockResolvedValue({
      ...onClock,
      phase_locked: false,
      midi_clock_port: null,
      midi_clock: {
        ...idleClock,
        available: false,
        ports: [],
        port: null,
        connected: false,
        listening: false,
        error: 'MIDI clock needs the mido and python-rtmidi packages',
      },
    });
    render(<BeatSourceControl />);
    expect(await screen.findByText(/needs the mido and python-rtmidi/)).toBeTruthy();
    expect(screen.getAllByRole('combobox')).toHaveLength(1);
  });

  it('in Auto prefers the booth over a running clock', async () => {
    api.get.mockResolvedValue({ ...booth, midi_clock_port: 'DJM-900NXS2 0', midi_clock: onClock.midi_clock });
    render(<BeatSourceControl />);
    expect(await screen.findByText('Following Pro DJ Link')).toBeTruthy();
    expect(screen.getByText('128.0 BPM')).toBeTruthy();
    expect(screen.queryByText('124.0 BPM')).toBeNull();
    expect(screen.getByTestId('bar-dot-3').getAttribute('data-on')).toBe('true');
  });

  it('in Auto follows the clock when no players are heard', async () => {
    api.get.mockResolvedValue({
      ...onClock,
      beat_source: 'auto',
      listening: true,
    });
    render(<BeatSourceControl />);
    expect(await screen.findByText('Following MIDI clock')).toBeTruthy();
    expect(screen.getByText('No players heard: following MIDI clock (on 0.0.0.0)')).toBeTruthy();
  });
});

describe('describeLink', () => {
  it('says the master is unknown when no status packets arrive', () => {
    const noMaster = { ...booth, link: { ...booth.link!, master: null } };
    expect(describeLink(noMaster)).toBe('2 devices seen, master unknown');
  });

  it('says Auto is on audio when no players are heard', () => {
    expect(describeLink({ ...audioOnly, beat_source: 'auto' })).toBe(
      'No players heard: beats from the audio input'
    );
  });
});

const tapping: BeatSourceStatus = {
  ...audioOnly,
  beat_source: 'tap',
  in_use: 'tap',
  phase_locked: true,
  tap: { running: true, bpm: 128.0, taps: 8, beat_in_bar: 2 },
  nudge_ms: 0,
};

const tapUntapped: BeatSourceStatus = {
  ...tapping,
  in_use: 'audio',
  phase_locked: false,
  tap: { running: false, bpm: null, taps: 0, beat_in_bar: null },
};

const settle = () => new Promise((r) => setTimeout(r, 20));

describe('Tap tempo', () => {
  it('shows the tapped tempo, beat and phase lock', async () => {
    api.get.mockResolvedValue(tapping);
    render(<BeatSourceControl />);
    expect(await screen.findByText('128.0 BPM')).toBeTruthy();
    expect(screen.getByText('Following tap tempo')).toBeTruthy();
    expect(screen.getByText('Phase locked')).toBeTruthy();
    expect(screen.getByTestId('bar-dot-2').getAttribute('data-on')).toBe('true');
    expect(screen.queryByText(/never sends anything/i)).toBeNull();
  });

  it('sends a tap stamped at the pointerdown moment', async () => {
    api.get.mockResolvedValue(tapUntapped);
    api.tap.mockResolvedValue(tapping);
    const now = vi.spyOn(performance, 'now').mockReturnValue(4321.5);
    render(<BeatSourceControl />);
    const button = await screen.findByTestId('tap-button');
    fireEvent.pointerDown(button);
    now.mockReturnValue(9999); // the send comes later: it must not be the stamp
    await waitFor(() => expect(api.tap).toHaveBeenCalledWith(4321.5));
    // The click that follows a pointerdown is not a second tap.
    fireEvent.click(button);
    await settle();
    expect(api.tap).toHaveBeenCalledTimes(1);
    expect(await screen.findByText('128.0 BPM')).toBeTruthy();
    now.mockRestore();
  });

  it('taps on the T key with the keydown stamp, in order', async () => {
    api.get.mockResolvedValue(tapUntapped);
    api.tap.mockResolvedValue(tapping);
    const now = vi.spyOn(performance, 'now');
    render(<BeatSourceControl />);
    await screen.findByTestId('tap-button');
    now.mockReturnValue(1000);
    fireEvent.keyDown(document.body, { key: 't' });
    now.mockReturnValue(1468.75);
    fireEvent.keyDown(document.body, { key: 'T' });
    await waitFor(() => expect(api.tap).toHaveBeenCalledTimes(2));
    expect(api.tap.mock.calls.map((c) => c[0])).toEqual([1000, 1468.75]);
    // Held down (auto-repeat) or with a modifier: not a tap.
    fireEvent.keyDown(document.body, { key: 't', repeat: true });
    fireEvent.keyDown(document.body, { key: 't', ctrlKey: true });
    await settle();
    expect(api.tap).toHaveBeenCalledTimes(2);
    now.mockRestore();
  });

  it('taps on T straight after choosing Tap in the menu', async () => {
    api.get.mockResolvedValue(audioOnly);
    api.set.mockImplementation(async () => {
      api.get.mockResolvedValue(tapUntapped);
      return tapUntapped;
    });
    api.tap.mockResolvedValue(tapping);
    render(<BeatSourceControl />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    const select = screen.getByRole('combobox');
    fireEvent.mouseDown(select);
    const listbox = await screen.findByRole('listbox');
    fireEvent.click(within(listbox).getByRole('option', { name: 'Tap' }));
    await waitFor(() => expect(api.set).toHaveBeenCalledWith('tap'));
    await screen.findByTestId('tap-button');
    // Focus is back on the closed select: T must still tap.
    select.focus();
    fireEvent.keyDown(document.activeElement ?? document.body, { key: 't' });
    await waitFor(() => expect(api.tap).toHaveBeenCalledTimes(1));
  });

  it('ignores the T key while typing in a text input', async () => {
    api.get.mockResolvedValue(tapUntapped);
    render(
      <>
        <input aria-label="Scene name" />
        <BeatSourceControl />
      </>
    );
    await screen.findByTestId('tap-button');
    const input = screen.getByLabelText('Scene name');
    input.focus();
    fireEvent.keyDown(input, { key: 't' });
    await settle();
    expect(api.tap).not.toHaveBeenCalled();
  });

  it('does not listen for T off Tap', async () => {
    api.get.mockResolvedValue(audioOnly);
    render(<BeatSourceControl />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    fireEvent.keyDown(document.body, { key: 't' });
    await settle();
    expect(api.tap).not.toHaveBeenCalled();
    expect(screen.queryByTestId('tap-button')).toBeNull();
  });

  it('half, double, nudge, resync and clear call the API', async () => {
    api.get.mockResolvedValue(tapping);
    for (const fn of [api.tempo, api.nudge, api.resync, api.clearTap]) fn.mockResolvedValue(tapping);
    render(<BeatSourceControl />);
    await screen.findByText('128.0 BPM');
    fireEvent.click(screen.getByRole('button', { name: '÷2' }));
    await waitFor(() => expect(api.tempo).toHaveBeenCalledWith('half'));
    fireEvent.click(screen.getByRole('button', { name: '×2' }));
    await waitFor(() => expect(api.tempo).toHaveBeenCalledWith('double'));
    fireEvent.click(screen.getByRole('button', { name: /Earlier/ }));
    await waitFor(() => expect(api.nudge).toHaveBeenCalledWith('earlier'));
    fireEvent.click(screen.getByRole('button', { name: /Later/ }));
    await waitFor(() => expect(api.nudge).toHaveBeenCalledWith('later'));
    fireEvent.click(screen.getByRole('button', { name: /Resync/ }));
    await waitFor(() => expect(api.resync).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }));
    await waitFor(() => expect(api.clearTap).toHaveBeenCalled());
  });

  it('nudges the engine clock on Audio and shows the offset', async () => {
    api.get.mockResolvedValue(audioOnly);
    api.nudge.mockResolvedValue({ ...audioOnly, nudge_ms: 20 });
    render(<BeatSourceControl />);
    await waitFor(() => expect(api.get).toHaveBeenCalled());
    fireEvent.click(screen.getByRole('button', { name: /Earlier/ }));
    await waitFor(() => expect(api.nudge).toHaveBeenCalledWith('earlier'));
    expect((await screen.findByTestId('nudge-offset')).textContent).toBe('Beat +20 ms');
  });

  it('shows a refused action', async () => {
    api.get.mockResolvedValue(tapping);
    api.tempo.mockRejectedValue({
      response: { data: { detail: '256.0 BPM is outside 60-190 BPM' } },
    });
    render(<BeatSourceControl />);
    await screen.findByText('128.0 BPM');
    fireEvent.click(screen.getByRole('button', { name: '×2' }));
    expect(await screen.findByText('256.0 BPM is outside 60-190 BPM')).toBeTruthy();
  });
});
