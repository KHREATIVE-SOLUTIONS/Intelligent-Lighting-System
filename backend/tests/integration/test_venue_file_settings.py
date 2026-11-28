"""
Venue file settings over HTTP
=============================

The optional `settings` section of a venue file (docs/VENUE_FILE.md): this
PC's output target and remembered audio input. What matters to the operator:
the file remembers where the show went and what it listened to, loading it
never changes either on this PC, applying is their own choice, a device this
PC does not have is said plainly and never remembered, a bad section is
ignored with a reason while the rig still loads, and nothing is ever sent to a
device on the way.

Every test runs on a pretend PC: a DMX controller that never connects (its
socket records anything sent), a capture object that records any start, a
stubbed device list, and `audio_capture.json` in a temporary folder.
"""

import io
import json
import uuid
import zipfile

import pytest
from httpx import AsyncClient

from app.main import app
from app.models.fixture import Fixture, FixtureMode, FixtureType
from app.models.rig import Rig, RigFixture
from app.schemas.dmx import ArtNetConfig
from app.services.audio import capture_settings
from app.services.audio.system_audio_capture import SystemAudioCapture
from app.services.dmx.dmx_controller import DMXController
from app.services.rig import venue_file, venue_settings

EXPORT = "/api/rigs/{}/export/venue-file"
IMPORT = "/api/rigs/import/venue-file"
APPLY = "/api/rigs/import/venue-file/apply-settings"

LINE_IN = {"index": 3, "name": "Line In (Scarlett 2i2)", "hostapi": "Windows WASAPI",
           "max_input_channels": 2, "is_input": True}
LINE_IN_MME = {**LINE_IN, "index": 4, "hostapi": "MME"}
LOOPBACK = {"index": 7, "name": "Speakers (Realtek)", "hostapi": "Windows WASAPI",
            "is_loopback": True, "max_input_channels": 0}

VENUE_TARGET = {"protocol": "artnet", "ip_address": "10.0.0.50", "port": 6454, "broadcast": False,
                "net": 0, "subnet": 1, "universes": [0, 1]}


class Recorder:
    """A socket that keeps what would have gone out."""

    def __init__(self):
        self.sent = []

    def sendto(self, data, address):
        self.sent.append((data, address))

    def close(self):
        pass


class FakeCapture:
    """Stands in for SystemAudioCapture on app.state: records any start or stop."""

    def __init__(self):
        self.is_running = False
        self.calls = []

    def start(self, *args, **kwargs):
        self.calls.append(("start", args, kwargs))
        return True

    def stop(self):
        self.calls.append(("stop",))


@pytest.fixture
def pc(monkeypatch, tmp_path):
    """This pretend PC: output off and aimed at 2.0.0.10, audio on the loopback device."""
    controller = DMXController()
    controller.config = ArtNetConfig(ip_address="2.0.0.10", port=6454, broadcast=False, net=0, subnet=0,
                                     universes=[0])
    controller.socket = Recorder()
    controller.is_connected = False
    capture = FakeCapture()
    devices = [LINE_IN, LINE_IN_MME, LOOPBACK]

    monkeypatch.setattr(capture_settings, "settings_path", lambda data_dir=None: tmp_path / "audio_capture.json")
    monkeypatch.setattr(SystemAudioCapture, "list_devices", staticmethod(lambda: list(devices)))
    capture_settings.save(LOOPBACK["name"], running=True, hostapi=LOOPBACK["hostapi"])

    previous = {name: getattr(app.state, name, None) for name in ("dmx_controller", "audio_capture")}
    app.state.dmx_controller = controller
    app.state.audio_capture = capture

    class PC:
        pass

    state = PC()
    state.controller, state.capture, state.devices = controller, capture, devices
    state.audio_file = tmp_path / "audio_capture.json"
    yield state

    controller.is_connected = False
    for name, value in previous.items():
        if value is None:
            if hasattr(app.state, name):
                delattr(app.state, name)
        else:
            setattr(app.state, name, value)


def untouched(pc, config_before, audio_before):
    """Nothing about this PC's output or audio changed, and nothing was sent."""
    assert pc.controller.config.model_dump() == config_before
    assert pc.audio_file.read_bytes() == audio_before
    assert pc.controller.is_connected is False
    assert pc.controller.socket.sent == []
    assert pc.capture.calls == []


