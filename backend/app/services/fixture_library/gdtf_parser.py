"""
GDTF File Parser
=================

Parses GDTF (General Device Type Format) fixture files.
GDTF files are ZIP archives containing a description.xml with
fixture definitions conforming to the DIN SPEC 15800 standard.
"""

import io
import logging
import re
import zipfile
from typing import Dict, Any, List, Optional
from xml.etree import ElementTree

from app.models.fixture import FixtureType, ChannelType
from app.services.dmx.fixture_realism import lamp_from_text
from app.services.fixture_library.xml_safety import parse_xml

logger = logging.getLogger(__name__)

# Map GDTF geometry types to our fixture types
GDTF_GEOMETRY_TYPE_MAP = {
    "Spot": FixtureType.SPOT,
    "Wash": FixtureType.WASH,
    "Beam": FixtureType.BEAM,
    "Strobe": FixtureType.STROBE,
    "Moving Head": FixtureType.MOVING_HEAD,
    "LED Bar": FixtureType.LED_BAR,
    "LED Panel": FixtureType.LED_PAR,
    "Dimmer": FixtureType.DIMMER,
    "Laser": FixtureType.LASER,
    "Effect": FixtureType.EFFECT,
}

# Map GDTF channel function attributes to our ChannelType
GDTF_CHANNEL_FUNCTION_MAP = {
    "Dimmer": ChannelType.DIMMER,
    "Pan": ChannelType.PAN,
    "Tilt": ChannelType.TILT,
    "PanRotate": ChannelType.PAN,
    "TiltRotate": ChannelType.TILT,
    "PositionMSpeed": ChannelType.SPEED,
    "Gobo": ChannelType.GOBO,
    "Gobo1": ChannelType.GOBO,
    "Gobo2": ChannelType.GOBO2,
    "GoboWheel": ChannelType.GOBO,
    "GoboSpin": ChannelType.GOBO_ROTATION,
    "Color": ChannelType.COLOR_WHEEL,
    "Color1": ChannelType.COLOR_WHEEL,
    "Color2": ChannelType.COLOR_WHEEL,
    "ColorWheel": ChannelType.COLOR_WHEEL,
    "ColorAdd_R": ChannelType.RED,
    "ColorAdd_G": ChannelType.GREEN,
    "ColorAdd_B": ChannelType.BLUE,
    "ColorAdd_W": ChannelType.WHITE,
    "ColorAdd_WW": ChannelType.WHITE,
    "ColorAdd_CW": ChannelType.WHITE,
    "ColorAdd_A": ChannelType.AMBER,
    "ColorAdd_RY": ChannelType.AMBER,
    "ColorAdd_GY": ChannelType.LIME,
    "ColorAdd_UV": ChannelType.UV,
    # ColorAdd_* are additive emitters: driving one through the renderer's
    # subtractive complement would light it fully at blackout. The engine has no
    # additive cyan/magenta/yellow state, so those emitters stay unaddressed.
    "ColorAdd_C": ChannelType.OTHER,
    "ColorAdd_M": ChannelType.OTHER,
    "ColorAdd_Y": ChannelType.OTHER,
    "ColorSub_R": ChannelType.RED,
    "ColorSub_G": ChannelType.GREEN,
    "ColorSub_B": ChannelType.BLUE,
    "ColorSub_C": ChannelType.CYAN,
    "ColorSub_M": ChannelType.MAGENTA,
    "ColorSub_Y": ChannelType.YELLOW,
    "CTO": ChannelType.CTO,
    "CTB": ChannelType.CTB,
    "Shutter": ChannelType.SHUTTER,
    "ShutterStrobe": ChannelType.STROBE,
    "Strobe": ChannelType.STROBE,
    "StrobeDuration": ChannelType.STROBE,
    "StrobeFrequency": ChannelType.STROBE,
    "Prism": ChannelType.PRISM,
    "PrismRotation": ChannelType.PRISM,
    "Focus": ChannelType.FOCUS,
    "Zoom": ChannelType.ZOOM,
    "Frost": ChannelType.FROST,
    "Iris": ChannelType.IRIS,
    "AnimationWheel": ChannelType.ANIMATION,
    "AnimationIndexRotate": ChannelType.ANIMATION,
    "AnimationIndexRotateMode": ChannelType.ANIMATION,
    "Blade": ChannelType.FRAMING,
    "BladeSoft": ChannelType.FRAMING,
    "KeyStone": ChannelType.FRAMING,
    "ShaperRot": ChannelType.FRAMING,
    "ShaperMacros": ChannelType.FRAMING,
    "ShaperMacrosSpeed": ChannelType.SPEED,
    "Speed": ChannelType.SPEED,
    "Effects": ChannelType.EFFECT,
    "Macro": ChannelType.MACRO,
    "Maintenance": ChannelType.OTHER,
    "NoFunction": ChannelType.OTHER,
    "NoFeature": ChannelType.OTHER,
}

