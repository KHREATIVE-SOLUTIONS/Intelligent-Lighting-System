"""
Live Busking Overrides
======================

The operator's hands on the show when the automatic engine needs help. The
look engine keeps running underneath every one of these; they only change
what is rendered from its fixture state, never the state itself, so letting
go puts the show straight back.

Where it sits
-------------
Between the look engine and the frame renderer. The engine's DMX emit and the
3D preview both render through ``apply``, so the room and the visualizer show
the same thing. After it come the output stage's grand master, blackout
latch and flash limiter, unchanged: busking cannot get round any of them.

Order, each on top of the one before:

1. **Freeze** holds the fixture state captured when it was pressed. On
   release it crossfades back to the live show over ``FREEZE_RELEASE_S``.
   Wheels and gobos snap, because a wheel between two slots is a half gobo.
2. **Colour** sets the colour of colour-mixing fixtures (all, or one group),
   crossfading over ``COLOUR_FADE_S``.
3. **Flash** puts a group at full while held.
4. **Strobe** chops a group's dimmer on and off while held, at a rate the
   flash safety limit allows. It never touches the fixture's own strobe
   channel, so the output stage's flash limiter sees, and counts, every flash.
5. **Blackout** fades the light out over ``BLACKOUT_FADE_S`` and in again on
   release. It is last, so it wins over flash and strobe. The engine latches
   the output stage's blackout once the fade is down.

Flash and strobe are dead-man controls: a press that hears nothing more for
``DEADMAN_S`` lets go by itself, so a browser that drops off the network never
leaves the rig strobing.

Nothing here survives a restart. The grand master does, but it lives in the
output stage and is saved by ``busking_settings``.

``apply`` is a pure function of the override state, the live fixtures and the
clock: no counters, no "previous frame". The engine calls it at 60 fps and the
preview at 30, and both must agree.
"""

from __future__ import annotations

import copy
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Tuple

from app.services.dmx.output_stage import FLASH_WINDOW_S, STROBE_OFF_MAX_HZ

BLACKOUT_FADE_S = 0.2
FREEZE_RELEASE_S = 0.5
COLOUR_FADE_S = 0.3
DEADMAN_S = 2.0
# Share of each strobe period the light is on. Matches the engine's default
# strobe_max_duty_cycle.
STROBE_DUTY = 0.34

# Fixture state that crossfades when a freeze lets go.
CONTINUOUS_FIELDS = (
    'pan', 'tilt', 'dimmer', 'red', 'green', 'blue', 'white', 'amber', 'uv',
    'lime', 'indigo', 'zoom', 'focus', 'iris', 'frost', 'framing', 'cto', 'ctb',
)
# Fixture state that snaps: a wheel half way between two slots shows half of
# each. The fixture's own strobe is here too, and is never frozen on.
DISCRETE_FIELDS = (
    'strobe', 'gobo', 'gobo_rotation', 'gobo2', 'gobo2_rotation', 'animation',
    'prism', 'color_wheel', 'gobo_index',
)
FROZEN_FIELDS = CONTINUOUS_FIELDS + DISCRETE_FIELDS

COLOUR_FIELDS = ('red', 'green', 'blue', 'white', 'amber', 'uv', 'lime', 'indigo')
_MIXING_CHANNELS = ('red', 'green', 'blue', 'cyan', 'magenta', 'yellow')

ALL_GROUP = 'all'

# The swatches the panel offers. Values are 0-1 per emitter; a fixture
# without one of them simply does not have it.
PALETTE: Tuple[Dict[str, Any], ...] = (
    {'name': 'red', 'label': 'Red', 'red': 1.0, 'green': 0.0, 'blue': 0.0},
    {'name': 'orange', 'label': 'Orange', 'red': 1.0, 'green': 0.4, 'blue': 0.0, 'amber': 1.0},
    {'name': 'yellow', 'label': 'Yellow', 'red': 1.0, 'green': 0.85, 'blue': 0.0},
    {'name': 'green', 'label': 'Green', 'red': 0.0, 'green': 1.0, 'blue': 0.0},
    {'name': 'cyan', 'label': 'Cyan', 'red': 0.0, 'green': 1.0, 'blue': 1.0},
    {'name': 'blue', 'label': 'Blue', 'red': 0.0, 'green': 0.0, 'blue': 1.0},
    {'name': 'uv', 'label': 'UV', 'red': 0.3, 'green': 0.0, 'blue': 1.0, 'uv': 1.0},
    {'name': 'magenta', 'label': 'Magenta', 'red': 1.0, 'green': 0.0, 'blue': 1.0},
    {'name': 'pink', 'label': 'Pink', 'red': 1.0, 'green': 0.3, 'blue': 0.6},
    {'name': 'white', 'label': 'White', 'red': 1.0, 'green': 1.0, 'blue': 1.0, 'white': 1.0},
)
_PALETTE_BY_NAME = {entry['name']: entry for entry in PALETTE}


