// What the audience cannot see past the pillars (slice 49, backlog #58,
// docs/ROOM_SCAN.md): the share of the crowd floor whose line to the booth (or
// the stage) a pillar cuts, and the one plain line the 3D view shows for it.
import { useRef } from 'react';
import { afterEach, describe, expect, it } from 'vitest';
import { cleanup, render, screen } from '@testing-library/react';
import PillarBeamsToggle from '../components/rig/previs/PillarBeamsToggle';
import { crowdSightline, crowdSightlineWords } from '../components/rig/previs/crowdSightline';
import type { RoomShell, RoomShellBox, RoomShellPillar } from '../types';

const BOOTH: RoomShellBox = { kind: 'booth', center_x: 0, center_z: -4, width: 2.4, depth: 1, height: 1.1 } as RoomShellBox;
const STAGE: RoomShellBox = { kind: 'stage', center_x: 0, center_z: -3.5, width: 6, depth: 2.5, height: 0.6 } as RoomShellBox;

const column = (x: number, z: number, more: Partial<RoomShellPillar> = {}): RoomShellPillar => ({
  name: 'Pillar 1', shape: 'round', center_x: x, center_z: z, radius: 0.3, ...more,
} as RoomShellPillar);

const shell = (pillars: RoomShellPillar[], risers: RoomShellBox[] = [BOOTH]): RoomShell => ({
  source: 'scan', room: { width: 12, depth: 10, height: 5 }, risers, truss_lines: [], truss_rings: [], pillars,
} as RoomShell);

describe('crowdSightline', () => {
  it('says nothing for a room with no pillars, no stored room, or nothing to look at', () => {
    expect(crowdSightline(null)).toBeNull();
    expect(crowdSightline(shell([]))).toBeNull();
    // No booth and no stage to guess one on: nothing to look at.
    expect(crowdSightline(shell([column(0, 0)], []))).toBeNull();
  });

  it('a column in front of the booth hides it from part of the floor, a wider one from more', () => {
    const thin = crowdSightline(shell([column(0, -1)]));
    expect(thin).not.toBeNull();
    expect(thin!.looksAt).toBe('booth');
    expect(thin!.share).toBeGreaterThan(0);
    expect(thin!.share).toBeLessThan(0.5);
    const wide = crowdSightline(shell([column(0, -1, { radius: 0.8 })]));
    expect(wide!.share).toBeGreaterThan(thin!.share);
    // Nobody stands inside the wider one: fewer points of floor asked.
    expect(wide!.points).toBeLessThan(thin!.points);
  });

  it('is seen over a short pillar, and a column against the back corner hides nothing', () => {
    expect(crowdSightline(shell([column(0, -1, { height: 1 })]))!.share).toBe(0);
    expect(crowdSightline(shell([column(5.4, -4.6)]))!.share).toBe(0);
  });

  it('looks at the stage where the booth is only a guess on it', () => {
    const onStage = crowdSightline(shell([column(0, 0)], [STAGE]));
    expect(onStage!.looksAt).toBe('stage');
    expect(onStage!.share).toBeGreaterThan(0);
  });

  it('the words', () => {
    expect(crowdSightlineWords({ share: 0.123, looksAt: 'booth', points: 100 }))
      .toBe('12 percent of the crowd floor cannot see the booth past pillars');
    expect(crowdSightlineWords({ share: 0, looksAt: 'stage', points: 100 }))
      .toBe('0 percent of the crowd floor cannot see the stage past pillars');
    expect(crowdSightlineWords({ share: 0.002, looksAt: 'booth', points: 1000 }))
      .toBe('Under 1 percent of the crowd floor cannot see the booth past pillars');
    expect(crowdSightlineWords({ share: 0.998, looksAt: 'booth', points: 1000 }))
      .toBe('Over 99 percent of the crowd floor cannot see the booth past pillars');
  });
});

function Toggle({ sightline }: { sightline?: string | null }) {
  const blocked = useRef(new Set<number>());
  return <PillarBeamsToggle pillarCount={1} venueShown on onChange={() => {}} blocked={blocked} sightline={sightline} />;
}

describe('the room panel line', () => {
  afterEach(cleanup);

  it('shows the line beside the switch, and nothing without one', () => {
    render(<Toggle sightline="12 percent of the crowd floor cannot see the booth past pillars" />);
    expect(screen.getByTestId('pillar-crowd-sightline').textContent)
      .toBe('12 percent of the crowd floor cannot see the booth past pillars');
    cleanup();
    render(<Toggle />);
    expect(screen.queryByTestId('pillar-crowd-sightline')).toBeNull();
    // Still no manual control: the switch is the only one.
    expect(screen.getAllByRole('checkbox')).toHaveLength(1);
  });
});
