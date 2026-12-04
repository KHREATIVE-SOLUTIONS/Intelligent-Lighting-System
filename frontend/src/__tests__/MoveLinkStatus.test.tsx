import { describe, expect, it, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import MoveLinkStatusView, { beatsText, linkText, mibText } from '../components/dashboard/MoveLinkStatus';
import type { GroupDimmerMoveLinkStatus } from '../services/api';

const status = (over: Partial<GroupDimmerMoveLinkStatus> = {}): GroupDimmerMoveLinkStatus => ({
  mib: {
    enabled: true, max_wait_beats: 2, waiting: 3, waiting_fixtures: ['mh0', 'mh1', 'mh4'],
    fading_colour: 0, moved_in_black: 5, moved_after_wait: 1,
  },
  link_enabled: true,
  movement: { running: true, look: 'columns_tilt_ripple', motion: 'tilt', cycle_beats: 8, heads: 5, phases: 3 },
  linked: [{
    group: 'Beams', effect: 'chase', state: 'linked', look: 'columns_tilt_ripple',
    order: ['mh2', 'mh1', 'mh3', 'mh0', 'mh4'], phase: 0.375, lap_beats: 8,
  }],
  auto_linked: false,
  ...over,
});

describe('MoveLinkStatusView', () => {
  afterEach(() => cleanup());

  it('shows move in black on with its wait and how many fixtures wait in black', () => {
    render(<MoveLinkStatusView status={status()} />);
    expect(screen.getByTestId('mib-line').textContent).toBe(
      'Move in black: on (waits up to 2 beats) · 3 fixtures waiting in black');
  });

  it('shows the linked group, the order it takes from the movement and its phase', () => {
    render(<MoveLinkStatusView status={status()} />);
    expect(screen.getByTestId('link-Beams').textContent).toBe(
      'Linked to movement: group Beams · order mh2 → mh1 → mh3 → mh0 → mh4 · phase 38% · lap 8 beats');
    expect(screen.getByTestId('movement-chip').textContent).toBe('Movement columns_tilt_ripple · 3 phases');
  });

  it('says when move in black is off, the movement has stopped, and the automatic chase is linked', () => {
    const s = status({
      mib: { ...status().mib, enabled: false, waiting: 0 },
      movement: { ...status().movement, running: false },
      linked: [{ ...status().linked[0], state: 'holding' }],
      auto_linked: true,
      link_enabled: false,
    });
    render(<MoveLinkStatusView status={s} />);
    expect(screen.getByTestId('mib-line').textContent).toBe('Move in black: off');
    expect(screen.getByTestId('link-Beams').textContent).toMatch(/^Linked to movement \(movement stopped, running on\)/);
    expect(screen.getByTestId('auto-link')).toBeTruthy();
    expect(screen.getByTestId('movement-chip').textContent).toBe('No movement wave');
    expect(screen.getByText('Link off')).toBeTruthy();
  });

  it('is read only: no buttons, switches or sliders', () => {
    render(<MoveLinkStatusView status={status()} />);
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.queryAllByRole('slider')).toHaveLength(0);
  });

  it('renders nothing without a status, and words the counts', () => {
    const { container } = render(<MoveLinkStatusView status={undefined} />);
    expect(container.textContent).toBe('');
    expect(beatsText(0.5)).toBe('1/2 beat');
    expect(beatsText(1)).toBe('1 beat');
    expect(mibText(status({ mib: { ...status().mib, waiting: 1 } }))).toMatch(/1 fixture waiting in black$/);
    expect(linkText({ ...status().linked[0], state: 'waiting', order: [], phase: null, lap_beats: null }))
      .toBe('Linked to movement (waiting for one): group Beams');
  });
});