def palette_colour(name: str) -> Optional[Dict[str, float]]:
    """A palette swatch as emitter levels, or None if there is no such swatch."""
    entry = _PALETTE_BY_NAME.get(str(name or '').strip().lower())
    if entry is None:
        return None
    return {field: float(entry.get(field, 0.0)) for field in COLOUR_FIELDS}


def rgb_colour(rgb: Iterable[Any]) -> Dict[str, float]:
    """0-255 red, green, blue as emitter levels. Other emitters off."""
    values = list(rgb)
    if len(values) != 3:
        raise ValueError('rgb needs three values')
    levels = []
    for value in values:
        number = float(value)
        if number != number:
            raise ValueError('rgb values must be numbers')
        levels.append(max(0.0, min(255.0, number)) / 255.0)
    colour = {field: 0.0 for field in COLOUR_FIELDS}
    colour['red'], colour['green'], colour['blue'] = levels
    return colour


def strobe_cap_hz(flash_limit_hz: Optional[float]) -> float:
    """The fastest a busking strobe may flash: the venue's limit, never over three."""
    cap = STROBE_OFF_MAX_HZ
    if flash_limit_hz is not None:
        try:
            cap = min(cap, max(0.0, float(flash_limit_hz)))
        except (TypeError, ValueError):
            pass
    return cap


def strobe_rate_hz(cap_hz: float) -> float:
    """The rate the strobe runs at under a cap.

    The output stage counts flashes over a second stretched by one flash
    window, so a strobe at exactly the cap would have its last flash in each
    window slowed into a fade. Running it a touch slower keeps every flash crisp.
    """
    if cap_hz < 1.0:
        return max(0.0, cap_hz)
    return int(cap_hz + 1e-9) / (1.0 + FLASH_WINDOW_S)


def _is_colour_capable(fixture) -> bool:
    channels = getattr(fixture, 'channels', None) or {}
    return any(name in channels for name in _MIXING_CHANNELS)


@dataclass
class _Hold:
    """A flash or strobe button being held down."""
    group: Optional[str]
    pressed_at: float
    alive_at: float


@dataclass
class _Colour:
    levels: Dict[str, float]
    group: Optional[str]
    name: Optional[str]