async def small_rig(db) -> Rig:
    profile = Fixture(manufacturer=f"Settings {uuid.uuid4().hex[:6]}", model="Par", fixture_type=FixtureType.MOVING_HEAD)
    db.add(profile)
    await db.flush()
    db.add(FixtureMode(fixture_id=profile.id, name="Basic", channel_count=8))
    rig = Rig(name=f"Settings rig {uuid.uuid4().hex[:8]}", universes=[])
    db.add(rig)
    await db.flush()
    db.add(RigFixture(rig_id=rig.id, fixture_id=profile.id, dmx_address=1, name="Par 1"))
    await db.flush()
    return rig


async def export(client, rig_id) -> bytes:
    response = await client.get(EXPORT.format(rig_id))
    assert response.status_code == 200, response.text
    return response.content


def document_of(content: bytes) -> dict:
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        return json.loads(zf.read(venue_file.VENUE_JSON))


def with_settings(content: bytes, settings) -> bytes:
    """The file with its settings section replaced (deleted for the sentinel ...)."""
    with zipfile.ZipFile(io.BytesIO(content)) as zf:
        members = {name: zf.read(name) for name in zf.namelist()}
    document = json.loads(members[venue_file.VENUE_JSON])
    if settings is ...:
        document.pop("settings", None)
    else:
        document["settings"] = settings
    members[venue_file.VENUE_JSON] = json.dumps(document).encode()
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as zf:
        for name, data in members.items():
            zf.writestr(name, data)
    return out.getvalue()


async def load(client, content: bytes):
    response = await client.post(IMPORT, files={"file": ("venue.ilsvenue", content, "application/zip")})
    assert response.status_code == 200, response.text
    return response.json()


def from_the_venue(audio=None):
    return {"output_target": VENUE_TARGET,
            "audio_input": audio or {"device_name": LINE_IN["name"], "hostapi": LINE_IN["hostapi"]}}


class TestSaving:

    @pytest.mark.asyncio
    async def test_the_file_carries_the_output_target_and_audio_input(self, client: AsyncClient, db_session, pc):
        rig = await small_rig(db_session)

        document = document_of(await export(client, rig.id))

        assert document["format_version"] == 1
        assert document["settings"] == {
            "output_target": {"protocol": "artnet", "ip_address": "2.0.0.10", "port": 6454, "broadcast": False,
                              "net": 0, "subnet": 0, "universes": [0]},
            "audio_input": {"device_name": LOOPBACK["name"], "hostapi": LOOPBACK["hostapi"]},
        }

    @pytest.mark.asyncio
    async def test_no_remembered_device_means_no_audio_input(self, client: AsyncClient, db_session, pc):
        capture_settings.save(None, running=False)
        rig = await small_rig(db_session)

        document = document_of(await export(client, rig.id))

        assert "audio_input" not in document["settings"]
        assert document["settings"]["output_target"]["ip_address"] == "2.0.0.10"

    @pytest.mark.asyncio
    async def test_saving_sends_nothing(self, client: AsyncClient, db_session, pc):
        rig = await small_rig(db_session)
        config, audio = pc.controller.config.model_dump(), pc.audio_file.read_bytes()

        await export(client, rig.id)

        untouched(pc, config, audio)


