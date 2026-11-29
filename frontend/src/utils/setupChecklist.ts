import type { EffectsStatus } from '../services/api';
import type { HealthReading } from './showHealth';

// The four things that must be true before the box can run a night on its
// own. Kept free of React so the wording and order can be tested.

export type StepState = 'done' | 'todo' | 'warn';

export interface SetupStep {
  key: 'rig' | 'dmx' | 'audio' | 'autopilot';
  title: string;
  state: StepState;
  detail: string;
  // Where to go to fix it; absent when the fix is on this page or off-screen.
  link?: { to: string; label: string };
  // An optional next check, shown whatever the state. Never gates "ready".
  extra?: { to: string; label: string; hint: string; actions?: Array<{ key: string; to: string; label: string }> };
}

export interface ActiveRigSummary {
  id: number;
  name: string;
}

export function buildSetupSteps(input: {
  effects: EffectsStatus | null;
  activeRig: ActiveRigSummary | null;
  dmx: HealthReading;
  audio: HealthReading;
  // From the box's health report; absent on boxes that do not send it.
  database?: string | null;
}): SetupStep[] {
  const { effects, activeRig, dmx, audio, database = null } = input;
  return [rigStep(effects, activeRig, database), dmxStep(dmx), audioStep(audio), autopilotStep(effects)];
}

function rigStep(
  effects: EffectsStatus | null,
  activeRig: ActiveRigSummary | null,
  database: string | null
): SetupStep {
  const title = 'Venue rig';
  // Without the database the engine cannot load any patched rig, so pointing
  // the tech at the rig wizard would only lose their work.
  if (database === 'unavailable') {
    return {
      key: 'rig',
      title,
      state: 'todo',
      detail: 'The box started without its database, so the venue rig cannot load. Restart the box.',
    };
  }
  if (!effects) {
    return { key: 'rig', title, state: 'warn', detail: 'Cannot tell which rig the engine is running.' };
  }
  if (effects.live_rig_demo) {
    if (activeRig) {
      return {
        key: 'rig',
        title,
        state: 'warn',
        detail: `"${activeRig.name}" is marked active, but the engine is still running the demo rig. Press Apply to show on the Rigs page to load it.`,
        link: { to: '/rigs', label: 'Rigs' },
      };
    }
    return {
      key: 'rig',
      title,
      state: 'todo',
      detail: 'Running the built-in demo rig. Build or import this venue’s rig.',
      link: { to: '/rigs/new/wizard', label: 'Set up rig' },
    };
  }
  // Activate puts a rig on the engine at once, so the two only part when the
  // active rig could not go live (it has no fixtures yet). Say so instead of
  // letting the patch look wrong, and say where the fix is.
  if (activeRig && effects.live_rig_id != null && activeRig.id !== effects.live_rig_id) {
    return {
      key: 'rig',
      title,
      state: 'warn',
      detail: `"${activeRig.name}" is marked active, but the engine is running "${effects.live_rig_name}". Press Apply to show on the Rigs page to switch.`,
      link: { to: '/rigs', label: 'Rigs' },
    };
  }
  const count = effects.live_rig_fixtures ?? 0;
  const rigId = effects.live_rig_id ?? activeRig?.id ?? null;
  return {
    key: 'rig',
    title,
    state: 'done',
    detail: `${effects.live_rig_name ?? 'Active rig'}, ${count} fixture${count === 1 ? '' : 's'}.`,
    link: { to: '/rigs', label: 'Rigs' },
    ...(rigId != null
      ? {
          extra: {
            to: `/rigs/${rigId}/builder`,
            label: 'Function walk',
            hint: 'New venue? Walk the lights through their functions to catch a DMX mode that does not match the unit. A group or the whole rig goes step by step, all lights at once.',
            actions: [
              { key: 'walk-group', to: `/rigs/${rigId}/builder?walk=group`, label: 'Walk group' },
              { key: 'walk-rig', to: `/rigs/${rigId}/builder?walk=rig`, label: 'Walk whole rig' },
            ],
          },
        }
      : {}),
  };
}

function dmxStep(dmx: HealthReading): SetupStep {
  return {
    key: 'dmx',
    title: 'Light output',
    state: dmx.level === 'ok' ? 'done' : dmx.level === 'warn' ? 'warn' : 'todo',
    detail: dmx.detail,
  };
}

function audioStep(audio: HealthReading): SetupStep {
  return {
    key: 'audio',
    title: 'Audio feed',
    state: audio.level === 'ok' ? 'done' : audio.level === 'warn' ? 'warn' : 'todo',
    detail: audio.level === 'ok' ? audio.detail : `${audio.detail} Pick the desk feed under Audio input.`,
  };
}

function autopilotStep(effects: EffectsStatus | null): SetupStep {
  const title = 'Autopilot';
  if (!effects) {
    return { key: 'autopilot', title, state: 'warn', detail: 'Cannot reach the effects engine.' };
  }
  if (!effects.running) {
    return { key: 'autopilot', title, state: 'todo', detail: 'The effects engine is stopped.' };
  }
  if (!effects.auto_mode) {
    return { key: 'autopilot', title, state: 'warn', detail: 'In manual. Tap Manual at the top to hand back to the autopilot.' };
  }
  return { key: 'autopilot', title, state: 'done', detail: 'Following the music.' };
}

export const isReadyForShow = (steps: SetupStep[]) => steps.every((s) => s.state === 'done');
