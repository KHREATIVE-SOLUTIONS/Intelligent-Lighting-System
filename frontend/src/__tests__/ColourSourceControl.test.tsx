import { afterEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import ColourSourceView, { adapterText, colourSourceText } from '../components/dashboard/ColourSourceControl';
import type { ColourSourceAdapter, ColourSourceStatus } from '../services/api';

const adapter = (over: Partial<ColourSourceAdapter> = {}): ColourSourceAdapter => ({
  name: 'resolume_osc',
  kind: 'osc',
  enabled: true,
  reason: null,
  running: true,
  error: null,
  detail: 'UDP 127.0.0.1:7001',
  received: 12,
  age_s: 0.2,
  ...over,
});

const ADAPTERS: ColourSourceAdapter[] = [
  adapter({ name: 'spout', kind: 'frames', enabled: false, running: false, detail: null,
    reason: 'SpoutGL Python binding not installed (optional: pip install SpoutGL)' }),
  adapter({ name: 'ndi', kind: 'frames', enabled: false, running: false, detail: null,
    reason: 'NDI Python binding (NDIlib, ndi-python) not installed' }),
  adapter(),
];

const source = (over: Partial<ColourSourceStatus> = {}): ColourSourceStatus => ({
  colour_source: 'lead',
  energy_source: 'local',
  choices: { colour_source: ['lead', 'follow_vj', 'follow_external', 'manual'], energy_source: ['local', 'follow_source'] },
  manual_colours: ['#ff0080', '#00b4ff'],
  following: false,
  keys: null,
  source_level: null,
  energy_following: false,
  external: { active: false, following: false, via: null, keys: null, level: null, age_s: null, adapters: ADAPTERS },
  ...over,
});

describe('colour source control (#73)', () => {
  afterEach(() => cleanup());

  it('words the colour source and the energy source', () => {
    expect(colourSourceText(source())).toBe("Colours: the Lighting app's own palette · energy from the local audio");
    expect(colourSourceText(source({ colour_source: 'follow_vj', following: true })))
      .toBe('Colours: following the AI VJ app · energy from the local audio');
    expect(colourSourceText(source({ colour_source: 'follow_vj' })))
      .toContain('no AI VJ app heard, own palette meanwhile');
    const ext = source({
      colour_source: 'follow_external',
      energy_source: 'follow_source',
      following: true,
      energy_following: true,
      source_level: 0.8234,
      external: { ...source().external, via: 'resolume_osc' },
    });
    expect(colourSourceText(ext))
      .toBe('Colours: following the external VJ via Resolume OSC · energy leaning toward the source (0.82)');
    expect(colourSourceText(source({ colour_source: 'manual', energy_source: 'follow_source' })))
      .toBe('Colours: manual palette · energy from the local audio (the source has none now)');
  });

  it('gives every adapter a status, the disabled ones with why', () => {
    expect(adapterText(ADAPTERS)).toBe(
      'Spout off: SpoutGL Python binding not installed (optional: pip install SpoutGL) · ' +
        'NDI off: NDI Python binding (NDIlib, ndi-python) not installed · ' +
        'Resolume OSC on (UDP 127.0.0.1:7001)',
    );
    expect(adapterText([adapter({ running: false, error: 'cannot listen on UDP 127.0.0.1:7001' })]))
      .toBe('Resolume OSC error: cannot listen on UDP 127.0.0.1:7001');
    expect(adapterText([adapter({ running: false })])).toBe('Resolume OSC ready');
    expect(adapterText([])).toBe('No capture adapters');
  });

  it('offers the four colour sources and sends the choice', () => {
    const onChange = vi.fn();
    render(<ColourSourceView source={source()} onChange={onChange} />);
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Colour source' }));
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Lead: own palette (default)',
      'Follow the AI VJ app',
      'Follow an external VJ (Resolume, Spout, NDI)',
      'Manual palette',
    ]);
    fireEvent.click(screen.getByRole('option', { name: 'Follow an external VJ (Resolume, Spout, NDI)' }));
    expect(onChange).toHaveBeenCalledWith({ colour_source: 'follow_external' });
    // No adapter line and no manual picker outside their modes.
    expect(screen.queryByTestId('colour-source-adapters')).toBeNull();
    expect(screen.queryByTestId('manual-colours')).toBeNull();
  });

  it('offers the energy sources and sends the choice', () => {
    const onChange = vi.fn();
    render(<ColourSourceView source={source()} onChange={onChange} />);
    fireEvent.mouseDown(screen.getByRole('combobox', { name: 'Energy' }));
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'Local audio (default)',
      'Follow the colour source',
    ]);
    fireEvent.click(screen.getByRole('option', { name: 'Follow the colour source' }));
    expect(onChange).toHaveBeenCalledWith({ energy_source: 'follow_source' });
  });

  it('shows the adapter status line in follow_external', () => {
    render(<ColourSourceView source={source({ colour_source: 'follow_external' })} onChange={() => {}} />);
    expect(screen.getByTestId('colour-source-adapters').textContent).toContain('Spout off: SpoutGL');
    expect(screen.getByTestId('colour-source-text').textContent).toContain('no external VJ heard');
  });

  it('picks manual colours and sends them only when asked', () => {
    const onChange = vi.fn();
    render(<ColourSourceView source={source({ colour_source: 'manual' })} onChange={onChange} />);
    const use = screen.getByRole('button', { name: 'Use these colours' }) as HTMLButtonElement;
    expect(use.disabled).toBe(true);                              // nothing changed yet
    fireEvent.change(screen.getByLabelText('Manual colour 1'), { target: { value: '#ff0000' } });
    fireEvent.click(screen.getByRole('button', { name: 'Add a third' }));
    expect(screen.getAllByLabelText(/Manual colour/)).toHaveLength(3);
    expect(onChange).not.toHaveBeenCalled();
    expect(use.disabled).toBe(false);
    fireEvent.click(use);
    expect(onChange).toHaveBeenCalledWith({ manual_colours: ['#ff0000', '#00b4ff', '#ffbf00'] });
    fireEvent.click(screen.getByRole('button', { name: 'Two only' }));
    expect(screen.getAllByLabelText(/Manual colour/)).toHaveLength(2);
  });

  it('is absent on a backend without source modes', () => {
    const { container } = render(<ColourSourceView source={undefined} onChange={() => {}} />);
    expect(container.innerHTML).toBe('');
  });
});
