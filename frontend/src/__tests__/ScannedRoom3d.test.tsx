// The Scanned room toggle in the 3D view (docs/ROOM_SCAN.md, slice 38): hidden
// without a display copy, off by default, fetched lazily on the first switch-on
// and only once, a new copy fetched when the stamp changes, and drawn as ONE
// mesh that casts no shadow and takes no ray hit, with the opacity from a ref.
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import * as THREE from 'three';
import { advance, createRoot, extend } from '@react-three/fiber';
import type { ReconcilerRoot } from '@react-three/fiber';

const loader = vi.hoisted(() => ({ load: vi.fn() }));
vi.mock('../components/rig/previs/loadScannedRoom', () => ({ loadScannedRoom: loader.load }));

import ScannedRoomToggle from '../components/rig/previs/ScannedRoomToggle';
import useScannedRoom, { SCANNED_ROOM_OPACITY, SCANNED_ROOM_POINT_SIZE } from '../components/rig/previs/useScannedRoom';
import type { ScannedRoomState } from '../components/rig/previs/useScannedRoom';
import { ScannedRoomMesh } from '../components/rig/previs/ScannedRoomMesh';
import type { RoomMeshInfo } from '../types';

extend(THREE as never);
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const INFO: RoomMeshInfo = { stamp: 'abc123def456', triangles: 12, colours: true, textured: false };

function model() {
  const geometry = new THREE.BoxGeometry(12, 5, 9);
  geometry.setAttribute('color', new THREE.Float32BufferAttribute(new Array(geometry.attributes.position.count * 3).fill(1), 3));
  return { geometry, texture: null, vertexColors: true };
}

let state: ScannedRoomState | null = null;

function Harness({ rigId, info }: { rigId: number | null; info: RoomMeshInfo | null }) {
  const room = useScannedRoom(rigId, info);
  state = room;
  return (
    <ScannedRoomToggle
      available={room.available}
      on={room.on}
      onChange={room.setOn}
      status={room.status}
      opacity={room.opacity}
      onOpacity={room.setOpacity}
      points={room.points}
      pointSize={room.pointSize}
      onPointSize={room.setPointSize}
    />
  );
}

async function settle() {
  for (let i = 0; i < 4; i += 1) {
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });
  }
}

const toggle = () => screen.queryByRole('checkbox') as HTMLInputElement | null;

beforeEach(() => {
  loader.load.mockReset();
  loader.load.mockImplementation(async () => model());
  state = null;
});
afterEach(() => cleanup());

describe('Scanned room toggle', () => {
  it('is not offered for a rig with no display copy', async () => {
    render(<Harness rigId={7} info={null} />);
    await settle();
    expect(screen.queryByText('Scanned room')).toBeNull();
    expect(toggle()).toBeNull();
    expect(loader.load).not.toHaveBeenCalled();
  });

  it('is not offered for the demo rig either', async () => {
    render(<Harness rigId={null} info={INFO} />);
    await settle();
    expect(screen.queryByText('Scanned room')).toBeNull();
  });

  it('is off by default and fetches nothing until switched on', async () => {
    render(<Harness rigId={7} info={INFO} />);
    await settle();
    expect(screen.getByText('Scanned room')).toBeTruthy();
    expect(toggle()!.checked).toBe(false);
    expect(screen.queryByLabelText('Scanned room opacity')).toBeNull();
    expect(loader.load).not.toHaveBeenCalled();
    expect(state!.model).toBeNull();
  });

  it('loads once on the first switch-on and keeps it through off and on', async () => {
    render(<Harness rigId={7} info={INFO} />);
    fireEvent.click(toggle()!);
    await settle();
    expect(loader.load).toHaveBeenCalledTimes(1);
    expect(loader.load).toHaveBeenCalledWith(7);
    expect(state!.status).toBe('ready');
    const first = state!.model;
    expect(first).not.toBeNull();
    expect(screen.getByLabelText('Scanned room opacity')).toBeTruthy();
    expect(state!.opacity).toBe(SCANNED_ROOM_OPACITY);

    fireEvent.click(toggle()!);
    await settle();
    expect(state!.model).toBeNull();
    fireEvent.click(toggle()!);
    await settle();
    expect(loader.load).toHaveBeenCalledTimes(1);
    expect(state!.model).toBe(first);
  });

  it('fetches a new copy when the stamp changes', async () => {
    const view = render(<Harness rigId={7} info={INFO} />);
    fireEvent.click(toggle()!);
    await settle();
    view.rerender(<Harness rigId={7} info={{ ...INFO, stamp: 'fedcba987654' }} />);
    await settle();
    expect(loader.load).toHaveBeenCalledTimes(2);
    expect(state!.model).not.toBeNull();
  });

  it('says so when the copy cannot be loaded', async () => {
    loader.load.mockRejectedValueOnce(new Error('404'));
    render(<Harness rigId={7} info={INFO} />);
    fireEvent.click(toggle()!);
    await settle();
    expect(state!.status).toBe('error');
    expect(screen.getByText('The scanned room could not be loaded')).toBeTruthy();
  });

  it('writes the slider to the ref the mesh reads', async () => {
    render(<Harness rigId={7} info={INFO} />);
    fireEvent.click(toggle()!);
    await settle();
    act(() => state!.setOpacity(0.3));
    expect(state!.opacityRef.current).toBe(0.3);
  });
});

