import { memo, useState, useEffect, useLayoutEffect, useRef, useMemo, useCallback } from 'react';
import type { MutableRefObject } from 'react';
import { useParams, useNavigate } from 'react-router-dom';
import {
  Alert, Box, IconButton, Typography, Card, CardContent, ButtonGroup, Button, MenuItem, TextField, Tooltip,
} from '@mui/material';
import {
  ArrowBack as BackIcon,
} from '@mui/icons-material';
import { Canvas, useFrame } from '@react-three/fiber';
import { OrbitControls, Grid, PerspectiveCamera, Html } from '@react-three/drei';
import * as THREE from 'three';
import { demoApi, effectsApi, rigsApi } from '../../services/api';
import type { DemoPresetSummary } from '../../services/api';
import type { Rig, RigFixture, RoomShellBox } from '../../types';
import { useDMXStore } from '../../stores/dmxStore';
import { useHealthStore } from '../../stores/healthStore';
import { audioWebSocket } from '../../services/websocket';
import {
  createDemoRigFollower,
  fetchEngineRig,
  livePatchedRigId,
  onEngineOnAnotherRig,
  onLinkRestored,
  onPatchedRigActivated,
  settleRig,
} from '../../utils/demoRigSync';
import type { EngineRigApis } from '../../utils/demoRigSync';
import AudioDeviceChooser from '../common/AudioDeviceChooser';
import { ConsoleExportButton } from './ConsoleExportSection';
import { createBeatClock, ingestAnalysis } from './previs/beatClock';
import type { BeatClock } from './previs/beatClock';
import { beamMouth, beamTube, createBeamMaterial, shapeBeam } from './previs/beamShape';
import { buildBeamProfile, buildChannelMap, createBeamState, isPositionUnconfirmed, readBeamState } from './previs/beamState';
import { beamDirection, beamLanding, hangBeam } from './previs/beamThrow';
import type { BeamRoom, BeamSurface, BeamVector } from './previs/beamThrow';
import { createPillarHit } from './previs/pillarOcclusion';
import type { PillarHit } from './previs/pillarOcclusion';
import { scanPillars } from './previs/pillars';
import { dropClearOfPillars, dropPillarWords } from './pillarPlace2d';
import PillarBeamsToggle from './previs/PillarBeamsToggle';
import { ClubRoom } from './previs/ClubRoom';
import { BeatClockTicker, Crowd, PlacedCrowd } from './previs/Crowd';
import { DJBooth } from './previs/DJBooth';
import { FixtureHead, FixtureSupport, FixtureYoke } from './previs/FixtureBody';
import { FIXTURE_SPECS, resolveModelKind } from './previs/fixtureSpecs';
import { GuessMarkers } from './previs/GuessMarkers';
import type { GuessPoint } from './previs/GuessMarkers';
import { createOutputFeed, ingestOutput, summariseFeed } from './previs/outputFeed';
import type { FeedSummary, OutputFeed } from './previs/outputFeed';
import { roomOutline, scanHangers, scanRisers, scannedRoom, usableDisc, usableDome } from './previs/roomShell';
import type { OutlinePoint } from './previs/roomShell';
import { boxHeading } from './previs/raisedArea';
import { boxFloor, placeScanBooth, placeScanCrowd } from './previs/scanFloor';
import { boothCameraPreset, boothFloorStand } from './previs/boothCamera';
import { presetClearOfPillars } from './previs/cameraSightline';
import { crowdSightline, crowdSightlineWords } from './previs/crowdSightline';
import { isDjBooth } from './previs/boothPick';
import type { FloorCamera } from './previs/scanFloor';
import { RoomShellView } from './previs/RoomShellView';
import { beamRoom, buildVenue, cameraPreset, roomSpan } from './previs/layout';
import {
  POOL_LIGHT_DECAY,
  POOL_LIGHT_PENUMBRA,
  poolConeDeg,
  poolLightIntensity,
  poolLightRange,
  poolRadius,
} from './previs/poolLight';
import type { CameraMode, FixtureMount } from './previs/layout';
import { RigTruss } from './previs/Truss';
import { FixtureDragLayer } from './previs/FixtureDragLayer';
import type { DragHandle } from './previs/FixtureDragLayer';
import {
  nudgePosition, positionLimits, positionText, snapLines, withFixturePosition, withSavedFixture,
} from './previs/fixtureDrag';
import type { Point3 } from './previs/fixtureDrag';
import RoomScanUndoButton from './RoomScanUndoButton';
import { undoCount, undoResultText, undoSlideCount } from '../../utils/roomScan';
import { StagePlotFloor } from './previs/StagePlotFloor';
import type { StagePlotFloorProps } from './previs/StagePlotFloor';
import StagePlot3dToggle from './previs/StagePlot3dToggle';
import ScannedRoomToggle from './previs/ScannedRoomToggle';
import useScannedRoom from './previs/useScannedRoom';
import { ScannedRoomMesh } from './previs/ScannedRoomMesh';
import type { ScannedRoomModel } from './previs/loadScannedRoom';
import useStagePlot3d from './previs/useStagePlot3d';
import { FocusTargetMarkers } from './previs/FocusTargetMarkers';
import FocusTargets3dToggle from './previs/FocusTargets3dToggle';
import useFocusTargets3d from './previs/useFocusTargets3d';
import type { FocusMarker } from '../../utils/focusPresets';

type BeamDebugSnapshot = {
  fixtureId: number;
  fixtureLabel: string;
  targetPanDeg: number;
  targetTiltDeg: number;
  currentPanDeg: number;
  currentTiltDeg: number;
  panVelocityDegPerSec: number;
  tiltVelocityDegPerSec: number;
  signalConfidence: number;
  hold: boolean;
  strobeLogical: number;
  strobeChannelValue: number;
  strobeChannelIndex?: number;
  strobeSource: 'strobe' | 'shutter' | 'none';
  shutter: 'open' | 'closed' | 'strobe';
  zoomLogical: number;
  zoomChannelValue: number;
  zoomChannelIndex?: number;
  zoomSource: 'zoom' | 'beam_angle' | 'fallback';
  finalIntensity: number;
  finalSpotAngleDeg: number;
  capabilityWarnings: string[];
  motionSource: string;
};

type QualityMode = 'performance' | 'balanced' | 'ultra';

// A fixture not in the venue layout (a position that is not a number) still
// has to draw: treat it as hung, with no pipe.
const DEFAULT_MOUNT: FixtureMount = { type: 'truss', drop: 0 };

// ============================================================================
// CONSTANTS
// ============================================================================

// 9-zone stage grid positions (normalized -0.33 to 0.33 for both axes)
const ZONE_POSITIONS: Record<string, { x: number; z: number }> = {
  USL: { x: -0.33, z: -0.33 },
  USC: { x: 0, z: -0.33 },
  USR: { x: 0.33, z: -0.33 },
  MSL: { x: -0.33, z: 0 },
  MSC: { x: 0, z: 0 },
  MSR: { x: 0.33, z: 0 },
  DSL: { x: -0.33, z: 0.33 },
  DSC: { x: 0, z: 0.33 },
  DSR: { x: 0.33, z: 0.33 },
};

type MotionInertiaProfile = {
  panMaxVelDegPerSec: number;
  tiltMaxVelDegPerSec: number;
  panMaxAccelDegPerSec2: number;
  tiltMaxAccelDegPerSec2: number;
  damping: number;
};

// Fixture types that pan and tilt whether or not the profile lists the channels.
const MOVING_HEAD_TYPES = new Set(['moving_head', 'mover', 'spot', 'beam', 'wash', 'profile', 'hybrid']);

const FIXTURE_MOTION_PROFILES: Record<string, MotionInertiaProfile> = {
  moving_head: { panMaxVelDegPerSec: 220, tiltMaxVelDegPerSec: 180, panMaxAccelDegPerSec2: 540, tiltMaxAccelDegPerSec2: 420, damping: 0.88 },
  mover: { panMaxVelDegPerSec: 220, tiltMaxVelDegPerSec: 180, panMaxAccelDegPerSec2: 540, tiltMaxAccelDegPerSec2: 420, damping: 0.88 },
  beam: { panMaxVelDegPerSec: 260, tiltMaxVelDegPerSec: 220, panMaxAccelDegPerSec2: 720, tiltMaxAccelDegPerSec2: 560, damping: 0.86 },
  spot: { panMaxVelDegPerSec: 180, tiltMaxVelDegPerSec: 150, panMaxAccelDegPerSec2: 420, tiltMaxAccelDegPerSec2: 340, damping: 0.90 },
  wash: { panMaxVelDegPerSec: 170, tiltMaxVelDegPerSec: 150, panMaxAccelDegPerSec2: 360, tiltMaxAccelDegPerSec2: 300, damping: 0.91 },
  profile: { panMaxVelDegPerSec: 175, tiltMaxVelDegPerSec: 150, panMaxAccelDegPerSec2: 380, tiltMaxAccelDegPerSec2: 320, damping: 0.90 },
  hybrid: { panMaxVelDegPerSec: 220, tiltMaxVelDegPerSec: 180, panMaxAccelDegPerSec2: 520, tiltMaxAccelDegPerSec2: 420, damping: 0.88 },
  default: { panMaxVelDegPerSec: 130, tiltMaxVelDegPerSec: 110, panMaxAccelDegPerSec2: 260, tiltMaxAccelDegPerSec2: 220, damping: 0.92 },
};

// ============================================================================
// UTILITY FUNCTIONS
// ============================================================================

// What kind of fixture this is. Worked out in one place because three things
// have to agree on it: the control loop, the model that is drawn, and the venue
// layout that decides how the fixture is mounted.
function describeFixture(fixture: RigFixture, channelMap: Record<string, number> = buildChannelMap(fixture)) {
  const fixtureType: string = fixture.fixture?.fixture_type || 'other';
  const hasPanTiltChannels = channelMap.pan !== undefined && channelMap.tilt !== undefined;
  const isMovingHead = hasPanTiltChannels || MOVING_HEAD_TYPES.has(fixtureType);
  return {
    fixtureType,
    hasPanTiltChannels,
    isMovingHead,
    modelKind: resolveModelKind(fixtureType, isMovingHead),
  };
}

// Where the spot light's target sits in the head group: straight down the beam
// from the head, further out than any lens. One array for every fixture, so
// the prop is the same object on every render.
const SPOT_TARGET_POSITION: [number, number, number] = [0, -10, 0];

// The two ways a fixture can face. Everything that points (housing, beam, spot
// light) is built pointing down its own -Y; half a turn about X points it up.
const FACING_DOWN: [number, number, number] = [0, 0, 0];
const FACING_UP: [number, number, number] = [Math.PI, 0, 0];

/** Below this a beam is not drawn at all. */
const BEAM_VISIBLE_FROM = 0.015;

// ============================================================================
// FIXTURE 3D COMPONENT
// ============================================================================

