/**
 * The applied scan as it looks, in the 3D view (docs/ROOM_SCAN.md, slice 38).
 *
 * ONE mesh with one unlit material: per-vertex colour or the scan's image, as
 * the copy has them. It casts and takes no shadow, writes no depth (the beams
 * and the fixtures behind a wall still draw), and is never hit by a ray, so a
 * fixture drag goes through it. The opacity is read from a ref in the frame
 * loop: the slider never re-renders the scene.
 */
import { memo, useEffect, useMemo } from 'react';
import type { MutableRefObject } from 'react';
import * as THREE from 'three';
import { useFrame } from '@react-three/fiber';
import type { ScannedRoomModel } from './loadScannedRoom';

/** Takes no hits: a ray goes through the room to whatever is in it. */
const noRaycast = () => undefined;

export const ScannedRoomMesh = memo(function ScannedRoomMesh({ model, opacityRef }: {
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
      renderOrder={2}
    />
  );
});
