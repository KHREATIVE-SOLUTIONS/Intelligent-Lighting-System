import axios from 'axios';
import { useAuthStore } from '../stores/authStore';
import type {
  Show,
  ShowCreate,
  ShowUpdate,
  Track,
  TrackCreate,
  Cue,
  CueCreate,
  Rig,
  RigCreate,
  RigFixture,
  RigFixtureCreate,
  Fixture,
  AudioAnalysis,
  PaginatedResponse,
  PatchConflict,
  RigTemplate,
  RigTemplateCreate,
  VenuePreset,
  WizardData,
  Genre,
  ProLightingState,
} from '../types';
import type { BoxHealthPayload, DmxStatusPayload } from '../utils/showHealth';
import {
  consoleExportPath,
  consoleSummaryPath,
  fallbackFilename,
  filenameFromDisposition,
} from '../utils/consoleExport';
import type {
  ConsoleExportKind,
  ConsoleExportSummary,
  ConsoleExportTarget,
} from '../utils/consoleExport';
import {
  fixturePositionPath, roomOutlineCornerPath, roomOutlineCornersPath, roomOutlinePath, roomScanCarryOverAllPath, roomScanCarryOverPath,
  roomScanParams, roomScanPath, roomScanUndoPath, roomShellItemPath, roomShellListPath, roomShellPath, roomShellUndoPath,
} from '../utils/roomScan';
import type { OutlineAnswer, OutlineChanges, OutlineRead } from '../utils/roomWallsEdit';
import {
  autoGroupsPath, handoffPackPath, patchSheetPath, readdressPath, readinessPath, setModesPath, undoFixPath,
} from '../utils/readiness';
import type {
  AutoGroupsResult, ReaddressResult, ReadinessReport, SetModesResult, UndoFixResult,
} from '../utils/readiness';
// Types only: the module itself reads the 3D view's checks, which this file has no use for.
import type {
  ShellEditUndone, ShellItemAdd, ShellItemAdded, ShellItemChanges, ShellItemDeleted, ShellItemEdited, ShellItemKind,
} from '../utils/roomShellEdit';
import type {
  RoomScanCarriedAll, RoomScanCarriedOver, RoomScanCarryOver, RoomScanOptions, RoomScanPreview, RoomScanUndoResult, RoomShellRemoved,
} from '../utils/roomScan';
import type {
  SetupCheckFixture,
  SetupCheckListing,
  SetupCheckName,
  SetupCheckState,
} from '../utils/fixtureSetupChecks';

const API_BASE_URL = '/api';

const api = axios.create({
  baseURL: API_BASE_URL,
  headers: {
    'Content-Type': 'application/json',
  },
});

api.interceptors.request.use((config) => {
  const token = useAuthStore.getState().token;
  if (token) {
    config.headers.Authorization = `Bearer ${token}`;
  }
  return config;
});

// The box reissues the session token on an active session and returns it here.
// Dropping it would freeze the stored token's expiry at issue time, so a box in
// daily use would log the operator out 30 days later, mid-show.
const OPERATOR_TOKEN_HEADER = 'x-operator-token';

api.interceptors.response.use(
  (response) => {
    const reissued = response.headers?.[OPERATOR_TOKEN_HEADER];
    if (typeof reissued === 'string' && reissued) {
      useAuthStore.getState().setSession(reissued);
    }
    return response;
  },
  (error) => {
    const status = error?.response?.status;
    const url: string = error?.config?.url ?? '';
    // A 401 from the login/setup call is a wrong password, not an expired session.
    if (status === 401 && !url.startsWith('/auth/')) {
      useAuthStore.getState().clearSession();
    }
    return Promise.reject(error);
  }
);

// Auth API
export interface AuthStatus {
  configured: boolean;
  authenticated: boolean;
  // false when the backend runs with AUTH_ENABLED=false (dev mode)
  enabled: boolean;
}

interface TokenPayload {
  token?: string;
  access_token?: string;
}

const readToken = (data: TokenPayload | undefined): string | null =>
  data?.token ?? data?.access_token ?? null;

export const authApi = {
  getStatus: async (): Promise<AuthStatus> => {
    const response = await api.get('/auth/status');
    return {
      configured: Boolean(response.data?.configured),
      authenticated: Boolean(response.data?.authenticated),
      // Absent field defaults to enabled=true (older backends were always gated).
      enabled: response.data?.enabled !== false,
    };
  },

  login: async (password: string): Promise<string> => {
    const response = await api.post('/auth/login', { password });
    const token = readToken(response.data);
    if (!token) {
      throw new Error('The server accepted the password but sent no session token.');
    }
    return token;
  },

  setup: async (setupCode: string, password: string): Promise<string | null> => {
    const response = await api.post('/auth/setup', {
      setup_code: setupCode,
      password,
    });
    return readToken(response.data);
  },
};

// Shows API
export const showsApi = {
  list: async (page = 1, size = 20, search?: string): Promise<PaginatedResponse<Show>> => {
    const params = new URLSearchParams({ page: String(page), size: String(size) });
    if (search) params.append('search', search);
    const response = await api.get(`/shows/?${params}`);
    return response.data;
  },

  get: async (id: number): Promise<Show> => {
    const response = await api.get(`/shows/${id}`);
    return response.data;
  },

  create: async (data: ShowCreate): Promise<Show> => {
    const response = await api.post('/shows/', data);
    return response.data;
  },

  update: async (id: number, data: ShowUpdate): Promise<Show> => {
    const response = await api.put(`/shows/${id}`, data);
    return response.data;
  },

  delete: async (id: number): Promise<void> => {
    await api.delete(`/shows/${id}`);
  },

  duplicate: async (id: number, newName?: string): Promise<Show> => {
    const params = newName ? `?new_name=${encodeURIComponent(newName)}` : '';
    const response = await api.post(`/shows/${id}/duplicate${params}`);
    return response.data;
  },
};

// Tracks API
export const tracksApi = {
  list: async (showId: number): Promise<Track[]> => {
    const response = await api.get(`/shows/${showId}/tracks`);
    return response.data;
  },

  create: async (showId: number, data: TrackCreate): Promise<Track> => {
    const response = await api.post(`/shows/${showId}/tracks`, data);
    return response.data;
  },

  update: async (showId: number, trackId: number, data: Partial<TrackCreate>): Promise<Track> => {
    const response = await api.put(`/shows/${showId}/tracks/${trackId}`, data);
    return response.data;
  },

  delete: async (showId: number, trackId: number): Promise<void> => {
    await api.delete(`/shows/${showId}/tracks/${trackId}`);
  },
};

// Cues API
export const cuesApi = {
  list: async (showId: number, trackId?: number): Promise<Cue[]> => {
    const params = trackId ? `?track_id=${trackId}` : '';
    const response = await api.get(`/shows/${showId}/cues${params}`);
    return response.data;
  },

  create: async (showId: number, data: CueCreate): Promise<Cue> => {
    const response = await api.post(`/shows/${showId}/cues`, data);
    return response.data;
  },

  update: async (showId: number, cueId: number, data: Partial<CueCreate>): Promise<Cue> => {
    const response = await api.put(`/shows/${showId}/cues/${cueId}`, data);
    return response.data;
  },

  delete: async (showId: number, cueId: number): Promise<void> => {
    await api.delete(`/shows/${showId}/cues/${cueId}`);
  },
};

