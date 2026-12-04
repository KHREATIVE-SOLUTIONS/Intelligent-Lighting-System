# Real-record look bench (backlog #66)

Roadmap G1 item 3. Until now every offline bench (look bench, drop bench, the #61-#64 gain and
brightness work) ran on synthetic audio only; `DROP_DETECTION_BENCH.md` says real records were
still owed. This bench plays released music through the same machinery.

## What it does

`scripts/look_bench/real_record_bench.py` takes a folder of records (mp3, wav, flac). Each record
is decoded to mono at the analyser's rate (44.1 kHz, librosa), and the first 150 s by default are
played at 0 dB and at -18 dB input gain. Each play is a fresh boot of the real analyser and the
venue engine (`build_venue_engine`, club_night rig, look seed 1) on the look bench's virtual clock.
It reuses `look_bench.run`, which now takes ready-made tracks and optional start/chunk/frame
hooks, and `drop_bench.score` for drop entries. The records are read where they are and never
copied.

Per record and gain it reports:

- **The beat clock:** the first lock; `held 15 s from` (the first moment from which the clock
  stays locked and within 2% of one tempo for 15 s); the tempo median, p10-p90 and steady share
  (within 2% of the median); re-takes (a frame-to-frame tempo change over 1.5%); the tempo every
  10 s; the analyser's tempo; and librosa's offline tempo as a second opinion.
- **Sections:** the sections the engine called, with times, and every entry into `drop`.
- **D5 and D11:** D5's dimmer effect picks and switches, and D11's automatic hits by kind.
- **Rig intensity** off the wire: mean and p95 per section.
- **Off fixtures in D5 chases:** whether a fixture the chase step has off is exactly 0, both
  in D5's layer and on the wire. Frames where D5 is handing over to or from the look
  (`_auto_mix` < 1) are counted separately; see "What holds".
- **Beats:** the share of the clock's beat lines where some fixture moves by at least 0.1,
  against the same measure at an off-beat phase (0.375 of a beat) as a control. This uses the
  engine's own clock, so it shows the render follows the clock, not that the clock follows the
  music; the tempo columns cover that. It is reported over the whole play and again from the
  moment the send is learned.
- **Song changes** the engine called, and the #63 send (when it was learned and the final
  correction).

Per record it also compares the -18 dB rig brightness with the 0 dB brightness:

- after the first 30 s, against #63's tolerance (`rel=0.03, abs=0.002` on the rig mean, as in
  `tests/test_gain_free_brightness.py`);
- in 10 s windows, with `level_energy` at both gains and the gap between the two corrections;
- again, once both sends are learned.

## How to run it

From the repository root, with the backend's Python:

```
backend/venv/Scripts/python scripts/look_bench/real_record_bench.py [folder] --json out.json
    [--seconds 150] [--rig club_night] [--seed 1] [--only "Pixelland,Rhinoceros"]
```

The folder defaults to `$LIS_REAL_TRACKS`, then to the nearest `.grok-team/tracks` above the
script. A 150 s play takes 15-22 s, so five records at two gains take about 3.5 minutes.

Tests: `cd backend`, then `venv/Scripts/python.exe -m pytest tests/test_real_record_bench.py -q`.

- The report code is checked on hand-built plays with known answers. These tests always run,
  in under a second.
- The real-record checks run on Pixelland (about 30 s). They are skipped when the folder is
  missing.

## The records

Five tracks by Kevin MacLeod, CC BY 4.0, in `.grok-team/tracks`. They are not in the
repository and must not be committed.

- "Electrodoodle" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 License.
- "Exit the Premises" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 License.
- "Pixelland" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 License.
- "Raving Energy" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 License.
- "Rhinoceros" Kevin MacLeod (incompetech.com), Licensed under Creative Commons: By Attribution 4.0 License.

License: https://creativecommons.org/licenses/by/4.0/. Downloaded 3 Dec 2026 from
`https://incompetech.com/music/royalty-free/mp3-royaltyfree/<Title>.mp3`.

None of the five has an obvious drop in its first 150 s. Loudness in 5 s windows moves by 4 dB
at most: Rhinoceros rises about 3 dB at 30 s, and Electrodoodle dips 4 dB between 65 and 85 s.
So this set does **not** test drop detection; real-record drop detection is still owed (see
"Known limits").