// Memoised, and given nothing that changes from frame to frame: everything
// that moves is written straight to three.js objects in the frame loop. With
// a hundred and thirty fixtures, one React render of each per frame was most
// of a frame's time.
const Fixture3D = memo(function Fixture3D({
  fixture,
  feed,
  fixtureIndex,
  spotCap,
  beamSegments,
  mount,
  room,
  longestThrow,
  showLabel,
  debugBuffer,
  debug,
  pillarBlocked,
}: {
  /** Ids of fixtures whose drawn beam a pillar stops (slice 46), for the readout. Written only when one changes. */
  pillarBlocked: MutableRefObject<Set<number>>;
  fixture: RigFixture;
  /** The frames the engine outputs, read in the frame loop. Never written. */
  feed: MutableRefObject<OutputFeed>;
  fixtureIndex: number;
  spotCap: number;
  beamSegments: number;
  mount: FixtureMount;
  /** What a beam can land on: the floor, the ceiling and, when drawn, the walls. */
  room: BeamRoom;
  /** The furthest any beam can travel in this room. */
  longestThrow: number;
  showLabel: boolean;
  /** Rows for the beam debug table, written only while it is open. */
  debugBuffer: MutableRefObject<Record<number, BeamDebugSnapshot>>;
  debug: boolean;
}) {
  const groupRef = useRef<THREE.Group>(null);
  const headRef = useRef<THREE.Group>(null);
  const yokeRef = useRef<THREE.Group>(null);
  const lensRef = useRef<THREE.Mesh>(null);
  const spotRef = useRef<THREE.SpotLight>(null);
  const beamRef = useRef<THREE.Mesh>(null);

  // What the spot light aims at. A light points at its target's place in the
  // world, and three.js only works that out for an object that is in the
  // scene. The light's own target never was, so it stayed at the world's
  // origin and every fixture lit one pool at stage centre, up to 88 degrees
  // off its own beam. This one is mounted in the head group, down the beam
  // from the head, so it takes pan, tilt and the body's yaw exactly as the
  // beam cone does. Held in state, not wired up in an effect: the light is
  // remounted when the quality changes and must get the same target again.
  const [spotTarget] = useState(() => new THREE.Object3D());

  // What this fixture does with the values it is sent: its channels, travel,
  // invert and beam angle, worked out once. The frame loop reads a frame
  // through it into `beam`, and draws that.
  const profile = useMemo(() => buildBeamProfile(fixture), [fixture]);
  const channelMap = profile.channels;
  const [beam] = useState(() => createBeamState());
  const universe = Number(fixture.universe) || 0;

  // Smoothed values to avoid jitter
  const smoothed = useRef({ intensity: 0, r: 1, g: 1, b: 1 });

  const FIXED_CONTROL_DT = 1 / 60;
  const MAX_STABLE_DELTA = 1 / 20;
  const DELTA_SPIKE_FACTOR = 2.2;
  const controlAccumulator = useRef(0);
  const stableDeltaEstimate = useRef(FIXED_CONTROL_DT);

  const orientationState = useRef({
    previousPanRad: 0,
    previousTiltRad: 0,
    previousTargetPanRad: 0,
    previousTargetTiltRad: 0,
    currentPanRad: 0,
    currentTiltRad: 0,
    targetPanRad: 0,
    targetTiltRad: 0,
    panVelocityRadPerSec: 0,
    tiltVelocityRadPerSec: 0,
    holdDurationSec: 0,
  });

  const { fixtureType, isMovingHead, modelKind } = useMemo(
    () => describeFixture(fixture, channelMap),
    [fixture, channelMap]
  );
  const isBeamLike = fixtureType === 'beam' || fixtureType === 'moving_head' || fixtureType === 'mover';
  const isSpotLike = fixtureType === 'spot';
  const modelSpec = FIXTURE_SPECS[modelKind];
  // How far down the beam from the fixture's own position its spot light sits.
  const lightDepth = modelSpec.lensOffset + 0.02;
  const motionProfile = FIXTURE_MOTION_PROFILES[fixtureType] || FIXTURE_MOTION_PROFILES.default;

  // How the rig says the fixture is hung, beyond its yaw: rotation_x and
  // rotation_z, for one on its side or leaning. Applied to the yoke, the head
  // and the beam together, inside the yaw.
  const hangRx = THREE.MathUtils.degToRad(Number(fixture.rotation_x) || 0);
  const hangRz = THREE.MathUtils.degToRad(Number(fixture.rotation_z) || 0);
  const leaning = hangRx !== 0 || hangRz !== 0;
  const hangRotation = useMemo<[number, number, number]>(() => [hangRx, 0, hangRz], [hangRx, hangRz]);

  // A fixed-body fixture standing on the floor faces the ceiling: the model,
  // its beam and its spot light are turned over together, below. That is a
  // guess from where it stands, so a rotation the rig gives outright wins.
  const lensUp = mount.type === 'stand' && mount.lensUp && !leaning;
  // A fixture patched lower than its own feet is raised to stand on the floor.
  const standLift = mount.type === 'stand' ? mount.lift : 0;
  // Height of the point the light comes from.
  const sourceY = fixture.position_y + standLift;

  // Where the beam lands is worked out every frame, below: it is where the
  // drawn beam ends and what the spot light's range is measured from.
  const beamPointing = useRef<BeamVector>({ x: 0, y: -1, z: 0 });
  const beamSurface = useRef<BeamSurface>({ x: 0, y: 0, z: 0, d: 0 });
  // What the landing was last worked out from, and what it came to (slice 46).
  // `reach` below 0 is "never worked out".
  const landing = useRef<{
    reach: number; tilt: number; pan: number; room: BeamRoom | null; fixture: RigFixture | null;
    mount: FixtureMount | null; hit: PillarHit; blocked: boolean; cone: number;
  }>({
    reach: -1, tilt: 0, pan: 0, room: null, fixture: null, mount: null, hit: createPillarHit(), blocked: false, cone: 0,
  });
  // Out of the readout's count once it is gone.
  useEffect(() => {
    const blocked = pillarBlocked.current;
    const id = fixture.id;
    return () => { blocked.delete(id); };
  }, [pillarBlocked, fixture.id]);
  const mouth = useMemo(() => beamMouth(modelKind), [modelKind]);
  // One beam material for the life of the fixture, shaped in the frame loop.
  const beamMaterial = useMemo(() => createBeamMaterial(), []);
  useEffect(() => () => beamMaterial.dispose(), [beamMaterial]);

  // The yaw the rig says this fixture is hung at. Object3D.rotation.y takes the
  // wizard's convention directly: 0 aims down local +Z (downstage, toward the
  // audience), +90 deg aims toward +X. Ignoring it rendered every fixture facing
  // the same way, so "each fixture points at the performance area" had no
  // observable effect in the previs.
  const bodyYawRad = useMemo(
    () => THREE.MathUtils.degToRad(fixture.rotation_y || 0),
    [fixture.rotation_y]
  );

  const [beamColor] = useState(() => new THREE.Color(1, 1, 1));
  const beamPosition = useMemo<[number, number, number]>(() => [0, -mouth.offset, 0], [mouth]);

  useFrame((_, rawDelta) => {
    const delta = Math.min(rawDelta, MAX_STABLE_DELTA);

    // Smooth and clamp noisy frame spikes before they enter the control loop.
    stableDeltaEstimate.current = THREE.MathUtils.lerp(stableDeltaEstimate.current, delta, 0.15);
    const spikeLimit = Math.max(FIXED_CONTROL_DT * 1.5, stableDeltaEstimate.current * DELTA_SPIKE_FACTOR);
    const stableDelta = Math.min(delta, spikeLimit);

    // What this fixture is being sent: its own channels out of the frame the
    // engine outputs for its universe, read through its profile. Nothing else
    // feeds the picture, so a blackout, the grand master and a closed shutter
    // show here exactly as they would in the room. With no frame yet the
    // fixture is dark and its head at centre.
    readBeamState(profile, feed.current.frames.get(universe), fixture.dmx_address, beam);
    // A closed shutter, a zero dimmer and a colour mixed to black are all dark.
    const rawDimmer = beam.lit ? beam.intensity : 0;
    const strobe = beam.shutter === 'strobe' ? beam.strobeRate : 0;
    const zoom = beam.zoom;

    // Smooth interpolation
    const s = smoothed.current;
    const lerp = Math.min(1, stableDelta * 15);
    s.intensity += (rawDimmer - s.intensity) * lerp;
    s.r += (beam.r - s.r) * lerp;
    s.g += (beam.g - s.g) * lerp;
    s.b += (beam.b - s.b) * lerp;

    // Apply strobe effect (rapid intensity modulation)
    let effectiveIntensity = s.intensity;
    if (strobe > 0) {
      const strobeFreq = 2 + strobe * 20; // 2-22 Hz
      const strobePhase = (performance.now() / 1000 * strobeFreq) % 1;
      effectiveIntensity = strobePhase < 0.5 ? s.intensity : 0;
    }

    // Volumetric intensity follows backend dimmer directly — no artificial floors.
    // Beams form from true darkness when audio activates.
    const volumetricIntensity = effectiveIntensity;

    // Update beam color
    const luminance = 0.2126 * s.r + 0.7152 * s.g + 0.0722 * s.b;
    if (isBeamLike && luminance < 0.09) {
      // Keep dark palettes moody but still visible in haze previs.
      const lift = (0.09 - luminance) / 0.09;
      beamColor.setRGB(
        THREE.MathUtils.clamp(s.r + 0.25 * lift, 0, 1),
        THREE.MathUtils.clamp(s.g + 0.30 * lift, 0, 1),
        THREE.MathUtils.clamp(s.b + 0.40 * lift, 0, 1)
      );
    } else {
      beamColor.setRGB(s.r, s.g, s.b);
    }
    // Written straight to the beam, not through React state: a state change
    // here re-rendered every fixture on every frame.
    beamMaterial.uniforms.beamColor.value.copy(beamColor);
    beamMaterial.uniforms.beamIntensity.value = volumetricIntensity;
    if (beamRef.current) beamRef.current.visible = volumetricIntensity >= BEAM_VISIBLE_FROM;

    // Update lens glow emissive
    if (lensRef.current) {
      const lensMat = lensRef.current.material as THREE.MeshStandardMaterial;
      lensMat.emissive.setRGB(s.r, s.g, s.b);
      lensMat.emissiveIntensity = volumetricIntensity * 3;
      // Dark glass when the fixture is off, taking its colour as it comes up.
      const lensTint = 0.5 * Math.min(1, s.intensity * 4);
      lensMat.color.setRGB(0.045 + s.r * lensTint, 0.05 + s.g * lensTint, 0.06 + s.b * lensTint);
    }

    // Update spotlight for floor projection
    // How wide the light is. The pool and the drawn beam both come from this.
    const finalSpotAngleDeg = poolConeDeg(isSpotLike, zoom);
    if (spotRef.current) {
      spotRef.current.color.setRGB(s.r, s.g, s.b);
      spotRef.current.intensity = poolLightIntensity(effectiveIntensity);
      spotRef.current.angle = THREE.MathUtils.degToRad(finalSpotAngleDeg); // Narrower to wider with zoom
    }

    let targetPanDeg = 0;
    let targetTiltDeg = 0;
    let currentPanDeg = 0;
    let currentTiltDeg = 0;
    let panVelocityDegPerSec = 0;
    let tiltVelocityDegPerSec = 0;
    let signalConfidence = 1;
    let hold = false;

    // Pan/tilt for moving heads
    if (isMovingHead) {
      const panRangeRad = THREE.MathUtils.degToRad(profile.panRangeDeg);
      const tiltRangeRad = THREE.MathUtils.degToRad(profile.tiltRangeDeg);
      // Degrees from centre, the fixture's pan and tilt invert already applied.
      const targetPan = THREE.MathUtils.degToRad(beam.panDeg);
      const targetTilt = THREE.MathUtils.degToRad(beam.tiltDeg);

      controlAccumulator.current += stableDelta;
      let stepCount = 0;
      const o = orientationState.current;
      while (controlAccumulator.current >= FIXED_CONTROL_DT && stepCount < 5) {
        o.previousPanRad = o.currentPanRad;
        o.previousTiltRad = o.currentTiltRad;
        o.previousTargetPanRad = o.targetPanRad;
        o.previousTargetTiltRad = o.targetTiltRad;
        o.targetPanRad = targetPan;
        o.targetTiltRad = targetTilt;

        // Fixture-specific inertia profile: velocity/accel clamps + damping.
        const panErrorRad = o.targetPanRad - o.currentPanRad;
        const tiltErrorRad = o.targetTiltRad - o.currentTiltRad;

        const panDesiredVel = THREE.MathUtils.clamp(
          panErrorRad / FIXED_CONTROL_DT,
          -THREE.MathUtils.degToRad(motionProfile.panMaxVelDegPerSec),
          THREE.MathUtils.degToRad(motionProfile.panMaxVelDegPerSec)
        );
        const tiltDesiredVel = THREE.MathUtils.clamp(
          tiltErrorRad / FIXED_CONTROL_DT,
          -THREE.MathUtils.degToRad(motionProfile.tiltMaxVelDegPerSec),
          THREE.MathUtils.degToRad(motionProfile.tiltMaxVelDegPerSec)
        );

        const panVelDelta = panDesiredVel - o.panVelocityRadPerSec;
        const tiltVelDelta = tiltDesiredVel - o.tiltVelocityRadPerSec;
        const panMaxDelta = THREE.MathUtils.degToRad(motionProfile.panMaxAccelDegPerSec2) * FIXED_CONTROL_DT;
        const tiltMaxDelta = THREE.MathUtils.degToRad(motionProfile.tiltMaxAccelDegPerSec2) * FIXED_CONTROL_DT;

        o.panVelocityRadPerSec += THREE.MathUtils.clamp(panVelDelta, -panMaxDelta, panMaxDelta);
        o.tiltVelocityRadPerSec += THREE.MathUtils.clamp(tiltVelDelta, -tiltMaxDelta, tiltMaxDelta);
        o.panVelocityRadPerSec *= motionProfile.damping;
        o.tiltVelocityRadPerSec *= motionProfile.damping;

        o.currentPanRad += o.panVelocityRadPerSec * FIXED_CONTROL_DT;
        o.currentTiltRad += o.tiltVelocityRadPerSec * FIXED_CONTROL_DT;

        o.currentPanRad = THREE.MathUtils.clamp(o.currentPanRad, -panRangeRad / 2, panRangeRad / 2);
        o.currentTiltRad = THREE.MathUtils.clamp(o.currentTiltRad, -tiltRangeRad / 2, tiltRangeRad / 2);

        const panErr = Math.abs(o.targetPanRad - o.currentPanRad);
        const tiltErr = Math.abs(o.targetTiltRad - o.currentTiltRad);
        const targetPanDelta = Math.abs(o.targetPanRad - o.previousTargetPanRad);
        const targetTiltDelta = Math.abs(o.targetTiltRad - o.previousTargetTiltRad);
        const targetStable = targetPanDelta < THREE.MathUtils.degToRad(0.08) && targetTiltDelta < THREE.MathUtils.degToRad(0.08);
        const canShowHold = effectiveIntensity > 0.08;
        if (
          canShowHold &&
          targetStable &&
          panErr < THREE.MathUtils.degToRad(0.15) &&
          tiltErr < THREE.MathUtils.degToRad(0.15)
        ) {
          o.holdDurationSec += FIXED_CONTROL_DT;
        } else {
          o.holdDurationSec = 0;
        }

        controlAccumulator.current -= FIXED_CONTROL_DT;
        stepCount += 1;
      }

      if (stepCount === 5 && controlAccumulator.current >= FIXED_CONTROL_DT) {
        // Prevent spiral-of-death if rendering starves for too long.
        controlAccumulator.current = 0;
      }

      if (headRef.current) {
        const alpha = Math.min(1, controlAccumulator.current / FIXED_CONTROL_DT);
        // A moving head pans its yoke about the vertical and tilts the head
        // inside the yoke, so tilt has to be applied first and pan second:
        // 'YXZ'. With three's default 'XYZ' the pan turned the head about its
        // own beam, and no amount of pan moved a beam in this view.
        headRef.current.rotation.order = 'YXZ';
        headRef.current.rotation.y = THREE.MathUtils.lerp(o.previousPanRad, o.currentPanRad, alpha);
        headRef.current.rotation.x = THREE.MathUtils.lerp(o.previousTiltRad, o.currentTiltRad, alpha);
        // The yoke arms take the same pan and nothing else. They are a separate
        // group beside the head, so the beam's direction is still set by the
        // two lines above and by nothing in the model.
        if (yokeRef.current) yokeRef.current.rotation.y = headRef.current.rotation.y;
      }

      const panErrorNorm = Math.min(1, Math.abs(o.targetPanRad - o.currentPanRad) / Math.max(0.0001, panRangeRad));
      const tiltErrorNorm = Math.min(1, Math.abs(o.targetTiltRad - o.currentTiltRad) / Math.max(0.0001, tiltRangeRad));
      const spikePenalty = Math.min(0.5, Math.max(0, (rawDelta - stableDelta) * 5));
      const confidence = Math.max(0, 1 - ((panErrorNorm + tiltErrorNorm) * 0.5 + spikePenalty));

      targetPanDeg = THREE.MathUtils.radToDeg(o.targetPanRad);
      targetTiltDeg = THREE.MathUtils.radToDeg(o.targetTiltRad);
      currentPanDeg = THREE.MathUtils.radToDeg(o.currentPanRad);
      currentTiltDeg = THREE.MathUtils.radToDeg(o.currentTiltRad);
      panVelocityDegPerSec = THREE.MathUtils.radToDeg(o.panVelocityRadPerSec);
      tiltVelocityDegPerSec = THREE.MathUtils.radToDeg(o.tiltVelocityRadPerSec);
      signalConfidence = confidence;
      hold = o.holdDurationSec > 0.35;
    } else if (headRef.current) {
      // Nothing turns the head of a fixture that cannot pan or tilt, so it has
      // to be put straight here. Fixtures are keyed by id and every demo rig
      // numbers its fixtures from 1, so when the rig is swapped under an open
      // view this component is reused for whatever has the same id in the new
      // rig. A par drawn where a moving head was kept that head's last pan and
      // tilt: its housing was drawn turned and its beam leaned with it.
      const turn = headRef.current.rotation;
      if (turn.x !== 0 || turn.y !== 0 || turn.z !== 0) turn.set(0, 0, 0);
    }

    // Where the beam lands: the first of the floor, the ceiling and the walls
    // along it. The drawn beam ends there and the spot light's range is
    // measured from it, so the beam, its pool and the room agree. Worked out
    // for every fixture, with or without a spot light, from the head group
    // itself: this frame's pan and tilt, the ones the beam is drawn with. A
    // fixture that cannot move stays at 0.
    //
    // Slice 46: worked out again only when the head has turned, or the
    // fixture, its mount or the room (its walls, or the pillars that stop
    // beams) is not the one it was last worked out for. A head holding still
    // costs nothing, however many pillars the room has.
    const head = headRef.current;
    const tiltNow = head ? head.rotation.x : 0;
    const panNow = head ? head.rotation.y : 0;
    const landed = landing.current;
    if (
      landed.reach < 0 || landed.tilt !== tiltNow || landed.pan !== panNow
      || landed.room !== room || landed.fixture !== fixture || landed.mount !== mount
      || landed.cone !== finalSpotAngleDeg
    ) {
      landed.reach = beamLanding(
        fixture.position_x,
        sourceY,
        fixture.position_z,
        // In the fixture's own frame first, then turned by how it is hung: the
        // same nest of turns the groups below are drawn with.
        hangBeam(
          beamDirection(tiltNow, panNow, lensUp, beamPointing.current),
          hangRx,
          hangRz,
          bodyYawRad
        ),
        room,
        longestThrow,
        beamSurface.current,
        landed.hit,
        // Slice 49: a wash wider than a thin column it meets goes on past it (beamThrow.ts).
        THREE.MathUtils.degToRad(finalSpotAngleDeg)
      );
      landed.cone = finalSpotAngleDeg;
      landed.tilt = tiltNow;
      landed.pan = panNow;
      landed.room = room;
      landed.fixture = fixture;
      landed.mount = mount;
    }
    const reach = landed.reach;
    // Counted for the readout only while the beam is up: a dark beam blocks nothing.
    // Read before the strobe, so a strobing beam does not flicker in and out of the count.
    const blockedNow = landed.hit.pillar !== null && s.intensity >= BEAM_VISIBLE_FROM;
    if (blockedNow !== landed.blocked) {
      landed.blocked = blockedNow;
      if (blockedNow) pillarBlocked.current.add(fixture.id);
      else pillarBlocked.current.delete(fixture.id);
    }
    // Shaped here and not in the beam's own frame callback: that one runs
    // before this, so it would draw the beam with last frame's length on this
    // frame's head, and its end would trail its pool as the head moves.
    // It ends as wide as its pool, measured from where the spot light sits, and
    // on the surface the pool is on. A fixture past the cap on spot lights has
    // no pool; its beam is the width its pool would be, so a beam does not
    // change with the quality setting.
    shapeBeam(
      beamMaterial,
      mouth,
      reach,
      poolRadius(reach - lightDepth, THREE.MathUtils.degToRad(finalSpotAngleDeg)),
      beamSurface.current
    );
    if (spotRef.current) spotRef.current.distance = poolLightRange(reach);

    if (!debug) return;
    const strobeChannel = beam.strobeSource === 'none' ? undefined : channelMap[beam.strobeSource];
    debugBuffer.current[fixture.id] = {
      fixtureId: fixture.id,
      fixtureLabel: fixture.name || fixture.fixture?.model || `Fixture ${fixture.id}`,
      targetPanDeg,
      targetTiltDeg,
      currentPanDeg,
      currentTiltDeg,
      panVelocityDegPerSec,
      tiltVelocityDegPerSec,
      signalConfidence,
      hold,
      strobeLogical: strobe,
      strobeChannelValue: beam.strobeValue,
      strobeChannelIndex: strobeChannel === undefined ? undefined : strobeChannel + 1,
      strobeSource: beam.strobeSource,
      shutter: beam.shutter,
      zoomLogical: zoom,
      zoomChannelValue: beam.zoomValue,
      zoomChannelIndex: beam.zoomSource === 'zoom' ? channelMap.zoom + 1 : undefined,
      zoomSource: beam.zoomSource,
      finalIntensity: effectiveIntensity,
      finalSpotAngleDeg,
      capabilityWarnings: [
        beam.strobeSource === 'none' ? 'no strobe or shutter channel' : '',
        beam.zoomSource === 'fallback' ? 'no zoom channel or beam angle' : '',
        profile.invert.pan ? 'pan inverted' : '',
        profile.invert.tilt ? 'tilt inverted' : '',
      ].filter(Boolean),
      motionSource: beam.hasSignal ? 'output frame' : 'no frame',
    };
  });

  return (
    <group
      ref={groupRef}
      position={[fixture.position_x, fixture.position_y + standLift, fixture.position_z]}
      rotation={[0, bodyYawRad, 0]}
    >
      {/* What holds it up: base or bracket, and the reach to truss, wall or floor */}
      <FixtureSupport kind={modelKind} mount={mount} bodyYaw={bodyYawRad} />

      {/* How the rig says it is hung, beyond its yaw: on its side, leaning.
          The support above stays upright; the yoke, head and beam take it. */}
      <group rotation={hangRotation}>
      {/* Yoke arms: turn with pan, beside the head rather than around it */}
      {isMovingHead && (
        <FixtureYoke ref={yokeRef} kind={modelKind} standing={mount.type === 'stand'} />
      )}

      {/* Head group (rotates for moving heads). It sits on the fixture's own
          position, so the beam starts where the rig says the fixture is. */}
      <group ref={headRef}>
        {/* Which way the fixture faces: down, or up for a fixed-body fixture
            standing on the floor. One turn for the housing, the beam and the
            spot light, so the three cannot point apart. The housing used to be
            turned on its own and the light went on shining into the floor. */}
        <group rotation={lensUp ? FACING_UP : FACING_DOWN}>
          {/* Housing and the lit lens; the lens material is driven in useFrame */}
          <FixtureHead kind={modelKind} lensRef={lensRef} />

          {/* The beam, from the lit face to where it lands. Always mounted
              and shown or hidden in the frame loop. Not culled by three: the
              tube is shaped in the shader, so its own bounds (a unit
              cylinder) say nothing about where the beam is on screen. */}
          <mesh
            ref={beamRef}
            geometry={beamTube(beamSegments)}
            material={beamMaterial}
            position={beamPosition}
            visible={false}
            frustumCulled={false}
            dispose={null}
          />

          {/* SpotLight for floor color projection (cap count for performance).
              It stays mounted and is switched with its intensity. Mounting it
              only while the fixture was lit changed the number of lights in the
              scene every time a fixture faded or strobed, and three.js builds a
              new shader for every lit material at each new count: 168 shaders
              in 100 seconds of music, each a freeze of a second or more the
              first time a machine meets it.
              Its range is not set here: the frame loop sets it from where the
              beam is pointing, before the first frame it is drawn in. */}
          {fixtureIndex < spotCap && (
            <>
              <spotLight
                ref={spotRef}
                position={[0, -lightDepth, 0]}
                angle={0.3}
                penumbra={POOL_LIGHT_PENUMBRA}
                intensity={0}
                color={beamColor}
                castShadow={fixtureIndex < 4}
                shadow-mapSize-width={256}
                shadow-mapSize-height={256}
                decay={POOL_LIGHT_DECAY}
                target={spotTarget}
              />
              <primitive object={spotTarget} position={SPOT_TARGET_POSITION} />
            </>
          )}
        </group>
      </group>
      </group>

      {/* Fixture ID label for quick patch/debug identification */}
      {showLabel && (
        <Html
          position={[0, 0.55, 0]}
          center
          occlude={false}
          distanceFactor={12}
          style={{ pointerEvents: 'none' }}
        >
          <div
            style={{
              padding: '2px 6px',
              borderRadius: 4,
              background: 'rgba(0,0,0,0.65)',
              color: '#f0f4ff',
              fontSize: '10px',
              fontFamily: 'Consolas, monospace',
              lineHeight: 1.1,
              whiteSpace: 'nowrap',
              border: '1px solid rgba(255,255,255,0.2)',
            }}
          >
            {fixture.id}
          </div>
        </Html>
      )}
    </group>
  );
});

