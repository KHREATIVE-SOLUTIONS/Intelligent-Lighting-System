/**
 * The properties panel says when a typed place is final (slice 48): leaving
 * X, Y or Z calls `onPositionSettled`, so the editor can keep it out of a
 * pillar without ever moving a number half typed. Typing alone does not.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import FixtureProperties from '../components/rig/FixtureProperties';
import type { RigFixture } from '../types';

const FIXTURE = {
  id: 1, rig_id: 1, fixture_id: 1, name: 'Spot 1', universe: 0, dmx_address: 1,
  position_x: 0, position_y: 3, position_z: 0, rotation_x: 0, rotation_y: 0, rotation_z: 0,
  is_active: true,
} as unknown as RigFixture;

describe('FixtureProperties position fields', () => {
  afterEach(cleanup);

  it('call onPositionSettled when left, not while typed, and the name field never does', () => {
    const onChange = vi.fn();
    const settled = vi.fn();
    render(<FixtureProperties fixture={FIXTURE} onChange={onChange} onPositionSettled={settled} />);

    const x = screen.getByLabelText('X');
    fireEvent.change(x, { target: { value: '0.1' } });
    expect(onChange).toHaveBeenCalledWith({ position_x: 0.1 });
    expect(settled).not.toHaveBeenCalled();

    fireEvent.blur(x);
    fireEvent.blur(screen.getByLabelText('Y (Height)'));
    fireEvent.blur(screen.getByLabelText('Z (Depth)'));
    expect(settled).toHaveBeenCalledTimes(3);

    fireEvent.blur(screen.getByLabelText('Name'));
    expect(settled).toHaveBeenCalledTimes(3);
  });

  it('works as before without the callback', () => {
    render(<FixtureProperties fixture={FIXTURE} onChange={vi.fn()} />);
    expect(() => fireEvent.blur(screen.getByLabelText('X'))).not.toThrow();
  });
});
