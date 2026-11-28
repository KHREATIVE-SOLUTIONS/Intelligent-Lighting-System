// What a loaded venue file brought in, in words for the import summary (docs/VENUE_FILE.md).
import type { VenueFileImportResult } from '../services/api';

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