## Results (first 150 s, club_night, seed 1, 3 Dec 2026)

All numbers are from one run (`--seconds 150 --json`); nothing is estimated.

### Tempo, sections, D5, D11

| record | gain | lock s | held 15 s from | clock BPM median (p10-p90) | steady | re-takes | analyser / librosa BPM | sections (start s) | drop entries | D5 picks / switches | D11 hits | send learned s |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Electrodoodle | +0 | 1.97 | 77.18 | 119.8 (79.8-150.1) | 55% | 69 | 80.1 / 79.5 | verse 0 | none | 7 / 6 | 5 (accent 5) | 59.8 |
| Electrodoodle | -18 | 1.97 | 75.2 | 119.7 (80.1-159.1) | 58% | 55 | 80.1 / 79.5 | verse 0 | none | 6 / 5 | 4 (accent 4) | 59.8 |
| Exit the Premises | +0 | 3.3 | 13.9 | 128.4 (126.9-161.1) | 61% | 83 | 128.0 / 129.2 | verse 0, buildup 11.7, chorus 28.5, verse 72.7 | none | 11 / 10 | 70 (accent 70) | 61.1 |
| Exit the Premises | -18 | 3.3 | 15.2 | 128.4 (127.3-161.5) | 61% | 83 | 128.0 / 129.2 | verse 0, buildup 11.7, chorus 27.5, verse 72.7 | none | 12 / 11 | 81 (accent 81) | 61.1 |
| Pixelland | +0 | 2.0 | 2.1 | 115.0 (114.8-115.1) | 100% | 0 | 114.9 / 114.8 | verse 0 | none | 4 / 3 | 4 (accent 4) | 59.8 |
| Pixelland | -18 | 1.97 | 1.97 | 115.0 (114.8-115.1) | 100% | 0 | 114.9 / 114.8 | verse 0 | none | 4 / 3 | 14 (accent 14) | 59.8 |
| Raving Energy | +0 | 1.97 | 12.4 | 122.0 (121.9-122.1) | 93% | 2 | 121.9 / 123.0 | verse 0 | none | 4 / 3 | 40 (accent 40) | 89.7 |
| Raving Energy | -18 | 1.97 | 12.4 | 122.0 (121.9-122.1) | 94% | 4 | 121.9 / 123.0 | verse 0 | none | 4 / 3 | 71 (accent 71) | 89.7 |
| Rhinoceros | +0 | 1.97 | 29.73 | 125.9 (123.6-126.6) | 88% | 20 | 126.1 / 126.0 | verse 0, chorus 38.8, verse 46.2, chorus 55.8, verse 75 | none | 9 / 8 | 28 (accent 28) | 89.7 |
| Rhinoceros | -18 | 1.97 | 4.83 | 126.0 (125.3-126.5) | 95% | 13 | 126.1 / 126.0 | verse 0, chorus 38.8, verse 46.2, chorus 55.8, verse 75 | none | 13 / 12 | 42 (accent 42) | 59.8 |

### Intensity, off fixtures, beats, song changes

