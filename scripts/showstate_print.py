#!/usr/bin/env python
"""
#72: print the Lighting app's live show-state stream (docs/SHOWSTATE_LINK.md).

    python scripts/showstate_print.py 127.0.0.1 8000
    python scripts/showstate_print.py 127.0.0.1 8000 --token <operator token>
    python scripts/showstate_print.py 127.0.0.1 8000 --json          # one raw JSON message per line
    python scripts/showstate_print.py 127.0.0.1 8000 --osc           # also relay as OSC to 127.0.0.1:9010
    python scripts/showstate_print.py 127.0.0.1 8000 --as-vj "0,255,0 255,128,0" --energy 0.8

Connects to ws://HOST:PORT/ws/showstate and prints one line per message
(about 30 a second). With AUTH_ENABLED (the default) the socket needs the
operator token, as every other /ws channel does.

--osc relays each message, off by default, to 127.0.0.1 only: OSC address
/showstate with one string argument, the message's JSON.

--as-vj stands in for the VJ app. It sends a show-state with those key colours
(and --energy) 10 times a second, so a Lighting app whose role is follow can be
tried without the VJ app.

Needs only `websockets`, which is already in backend/requirements.txt.
"""

from __future__ import annotations

import argparse
import json
import socket
import sys
import threading
from urllib.parse import quote

OSC_HOST = "127.0.0.1"
OSC_PORT = 9010


def _osc_string(s: str) -> bytes:
    b = s.encode("utf-8") + b"\x00"
    return b + b"\x00" * (-len(b) % 4)


def osc_message(address: str, text: str) -> bytes:
    """An OSC 1.0 message with one string argument."""
    return _osc_string(address) + _osc_string(",s") + _osc_string(text)


def parse_keys(text: str):
    keys = []
    for part in text.split():
        rgb = [int(v) for v in part.split(",")]
        if len(rgb) != 3 or not all(0 <= v <= 255 for v in rgb):
            raise argparse.ArgumentTypeError(f"bad colour {part!r}: want r,g,b with each 0-255")
        keys.append(rgb)
    if not keys:
        raise argparse.ArgumentTypeError("no colours")
    return keys


def line(msg: dict) -> str:
    pal = msg.get("palette") or {}
    energy = msg.get("energy") or {}
    clock = msg.get("clock") or {}
    ant = msg.get("drop_anticipation") or {}
    keys = " ".join("#%02x%02x%02x" % tuple(k) for k in pal.get("keys") or [])
    flags = []
    if msg.get("drop"):
        flags.append("DROP")
    if ant.get("coming"):
        flags.append(f"drop in {ant.get('seconds_to_drop')} s ({ant.get('confidence')})")
    if msg.get("following"):
        flags.append("following")
    bpm = clock.get("bpm")
    return (f"#{msg.get('seq'):>6} v{msg.get('version')} {msg.get('role', '?'):6} "
            f"{(msg.get('section') or '-'):9} {keys:24} "
            f"tier {energy.get('tier') or '-':4} level {energy.get('level', 0):.2f}  "
            f"{(bpm or 0):6.1f} BPM beat {clock.get('beat_count')} "
            f"phase {clock.get('beat_phase', 0):.2f} bar {clock.get('bar_phase', 0):.2f}"
            f"{'' if clock.get('locked') else ' (unlocked)'}  {' '.join(flags)}")


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Print the Lighting app's /ws/showstate stream.")
    ap.add_argument("host")
    ap.add_argument("port", type=int)
    ap.add_argument("--token", default="", help="the operator token (needed unless AUTH_ENABLED=false)")
    ap.add_argument("--json", action="store_true", help="print each raw message as JSON")
    ap.add_argument("--osc", action="store_true", help=f"relay each message as OSC to {OSC_HOST}:{OSC_PORT}")
    ap.add_argument("--osc-port", type=int, default=OSC_PORT)
    ap.add_argument("--as-vj", type=parse_keys, metavar="'R,G,B R,G,B'",
                    help="also send a VJ show-state with these key colours, 10 times a second")
    ap.add_argument("--energy", type=float, default=None, help="with --as-vj: the VJ energy, 0-1")
    args = ap.parse_args(argv)

    try:
        from websockets.sync.client import connect
    except ImportError:
        print("Needs the websockets package (pip install websockets).", file=sys.stderr)
        return 2

    url = f"ws://{args.host}:{args.port}/ws/showstate"
    if args.token:
        url += f"?token={quote(args.token)}"
    osc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM) if args.osc else None
    stop = threading.Event()

    try:
        with connect(url, open_timeout=5, max_size=1 << 20) as ws:
            print(f"Connected to ws://{args.host}:{args.port}/ws/showstate", file=sys.stderr)
            if args.as_vj:
                vj = {"type": "showstate", "version": 1, "source": "vj-test",
                      "palette": {"keys": args.as_vj}}
                if args.energy is not None:
                    vj["energy"] = {"level": max(0.0, min(1.0, args.energy))}

                def send_vj():
                    while not stop.wait(0.1):
                        try:
                            ws.send(json.dumps(vj))
                        except Exception:
                            return
                threading.Thread(target=send_vj, daemon=True).start()
            for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                if osc is not None:
                    osc.sendto(osc_message("/showstate", json.dumps(msg)), (OSC_HOST, args.osc_port))
                print(json.dumps(msg) if args.json else line(msg), flush=True)
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        print(f"Connection to {url.split('?')[0]} ended: {e}", file=sys.stderr)
        if "1008" in str(e) or "403" in str(e):
            print("The app refused the socket: pass --token, or run it with AUTH_ENABLED=false.", file=sys.stderr)
        return 1
    finally:
        stop.set()
        if osc is not None:
            osc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
