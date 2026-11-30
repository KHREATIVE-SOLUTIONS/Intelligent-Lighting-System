/**
 * The scanned room's display copy, fetched and read into one geometry and at
 * most one texture (docs/ROOM_SCAN.md, slice 38). Its own module, so the 3D
 * view's tests stand in for it without a GLTFLoader or a network.
 */
import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { roomMeshApi } from '../../../services/roomMeshApi';

export interface ScannedRoomModel {
  geometry: THREE.BufferGeometry;
  /** The base-colour image, where the scan had one. */
  texture: THREE.Texture | null;
  /** Whether the geometry carries per-vertex colours. */
  vertexColors: boolean;
}

/** Fetches the rig's GLB and takes its one mesh apart. The caller owns (and disposes) what comes back. */
export async function loadScannedRoom(rigId: number): Promise<ScannedRoomModel> {
  const bytes = await roomMeshApi.glb(rigId);
  const gltf = await new GLTFLoader().parseAsync(bytes, '');
  let found: THREE.Mesh | null = null;
  gltf.scene.traverse((object) => {
    if (!found && (object as THREE.Mesh).isMesh) found = object as THREE.Mesh;
  });
  if (!found) throw new Error('The scanned room has no mesh in it.');
  const mesh = found as THREE.Mesh;
  // The node may carry a transform; the copy is written in the room's frame, but be safe.
  mesh.updateWorldMatrix(true, false);
  const geometry = (mesh.geometry as THREE.BufferGeometry).clone();
  geometry.applyMatrix4(mesh.matrixWorld);
  const material = (Array.isArray(mesh.material) ? mesh.material[0] : mesh.material) as THREE.MeshBasicMaterial;
  const texture = material?.map ?? null;
  // Everything else GLTFLoader made is let go: only the geometry and the image are kept.
  (mesh.geometry as THREE.BufferGeometry).dispose();
  material?.dispose();
  return { geometry, texture, vertexColors: Boolean(geometry.getAttribute('color')) };
}
