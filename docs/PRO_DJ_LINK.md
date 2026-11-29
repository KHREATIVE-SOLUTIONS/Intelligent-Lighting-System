# Pro DJ Link beat source

Club booths run Pioneer CDJ/XDJ players and DJM mixers linked on a small
Ethernet network called Pro DJ Link. Each playing deck broadcasts a beat
packet on every beat. The packet carries the tempo the DJ is actually
playing (track BPM times the pitch fader), where the beat falls in the bar
(1 to 4), and how long until the next one. That is exact, and it is there
from the first beat of a track: no detector has to lock on first.

The lighting system can follow those beats in place of the beats it detects
from the audio.

No Pro DJ Link at the venue? Most mixers and DJ software can send MIDI clock
over USB instead: see [MIDI_CLOCK.md](MIDI_CLOCK.md). Auto prefers Pro DJ Link,
then MIDI clock, then the audio.

## It only listens

- It opens UDP ports 50001 (beats) and 50002 (status) and reads what arrives.
- It **never sends a packet**. It does not announce itself, does not join as a
  virtual CDJ, and does not appear on the players' link screen.
- It cannot change tempo, sync, master or anything else in the booth.

## What it changes, and what it doesn't

| From the booth (when chosen)             | Always from the audio input              |
|------------------------------------------|------------------------------------------|
| Beat events                              | Energy and intensity                     |
| BPM                                      | Bass / mid / high bands, onsets          |
| Downbeat / beat in the bar               | Mood, sections, drops, track changes     |
| Beat phase of the engine's clock         |                                          |

The booth network does not carry the sound, so **audio capture still has to
run**. The beat source only swaps the beat fields of each audio analysis
block. With capture stopped, nothing reaches the engine.

## Phase lock

While the booth is in use (Pro DJ Link, or Auto with a deck beating), the
engine's musical clock is phase-locked to the CDJ beat instead of the beat it
hears in the audio. Chases, bumps and bar-line look changes land on the
players' beat, without the audio detector's latency.

- **The beat grid.** Each beat packet from the followed deck is timed when
  it arrives. The deck's next-beat timing gives the beat length (when it
  agrees with BPM x pitch within 4 %, else BPM x pitch is used). Together
  they make a grid: where each beat falls, and where beat one is. Whether
  that field counts at the playing speed or at normal speed (pitch 0 %) is
  not confirmed on hardware, so both readings are tried and the one nearer
  BPM x pitch wins. A deck on +3 % holds its grid either way (tested).
- **Jitter is smoothed.** A beat landing within 35 ms of where the grid said
  is network or scheduler jitter. The grid moves 30 % of the way towards it,
  so a few ms of jitter does not reach the lights. A dropped packet is
  measured against the nearest grid beat and is not a miss.
- **Real changes are taken at once.** A new deck (master handoff, or the
  follow moving), a tempo change over 3 %, or a beat more than 35 ms off the
  grid (a jog nudge, a hot cue) re-anchors the grid on that beat. The clock
  takes the new tempo at once, slews onto the new phase within about a beat,
  and moves which beat is one on the new grid's next downbeat.
- **No jumps.** Every phase move goes through the clock's slew limit (at most
  half a beat per beat), so the clock never runs backwards. No beat plays
  twice and none is skipped.
- **Handing back to audio.** When the followed deck misses about two of its
  beats (a deck stopped, a cable pulled), the phase goes back to the audio,
  well before the 2 s stale drop. The clock keeps its lock, tempo, phase and
  bar line, and the audio loop carries on from there. The audio's own
  downbeat count has to disagree clearly for a phrase before it may move the
  bar line. In Auto the beat events and BPM stay on the booth until the 2 s
  drop (no beats are sent in that gap, so none can double).
- **Audio** behaves exactly as before: no phase reference is passed and the
  clock follows the audio's onsets.
- The audio's onset comb keeps listening while the booth steers, so a
  handback does not start the tempo search again.

The control shows a green **Phase locked** marker while the clock is being
steered. `GET /api/audio/beat-source` reports it as `phase_locked`. It is true
only when an analysis block handed the engine the booth's phase in the last
0.5 s and the engine took it: never on Audio, not while capture is stopped,
and not for a tempo outside the clock's 60-190 BPM. `link.phase_locked`
is the network side alone (the followed deck is beating on its grid).

## Choosing the source

On the dashboard (and above the 3D view), next to the audio input picker:

- **Audio** (default): beats come from the audio analyser. Nothing listens on
  the network.
- **Pro DJ Link**: beats come from the booth only. If nothing is heard, no
  beats are sent to the engine and it holds its last tempo.
- **Auto**: the booth while beats have arrived within the last 2 seconds,
  else the audio. Use this one at a venue: a deck stopping, a cable pulled
  or a DJ on a laptop falls back to audio by itself.

The status line shows the devices heard, which one is the tempo master (or
"master unknown"), the BPM and a dot for the beat in the bar (beat one red).

