/**
 * Fixture setup actions from the 3D view (backlog #44, docs/FUNCTION_WALK.md,
 * From the 3D view). The fixture clicked in the view (fixtureCardStore) gets
 * a card; its buttons open what already exists:
 *
 * - Identify: the fixture test's identify, the same bounded flash (3 s of
 *   white, then the light is zeroed) the fixture test panel sends. The box
 *   refuses it as it refuses the walk (blackout, the watchdog's fade, another
 *   test path holding the output) and the card shows its reason. While the
 *   view's own feed already says blackout, the button is off and says why.
 * - Walk this fixture: the function walk panel, on that light.
 * - Find address, Check DMX mode: the walk's own dialogs, on that light.
 *
 * Opening the card, or closing it, sends nothing.
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { functionWalkApi, rigsApi } from '../../services/api';
import type { Rig, RigFixture } from '../../types';
import type { WalkSummary } from '../../utils/functionWalk';
import { boxErrorText } from '../../utils/boxErrorText';
import FixtureCard3d from './FixtureCard3d';
import FunctionWalkPanel, { type FunctionWalkTarget } from './FunctionWalkPanel';
import AddressFindDialog, { type AddressFindTarget } from './AddressFindDialog';
import ModeCheckDialog, { type ModeCheckTarget } from './ModeCheckDialog';
import { useFixtureCardStore } from './previs/fixtureCardStore';
import type { FixtureWalkStatus } from './previs/walkTint';

/** How long the identify flash lasts on the box (FixtureTestService.identify). */
export const IDENTIFY_FLASH_MS = 3000;

const CARD_WIDTH = 270;
const CARD_HEIGHT = 190;

export function fixtureLabel(fixture: RigFixture): string {
  return fixture.name || fixture.fixture?.model || `Fixture ${fixture.id}`;
}

function fixtureKind(fixture: RigFixture): string {
  const model = [fixture.fixture?.manufacturer, fixture.fixture?.model].filter(Boolean).join(' ');
  const type = (fixture.fixture?.fixture_type || 'other').replace(/_/g, ' ');
  return model ? `${model} (${type})` : type;
}

const errorText = boxErrorText;

/** What the card says, and does, while the view already shows a blackout. */
export const IDENTIFY_BLACKOUT_TEXT = 'Blackout is on, so Identify is off. Release the blackout to identify a light.';

export interface FixtureActions3dProps {
  rig: Rig;
  /** A rig stored on the box: the actions need one. The demo rig has none. */
  stored: boolean;
  /** Null until read. */
  summary: WalkSummary | null;
  statuses: Map<number, FixtureWalkStatus>;
  /** The summary could not be read. */
  walkFailed?: boolean;
  /** The view the card stands over, to keep it inside. */
  viewRef: RefObject<HTMLElement>;
  /** A card opened: read the walk again (it may have been walked from another screen). */
  onRefreshWalk: () => void;
  /** Something was walked, re-addressed or re-moded: read the rig and the walk again. */
  onChanged: () => void;
  /**
   * The view's feed says the blackout is latched (FeedReadout's existing read,
   * no polling of its own). Identify is off meanwhile; the box refuses it anyway.
   */
  blackout?: boolean;
}