| record | gain | rig mean / p95 by section | off = 0: layer / wire (fully in) / wire (all frames) | handover frames lit | beats with a change / control (whole play) | same after the send is learned | song changes at s |
|---|---|---|---|---|---|---|---|
| Electrodoodle | +0 | verse 0.063 / 0.168 | 100.0% / 100.0% / 99.9% (3764 frames) | 5 of 9 | 44.9% / 22.5% | 48.2% / 5.5% | 77.13, 120.18 |
| Electrodoodle | -18 | verse 0.023 / 0.071 | 100.0% / 100.0% / 100.0% (3744 frames) | 0 of 0 | 27.6% / 1.8% | 41.8% / 2.8% | 77.73, 149.72 |
| Exit the Premises | +0 | buildup 0.093 / 0.132; chorus 0.076 / 0.126; verse 0.058 / 0.100 | 100.0% / 100.0% / 100.0% (2117 frames) | 0 of 0 | 42.4% / 9.7% | 35.0% / 11.6% | none |
| Exit the Premises | -18 | buildup 0.012 / 0.020; chorus 0.011 / 0.021; verse 0.043 / 0.079 | 100.0% / 100.0% / 100.0% (2025 frames) | 0 of 0 | 24.2% / 6.9% | 30.6% / 9.0% | none |
| Pixelland | +0 | verse 0.042 / 0.100 | 100.0% / 100.0% / 99.8% (4301 frames) | 8 of 8 | 82.4% / 0.4% | 91.9% / 0.0% | 136.72 |
| Pixelland | -18 | verse 0.023 / 0.078 | 100.0% / 100.0% / 99.8% (4319 frames) | 8 of 8 | 43.7% / 0.0% | 70.5% / 0.0% | 130.77 |
| Raving Energy | +0 | verse 0.073 / 0.123 | 100.0% / 100.0% / 100.0% (3360 frames) | 0 of 0 | 72.7% / 1.7% | 93.4% / 0.8% | 30.73 |
| Raving Energy | -18 | verse 0.022 / 0.064 | 100.0% / 100.0% / 100.0% (3331 frames) | 0 of 0 | 41.2% / 0.3% | 74.6% / 0.8% | 30.73 |
| Rhinoceros | +0 | chorus 0.126 / 0.191; verse 0.073 / 0.136 | 100.0% / 100.0% / 100.0% (2919 frames) | 0 of 0 | 53.8% / 6.6% | 74.4% / 0.8% | 30.73 |
| Rhinoceros | -18 | chorus 0.017 / 0.026; verse 0.032 / 0.065 | 100.0% / 100.0% / 100.0% (3689 frames) | 0 of 0 | 39.4% / 0.6% | 60.3% / 0.5% | none |

### Brightness at -18 dB against 0 dB

| record | rig after 30 s, 0 dB / -18 dB | diff | #63 tolerance | both sends learned at s | rig after that, 0 / -18 | diff | final correction gap dB |
|---|---|---|---|---|---|---|---|
| Electrodoodle | 0.0482 / 0.0255 | -47.1% | missed | 59.8 | 0.0383 / 0.0307 | -20.0% | 18.00 |
| Exit the Premises | 0.0623 / 0.0345 | -44.6% | missed | 61.1 | 0.0570 / 0.0428 | -25.0% | 18.00 |
| Pixelland | 0.0395 / 0.0270 | -31.8% | missed | 59.8 | 0.0432 / 0.0348 | -19.6% | 18.00 |
| Raving Energy | 0.0675 / 0.0246 | -63.6% | missed | 89.7 | 0.0516 / 0.0375 | -27.3% | 17.95 |
| Rhinoceros | 0.0809 / 0.0342 | -57.8% | missed | 89.7 | 0.0459 / 0.0493 | +7.3% | 18.00 |

Two example records in 10 s windows: rig 0 / -18 dB, `level_energy` 0 / -18 dB, and the gap
between the corrections in dB.

- **Pixelland:**
  - 30: 0.033/0.004, 0.208/0.026, 0.0
  - 60: 0.026/0.005, 0.155/0.021, 0.76
  - 80: 0.040/0.028, 0.173/0.122, 14.51
  - 90: 0.038/0.037, 0.193/0.181, 17.45
  - 100-120: within the #63 tolerance
  - 130: 0.058/0.043, 0.182/0.182, 18.0
  - 140: 0.049/0.040, 0.188/0.188, 18.0
- **Rhinoceros:**
  - 30: 0.111/0.012, 0.368/0.046, 0.0
  - 80: 0.084/0.036, 0.399/0.170, 10.53
  - 100: 0.032/0.050, 0.199/0.189, 17.55
  - 130: 0.050/0.038, 0.212/0.212, 17.98
  - 140: 0.054/0.053, 0.217/0.217, 17.99

### The opt-in test's checks applied to every record

| record | lock (0 / -18) | beats after the send is learned (0 / -18) | off fixtures 0 (0 / -18) | sends 18 dB apart | -18 dB within tolerance after 30 s |
|---|---|---|---|---|---|
| Electrodoodle | fail / fail | fail / fail | pass / pass | pass (18.00) | fail |
| Exit the Premises | pass / fail (held from 15.2 s) | fail / fail | pass / pass | pass (18.00) | fail |
| Pixelland | pass / pass | pass / pass | pass / pass | pass (18.00) | fail (strict xfail in the test) |
| Raving Energy | pass / pass | pass / pass | pass / pass | pass (17.95) | fail |
| Rhinoceros | fail (held from 29.7 s) / pass | pass / pass | pass / pass | pass (18.00) | fail |