// ============================================================================
// BARE STAGE FLOOR (shown when the venue is hidden)
// ============================================================================

function Stage({ width, depth }: { width: number; depth: number }) {
  return (
    <group>
      {/* Stage floor with slight reflectivity */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, 0, 0]} receiveShadow>
        <planeGeometry args={[width, depth]} />
        <meshStandardMaterial
          color="#1a1a1a"
          metalness={0.1}
          roughness={0.8}
        />
      </mesh>

      {/* Stage grid */}
      <Grid
        args={[width, depth]}
        cellSize={1}
        cellThickness={0.5}
        cellColor="#333"
        sectionSize={5}
        sectionThickness={1}
        sectionColor="#444"
        fadeDistance={50}
        fadeStrength={1}
        position={[0, 0.01, 0]}
      />

      {/* Audience area (dark region beyond downstage) */}
      <mesh rotation={[-Math.PI / 2, 0, 0]} position={[0, -0.01, depth / 2 + 2]}>
        <planeGeometry args={[width + 4, 4]} />
        <meshStandardMaterial color="#0a0a0a" />
      </mesh>

      {/* DJ booth platform at front-center */}
      <mesh position={[0, 0.1, -depth / 2 + 1]} receiveShadow>
        <boxGeometry args={[2, 0.2, 1.5]} />
        <meshStandardMaterial color="#222" metalness={0.3} roughness={0.7} />
      </mesh>
    </group>
  );
}