describe('Scanned room mesh', () => {
  let root: ReconcilerRoot<HTMLCanvasElement> | null = null;
  afterEach(() => { act(() => root?.unmount()); root = null; });

  it('is one unlit mesh with no shadows, never hit, at the ref opacity', async () => {
    const canvas = document.createElement('canvas');
    let scene: THREE.Scene | null = null;
    const gl = {
      render() {}, setPixelRatio() {}, setSize() {}, getPixelRatio: () => 1, dispose() {}, forceContextLoss() {},
      shadowMap: {}, info: { render: {} }, domElement: canvas,
      xr: { addEventListener() {}, removeEventListener() {}, setAnimationLoop() {}, enabled: false, isPresenting: false },
    } as unknown as THREE.WebGLRenderer;
    const opacityRef = { current: 0.6 };
    root = createRoot(canvas);
    await act(async () => {
      root!.configure({ gl, frameloop: 'never', size: { width: 100, height: 100, top: 0, left: 0 }, onCreated: (s) => { scene = s.scene; } });
      root!.render(<ScannedRoomMesh model={model()} opacityRef={opacityRef} />);
    });
    const meshes: THREE.Mesh[] = [];
    scene!.traverse((o) => { if ((o as THREE.Mesh).isMesh) meshes.push(o as THREE.Mesh); });
    expect(meshes).toHaveLength(1);
    const [mesh] = meshes;
    expect(mesh.name).toBe('scanned-room');
    expect(mesh.castShadow).toBe(false);
    expect(mesh.receiveShadow).toBe(false);
    // Drawn before the beams (order 0), so they blend over it and stay readable.
    expect(mesh.renderOrder).toBeLessThan(0);
    const material = mesh.material as THREE.MeshBasicMaterial;
    expect(material).toBeInstanceOf(THREE.MeshBasicMaterial);
    expect(material.transparent).toBe(true);
    expect(material.depthWrite).toBe(false);
    expect(material.vertexColors).toBe(true);
    expect(material.opacity).toBe(0.6);
    const hits: THREE.Intersection[] = [];
    mesh.raycast(new THREE.Raycaster(new THREE.Vector3(0, 2, 20), new THREE.Vector3(0, 0, -1)), hits);
    expect(hits).toHaveLength(0);
    // A mesh copy has no Points.
    let points = 0;
    scene!.traverse((o) => { if ((o as THREE.Points).isPoints) points += 1; });
    expect(points).toBe(0);
  });
});

// Slice 39: a point cloud's copy, drawn as ONE THREE.Points behind the same toggle.
const POINTS_INFO: RoomMeshInfo = { stamp: 'p0int5c10ud1', kind: 'points', triangles: 0, points: 3, colours: true, textured: false };