# GDTF numbers repeated features inline ("Gobo2PosRotate", "Frost3PulseOpen")
_INDEXED_ATTRIBUTE_RE = re.compile(r"^(?P<base>[A-Za-z_]+?)(?P<index>\d+)(?P<rest>[A-Za-z_]*)$")

# Checked in order; the first substring to appear in the attribute wins
_ATTRIBUTE_KEYWORDS = (
    ("cto", ChannelType.CTO),
    ("ctb", ChannelType.CTB),
    ("iris", ChannelType.IRIS),
    ("frost", ChannelType.FROST),
    ("animation", ChannelType.ANIMATION),
    ("blade", ChannelType.FRAMING),
    ("shaper", ChannelType.FRAMING),
    ("keystone", ChannelType.FRAMING),
    ("framing", ChannelType.FRAMING),
    ("cyan", ChannelType.CYAN),
    ("magenta", ChannelType.MAGENTA),
    ("yellow", ChannelType.YELLOW),
    ("lime", ChannelType.LIME),
    ("indigo", ChannelType.INDIGO),
    ("red", ChannelType.RED),
    ("green", ChannelType.GREEN),
    ("blue", ChannelType.BLUE),
    ("white", ChannelType.WHITE),
    ("amber", ChannelType.AMBER),
    ("uv", ChannelType.UV),
    ("prism", ChannelType.PRISM),
    ("gobo", ChannelType.GOBO),
    ("strobe", ChannelType.STROBE),
    ("shutter", ChannelType.SHUTTER),
    ("color", ChannelType.COLOR_WHEEL),
    ("zoom", ChannelType.ZOOM),
    ("focus", ChannelType.FOCUS),
    ("dimmer", ChannelType.DIMMER),
    ("intensity", ChannelType.DIMMER),
    ("pan", ChannelType.PAN),
    ("tilt", ChannelType.TILT),
    ("macro", ChannelType.MACRO),
    ("speed", ChannelType.SPEED),
    ("effect", ChannelType.EFFECT),
)

_FINE_SUFFIXES = {1: "Fine", 2: "Ultra", 3: "Extra"}

# The GDTF attribute that positions an axis. PanRotate/TiltRotate share the
# feature but declare an angular speed, so they can never describe travel.
POSITION_ATTRIBUTES = {
    ChannelType.PAN: frozenset({"Pan"}),
    ChannelType.TILT: frozenset({"Tilt"}),
}

# ChannelFunction's schema defaults are PhysicalFrom=0/PhysicalTo=1, and
# exporters write them out; a span outside these bounds is not a head's travel.
MIN_TRAVEL_DEGREES = 5.0
MAX_TRAVEL_DEGREES = 1080.0