// Rigs API
export const rigsApi = {
  list: async (page = 1, size = 20, search?: string): Promise<PaginatedResponse<Rig>> => {
    const params = new URLSearchParams({ page: String(page), size: String(size) });
    if (search) params.append('search', search);
    const response = await api.get(`/rigs/?${params}`);
    return response.data;
  },

  get: async (id: number): Promise<Rig> => {
    const response = await api.get(`/rigs/${id}`);
    return response.data;
  },

  create: async (data: RigCreate): Promise<Rig> => {
    const response = await api.post('/rigs/', data);
    return response.data;
  },

  update: async (id: number, data: Partial<RigCreate>): Promise<Rig> => {
    const response = await api.put(`/rigs/${id}`, data);
    return response.data;
  },

  delete: async (id: number): Promise<void> => {
    await api.delete(`/rigs/${id}`);
  },

  // Puts the rig on the running show. `live` is false when the rig has no
  // fixtures to drive: it is marked active but the show keeps its rig.
  activate: async (id: number): Promise<Rig & { live?: boolean }> => {
    const response = await api.post(`/rigs/${id}/activate`);
    return response.data;
  },

  getFixtures: async (rigId: number): Promise<RigFixture[]> => {
    const response = await api.get(`/rigs/${rigId}/fixtures`);
    return response.data;
  },

  addFixture: async (rigId: number, data: RigFixtureCreate): Promise<RigFixture> => {
    const response = await api.post(`/rigs/${rigId}/fixtures`, data);
    return response.data;
  },

  updateFixture: async (
    rigId: number,
    fixtureId: number,
    data: Partial<RigFixtureCreate>
  ): Promise<RigFixture> => {
    const response = await api.put(`/rigs/${rigId}/fixtures/${fixtureId}`, data);
    return response.data;
  },

  /**
   * Stores where a person dragged a fixture in the 3D view. Unlike
   * updateFixture, this confirms the position: the fixture stops being an
   * unconfirmed guess. Leave `y` out to keep its height. The answer is the
   * fixture as stored, which the server may have held inside the room.
   */
  setFixturePosition: async (
    rigId: number,
    fixtureId: number,
    position: { x: number; z: number; y?: number },
  ): Promise<RigFixture> => {
    const response = await api.put(fixturePositionPath(rigId, fixtureId), {
      position_x: position.x,
      position_z: position.z,
      ...(position.y === undefined ? {} : { position_y: position.y }),
    });
    return response.data;
  },

  removeFixture: async (rigId: number, fixtureId: number): Promise<void> => {
    await api.delete(`/rigs/${rigId}/fixtures/${fixtureId}`);
  },

  getGroups: async (rigId: number): Promise<string[]> => {
    const response = await api.get(`/rigs/${rigId}/groups`);
    return response.data;
  },

  // Auto-patching
  autoPatch: async (rigId: number) => {
    const response = await api.post(`/rigs/${rigId}/auto-patch`);
    return response.data;
  },

  getConflicts: async (rigId: number): Promise<{ conflicts: PatchConflict[] }> => {
    const response = await api.get(`/rigs/${rigId}/patch-conflicts`);
    return response.data;
  },

  getNextAddress: async (rigId: number, universe = 0, channelCount = 16) => {
    const response = await api.get(`/rigs/${rigId}/next-address`, {
      params: { universe, channel_count: channelCount },
    });
    return response.data as { universe: number; address: number | null; channel_count: number };
  },

  // Fixture testing
  testFixture: async (rigId: number, fixtureId: number, testType = 'identify') => {
    const response = await api.post(
      `/rigs/${rigId}/fixtures/${fixtureId}/test`,
      null,
      { params: { test_type: testType } }
    );
    return response.data;
  },

  stopFixtureTest: async (rigId: number, fixtureId: number) => {
    const response = await api.post(`/rigs/${rigId}/fixtures/${fixtureId}/test/stop`);
    return response.data;
  },

  setFixtureChannels: async (rigId: number, fixtureId: number, values: Record<string, number>) => {
    const response = await api.post(`/rigs/${rigId}/fixtures/${fixtureId}/set-channels`, values);
    return response.data;
  },

  testAll: async (rigId: number) => {
    const response = await api.post(`/rigs/${rigId}/test-all`);
    return response.data;
  },

  stopTestAll: async (rigId: number) => {
    const response = await api.post(`/rigs/${rigId}/test-all/stop`);
    return response.data;
  },

  // Batch operations
  batchUpdateFixtures: async (rigId: number, fixtures: Array<Partial<RigFixtureCreate> & { id: number }>) => {
    const response = await api.put(`/rigs/${rigId}/fixtures/batch-update`, { fixtures });
    return response.data;
  },

  duplicateFixture: async (rigId: number, fixtureId: number) => {
    const response = await api.post(`/rigs/${rigId}/fixtures/duplicate/${fixtureId}`);
    return response.data;
  },

  /** Patch one or more fixtures by make and model, importing the profile if needed. */
  patchFromLibrary: async (rigId: number, request: LibraryPatchRequest): Promise<LibraryPatchResult> => {
    const response = await api.post(`/rigs/${rigId}/patch-from-library`, request);
    return response.data;
  },
};

// Fixture library catalog (offline Open Fixture Library + the local library)
export interface CatalogMode {
  id?: number;
  name: string;
  channel_count: number;
  features: string[];
  recommended: boolean;
}

export interface CatalogFixture {
  key: string;
  manufacturer_key: string | null;
  fixture_key: string | null;
  manufacturer: string;
  name: string;
  fixture_type: string;
  categories: string[];
  modes: CatalogMode[];
  recommended_mode: string | null;
  source: string;
  fixture_id: number | null;
  in_library: boolean;
}

export interface OfflineLibraryInfo {
  available: boolean;
  fixture_count: number;
  manufacturer_count: number;
  commit?: string | null;
  generated?: string | null;
}

export interface CatalogSearchResult {
  results: CatalogFixture[];
  offline_library: OfflineLibraryInfo;
}

export interface LibraryPatchRequest {
  library_key?: string;
  fixture_id?: number;
  mode_name?: string;
  quantity: number;
  universe: number;
  start_address?: number;
  group_name?: string;
  mounting_position?: string;
}

export interface LibraryPatchResult {
  rig_id: number;
  fixture: {
    id: number;
    manufacturer: string;
    model: string;
    fixture_type: string;
    imported: boolean;
  };
  mode: { id: number; name: string; channel_count: number; features: string[]; chosen_by: string };
  group_name: string | null;
  mounting_position: string;
  patched: Array<{
    id: number;
    name: string;
    fixture_number: number;
    universe: number;
    dmx_address: number;
    last_address: number;
  }>;
  applied_live: boolean;
  notes: string[];
}

// Flash-to-identify walkthrough API
export interface IdentifyStep {
  fixture_id: number;
  label: string;
  universe: number;
  dmx_address: number;
  position_x: number;
  position_y: number;
  position_z: number;
  /** False when the patch does not tell us how to light this fixture. */
  can_flash: boolean;
  blocked_reason: string | null;
  flashing: boolean;
  /** True while the position is a generated guess nobody has checked. */
  unconfirmed: boolean;
  group: string | null;
}

/** A row's life in locate mode; see rig_identify.py. */
export type IdentifyRowStage = 'ends' | 'fit_offer' | 'check' | 'each' | 'done';

export interface IdentifyRowFixture {
  fixture_id: number;
  label: string;
  position_x: number;
  position_y: number;
  position_z: number;
  unconfirmed: boolean;
  outcome: string | null;
}

export interface IdentifyRow {
  number: number;
  of: number;
  group: string;
  stage: IdentifyRowStage;
  can_fit: boolean;
  fit_blocked_reason: string | null;
  fitted: boolean;
  /** The row check is walking the light along the row right now. */
  running: boolean;
  direction: 'left_to_right' | 'address_order';
  step_seconds: number;
  /** One trim height for the row, or null while its lights differ. */
  height: number | null;
  /** In address order. */
  fixtures: IdentifyRowFixture[];
}

export interface IdentifyNotLocated {
  fixture_id: number;
  label: string;
  universe: number;
  dmx_address: number;
  group: string | null;
  unconfirmed: boolean;
  reason: string;
}

export interface IdentifyUnresponsive {
  fixture_id: number;
  label: string;
  universe: number;
  dmx_address: number;
  reason: string;
}

export interface IdentifySession {
  session_id: string;
  rig_id: number;
  rig_name: string;
  stage_width: number;
  stage_depth: number;
  total: number;
  step_number: number;
  complete: boolean;
  flash_level: number;
  current: IdentifyStep | null;
  placed: number;
  kept: number;
  no_response: number;
  unresponsive: IdentifyUnresponsive[];
  heartbeat_timeout_s: number;
  flash_max_s: number;
  /** 'unconfirmed' is locate mode: only the guessed positions, a row at a time. */
  mode: 'all' | 'unconfirmed';
  /** The row being located. `current` is null while its stage is fit_offer or check. */
  row: IdentifyRow | null;
  rows_total: number;
  confirmed: number;
  fitted: number;
  still_unconfirmed: number;
  /** Switched off, so never lit and never asked about. */
  not_located: IdentifyNotLocated[];
  not_located_count: number;
  mirror_offer: { fixtures: number } | null;
  mirrored: boolean;
}

const identifyPath = (rigId: number, sessionId?: string) =>
  sessionId ? `/rigs/${rigId}/identify/${sessionId}` : `/rigs/${rigId}/identify`;

