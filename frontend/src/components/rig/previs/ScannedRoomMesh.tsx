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
 * its point size read from a ref too, each point drawn as a round dot (slice 44).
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

/** Side of the round dot's alpha texture, in texels. */
const DOT_TEXTURE_SIZE = 32;

/**
 * A soft round dot (slice 44): white, alpha 1 in the middle falling to 0 at the
 * rim. A DataTexture, so it is made the same in jsdom as in a browser (no 2D
 * canvas needed).
 */
export function makeRoundDotTexture(size = DOT_TEXTURE_SIZE): THREE.DataTexture {
  const data = new Uint8Array(size * size * 4);
  const r = size / 2;
  for (let y = 0; y < size; y += 1) {
    for (let x = 0; x < size; x += 1) {
      const d = Math.hypot(x + 0.5 - r, y + 0.5 - r) / r; // 0 middle, 1 rim
      // Solid to 0.6 of the radius, then a smooth fall to the rim.
      const t = Math.min(1, Math.max(0, (d - 0.6) / 0.4));
      const a = 1 - t * t * (3 - 2 * t);
      const i = (y * size + x) * 4;
      data[i] = 255; data[i + 1] = 255; data[i + 2] = 255;
      data[i + 3] = Math.round(a * 255);
    }
  }
  const texture = new THREE.DataTexture(data, size, size, THREE.RGBAFormat);
  texture.magFilter = THREE.LinearFilter;
  texture.minFilter = THREE.LinearFilter;
  texture.generateMipmaps = false;
  texture.needsUpdate = true;
  return texture;
}

/** Of the dot's alpha, what is cut away: below half, at full opacity. */
const DOT_ALPHA_TEST = 0.5;
/**
 * three compares alphaTest with opacity x map alpha, so the cut follows the
 * opacity (else every dot vanishes under 0.5). Never 0: going to 0 and back
 * would recompile the shader.
 */
const dotAlphaTest = (opacity: number) => Math.max(0.01, DOT_ALPHA_TEST * opacity);

/**
 * A point cloud's copy (slice 39): ONE THREE.Points, the same rules as the mesh. No
 * shadows, no depth written, never hit by a ray, drawn before the beams. Opacity and
 * point size are read from refs in the frame loop. Each point is a round dot
 * (slice 44): one small alpha map, made once per mount, with an alpha test.
 */
export const ScannedRoomPoints = memo(function ScannedRoomPoints({ model, opacityRef, pointSizeRef }: {
  model: ScannedRoomModel;
  opacityRef: MutableRefObject<number>;
  pointSizeRef?: MutableRefObject<number>;
}) {
  const dot = useMemo(() => makeRoundDotTexture(), []);
  useEffect(() => () => dot.dispose(), [dot]);
  const material = useMemo(() => new THREE.PointsMaterial({
    vertexColors: model.vertexColors,
    color: model.vertexColors ? 0xffffff : 0xb8b8b8,
    size: pointSizeRef?.current ?? DEFAULT_POINT_SIZE,
    sizeAttenuation: true,
    map: dot,
    alphaTest: dotAlphaTest(opacityRef.current),
    transparent: true,
    opacity: opacityRef.current,
    depthWrite: false,
    toneMapped: false,
  }), [model, opacityRef, pointSizeRef, dot]);
  useEffect(() => () => material.dispose(), [material]);

  useFrame(() => {
    const opacity = opacityRef.current;
    if (material.opacity !== opacity) {
      material.opacity = opacity;
      material.alphaTest = dotAlphaTest(opacity);
    }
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