def _resolve_indexed_attribute(base: str, index: int, rest: str) -> Optional[ChannelType]:
    """Resolve a GDTF attribute that carries a feature index."""
    rotating = "Rotate" in rest or "Spin" in rest

    if base == "Gobo":
        if index >= 2:
            return ChannelType.GOBO2_ROTATION if rotating else ChannelType.GOBO2
        return ChannelType.GOBO_ROTATION if rotating else ChannelType.GOBO
    if base == "Color":
        return ChannelType.COLOR_WHEEL
    if base == "ColorMacro":
        return ChannelType.MACRO
    if base == "Shutter":
        if "Strobe" in rest or "Pulse" in rest or "Random" in rest:
            return ChannelType.STROBE
        return ChannelType.SHUTTER

    return GDTF_CHANNEL_FUNCTION_MAP.get(base + rest) or GDTF_CHANNEL_FUNCTION_MAP.get(base)


def _resolve_channel_type(attribute: str) -> ChannelType:
    """Resolve GDTF attribute name to our ChannelType."""
    attribute = (attribute or "").strip()
    if not attribute:
        return ChannelType.OTHER

    direct = GDTF_CHANNEL_FUNCTION_MAP.get(attribute)
    if direct is not None:
        return direct

    # The MSpeed family times a move; it does not drive the feature it names.
    if attribute.lower().endswith("mspeed"):
        return ChannelType.SPEED

    indexed = _INDEXED_ATTRIBUTE_RE.match(attribute)
    if indexed is not None:
        resolved = _resolve_indexed_attribute(
            indexed.group("base"),
            int(indexed.group("index")),
            indexed.group("rest"),
        )
        if resolved is not None:
            return resolved

    attr_lower = attribute.lower()
    for keyword, channel_type in _ATTRIBUTE_KEYWORDS:
        if keyword in attr_lower:
            return channel_type

    return ChannelType.OTHER


def attribute_is_known(attribute: str) -> bool:
    """Whether this build has a meaning for a GDTF attribute.

    An attribute listed in the map is known even where it is deliberately left
    unaddressed (NoFunction, the additive cyan/magenta/yellow emitters). One
    that resolves to nothing is kept on the profile under its own name and
    typed "other", so the slot is counted and never written.
    """
    attribute = (attribute or "").strip()
    if not attribute:
        return False
    if attribute in GDTF_CHANNEL_FUNCTION_MAP:
        return True
    return _resolve_channel_type(attribute) is not ChannelType.OTHER


def _fine_channel_type(coarse: ChannelType) -> ChannelType:
    """The dedicated fine type for a coarse type, or the coarse type itself."""
    try:
        return ChannelType(f"{coarse.value}_fine")
    except ValueError:
        return coarse


def _strip_namespaces(root: ElementTree.Element) -> None:
    for element in root.iter():
        if isinstance(element.tag, str) and element.tag.startswith("{"):
            element.tag = element.tag.split("}", 1)[1]
        for key in [k for k in element.attrib if k.startswith("{")]:
            element.attrib[key.split("}", 1)[1]] = element.attrib.pop(key)


def _parse_offsets(raw: Optional[str]) -> List[int]:
    """GDTF Offset is a comma separated list of 1-based DMX slots, coarse first."""
    if not raw:
        return []

    slots = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        try:
            slot = int(part)
        except ValueError:
            return []
        if slot < 1:
            return []
        slots.append(slot)

    return slots


def _parse_dmx_value(raw: Optional[str]) -> Optional[int]:
    """GDTF DMXValue is "<value>/<byte count>"; reduce it to its coarse byte."""
    if raw is None:
        return None

    text = raw.strip()
    if not text:
        return None

    byte_count = 1
    if "/" in text:
        text, _, suffix = text.partition("/")
        digits = "".join(c for c in suffix if c.isdigit())
        if digits:
            byte_count = max(1, int(digits))

    try:
        value = int(text.strip())
    except ValueError:
        return None

    if byte_count > 1:
        value >>= 8 * (byte_count - 1)
    return max(0, min(255, value))


def _channel_functions(ch_el: ElementTree.Element) -> List[ElementTree.Element]:
    functions = []
    for logical in ch_el.findall("LogicalChannel"):
        functions.extend(logical.findall("ChannelFunction"))
    return functions


def _function_attribute(func: ElementTree.Element, fallback: str) -> str:
    return func.get("Attribute") or fallback


