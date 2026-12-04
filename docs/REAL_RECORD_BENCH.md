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

1. **A quiet booth send makes the first 1.5 to 2 minutes of a real record dim.** (Fixed by #69
   from 20 s; see the #69 section.)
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

3. **The beat clock does not hold some records' tempo.** (Mostly fixed by #68; see the #68
   section. Electrodoodle still follows its analyser's 3:2 re-reads.)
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
fail as XPASS the day the send is learned fast enough on a real record. (That day was #69: it now
passes, and its marker is gone.)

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

## #68: the beat clock holds real-record tempos

Finding 3. Fixed in the engine's beat clock (`effects_engine.py`, `_beat_clock_observe`) and the
analyser's tempo tracker (`tempo_tracker.py`).

- **Before / after** (this bench, five records, 150 s; one run each side, 3-4 Dec 2026):

  | record | gain | clock BPM median (p10-p90), before -> after | re-takes | held 15 s from | held to the end from |
  |---|---|---|---|---|---|
  | Electrodoodle | +0 | 119.8 (79.8-150.1) -> 80.7 (80.0-120.0) | 69 -> 7 | 77.18 -> 6.65 | 136.55 -> 114.67 |
  | Electrodoodle | -18 | 119.7 (80.1-159.1) -> 80.7 (79.1-120.5) | 55 -> 7 | 75.2 -> 6.28 | 143.7 -> 143.7 |
  | Exit the Premises | +0 | 128.4 (126.9-161.1) -> 128.1 (127.7-129.2) | 83 -> 15 | 13.9 -> 13.57 | 128.08 -> 13.57 |
  | Exit the Premises | -18 | 128.4 (127.3-161.5) -> 128.1 (127.7-128.6) | 83 -> 15 | 15.2 -> 12.73 | 128.08 -> 12.73 |
  | Pixelland | +0 | 115.0 (114.8-115.1) -> 115.0 (114.8-115.0) | 0 -> 0 | 2.1 -> 2.0 | 2.1 -> 2.0 |
  | Pixelland | -18 | 115.0 (114.8-115.1) -> 115.0 (114.8-115.0) | 0 -> 0 | 1.97 -> 1.97 | 1.97 -> 1.97 |
  | Raving Energy | +0 | 122.0 (121.9-122.1) -> 121.9 (121.9-122.0) | 2 -> 0 | 12.4 -> 4.13 | 12.4 -> 4.23 |
  | Raving Energy | -18 | 122.0 (121.9-122.1) -> 121.9 (121.9-122.0) | 4 -> 0 | 12.4 -> 3.82 | 12.4 -> 3.87 |
  | Rhinoceros | +0 | 125.9 (123.6-126.6) -> 126.1 (125.9-126.5) | 20 -> 3 | 29.73 -> 6.13 | 125.07 -> 114.58 |
  | Rhinoceros | -18 | 126.0 (125.3-126.5) -> 126.1 (125.9-126.3) | 13 -> 1 | 4.83 -> 6.1 | 124.98 -> 6.1 |

  - The clock at 10 s: Raving Energy 60.1 -> 121.7, Rhinoceros 63.0 -> 128.5 (0 dB), Electrodoodle
    120.5 -> 81.5 (0 dB).
  - Exit the Premises' 15 re-takes all fall before 13.3 s, when its analyser first publishes a
    tempo; after that there are none (83 before, most of them 160 and 108).
  - The opt-in bench test's lock check (held 15 s from inside the first 15 s, median within 2% of
    the analyser's) now passes on all ten plays; before, it failed on four.
  - No song changes in any play (#67 holds). Sections, D5, D11 and brightness were not compared
    for this change.
- **Cause 1: the comb re-took peaks that were not the beat.** The clock's tempo comb sees one
  loudness value per analysis block, and on real records its best peak is often off the beat. It
  re-took any peak that led by 10% for 0.2 s: 160 and 107 (5:4 and 5:6) on Exit the Premises
  while the analyser said 128 at confidence 1.0, and 120, 150 and 180 on Electrodoodle. No list
  of ratios covers those. The analyser was consulted only through its instantaneous confidence,
  which on Electrodoodle reads 0 for 20 s at a time while it still names 80.
- **Cause 2: the analyser published half tempo first.** On Raving Energy and Rhinoceros the clock
  locked the right level at 1.95 s, then followed the analyser's first publication: 60.9 and 63.
  At 4.1 s one long-window read at half tempo (confidence 1.0) was paired with two at the tempo
  and won as "the more confident". The fast correction just after a publish never fired, because
  the held-support veto counts the held tempo's own double and half, and so removed the recent
  read it needed. The level then took the full 8 s (`LEVEL_UPDATES`). On Electrodoodle the
  analyser first published 60 (3:4) and took until 17.9 s to reach 80.
- **Fix, tracker:**
  - The first tempo is the level most of the agreeing reads name, by summed confidence.
  - For 4 s after the first publish, both windows naming another level (octave, 3:2 or 4:3) for
    1 s corrects it, judged on the recent read before the held-support veto.
  - Replayed: Raving Energy and Rhinoceros publish 121.9 and 126.0 at 4.1 s, and Electrodoodle
    corrects 60 -> 80 at 5.6 s.
- **Fix, clock: the analyser's tempo anchors it.**
  - Once a drum-aware analyser has reached confidence 0.35 on a tempo, that tempo anchors the
    clock for as long as the analyser names it, through zero-confidence stretches.
  - Held within 6% of it, no comb challenger is taken, and the rate eases to the analyser's tempo
    inside a 2% band. This changes the rate only, never the phase.
  - Away from it, the clock moves to the anchor (at the analyser's tempo, the phase slewed in, not
    snapped) only where the comb's own best is the anchor or a metrical level of it.
  - Without a tempo confidence, or before the analyser is trusted, the clock is exactly as before.
- **D6 still holds: an unambiguous comb overrules the anchor.**
  - The analyser publishes a real change 3-4 s late, still at full confidence on the old tempo.
    The musical 128 -> 150 test needs the phase back within 2 s, and the anchor alone failed it.
  - The comb overrules the anchor when its best peak scores at least 0.85 of its onset mass, the
    held tempo is under 0.6 of the best, the new tempo is no metrical level of the anchor, and all
    of that holds for 0.2 s. The tempo taken is then held the same way for 4 s; after that, an
    anchor still naming the old tempo takes the clock back.
  - Measured on the comb where the old clock challenged: the records' spurious peaks reach 0.52
    (Raving Energy), 0.60 (Exit the Premises) and 0.75 (Rhinoceros). Electrodoodle's loud 120 grid
    reaches 1.17, but mostly at levels of 80; it overrules twice in a 0 dB play (57.2 s to 180,
    68.6 s to 150, each a few seconds).
  - The musical change overrules at +1.78 s with a 0.91 peak; the old clock took +1.76 s. The
    margin is thin, and the thresholds were set on these six inputs.
  - Synthetic 128 <-> 174 with the real analyser: followed at +4.0 to 4.5 s, the same as before
    #68 (the analyser leads it there; 174/128 is close to 4:3, so it never overrules).
- **A brief misread the comb does not hear moves nothing.** In the gain-free set's breakdown at
  -6 dB, the analyser published 60.3 on a 128 BPM set at confidence 1.0, then decayed to 0 within
  1.5 s. Following it, the clock sat at 60 for 14 s and `test_gain_free_brightness` failed. The
  comb-level condition above keeps it out.
- **Tests:**
  - `tests/unit/test_beat_clock_anchor.py` (12, fast):
    - 80 not read as 120, with a comb control that does read 120;
    - 128 drum and bass never re-taken at 160 through the real analyser;
    - the first-level choice and its correction in two updates;
    - an ambiguous level kept;
    - 128 <-> 174 still followed, with the phase continuous every frame;
    - a brief misread ignored.
    - Five of these fail on the code before #68: 80 read at 120.5, 128 re-taken at 159, the
      first level, its correction, and 174 -> 128 drum and bass not held after the change. The
      misread guard fails on the #68 commit before it.
  - `tests/test_real_record_tempo_hold.py` (opt in): each record at 0 and -18 dB needs at least 60%
    of its frames after 20 s within 4% of its tempo, and at most 10 re-takes after 20 s. 9 pass;
    Electrodoodle at -18 dB is a strict xfail (below).
  - The re-take window (after 20 s, like the share) was chosen after seeing that Exit the Premises'
    15 all fall before its analyser publishes. The 60% and 4% were fixed before the after-run.
  - No existing assertion, tolerance or marker was changed. The bench test's strict xfail
    (brightness at -18 dB) still fails as it describes.
- **Known limits:**
  - Electrodoodle follows its analyser's own re-reads. The tracker hears 120 (3:2) at confidence
    0.9-1.0 from about 67 s, when the recent window stops hearing 80 (support 0.12-0.4), so no
    held-pulse test separates it from a real DJ move. It returns to 80 only at 113.9 s, because its
    80 reads sit under the publish confidence.
    - At -18 dB it also re-reads 120 and 160 from 127.8 to 143.7 s, at 0.49-0.52.
    - Held: 57.4% of the frames after 20 s at -18 dB (the xfail); 0 dB passes.
    - A confidence gate on 3:2 moves would also block the returns to 80 (confidence 0.40-0.41),
      so it was not added.
  - Rhinoceros at 0 dB still follows a one-second 126 -> 84 -> 126 re-read by the analyser at
    112.9-114.4 s.
  - On real records a real tempo change is followed when the analyser publishes it, unless the
    comb is as plain as a synthetic one. Hard cut from Pixelland (75 s) to Exit the Premises:
    - The analyser trusts 128 at +26.1 s (0 dB) and +16.4 s (-18 dB), and still says 115 at
      confidence 1.0 for the first 5 s.
    - The clock follows within 0.2 s of that, and holds 128 from then on. Until then it holds 115,
      and at 0 dB it also follows the analyser's first read of the new record, 64 (half), for
      about 11 s.
    - Before #68 it reached 128 at +3.4 s but kept re-taking 160 and 190 to the end. The share of
      frames near 128 after the cut: before 0.70 / 0.68, after 0.65 / 0.78 (0 / -18 dB).
    - No rule was found to end the hold sooner. After the cut the comb's best never scores over
      0.64, and the analyser is fully confident in the old tempo for 5 s. A lapse (held tempo
      under 0.2 for 2 s at confidence 0) would fire only at about +11 s, back to the chattering
      comb, so it was not added.
  - D6's 2 s is held on the synthetic change it is tested on (+1.77 s at 0, -6 and -18 dB, the same
    as before #68), not shown on recorded music.
  - Before the analyser first publishes (13.3 s on Exit the Premises), the comb chatters as
    before.

## #69: a quiet send is learned within 30 s

Finding 1 (the dim cold start), fixed in the gain-free meter
(`backend/app/services/audio/energy_reference.py`, `GainFreeEnergy._seed_send`).

- **Before / after at -18 dB** (this bench, five records, 150 s, 0 and -18 dB; one run each side,
  3-4 Dec 2026). "Level matched" is when the two send corrections come within 0.25 dB of the
  fader's 18 dB and stay there. It comes from the meter replayed on each play's own analyser
  inputs, and matches the bench's `send learned` column. "Rig" is the bench's -18 dB rig mean
  after 30 s against 0 dB's, and its 10 s windows inside #63's tolerance (first, and the first
  from which every later window is).

  | record | send learned s, before -> after | level matched from s, before -> after | rig after 30 s, before -> after | 10 s windows within: first / all from, before -> after |
  |---|---|---|---|---|
  | Electrodoodle | 59.8 -> 20.0 | 101.0 -> 20.0 | -43.2% -> +3.1% (within: 0.0011 under #63's 0.002 floor) | 80 / never -> 70 / never |
  | Exit the Premises | 61.1 -> 21.3 | 100.6 -> 21.3 | -40.8% -> +4.6% (missed) | 120 / never -> 30 / never |
  | Pixelland | 59.8 -> 20.0 | 102.2 -> 20.0 | -26.7% -> +0.7% | 90 / 90 -> 40 / 60 |
  | Raving Energy | 59.8 -> 20.0 | 101.7 -> 20.0 | -34.7% -> -0.4% | 100 / 100 -> 30 / 70 |
  | Rhinoceros | 59.8 -> 20.0 | 101.2 -> 20.0 | -50.7% -> -1.5% | 100 / 140 -> 30 / 140 |

  - From 30 s the correction gap reads 18.00 dB in every 10 s window of every record (before: 0.0
    until about 60 s, then climbing to 18 by 100-130 s).
  - The end state is unchanged: the final corrections are the same to 0.01 dB on all ten plays
    (for example Electrodoodle -7.30 and +10.70).
  - At 0 dB the first 20 s still render on the raw level, as before. From the seed they render on
    the learned send, 0.4 to 6.5 dB dimmer than the raw level (the records sit that far over the
    nominal send). Before #69 that happened at 60-75 s.
  - No song changes in any play (#67 holds). Tempo, sections and D5 timelines are as before.
- **Cause.** #63 learns the send only from a trusted reference, with the prior headroom gone.
  A record that never shows 9 dB of contrast keeps the headroom for #61's 20 s hold plus its 40 s
  fade. None of the five does: their window spread stays under 4 dB, and they are trusted at
  59.8-61.1 s. The send starts at the nominal one, an absolute level, so a quieter send then also
  waits for #63's 15 s brightening hold and converges on a 5 s constant: matched at about 100 s.
- **Fix.** Once, while the send has never been learned, after `SEED_MUSIC_S` (20 s, #61's
  `PRIOR_HOLD_S`) of real music over a flat window, the send is taken from the window itself:
  - `send_ref_db` from the window's loud part, with no headroom;
  - #64's `peak_send_db` and `master_weight` from its peaks and mastering reading, so a steady
    loud master is not dimmed until the weight wakes.
  - "Real music" means music blocks with an onset within 4 s. Silence, room tone and a steady hum
    never count, and a release (silence, a level jump) starts the count again.
  - The seed waits while a level step is being weighed.
  - It is taken exactly, not eased from the nominal send. Every input is the record measured
    against itself, so a -18 dB copy takes the 0 dB copy's values 18 dB down, on the same block.
    #63's rules are relative from then on and keep the two together.
  - Nothing else changed: the reference, the tiers, #63's trust, its hold and time constants, and
    #64's gate.
- **What still holds** (`tests/unit/test_cold_start_level.py`; replays of every synthetic capture
  before and after):
  - silence and room tone never seed, and the level under the floor is exactly 0;
  - an intro under a louder part (the club arc, the drop-contract track, the loud master) shows
    its contrast before 20 s and is not seeded. Their corrections are identical to the bit, so
    #63's hold and the drop-contract track's strict xfail are untouched;
  - a loud master at 0 dB renders within 10% of its raw level from the seed (#64);
  - a dynamic record is exactly on #63;
  - a quiet record is never lifted past the level #63 itself settles it at (the sparse trio: +14.26
    dB at the seed; #63 reaches +14.26 at 110 s when it is played long enough);
  - a section change after the seed steps the level on the same block (no latency added);
  - effect steps that are off read 0.0.
- **What moved, at 0 dB, from 20 s:** the musical suite's renders that are flat for 20 s are now
  measured against themselves 40 s sooner. This is #63's own end state, reached earlier:
  - click and drum renders: +0.9 to +1.5 dB;
  - the song and the DJ mix: the same end corrections as before, earlier;
  - the sparse trio: +14.4 dB for the last 4 s of its 24 s render. #63 would give it that once
    trusted.

  The musical suite passes unchanged (43 passed, 5 xfailed).
- **Tests:**
  - `tests/unit/test_cold_start_level.py` (14, about 35 s). Ten of them fail with the seed
    disabled.
  - `tests/test_real_record_cold_start.py` (opt in). On each record both sends are taken by
    30 s, and the corrections are 18 dB apart within 0.1 dB on every block after it (5 pass). The
    rig mean after 30 s is within #63's tolerance on 4 records; Exit the Premises is a strict xfail
    (below).
  - The bench test's strict xfail `test_real_record_minus_18_db_is_as_bright_as_0_db_after_30_s`
    (Pixelland) now passes. Its marker was removed, which tightens the test; the assertion is
    unchanged.
- **Known limits:**
  - **Exit the Premises misses on the rig, not the level.** Its corrections are 18.00 dB apart
    from 21.3 s, but D5 picks a different look timeline by gain: 11 picks at 0 dB against 8 at
    -18 dB, a chorus at 28.6 against 28.1 s, a sine wave from 73.8 against 75.0 s. That timeline is
    the same before and after #69. So -18 dB renders 4.6% brighter after 30 s, against #63's 3%.
    Electrodoodle passes only on #63's absolute floor (+3.1%).
  - **Other decisions that are not gain free now show.** Before #69, -18 dB was dim until 60 s+,
    which hid them. The synthetic loops measured them:
    - D11 planned two pre-drop blackouts (40 and 56 s) on a seamless loud master at 0 dB only,
      identical from 60 s. (Put down here to the raw bands; #70 measured the cause: the bands
      reach D11 as spectrum shares, identical at both gains, and the build watch read the meter's
      drifting reference as a build. Fixed in #70, below.)
    - The analyser's beat gate is absolute. A drum loop whose loud part sits at -30 dBFS at -18 dB
      counted 56 beats where 0 dB counted 79, so bar-clocked looks diverged.
    - After any lead-in (zeros or -70 dB noise) the beat clock settles a few ms apart between
      gains. Pulsing looks then differ by about 0.002 frame by frame, with the level identical.

    The unit test compared the rig with D11 off and the music from 0 s for these reasons. Since
    #70 it runs with D11 on, inside the same tolerances.
  - **Twenty seconds at the old send.** Until the seed, the rig renders on the raw level as before,
    so a -18 dB send is dim for the first 20 s of the first record.
  - **A record that shows its contrast first** (an intro, then a build) is learned by #63's path
    as before. From cold at -18 dB that is still slow: the club arc matches at 56 s.
  - **The seed is one decision on the first 20 s of music.**
    - A record whose first 20 s are a steady quiet intro (flat, with a beat) is taken as its own
      loud part. When the louder part arrives, the send follows it up (dimming is learned at
      once), so that intro renders brighter than #63 would have rendered it.
    - The send is not re-seeded after a release or a track change. It is the booth's level and
      holds across records, as in #63.
  - **The floor is still absolute.** At -18 dB a sparse record with blocks under -48 dBFS seeds a
    few blocks later than at 0 dB (the house drum loop: 0.74 s, a 17.93 dB gap, about 1% of
    brightness).

## #70: D11's automatic hits do not depend on the input gain

The same record at -18 dB and at 0 dB should fire the same D11 hits (accents, impacts, pops, drop
hits) and the same pre-drop blackouts, on the same beats. Fixed in the hits' build watch
(`backend/app/services/effects/dimmer_hits.py`, `BuildWatch`; the level it reads comes from
`EffectsEngine._hit_trend_level`).

- **Before / after** (this bench, five records, 150 s, 0 and -18 dB, 4 Dec 2026). From 30 s,
  when both sends are learned (#69). "Events" are D11's hits and its pre-drop blackouts; the
  bench now records blackouts too (`Play.blackouts`), because a blackout whose drop never
  confirms is no hit. "Same beat" is the bench's `compare_hits` (now printed per record): the
  same kind within a quarter beat, as matched / events at 0 dB / events at -18 dB. None of the
  five has a drop, so every blackout here is a false one.

  | record | blackouts 0 / -18 dB, before -> after | accents 0 / -18 dB, before -> after | on the same beat, before -> after |
  |---|---|---|---|
  | Electrodoodle | 5 / 3 -> 2 / 3 | 4 / 7 -> 6 / 7 | 2 of 9 / 10 -> 2 of 8 / 10 |
  | Exit the Premises | 3 / 2 -> 1 / 1 | 64 / 64 -> 65 / 65 | 61 of 67 / 66 -> 65 of 66 / 66 |
  | Pixelland | 6 / 6 -> 4 / 3 | 4 / 4 -> 4 / 4 | 8 of 10 / 10 -> 5 of 8 / 7 |
  | Raving Energy | 4 / 4 -> 0 / 0 | 71 / 73 -> 76 / 78 | 70 of 75 / 77 -> 76 of 76 / 78 |
  | Rhinoceros | 4 / 4 -> 1 / 1 | 41 / 41 -> 41 / 41 | 45 of 45 / 45 -> **42 of 42 / 42** |

  - False pre-drop blackouts: 22 at 0 dB and 19 at -18 dB before, 8 and 8 after.
  - Accents changed a little (more where the rig was no longer drained). They were already
    gain free in D11's reads; where they differ, the flash ledger or the clock is why (limits).
  - Tempo, sections and D5's picks are as before. The rig after 30 s is a little brighter
    (fewer drains; Pixelland 0.0393 -> 0.0397 at 0 dB, Rhinoceros 0.0596 -> 0.0621), and the
    -18 dB / 0 dB comparison moved with it: Electrodoodle +3.1% -> +0.5%, Exit the Premises
    +4.6% -> +3.3%, Pixelland +0.7% -> +1.7%, Raving Energy -0.4% -> 0.0%, Rhinoceros -1.5% ->
    -1.5%. All five are inside #63's tolerance now: Exit the Premises' strict xfail in
    `tests/test_real_record_cold_start.py` passed, and its marker was removed (the assertion is
    unchanged).
- **Cause.** Measured on the #69 loop, the club arc and these records: the audio values D11
  reads reach it identical at both gains on every block with sound (the level against the
  track since #61, the bands as shares of the spectrum, the flux as a ratio, the programme
  level), with two exceptions listed under the limits, neither of which moves a hit here. The
  "raw bass, mid and high" named in #69 were not the cause. The build watch was: it compared
  bars on the level against the track, whose reference moves by itself. On a flat record the
  cold-start headroom (#61) fades over 40 s and that level climbs 8 dB, about 3% a bar: exactly
  the build watch's "rising" step. A steady master read as a build, and the watch projected
  drops and drained the rig for them. Whether it did at a given gain came down to that 3% edge,
  which the two gains' beat clocks (a few ms apart, #69) tipped differently: on the #69 loop it
  anchored at bar 15 at 0 dB (a drained blackout) and 14 at -18 dB (a projection already past).
- **Fix.** `AudioBlock.level`: the raw level, unclipped, with the fader moves the analyser
  recognised taken out (`EffectsEngine._hit_trend_level`). It is linear in the signal, so every
  bar-over-bar ratio is the same at any gain, and nothing in it moves by itself. The build
  watch's rise tests read it.
  - The quiet-material floor (`ABS_ENERGY_FLOOR`) still reads the level against the track, and
    so do the onsets and the drop confirmation, which compare against their own recent past.
  - It reuses the #61 and #64 machinery (the unclipped detector level, the fader offset): there
    is no second normaliser. Without a gain-free meter (the demo, hand-driven tests) it is None
    and the watch reads `energy` exactly as before.
  - Nothing else changed: onset gates, debounce, spacing, caps, the drop plan and its
    confirmation, the flash ledger, the engine's drop anticipation (already on ratios and shares)
    and the section detector. No latency is added: the block is read on the next frame, as
    before.
  - **Tried and taken out:** sharing a block across a bar line by its overlap, so that a bar line
    a few ms elsewhere moves a bar's mean by a sliver instead of a whole block. It made Pixelland
    agree (7 of 7 / 7) and Rhinoceros stay so, but at a section step it leaks the louder bar's
    first block into the bar before. On the musical contracts' build-without-drop that read as
    a second rising bar, anchored the build a bar early (beat 61 against the predictor's 65),
    and failed three contracts (the speculative dip's floor, the commit step, playback down).
- **What holds:**
  - With the fix switched off (`_hit_trend_level` returning None, the watch reading `energy` as
    before), 2 of the 22 tests below and in `test_cold_start_level.py` fail: the #69 loop (0 dB
    drains the rig) and the per-fixture gain test with D11 on (rig mean 0.207 against 0.197).
    The club arc comparison passes either way: its build is a real step, and its accents match
    through the replayed level. The pure `BuildWatch` tests pass `level` themselves and pin the
    watch's side of the change.
  - `tests/unit/test_d11_gain_free.py` (8 tests, about 40 s):
    - the build watch: a drifting reference over a flat raw level is no build; a real build
      anchors on the same bar with the same confidence at 0, -18 and -30 dB; quiet material is
      still no build; with no trend level it reads exactly as before;
    - the club arc at 0 and -18 dB through the analyser and the venue engine: the same accents,
      the pre-drop blackout and the drop hit (on the drop, within 0.1 s) on the same beats, and
      nothing at one gain only. The -18 dB play renders the rig at the 0 dB play's send-corrected
      level, as #63 gives once learned (on this contrast-first arc about 55 s in); everything D11
      reads is its own;
    - #69's loop: no drain, blackout or drop at either gain;
    - silence and a steady quiet bed: no hit, no drain, no blackout, and the hits are not
      engaged in silence.
  - `tests/unit/test_cold_start_level.py`: the per-fixture gain test now runs with D11 on, in
    its unchanged tolerances.
  - `tests/test_real_record_d11_gain.py` (opt in, like the other real-record tests, about 4
    minutes): Rhinoceros fires every event on the same beat at both gains from 30 s; the other
    four are strict xfails with the measured causes below.
  - Off fixtures read exactly 0, onset debounce and the hits' latency (one frame from the onset
    block) are unchanged: `tests/unit/test_dimmer_smart_hits.py` passes as it was.
- **Known limits.** The first three are strict xfails in the opt-in test, with these numbers.
  - **The beat clock.** Exit the Premises' engine clock counts one beat apart between the gains
    for the whole play (133.99 / 132.99 beats at 60 s, 304.61 / 303.61 at 140 s), with the hits'
    inputs differing only on the first 3 blocks (digital silence), so its bar line is on a
    different 1 and its one blackout lands 2 beats apart. Why the count starts a beat apart was
    not traced. Electrodoodle's clock wanders between 80 and 120 BPM, differently at each gain
    (6.4 beats apart by 60 s), so its bars are not the same bars.
  - **The flash ledger watches the rendered rig.** On Raving Energy D11's inputs are identical
    and the clocks within 0.01 beat, but the ledger grants two more accents at -18 dB: the rig's
    levels differ by a few thousandths frame by frame (#69), and an accent at the edge of the
    flash budget goes one way or the other. The ledger mirrors the output stage's flash limit, so
    it has to watch what is really sent. For the same reason, before the send is learned (the
    first 20 s after #69, or about 55 s on a record that shows its contrast first, like the club
    arc) a -18 dB rig renders dimmer and D11 is granted more accents there.
  - **D11's bar placement.** Each block falls wholly in the bar of the frame that reads it. On a
    record whose level does climb about 3% a bar, a few ms of clock can still tip the rising
    edge: Pixelland anchors a bar apart (blackouts for beats 184 and 188, and one for 216 at
    0 dB only). See "tried and taken out" above.
  - **The programme level's gate is absolute.** The analyser's `normalized_energy` (D11's
    `programme`) is scaled to 0 by an rms gate between -74 and -62 dBFS. At -18 dB a record's
    quietest blocks fall into it: on Electrodoodle 95 of 3229 blocks read lower at -18 dB (the
    references themselves are exactly 18 dB apart). All of them read 0.44 or less at 0 dB, under
    the drop confirmation's 0.60, so no confirmation changes; a louder record with near-silent
    gaps could differ. The gate also feeds the section detector's drop gate, so it was left as it
    is. The band shares differ only on digital-silence blocks (-120 dBFS and below), where the
    share's epsilon dominates and every level reads 0.
  - **A pad after silence.** The section detector calls a steady bed's arrival a buildup at both
    gains, and the build watch then watches it. At -18 dB only, the watch's bar 5 held a few
    more blocks and a few more high-band steps (4 against 1), its confidence reached the 0.55
    gate, and it briefly projected a drop it never drained for. No hit and no blackout either way.
  - **The build watch still builds on any rise.** A record whose level really climbs bar after
    bar over busy hats still reads as a build (1-4 false blackouts in 150 s on four of these
    records). Each glides back unconfirmed (the anticipation contract: only ever less light).
    Real-record drop detection is still owed (see below).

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
