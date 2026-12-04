import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import PaletteCapView, { paletteCapText } from '../components/dashboard/PaletteCapControl';
import type { PaletteCapStatus } from '../services/api';

const cap = (over: Partial<PaletteCapStatus> = {}): PaletteCapStatus => ({
  setting: '3',
  colours: 3,
  palette: 'purple_gold',
  label: 'purple / gold',
  keys: [[0.8, 0.1, 1], [1, 0.75, 0]],
  turn: 0,
  crossfading: false,
  waiting: null,
  changes: 4,
  last_change: { kind: 'drop', section: 'drop', palette: 'purple_gold', ago_s: 3 },
  ...over,
});

describe('palette cap control (#71)', () => {
  afterEach(() => cleanup());

  it('words the cap, the palette and what it is waiting for', () => {
    expect(paletteCapText(cap())).toBe('Colour cap: 3 at a time · purple / gold');
    expect(paletteCapText(cap({ setting: '2', colours: 2, crossfading: true })))
      .toBe('Colour cap: 2 at a time · purple / gold · crossfading');
    expect(paletteCapText(cap({ waiting: 'drop' }))).toContain('next palette on the downbeat');
    expect(paletteCapText(cap({ waiting: 'turn' }))).toContain('next turn on the downbeat');
    expect(paletteCapText(cap({ setting: 'off', colours: null, label: null, keys: null })))
      .toBe('Colour cap off: every colour source shows as designed');
  });

  it('offers 2, 3 and off, and sends the choice', () => {
    const onChange = vi.fn();
    render(<PaletteCapView cap={cap()} onChange={onChange} />);
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Colours at once' }));
    const options = screen.getAllByRole('option').map((o) => o.textContent);
    expect(options).toEqual(['2 colours', '3 colours (default)', 'Off: no cap']);
    fireEvent.click(screen.getByRole('option', { name: 'Off: no cap' }));
    expect(onChange).toHaveBeenCalledWith('off');
    // One swatch per key colour of the active palette.
    expect(document.querySelectorAll('[data-swatch]').length).toBe(2);
  });

  it('is absent on a backend without the cap', () => {
    const { container } = render(<PaletteCapView cap={undefined} onChange={() => {}} />);
    expect(container.innerHTML).toBe('');
  });
});