// ============================================================================
// KEY LIGHTING ZONES (drawn on the floor, with or without the venue)
// ============================================================================

function KeyZoneHighlights({
  width,
  depth,
  keyZones,
}: {
  width: number;
  depth: number;
  keyZones: Array<{ zone: string; active: boolean; intensity: number; color: { r: number; g: number; b: number } }>;
}) {
  return (
    <group>
      {keyZones
        .filter((z: any) => z && z.active && z.zone && ZONE_POSITIONS[z.zone])
        .map((zone) => {
          const pos = ZONE_POSITIONS[zone.zone];
          const worldX = pos.x * width;
          const worldZ = pos.z * depth;
          const colorSafe = zone.color ?? { r: 160, g: 180, b: 255 };
          const zoneColor = new THREE.Color(
            Number(colorSafe.r ?? 160) / 255,
            Number(colorSafe.g ?? 180) / 255,
            Number(colorSafe.b ?? 255) / 255
          );
          const zoneIntensity = Number.isFinite(Number(zone.intensity)) ? Number(zone.intensity) : 0.35;
          return (
            <mesh
              key={zone.zone}
              rotation={[-Math.PI / 2, 0, 0]}
              position={[worldX, 0.02, worldZ]}
            >
              <circleGeometry args={[width / 6, 32]} />
              <meshStandardMaterial
                color={zoneColor}
                emissive={zoneColor}
                emissiveIntensity={zoneIntensity * 0.5}
                transparent
                opacity={zoneIntensity * 0.3}
              />
            </mesh>
          );
        })}
    </group>
  );
}

// ============================================================================
// HAZE PARTICLES (SUBTLE ATMOSPHERIC EFFECT)
// ============================================================================

function HazeParticles({ count, spread }: { count: number; spread: [number, number, number] }) {
  const particlesRef = useRef<THREE.Points>(null);

  const [positions, sizes] = useMemo(() => {
    const pos = new Float32Array(count * 3);
    const sz = new Float32Array(count);
    for (let i = 0; i < count; i++) {
      pos[i * 3] = (Math.random() - 0.5) * spread[0];
      pos[i * 3 + 1] = Math.random() * spread[1];
      pos[i * 3 + 2] = (Math.random() - 0.5) * spread[2];
      sz[i] = 0.05 + Math.random() * 0.15;
    }
    return [pos, sz];
  }, [count, spread[0], spread[1], spread[2]]);

  useFrame((_, delta) => {
    if (particlesRef.current) {
      // Slow upward drift
      const posArray = particlesRef.current.geometry.attributes.position.array as Float32Array;
      for (let i = 0; i < count; i++) {
        posArray[i * 3 + 1] += delta * 0.05 * (0.5 + Math.random() * 0.5);
        if (posArray[i * 3 + 1] > spread[1]) {
          posArray[i * 3 + 1] = 0;
        }
      }
      particlesRef.current.geometry.attributes.position.needsUpdate = true;
    }
  });

  return (
    <points ref={particlesRef}>
      <bufferGeometry>
        <bufferAttribute
          attach="attributes-position"
          count={count}
          array={positions}
          itemSize={3}
        />
        <bufferAttribute
          attach="attributes-size"
          count={count}
          array={sizes}
          itemSize={1}
        />
      </bufferGeometry>
      <pointsMaterial
        color="#888"
        size={0.08}
        transparent
        opacity={0.06}
        depthWrite={false}
        blending={THREE.AdditiveBlending}
        sizeAttenuation
      />
    </points>
  );
}

function AtmosphereLayers({ width, depth, height }: { width: number; depth: number; height: number }) {
  const layers = [0.22, 0.45, 0.66, 0.84];
  return (
    <group>
      {layers.map((t, i) => (
        <mesh
          key={`atm-${i}`}
          rotation={[-Math.PI / 2, 0, 0]}
          position={[0, Math.max(0.7, t * height), 0]}
        >
          <planeGeometry args={[width * 1.15, depth * 1.15]} />
          <meshBasicMaterial
            color={new THREE.Color(0.28 + t * 0.22, 0.36 + t * 0.18, 0.52 + t * 0.12)}
            transparent
            opacity={0.012 + t * 0.012}
            blending={THREE.AdditiveBlending}
            depthWrite={false}
          />
        </mesh>
      ))}
    </group>
  );
}

// ============================================================================
// MAIN SCENE COMPONENT
// ============================================================================

/** One empty list for "no focus targets", so the scene's default does not change on every render. */
const NO_FOCUS_TARGETS: FocusMarker[] = [];

