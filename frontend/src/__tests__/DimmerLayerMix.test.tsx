import { describe, expect, it, afterEach } from 'vitest';
import { render, screen, cleanup } from '@testing-library/react';
import DimmerLayerMixView, { levelText, modeText } from '../components/dashboard/DimmerLayerMix';
import type { GroupDimmerMixStatus } from '../services/api';

const mix: GroupDimmerMixStatus = {
  layers: [
    { layer: 'base', name: 'Look', mode: 'base', level: 1, target: 1, configurable: false },
    { layer: 'auto', name: 'Automatic dimmer (D5)', mode: 'ltp', level: 1, target: 1, configurable: true },
    { layer: 'operator', name: 'Group dimmer effects (D1-D4)', mode: 'htp', level: 0.6, target: 0.8, configurable: true },
    { layer: 'safety', name: 'Blackout and watchdog (output stage)', mode: 'stop', level: 1, target: 1, configurable: false, blackout: false },
  ],
  groups: {
    Front: { level: 0.5, target: 0.5, running: true },
    Idle: { level: 1, target: 1, running: false },
  },
  grand_master: 0.5,
  blackout: false,
  audience_cap: 1,
  chain: '',
  modes: ['htp', 'ltp'],
  glide_per_s: 0.5,
};

describe('DimmerLayerMixView', () => {
  afterEach(() => cleanup());

  it('lists the layers bottom to top with their mode and level, and the masters, read only', () => {
    render(<DimmerLayerMixView mix={mix} />);
    const items = screen.getAllByRole('listitem').map((el) => el.textContent);
    expect(items).toEqual([
      'Look · base',
      'Automatic dimmer (D5) · LTP: replaces below · level 100%',
      'Group dimmer effects (D1-D4) · HTP: highest wins · level 60% → 80%',
      'Blackout and watchdog (output stage) · always wins',
    ]);
    // A running group shows its level; an idle group at full is not listed.
    expect(screen.getByText('Front 50%')).toBeTruthy();
    expect(screen.queryByText(/Idle/)).toBeNull();
    expect(screen.getByTestId('dimmer-masters').textContent).toBe('Grand master 50%');
    // Nothing to hit, flash or bump, and nothing to set here either.
    expect(screen.queryAllByRole('button')).toHaveLength(0);
    expect(screen.queryAllByRole('checkbox')).toHaveLength(0);
    expect(screen.queryAllByRole('slider')).toHaveLength(0);
  });

  it('says when the blackout is on and renders nothing without a status', () => {
    const blackout = { ...mix, blackout: true, layers: mix.layers.map((l) => (l.layer === 'safety' ? { ...l, blackout: true } : l)) };
    render(<DimmerLayerMixView mix={blackout} />);
    expect(screen.getByTestId('layer-safety').textContent).toContain('blackout on');
    expect(screen.getByTestId('dimmer-masters').textContent).toContain('BLACKOUT');
    cleanup();
    const { container } = render(<DimmerLayerMixView mix={undefined} />);
    expect(container.innerHTML).toBe('');
  });

  it('words the mode and a gliding level', () => {
    expect(modeText(mix.layers[1])).toBe('LTP: replaces below');
    expect(levelText(0.25, 0.25)).toBe('25%');
    expect(levelText(0.2, 0.5)).toBe('20% → 50%');
  });
});
