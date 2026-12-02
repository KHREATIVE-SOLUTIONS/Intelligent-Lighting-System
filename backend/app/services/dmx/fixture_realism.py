"""
Fixture realism (D9)
====================

Two things a fixture does with a level that the bytes alone do not say.

**The dimmer curve** maps the level the show asks for onto the byte the
fixture is sent. It is applied once, in the G2 output stage, after the grand
master and before the flash limiter (`OutputStage.set_patch(dimmer_curves=)`),
so the limiter judges the bytes that really go out. Every curve sends 0 as
exactly 0 and full as exactly 255, sends anything above 0 as at least 1, and
never goes down as the level goes up.

**The lamp response** is how fast the light itself follows its byte: an LED is
instant, a tungsten filament takes a few hundred milliseconds to glow up and
longer to cool, a discharge lamp's mechanical dimmer a few tens. It is a model
of the fixture, used by the 3D previs. Nothing in the output path reads it, so
it adds no latency to the wire: a 0-to-full step still goes out on one frame.

Both live on the fixture profile (`fixtures.dimmer_curve`, `lamp_type`,
`rise_ms`, `fall_ms`). Unset means the default for the profile's lamp, and the
lamp, unless the profile names it, is read from evidence: a conventional
dimmer type, or words like "halogen" or "MSD" in the model or categories.
Without evidence a fixture is an LED, which is what nearly every rig is, and
an LED's defaults change nothing on the wire.
"""

from __future__ import annotations

import math
import re
from typing import Any, Dict, Iterable, Optional

import numpy as np


# ---------------------------------------------------------------------------
# Curves
# ---------------------------------------------------------------------------

CURVE_NONE = "none"                    # raw: the fixture's own curve, bytes untouched
CURVE_LINEAR = "linear"
CURVE_SQUARE = "square"                # square law, slow start: x^2
CURVE_INVERSE_SQUARE = "inverse_square"  # fast start: 1 - (1 - x)^2
CURVE_S = "s_curve"                    # smoothstep: 3x^2 - 2x^3

CURVES = (CURVE_NONE, CURVE_LINEAR, CURVE_SQUARE, CURVE_INVERSE_SQUARE, CURVE_S)

CURVE_LABELS = {
    CURVE_NONE: "None (raw)",
    CURVE_LINEAR: "Linear",
    CURVE_SQUARE: "Square law",
    CURVE_INVERSE_SQUARE: "Inverse square",
    CURVE_S: "S-curve",
}

# Curves that leave every byte as it is. The stage skips them.
IDENTITY_CURVES = frozenset((CURVE_NONE, CURVE_LINEAR))

_ALIASES = {
    "raw": CURVE_NONE,
    "off": CURVE_NONE,
    "square_law": CURVE_SQUARE,
    "squared": CURVE_SQUARE,
    "inverse_square_law": CURVE_INVERSE_SQUARE,
    "inverse": CURVE_INVERSE_SQUARE,
    "s": CURVE_S,
    "scurve": CURVE_S,
    "s-curve": CURVE_S,
}


def normalise_curve(name: Any) -> Optional[str]:
    """A curve's canonical name, or None if it is not one."""
    if name is None:
        return None
    key = str(name).strip().lower().replace(" ", "_")
    key = _ALIASES.get(key, key)
    return key if key in CURVES else None


def curve_value(name: str, x: float) -> float:
    """The curve as a function of 0-1. Unknown names are linear."""
    x = min(1.0, max(0.0, float(x)))
    if name == CURVE_SQUARE:
        return x * x
    if name == CURVE_INVERSE_SQUARE:
        return 1.0 - (1.0 - x) * (1.0 - x)
    if name == CURVE_S:
        return x * x * (3.0 - 2.0 * x)
    return x


_LUTS: Dict[str, np.ndarray] = {}