class TestLoading:

    @pytest.mark.asyncio
    async def test_settings_come_back_as_suggestions_and_this_pc_keeps_its_own(
        self, client: AsyncClient, db_session, pc,
    ):
        rig = await small_rig(db_session)
        content = with_settings(await export(client, rig.id), from_the_venue())
        config, audio = pc.controller.config.model_dump(), pc.audio_file.read_bytes()

        summary = await load(client, content)

        assert summary["fixtures_imported"] == 1
        assert summary["settings_ignored"] == []
        target = summary["suggested_settings"]["output_target"]
        assert {k: target[k] for k in VENUE_TARGET} == VENUE_TARGET
        assert target["current"]["ip_address"] == "2.0.0.10"
        assert target["same_as_current"] is False and target["output_is_on"] is False
        audio_in = summary["suggested_settings"]["audio_input"]
        assert audio_in["device_name"] == LINE_IN["name"] and audio_in["found_on_this_pc"] is True
        assert audio_in["current"]["device_name"] == LOOPBACK["name"]
        assert "note" not in audio_in
        # The whole point: without the operator's Apply, nothing on this PC changed.
        untouched(pc, config, audio)

    @pytest.mark.asyncio
    async def test_a_device_this_pc_does_not_have_is_said_plainly(self, client: AsyncClient, db_session, pc):
        rig = await small_rig(db_session)
        content = with_settings(await export(client, rig.id),
                                from_the_venue({"device_name": "Venue Desk USB", "hostapi": "MME"}))
        config, audio = pc.controller.config.model_dump(), pc.audio_file.read_bytes()

        summary = await load(client, content)

        audio_in = summary["suggested_settings"]["audio_input"]
        assert audio_in["found_on_this_pc"] is False
        assert audio_in["note"] == "device not found on this PC, kept the current one"
        untouched(pc, config, audio)

    @pytest.mark.asyncio
    async def test_a_device_the_list_cannot_name_is_not_found(self, client: AsyncClient, db_session, pc):
        # No capture on this PC: nothing can say the device is here, so it is not.
        app.state.audio_capture = None
        rig = await small_rig(db_session)
        content = with_settings(await export(client, rig.id), from_the_venue())

        summary = await load(client, content)

        assert summary["suggested_settings"]["audio_input"]["found_on_this_pc"] is False

    @pytest.mark.asyncio
    async def test_an_older_file_has_no_settings_and_loads_as_before(self, client: AsyncClient, db_session, pc):
        rig = await small_rig(db_session)
        content = with_settings(await export(client, rig.id), ...)

        summary = await load(client, content)

        assert summary["fixtures_imported"] == 1
        assert summary["suggested_settings"] == {} and summary["settings_ignored"] == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("section, setting, reason", [
        ("not an object", "settings", "the settings section is not an object"),
        ({"output_target": {**VENUE_TARGET, "ip_address": "10.0.0.999"}}, "output_target", "not an IPv4 address"),
        ({"output_target": {**VENUE_TARGET, "ip_address": "fe80::1"}}, "output_target", "not an IPv4 address"),
        ({"output_target": {**VENUE_TARGET, "universes": [0, 32768]}}, "output_target", "universe 32768 is outside 0 to 32767"),
        ({"output_target": {**VENUE_TARGET, "universes": []}}, "output_target", "universes is not a list"),
        ({"output_target": {**VENUE_TARGET, "universes": list(range(65))}}, "output_target", "more than 64 universes"),
        ({"output_target": {**VENUE_TARGET, "port": True}}, "output_target", "port is not a whole number"),
        ({"output_target": {**VENUE_TARGET, "subnet": 16}}, "output_target", "subnet 16 is outside 0 to 15"),
        ({"output_target": {**VENUE_TARGET, "protocol": "sacn"}}, "output_target", "it sends Art-Net"),
        ({"output_target": [1, 2]}, "output_target", "it is not an object"),
        ({"audio_input": {"device_name": "x" * 256}}, "audio_input", "longer than 255 characters"),
        ({"audio_input": {"device_name": 42}}, "audio_input", "device_name is not text"),
        ({"audio_input": {"device_name": "   "}}, "audio_input", "device_name is not text"),
        ({"audio_input": {"device_name": "Desk", "hostapi": "h" * 101}}, "audio_input", "longer than 100 characters"),
    ])
    async def test_a_bad_section_is_ignored_with_a_reason_and_the_rig_still_loads(
        self, client: AsyncClient, db_session, pc, section, setting, reason,
    ):
        rig = await small_rig(db_session)
        content = with_settings(await export(client, rig.id), section)
        config, audio = pc.controller.config.model_dump(), pc.audio_file.read_bytes()

        summary = await load(client, content)

        assert summary["fixtures_imported"] == 1
        assert len(summary["settings_ignored"]) == 1
        assert summary["settings_ignored"][0]["setting"] == setting
        assert reason in summary["settings_ignored"][0]["reason"]
        assert setting not in summary["suggested_settings"]
        untouched(pc, config, audio)

    @pytest.mark.asyncio
    async def test_one_bad_setting_leaves_the_other(self, client: AsyncClient, db_session, pc):
        rig = await small_rig(db_session)
        section = {**from_the_venue(), "output_target": {**VENUE_TARGET, "ip_address": "venue.local"}}
        content = with_settings(await export(client, rig.id), section)

        summary = await load(client, content)

        assert [i["setting"] for i in summary["settings_ignored"]] == ["output_target"]
        assert summary["suggested_settings"]["audio_input"]["device_name"] == LINE_IN["name"]