export const identifyApi = {
  /** With `fixtureIds`, walks exactly those lights (the Readiness panel's Locate these). */
  start: async (rigId: number, only?: 'unconfirmed', fixtureIds?: number[]): Promise<IdentifySession> => {
    const body = fixtureIds && fixtureIds.length > 0 ? { fixture_ids: fixtureIds } : null;
    const response = await api.post(`${identifyPath(rigId)}/start`, body, {
      params: only ? { only } : undefined,
    });
    return response.data;
  },

  /** "It is where the plan shows it": accept the drawn position and move on. */
  confirm: async (
    rigId: number,
    sessionId: string,
    fixtureId?: number
  ): Promise<IdentifySession> => {
    const response = await api.post(
      `${identifyPath(rigId, sessionId)}/confirm`,
      null,
      { params: fixtureId === undefined ? undefined : { fixture_id: fixtureId } }
    );
    return response.data;
  },

  /** Space the lights between a row's two located ends, or decline and tap each. */
  fitRow: async (rigId: number, sessionId: string, accept: boolean): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/fit-row`, { accept });
    return response.data;
  },

  /** Whether the light was seen to run along the fitted row in order. */
  rowCheck: async (rigId: number, sessionId: string, passed: boolean): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/row-check`, { passed });
    return response.data;
  },

  /** One trim height, in metres, for the row being located. */
  rowHeight: async (rigId: number, sessionId: string, height: number): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/row-height`, { height });
    return response.data;
  },

  /** Flip the guesses that are left about the centre line, or dismiss the offer. */
  mirror: async (rigId: number, sessionId: string, accept: boolean): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/mirror`, { accept });
    return response.data;
  },

  get: async (rigId: number, sessionId: string): Promise<IdentifySession> => {
    const response = await api.get(identifyPath(rigId, sessionId));
    return response.data;
  },

  heartbeat: async (rigId: number, sessionId: string): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/heartbeat`);
    return response.data;
  },

  flash: async (
    rigId: number,
    sessionId: string,
    fixtureId?: number
  ): Promise<IdentifySession> => {
    const response = await api.post(
      `${identifyPath(rigId, sessionId)}/flash`,
      null,
      { params: fixtureId === undefined ? undefined : { fixture_id: fixtureId } }
    );
    return response.data;
  },

  /** Canonical stage coordinates: x across (0 centre), z depth (+z toward the audience). */
  recordPosition: async (
    rigId: number,
    sessionId: string,
    position: {
      position_x: number;
      position_z: number;
      position_y?: number;
      /** Which light this answer is about; the server refuses any other. */
      fixture_id?: number;
    }
  ): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/position`, position);
    return response.data;
  },

  skip: async (
    rigId: number,
    sessionId: string,
    reason?: string,
    fixtureId?: number
  ): Promise<IdentifySession> => {
    const response = await api.post(`${identifyPath(rigId, sessionId)}/skip`, {
      reason: reason ?? null,
      fixture_id: fixtureId ?? null,
    });
    return response.data;
  },

  keep: async (
    rigId: number,
    sessionId: string,
    fixtureId?: number
  ): Promise<IdentifySession> => {
    const response = await api.post(
      `${identifyPath(rigId, sessionId)}/advance`,
      null,
      { params: fixtureId === undefined ? undefined : { fixture_id: fixtureId } }
    );
    return response.data;
  },

  end: async (rigId: number, sessionId: string): Promise<void> => {
    await api.post(`${identifyPath(rigId, sessionId)}/end`);
  },

  /**
   * Release the rig from a tab that is going away. A normal request is abandoned
   * when the document unloads, which would leave a fixture latched at full until
   * the server's own watchdog fires.
   */
  endOnUnload: (rigId: number, sessionId: string): void => {
    const token = useAuthStore.getState().token;
    try {
      void fetch(`${API_BASE_URL}${identifyPath(rigId, sessionId)}/end`, {
        method: 'POST',
        keepalive: true,
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      });
    } catch {
      // The server watchdog is the guarantee; this is only the fast path.
    }
  },
};

// Per-fixture setup checks: light one fixture from the patch and record what
// the operator saw.
const setupCheckPath = (rigId: number, fixtureId?: number) =>
  fixtureId === undefined
    ? `/rigs/${rigId}/setup-check`
    : `/rigs/${rigId}/fixtures/${fixtureId}/setup-check`;

export const setupChecksApi = {
  /** Read-only: lights nothing. */
  list: async (rigId: number): Promise<SetupCheckListing> => {
    const response = await api.get(`/rigs/${rigId}/setup-checks`);
    return response.data;
  },

  /** Hold one look steadily on one fixture, with the rest of the room dark. */
  show: async (
    rigId: number,
    fixtureId: number,
    check: SetupCheckName,
    look: string
  ): Promise<SetupCheckState> => {
    const response = await api.post(`${setupCheckPath(rigId, fixtureId)}/show`, { check, look });
    return response.data;
  },

  heartbeat: async (rigId: number): Promise<SetupCheckState> => {
    const response = await api.post(`${setupCheckPath(rigId)}/heartbeat`);
    return response.data;
  },

  release: async (rigId: number): Promise<SetupCheckState> => {
    const response = await api.post(`${setupCheckPath(rigId)}/release`);
    return response.data;
  },

  /** `passed: null` forgets the answer. */
  recordResult: async (
    rigId: number,
    fixtureId: number,
    check: SetupCheckName,
    passed: boolean | null
  ): Promise<SetupCheckFixture> => {
    const response = await api.post(`${setupCheckPath(rigId, fixtureId)}/result`, { check, passed });
    return response.data;
  },

  /**
   * Release from a tab that is going away. A normal request is abandoned when
   * the document unloads, which would leave the fixture lit and the show off
   * the wire until the box's own timeout fires.
   */
  releaseOnUnload: (rigId: number): void => {
    const token = useAuthStore.getState().token;
    try {
      void fetch(`${API_BASE_URL}${setupCheckPath(rigId)}/release`, {
        method: 'POST',
        keepalive: true,
        headers: token ? { Authorization: `Bearer ${token}` } : undefined,
      });
    } catch {
      // The box's timeout is the guarantee; this is only the fast path.
    }
  },
};

// Fixtures API
export interface OnlineFixtureResult {
  manufacturer_key: string;
  fixture_key: string;
  manufacturer?: string;
  name?: string;
  categories?: string[];
}

export interface OnlineFixtureSearchResult {
  results: OnlineFixtureResult[];
  error?: string;
}

export interface GdtfImportResult {
  message: string;
  fixture_id: number;
  manufacturer?: string;
  model?: string;
  modes?: number;
  /** False when the GDTF ID was already in the library and nothing was written. */
  created?: boolean;
}

/**
 * OFL search results arrive either as flat "manufacturer/fixture" strings
 * (the shape of the upstream OFL API) or as pre-expanded objects.
 */
const normalizeOnlineFixture = (entry: unknown): OnlineFixtureResult[] => {
  const split = (combined: string): [string, string] => {
    const separator = combined.indexOf('/');
    if (separator <= 0) return ['', ''];
    return [combined.slice(0, separator), combined.slice(separator + 1)];
  };

  if (typeof entry === 'string') {
    const [manufacturerKey, fixtureKey] = split(entry);
    return manufacturerKey && fixtureKey
      ? [{ manufacturer_key: manufacturerKey, fixture_key: fixtureKey }]
      : [];
  }

  if (entry && typeof entry === 'object') {
    const raw = entry as Record<string, unknown>;
    const combined = typeof raw.source_id === 'string' ? raw.source_id : '';
    const [fallbackManufacturer, fallbackFixture] = split(combined);
    const manufacturerKey =
      (raw.manufacturer_key as string) || (raw.manufacturerKey as string) || fallbackManufacturer;
    const fixtureKey =
      (raw.fixture_key as string) || (raw.fixtureKey as string) || fallbackFixture;

    if (!manufacturerKey || !fixtureKey) return [];

    return [
      {
        manufacturer_key: manufacturerKey,
        fixture_key: fixtureKey,
        manufacturer: typeof raw.manufacturer === 'string' ? raw.manufacturer : undefined,
        name:
          typeof raw.name === 'string'
            ? raw.name
            : typeof raw.model === 'string'
              ? raw.model
              : undefined,
        categories: Array.isArray(raw.categories) ? (raw.categories as string[]) : undefined,
      },
    ];
  }

  return [];
};

