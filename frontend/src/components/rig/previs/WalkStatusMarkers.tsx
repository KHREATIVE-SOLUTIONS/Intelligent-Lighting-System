/**
 * The walk status overlay: a see-through shell around each fixture's housing,
 * coloured by its latest function walk (walkTint.ts).
 *
 * One instanced mesh for the whole rig, its colour an instance attribute: one
 * draw call and one unlit material however many fixtures there are, and
 * mounted only while the overlay is on. The fixtures' own materials, lenses
 * and beams are not touched, so what the beams show is still only what the
 * console sends, and nothing here sends anything.
 */
import { memo, useLayoutEffect, useRef } from 'react';
import * as THREE from 'three';
import type { PickPoint } from './fixturePick';
import { walkTintRgb } from './walkTint';
import type { FixtureWalkStatus } from './walkTint';

const shellGeometry = new THREE.SphereGeometry(0.4, 16, 12);
const shellMaterial = new THREE.MeshBasicMaterial({
  color: '#ffffff',
  transparent: true,
  opacity: 0.42,
  depthWrite: false,
  toneMapped: false,
});

export const WalkStatusMarkers = memo(function WalkStatusMarkers({
  points,
  statuses,
}: {
  /** Where each fixture's housing is drawn. */
  points: PickPoint[];
  /** By fixture id; a fixture not in it is not walked. */
  statuses: Map<number, FixtureWalkStatus>;
}) {
  const ref = useRef<THREE.InstancedMesh>(null);

  // Written once per change of rig or of walk results, never per frame.
  useLayoutEffect(() => {
    const mesh = ref.current;
    if (!mesh) return;
    const matrix = new THREE.Matrix4();
    const color = new THREE.Color();
    points.forEach((point, index) => {
      matrix.makeTranslation(point.x, point.y, point.z);
      mesh.setMatrixAt(index, matrix);
      const [r, g, b] = walkTintRgb(statuses.get(point.id) ?? 'not_walked');
      color.setRGB(r, g, b, THREE.SRGBColorSpace);
      mesh.setColorAt(index, color);
    });
    mesh.count = points.length;
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
    mesh.computeBoundingSphere();
  }, [points, statuses]);

  if (points.length === 0) return null;
  return (
    // Keyed on the count: an instanced mesh cannot grow its buffers in place.
    <instancedMesh
      key={points.length}
      ref={ref}
      args={[shellGeometry, shellMaterial, points.length]}
      renderOrder={4}
      dispose={null}
    />
  );
});