function Scene({
  rig,
  debugBuffer,
  cameraMode,
  qualityMode,
  showVenue,
  showLabels,
  beatClock,
  feed,
  debug,
  move,
  stagePlot = null,
  focusTargets = NO_FOCUS_TARGETS,
  scanLook = null,
  scanLookOpacity,
  scanLookPointSize,
  pillarsBlock = true,
  pillarBlocked,
}: {
  rig: Rig;
  /** "Pillars block beams" (slice 46): a beam ends on the first pillar in its way. */
  pillarsBlock?: boolean;
  /** Ids of fixtures whose drawn beam a pillar stops, written by the fixtures for the readout. */
  pillarBlocked: MutableRefObject<Set<number>>;
  /** The applied scan as it looks, while the Scanned room toggle is on and it has loaded; else null. */
  scanLook?: ScannedRoomModel | null;
  /** Its opacity, read in the frame loop. */
  scanLookOpacity?: MutableRefObject<number>;
  /** A point cloud's point size (slice 39), read in the frame loop. */
  scanLookPointSize?: MutableRefObject<number>;
  /** The calibrated stage plot to lay on the floor, or null. */
  stagePlot?: StagePlotFloorProps | null;
  /** The focus presets' target points to mark (docs/FOCUS_PRESETS.md); empty with the toggle off. */
  focusTargets?: FocusMarker[];
  debugBuffer: MutableRefObject<Record<number, BeamDebugSnapshot>>;
  cameraMode: CameraMode;
  qualityMode: QualityMode;
  showVenue: boolean;
  showLabels: boolean;
  beatClock: MutableRefObject<BeatClock>;
  /** The frames the engine outputs. The fixtures read it; nothing writes DMX. */
  feed: MutableRefObject<OutputFeed>;
  /** Whether the beam debug table is open. */
  debug: boolean;
  /** Move fixtures mode: which fixture is selected and what a drag does. Null with the mode off. */
  move: {
    selectedId: number | null;
    snap: boolean;
    onSelect: (id: number) => void;
    onMove: (id: number, to: Point3) => void;
  } | null;
}) {
  const keyLightingZones = useDMXStore((state) => state.proLighting.keyLightingZones);

  // Crowd size rides on the same switch as haze and spot lights; the floor's
  // own capacity caps it for a small room.
  const quality = useMemo(() => {
    if (qualityMode === 'performance') return { hazeCount: 120, beamSegments: 10, spotCap: 12, crowdCount: 80 };
    if (qualityMode === 'ultra') return { hazeCount: 360, beamSegments: 24, spotCap: 40, crowdCount: 320 };
    return { hazeCount: 220, beamSegments: 16, spotCap: 24, crowdCount: 180 };
  }, [qualityMode]);

  // The room, the truss and how each fixture is mounted all come from one
  // layout, so they agree with each other and with the cameras.
  const venue = useMemo(
    () => buildVenue(
      { width: rig.stage_width, depth: rig.stage_depth, height: rig.stage_height },
      (rig.fixtures || []).map((fixture) => {
        const described = describeFixture(fixture);
        return {
          id: fixture.id,
          x: fixture.position_x,
          y: fixture.position_y,
          z: fixture.position_z,
          kind: described.modelKind,
          hasPanTilt: described.isMovingHead,
          // A wall the scan measured does not move out for a position nobody has confirmed.
          guess: isPositionUnconfirmed(fixture),
        };
      }),
      // A scanned room has walls and a ceiling of its own.
      scannedRoom(rig.room_shell),
      // And may have truss the view's own cannot stand in for: at an angle, or a ring.
      scanHangers(rig.room_shell),
      // And may not be a box: then its walls are the outline of its floor.
      roomOutline(rig.room_shell),
    ),
    [rig]
  );

  // The room the rig describes, where it describes one. It takes the place of
  // the flat ceiling and the square dance floor the view would otherwise build.
  const shell = rig.room_shell ?? null;
  const shellDome = usableDome(shell?.dome);
  const shellDisc = usableDisc(shell?.dance_floor);
  // A room read from a scan is drawn as the scan found it. The booth against
  // the upstage wall, the speaker stacks and the square dance floor are the
  // view's own invention for a room it knows nothing about, and would stand
  // through the stage and risers the scan did find, so they are left out of
  // that room. Its booth and its crowd are fitted to it instead (below).
  const scanned = scannedRoom(shell) !== null;
  // One that is not a box has its floor, walls and ceiling drawn along its
  // outline (RoomShellView), in place of the club room's box. The outline is
  // the venue's: the one the mounts, the beams and the cameras go by too.
  const outlined = venue.outline !== null;

  // The booth and the crowd of a scanned room (scanFloor.ts): the booth on
  // the raised area that is one, the crowd on the floor left open round the
  // stage, the risers and the booth. Both are worked out from the floor and
  // the raised areas alone, written out as text first: an edit to the room
  // changes the text and places them again, and a fixture moved, which makes
  // a new rig and a new venue but the same text, leaves everybody standing.
  const scanFloorKey = useMemo(() => {
    if (!scanned) return null;
    const { layout } = venue;
    const stand = cameraPreset('floor', layout, venue.outline).position;
    return JSON.stringify({
      outline: venue.outline ?? boxFloor(-layout.wallX, layout.wallX, layout.backZ, layout.houseZ),
      risers: scanRisers(shell).map((riser) => ({
        kind: riser.kind,
        center_x: riser.center_x,
        center_z: riser.center_z,
        width: riser.width,
        depth: riser.depth,
        height: riser.height,
        base_height: riser.base_height ?? 0,
        // One at a heading stands turned (slice 21); one that is not says nothing, as before.
        ...(boxHeading(riser) !== 0 ? { heading_deg: boxHeading(riser) } : {}),
        // The one somebody marked as the DJ's booth (slice 28) says so; no other does, so a room
        // nobody marked one in is the same text, and the same booth and crowd, as before.
        ...(isDjBooth(riser) ? { is_dj_booth: true } : {}),
      })),
      camera: { x: stand[0], z: stand[2], clearRadius: layout.floorCamera.clearRadius },
    });
  }, [scanned, shell, venue]);
  const scanFloor = useMemo(() => {
    if (!scanFloorKey) return null;
    const floor = JSON.parse(scanFloorKey) as { outline: OutlinePoint[]; risers: RoomShellBox[]; camera: FloorCamera };
    const booth = placeScanBooth(floor.outline, floor.risers);
    // The Floor camera stands in front of the booth that is drawn (boothCamera.ts), and the crowd
    // leaves it room there. With no booth, or nowhere in front of it, it stands where it did.
    const stand = booth ? boothFloorStand(booth, floor.outline, floor.risers) : null;
    return { ...floor, camera: stand ? { ...floor.camera, ...stand } : floor.camera, booth };
  }, [scanFloorKey]);
  const scanBooth = scanFloor?.booth ?? null;
  const scanPeople = useMemo(
    () => (scanFloor
      ? placeScanCrowd(scanFloor.outline, scanFloor.risers, scanFloor.booth, quality.crowdCount, scanFloor.camera)
      : []),
    [scanFloor, quality.crowdCount],
  );
  // The work light that is over the booth goes with it.
  const scanBoothLight = useMemo<[number, number, number] | null>(
    () => (scanBooth
      ? [scanBooth.x + scanBooth.faceX * 0.55, scanBooth.deskTopY + 1.5, scanBooth.z + scanBooth.faceZ * 0.55]
      : null),
    [scanBooth],
  );

  // Fixtures whose position nobody has confirmed: drawn where the guess puts
  // them, and marked so that is plain.
  const guesses = useMemo<GuessPoint[]>(
    () => (rig.fixtures || []).filter(isPositionUnconfirmed).map((fixture) => {
      const mount = venue.mounts.get(fixture.id);
      return {
        x: fixture.position_x,
        y: fixture.position_y + (mount?.type === 'stand' ? mount.lift : 0),
        z: fixture.position_z,
      };
    }),
    [rig, venue]
  );

  // Move fixtures mode: something to grab on every fixture, drawn where the
  // fixture is drawn (one on a stand is lifted, like its guess marker).
  const moving = move !== null;
  const handles = useMemo<DragHandle[]>(
    () => (moving ? (rig.fixtures || []).map((fixture) => {
      const mount = venue.mounts.get(fixture.id);
      return {
        id: fixture.id,
        x: fixture.position_x,
        y: fixture.position_y,
        z: fixture.position_z,
        lift: mount?.type === 'stand' ? mount.lift : 0,
        unconfirmed: isPositionUnconfirmed(fixture),
      };
    }) : []),
    [rig, venue, moving]
  );
  const dragLimits = useMemo(() => positionLimits(rig), [rig]);
  const dragSnapLines = useMemo(() => snapLines(rig.room_shell), [rig.room_shell]);

  // In a room that is not a box the cameras stand, and look, inside its outline. In a scanned room
  // the DJ and Floor cameras go by the booth that is drawn there (marked, the room's own or a
  // guess), at its heading; every other camera, and every camera of a room with no scan or no
  // booth, is the preset as it always was.
  // Keyed on the shell, not the rig: a fixture moved makes a new rig but the same pillars.
  const pillars = useMemo(() => scanPillars(rig.room_shell), [rig.room_shell]);
  // Slice 49: a preset standing in a pillar, or with one between it and what it looks at, is moved to
  // the nearest 0.25 m grid point with a clear line (cameraSightline.ts). A room with no pillars, or
  // a preset with a clear line, is the preset as it was.
  const camera = useMemo(() => {
    const preset = cameraPreset(cameraMode, venue.layout, venue.outline);
    const placed = scanFloor
      ? boothCameraPreset(cameraMode, preset, scanFloor.booth, scanFloor.outline, scanFloor.risers)
      : preset;
    if (pillars.length === 0) return placed;
    const { layout } = venue;
    const floor = venue.outline ?? boxFloor(-layout.wallX, layout.wallX, layout.backZ, layout.houseZ);
    return presetClearOfPillars(cameraMode, placed, pillars, floor);
  }, [cameraMode, venue, scanFloor, pillars]);
  const longestThrow = useMemo(() => roomSpan(venue.layout), [venue.layout]);
  // With the venue hidden no walls are drawn, so none stops a beam. In a room
  // that is not a box a beam ends on the outline's walls, not on the box.
  // Slice 46: and with "Pillars block beams" on, a beam ends on the first
  // pillar in its way. Pillars are drawn with the venue, so with it hidden
  // they stop nothing, as the walls do not.
  const blocking = showVenue && pillarsBlock && pillars.length > 0 ? pillars : null;
  const room = useMemo(
    () => ({ ...beamRoom(venue.layout, showVenue, venue.outlineWalls), pillars: blocking }),
    [venue, showVenue, blocking],
  );
  // A new room is a new landing for every fixture on its next frame, and each
  // takes itself in or out of `pillarBlocked` then; one unmounted takes itself out.

  // Empty the beam debug buffer when the rig changes. It is keyed by fixture
  // id and nothing ever removed an entry, so after the Demo rig chooser went
  // from a 52-fixture rig to a 34-fixture one the table still listed 52.
  // A layout effect in the scene itself, not in the page: by the time it runs
  // the old rig's fixtures that have no counterpart in the new one have
  // unmounted in this same commit, so none of them can write a row back
  // afterwards. A fixture whose id is in both rigs is the same component
  // reused, and the next row it writes is the new rig's.
  useLayoutEffect(() => {
    debugBuffer.current = {};
  }, [rig, debugBuffer]);

  return (
    <>
      <PerspectiveCamera key={`cam-${cameraMode}`} makeDefault position={camera.position} fov={camera.fov} />
      {/* makeDefault: a fixture drag switches the camera off through the
          scene's default controls, and without it there are none to find. */}
      <OrbitControls
        makeDefault
        enablePan
        enableZoom
        enableRotate
        target={camera.target}
        maxPolarAngle={camera.maxPolar}
      />

      {/* Keep a visible baseline so scene never appears as a blank black page. */}
      <ambientLight intensity={0.24} />
      <hemisphereLight args={['#6f8cff', '#1b1b1b', 0.28]} />
      <directionalLight position={[6, 10, 4]} intensity={0.35} color="#9db4ff" />

      {/* The venue: club room, DJ booth and crowd. Hidden, the rig stands on
          the bare stage floor it always had. */}
      <BeatClockTicker clock={beatClock} />
      {showVenue ? (
        <>
          <ClubRoom
            layout={venue.layout}
            ceiling={!shellDome}
            danceFloor={!shellDisc && !scanned}
            dressing={!scanned}
            shell={!outlined}
            boothLight={scanBoothLight}
          />
          {shell && (
            <RoomShellView shell={shell} layout={venue.layout} trussRows={venue.trussRows} outline={venue.outline} />
          )}
          {!scanned && <DJBooth layout={venue.layout} clock={beatClock} />}
          {!scanned && <Crowd layout={venue.layout} count={quality.crowdCount} clock={beatClock} />}
          {/* A scanned room: the booth on the raised area marked as the DJ's, or
              where the room has one (or, with the amber mark of a guess, on its
              first stage), and the crowd on its open floor. */}
          {scanned && scanBooth && <DJBooth layout={venue.layout} clock={beatClock} placed={scanBooth} />}
          {scanned && <PlacedCrowd people={scanPeople} clock={beatClock} />}
        </>
      ) : (
        <Stage width={rig.stage_width} depth={rig.stage_depth} />
      )}
      {/* The applied scan as it looks (slice 38): one unlit mesh, or (slice 39) one Points; no shadows, never hit. */}
      {scanLook && scanLookOpacity && (
        <ScannedRoomMesh model={scanLook} opacityRef={scanLookOpacity} pointSizeRef={scanLookPointSize} />
      )}
      {/* The calibrated stage plot, flat on the floor; never hit, so dragging goes through it. */}
      {stagePlot && <StagePlotFloor {...stagePlot} />}
      <KeyZoneHighlights
        width={rig.stage_width}
        depth={rig.stage_depth}
        keyZones={keyLightingZones}
      />
      {/* Truss is part of the rig, so it stays when the venue is hidden; only
          the hoists up to the ceiling go, because the ceiling has. */}
      <RigTruss rows={venue.trussRows} hangTo={showVenue ? venue.layout.ceilingY : undefined} />

      {/* Haze particles for atmospheric effect */}
      <AtmosphereLayers width={rig.stage_width} depth={rig.stage_depth} height={rig.stage_height} />
      {/* Keyed on the count: three cannot resize a buffer attribute in place, so
          switching quality with the same geometry threw on every frame and froze
          the view until the original quality was selected again. */}
      <HazeParticles
        key={`haze-${quality.hazeCount}`}
        count={quality.hazeCount}
        spread={[rig.stage_width, rig.stage_height, rig.stage_depth]}
      />

      {/* Fixtures */}
      {rig.fixtures?.map((fixture, index) => (
        <Fixture3D
          key={fixture.id}
          fixture={fixture}
          feed={feed}
          fixtureIndex={index}
          spotCap={quality.spotCap}
          beamSegments={quality.beamSegments}
          mount={venue.mounts.get(fixture.id) ?? DEFAULT_MOUNT}
          room={room}
          longestThrow={longestThrow}
          showLabel={showLabels}
          debugBuffer={debugBuffer}
          debug={debug}
          pillarBlocked={pillarBlocked}
        />
      ))}

      {/* Positions that are a guess, marked as one */}
      <GuessMarkers points={guesses} />

      {/* Where the focus presets aim; never hit, so dragging goes through them. */}
      {focusTargets.length > 0 && <FocusTargetMarkers markers={focusTargets} />}

      {/* Move fixtures mode: pick one up and put it down somewhere else */}
      {move && (
        <FixtureDragLayer
          handles={handles}
          selectedId={move.selectedId}
          limits={dragLimits}
          snapLines={move.snap && dragSnapLines.length > 0 ? dragSnapLines : null}
          onSelect={move.onSelect}
          onMove={move.onMove}
        />
      )}

      {/* Exponential fog for haze effect */}
      <fogExp2 attach="fog" args={['#05070a', 0.006]} />
    </>
  );
}