class TestApplying:

    @pytest.mark.asyncio
    async def test_apply_sets_the_target_and_remembers_the_device_without_sending(self, client: AsyncClient, pc):
        response = await client.post(APPLY, json=from_the_venue())

        assert response.status_code == 200, response.text
        result = response.json()
        assert result["output_target"]["applied"] is True
        assert result["audio_input"]["applied"] is True
        config = pc.controller.config
        assert (config.ip_address, config.subnet, config.universes, config.broadcast) == ("10.0.0.50", 1, [0, 1], False)
        remembered = capture_settings.load()
        assert remembered == {"device_name": LINE_IN["name"], "running": True, "hostapi": LINE_IN["hostapi"]}
        # Output stays off, nothing went out, capture was not started or moved.
        assert pc.controller.is_connected is False
        assert pc.controller.socket.sent == []
        assert pc.capture.calls == []

    @pytest.mark.asyncio
    async def test_the_host_api_from_the_file_picks_that_entry(self, client: AsyncClient, pc):
        response = await client.post(APPLY, json={"audio_input": {"device_name": LINE_IN["name"], "hostapi": "MME"}})

        assert response.json()["audio_input"]["hostapi"] == "MME"
        assert capture_settings.load()["hostapi"] == "MME"

    @pytest.mark.asyncio
    async def test_a_missing_device_is_never_applied(self, client: AsyncClient, pc):
        audio = pc.audio_file.read_bytes()

        response = await client.post(APPLY, json={"audio_input": {"device_name": "Venue Desk USB"}})

        result = response.json()["audio_input"]
        assert result["applied"] is False
        assert result["reason"] == "device not found on this PC, kept the current one"
        assert pc.audio_file.read_bytes() == audio

    @pytest.mark.asyncio
    async def test_a_device_that_cannot_be_captured_from_is_not_found(self, client: AsyncClient, pc):
        pc.devices.append({"index": 9, "name": "HDMI Out", "hostapi": "MME", "max_input_channels": 0})
        audio = pc.audio_file.read_bytes()

        response = await client.post(APPLY, json={"audio_input": {"device_name": "HDMI Out"}})

        assert response.json()["audio_input"]["applied"] is False
        assert pc.audio_file.read_bytes() == audio

    @pytest.mark.asyncio
    async def test_the_target_is_not_changed_while_output_is_on(self, client: AsyncClient, pc):
        pc.controller.is_connected = True
        config = pc.controller.config.model_dump()

        response = await client.post(APPLY, json={"output_target": VENUE_TARGET})

        result = response.json()["output_target"]
        assert result["applied"] is False
        assert "output is on" in result["reason"]
        assert pc.controller.config.model_dump() == config
        assert pc.controller.socket.sent == []

    @pytest.mark.asyncio
    async def test_a_bad_body_is_checked_like_a_file_and_changes_nothing(self, client: AsyncClient, pc):
        config, audio = pc.controller.config.model_dump(), pc.audio_file.read_bytes()

        response = await client.post(APPLY, json={"output_target": {**VENUE_TARGET, "ip_address": "1.2.3"},
                                                  "audio_input": {"device_name": ""}})

        assert response.status_code == 200
        result = response.json()
        assert sorted(i["setting"] for i in result["ignored"]) == ["audio_input", "output_target"]
        assert "output_target" not in result and "audio_input" not in result
        untouched(pc, config, audio)


@pytest.mark.asyncio
async def test_applying_needs_the_operator(unauthenticated_client: AsyncClient, pc):
    config, audio = pc.controller.config.model_dump(), pc.audio_file.read_bytes()

    response = await unauthenticated_client.post(APPLY, json=from_the_venue())

    assert response.status_code == 401
    untouched(pc, config, audio)


def test_the_check_reads_what_the_controller_writes():
    # A saved target always reads back: export and check agree on every field.
    config = ArtNetConfig(ip_address="192.168.1.20", port=6455, broadcast=True, net=3, subnet=4, universes=[5, 300])
    checked = venue_settings.check_output_target({"protocol": "artnet", **config.model_dump()})
    assert ArtNetConfig(**{k: v for k, v in checked.items() if k != "protocol"}) == config