The choice is saved with the audio capture choice (`audio_capture.json` in
the data folder) and comes back after a reboot.

API: `GET /api/audio/beat-source`, and
`POST /api/audio/beat-source` with `{"beat_source": "audio" | "prodjlink" | "auto", "prodjlink_bind": "0.0.0.0"}`.
`prodjlink_bind` is the local IPv4 address to listen on. `0.0.0.0` means
every network interface. Use the address of the interface cabled to the
booth when the computer has several.

## Which deck is followed

1. The tempo master, when status packets say which deck it is and it is
   playing.
2. Otherwise the deck already being followed, for as long as it keeps
   beating. Two decks playing at once do not make it flip between them.
   Once it misses about two of its own beats, the follow moves to the deck
   that beat most recently, well before the 2 s drop.
3. Otherwise the deck that beat most recently.

Players (device numbers 1 to 32) come before the mixer (33 and up) in rules
2 and 3: a mixer's beat-in-bar is not tied to the players' downbeat, so the
mixer is only followed when no player is beating.

A deck silent for 2 seconds is dropped. Small tempo wobble from a pitch
fader is smoothed. A real tempo change (more than 3%) is taken at once.

Master is only known when status packets reach this computer. Some players
send status only to devices that announced themselves on the link, and this
never announces itself. Then the master shows as unknown and rule 2/3 is
used. Known limit: a deck cued in the DJ's headphones also sends beats, so
without a master flag that deck can be followed while it is the only one
beating.

## Setting it up at a venue

1. **Same network as the booth.** Plug the lighting computer into the booth's
   DJ Link switch (the switch the players and mixer are cabled to), or a
   switch on the same network. Wi-Fi to a different router will not see the
   packets: beat packets are broadcast and do not cross routers.
2. Give the computer an address on the booth's network. Players use
   self-assigned 169.254.x.x addresses unless the booth has a DHCP router;
   Windows picks a matching 169.254 address by itself after a minute with
   no DHCP.
3. Choose **Auto** (or Pro DJ Link) in the beat source control.
4. **Windows firewall prompt.** The first time it listens, Windows may ask
   whether to allow Python on private/public networks. Allow it on the
   network type the booth link is (often "Public" for an unidentified
   network). If the prompt was dismissed, allow inbound UDP 50001 and 50002
   for the backend's Python in Windows Defender Firewall > Advanced settings
   > Inbound Rules.
5. Press play on a deck: the status should show the device, the BPM and the
   dot stepping 1-2-3-4.

If the status says "Could not listen on ...", another program holds the port
or the bind address is not one of this computer's. rekordbox on the same
computer normally shares the port. If it does not, use a second machine or
set the bind address to the booth interface.

## For developers

- `backend/app/services/audio/prodjlink.py`: the packet parser, the deck
  state (selection, stale drop, smoothing) and the asyncio listener.
  `SO_BROADCAST` is never set and the code has no send call.
- `backend/app/services/audio/beat_source.py`: the per-block selector
  (Audio / Pro DJ Link / Auto) and the apply/status helpers.
- The booth's beat-in-bar is mapped onto a running count with
  `count % 4 == beat_in_bar - 1`, the same convention as the analyser (beat
  one at residue 0). The count never repeats or goes back, even after a
  missed beat or a deck change.
- The byte offsets were written from memory of the Deep Symmetry "DJ Link
  Ecosystem Analysis". They have **not** been checked against that document
  (it could not be fetched when this was written) or against a capture from
  real hardware. Capture a booth with Wireshark (filter `udp.port == 50001 ||
  udp.port == 50002`) and compare before relying on this live. Beat packet length 0x60, device name at 0x0b, device
  number at 0x21, next-beat ms at 0x24, pitch at 0x54 (0x100000 = 100%), BPM
  x100 at 0x5a, beat in bar at 0x5c; master flag 0x20 at 0x89 in CDJ status
  (0x0a) and 0x27 in mixer status (0x29). They are named constants at the top
  of `prodjlink.py`.
- Phase lock: `ProDJLinkSource._update_grid`, which feeds the shared
  `BeatGrid` in `beat_grid.py` (the grid, jitter and re-anchor, also used by
  MIDI clock), `LinkSnapshot.phase_position` / `phase_period`, and
  `beat_source.PhaseRef`. That is handed to
  `EffectsEngine.update_audio(beat_phase_ref=...)`, which steers the clock in
  `_beat_clock_follow` and hands back in `_beat_clock_release`. `PhaseRef.at`
  is the `time.monotonic()` reading the position is for. The engine compares
  it with its clock at the frame's `last_update`, so the ~16 ms tick of the
  Windows monotonic clock never shows up as phase error. The clock's tempo
  range is 60-190 BPM; outside it the phase stays with the audio.
- Tests: `backend/tests/unit/test_prodjlink_*.py` build packets in the test.
  `test_prodjlink_phase_lock.py` drives the engine at the live block and frame
  rates.
  The one socket test binds 127.0.0.1 on a free port and sends only to
  itself.
