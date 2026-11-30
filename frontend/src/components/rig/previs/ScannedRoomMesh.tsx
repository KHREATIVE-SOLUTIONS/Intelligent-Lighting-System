/**
 * The applied scan as it looks, in the 3D view (docs/ROOM_SCAN.md, slice 38).
 *
 * ONE mesh with one unlit material: per-vertex colour or the scan's image, as
 * the copy has them. It casts and takes no shadow, writes no depth (the beams
 * and the fixtures behind a wall still draw), and is never hit by a ray, so a
 * fixture drag goes through it. The opacity is read from a ref in the frame
 * loop: the slider never re-renders the scene.
 *
 * A point cloud's copy (slice 39) is ONE THREE.Points under the same rules, with
 * its point size read from a ref too.
 */
import { memo, useEffect, useMemo } from 'react';
import type { MutableRefObject } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import type { ScannedRoomModel } from './loadScannedRoom';

/** Takes no hits: a ray goes through the room to whatever is in it. */
const noRaycast = () => undefined;

/** Drawn first of the transparent objects, so a wall at 0.6 never dims a beam in front of it. */
export const SCANNED_ROOM_RENDER_ORDER = -1;

/** Point size where no ref is given (metres; three's PointsMaterial.size with sizeAttenuation). */
const DEFAULT_POINT_SIZE = 0.02;

/**
 * A point cloud's copy (slice 39): ONE THREE.Points, the same rules as the mesh. No
 * shadows, no depth written, never hit by a ray, drawn before the beams. Opacity and
 * point size are read from refs in the frame loop.
 */
export const ScannedRoomPoints = memo(function ScannedRoomPoints({ model, opacityRef, pointSizeRef }: {
  model: ScannedRoomModel;
  opacityRef: MutableRefObject<number>;
  pointSizeRef?: MutableRefObject<number>;
}) {
  const material = useMemo(() => new THREE.PointsMaterial({
    vertexColors: model.vertexColors,
    color: model.vertexColors ? 0xffffff : 0xb8b8b8,
    size: pointSizeRef?.current ?? DEFAULT_POINT_SIZE,
    sizeAttenuation: true,
    transparent: true,
    opacity: opacityRef.current,
    depthWrite: false,
    toneMapped: false,
  }), [model, opacityRef, pointSizeRef]);
  useEffect(() => () => material.dispose(), [material]);

  useFrame(() => {
    const opacity = opacityRef.current;
    if (material.opacity !== opacity) material.opacity = opacity;
    const size = pointSizeRef?.current ?? DEFAULT_POINT_SIZE;
    if (material.size !== size) material.size = size;
  });

  return (
    <points
      name="scanned-room"
      geometry={model.geometry}
      material={material}
      castShadow={false}
      receiveShadow={false}
      raycast={noRaycast}
      renderOrder={SCANNED_ROOM_RENDER_ORDER}
    />
  );
});

export const ScannedRoomMesh = memo(function ScannedRoomMesh({ model, opacityRef, pointSizeRef }: {
  model: ScannedRoomModel;
  opacityRef: MutableRefObject<number>;
  /** Read only for a point cloud's copy (slice 39). */
  pointSizeRef?: MutableRefObject<number>;
}) {
  // What the loader actually got decides: a points GLB is drawn as points.
  if (model.points) return <ScannedRoomPoints model={model} opacityRef={opacityRef} pointSizeRef={pointSizeRef} />;
  return <ScannedRoomTriangles model={model} opacityRef={opacityRef} />;
});

const ScannedRoomTriangles = memo(function ScannedRoomTriangles({ model, opacityRef }: {
  model: ScannedRoomModel;
  opacityRef: MutableRefObject<number>;
}) {
  const material = useMemo(() => {
    if (model.texture) model.texture.colorSpace = THREE.SRGBColorSpace;
    return new THREE.MeshBasicMaterial({
      map: model.texture,
      vertexColors: model.vertexColors && !model.texture,
      color: model.vertexColors || model.texture ? 0xffffff : 0xb8b8b8,
      transparent: true,
      opacity: opacityRef.current,
      depthWrite: false,
      side: THREE.DoubleSide,
      toneMapped: false,
    });
  }, [model, opacityRef]);
  useEffect(() => () => material.dispose(), [material]);

  useFrame(() => {
    const next = opacityRef.current;
    if (material.opacity !== next) material.opacity = next;
  });

  return (
    <mesh
      name="scanned-room"
      geometry={model.geometry}
      material={material}
      castShadow={false}
      receiveShadow={false}
      raycast={noRaycast}
      // Before every other see-through thing: the beams (order 0) blend over the room, not under it.
      renderOrder={SCANNED_ROOM_RENDER_ORDER}
    />
  );
});