export default function FixtureActions3d({
  rig, stored, summary, statuses, walkFailed = false, viewRef, onRefreshWalk, onChanged, blackout = false,
}: FixtureActions3dProps) {
  const pick = useFixtureCardStore((state) => state.pick);
  const close = useFixtureCardStore((state) => state.close);
  const [walkTarget, setWalkTarget] = useState<FunctionWalkTarget | null>(null);
  const [addressTarget, setAddressTarget] = useState<AddressFindTarget | null>(null);
  const [modeTarget, setModeTarget] = useState<ModeCheckTarget | null>(null);
  const [identifying, setIdentifying] = useState(false);
  const [message, setMessage] = useState<string | null>(null);
  const flashTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  const fixture = pick ? rig.fixtures?.find((f) => f.id === pick.fixtureId) ?? null : null;
  const fixtureId = fixture?.id ?? null;

  // A new light picked: its own card, with nothing said yet; and the walk read
  // again, in case it was walked from another screen since.
  useEffect(() => {
    setMessage(null);
    setIdentifying(false);
    if (flashTimer.current) clearTimeout(flashTimer.current);
    if (fixtureId !== null && stored) onRefreshWalk();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fixtureId]);

  useEffect(() => () => {
    if (flashTimer.current) clearTimeout(flashTimer.current);
  }, []);

  const changed = useCallback(() => onChanged(), [onChanged]);
  const dialogOpen = walkTarget !== null || addressTarget !== null || modeTarget !== null;

  const card = (() => {
    if (!pick || !fixture) return null;
    const label = fixtureLabel(fixture);
    const row = summary?.fixtures?.find((f) => f.fixture_id === fixture.id) ?? null;
    // Only a summary that was read says "not walked"; before then, or when it
    // could not be read, the card says so instead and offers no fix.
    const status: FixtureWalkStatus | null = stored && summary ? statuses.get(fixture.id) ?? 'not_walked' : null;
    const statusText = !stored
      ? 'not available for this rig'
      : walkFailed
        ? 'could not be read'
        : 'reading…';

    const width = viewRef.current?.clientWidth ?? 0;
    const height = viewRef.current?.clientHeight ?? 0;
    // Beside the click, kept inside the view.
    const left = width ? Math.max(4, Math.min(pick.x + 14, width - CARD_WIDTH - 4)) : pick.x + 14;
    const top = height ? Math.max(4, Math.min(pick.y + 14, height - CARD_HEIGHT - 4)) : pick.y + 14;

    const identify = async () => {
      setIdentifying(true);
      setMessage(null);
      try {
        // The fixture test's identify: returns once the flash has started.
        await rigsApi.testFixture(rig.id, fixture.id, 'identify');
        setMessage(`${label} flashes white for ${IDENTIFY_FLASH_MS / 1000} seconds.`);
        if (flashTimer.current) clearTimeout(flashTimer.current);
        flashTimer.current = setTimeout(() => setIdentifying(false), IDENTIFY_FLASH_MS);
      } catch (err) {
        setIdentifying(false);
        setMessage(errorText(err, 'Could not identify this light. Check the connection to the box.'));
      }
    };

    return (
      <FixtureCard3d
        name={label}
        kind={fixtureKind(fixture)}
        address={`${Number(fixture.universe) || 0}.${fixture.dmx_address}`}
        mode={row?.mode ?? null}
        status={status}
        statusText={statusText}
        canAct={stored}
        identifying={identifying}
        identifyBlocked={blackout}
        message={message ?? (blackout ? IDENTIFY_BLACKOUT_TEXT : null)}
        escapeCloses={!dialogOpen}
        left={left}
        top={top}
        onIdentify={() => { void identify(); }}
        onWalk={() => setWalkTarget({ fixtureId: fixture.id, label, groupName: fixture.group_name ?? null })}
        onFindAddress={() => setAddressTarget({ fixtureId: fixture.id, label })}
        onCheckMode={() => setModeTarget({ fixtureId: fixture.id, label })}
        onClose={close}
      />
    );
  })();

  return (
    <>
      {card}
      <Dialogs
        rigId={rig.id}
        walkTarget={walkTarget}
        addressTarget={addressTarget}
        modeTarget={modeTarget}
        setWalkTarget={setWalkTarget}
        setAddressTarget={setAddressTarget}
        setModeTarget={setModeTarget}
        changed={changed}
        stored={stored}
      />
    </>
  );
}

/** The existing walk panel and fix dialogs, opened from the card. */
function Dialogs({
  rigId,
  walkTarget,
  addressTarget,
  modeTarget,
  setWalkTarget,
  setAddressTarget,
  setModeTarget,
  changed,
  stored,
}: {
  rigId: number;
  walkTarget: FunctionWalkTarget | null;
  addressTarget: AddressFindTarget | null;
  modeTarget: ModeCheckTarget | null;
  setWalkTarget: (t: FunctionWalkTarget | null) => void;
  setAddressTarget: (t: AddressFindTarget | null) => void;
  setModeTarget: (t: ModeCheckTarget | null) => void;
  changed: () => void;
  stored: boolean;
}) {
  if (!stored) return null;
  // Walk again after a fix: the fix dialog closes and the walk opens on that light.
  const rewalk = (label: string) => (fixtureId: number) => {
    setAddressTarget(null);
    setModeTarget(null);
    setWalkTarget({ fixtureId, label });
  };
  // No walk runs from this page while a fix dialog is open (the walk panel is
  // a dialog of its own); if one is running elsewhere the box says so.
  const stopWalk = async () => {
    await functionWalkApi.stop(rigId);
  };
  return (
    <>
      <FunctionWalkPanel
        rigId={rigId}
        target={walkTarget}
        onClose={() => {
          setWalkTarget(null);
          changed();
        }}
        onFinished={changed}
      />
      <AddressFindDialog
        rigId={rigId}
        target={addressTarget}
        walkRunning={false}
        onStopWalk={stopWalk}
        onClose={() => {
          setAddressTarget(null);
          changed();
        }}
        onChanged={changed}
        onRewalk={rewalk(addressTarget?.label ?? '')}
      />
      <ModeCheckDialog
        rigId={rigId}
        target={modeTarget}
        walkRunning={false}
        onStopWalk={stopWalk}
        onClose={() => {
          setModeTarget(null);
          changed();
        }}
        onChanged={changed}
        onRewalk={rewalk(modeTarget?.label ?? '')}
      />
    </>
  );
}