export const fixturesApi = {
  list: async (
    page = 1,
    size = 20,
    search?: string,
    manufacturer?: string
  ): Promise<PaginatedResponse<Fixture>> => {
    const params = new URLSearchParams({ page: String(page), size: String(size) });
    if (search) params.append('search', search);
    if (manufacturer) params.append('manufacturer', manufacturer);
    const response = await api.get(`/fixtures/?${params}`);
    return response.data;
  },

  get: async (id: number): Promise<Fixture> => {
    const response = await api.get(`/fixtures/${id}`);
    return response.data;
  },

  getManufacturers: async (): Promise<string[]> => {
    const response = await api.get('/fixtures/manufacturers/list');
    return response.data;
  },

  getTypes: async (): Promise<string[]> => {
    const response = await api.get('/fixtures/types/list');
    return response.data;
  },

  // Library operations
  searchOnline: async (
    query: string,
    manufacturer?: string
  ): Promise<OnlineFixtureSearchResult> => {
    const params = new URLSearchParams({ query });
    if (manufacturer) params.append('manufacturer', manufacturer);
    const response = await api.get(`/fixtures/library/search?${params}`);
    const payload = response.data;
    const raw = Array.isArray(payload) ? payload : payload?.results;
    return {
      results: Array.isArray(raw) ? raw.flatMap(normalizeOnlineFixture) : [],
      error: typeof payload?.error === 'string' ? payload.error : undefined,
    };
  },

  searchCatalog: async (
    query: string,
    fixtureType?: string,
    limit = 30
  ): Promise<CatalogSearchResult> => {
    const params = new URLSearchParams({ q: query, limit: String(limit) });
    if (fixtureType) params.append('fixture_type', fixtureType);
    const response = await api.get(`/fixtures/library/catalog?${params}`);
    return response.data;
  },

  importFromLibrary: async (manufacturerKey: string, fixtureKey: string) => {
    const response = await api.post('/fixtures/library/import', null, {
      params: { manufacturer_key: manufacturerKey, fixture_key: fixtureKey },
    });
    return response.data;
  },

  importBulk: async (fixtures: Array<{ manufacturer_key: string; fixture_key: string }>) => {
    const response = await api.post('/fixtures/library/import-bulk', fixtures);
    return response.data;
  },

  getPopular: async (limit = 20, fixtureType?: string) => {
    const params = new URLSearchParams({ limit: String(limit) });
    if (fixtureType) params.append('fixture_type', fixtureType);
    const response = await api.get(`/fixtures/library/popular?${params}`);
    return response.data;
  },

  getOFLManufacturers: async () => {
    const response = await api.get('/fixtures/library/manufacturers');
    return response.data;
  },

  importGDTF: async (file: File): Promise<GdtfImportResult> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post('/fixtures/import/gdtf', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  create: async (data: Partial<Fixture>): Promise<Fixture> => {
    const response = await api.post('/fixtures/', data);
    return response.data;
  },

  update: async (id: number, data: Partial<Fixture>): Promise<Fixture> => {
    const response = await api.put(`/fixtures/${id}`, data);
    return response.data;
  },

  delete: async (id: number): Promise<void> => {
    await api.delete(`/fixtures/${id}`);
  },

  getChannelTemplates: async (fixtureType: string) => {
    const response = await api.get(`/fixtures/channel-templates/${fixtureType}`);
    return response.data;
  },
};

// Audio API
export interface AudioCaptureDevice {
  index: number;
  name: string;
  max_input_channels: number;
  max_output_channels: number;
  default_samplerate?: number;
  hostapi: string;
  is_loopback: boolean;
  is_input?: boolean;
  device_type?: string;
  platform?: string;
}

export interface AudioCaptureStatus {
  running: boolean;
  device_index: number | null;
  device_name: string | null;
  capture_method: string;
  available: boolean;
  platform?: string;
  chunk_count?: number;
  last_rms?: number;
  last_peak?: number;
  // The device last picked on the box, whichever browser picked it.
  remembered_device?: string | null;
  remembered_hostapi?: string | null;
}

export const audioApi = {
  getStatus: async (): Promise<{ status: string; sample_rate: number }> => {
    const response = await api.get('/audio/status');
    return response.data;
  },

  start: async (): Promise<void> => {
    await api.post('/audio/start');
  },

  stop: async (): Promise<void> => {
    await api.post('/audio/stop');
  },

  getCurrent: async (): Promise<AudioAnalysis> => {
    const response = await api.get('/audio/current');
    return response.data;
  },

  getCaptureDevices: async (): Promise<AudioCaptureDevice[]> => {
    const response = await api.get('/audio/capture/devices');
    return response.data.devices ?? [];
  },

  getCaptureStatus: async (): Promise<AudioCaptureStatus> => {
    const response = await api.get('/audio/capture/status');
    return response.data;
  },

  startCapture: async (deviceIndex: number): Promise<{ status: string; device?: string }> => {
    const response = await api.post('/audio/capture/start', null, {
      params: { device_index: deviceIndex },
    });
    return response.data;
  },

  stopCapture: async (): Promise<{ status: string }> => {
    const response = await api.post('/audio/capture/stop');
    return response.data;
  },
};

// Box health: the same report as /health, under /api so the browser can reach
// it. A degraded box answers 503 with the report in the body, which is exactly
// when the operator needs it, so 503 is not treated as a failure here.
export const healthApi = {
  get: async (): Promise<BoxHealthPayload> => {
    const response = await api.get('/health', {
      validateStatus: (status) => status === 200 || status === 503,
    });
    return response.data;
  },
};

// DMX API
export const dmxApi = {
  getStatus: async (): Promise<DmxStatusPayload & {
    universes?: number[];
    packets_sent?: number;
  }> => {
    const response = await api.get('/dmx/status');
    return response.data;
  },

  connect: async (): Promise<void> => {
    await api.post('/dmx/connect');
  },

  disconnect: async (): Promise<void> => {
    await api.post('/dmx/disconnect');
  },

  blackout: async (fadeTime = 0): Promise<void> => {
    await api.post('/dmx/blackout', { fade_time: fadeTime });
  },

  restore: async (fadeTime = 0): Promise<void> => {
    await api.post('/dmx/restore', null, { params: { fade_time: fadeTime } });
  },

  setChannel: async (universe: number, channel: number, value: number): Promise<void> => {
    await api.post('/dmx/channel', null, {
      params: { universe, channel, value },
    });
  },

  runTestPattern: async (universe: number, pattern: string): Promise<void> => {
    // The backend only accepts POST here; a GET came back 405.
    await api.post('/dmx/test/pattern', null, { params: { universe, pattern } });
  },

  stopTestPattern: async (): Promise<void> => {
    await api.post('/dmx/test/stop');
  },
};

// Wizard API
export const wizardApi = {
  getVenuePresets: async (): Promise<{ presets: VenuePreset[] }> => {
    const response = await api.get('/wizard/venue-presets');
    return response.data;
  },

  getVenueSuggestions: async (key: string) => {
    const response = await api.get(`/wizard/venue-presets/${key}/suggestions`);
    return response.data;
  },

  autoPlace: async (data: {
    stage_width: number;
    stage_depth: number;
    stage_height: number;
    fixtures: Array<{ fixture_id: number; count: number; group_name?: string }>;
  }) => {
    const response = await api.post('/wizard/auto-place', data);
    return response.data;
  },

  createRig: async (data: WizardData): Promise<Rig> => {
    const response = await api.post('/wizard/create-rig', data);
    return response.data;
  },
};

// Templates API
export interface AppliedTemplate {
  id: number;
  name: string;
  fixture_count: number;
  message: string;
}

export const templatesApi = {
  list: async (venueType?: string): Promise<{ items: RigTemplate[]; total: number }> => {
    const params = venueType ? `?venue_type=${venueType}` : '';
    const response = await api.get(`/templates/${params}`);
    return response.data;
  },

  get: async (id: number): Promise<RigTemplate> => {
    const response = await api.get(`/templates/${id}`);
    return response.data;
  },

  create: async (data: RigTemplateCreate): Promise<RigTemplate> => {
    const response = await api.post('/templates/', data);
    return response.data;
  },

  apply: async (
    id: number,
    data: { rig_name: string; venue?: string }
  ): Promise<AppliedTemplate> => {
    const response = await api.post(`/templates/${id}/apply`, null, {
      params: { rig_name: data.rig_name, venue: data.venue },
    });
    return response.data;
  },

  delete: async (id: number): Promise<void> => {
    await api.delete(`/templates/${id}`);
  },
};

// Effects Engine API
export interface EffectsStatus {
  running: boolean;
  auto_mode: boolean;
  current_state: string;
  bpm: number;
  palette: string;
  strobe_enabled: boolean;
  movement_enabled: boolean;
  dimmer_enabled: boolean;
  color_enabled: boolean;
  // The rig the engine is driving right now.
  live_rig_id?: number | null;
  live_rig_name?: string | null;
  live_rig_demo?: boolean;
  live_rig_fixtures?: number;
  // Changes each time the engine is given a rig, the same one again included.
  live_rig_version?: number;
}

export const effectsApi = {
  getStatus: async (): Promise<EffectsStatus> => {
    const response = await api.get('/effects/status');
    return response.data;
  },

  // Stop strobes and FX and drop back to a plain readable look.
  cleanStage: async () => {
    const response = await api.post('/effects/trigger/clean-stage');
    return response.data;
  },

  start: async () => {
    const response = await api.post('/effects/start');
    return response.data;
  },

  stop: async () => {
    const response = await api.post('/effects/stop');
    return response.data;
  },

  setAutoMode: async (enabled: boolean) => {
    const response = await api.post('/effects/auto-mode', { enabled });
    return response.data;
  },

  // Movement
  getMovementPatterns: async () => {
    const response = await api.get('/effects/movement/patterns');
    return response.data;
  },

  setMovement: async (pattern: string, baseLook?: string) => {
    const response = await api.post('/effects/movement', { pattern, base_look: baseLook });
    return response.data;
  },

  // Dimmer
  getDimmerEffects: async () => {
    const response = await api.get('/effects/dimmer/effects');
    return response.data;
  },

  setDimmer: async (effect: string, speed?: number) => {
    const response = await api.post('/effects/dimmer', { effect, speed });
    return response.data;
  },

  // Strobe
  getStrobeModes: async () => {
    const response = await api.get('/effects/strobe/modes');
    return response.data;
  },

  setStrobe: async (mode: string, frequency?: number) => {
    const response = await api.post('/effects/strobe', { mode, frequency });
    return response.data;
  },

  triggerStrobeBurst: async (duration = 2.0, frequency = 12.0) => {
    const response = await api.post('/effects/strobe/burst', null, {
      params: { duration, frequency },
    });
    return response.data;
  },

  // Color
  getColorPalettes: async () => {
    const response = await api.get('/effects/color/palettes');
    return response.data;
  },

  setColorPalette: async (palette: string) => {
    const response = await api.post('/effects/color/palette', { palette });
    return response.data;
  },

  // State
  getStates: async () => {
    const response = await api.get('/effects/states');
    return response.data;
  },

  forceState: async (state: string) => {
    const response = await api.post('/effects/state', { state });
    return response.data;
  },

  // Triggers
  triggerDrop: async () => {
    const response = await api.post('/effects/trigger/drop');
    return response.data;
  },

  triggerBuildup: async (duration = 4.0) => {
    const response = await api.post('/effects/trigger/buildup', null, {
      params: { duration },
    });
    return response.data;
  },

  triggerBlackout: async () => {
    const response = await api.post('/effects/trigger/blackout');
    return response.data;
  },

  triggerRestore: async () => {
    const response = await api.post('/effects/trigger/restore');
    return response.data;
  },

  // Presets
  getPresets: async () => {
    const response = await api.get('/effects/presets');
    return response.data;
  },

  loadPreset: async (presetName: string) => {
    const response = await api.post(`/effects/preset/${presetName}`);
    return response.data;
  },

  // Layer control
  setLayerEnabled: async (layer: 'movement' | 'dimmer' | 'strobe' | 'color', enabled: boolean) => {
    const response = await api.post(`/effects/layers/${layer}/${enabled}`);
    return response.data;
  },
};

// Genre night check: log the genre model's guesses at a gig and mark what is
// really playing, to score it before it is allowed to steer a show.
export interface GenreGuess {
  t: number;
  style: string;
  confidence: number;
  mood?: { label: string; valence: number; arousal: number } | null;
}

export interface GenreCheckReport {
  night?: string;
  guesses: number;
  judged: number;
  accuracy: number | null;
  confident_accuracy: number | null;
  show_accuracy: number | null;
  by_style: Record<string, { marked: number; right: number; accuracy: number | null }>;
  mistakes: Record<string, number>;
}

export interface GenreCheckStatus {
  active: boolean;
  night: string | null;
  steering: boolean;
  guesses: number;
  marks: number;
  last_guess: GenreGuess | null;
  current_mark: { t: number; style: string } | null;
  styles: string[];
  model_running: boolean;
  weights_present: boolean;
  report?: GenreCheckReport | null;
}

export const genreCheckApi = {
  status: async (): Promise<GenreCheckStatus> => {
    const response = await api.get('/genre-check/status');
    return response.data;
  },
  start: async (): Promise<GenreCheckStatus> => {
    const response = await api.post('/genre-check/start');
    return response.data;
  },
  stop: async (): Promise<GenreCheckStatus> => {
    const response = await api.post('/genre-check/stop');
    return response.data;
  },
  mark: async (style: string, sinceS = 0): Promise<GenreCheckStatus> => {
    const response = await api.post('/genre-check/mark', { style, since_s: sinceS });
    return response.data;
  },
};

// Professional Lighting API (effects/pro/*)
export interface MasterState {
  grand_master: number;
  blackout: boolean;
  output_master: number;
}

export const masterApi = {
  get: async (): Promise<MasterState> => {
    const response = await api.get('/effects/master');
    return response.data;
  },

  setGrandMaster: async (level: number): Promise<MasterState> => {
    const response = await api.post('/effects/master', { level });
    return response.data;
  },

  blackout: async (): Promise<void> => {
    await api.post('/effects/trigger/blackout');
  },

  restore: async (): Promise<void> => {
    await api.post('/effects/trigger/restore');
  },
};

/** Group dimmer effects (D1 beat bump): docs/DIMMER_EFFECTS.md. */
export type GroupDimmerOrderMode =
  | 'selection'
  | 'reverse'
  | 'left_to_right'
  | 'front_to_back'
  | 'centre_out'
  | 'shuffle';

export interface GroupDimmerEffect {
  group: string;
  effect: string;
  decay_ms: number;
  downbeat_only: boolean;
  order_mode: GroupDimmerOrderMode;
  seed: number;
  floor: number;
  level: number;
  beat_source: string;
  order: string[];
  beat_source_in_use: string | null;
  stride_beats: number | null;
  hits: number;
  skipped_for_flash_limit: number;
  split?: GroupDimmerSplit;
  // odd_even only: side A hits beats 1 and 3, side B beats 2 and 4.
  sides?: { a: string[]; b: string[] };
  // chase only (D3).
  direction?: GroupDimmerDirection;
  speed_beats?: GroupDimmerSpeed;
  width?: number;
  fade?: number;
  blocks?: number;
  wings?: number;
  phase_deg?: number;
  high?: number;
  low?: number;
  slots?: string[][];
  period_steps?: number;
  step?: number | null;
  step_beats_in_use?: number | null;
  flash_limit_multiplier?: number | null;
  // D9b: the dimmer curves (labels) when they, not the plain flash limit, forced the fit.
  flash_limit_curves?: string[];
  lit?: string[];
  // wave only (D4). slots, high, low and flash_limit_multiplier are shared with the chase.
  shape?: GroupDimmerShape;
  cycle_beats?: GroupDimmerCycle;
  spread_deg?: number;
  duty?: number;
  groups?: number;
  slot_phase_deg?: number[];
  cycle?: number | null;
  cycle_beats_in_use?: number | null;
  // D6 phase lock. A chase or wave restarts its lap on this line; the bump and odd/even read 'none'.
  reset?: GroupDimmerReset;
  reset_every_beats?: number | null;
  resets?: number;
  resets_skipped_for_flash_limit?: number;
  last_reset_beat?: number | null;
  /** The downbeat the first step or hit is waiting for; null once it has landed. */
  first_step_beat?: number | null;
}

/** D6: where a chase or wave restarts its lap. A phrase is 4 bars. */
export type GroupDimmerReset = 'none' | 'bar' | 'phrase';

export type GroupDimmerEffectName = 'beat_bump' | 'odd_even' | 'chase' | 'wave';
export type GroupDimmerShape = 'sine' | 'saw' | 'ramp' | 'square' | 'pulse';
/** Beats per wave cycle. Always tied to the beat, never a fixed rate. */
export type GroupDimmerCycle = 0.25 | 0.5 | 1 | 2 | 4 | 8;
export type GroupDimmerSplit = 'odd_even' | 'left_right' | 'inside_outside';
export type GroupDimmerDirection = 'forward' | 'reverse' | 'bounce' | 'centre_out' | 'random';
/** Beats per step. Always tied to the beat, never a fixed rate. */
export type GroupDimmerSpeed = 0.25 | 0.5 | 1 | 2 | 4;

export interface GroupDimmerStatus {
  effects: GroupDimmerEffect[];
  tap_bpm: number | null;
  available_effects: string[];
  order_modes?: GroupDimmerOrderMode[];
  splits?: GroupDimmerSplit[];
  directions?: GroupDimmerDirection[];
  speeds?: GroupDimmerSpeed[];
  shapes?: GroupDimmerShape[];
  wave_speeds?: GroupDimmerCycle[];
  wave_directions?: GroupDimmerDirection[];
  reset_modes?: GroupDimmerReset[];
  groups?: Record<string, string[]>;
  /** D5: the effect the show picked by itself from the section and energy. */
  auto?: GroupDimmerAutoStatus;
  /** D7: the layer order, each layer's HTP/LTP and level, group levels, and the masters. */
  mix?: GroupDimmerMixStatus;
  /** D10: move in black, and dimmer effects linked to the heads' movement. */
  move_link?: GroupDimmerMoveLinkStatus;
  /** D11: the smart automatic hits. */
  hits?: SmartHitsStatus;
  /** D12: the change governor, the venue style and the restraint budget. */
  busking?: BuskingStatus;
}

export type BuskingChangeKind = 'section' | 'position' | 'colour' | 'density' | 'beam';
export type BuskingReserveTool = 'blinders' | 'fast_chase' | 'strobe' | 'full_rig';

/** D12: one look change the governor let through. */
export interface BuskingChange {
  kind: BuskingChangeKind;
  bar: number;
  section: string;
  ago_s: number;
  recalled: boolean;
  reason: string;
  density: string;
}

/** D12, read only on the Dashboard. The venue style is set through POST /effects/venue-style. */
export interface BuskingStatus {
  governor: {
    state: 'holding' | 'waiting for a phrase line' | 'idle';
    min_hold_bars: number;
    bars_since_change: number | null;
    last_change: BuskingChange | null;
    density: string;
    deferred: number;
    recalls: number;
    identities: Record<string, string | null>;
    history: BuskingChange[];
    energy_tier: 'calm' | 'mid' | 'high';
    bar_energy: number | null;
    clock_locked: boolean;
  };
  venue: {
    style: 'club' | 'stage';
    styles: string[];
    default: string;
    full_black_allowed: boolean;
    blackouts: boolean;
    shutter_fx: boolean;
    fade_s: number;
    key_floor: number;
  };
  restraint: {
    level: number;
    open: BuskingReserveTool[];
    reserved: BuskingReserveTool[];
    opens_at: Record<BuskingReserveTool, number>;
    music_s: number;
    energy_tier: 'calm' | 'mid' | 'high';
    withheld: Record<BuskingReserveTool, number>;
  };
  /** D12b: the palette libraries. Set through POST /effects/palettes; absent on an older backend. */
  palettes?: PaletteStatus;
}

/** D12b, read only on the Dashboard: which palette libraries run and what each shows now. */
export interface PaletteStatus {
  settings: { colour: 'designed' | 'library'; gobo: 'off' | 'auto'; position: 'looks' | 'focus'; cap?: PaletteCapSetting };
  defaults: { colour: string; gobo: string; position: string; cap?: string };
  /** #71: the palette cap; absent on an older backend. */
  cap?: PaletteCapStatus;
  /** #73: where the palette's colours and the tiers' energy come from; absent on an older backend. */
  source?: ColourSourceStatus;
  colour: {
    mode: 'designed' | 'library';
    scheme: string | null;
    label: string | null;
    kind: 'pair' | 'triad' | null;
    turn: number | null;
    colours: number[][] | null;
  };
  gobo: {
    mode: 'off' | 'auto';
    palette: string | null;
    label: string | null;
    fixtures: number;
    waiting: number;
    changes_dark: number;
    changes_phrase: number;
    // D12c: heads whose profile has a gobo wheel slot table, and the names of
    // their own slots on show (absent on an older backend).
    tabled?: number;
    slots?: string[];
  };
  position: {
    mode: 'looks' | 'focus';
    palette: string | null;
    label: string | null;
    room_targets: string[];
  };
}

/** #71: how many key colours the rig shows at once. */
export type PaletteCapSetting = '2' | '3' | 'off';

/** #71: the active rig palette the cap holds every colour to. */
export interface PaletteCapStatus {
  setting: PaletteCapSetting;
  colours: 2 | 3 | null;
  palette: string | null;
  label: string | null;
  keys: number[][] | null;
  turn: number | null;
  crossfading: boolean;
  waiting: 'section' | 'drop' | 'turn' | null;
  changes: number;
  last_change: { kind: string; section: string; palette: string; ago_s: number } | null;
}

/** #73: where the rig palette's colours come from. */
export type ColourSourceSetting = 'lead' | 'follow_vj' | 'follow_external' | 'manual';
/** #73: what the energy tiers lean toward. */
export type EnergySourceSetting = 'local' | 'follow_source';

/** #73: one capture adapter of follow_external (Spout, NDI, Resolume OSC). */
export interface ColourSourceAdapter {
  name: 'spout' | 'ndi' | 'resolume_osc' | string;
  kind: 'frames' | 'osc';
  enabled: boolean;
  reason: string | null;
  running: boolean;
  error: string | null;
  detail: string | null;
  received: number;
  age_s: number | null;
}

/** #73: the colour and energy source modes, and the external capture adapters. */
export interface ColourSourceStatus {
  colour_source: ColourSourceSetting;
  energy_source: EnergySourceSetting;
  choices?: { colour_source: string[]; energy_source: string[] };
  manual_colours: string[];
  following: boolean;
  keys: number[][] | null;
  source_level: number | null;
  energy_following: boolean;
  external: {
    active: boolean;
    following: boolean;
    via: string | null;
    keys: number[][] | null;
    level: number | null;
    age_s: number | null;
    adapters: ColourSourceAdapter[];
  };
}

/** D12b, #71 and #73: the palette settings, saved on the backend in palettes.json. */
export const palettesApi = {
  status: async (): Promise<PaletteStatus> => (await api.get('/effects/palettes')).data,
  set: async (body: {
    colour?: string;
    gobo?: string;
    position?: string;
    cap?: PaletteCapSetting;
    colour_source?: ColourSourceSetting;
    energy_source?: EnergySourceSetting;
    manual_colours?: string[];
  }): Promise<PaletteStatus & { status: string }> => (await api.post('/effects/palettes', body)).data,
};

export type SmartHitType = 'drop' | 'impact' | 'accent' | 'pop';

/** D11: one hit the show placed by itself. */
export interface SmartHitRecord {
  type: SmartHitType;
  /** Engine seconds, and how long ago. */
  time: number;
  ago_s: number;
  beat: number | null;
  at: { bar: number; beat: number } | null;
  fixtures: string[];
  fixture_count: number;
  source: string;
  /** Drops only: how far after the downbeat it landed. */
  late_ms: number | null;
}

/** D11, read only on the Dashboard. Set through POST /effects/group-dimmer/hits. */
export interface SmartHitsStatus {
  enabled: boolean;
  sensitivity: number;
  engaged: boolean;
  playing?: boolean;
  last_hit: SmartHitRecord | null;
  next_drop: {
    source: 'predicted' | 'build' | 'reactive';
    /** watching, then drain and black before the hit. */
    phase: 'watching' | 'drain' | 'black';
    confidence: number;
    beat: number;
    at: { bar: number; beat: number } | null;
    in_beats: number;
    in_s: number;
  } | null;
  build: { watching: boolean; anchor_bar: number | null; confidence: number; rise: number; riser: number; roll: number };
  counts: Record<SmartHitType, number>;
  debounced: number;
  skipped_for_flash_limit: number;
  cancelled_drops: number;
  history: SmartHitRecord[];
  accent_order: string[];
}

/** D10: one dimmer effect linked to the heads' pan/tilt wave. */
export interface GroupDimmerLinkedEffect {
  group: string;
  effect: string;
  /** 'linked' follows the movement now; 'holding' runs on at its last phase; 'waiting' has seen none yet. */
  state: 'linked' | 'holding' | 'waiting' | null;
  look: string | null;
  order: string[];
  /** Where it is in its lap, 0-1. */
  phase: number | null;
  lap_beats: number | null;
}

/** D10, read only on the Dashboard. Set through POST /effects/group-dimmer/move-link. */
export interface GroupDimmerMoveLinkStatus {
  mib: {
    enabled: boolean;
    max_wait_beats: number;
    /** Heads waiting for a dark moment before they move. */
    waiting: number;
    waiting_fixtures: string[];
    fading_colour: number;
    moved_in_black: number;
    moved_after_wait: number;
  };
  link_enabled: boolean;
  movement: {
    running: boolean;
    look: string | null;
    motion: string | null;
    cycle_beats: number | null;
    heads: number;
    phases: number;
  };
  linked: GroupDimmerLinkedEffect[];
  auto_linked: boolean;
}

export type GroupDimmerLayerName = 'base' | 'auto' | 'hits' | 'operator' | 'safety';

export interface GroupDimmerMixLayer {
  layer: GroupDimmerLayerName;
  name: string;
  /** 'base' for the look, 'stop' for the safety layer, otherwise how it combines with what is below. */
  mode: 'base' | 'htp' | 'ltp' | 'stop';
  level: number;
  target: number;
  configurable: boolean;
  /** D11: the hits layer is always HTP; only its level can be set. */
  mode_fixed?: boolean;
  blackout?: boolean;
}

/** D7, read only on the Dashboard: how the intensity layers combine, bottom to top. */
export interface GroupDimmerMixStatus {
  layers: GroupDimmerMixLayer[];
  groups: Record<string, { level: number; target: number; running: boolean }>;
  grand_master: number;
  blackout: boolean;
  audience_cap: number;
  chain: string;
  modes: ('htp' | 'ltp')[];
  glide_per_s: number;
}

export interface GroupDimmerAutoLayer {
  effect: GroupDimmerEffectName;
  rate_beats: number;
  /** After the flash fit; a chase step, wave cycle or bump spacing in beats. */
  rate_beats_in_use: number | null;
  flash_limit_multiplier: number | null;
  high: number;
  shape: GroupDimmerShape | null;
  direction: GroupDimmerDirection | null;
  downbeat_only: boolean | null;
  reset?: GroupDimmerReset;
}

/** D5, read only: what the automatic dimmer layer is running and why. */
export interface GroupDimmerAutoStatus {
  enabled: boolean;
  engaged: boolean;
  yielding_to_drop: boolean;
  section: string | null;
  family: string | null;
  energy_tier: 'calm' | 'mid' | 'high' | null;
  bar_energy: number | null;
  build_stage: number | null;
  loudness_gain: number | null;
  group: string | null;
  fixture_count: number;
  effect: GroupDimmerEffectName | null;
  description: string | null;
  situation: string | null;
  rate_beats: number | null;
  order_mode: GroupDimmerOrderMode | null;
  /** D6: the running chase or wave's phase reset; 'none' for hits alone. */
  reset?: GroupDimmerReset | null;
  order: string[];
  layers: GroupDimmerAutoLayer[];
  since_bar: number | null;
  orders_available: GroupDimmerOrderMode[];
  history: { bar: number; family: string; description: string; order_mode: GroupDimmerOrderMode; reason: string }[];
}

export interface GroupDimmerStartRequest {
  group: string;
  fixture_ids?: string[];
  effect?: GroupDimmerEffectName;
  decay_ms?: number;
  downbeat_only?: boolean;
  order_mode?: GroupDimmerOrderMode;
  seed?: number;
  floor?: number;
  split?: GroupDimmerSplit;
  direction?: GroupDimmerDirection;
  speed_beats?: GroupDimmerSpeed;
  width?: number;
  fade?: number;
  blocks?: number;
  wings?: number;
  phase_deg?: number;
  high?: number;
  low?: number;
  shape?: GroupDimmerShape;
  cycle_beats?: GroupDimmerCycle;
  spread_deg?: number;
  duty?: number;
  groups?: number;
  reset?: GroupDimmerReset;
}

/** D8: the strobe switch (off by default), the rate cap, and what is strobing now. */
export interface StrobeSafetyStatus {
  enabled: boolean;
  /** Enabled and allowed by the venue's safety profile: a strobe may run. */
  armed: boolean;
  state: 'off' | 'armed' | 'strobing';
  blocked_by: string | null;
  cap_hz: number;
  /** The lowest of the cap, the hard maximum, half the output tick and the venue's flash cap. */
  effective_max_hz: number;
  limits: Record<string, number>;
  hard_max_hz: number;
  min_cap_hz: number;
  tick_hz: number;
  strobing: boolean;
  active_hz: number;
  shutter_fixtures: number;
  dimmer_fixtures: number;
  flash_limit_hz?: number;
}

export interface StopAllFxResult {
  stopped_groups: string[];
  auto_dimmer_was_on: boolean;
  auto_dimmer_enabled: boolean;
  strobe_was_enabled: boolean;
  blackout: boolean;
  strobe_safety: StrobeSafetyStatus;
}

export const strobeSafetyApi = {
  status: async (): Promise<StrobeSafetyStatus> => (await api.get('/effects/strobe-safety')).data,
  set: async (body: { enabled?: boolean; cap_hz?: number }): Promise<StrobeSafetyStatus> =>
    (await api.post('/effects/strobe-safety', body)).data,
  /** The safety control: stops every dimmer effect and strobe, keeps the base look. Not a blackout. */
  stopAll: async (): Promise<StopAllFxResult> => (await api.post('/effects/stop-all')).data,
};

export const groupDimmerApi = {
  status: async (): Promise<GroupDimmerStatus> => (await api.get('/effects/group-dimmer')).data,
  start: async (body: GroupDimmerStartRequest): Promise<GroupDimmerStatus> =>
    (await api.post('/effects/group-dimmer/start', body)).data,
  stop: async (group?: string): Promise<GroupDimmerStatus> =>
    (await api.post('/effects/group-dimmer/stop', group ? { group } : {})).data,
  tap: async (): Promise<{ tap_bpm: number | null }> => (await api.post('/effects/group-dimmer/tap')).data,
  /** D5 on or off. A setting, not a cue: the show still picks every effect itself. */
  setAuto: async (enabled: boolean): Promise<GroupDimmerAutoStatus> =>
    (await api.post('/effects/group-dimmer/auto', { enabled })).data,
};

export const proLightingApi = {
  enable: async (enabled = true) => {
    const response = await api.post('/effects/pro/enable', null, { params: { enabled } });
    return response.data;
  },

  getStatus: async (): Promise<ProLightingState> => {
    const response = await api.get('/effects/pro/status');
    return response.data;
  },

  // Genre
  getGenres: async () => {
    const response = await api.get('/effects/pro/genres');
    return response.data;
  },

  setGenre: async (genre: Genre, crossfade = true) => {
    const response = await api.post('/effects/pro/genre', { genre: genre.toLowerCase(), crossfade });
    return response.data;
  },

  // Sections
  getSections: async () => {
    const response = await api.get('/effects/pro/sections');
    return response.data;
  },

  setSection: async (section: string, immediate = false) => {
    const response = await api.post('/effects/pro/section', { section, immediate });
    return response.data;
  },

  // Pro Movement
  getProMovementPatterns: async () => {
    const response = await api.get('/effects/pro/movement/patterns');
    return response.data;
  },

  setProMovement: async (pattern: string, params?: Record<string, number>) => {
    const response = await api.post('/effects/pro/movement', { pattern, ...params });
    return response.data;
  },

  setProMovementPreset: async (presetName: string) => {
    const response = await api.post(`/effects/pro/movement/preset/${presetName}`);
    return response.data;
  },

  // Pro Strobe
  triggerProStrobe: async (mode: string, frequency?: number, duration?: number) => {
    const response = await api.post('/effects/pro/strobe', { mode, frequency, duration });
    return response.data;
  },

  stopProStrobe: async () => {
    const response = await api.post('/effects/pro/strobe/stop');
    return response.data;
  },

  // Build-up
  triggerBuild: async (durationBeats = 16, curve = 'quadratic') => {
    const response = await api.post('/effects/pro/build', { duration_beats: durationBeats, curve });
    return response.data;
  },

  // Flash & Blackout
  triggerFlash: async (duration = 0.1) => {
    const response = await api.post('/effects/pro/flash', null, { params: { duration } });
    return response.data;
  },

  triggerProBlackout: async () => {
    const response = await api.post('/effects/pro/blackout');
    return response.data;
  },

  // Key Lighting
  getKeyLighting: async () => {
    const response = await api.get('/effects/pro/key-lighting');
    return response.data;
  },

  configureKeyLighting: async (zone: string, active: boolean, minIntensity?: number, fixtureIds?: string[]) => {
    const response = await api.post('/effects/pro/key-lighting', {
      zone,
      active,
      min_intensity: minIntensity,
      fixture_ids: fixtureIds,
    });
    return response.data;
  },
};

// Import/Export API
export interface RigImportResult {
  rig_id: number;
  rig_name: string;
  fixtures_imported: number;
  gdtf_fixtures_parsed?: number;
}

export const importExportApi = {
  importMVR: async (file: File): Promise<RigImportResult> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post('/rigs/import/mvr', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return response.data;
  },

  importConsolePatch: async (file: File, format = 'auto'): Promise<RigImportResult> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post('/rigs/import/console-patch', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      params: { format },
    });
    return response.data;
  },

  exportJSON: async (rigId: number) => {
    const response = await api.get(`/rigs/${rigId}/export/json`);
    return response.data;
  },

  exportCSV: async (rigId: number) => {
    const response = await api.get(`/rigs/${rigId}/export/csv`, { responseType: 'blob' });
    return response.data;
  },
};