// What the picture is drawn from, in a line: on the wire, preview only,
// blackout, or nothing arriving. Polls the feed twice a second and re-renders
// only when the line changes.
function FeedReadout({ feed, guessCount }: { feed: MutableRefObject<OutputFeed>; guessCount: number }) {
  const [summary, setSummary] = useState<FeedSummary>(() => summariseFeed(feed.current, performance.now()));
  useEffect(() => {
    const timer = window.setInterval(() => {
      const next = summariseFeed(feed.current, performance.now());
      setSummary((shown) => (shown.kind === next.kind && shown.label === next.label ? shown : next));
    }, 500);
    return () => window.clearInterval(timer);
  }, [feed]);
  const color = summary.kind === 'live'
    ? 'success.main'
    : summary.kind === 'stale' || summary.kind === 'blackout'
      ? 'error.main'
      : summary.kind === 'none' ? 'text.secondary' : 'warning.main';
  return (
    <Box sx={{ display: 'flex', alignItems: 'center', gap: 2 }}>
      <Tooltip describeChild title={`${summary.detail} This view only reads the output; it never sends DMX.`}>
        <Box sx={{ display: 'flex', alignItems: 'center', gap: 0.75 }} data-testid="previs-feed-status">
          <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: color }} />
          <Typography variant="body2">{summary.label}</Typography>
        </Box>
      </Tooltip>
      {guessCount > 0 && (
        <Tooltip describeChild title="Marked in amber. These were laid out on a template and nobody has confirmed where they really are, so their beams may be drawn in the wrong place.">
          <Typography variant="body2" sx={{ color: '#ffb74d' }}>
            {guessCount} position{guessCount === 1 ? '' : 's'} unconfirmed
          </Typography>
        </Tooltip>
      )}
    </Box>
  );
}

function fmt(value: unknown, digits = 1): string {
  const n = typeof value === 'number' ? value : Number(value);
  return Number.isFinite(n) ? n.toFixed(digits) : '0.0';
}

// ============================================================================
// LIVE READOUTS
//
// Each reads only the store fields it shows. The page around them does not
// subscribe to the store at all, so a message re-renders these few lines of
// text and nothing else.
// ============================================================================

function SectionReadout() {
  const genre = useDMXStore((state) => state.proLighting.genre);
  const section = useDMXStore((state) => state.proLighting.section);
  const dotColor = useDMXStore((state) => (
    state.proLighting.sectionIntensity > 0.7
      ? 'error.main'
      : state.proLighting.sectionIntensity > 0.4
        ? 'warning.main'
        : 'success.main'
  ));
  if (!genre) return null;
  return (
    <Box
      sx={{
        ml: 'auto',
        display: 'flex',
        alignItems: 'center',
        gap: 1,
        px: 2,
        py: 0.5,
        bgcolor: 'grey.800',
        borderRadius: 2,
      }}
    >
      <Typography variant="body2" color="text.secondary">
        {genre}
      </Typography>
      <Typography variant="body2" sx={{ fontWeight: 'bold' }}>
        {section}
      </Typography>
      <Box sx={{ width: 8, height: 8, borderRadius: '50%', bgcolor: dotColor }} />
    </Box>
  );
}

function EffectsReadout() {
  const strobeMode = useDMXStore((state) => state.proLighting.activeEffects.strobeMode);
  const movementType = useDMXStore((state) => state.proLighting.activeEffects.movementType);
  const chaseType = useDMXStore((state) => state.proLighting.activeEffects.chaseType);
  return (
    <Box sx={{ display: 'flex', gap: 2 }}>
      {strobeMode !== 'off' && (
        <Typography variant="body2" color="warning.main">
          Strobe: {strobeMode}
        </Typography>
      )}
      {movementType !== 'none' && (
        <Typography variant="body2" color="info.main">
          Movement: {movementType.replace(/_/g, ' ')}
        </Typography>
      )}
      {chaseType !== 'off' && (
        <Typography variant="body2" color="success.main">
          Chase: {chaseType.replace(/_/g, ' ')}
        </Typography>
      )}
    </Box>
  );
}

// Holds its own rows and timer, so the eight refreshes a second redraw this
// table and not the page it sits in.
function BeamDebugOverlay({ buffer }: { buffer: MutableRefObject<Record<number, BeamDebugSnapshot>> }) {
  const [rows, setRows] = useState<BeamDebugSnapshot[]>([]);

  useEffect(() => {
    const timer = window.setInterval(() => {
      setRows(Object.values(buffer.current).sort((a, b) => a.fixtureId - b.fixtureId));
    }, 120);

    return () => window.clearInterval(timer);
  }, [buffer]);

  return (
    <Card sx={{ mt: 2, maxHeight: 220, overflow: 'auto' }}>
      <CardContent sx={{ py: 1.25 }}>
        <Typography variant="subtitle2" sx={{ mb: 1 }}>
          Beam Debug Overlay (movement + logical strobe/zoom mapping)
        </Typography>
        {rows.length === 0 ? (
          <Typography variant="caption" color="text.secondary">
            Waiting for moving-head fixture updates...
          </Typography>
        ) : (
          <Box sx={{ display: 'grid', gap: 0.3, fontFamily: 'monospace' }}>
            {rows.map((row) => (
              <Typography key={row.fixtureId} variant="caption" component="div">
                {String(row.fixtureLabel ?? `Fixture ${row.fixtureId}`).padEnd(18, ' ')} | tgt P/T {fmt(row.targetPanDeg)}°/{fmt(row.targetTiltDeg)}°
                {' '}| cur P/T {fmt(row.currentPanDeg)}°/{fmt(row.currentTiltDeg)}°
                {' '}| vel P/T {fmt(row.panVelocityDegPerSec)}/{fmt(row.tiltVelocityDegPerSec)} °/s
                {' '}| conf {fmt((row.signalConfidence ?? 0) * 100, 0)}%
                {' '}| strobe {fmt(row.strobeLogical, 2)} ({row.strobeSource} {row.strobeChannelIndex ? `ch${row.strobeChannelIndex}=${row.strobeChannelValue}` : 'no-channel'})
                {' '}| zoom {fmt(row.zoomLogical, 2)} ({row.zoomSource} {row.zoomChannelIndex ? `ch${row.zoomChannelIndex}=${row.zoomChannelValue}` : `dmx=${row.zoomChannelValue}`})
                {' '}| out I {fmt(row.finalIntensity, 2)} angle {fmt(row.finalSpotAngleDeg)}°
                {' '}| shutter {row.shutter} | src {row.motionSource}
                {' '}| {row.hold ? 'HOLD' : 'TRACK'}
                {row.capabilityWarnings.length > 0 ? ` | WARN: ${row.capabilityWarnings.join(', ')}` : ''}
              </Typography>
            ))}
          </Box>
        )}
      </CardContent>
    </Card>
  );
}

// ============================================================================
// MAIN EXPORT COMPONENT
// ============================================================================

// How the live view finds the rig the engine is running.
const engineRigApis: EngineRigApis<Rig> = {
  getStatus: effectsApi.getStatus,
  getPatchedRig: rigsApi.get,
  getDemoRig: demoApi.getRig,
};

