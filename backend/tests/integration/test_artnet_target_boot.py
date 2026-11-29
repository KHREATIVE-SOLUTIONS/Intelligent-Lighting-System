"""
Saved Art-Net target at boot
============================

The unit tests call apply_at_startup directly. These boot the real lifespan
(app.main) in a subprocess with its own data folder, the same way
test_boot_uses_db_rig does, and record where the DMX controller pointed at
the moment connect() was called: the saved target has to be in place before
the first frame can leave, and a bad file must fall back to ARTNET_IP.
"""

import json
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]

DRIVER = r'''
import json, os, sys

os.environ["AUDIO_CAPTURE_AUTO_START"] = "false"
os.environ["ARTNET_IP"] = "127.0.0.1"
os.environ["DEBUG"] = "false"
sys.path.insert(0, sys.argv[1])
os.environ["DATABASE_URL"] = "sqlite:///" + sys.argv[2]

from app.services.dmx.dmx_controller import DMXController

seen_at_connect = []
real_connect = DMXController.connect

async def recording_connect(self):
    seen_at_connect.append([self.target_ip, self.is_connected])
    await real_connect(self)

DMXController.connect = recording_connect

from fastapi.testclient import TestClient
from app.main import app

with TestClient(app):
    controller = app.state.dmx_controller
    memory = getattr(app.state, "artnet_target_memory", None)
    print("RESULT" + json.dumps({
        "seen_at_connect": seen_at_connect,
        "target_ip": controller.target_ip if controller else None,
        "info": memory.describe(controller) if memory else None,
    }))
'''


def _boot(saved_text=None):
    with tempfile.TemporaryDirectory(prefix="ils-artnet-boot-") as folder:
        db = Path(folder) / "boot.db"
        if saved_text is not None:
            (Path(folder) / "artnet_target.json").write_text(saved_text, encoding="utf-8")
        driver = Path(folder) / "driver.py"
        driver.write_text(DRIVER, encoding="utf-8")
        proc = subprocess.run(
            [sys.executable, str(driver), str(BACKEND_DIR), db.as_posix()],
            cwd=str(BACKEND_DIR), capture_output=True, text=True, timeout=240,
        )
        lines = [l for l in proc.stdout.splitlines() if l.startswith("RESULT")]
        assert lines, f"driver failed ({proc.returncode}):\n{proc.stdout[-2000:]}\n{proc.stderr[-3000:]}"
        return json.loads(lines[-1][len("RESULT"):])


def test_artnet_saved_target_is_in_place_before_output_starts_at_boot():
    # A loopback address: the booted process really transmits.
    result = _boot(json.dumps({"version": 1, "ip": "127.0.0.2", "mode": "unicast",
                               "node_name": "Boot Node", "saved_at": 1.0}))
    assert result["seen_at_connect"] == [["127.0.0.2", False]]
    assert result["target_ip"] == "127.0.0.2"
    assert result["info"]["source"] == "saved"
    assert result["info"]["node_name"] == "Boot Node"


def test_artnet_corrupt_saved_target_falls_back_to_env_at_boot():
    result = _boot('{"ip": "999.1.1.1", "mode": "unicast"}')
    assert result["seen_at_connect"] == [["127.0.0.1", False]]
    assert result["info"]["source"] == "env"
    assert any("Ignored the saved Art-Net target" in w for w in result["info"]["warnings"])


def test_artnet_no_saved_target_uses_env_at_boot():
    result = _boot()
    assert result["seen_at_connect"] == [["127.0.0.1", False]]
    assert result["info"]["source"] == "env" and result["info"]["warnings"] == []