def _extract_value_ranges(ch_el: ElementTree.Element) -> Optional[List[Dict[str, Any]]]:
    """Turn ChannelSet entries into named DMX ranges on the coarse byte."""
    functions = []
    for func in _channel_functions(ch_el):
        start = _parse_dmx_value(func.get("DMXFrom"))
        functions.append((0 if start is None else start, func))
    functions.sort(key=lambda item: item[0])

    ranges: List[Dict[str, Any]] = []
    for index, (func_start, func) in enumerate(functions):
        func_end = functions[index + 1][0] - 1 if index + 1 < len(functions) else 255
        if func_end < func_start:
            func_end = func_start

        sets = []
        for ch_set in func.findall("ChannelSet"):
            start = _parse_dmx_value(ch_set.get("DMXFrom"))
            sets.append((func_start if start is None else start, ch_set))
        sets.sort(key=lambda item: item[0])

        for set_index, (start, ch_set) in enumerate(sets):
            end = sets[set_index + 1][0] - 1 if set_index + 1 < len(sets) else func_end
            name = (ch_set.get("Name") or "").strip()
            if not name:
                continue
            ranges.append({
                "name": name,
                "min_value": start,
                "max_value": max(start, end),
            })

    return ranges or None


def _claim_slot(slots: Dict[int, Dict[str, Any]], mode_name: str, slot: int, row: Dict[str, Any]) -> None:
    if slot in slots:
        logger.warning(
            "GDTF mode '%s' declares DMX slot %d twice ('%s' and '%s'); keeping the first",
            mode_name, slot, slots[slot]["name"], row["name"],
        )
        return
    slots[slot] = row


def _lamp_type(fixture_type_el: ElementTree.Element) -> Optional[str]:
    """D9: the first lamp a Beam geometry's LampType names, or None."""
    for beam in fixture_type_el.iter("Beam"):
        lamp = lamp_from_text(beam.get("LampType"))
        if lamp:
            return lamp
    return None


def _physical_span(ch_el: ElementTree.Element, attribute: str, wanted: ChannelType) -> Optional[float]:
    """Widest plausible physical travel declared by this channel, in degrees."""
    positional = POSITION_ATTRIBUTES[wanted]
    span = None
    for func in _channel_functions(ch_el):
        if _function_attribute(func, attribute).strip() not in positional:
            continue
        raw_from = func.get("PhysicalFrom")
        raw_to = func.get("PhysicalTo")
        if raw_from is None or raw_to is None:
            continue
        try:
            candidate = abs(float(raw_to) - float(raw_from))
        except (TypeError, ValueError):
            continue
        if not MIN_TRAVEL_DEGREES <= candidate <= MAX_TRAVEL_DEGREES:
            continue
        if span is None or candidate > span:
            span = candidate
    return span


# D12c: GDTF names a gobo wheel's functions by attribute. "Gobo1" selects a
# slot and holds it; "Gobo1SelectShake" / "Gobo1WheelShake" shake it; every
# other suffix (SelectSpin, SelectEffects, WheelSpin, WheelRandom, WheelAudio,
# WheelIndex, Pos, PosRotate) moves the wheel or the gobo.
_GOBO_FUNCTION_RE = re.compile(r"^Gobo(?P<wheel>\d*)(?P<rest>[A-Za-z_]*)$")
_PRISM_FUNCTION_RE = re.compile(r"^Prism(?P<index>\d*)$")


def _function_spans(ch_el: ElementTree.Element) -> List[tuple]:
    """(start, end, ChannelFunction) for each function, by DMXFrom; the last ends at 255."""
    functions = []
    for func in _channel_functions(ch_el):
        start = _parse_dmx_value(func.get("DMXFrom"))
        functions.append((0 if start is None else start, func))
    functions.sort(key=lambda item: item[0])
    spans = []
    for index, (start, func) in enumerate(functions):
        end = functions[index + 1][0] - 1 if index + 1 < len(functions) else 255
        spans.append((start, max(start, end), func))
    return spans