// Back to the console: grandMA2 and MVR, for a database rig or a demo preset.
// Fetched through `api` so the operator's session token goes with the request.
/**
 * Room scan (docs/ROOM_SCAN.md). The file is sent for the preview and again to
 * apply: the server keeps nothing between the two, so what is applied is what
 * that file says, read with those options.
 */
export const roomScanApi = {
  /** Reads the scan against the rig and writes nothing. */
  preview: async (rigId: number, file: File, options: RoomScanOptions): Promise<RoomScanPreview> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post(roomScanPath(rigId), formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      params: roomScanParams(options),
    });
    return response.data;
  },

  /** Stores the suggested room on the rig and, when asked, moves its unconfirmed template guesses. */
  apply: async (
    rigId: number,
    file: File,
    options: RoomScanOptions,
    moveFixtures: boolean,
  ): Promise<RoomScanPreview> => {
    const formData = new FormData();
    formData.append('file', file);
    const response = await api.post(roomScanPath(rigId), formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
      params: roomScanParams(options, { moveFixtures }),
    });
    return response.data;
  },

  /**
   * Takes the stored room off the rig. Fixtures stay where they are unless
   * `restoreFixtures` is set, which also puts back the ones the scan moved.
   */
  remove: async (rigId: number, restoreFixtures = false): Promise<RoomShellRemoved> => {
    const response = await api.delete(
      roomShellPath(rigId),
      restoreFixtures ? { params: { restore_fixtures: true } } : undefined,
    );
    return response.data;
  },

  /**
   * Puts the fixtures a room scan moved back where they stood before it. One a
   * person has tapped, confirmed, dragged or moved since is left alone and
   * comes back in `skipped_fixtures`.
   */
  undoMoves: async (rigId: number): Promise<RoomScanUndoResult> => {
    const response = await api.post(roomScanUndoPath(rigId));
    return response.data;
  },

  /**
   * Puts a name and trim a scan applied again could not keep onto the item it read in their place:
   * `entry` is one of the applied answer's `hand_edits.carry_over`, sent as it is. One step of the
   * room's Undo. 409 where the room has changed since the scan was applied.
   */
  carryOver: async (rigId: number, entry: RoomScanCarryOver): Promise<RoomScanCarriedOver> => {
    const response = await api.post(roomScanCarryOverPath(rigId), entry);
    return response.data;
  },

  /**
   * "Keep all" (slice 37): every entry at once, as ONE step of the room's Undo. All or none: one
   * stale entry is a 409 and two for the same item a 422, and nothing is written either way.
   */
  carryOverAll: async (rigId: number, entries: RoomScanCarryOver[]): Promise<RoomScanCarriedAll> => {
    const response = await api.post(roomScanCarryOverAllPath(rigId), { entries });
    return response.data;
  },

  /**
   * Renames, moves, resizes, raises or turns one raised area, overhead line
   * or ring of the stored room. `index` is its place in the stored list, not
   * on the plan. The fixtures hung on a line or ring go with it unless
   * `carry_fixtures` is false, and come back in `fixtures_moved`: the rig is
   * then to be read again. Answers the whole room as it now is, and how many
   * edits can be undone. One that would carry a fixture out of the room is
   * refused (422) and changes nothing.
   */
  editShellItem: async (
    rigId: number,
    kind: ShellItemKind,
    index: number,
    changes: ShellItemChanges,
  ): Promise<ShellItemEdited> => {
    const response = await api.patch(roomShellItemPath(rigId, kind, index), changes);
    return response.data;
  },

  /** Takes one raised area, overhead line or ring out of the stored room. `undoShellEdit` brings it back. */
  deleteShellItem: async (rigId: number, kind: ShellItemKind, index: number): Promise<ShellItemDeleted> => {
    const response = await api.delete(roomShellItemPath(rigId, kind, index));
    return response.data;
  },

  /**
   * Puts a raised area, overhead line or ring into the stored room by hand,
   * at the end of its list. It is marked as added by hand, not as the scan's.
   */
  addShellItem: async (rigId: number, kind: ShellItemKind, item: ShellItemAdd): Promise<ShellItemAdded> => {
    const response = await api.post(roomShellListPath(rigId, kind), item);
    return response.data;
  },

  /**
   * Takes back the latest edit made to the stored room by hand: one edit for
   * each call. Answers the whole room as it was before that edit. The
   * fixtures that edit carried with a truss go back too (`fixtures_restored`;
   * one moved since is left, in `fixtures_skipped`): the rig is then to be
   * read again. The scan's own undo (`undoMoves`) is a different thing.
   */
  undoShellEdit: async (rigId: number): Promise<ShellEditUndone> => {
    const response = await api.post(roomShellUndoPath(rigId));
    return response.data;
  },

  /**
   * The stored room's walls as corners (a box room's four), and what they
   * leave outside them as the room now stands. Writes nothing.
   */
  getOutline: async (rigId: number): Promise<OutlineRead> => {
    const response = await api.get(roomOutlinePath(rigId));
    return response.data;
  },

  /**
   * Redraws the stored room's walls, sets its height, or both. No fixture
   * and nothing in the room is moved: the answer lists what the new walls
   * leave outside. One step of the room's undo (`undoShellEdit`).
   */
  setOutline: async (rigId: number, changes: OutlineChanges): Promise<OutlineAnswer> => {
    const response = await api.patch(roomOutlinePath(rigId), changes);
    return response.data;
  },

  /** Moves one corner of the walls. `index` is its place in the outline, from 0. */
  moveOutlineCorner: async (rigId: number, index: number, to: { x?: number; z?: number }): Promise<OutlineAnswer> => {
    const response = await api.patch(roomOutlineCornerPath(rigId, index), to);
    return response.data;
  },

  /**
   * Adds a corner on the wall that leaves corner `after`: half way along it,
   * where it changes no wall until it is moved, or at `at`.
   */
  addOutlineCorner: async (rigId: number, after: number, at?: { x: number; z: number }): Promise<OutlineAnswer> => {
    const response = await api.post(roomOutlineCornersPath(rigId), { after, ...(at ?? {}) });
    return response.data;
  },

  /** Takes one corner out of the walls: its two walls become one. A room keeps at least three. */
  deleteOutlineCorner: async (rigId: number, index: number): Promise<OutlineAnswer> => {
    const response = await api.delete(roomOutlineCornerPath(rigId, index));
    return response.data;
  },
};