## What looks wrong

1. **A quiet booth send makes the first 1.5 to 2 minutes of a real record dim.**
   - From a cold start, the send is trusted 60-90 s in. The correction reaches within 0.5 dB of
     the 18 dB step at 90-130 s.
   - Until then, the -18 dB play renders on the old send at about 1/8 of the 0 dB brightness
     (Electrodoodle at 30-40 s: rig 0.112 against 0.013).
   - Measured after 30 s, every record misses #63's tolerance, by 32-64%.
   - This is #63's documented cold-start limit: "a wall-to-wall record ... is trusted only when
     the prior headroom has faded (59.7 s on a 150 s dense track) ... within 0.1 dB of 0 dB's by
     120 s". Real records behave exactly as that limit describes. On the synthetic club arc the
     send was trusted at 20.7 s; real records are steadier, which keeps the prior headroom
     longer.
   - By the end the sends are learned the fader's step apart (18.00 dB on four records, 17.95 on
     Raving Energy). Once the gap is within about 0.1 dB, `level_energy` agrees to within about
     1% (0.1% once it reads 18.0).
   - So this is not a fault in the meter. It is the learning time, and on a real night it is
     what an operator at a low send would see for the first record.

2. **The engine calls a new song inside one record.** (Fixed by #67; see the #67 section.)
   - The engine called a new song in eight of the ten plays: Raving Energy at 30.7 s at both
     gains; Rhinoceros at 30.7 s at 0 dB only; Pixelland at 136.7 s (0 dB) and 130.8 s
     (-18 dB); Electrodoodle twice per play, at 77.1 and 120.2 s (0 dB) and at 77.7 and 149.7 s
     (-18 dB).
   - Probed on Raving Energy and Pixelland: the source is `track_id` going 0 -> 1 from
     `TrackChangeDetector`, at 30.0, 136.0 and 130.0 s, not the ML structure data. The engine
     acts on it within a second. Electrodoodle's source was not probed.
   - 30.0 s is the detector's `MIN_TRACK_S`. A change was already pending and fired at the
     first moment allowed.
   - Each call resets the palette, the phrase grid, D5's and D11's memory and the look's
     section state in the middle of a record.
   - Its timing also depends on the gain, so it is a decision that is not gain free. That is
     the main reason the rig still differs between gains after the level has converged
     (Pixelland 130-140 s: `level_energy` equal to 0.001, rig 0.058 against 0.043).
   - D5 and D11 decisions also differ by gain: Rhinoceros D5 9 against 13 picks; D11 accents
     4 against 14 on Pixelland, 40 against 71 on Raving Energy.
   - The detector's docstring already says it is "not yet validated on recorded DJ sets, where
     chroma is less clean". This is the first evidence on recorded music.

3. **The beat clock does not hold some records' tempo.**
   - **Electrodoodle** is about 80 BPM (analyser 80.1, librosa 79.5). The clock locks at 2 s,
     but sits at about 120 (3:2) for most of the play and visits 150-175. It re-takes the tempo
     55-69 times, and holds one tempo for 15 s only from about 76 s.
   - **Exit the Premises** is 128 (analyser 128.0, librosa 129.2). The clock holds 128 but
     re-takes about 162 and 108 for seconds at a time (83 re-takes; p90 161).
   - **Raving Energy and Rhinoceros** at 0 dB first lock at half tempo (60, 63 at 10 s) and
     correct within 12-30 s.
   - **Pixelland** holds 115.0 from 2 s with no re-take.
   - The lock flag alone hides all of this (it is set at 2-3.3 s on every play), which is why
     the test also requires the held tempo.

4. **No drops, and the rig is dim on energetic records.** No play entered `drop`. As said above,
   none of these records has an obvious drop in the first 150 s, so that is not a miss. But
   three records spend all 150 s in `verse`, and Raving Energy, a steady 122 BPM dance track,
   renders at 0.073 rig mean (p95 0.123) at 0 dB. The look on a busy record without sections is
   quiet.

## What holds

- **Off is exactly off.**
  - In D5's layer, every chase frame with an off fixture reads 0.0 in all ten plays (2,025 to
    4,319 frames per play).
  - On the wire, so does every frame where the layer is fully faded in.
  - The only non-zero off fixtures on the wire (8 of 4,301 frames on Pixelland at each gain,
    5 on Electrodoodle at 0 dB) all fall inside D5's handover from the look (`_auto_mix` < 1),
    where the mixer shows the look under the layer by design (`_apply_group_dimmers`). Checked:
    `handover_frames_lit` equals those misses exactly.
