// Owner demo camera tour helper: the views it picks for a rig, and the eased,
// continuous path between them. Pure functions, no WebGL.
import { describe, expect, it } from 'vitest';
import {
  EASE_MS, HOLD_MS, boundsOf, easeInOutCubic, orbit, rigTourBounds, tourPose, tourViews,
} from '../components/demo/cameraTour';
import type { TourFixture, Vec3 } from '../components/demo/cameraTour';

const fixtures: TourFixture[] = [
  { position_x: -3, position_y: 4, position_z: -2, fixture: { fixture_type: 'par' } },
  { position_x: 3, position_y: 4, position_z: -2, fixture: { fixture_type: 'par' } },
  { position_x: -1, position_y: 4.5, position_z: -1, fixture: { fixture_type: 'moving_head' } },
  { position_x: 1, position_y: 4.5, position_z: -1, fixture: { fixture_type: 'moving_head' } },
];

function dist(a: Vec3, b: Vec3) {
  return Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);
}

describe('camera tour views', () => {
  it('boxes the rig and its movers, with a stand-in box for an empty rig', () => {
    const { rig, movers } = rigTourBounds(fixtures);
    expect(rig).toEqual({ min: [-3, 4, -2], max: [3, 4.5, -1] });
    expect(movers).toEqual({ min: [-1, 4.5, -1], max: [1, 4.5, -1] });
    expect(rigTourBounds(fixtures.slice(0, 2)).movers).toEqual(rigTourBounds(fixtures.slice(0, 2)).rig);
    const empty = boundsOf([]);
    expect(empty.max[0]).toBeGreaterThan(empty.min[0]);
  });

  it('names five views, every one above what it looks at', () => {
    const { rig, movers } = rigTourBounds(fixtures);
    const views = tourViews(rig, movers);
    expect(views.map((v) => v.name)).toEqual(['Front of house', 'Movers close', 'Side', 'DJ booth', 'Overhead']);
    for (const v of views) expect(v.position[1]).toBeGreaterThan(v.target[1]);
    const byName = Object.fromEntries(views.map((v) => [v.name, v]));
    expect(byName['Front of house'].position[2]).toBeGreaterThan(rig.max[2]);
    expect(byName['DJ booth'].position[2]).toBeLessThan(rig.min[2]);
    // Overhead is off the pole, so the controls never flip.
    const o = byName.Overhead;
    expect(Math.hypot(o.position[0] - o.target[0], o.position[2] - o.target[2])).toBeGreaterThan(0.5);
  });

  it('never whips the view round between neighbouring views', () => {
    const { rig, movers } = rigTourBounds(fixtures);
    const views = tourViews(rig, movers);
    const heading = (v: (typeof views)[number]) => {
      const dx = v.target[0] - v.position[0];
      const dz = v.target[2] - v.position[2];
      const len = Math.hypot(dx, dz) || 1;
      return [dx / len, dz / len];
    };
    views.forEach((view, i) => {
      const a = heading(view);
      const b = heading(views[(i + 1) % views.length]);
      // Facing directions on the floor plan less than ~120 degrees apart.
      expect(a[0] * b[0] + a[1] * b[1]).toBeGreaterThan(-0.5);
    });
  });
});

describe('camera tour easing', () => {
  const { rig, movers } = rigTourBounds(fixtures);
  const views = tourViews(rig, movers);

  it('eases smoothly from 0 to 1', () => {
    expect(easeInOutCubic(0)).toBe(0);
    expect(easeInOutCubic(0.5)).toBeCloseTo(0.5);
    expect(easeInOutCubic(1)).toBe(1);
    expect(easeInOutCubic(2)).toBe(1);
    expect(easeInOutCubic(0.1)).toBeLessThan(0.1);
  });

  it('orbits about the target, keeping height and distance', () => {
    const turned = orbit(views[0], 0.3);
    expect(turned.position[1]).toBe(views[0].position[1]);
    expect(dist(turned.position, turned.target)).toBeCloseTo(dist(views[0].position, views[0].target));
    expect(turned.position[0]).not.toBeCloseTo(views[0].position[0]);
  });

  it('steps to the next view every hold, wrapping round', () => {
    expect(tourPose(views, 0).index).toBe(0);
    expect(tourPose(views, HOLD_MS + 1).index).toBe(1);
    expect(tourPose(views, HOLD_MS * views.length + 1).index).toBe(0);
    expect(tourPose(views, 1, 3).index).toBe(3);
  });

  it('eases in from where the camera was and never jumps between views', () => {
    const from = { position: [20, 10, 20] as Vec3, target: [0, 0, 0] as Vec3 };
    expect(tourPose(views, 0, 0, from).position).toEqual(from.position);
    const settled = tourPose(views, EASE_MS, 0, from);
    expect(dist(settled.position, orbit(views[0], 0).position)).toBeLessThan(dist(settled.position, from.position));

    const step = 50;
    let prev = tourPose(views, 0, 0, from);
    let biggest = 0;
    for (let t = step; t < HOLD_MS * views.length; t += step) {
      const pose = tourPose(views, t, 0, from);
      if (t > EASE_MS) biggest = Math.max(biggest, dist(pose.position, prev.position));
      prev = pose;
    }
    // A 50 ms step moves the camera well under a metre anywhere on the path.
    expect(biggest).toBeLessThan(0.5);
  });
});