export const consoleExportApi = {
  summary: async (target: ConsoleExportTarget): Promise<ConsoleExportSummary> => {
    const response = await api.get(consoleSummaryPath(target));
    return response.data;
  },

  download: async (
    target: ConsoleExportTarget,
    kind: ConsoleExportKind,
    markNames = false,
  ): Promise<{ blob: Blob; filename: string }> => {
    const response = await api.get(consoleExportPath(target, kind), {
      responseType: 'blob',
      params: markNames ? { mark_names: true } : undefined,
    });
    return {
      blob: response.data as Blob,
      filename: filenameFromDisposition(
        response.headers?.['content-disposition'],
        fallbackFilename(target, kind),
      ),
    };
  },
};

export interface DemoPresetSummary {
  name: string;
  display_name: string;
  description: string;
  total_fixtures: number;
}

export const demoApi = {
  // With no preset named, the backend returns the demo rig its engine is
  // running, so the view draws the rig whose state it is being sent.
  getRig: async (preset?: string): Promise<Rig> => {
    const response = await api.get('/demo/rig', {
      params: preset ? { preset, t: Date.now() } : { t: Date.now() },
    });
    return response.data;
  },

  listPresets: async (): Promise<DemoPresetSummary[]> => {
    const response = await api.get('/venues/presets');
    const presets = (response.data?.presets ?? {}) as Record<string, Omit<DemoPresetSummary, 'name'>>;
    return Object.entries(presets).map(([name, p]) => ({ ...p, name }));
  },

  // Puts a demo rig on the engine. The backend refuses (409) while a patched
  // rig is live, because the demo's patch would go to the venue's fixtures.
  applyPreset: async (name: string): Promise<void> => {
    await api.post(`/venues/presets/${encodeURIComponent(name)}/apply`);
  },
};