class Busking:
    """The override state, and the render step that applies it."""

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._lock = threading.RLock()
        self.reset()
        self.auto_releases = 0

    def now(self) -> float:
        return float(self._clock())

    def reset(self) -> None:
        """Everything back to off: the state a restart comes up in."""
        with self._lock:
            self._blackout = False
            self._bo_from = 1.0
            self._bo_at = -1e9
            self._frozen: Optional[Dict[str, Dict[str, float]]] = None
            self._thawing: Optional[Dict[str, Dict[str, float]]] = None
            self._thaw_at = -1e9
            self._colour: Optional[_Colour] = None
            self._colour_from: Optional[_Colour] = None
            self._colour_at = -1e9
            self._flash: Optional[_Hold] = None
            self._strobe: Optional[_Hold] = None

    def reset_overrides(self, now: Optional[float] = None) -> None:
        """What the panel's Reset all does: freeze, colour, flash and strobe off.

        It never turns light on, so a blackout stays as it is, and the grand
        master is not an override.
        """
        now = self.now() if now is None else now
        with self._lock:
            if self._frozen is not None:
                self._thawing, self._thaw_at = self._frozen, now
                self._frozen = None
            if self._colour is not None:
                self._set_colour(None, now)
            self._flash = None
            self._strobe = None

    # ------------------------------------------------------------------
    # Blackout
    # ------------------------------------------------------------------

    def blackout_level(self, now: Optional[float] = None) -> float:
        """How much light blackout lets through, 1 open to 0 dark."""
        now = self.now() if now is None else now
        target = 0.0 if self._blackout else 1.0
        t = (now - self._bo_at) / BLACKOUT_FADE_S
        if t >= 1.0:
            return target
        t = max(0.0, t)
        return self._bo_from + (target - self._bo_from) * t

    def set_blackout(self, active: bool, now: Optional[float] = None,
                     from_level: Optional[float] = None) -> None:
        """Start the fade. ``from_level`` overrides where it starts from."""
        now = self.now() if now is None else now
        with self._lock:
            active = bool(active)
            level = self.blackout_level(now) if from_level is None else float(from_level)
            if active == self._blackout and from_level is None:
                return
            self._bo_from = max(0.0, min(1.0, level))
            self._bo_at = now
            self._blackout = active

    @property
    def blackout(self) -> bool:
        return self._blackout

    def blackout_faded(self, now: Optional[float] = None) -> bool:
        """True once a blackout's fade has reached dark."""
        return self._blackout and self.blackout_level(now) <= 0.0

    # ------------------------------------------------------------------
    # Freeze
    # ------------------------------------------------------------------

    def set_freeze(self, active: bool, fixtures: Mapping[str, Any],
                   now: Optional[float] = None) -> None:
        """Hold what is showing now, or let go of it.

        The hold is taken from what is on screen at that moment, crossfade and
        all, so pressing freeze in the middle of a release holds that instant.
        """
        now = self.now() if now is None else now
        with self._lock:
            if active:
                if self._frozen is not None:
                    return
                self._frozen = {
                    fid: self._base_state(fid, fixture, now)
                    for fid, fixture in fixtures.items()
                }
                for state in self._frozen.values():
                    # A fixture's own strobe is a flash generator the limiter
                    # cannot see. Holding it on indefinitely is not a look.
                    state['strobe'] = 0.0
                self._thawing = None
            else:
                if self._frozen is None:
                    return
                self._thawing, self._thaw_at = self._frozen, now
                self._frozen = None

    @property
    def frozen(self) -> bool:
        return self._frozen is not None

    def _thaw_share(self, now: float) -> float:
        """How far a release has come back to live, 0 to 1. 1 when not releasing."""
        if self._thawing is None:
            return 1.0
        t = (now - self._thaw_at) / FREEZE_RELEASE_S
        if t >= 1.0:
            self._thawing = None
            return 1.0
        return max(0.0, t)

    def _base_state(self, fid: str, fixture, now: float) -> Dict[str, float]:
        """The state under colour, flash, strobe and blackout: live, frozen, or between."""
        live = {name: float(getattr(fixture, name, 0.0) or 0.0) for name in FROZEN_FIELDS}
        if self._frozen is not None:
            held = self._frozen.get(fid)
            return dict(held) if held is not None else live
        share = self._thaw_share(now)
        if share >= 1.0 or self._thawing is None:
            return live
        held = self._thawing.get(fid)
        if held is None:
            return live
        out = dict(live)
        for name in CONTINUOUS_FIELDS:
            out[name] = held[name] + (live[name] - held[name]) * share
        return out

    # ------------------------------------------------------------------
    # Colour
    # ------------------------------------------------------------------

    def set_colour(self, levels: Optional[Dict[str, float]], group: Optional[str] = None,
                   name: Optional[str] = None, now: Optional[float] = None) -> None:
        """Override colour on colour-mixing fixtures, or clear it with None."""
        now = self.now() if now is None else now
        with self._lock:
            colour = None if levels is None else _Colour(
                levels={f: float(levels.get(f, 0.0)) for f in COLOUR_FIELDS},
                group=_group_key(group), name=name)
            self._set_colour(colour, now)

    def _set_colour(self, colour: Optional[_Colour], now: float) -> None:
        self._colour_from = self._colour
        self._colour = colour
        self._colour_at = now

    @staticmethod
    def _colour_for(colour: Optional[_Colour], fid: str, members: Callable[[Optional[str]], set],
                    live: Dict[str, float]) -> Dict[str, float]:
        if colour is None or (colour.group is not None and fid not in members(colour.group)):
            return {f: live[f] for f in COLOUR_FIELDS}
        return colour.levels

    # ------------------------------------------------------------------
    # Flash and strobe
    # ------------------------------------------------------------------

    def press(self, kind: str, group: Optional[str] = None, now: Optional[float] = None) -> None:
        """Start holding flash or strobe. Pressing again while held is a keepalive."""
        now = self.now() if now is None else now
        group = _group_key(group)
        with self._lock:
            hold = self._hold(kind)
            if hold is not None and hold.group == group and not self._expired(hold, now):
                hold.alive_at = now
                return
            self._set_hold(kind, _Hold(group=group, pressed_at=now, alive_at=now))

    def keepalive(self, kind: str, now: Optional[float] = None) -> bool:
        """Still holding. False if there is nothing held (it may have timed out)."""
        now = self.now() if now is None else now
        with self._lock:
            self.expire(now)
            hold = self._hold(kind)
            if hold is None:
                return False
            hold.alive_at = now
            return True

    def release(self, kind: str) -> None:
        with self._lock:
            self._set_hold(kind, None)

    def _hold(self, kind: str) -> Optional[_Hold]:
        if kind == 'flash':
            return self._flash
        if kind == 'strobe':
            return self._strobe
        raise ValueError(f'unknown hold {kind!r}')

    def _set_hold(self, kind: str, hold: Optional[_Hold]) -> None:
        if kind == 'flash':
            self._flash = hold
        elif kind == 'strobe':
            self._strobe = hold
        else:
            raise ValueError(f'unknown hold {kind!r}')

    @staticmethod
    def _expired(hold: _Hold, now: float) -> bool:
        return now - hold.alive_at > DEADMAN_S

    def expire(self, now: Optional[float] = None) -> List[str]:
        """Let go of any hold whose keepalives stopped. Returns which ones went."""
        now = self.now() if now is None else now
        gone = []
        with self._lock:
            for kind in ('flash', 'strobe'):
                hold = self._hold(kind)
                if hold is not None and self._expired(hold, now):
                    self._set_hold(kind, None)
                    self.auto_releases += 1
                    gone.append(kind)
        return gone

    @property
    def flash_held(self) -> bool:
        return self._flash is not None

    @property
    def strobe_held(self) -> bool:
        return self._strobe is not None

    @staticmethod
    def strobe_on(hold: _Hold, rate_hz: float, now: float) -> bool:
        """Whether a held strobe is in the lit part of its cycle."""
        if rate_hz <= 0.0:
            return False
        phase = ((now - hold.pressed_at) * rate_hz) % 1.0
        return phase < STROBE_DUTY

    # ------------------------------------------------------------------
    # Render
    # ------------------------------------------------------------------

    def active(self, now: Optional[float] = None) -> bool:
        """Whether apply would change anything at all."""
        now = self.now() if now is None else now
        return bool(
            self._frozen is not None
            or self._thawing is not None
            or self._colour is not None
            or (self._colour_from is not None and now - self._colour_at < COLOUR_FADE_S)
            or self._flash is not None
            or self._strobe is not None
            or self.blackout_level(now) < 1.0
        )

    def apply(self, manager, now: Optional[float] = None,
              flash_limit_hz: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """The fixtures to render this frame, or None to render the live ones.

        Returns shallow copies of the live fixtures with the overrides written
        into them; the live fixtures are never touched.
        """
        now = self.now() if now is None else now
        with self._lock:
            self.expire(now)
            if not self.active(now):
                self._colour_from = None
                return None
            fixtures: Mapping[str, Any] = getattr(manager, 'fixtures', {}) or {}

            group_cache: Dict[Optional[str], set] = {}

            def members(group: Optional[str]) -> set:
                if group not in group_cache:
                    group_cache[group] = group_members(manager, group)
                return group_cache[group]

            colour_share = min(1.0, max(0.0, (now - self._colour_at) / COLOUR_FADE_S))
            if colour_share >= 1.0:
                self._colour_from = None
            rate = strobe_rate_hz(strobe_cap_hz(flash_limit_hz))
            strobe_lit = self._strobe is not None and self.strobe_on(self._strobe, rate, now)
            light = self.blackout_level(now)

            out: Dict[str, Any] = {}
            for fid, fixture in fixtures.items():
                state = self._base_state(fid, fixture, now)

                if _is_colour_capable(fixture) and (self._colour is not None or self._colour_from is not None):
                    target = self._colour_for(self._colour, fid, members, state)
                    if colour_share < 1.0:
                        start = self._colour_for(self._colour_from, fid, members, state)
                        for f in COLOUR_FIELDS:
                            state[f] = start[f] + (target[f] - start[f]) * colour_share
                    else:
                        state.update(target)

                if self._flash is not None and fid in members(self._flash.group):
                    _full_on(state)
                # With strobing switched off by the venue the rate is zero and
                # a held strobe does nothing at all, rather than hold the group dark.
                if self._strobe is not None and rate > 0.0 and fid in members(self._strobe.group):
                    _full_on(state)
                    if not strobe_lit:
                        # On a fixture with no dimmer channel the renderer
                        # scales its colour by `dimmer`, so 0 is dark there too.
                        state['dimmer'] = 0.0

                if light < 1.0:
                    state['dimmer'] = state['dimmer'] * light

                shadow = copy.copy(fixture)
                for name, value in state.items():
                    setattr(shadow, name, value)
                out[fid] = shadow
            return out

    # ------------------------------------------------------------------

    def status(self, now: Optional[float] = None,
               flash_limit_hz: Optional[float] = None) -> Dict[str, Any]:
        now = self.now() if now is None else now
        with self._lock:
            self.expire(now)
            cap = strobe_cap_hz(flash_limit_hz)
            colour = self._colour
            return {
                'blackout': {
                    'active': self._blackout,
                    'level': round(self.blackout_level(now), 3),
                    'fade_s': BLACKOUT_FADE_S,
                },
                'freeze': {
                    'active': self._frozen is not None,
                    'releasing': self._frozen is None and self._thawing is not None
                    and now - self._thaw_at < FREEZE_RELEASE_S,
                    'release_s': FREEZE_RELEASE_S,
                },
                'colour': {
                    'active': colour is not None,
                    'name': colour.name if colour else None,
                    'rgb': [int(round(colour.levels[f] * 255)) for f in ('red', 'green', 'blue')]
                    if colour else None,
                    'group': colour.group if colour else None,
                    'fade_s': COLOUR_FADE_S,
                },
                'flash': _hold_status(self._flash),
                'strobe': {
                    **_hold_status(self._strobe),
                    'cap_hz': cap,
                    'rate_hz': round(strobe_rate_hz(cap), 3),
                    # The venue has strobing switched off: holding does nothing.
                    'blocked': strobe_rate_hz(cap) <= 0.0,
                },
                'deadman_s': DEADMAN_S,
                'auto_releases': self.auto_releases,
            }


def _hold_status(hold: Optional[_Hold]) -> Dict[str, Any]:
    return {'active': hold is not None, 'group': hold.group if hold else None}


def _full_on(state: Dict[str, float]) -> None:
    """Full intensity, shutter open. A fixture showing black is flashed white."""
    state['dimmer'] = 1.0
    state['strobe'] = 0.0
    if max(state[f] for f in COLOUR_FIELDS) <= 0.02:
        state['red'] = state['green'] = state['blue'] = state['white'] = 1.0


def _group_key(group: Optional[str]) -> Optional[str]:
    """None for the whole rig, else the group's key."""
    text = str(group or '').strip()
    return None if not text or text.lower() == ALL_GROUP else text


def group_members(manager, group: Optional[str]) -> set:
    """Ids of the fixtures in a group; the whole rig for None.

    An unknown group is empty. Flashing the whole room because a group name
    was mistyped is the wrong way to fail.
    """
    fixtures = getattr(manager, 'fixtures', {}) or {}
    if group is None:
        return set(fixtures)
    groups = getattr(manager, 'groups', {}) or {}
    entry = groups.get(group)
    if entry is None:
        return set()
    return {fid for fid in getattr(entry, 'fixture_ids', []) if fid in fixtures}


def group_choices(manager) -> List[Dict[str, Any]]:
    """The groups an operator can pick, with how many fixtures each holds."""
    fixtures = getattr(manager, 'fixtures', {}) or {}
    out = [{'id': ALL_GROUP, 'name': 'All fixtures', 'count': len(fixtures)}]
    for key, entry in (getattr(manager, 'groups', {}) or {}).items():
        if key == ALL_GROUP:
            continue
        count = len([fid for fid in getattr(entry, 'fixture_ids', []) if fid in fixtures])
        if count:
            out.append({'id': key, 'name': getattr(entry, 'name', key), 'count': count})
    return out