def _set_spans(func: ElementTree.Element, func_start: int, func_end: int) -> List[tuple]:
    """(start, end, ChannelSet) for each set in a function, by DMXFrom."""
    sets = []
    for ch_set in func.findall("ChannelSet"):
        start = _parse_dmx_value(ch_set.get("DMXFrom"))
        sets.append((func_start if start is None else start, ch_set))
    sets.sort(key=lambda item: item[0])
    spans = []
    for index, (start, ch_set) in enumerate(sets):
        end = sets[index + 1][0] - 1 if index + 1 < len(sets) else func_end
        spans.append((start, max(start, min(end, func_end)), ch_set))
    return spans


def _wheel_slots(fixture_type_el: ElementTree.Element) -> Dict[str, List[str]]:
    """Each <Wheel>'s slot names, in order (a ChannelSet's WheelSlotIndex counts from 1)."""
    wheels: Dict[str, List[str]] = {}
    wheels_el = fixture_type_el.find("Wheels")
    if wheels_el is None:
        return wheels
    for wheel in wheels_el.findall("Wheel"):
        wheels[wheel.get("Name", "")] = [
            (slot.get("Name") or "").strip() for slot in wheel.findall("Slot")
        ]
    return wheels


def _slot_index(ch_set: ElementTree.Element) -> Optional[int]:
    try:
        index = int(ch_set.get("WheelSlotIndex", ""))
    except (TypeError, ValueError):
        return None
    return index if index >= 1 else None


def _gobo_wheel(fixture_type_el: ElementTree.Element, dmx_modes: List[ElementTree.Element]) -> Optional[Dict[str, Any]]:
    """D12c: the first gobo wheel's slot table (`gobo_wheel.GoboWheelTable`), or None.

    Read from the first mode that carries the wheel. The static slots are the
    ChannelSets of the plain select function ("Gobo1"), named from the wheel
    the function links to; every shake function is a shake range and every
    other gobo function a scroll range, whatever its sets are called (a shake
    function's sets carry the same slot names as the static ones)."""
    from app.services.fixture_library.gobo_wheel import GoboWheelTable, tag_for

    wheels = _wheel_slots(fixture_type_el)
    for dmx_mode in dmx_modes:
        gobo_el = prism_el = None
        for ch_el in dmx_mode.findall(".//DMXChannel"):
            if not _parse_offsets(ch_el.get("Offset")):
                continue
            attribute = ""
            for logical in ch_el.findall("LogicalChannel"):
                attribute = logical.get("Attribute", "") or attribute
            channel_type = _resolve_channel_type(attribute)
            if channel_type == ChannelType.GOBO and gobo_el is None:
                gobo_el = ch_el
            elif (channel_type == ChannelType.PRISM and prism_el is None
                  and _PRISM_FUNCTION_RE.match(attribute.strip())):
                prism_el = ch_el
        if gobo_el is None:
            continue

        open_span = None
        slots: List[Dict[str, Any]] = []
        shake: List[List[int]] = []
        scroll: List[List[int]] = []
        for start, end, func in _function_spans(gobo_el):
            match = _GOBO_FUNCTION_RE.match((func.get("Attribute") or "").strip())
            if match is None:
                continue          # NoFeature and the like: never picked, never needed
            rest = match.group("rest")
            if "Shake" in rest:
                shake.append([start, end])
                continue
            if rest:
                scroll.append([start, end])
                continue
            names = wheels.get(func.get("Wheel", ""), [])
            # A wheel's first slot is usually Open; the gobos count from the next.
            first_open = bool(names) and names[0].lower() == "open"
            for set_start, set_end, ch_set in _set_spans(func, start, end):
                index = _slot_index(ch_set)
                if index is None:
                    continue      # a set that names no slot holds no gobo still
                name = (names[index - 1] if index <= len(names) else "") or \
                    (ch_set.get("Name") or "").strip()
                if name.lower() == "open":
                    open_span = open_span or [set_start, set_end]
                    continue
                number = index - 1 if first_open else index
                slots.append({
                    "index": number, "min": set_start, "max": set_end,
                    "name": name or f"Gobo {number}", "tag": tag_for(name),
                })

        prism = None
        if prism_el is not None:
            prism_in = prism_out = None
            for start, end, func in _function_spans(prism_el):
                attribute = (func.get("Attribute") or "").strip()
                if _PRISM_FUNCTION_RE.match(attribute):
                    prism_in = prism_in or [start, end]
                elif attribute in ("NoFeature", "NoFunction") or "open" in (func.get("Name") or "").lower():
                    prism_out = prism_out or [start, end]
            if prism_in:
                prism = {"in": prism_in, "out": prism_out}

        table = GoboWheelTable.from_dict({
            "source": "gdtf", "open": open_span, "slots": slots,
            "shake": shake, "scroll": scroll, "prism": prism,
        })
        return table.to_dict() if table is not None else None
    return None