def curve_lut(name: Any) -> np.ndarray:
    """The curve as 256 bytes: `lut[byte asked for]` is the byte sent.

    0 is exactly 0 and 255 exactly 255 by construction, not by rounding luck;
    a level above 0 is never sent as 0, so a lamp that was asked to glow is
    never reported dark; and rounding a non-decreasing function keeps it
    non-decreasing.
    """
    curve = normalise_curve(name) or CURVE_LINEAR
    lut = _LUTS.get(curve)
    if lut is None:
        values = np.array([curve_value(curve, i / 255.0) for i in range(256)]) * 255.0
        lut = np.clip(np.floor(values + 0.5), 0, 255).astype(np.uint8)
        lut[1:] = np.maximum(lut[1:], 1)
        lut[0] = 0
        lut[255] = 255
        lut = np.maximum.accumulate(lut)
        lut.setflags(write=False)
        _LUTS[curve] = lut
    return lut


# ---------------------------------------------------------------------------
# Lamps and their response
# ---------------------------------------------------------------------------

LAMP_LED = "led"
LAMP_TUNGSTEN = "tungsten"
LAMP_DISCHARGE = "discharge"
LAMPS = (LAMP_LED, LAMP_TUNGSTEN, LAMP_DISCHARGE)

LAMP_LABELS = {
    LAMP_LED: "LED",
    LAMP_TUNGSTEN: "Tungsten",
    LAMP_DISCHARGE: "Discharge",
}

# Per lamp: the curve it gets unless the profile says otherwise, and how long
# its light takes to go from dark to full (rise) and back (fall).
#  - LED: the driver follows the byte within a frame. Instant.
#  - Tungsten: a filament's thermal lag, a few hundred ms up, longer down.
#    Square law, so a fader's travel looks even to the eye on a lamp whose
#    light rises faster than its power.
#  - Discharge: the arc never dims; a mechanical dimmer flag and shutter do,
#    in a few tens of ms.
LAMP_DEFAULTS: Dict[str, Dict[str, Any]] = {
    LAMP_LED: {"dimmer_curve": CURVE_LINEAR, "rise_ms": 0.0, "fall_ms": 0.0},
    LAMP_TUNGSTEN: {"dimmer_curve": CURVE_SQUARE, "rise_ms": 200.0, "fall_ms": 350.0},
    LAMP_DISCHARGE: {"dimmer_curve": CURVE_LINEAR, "rise_ms": 50.0, "fall_ms": 50.0},
}

# The longest response a profile may claim. Longer is not a lamp.
MAX_RESPONSE_MS = 5000.0

_ALIASES_LAMP = {
    "led": LAMP_LED,
    "laser": LAMP_LED,
    "tungsten": LAMP_TUNGSTEN,
    "halogen": LAMP_TUNGSTEN,
    "incandescent": LAMP_TUNGSTEN,
    "conventional": LAMP_TUNGSTEN,
    "discharge": LAMP_DISCHARGE,
    "arc": LAMP_DISCHARGE,
}

# Words that name a lamp, found in a model name, a category or an imported
# bulb type. Checked longest first; LED words before the others, since "LED
# Fresnel" is an LED.
_LED_WORDS = ("led", "cob", "laser")
_TUNGSTEN_WORDS = ("tungsten", "halogen", "incandescent", "par64", "par 64",
                   "par56", "par 56", "source four", "source 4", "fresnel", "birdie",
                   "quartz", "conventional")
_DISCHARGE_WORDS = ("discharge", "msd", "msr", "hmi", "hti", "platinum", "metal halide",
                    "arc lamp", "sirius")


def normalise_lamp(name: Any) -> Optional[str]:
    """A lamp's canonical name, or None if it is not one."""
    if name is None:
        return None
    key = str(name).strip().lower()
    if key in LAMPS:
        return key
    return _ALIASES_LAMP.get(key)


def lamp_from_text(*texts: Any) -> Optional[str]:
    """The lamp some free text names (a bulb type, a model, categories), or None."""
    words = " ".join(
        " ".join(str(t) for t in text) if isinstance(text, (list, tuple, set)) else str(text)
        for text in texts if text
    ).lower().replace("_", " ").replace("-", " ")
    tokens = set(re.findall(r"[a-z0-9]+", words))
    if not tokens:
        return None
    phrase = " " + " ".join(re.findall(r"[a-z0-9]+", words)) + " "

    def says(word: str) -> bool:
        return f" {word} " in phrase if " " in word else word in tokens

    if any(says(w) for w in _LED_WORDS) or "leds" in tokens:
        return LAMP_LED
    if any(says(w) for w in _TUNGSTEN_WORDS):
        return LAMP_TUNGSTEN
    if any(says(w) for w in _DISCHARGE_WORDS):
        return LAMP_DISCHARGE
    return None