function pointsModel() {
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute('position', new THREE.Float32BufferAttribute([0, 0, 0, 1, 1, 1, -1, 2, -1], 3));
  geometry.setAttribute('color', new THREE.Float32BufferAttribute([1, 0, 0, 0, 1, 0, 0, 0, 1], 3));
  return { geometry, texture: null, vertexColors: true, points: true };
}

describe('Scanned room toggle, point cloud', () => {
  beforeEach(() => { loader.load.mockImplementation(async () => pointsModel()); });

  it('is not offered without data', async () => {
    render(<Harness rigId={7} info={null} />);
    await settle();
    expect(screen.queryByText('Scanned room')).toBeNull();
    expect(screen.queryByLabelText('Scanned room point size')).toBeNull();
    expect(loader.load).not.toHaveBeenCalled();
  });

  it('is off by default, loads once, and offers a point size slider at about 2 cm', async () => {
    render(<Harness rigId={7} info={POINTS_INFO} />);
    await settle();
    expect(toggle()!.checked).toBe(false);
    expect(loader.load).not.toHaveBeenCalled();
    expect(screen.queryByLabelText('Scanned room point size')).toBeNull();

    fireEvent.click(toggle()!);
    await settle();
    expect(loader.load).toHaveBeenCalledTimes(1);
    expect(state!.points).toBe(true);
    expect(state!.model?.points).toBe(true);
    expect(screen.getByLabelText('Scanned room opacity')).toBeTruthy();
    expect(screen.getByLabelText('Scanned room point size')).toBeTruthy();
    expect(SCANNED_ROOM_POINT_SIZE).toBeCloseTo(0.02);
    expect(state!.pointSize).toBe(SCANNED_ROOM_POINT_SIZE);

    act(() => state!.setPointSize(0.05));
    expect(state!.pointSizeRef.current).toBe(0.05);
    fireEvent.click(toggle()!);
    fireEvent.click(toggle()!);
    await settle();
    expect(loader.load).toHaveBeenCalledTimes(1);
  });

  it('offers no point size slider for a mesh copy', async () => {
    loader.load.mockImplementation(async () => model());
    render(<Harness rigId={7} info={INFO} />);
    fireEvent.click(toggle()!);
    await settle();
    expect(state!.points).toBe(false);
    expect(screen.getByLabelText('Scanned room opacity')).toBeTruthy();
    expect(screen.queryByLabelText('Scanned room point size')).toBeNull();
  });
});

