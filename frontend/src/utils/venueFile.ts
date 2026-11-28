// What a loaded venue file brought in, in words for the import summary (docs/VENUE_FILE.md).
import type {
  VenueAudioInput,
  VenueFileImportResult,
  VenueOutputTarget,
  VenueSettingsApplyResult,
  VenueSettingsToApply,
} from '../services/api';

const plural = (n: number, one: string, many = `${one}s`) => `${n} ${n === 1 ? one : many}`;

export interface VenueFileSummaryText {
  headline: string;
  lines: string[];
  /** One line per fixture left out or loaded with a problem; empty when there are none. */
  problems: string[];
}

export function venueFileSummary(result: VenueFileImportResult): VenueFileSummaryText {
  const lines = [
    `${result.fixtures_imported} of ${plural(result.fixtures_in_file, 'fixture')} loaded`,
    plural(result.groups, 'group'),
    plural(result.focus_targets, 'focus point'),
    result.room_shell ? 'Room loaded' : 'No room in the file',
    result.stage_plot
      ? `Stage plot loaded${result.stage_plot_calibrated ? ', calibrated' : ', not calibrated'}`
      : 'No stage plot in the file',
  ];
  // Older servers do not send it; say nothing then.
  if (result.profiles_added > 0) {
    const names = result.profiles_added_names ?? [];
    lines.splice(
      1,
      0,
      `${plural(result.profiles_added, 'fixture profile')} added to this library${names.length ? `: ${names.join(', ')}` : ''}`,
    );
  }
  if (result.renamed) {
    lines.unshift(`Saved as "${result.rig_name}": a rig named "${result.name_in_file}" already exists`);
  }
  const problems = [
    ...result.skipped.map((s) => `Not loaded: ${s.name}: ${s.reason}`),
    ...result.warnings.map((w) => `${w.name}: ${w.warning}`),
  ];
  return { headline: result.rig_name, lines, problems };
}

export function describeOutputTarget(target: VenueOutputTarget): string {
  const universes = `${target.universes.length === 1 ? 'universe' : 'universes'} ${target.universes.join(', ')}`;
  const port = target.port === 6454 ? '' : `:${target.port}`;
  return `Art-Net ${target.broadcast ? 'broadcast ' : ''}to ${target.ip_address}${port}, ${universes}`;
}

export function describeAudioInput(audio: VenueAudioInput): string {
  return audio.hostapi ? `${audio.device_name} (${audio.hostapi})` : audio.device_name;
}

export interface VenueFileSettingsText {
  /** What the file suggests, next to this PC's own value. */
  lines: string[];
  /** Settings the file holds that will not be applied, and why. */
  notes: string[];
  /** What Apply sends: only settings that differ from this PC's and can be used here. Null: nothing to apply. */
  toApply: VenueSettingsToApply | null;
}

/** The file's output target and audio input, for the opt-in under the load summary. */
export function venueFileSettings(result: VenueFileImportResult): VenueFileSettingsText {
  const suggested = result.suggested_settings ?? {};
  const lines: string[] = [];
  const notes = (result.settings_ignored ?? []).map(
    (i) => `${SETTING_NAMES[i.setting] ?? i.setting} in the file not used: ${i.reason}`,
  );
  const toApply: VenueSettingsToApply = {};

  const target = suggested.output_target;
  if (target) {
    const here = target.current ? describeOutputTarget(target.current) : 'none set';
    if (target.same_as_current) {
      lines.push(`Output target: ${describeOutputTarget(target)}, same as this PC`);
    } else {
      lines.push(`Output target in the file: ${describeOutputTarget(target)} (this PC: ${here})`);
      const { protocol, ip_address, port, broadcast, net, subnet, universes } = target;
      toApply.output_target = { protocol, ip_address, port, broadcast, net, subnet, universes };
      if (target.output_is_on) {
        notes.push('Output is on: the output target can only be applied while output is off');
      }
    }
  }

  const audio = suggested.audio_input;
  if (audio) {
    const here = audio.current ? describeAudioInput(audio.current) : 'none chosen';
    if (!audio.found_on_this_pc) {
      lines.push(`Audio input in the file: ${describeAudioInput(audio)}`);
      notes.push(`Audio input ${audio.device_name}: ${audio.note ?? 'device not found on this PC, kept the current one'}`);
    } else if (audio.same_as_current) {
      lines.push(`Audio input: ${describeAudioInput(audio)}, same as this PC`);
    } else {
      lines.push(`Audio input in the file: ${describeAudioInput(audio)} (this PC: ${here})`);
      toApply.audio_input = { device_name: audio.device_name, hostapi: audio.hostapi };
    }
  }

  return { lines, notes, toApply: Object.keys(toApply).length ? toApply : null };
}

const SETTING_NAMES: Record<string, string> = {
  output_target: 'Output target',
  audio_input: 'Audio input',
  settings: 'The settings section',
};

/** What Apply did, one line per setting. */
export function venueSettingsApplied(result: VenueSettingsApplyResult): string[] {
  const lines: string[] = [];
  const target = result.output_target;
  if (target) {
    lines.push(target.applied ? 'Output target applied (output stays off)' : `Output target not applied: ${target.reason}`);
  }
  const audio = result.audio_input;
  if (audio) {
    lines.push(
      audio.applied
        ? `Audio input set to ${audio.device_name}${audio.capture_running ? '; capture keeps its current device until it is started again' : ''}`
        : `Audio input not applied: ${audio.reason}`,
    );
  }
  for (const i of result.ignored ?? []) {
    lines.push(`${SETTING_NAMES[i.setting] ?? i.setting} not applied: ${i.reason}`);
  }
  return lines;
}
