import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import BeatSourceControl, { describeLink } from '../components/common/BeatSourceControl';
import { beatSourceApi, type BeatSourceStatus } from '../services/api';

vi.mock('../services/api', () => ({
  beatSourceApi: {
    get: vi.fn(),
    set: vi.fn(),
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