def infer_lamp(fixture_type: Any = None, manufacturer: Any = None, model: Any = None,
               categories: Optional[Iterable[Any]] = None, has_rgb: Any = None) -> str:
    """The lamp a profile most likely has, from evidence only.

    An LED type (`led_par`, `led_bar`) or RGB emitters are an LED whatever
    the name says: an "RGBW PAR 64" is an LED in a PAR 64 can, and an RGB
    emitter is stronger evidence than a housing's name. A conventional
    dimmer type is tungsten by definition. After that the model name and
    categories are read for lamp words. Anything else is an LED: a moving
    head's type alone does not say whether it has a lamp.
    """
    type_key = getattr(fixture_type, "value", fixture_type)
    type_key = str(type_key or "").strip().lower()
    if type_key in ("led_par", "led_bar") or has_rgb is True:
        return LAMP_LED
    from_text = lamp_from_text(model, list(categories or []))
    if from_text is not None:
        return from_text
    if type_key == "dimmer":
        return LAMP_TUNGSTEN
    return LAMP_LED


def _as_ms(value: Any) -> Optional[float]:
    if value is None:
        return None
    try:
        ms = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(ms):
        return None
    return min(MAX_RESPONSE_MS, max(0.0, ms))


def resolve_realism(profile: Any) -> Dict[str, Any]:
    """What a profile's dimmer curve and lamp response are, defaults filled in.

    `profile` is a library row (or anything with the same attributes, or a
    dict). Each value says where it came from: `profile` when the profile set
    it, `default` when it is the lamp's default.
    """
    def get(name: str) -> Any:
        if isinstance(profile, dict):
            return profile.get(name)
        return getattr(profile, name, None)

    set_lamp = normalise_lamp(get("lamp_type"))
    lamp = set_lamp or infer_lamp(get("fixture_type"), get("manufacturer"), get("model"),
                                  get("categories"), get("has_rgb"))
    defaults = LAMP_DEFAULTS[lamp]

    set_curve = normalise_curve(get("dimmer_curve"))
    rise = _as_ms(get("rise_ms"))
    fall = _as_ms(get("fall_ms"))
    curve = set_curve or defaults["dimmer_curve"]
    rise_ms = rise if rise is not None else defaults["rise_ms"]
    fall_ms = fall if fall is not None else defaults["fall_ms"]
    return {
        "dimmer_curve": curve,
        "dimmer_curve_label": CURVE_LABELS[curve],
        "lamp_type": lamp,
        "lamp_label": LAMP_LABELS[lamp],
        "rise_ms": rise_ms,
        "fall_ms": fall_ms,
        # An LED that snaps: the previs draws it exactly as sent.
        "instant": rise_ms <= 0.0 and fall_ms <= 0.0,
        "source": {
            "dimmer_curve": "profile" if set_curve else "default",
            "lamp_type": "profile" if set_lamp else "inferred",
            "rise_ms": "profile" if rise is not None else "default",
            "fall_ms": "profile" if fall is not None else "default",
        },
    }


def apply_realism(fixture: Any, profile: Any) -> Dict[str, Any]:
    """Put a profile's resolved realism on an engine fixture. Returns it.

    The one place both the rig loader and a live profile edit go through.
    """
    realism = resolve_realism(profile)
    fixture.dimmer_curve = realism["dimmer_curve"]
    fixture.lamp_type = realism["lamp_type"]
    fixture.rise_ms = realism["rise_ms"]
    fixture.fall_ms = realism["fall_ms"]
    profile_id = profile.get("id") if isinstance(profile, dict) else getattr(profile, "id", None)
    if profile_id is not None:
        fixture.profile_id = profile_id
    return realism


def realism_options() -> Dict[str, Any]:
    """The choices, for an API or a form."""
    return {
        "curves": [{"value": c, "label": CURVE_LABELS[c]} for c in CURVES],
        "lamps": [{"value": l, "label": LAMP_LABELS[l], **LAMP_DEFAULTS[l]} for l in LAMPS],
        "max_response_ms": MAX_RESPONSE_MS,
    }