export default function RigVisualizer() {
  const { id } = useParams<{ id: string }>();
  const navigate = useNavigate();
  const [rig, setRig] = useState<Rig | null>(null);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const beamDebugBuffer = useRef<Record<number, BeamDebugSnapshot>>({});
  const [cameraMode, setCameraMode] = useState<CameraMode>('iso');
  const [qualityMode, setQualityMode] = useState<QualityMode>('balanced');
  // The room, DJ and crowd. Off leaves the bare rig for inspection.
  const [showVenue, setShowVenue] = useState(true);
  // Fixture ID labels. Until the operator chooses, they follow the venue: off
  // in the club view, on for the bare rig, where they are what you came for.
  const [labelChoice, setLabelChoice] = useState<boolean | null>(null);
  const showLabels = labelChoice ?? !showVenue;
  // Beat and section for the crowd. A ref, so a message re-renders nothing.
  const beatClock = useRef<BeatClock>(createBeatClock());
  // The frames the engine outputs, as they arrive. A ref for the same reason;
  // the fixtures read it in the frame loop. Read-only: nothing here sends DMX.
  const outputFeed = useRef<OutputFeed>(createOutputFeed());
  // The beam debug table. Off, no fixture writes a row for it.
  const [showDebug, setShowDebug] = useState(false);
  // "Pillars block beams" (slice 46): on until the operator turns it off. The
  // fixtures write which beams a pillar stops into the ref; the readout polls it.
  const [pillarsBlock, setPillarsBlock] = useState(true);
  const pillarBlocked = useRef<Set<number>>(new Set());
  const isDemo = !id; // No rig ID = demo mode
  // The rig's stage plot, on the floor once it is calibrated (docs/STAGE_PLOT.md). The demo rig has none to ask for.
  const stagePlot = useStagePlot3d(isDemo ? null : Number(id), rig?.stage_width ?? 10, rig?.stage_depth ?? 8);
  // The focus presets' targets, marked when the operator asks (docs/FOCUS_PRESETS.md). The demo rig has no room to aim in.
  const focusTargets = useFocusTargets3d(isDemo ? null : Number(id));
  // The applied scan as it looks, when the operator asks (docs/ROOM_SCAN.md, slice 38). Fetched on first use.
  const scanLook = useScannedRoom(isDemo ? null : rig?.id, rig?.room_mesh_info);
  const [demoPresets, setDemoPresets] = useState<DemoPresetSummary[]>([]);
  const [demoPresetError, setDemoPresetError] = useState<string | null>(null);

  // Connect to WebSocket for real-time DMX data
  useEffect(() => {
    // The store's actions, read once. Calling useDMXStore() here to get them
    // subscribed this whole page to every store change, so each of the 45
    // messages a second re-rendered the header, the dropdowns and the debug
    // table, and the 3D view was left a few frames a second.
    const {
      setUniverse,
      setFixtureStates,
      setEffectsInfo,
      setGenre,
      setSection,
      setActiveEffects,
      setKeyLightingZones,
      setEmotionVector,
      setBeatPhrase,
    } = useDMXStore.getState();

    const handleAnalysis = (data: any) => {
      const msg = data as any;
      ingestAnalysis(beatClock.current, msg, performance.now());
      if (msg.lighting) {
        const l = msg.lighting;
        ingestOutput(outputFeed.current, l, performance.now());
        if (l.dmx_frames) {
          Object.entries(l.dmx_frames).forEach(([universe, frame]) => {
            setUniverse(Number(universe) || 0, frame as number[]);
          });
        } else if (l.dmx_frame) {
          setUniverse(Number(l.dmx_universe) || 0, l.dmx_frame);
        }
        if (l.fixtures) setFixtureStates(l.fixtures);
        if (l.state) setEffectsInfo(l.state, l.movement || 'none', l.dimmer || 'none');
        if (l.genre) setGenre(l.genre);
        if (l.section) setSection(l.section, l.section_intensity ?? 0);
        if (l.pro_effects) setActiveEffects(l.pro_effects);
        if (l.key_zones) setKeyLightingZones(l.key_zones);
        if (l.emotion_vector) setEmotionVector(l.emotion_vector);
        if (l.beat_phrase !== undefined) setBeatPhrase(l.beat_phrase, l.beats_per_phrase ?? 4);
      }
    };

    audioWebSocket.on('analysis', handleAnalysis);
    audioWebSocket.connect().catch((err: any) => {
      console.warn('WebSocket connect failed, will retry:', err);
    });

    return () => {
      audioWebSocket.off('analysis', handleAnalysis);
    };
  }, []);

  useEffect(() => {
    if (id) {
      fetchRig(Number(id));
    } else {
      fetchDemoRig();
    }
  }, [id]);

  const fetchRig = async (rigId: number) => {
    setLoading(true);
    setLoadError(null);
    try {
      const data = await rigsApi.get(rigId);
      setRig(data);
    } catch (error) {
      console.error('Failed to fetch rig:', error);
      setLoadError('Failed to load rig data.');
    } finally {
      setLoading(false);
    }
  };

  const fetchDemoRig = async () => {
    setLoading(true);
    setLoadError(null);
    try {
      // Through the shared axios instance, which is what attaches the operator
      // token; a bare fetch() here 401s on a box that has a password set.
      // This view is sent state for the rig the engine runs, so that is the
      // rig it draws: the patched rig once one has been activated, and the
      // engine's demo rig until then.
      setRig(await fetchEngineRig(engineRigApis));
    } catch (error) {
      console.error('Failed to fetch demo rig:', error);
      setLoadError(`Failed to load demo rig: ${(error as any)?.message || 'unknown error'}`);
    } finally {
      setLoading(false);
    }
    demoApi.listPresets().then(setDemoPresets).catch(() => setDemoPresets([]));
  };

  // The demo rig drawn here follows the engine: this view is sent state for
  // whatever rig the engine runs, and that rig can change without this view
  // asking. A restarted backend boots on its default demo rig, whatever was
  // picked before; another tab or a script can put a different one on. So
  // when the link comes back after dropping, and whenever the status poll
  // names a demo rig other than the one drawn, the view asks which rig is
  // running and draws that. It never puts its old pick back on the engine;
  // changing what the engine drives is the operator's call.
  // `loading` stays out of it: that flag swaps the whole page for a line of
  // text, which would throw the canvas away on every blip in the link.
  // This one component serves the patched-rig route as well, so an answer
  // still on its way when the operator opens a patched rig is not drawn.
  const showingDemo = useRef(isDemo);
  showingDemo.current = isDemo;
  // Refs, not state: the listeners below outlive any one render.
  const drawnVenue = useRef<string | null>(null);
  drawnVenue.current = rig?.venue ?? null;
  const demoRigFollower = useMemo(
    () =>
      createDemoRigFollower<Rig>({
        source: {
          // Asked which rig the engine runs, the answer may be a patched rig.
          getRig: (preset) => (preset ? demoApi.getRig(preset) : fetchEngineRig(engineRigApis)),
          applyPreset: demoApi.applyPreset,
        },
        draw: (next) => {
          if (!showingDemo.current) return;
          setRig((drawn) => settleRig(drawn, next));
          setLoadError(null);
        },
      }),
    []
  );

  useEffect(() => {
    if (!isDemo) return;
    const stopLink = onLinkRestored(audioWebSocket, () => {
      void demoRigFollower.follow();
      // A page opened while the box was down has no list for the chooser.
      demoApi.listPresets().then(setDemoPresets).catch(() => {});
    });
    // Read straight from the store, not through a hook: it changes with every
    // analysis message and this page must not re-render for that.
    const stopPoll = onEngineOnAnotherRig(
      useHealthStore,
      () => drawnVenue.current,
      () => void demoRigFollower.follow()
    );
    return () => {
      stopLink();
      stopPoll();
    };
  }, [isDemo, demoRigFollower]);

  // Activate puts a rig on the running engine with no restart, from the rig
  // pages or another tab. The status poll's next reading carries a new rig
  // version, and the view draws again: on the live view, whichever rig the
  // engine now runs; on a patched rig's own page, that rig as it was just
  // applied, so an edit shows without a reload. Quietly, like the demo
  // follower: the canvas stays up and an unchanged rig is not rebuilt.
  const shownRigId = useRef<number | null>(null);
  shownRigId.current = id ? Number(id) : null;
  useEffect(() => {
    return onPatchedRigActivated(useHealthStore, (report) => {
      const pageRigId = shownRigId.current;
      if (pageRigId === null) {
        void demoRigFollower.follow();
        return;
      }
      if (livePatchedRigId(report) !== pageRigId) return;
      rigsApi
        .get(pageRigId)
        .then((next) => {
          if (shownRigId.current === pageRigId) setRig((drawn) => settleRig(drawn, next));
        })
        .catch(() => {
          // Keep what is drawn; the next activation asks again.
        });
    });
  }, [demoRigFollower]);

  // Put a different demo rig on the engine, then draw it.
  const changeDemoPreset = async (name: string) => {
    setDemoPresetError(null);
    try {
      await demoRigFollower.pick(name);
    } catch (error) {
      const detail = (error as any)?.response?.data?.detail;
      setDemoPresetError(typeof detail === 'string' ? detail : 'Could not switch the demo rig.');
    }
  };

  // --- Move fixtures mode (a rig stored in the database only) ---------------
  // Drag a fixture in the view, or nudge the selected one with the keys; each
  // move is saved through the position route, which confirms the position, so
  // the fixture stops being drawn as a guess. Stored positions only: no DMX.
  const [moveMode, setMoveMode] = useState(false);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [snapOn, setSnapOn] = useState(true);
  const [moveNotice, setMoveNotice] = useState<{ severity: 'success' | 'error' | 'info'; text: string } | null>(null);
  const rigRef = useRef<Rig | null>(null);
  rigRef.current = rig;
  // The newest save of each fixture. An older answer that lands late is dropped.
  const saveSeq = useRef<Record<number, number>>({});
  const saveChain = useRef<Record<number, Promise<unknown>>>({});

  useEffect(() => {
    setMoveMode(false);
    setSelectedId(null);
    setMoveNotice(null);
  }, [id]);

  // Read the rig again without the loading flag, which would swap the page
  // for a line of text and throw the canvas away.
  const refreshRig = useCallback(async () => {
    if (!id) return;
    try {
      const data = await rigsApi.get(Number(id));
      if (rigRef.current && rigRef.current.id !== data.id) return;
      setRig(data);
    } catch {
      setMoveNotice({ severity: 'error', text: 'The rig could not be read again. Reload the page to see it as stored.' });
    }
  }, [id]);

  const moveFixture = useCallback(async (fixtureId: number, asked: Point3) => {
    const current = rigRef.current;
    const fixture = current?.fixtures?.find((item) => item.id === fixtureId);
    if (!id || !current || !fixture) return;
    // Slice 47: a drop or nudge into a pillar lands beside it, inside the walls
    // and the drag's own limits. Asked once per move, never in the frame loop.
    const pillarPlace = dropClearOfPillars(current, asked);
    const to: Point3 = { x: pillarPlace.x, y: asked.y, z: pillarPlace.z };
    const rigId = current.id;
    const label = fixture.name || `Fixture ${fixtureId}`;
    const before: Point3 = { x: fixture.position_x, y: fixture.position_y, z: fixture.position_z };
    const seq = (saveSeq.current[fixtureId] ?? 0) + 1;
    saveSeq.current[fixtureId] = seq;
    const newest = () => saveSeq.current[fixtureId] === seq && rigRef.current?.id === rigId;
    // Drawn where it was put straight away; the server's answer follows.
    setRig((drawn) => (drawn ? withFixturePosition(drawn, fixtureId, to) : drawn));
    try {
      // One fixture's saves go to the server one after another, in the order
      // they were made: a held nudge key must not leave an earlier position
      // stored after a later one.
      const earlier = saveChain.current[fixtureId] ?? Promise.resolve();
      const request = earlier.catch(() => undefined).then(() => rigsApi.setFixturePosition(rigId, fixtureId, to));
      saveChain.current[fixtureId] = request;
      const saved = await request;
      if (!newest()) return;
      setRig((drawn) => (drawn ? withSavedFixture(drawn, saved) : drawn));
      setMoveNotice({
        severity: 'success',
        text: `${label} moved to ${positionText({
          x: saved.position_x, y: saved.position_y, z: saved.position_z,
        })}. Its position is confirmed.${dropPillarWords(pillarPlace)}`,
      });
    } catch (error) {
      if (!newest()) return;
      setRig((drawn) => (drawn ? withFixturePosition(drawn, fixtureId, before) : drawn));
      const detail = (error as any)?.response?.data?.detail;
      setMoveNotice({
        severity: 'error',
        text: typeof detail === 'string' && detail.trim()
          ? detail
          : `${label} could not be saved and was put back where it was.`,
      });
    }
  }, [id]);

  // Arrow keys move the selected fixture on the plan, Page Up and Page Down
  // change its height; Shift takes a metre at a time.
  useEffect(() => {
    if (!moveMode || selectedId === null) return undefined;
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      // Keys meant for a field, a dropdown, a menu or a dialog are theirs:
      // arrowing through the audio device list must not move a fixture.
      if (target?.closest?.(
        'input,textarea,select,[contenteditable="true"],[role="combobox"],[role="listbox"],[role="menu"],[role="dialog"]',
      )) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const current = rigRef.current;
      const fixture = current?.fixtures?.find((item) => item.id === selectedId);
      if (!current || !fixture) return;
      const next = nudgePosition(
        { x: fixture.position_x, y: fixture.position_y, z: fixture.position_z },
        event.key,
        event.shiftKey,
        positionLimits(current),
      );
      if (!next) return;
      event.preventDefault();
      void moveFixture(selectedId, next);
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [moveMode, selectedId, moveFixture]);

  const sceneMove = useMemo(
    () => (moveMode && !isDemo
      ? {
          selectedId,
          snap: snapOn,
          onSelect: setSelectedId,
          onMove: (fixtureId: number, to: Point3) => { void moveFixture(fixtureId, to); },
        }
      : null),
    [moveMode, isDemo, selectedId, snapOn, moveFixture]
  );
  const canSnap = useMemo(() => snapLines(rig?.room_shell).length > 0, [rig?.room_shell]);
  const pillarCount = useMemo(() => scanPillars(rig?.room_shell).length, [rig?.room_shell]);
  // Slice 49: the share of the crowd floor that cannot see the booth past the pillars, worked out
  // once per stored room (crowdSightline.ts), never in the frame loop. Read only.
  const crowdSightlineText = useMemo(() => {
    const sightline = crowdSightline(rig?.room_shell);
    return sightline ? crowdSightlineWords(sightline) : null;
  }, [rig?.room_shell]);

  if (loading) {
    return <Typography>Loading visualizer...</Typography>;
  }

  if (!rig) {
    return (
      <Box sx={{ p: 2 }}>
        <Typography color="error.main">
          {loadError || 'Rig not found'}
        </Typography>
      </Box>
    );
  }

  return (
    <Box sx={{ height: '100%', display: 'flex', flexDirection: 'column' }}>
      {/* Header */}
      <Box sx={{ display: 'flex', alignItems: 'center', mb: 1, gap: 2, flexWrap: 'wrap' }}>
        <IconButton onClick={() => navigate(isDemo ? '/' : `/rigs/${rig.id}`)}>
          <BackIcon />
        </IconButton>
        <Typography variant="h5">{rig.name}</Typography>
        {/* Hidden once a patched rig is drawn: a demo rig cannot go over it. */}
        {isDemo && rig.id === 0 && demoPresets.length > 0 && (
          <TextField
            select
            size="small"
            label="Demo rig"
            value={demoPresets.some((d) => d.name === rig.venue) ? rig.venue : ''}
            onChange={(event) => changeDemoPreset(event.target.value)}
            sx={{ minWidth: 190 }}
          >
            {demoPresets.map((preset) => (
              <MenuItem key={preset.name} value={preset.name}>
                {preset.display_name} ({preset.total_fixtures})
              </MenuItem>
            ))}
          </TextField>
        )}
        {demoPresetError && (
          <Typography variant="body2" color="error.main">{demoPresetError}</Typography>
        )}
        <ButtonGroup size="small" variant="outlined" sx={{ ml: 1 }}>
          <Button variant={cameraMode === 'iso' ? 'contained' : 'outlined'} onClick={() => setCameraMode('iso')}>Iso</Button>
          <Button variant={cameraMode === 'top' ? 'contained' : 'outlined'} onClick={() => setCameraMode('top')}>Top</Button>
          <Button variant={cameraMode === 'front' ? 'contained' : 'outlined'} onClick={() => setCameraMode('front')}>Front</Button>
          <Button variant={cameraMode === 'audience' ? 'contained' : 'outlined'} onClick={() => setCameraMode('audience')}>Audience</Button>
          <Button variant={cameraMode === 'dj' ? 'contained' : 'outlined'} onClick={() => setCameraMode('dj')}>DJ</Button>
          <Button variant={cameraMode === 'floor' ? 'contained' : 'outlined'} onClick={() => setCameraMode('floor')}>Floor</Button>
        </ButtonGroup>
        <ButtonGroup size="small" variant="outlined">
          <Button variant={qualityMode === 'performance' ? 'contained' : 'outlined'} onClick={() => setQualityMode('performance')}>Perf</Button>
          <Button variant={qualityMode === 'balanced' ? 'contained' : 'outlined'} onClick={() => setQualityMode('balanced')}>Balanced</Button>
          <Button variant={qualityMode === 'ultra' ? 'contained' : 'outlined'} onClick={() => setQualityMode('ultra')}>Ultra</Button>
        </ButtonGroup>
        <ButtonGroup size="small" variant="outlined">
          <Tooltip describeChild title="Show the club room, DJ and crowd. Off leaves the bare rig.">
            <Button
              variant={showVenue ? 'contained' : 'outlined'}
              aria-pressed={showVenue}
              onClick={() => setShowVenue((on) => !on)}
            >
              Venue
            </Button>
          </Tooltip>
          <Tooltip describeChild title="Show each fixture's ID">
            <Button
              variant={showLabels ? 'contained' : 'outlined'}
              aria-pressed={showLabels}
              onClick={() => setLabelChoice(!showLabels)}
            >
              IDs
            </Button>
          </Tooltip>
          <Tooltip describeChild title="Show the beam debug table: what each fixture is sent and how it is drawn">
            <Button
              variant={showDebug ? 'contained' : 'outlined'}
              aria-pressed={showDebug}
              onClick={() => setShowDebug((on) => !on)}
            >
              Debug
            </Button>
          </Tooltip>
        </ButtonGroup>
        <StagePlot3dToggle status={stagePlot.status} on={stagePlot.on} onChange={stagePlot.setOn} />
        <FocusTargets3dToggle available={focusTargets.available} on={focusTargets.on} onChange={focusTargets.setOn} />
        <ScannedRoomToggle
          available={scanLook.available}
          on={scanLook.on}
          onChange={scanLook.setOn}
          status={scanLook.status}
          opacity={scanLook.opacity}
          onOpacity={scanLook.setOpacity}
          points={scanLook.points}
          pointSize={scanLook.pointSize}
          onPointSize={scanLook.setPointSize}
        />
        <PillarBeamsToggle
          pillarCount={pillarCount}
          venueShown={showVenue}
          on={pillarsBlock}
          onChange={setPillarsBlock}
          blocked={pillarBlocked}
          sightline={crowdSightlineText}
        />
        {/* The rig on screen, written out for a desk or a visualiser. */}
        {isDemo ? (
          rig.venue && demoPresets.some((d) => d.name === rig.venue) && (
            <ConsoleExportButton target={{ preset: rig.venue }} />
          )
        ) : (
          <ConsoleExportButton target={{ rigId: rig.id }} />
        )}
        {!isDemo && (
          <ButtonGroup size="small" variant="outlined">
            <Tooltip
              describeChild
              title="Drag a fixture to where it really is. Shift-drag changes its height. Saving confirms the position."
            >
              <Button
                variant={moveMode ? 'contained' : 'outlined'}
                aria-pressed={moveMode}
                onClick={() => setMoveMode((on) => !on)}
              >
                Move fixtures
              </Button>
            </Tooltip>
            {moveMode && canSnap && (
              <Tooltip
                describeChild
                title="Snap a dragged fixture to the nearest scanned truss line or stage edge. Hold Alt to let go of it for one drag."
              >
                <Button
                  variant={snapOn ? 'contained' : 'outlined'}
                  aria-pressed={snapOn}
                  onClick={() => setSnapOn((on) => !on)}
                >
                  Snap
                </Button>
              </Tooltip>
            )}
          </ButtonGroup>
        )}
        {!isDemo && (
          <RoomScanUndoButton
            rigId={rig.id}
            moves={undoCount(rig)}
            slides={undoSlideCount(rig)}
            size="small"
            onDone={(result) => {
              setMoveNotice({ severity: result.skipped > 0 ? 'info' : 'success', text: undoResultText(result) });
              void refreshRig();
            }}
          />
        )}
      </Box>

      {moveNotice && (
        <Alert severity={moveNotice.severity} onClose={() => setMoveNotice(null)} sx={{ mb: 1, py: 0 }}>
          {moveNotice.text}
        </Alert>
      )}

      {/* Audio Device Chooser */}
      <Box sx={{ mb: 1, display: 'flex', alignItems: 'center', gap: 2, flexWrap: 'wrap' }}>
        <AudioDeviceChooser />
        <FeedReadout
          feed={outputFeed}
          guessCount={(rig.fixtures || []).filter(isPositionUnconfirmed).length}
        />
        <SectionReadout />
      </Box>

      {/* 3D Canvas */}
      <Box sx={{ flexGrow: 1, bgcolor: '#000', borderRadius: 2, overflow: 'hidden' }}>
        <Canvas
          shadows
          gl={{
            antialias: true,
            toneMapping: THREE.ACESFilmicToneMapping,
            toneMappingExposure: qualityMode === 'ultra' ? 1.32 : 1.2,
          }}
          dpr={qualityMode === 'ultra' ? [1.2, 2] : qualityMode === 'performance' ? [1, 1.2] : [1, 1.5]}
        >
          <Scene
            rig={rig}
            debugBuffer={beamDebugBuffer}
            cameraMode={cameraMode}
            qualityMode={qualityMode}
            showVenue={showVenue}
            showLabels={showLabels}
            beatClock={beatClock}
            feed={outputFeed}
            debug={showDebug}
            move={sceneMove}
            stagePlot={stagePlot.floor}
            focusTargets={focusTargets.markers}
            scanLook={scanLook.model}
            scanLookOpacity={scanLook.opacityRef}
            scanLookPointSize={scanLook.pointSizeRef}
            pillarsBlock={pillarsBlock}
            pillarBlocked={pillarBlocked}
          />
        </Canvas>
      </Box>

      {/* Beam debug overlay to separate control jitter from render jitter */}
      {showDebug && <BeamDebugOverlay buffer={beamDebugBuffer} />}

      {/* Info Panel */}
      <Card sx={{ mt: 2 }}>
        <CardContent sx={{ py: 1 }}>
          <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
            <Typography variant="body2">
              Stage: {rig.stage_width}m x {rig.stage_depth}m x {rig.stage_height}m |
              Fixtures: {rig.fixtures?.length || 0} |
              {moveMode
                ? 'Drag a fixture to move it along the floor plan, Shift-drag for height, Alt to skip the snap, Esc to cancel. '
                  + 'Arrow keys and Page Up/Down nudge the selected fixture (Shift: 1 m).'
                : 'Use mouse to rotate, scroll to zoom, right-click to pan'}
            </Typography>
            <EffectsReadout />
          </Box>
        </CardContent>
      </Card>
    </Box>
  );
}