def parse_gdtf(file_content: bytes) -> Dict[str, Any]:
    """Parse a GDTF file and return a dict compatible with FixtureCreate schema.

    Args:
        file_content: Raw bytes of the .gdtf file (ZIP format)

    Returns:
        Dict compatible with FixtureCreate schema

    Raises:
        ValueError: If the file is not a valid GDTF archive
    """
    try:
        with zipfile.ZipFile(io.BytesIO(file_content)) as zf:
            # Find description.xml
            desc_name = None
            for name in zf.namelist():
                if name.lower().rsplit("/", 1)[-1] == "description.xml":
                    desc_name = name
                    break

            if not desc_name:
                raise ValueError("No description.xml found in GDTF archive")

            xml_content = zf.read(desc_name)
    except zipfile.BadZipFile:
        raise ValueError("Invalid GDTF file - not a valid ZIP archive")

    root = parse_xml(xml_content, "GDTF XML")

    _strip_namespaces(root)

    fixture_type_el = root.find(".//FixtureType")
    if fixture_type_el is None:
        if root.tag != "FixtureType":
            raise ValueError("No FixtureType element found in GDTF description")
        fixture_type_el = root

    # Extract basic info
    name = fixture_type_el.get("Name", "Unknown")
    manufacturer = fixture_type_el.get("Manufacturer", "Unknown")
    fixture_type_id = fixture_type_el.get("FixtureTypeID", "")

    # Determine fixture type
    fixture_type = FixtureType.OTHER
    short_name = fixture_type_el.get("ShortName", "").lower()
    for key, ft in GDTF_GEOMETRY_TYPE_MAP.items():
        if key.lower() in short_name or key.lower() in name.lower():
            fixture_type = ft
            break

    # Extract physical properties
    physical_el = fixture_type_el.find(".//PhysicalDescriptions")
    weight = None
    power = None
    beam_angle = None

    if physical_el is not None:
        props = physical_el.find("Properties")
        if props is not None:
            weight_el = props.find("Weight")
            if weight_el is not None:
                try:
                    weight = float(weight_el.get("Value", "0"))
                except (ValueError, TypeError):
                    pass

            power_el = props.find("PowerConsumption")
            if power_el is not None:
                try:
                    power = float(power_el.get("Value", "0"))
                except (ValueError, TypeError):
                    pass

        # Beam angle from emitter
        emitters = physical_el.findall(".//Emitter")
        for emitter in emitters:
            beam = emitter.find("BeamAngle")
            if beam is not None:
                try:
                    beam_angle = float(beam.get("Value", "0"))
                except (ValueError, TypeError):
                    pass

    # Extract DMX modes
    dmx_modes = fixture_type_el.findall(".//DMXModes/DMXMode")
    modes = []

    has_rgb = False
    has_cmy = False
    has_color_wheel = False
    pan_range = None
    tilt_range = None

    for dmx_mode in dmx_modes:
        mode_name = dmx_mode.get("Name", "Default")
        channels_els = dmx_mode.findall(".//DMXChannel")

        slots: Dict[int, Dict[str, Any]] = {}

        for ch_el in channels_els:
            offsets = _parse_offsets(ch_el.get("Offset"))
            if not offsets:
                continue

            geometry = ch_el.get("Geometry", "")

            attribute = ""
            for logical in ch_el.findall("LogicalChannel"):
                attribute = logical.get("Attribute", "")
                if not attribute:
                    for ch_func in logical.findall("ChannelFunction"):
                        attribute = ch_func.get("Attribute", "")
                        if attribute:
                            break
                if attribute:
                    break

            channel_type = _resolve_channel_type(attribute)
            channel_name = attribute or geometry or f"Channel {offsets[0]}"
            known = attribute_is_known(attribute)

            # Track color capabilities
            if channel_type in (ChannelType.RED, ChannelType.GREEN, ChannelType.BLUE):
                has_rgb = True
            if channel_type in (ChannelType.CYAN, ChannelType.MAGENTA, ChannelType.YELLOW):
                has_cmy = True
            if channel_type == ChannelType.COLOR_WHEEL:
                has_color_wheel = True

            if channel_type == ChannelType.PAN:
                span = _physical_span(ch_el, attribute, ChannelType.PAN)
                if span is not None and (pan_range is None or span > pan_range):
                    pan_range = span
            elif channel_type == ChannelType.TILT:
                span = _physical_span(ch_el, attribute, ChannelType.TILT)
                if span is not None and (tilt_range is None or span > tilt_range):
                    tilt_range = span

            coarse_number = offsets[0]
            _claim_slot(slots, mode_name, coarse_number, {
                "channel_number": coarse_number,
                "channel_type": channel_type.value,
                "name": channel_name,
                "default_value": 0,
                "is_fine": False,
                "coarse_channel": None,
                "value_ranges": _extract_value_ranges(ch_el),
                "attribute": attribute,
                "attribute_known": known,
            })

            fine_type = _fine_channel_type(channel_type)
            for depth, slot in enumerate(offsets[1:], start=1):
                _claim_slot(slots, mode_name, slot, {
                    "channel_number": slot,
                    "channel_type": fine_type.value,
                    "name": f"{channel_name} {_FINE_SUFFIXES.get(depth, f'Fine {depth}')}",
                    "default_value": 0,
                    "is_fine": True,
                    "coarse_channel": coarse_number,
                    "value_ranges": None,
                    "attribute": attribute,
                    "attribute_known": known,
                })

        if slots:
            modes.append({
                "name": mode_name,
                "channel_count": max(slots),
                "channels": [slots[slot] for slot in sorted(slots)],
            })

    if not modes:
        logger.warning(
            "GDTF '%s %s' declares no usable DMX mode", manufacturer, name
        )

    result = {
        "manufacturer": manufacturer,
        "model": name,
        "fixture_type": fixture_type.value,
        "gdtf_id": fixture_type_id or None,
        "weight": weight,
        "power": power,
        "beam_angle": beam_angle,
        "has_rgb": has_rgb,
        "has_cmy": has_cmy,
        "has_color_wheel": has_color_wheel,
        "source": "gdtf",
        "modes": modes,
        # The type hints a GDTF carries besides its name, as written.
        "short_name": fixture_type_el.get("ShortName", ""),
        "long_name": fixture_type_el.get("LongName", ""),
        "description": fixture_type_el.get("Description", ""),
        # D9: the lamp its Beam geometry names (LampType: LED, Discharge,
        # Tungsten, Halogen), None when it names none we know.
        "lamp_type": _lamp_type(fixture_type_el),
        # D12c: the first gobo wheel's slot table, None when the file gives no
        # static slots for it.
        "gobo_wheel": _gobo_wheel(fixture_type_el, dmx_modes),
    }

    # Travel the file does not declare is left to the profile default rather than
    # written as None, which no FixtureCreate field accepts.
    if pan_range is not None:
        result["pan_range"] = pan_range
    if tilt_range is not None:
        result["tilt_range"] = tilt_range

    return result