export const readinessApi = {
  /** Every readiness check for the rig. Reads only. */
  get: async (rigId: number): Promise<ReadinessReport> => {
    const response = await api.get(readinessPath(rigId));
    return response.data;
  },

  /** Puts each placed fixture that is in no group into one named for where it hangs and what it is. */
  autoGroups: async (rigId: number): Promise<AutoGroupsResult> => {
    const response = await api.post(autoGroupsPath(rigId));
    return response.data;
  },

  /** Moves each fixture whose address clashes to a free one. `dryRun` answers the plan and changes nothing. */
  readdress: async (rigId: number, dryRun: boolean): Promise<ReaddressResult> => {
    const response = await api.post(readdressPath(rigId), null, {
      params: dryRun ? { dry_run: true } : undefined,
    });
    return response.data;
  },

  /** Sets the DMX mode where only one is possible. `dryRun` answers the plan and changes nothing. */
  setModes: async (rigId: number, dryRun: boolean): Promise<SetModesResult> => {
    const response = await api.post(setModesPath(rigId), null, {
      params: dryRun ? { dry_run: true } : undefined,
    });
    return response.data;
  },

  /**
   * Puts back exactly what the last Make groups, Re-address or Set modes changed. Rejects
   * with a 409 (detail.message) when a fixture it changed was changed since.
   */
  undoFix: async (rigId: number): Promise<UndoFixResult> => {
    const response = await api.post(undoFixPath(rigId));
    return response.data;
  },

  /** The venue handoff pack zip (docs/HANDOFF_PACK.md). Reads only. */
  handoffPack: async (rigId: number): Promise<{ blob: Blob; filename: string }> => {
    const response = await api.get(handoffPackPath(rigId), { responseType: 'blob' });
    return {
      blob: response.data as Blob,
      filename: filenameFromDisposition(response.headers?.['content-disposition'], `rig_${rigId}_handoff_pack.zip`),
    };
  },

  /**
   * The printable patch sheet as an HTML blob (docs/HANDOFF_PACK.md). Fetched through
   * this client so it carries the operator token; a bare link in a new tab would not.
   */
  patchSheet: async (rigId: number, universe?: number): Promise<Blob> => {
    const response = await api.get(patchSheetPath(rigId, universe), { responseType: 'text' });
    return new Blob([response.data as string], { type: 'text/html;charset=utf-8' });
  },
};

export default api;