describe('Scanned room points', () => {
  let root: ReconcilerRoot<HTMLCanvasElement> | null = null;
  afterEach(() => { act(() => root?.unmount()); root = null; });

  it('is one Points with vertex colours, no shadows, never hit, size and opacity from refs', async () => {
    const canvas = document.createElement('canvas');
    let scene: THREE.Scene | null = null;
    const gl = {
      render() {}, setPixelRatio() {}, setSize() {}, getPixelRatio: () => 1, dispose() {}, forceContextLoss() {},
      shadowMap: {}, info: { render: {} }, domElement: canvas,
      xr: { addEventListener() {}, removeEventListener() {}, setAnimationLoop() {}, enabled: false, isPresenting: false },
    } as unknown as THREE.WebGLRenderer;
    const opacityRef = { current: 0.6 };
    const pointSizeRef = { current: 0.02 };
    root = createRoot(canvas);
    await act(async () => {
      root!.configure({ gl, frameloop: 'never', size: { width: 100, height: 100, top: 0, left: 0 }, onCreated: (s) => { scene = s.scene; } });
      root!.render(<ScannedRoomMesh model={pointsModel()} opacityRef={opacityRef} pointSizeRef={pointSizeRef} />);
    });
    const found: THREE.Points[] = [];
    let meshes = 0;
    scene!.traverse((o) => {
      if ((o as THREE.Points).isPoints) found.push(o as THREE.Points);
      if ((o as THREE.Mesh).isMesh) meshes += 1;
    });
    expect(found).toHaveLength(1);
    expect(meshes).toBe(0);
    const [points] = found;
    expect(points.name).toBe('scanned-room');
    expect(points.castShadow).toBe(false);
    expect(points.receiveShadow).toBe(false);
    expect(points.renderOrder).toBeLessThan(0);
    const material = points.material as THREE.PointsMaterial;
    expect(material).toBeInstanceOf(THREE.PointsMaterial);
    expect(material.vertexColors).toBe(true);
    expect(material.sizeAttenuation).toBe(true);
    expect(material.depthWrite).toBe(false);
    expect(material.transparent).toBe(true);
    expect(material.size).toBe(0.02);
    expect(material.opacity).toBe(0.6);
    const hits: THREE.Intersection[] = [];
    const ray = new THREE.Raycaster(new THREE.Vector3(0, 0, 20), new THREE.Vector3(0, 0, -1));
    ray.params.Points = { threshold: 5 };
    points.raycast(ray, hits);
    expect(hits).toHaveLength(0);

    // The sliders write refs; the next frame reads them, with no React render.
    pointSizeRef.current = 0.06;
    opacityRef.current = 0.3;
    act(() => { advance(performance.now()); });
    expect(material.size).toBe(0.06);
    expect(material.opacity).toBe(0.3);
  });

  it('draws each point as a round dot: one alpha map, an alpha test that follows the opacity, disposed on unmount', async () => {
    const canvas = document.createElement('canvas');
    let scene: THREE.Scene | null = null;
    const gl = {
      render() {}, setPixelRatio() {}, setSize() {}, getPixelRatio: () => 1, dispose() {}, forceContextLoss() {},
      shadowMap: {}, info: { render: {} }, domElement: canvas,
      xr: { addEventListener() {}, removeEventListener() {}, setAnimationLoop() {}, enabled: false, isPresenting: false },
    } as unknown as THREE.WebGLRenderer;
    const opacityRef = { current: 1 };
    root = createRoot(canvas);
    await act(async () => {
      root!.configure({ gl, frameloop: 'never', size: { width: 100, height: 100, top: 0, left: 0 }, onCreated: (s) => { scene = s.scene; } });
      root!.render(<ScannedRoomMesh model={pointsModel()} opacityRef={opacityRef} />);
    });
    let points: THREE.Points | null = null;
    scene!.traverse((o) => { if ((o as THREE.Points).isPoints) points = o as THREE.Points; });
    const material = points!.material as THREE.PointsMaterial;
    const map = material.map as THREE.DataTexture;
    expect(map).toBeInstanceOf(THREE.DataTexture);
    expect(material.alphaTest).toBeCloseTo(0.5);
    expect(material.sizeAttenuation).toBe(true);
    expect(material.vertexColors).toBe(true);

    // Round: opaque white in the middle, clear at a corner and at the rim.
    const { data, width, height } = map.image as unknown as { data: Uint8Array; width: number; height: number };
    const alpha = (x: number, y: number) => data[(y * width + x) * 4 + 3];
    expect(alpha(width / 2, height / 2)).toBe(255);
    expect(data[((height / 2) * width + width / 2) * 4]).toBe(255);
    expect(alpha(0, 0)).toBe(0);
    expect(alpha(width - 1, height - 1)).toBe(0);
    expect(alpha(0, height / 2)).toBeLessThan(128);

    // three tests opacity x map alpha: the cut follows the slider, so dots stay at 0.3.
    opacityRef.current = 0.3;
    act(() => { advance(performance.now()); });
    expect(material.alphaTest).toBeCloseTo(0.15);
    opacityRef.current = 0;
    act(() => { advance(performance.now()); });
    expect(material.alphaTest).toBeGreaterThan(0);

    // The same map for the life of the mount, let go of when it unmounts.
    const disposed = vi.fn();
    map.addEventListener('dispose', disposed);
    act(() => root?.unmount());
    root = null;
    expect(disposed).toHaveBeenCalledTimes(1);
  });
});