- **Beats drive per-fixture changes.**
  - Once the send is learned, on every record but Electrodoodle and Exit the Premises,
    60-93% of the clock's beats move at least one fixture by 0.1 or more, against 0-1% at the
    off-beat control.
  - On the two records whose clock wanders, the share is 31-48% and the control 3-12%: still
    beat-led, but weaker.
- **Sections are gain free.** The section timelines match between gains to within 1 s on
  every record (Exit the Premises' chorus 28.5 against 27.5 s).
- **The sends are learned exactly the fader's step apart** (18.00 dB, 17.95 on Raving Energy).

## App code

Unchanged. Two of the findings are clear faults on real music: false track changes, and the
clock leaving a held tempo. Neither has a small fix. One means retuning a harmonic and tempo
novelty detector that has no recorded DJ material to tune against. The other means changing the
clock's challenge rules, which #59 and #65 tuned against strict tests that only the full suite
runs. The dim cold start is a documented #63 limit, not a regression. Each is left as a finding
with numbers, for its own backlog item.

The test file's brightness check (`test_real_record_minus_18_db_is_as_bright_as_0_db_after_30_s`)
asserts the #63 tolerance as asked and is a strict xfail carrying the measured numbers. It will
fail as XPASS the day the send is learned fast enough on a real record.

## #67: no false song changes inside one record

Finding 2, fixed in `TrackChangeDetector` (`backend/app/services/audio/track_change.py`).

- **Before / after** (this bench, five records, 150 s, 0 and -18 dB):
  - Before: 9 song changes in 7 of the 10 plays. Electrodoodle 77.1, 120.2 s (0 dB) and
    77.7, 149.7 s (-18 dB); Pixelland 136.7 s (0 dB) and 130.8 s (-18 dB); Raving Energy 30.7 s
    at both gains; Rhinoceros 30.7 s (0 dB).
  - After: 0 song changes in 10 plays.
  - The point 2 count above, "eight of the ten plays", was a miscount: its own list, and this
    run, give seven.
- **Cause 1: tempo re-reads (7 of the 9 calls).**
  - The tracker re-read each record's pulse at another metrical level: Raving Energy
    60.9 -> 121.9, Rhinoceros 63 -> 126, Electrodoodle 60 -> 120 -> 80. Each was taken as a new
    tempo.
  - The Raving Energy and Rhinoceros re-reads were held from 13 s and fired the instant
    `MIN_TRACK_S` (30 s) allowed.
  - Fix: half, double and 3:2 either way count as the same tempo, and the reference moves to the
    level now read. A new tempo found before `MIN_TRACK_S` becomes the reference instead of a
    pending change.
- **Cause 2: Pixelland modulates (2 calls).**
  - It moves from C major to B flat minor at about 120 s (a Krumhansl key estimate on the
    detector's own chroma). This is a real key change inside one record, and its novelty (0.88)
    is higher than a synthetic blend's (0.82), so no threshold or hold separates them.
  - What differs is how long the harmony sits between `NOVELTY_LEARN` (0.30) and `NOVELTY_ON`
    (0.65) before reading as a new key: 38-40 s on Pixelland, 7 s and 18 s on the 16 and 32 bar
    synthetic blends.
  - Fix: any harmony that first reads as new after more than `MAX_DRIFT_S` (24 s) away from home
    is learned into the profile instead of called. A modulation straight from home is still
    called a new song.
  - Rejected: letting the profile learn a section once the music returns home. Replayed, it
    raised Pixelland's late novelty to 1.06 and called at 127 s.
- **Gain dependence**, traced, not changed:
  - Tempo path: the gain changed which metrical level was read and when. Rhinoceros re-read at
    0 dB only.
  - Harmony path: `SILENCE_RMS` (0.003, an absolute level) drops more quiet frames at -18 dB.
    Run harmony-only over Pixelland, the novelty traces at the two gains differ by up to about 0.02,
    which crosses the 0.65 edge (0.647 against 0.651 at 125 s), so the old code called at 136 s
    and 130 s. With the gate at 0, the traces are identical and both gains call at 136 s.
  - The gate is left as it is: both gains now hold, and a lower constant would only move the
    level where it bites.
- **Real track changes still caught.**
  - Synthetic blend timings are unchanged (107.04, 135.0 and 101.01 s).
  - Pixelland's first 75 s then Exit the Premises is called once. Hard cut: 32.2 s after the join
    at 0 dB and 22.3 s at -18 dB (live plays). 4 s crossfade: 17 s (replayed analyser inputs).
  - These two records share a key (harmonic novelty peaks at 0.36), so the call is on tempo
    (115 -> 128). The detector calls about 5 s after the analyser trusts the new tempo. The rest
    is the analyser withholding tempo for up to 20 s after the cut, and that delay depends on the
    gain.
  - Hard cuts at 75 s, live plays at both gains:
    - Pixelland -> Rhinoceros: 86.2 / 85.0 s. Rhinoceros -> Pixelland: 83.1 / 83.0 s. Both on
      tempo, the same as the old code.
    - Electrodoodle -> Pixelland is missed. Electrodoodle's tempo reference is 120 (a 3:2
      re-read of 80), and Pixelland's 115 is within 4% of it. The drift rule then learns
      Pixelland's harmony.
    - The old code "caught" that join at 77 s only through Electrodoodle's own false call, the
      same 77.1 s call it makes playing alone.
  - Harmony only (tempo withheld), 20 hard cuts between the five records: the old code calls 8
    and the new code 5. The three it loses were called 43-73 s after the cut by the old code.
- **Brightness between gains** after both sends are learned (this run, before -> after):
  - Pixelland -19.6% -> -13.5%, Electrodoodle -20.0% -> -15.5%, Exit the Premises -25.0%
    unchanged.
  - Raving Energy -27.3% -> -12.0% and Rhinoceros +7.3% -> -26.7% are not like for like: their
    "both learned" window starts at 90 s before and 60 s after.
  - Every record still misses #63's tolerance: the cold start (point 1) is unchanged.
- **Tests:**
  - `tests/test_real_record_song_hold.py` (opt in): each record at both gains, and the join
    (hard cut and 4 s crossfade, within 40 s).
  - Unit tests in `tests/unit/test_track_change.py` for metrical re-reads, a stale pre-30 s tempo,
    and a key reached after 16 s against 36 s in the middle zone.
- **New limits (the drift rule is a trade-off).** These are now learned, not called, unless the
  tempo moves:
  - A beatmatched blend that spends more than 24 s in the middle zone: longer than about 40 bars
    at 126 BPM.
  - A cut made while the outgoing record sits in its middle zone.
  - A new key in the minute or so after the rule engaged. On key profiles: a third key 20 or 60 s
    after the drift is learned; after 120 s it is called within 8-10 s. A fourth key after a
    swallowed third is called within 9-10 s, so misses do not compound.
  - `MAX_DRIFT_S = float("inf")` restores the old harmony behaviour (Pixelland would call again)
    and keeps the tempo fix.
- **Tempo limits:**
  - A real change between records whose tempos sit at a half, double or 3:2 ratio (within 4%) is
    caught only on harmony.
  - 4:3 is not folded. Electrodoodle at -18 dB read 160.2 against a 120 reference for 7 s, and
    only its 0.43 confidence (gate 0.5) kept that from being a change.

## Known limits

- Five records, all by one composer, none with an obvious drop. Drop detection on recorded music
  is still owed: it needs records with a real build and drop (and a DJ mix for the track-change
  detector).
- First 150 s only. The send is still converging for most of that, so the comparison "after
  both sends are learned" covers 60-90 s per record.
- The beat check reads the engine's own clock. A fixture change on the clock's beat on a record
  where the clock holds the wrong tempo still counts as "on the beat".
- librosa's tempo is a second estimator, not ground truth. Where it and the analyser agree (all
  five records, within 1.1 BPM), the clock's departures from them are taken as errors.
- One rig (club_night), one look seed (1). The virtual clock makes every run repeatable. A
  different seed draws different looks and so different brightness numbers per window.
