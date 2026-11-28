# Export back to the console

Status: **built, and tested only by reading the files back with this system's
own importers.** No file here has been loaded into a grandMA2 desk, grandMA2
onPC, MA3D or Capture. Treat the first import on real software as a test, in a
copy of the show. The frontend changes were not typechecked or run in the
session that wrote them (no `node_modules` in the worktree): run `npm test` and
`npm run build` in `frontend/` before relying on them.

## What it is for

A rig is patched, placed and grouped here (imported, laid out on a template,
tapped into place). This writes that rig out again so the house desk and a
visualiser agree with it:

| File | For | Carries |
| --- | --- | --- |
| grandMA2 fixture layer XML | the desk's Import | patch, 3D position, rotation, one layer per group |
| grandMA2 command-line script | reading, then pasting | patch, labels, groups by fixture ID |
| MVR | MA3D, Capture, any MVR reader | patch, 3D position, rotation, groups, GDTF files where held |

## Where the data comes from

One function reads the rig, and all three writers read only what it returns
(`backend/app/services/console_export/model.py`, `ExportRig`):

- **A database rig** is read from its `RigFixture` rows at the moment of the
  request: `universe`, `dmx_address`, `position_x/y/z`, `rotation_x/y/z`,
  `group_name`, `tags`, `fixture_number`. These are the rows the layout view
  edits, the 3D view draws and `rig_loader` gives the engine. Nothing is cached,
  so a fixture moved in the layout view is moved in the next download.
- **A demo preset** is read from its `FixtureSpec` list: the list
  `/api/demo/rig` serves to the 3D view and `create_venue_rig` gives the engine.

Tests hold this: the export is compared with `create_venue_rig`, with
`/api/demo/rig`, and with the database rows after an edit.

## Endpoints

All are `GET`, read-only, and send nothing to any device.

| Database rig | Demo preset |
| --- | --- |
| `/api/rigs/{id}/export/ma2-xml` | `/api/venues/presets/{name}/export/ma2-xml` |
| `/api/rigs/{id}/export/ma2-macro` | `/api/venues/presets/{name}/export/ma2-macro` |
| `/api/rigs/{id}/export/mvr` | `/api/venues/presets/{name}/export/mvr` |
| `/api/rigs/{id}/export/console-summary` | `/api/venues/presets/{name}/export/console-summary` |

`console-summary` is JSON: fixture and group counts, how many positions are
unplaced or unconfirmed, which GDTF files are in the MVR and which are only
named, and the notes below in words.

Query parameters:

- `mark_names=true` (all three files): append ` (position unconfirmed)` to the
  name of each fixture whose position nobody has confirmed.
- `first_group=N` (script): the group number the first group is stored at.
  Default 1.
- `include=all|patch|groups|focus` (script): which part to write. `focus` is
  the moving heads' Position presets, database rigs only: see
  [FOCUS_PRESETS.md](FOCUS_PRESETS.md).
- `first_preset=N` (script): the first focus target is stored at
  `Preset 2.N`. Default 1.
- `notes=false` (script): leave out the `#` note lines, for a file that is
  commands only.

In the app: **Rigs > Import / Export > Export** has an *Export to a console*
section, and the 3D view's header has an **Export** button for the rig on
screen (a database rig or the demo preset).

## Conventions, and the one assumption

This system: metres from the centre of the floor, X across, Y up, -Z upstage;
universes counted from 0; addresses 1 to 512.

Both grandMA2 and MVR are right-handed with Z up. The files are written with
**+Y upstage**, which is the same assumption the importers make
(`backend/app/services/fixture_library/stage_axes.py`):

    file x =  stage x
    file y = -stage z
    file z =  stage y      (height)

If the desk's stage is drawn with +Y toward the audience, the rig arrives
turned front to back. Check one fixture you can recognise before trusting the
rest.

Universes are written counted from 1 (this system's universe 0 is the desk's
universe 1). The XML and the MVR carry an absolute address: universe 2,
address 1 is 513.

## grandMA2 fixture layer XML

The layout the desk's own layer export uses, and the layout this system's
importer reads:

```xml
<MA xmlns="http://schemas.malighting.de/grandma2/xml/MA" major_vers="3" minor_vers="9" stream_vers="0">
  <Layer index="1" name="Dance Floor Spots">
    <Fixture index="0" name="Design Spot A1" fixture_id="1">
      <FixtureType name="2 ILS Demo Spot 16ch"><No>2</No></FixtureType>
      <SubFixture index="0" react_to_grandmaster="true" color="ffffff">
        <Patch><Address>1</Address></Patch>
        <AbsolutePosition>
          <Location x="-6" y="7.5" z="6.5"/>
          <Rotation x="0" y="0" z="0"/>
          <Scaling x="1" y="1" z="1"/>
        </AbsolutePosition>
      </SubFixture>
    </Fixture>
```

- One `Layer` per group the patch sheet shows (`group_name`). Fixtures with no
  group go in a layer called `Ungrouped`.
- `fixture_id` is the rig's fixture number.
- `Location` is metres, `Rotation` degrees.
- A fixture the rig never placed has no `AbsolutePosition` at all.
- The `Info datetime` is a fixed value, not the time of export, so the same rig
  is the same file.

### What the operator must still do on the desk

1. **The fixture types must already be in the show.** The file says where
   fixtures go, not what they are: it holds no channel definitions. Each type
   is referred to by a number and a name (`2 ILS Demo Spot 16ch`); the numbers
   start at 2 and are listed in a comment at the top of the file. Import the
   real fixture types into the show first, and make the numbers in the file
   match the show's (edit the file, or renumber in the show). A type whose
   footprint differs from the one patched here will overlap its neighbours:
   the script's notes list each type's channel count.
2. **Put the file where the desk imports from** (the `importexport` folder of
   the show drive or USB stick) and import it into the fixture layers from the
   setup's layer list. MA's documentation gives the command-line form
   `Import "file name" At Layers` from `EditSetup/Layers`
   (see the links below). Check it against your software version.
3. **Check the fixture IDs after import.** At least one report (Capture's
   forum) describes an XML layer import that kept the fixtures and lost their
   numbers. The script's patch lines address fixtures by ID, so they need the
   IDs to be right.
4. **Check one position and one rotation in the desk's 3D or stage view**
   before trusting the rest (see the axis assumption above).
5. **Fixtures turned about more than one axis.** One angle about one axis is
   exact. With two or three non-zero angles the result depends on the order
   the desk applies them in, which this system does not know. The MVR does not
   have this problem (it carries a matrix); the XML does.

## grandMA2 command-line script

Plain text, one command a line. Lines starting with `#` are notes for the
reader; they are not commands and should not be pasted (or use `notes=false`).

```
Assign Fixture 23 At DMX 1.353
Label Fixture 23 "Mezzanine Spot 1"
ClearSelection
Fixture 1 Thru 22
Store Group 1
Label Group 1 "Dance Floor Spots"
```

- `Assign Fixture N At DMX u.a` patches an existing fixture and **replaces any
  patch it had** (this is the desk's live-patch form).
- Every group in the rig is stored, in the order the patch first names it:
  the `group_name` shown on the patch sheet, then any further groups (a
  database rig's `group:<name>` tags, a preset's engine groups such as
  `floor_spots`). Fixtures are selected by ID, in patch order.
- If any position is unconfirmed, one more group, `Position unconfirmed`,
  holds those fixtures, so they can be found on the desk.

What the operator must still do:

1. **The fixtures must already exist under these IDs**, on types with the
   right footprint. The script creates no fixtures: this system could not
   confirm a command-line way to add them outside the setup dialogs, so it
   does not pretend to. Add them by importing the XML above or by hand.
2. **Choose where the groups go.** `Store Group N` onto a group that already
   exists makes the desk ask what to do, or replaces it, depending on the
   desk's settings. Use `first_group` to start in an empty range of the pool.
3. **Read it first.** `Assign ... At DMX` and `Label` are taken from MA's
   keyword pages; `Store Group N`, the bare `Fixture ...` selection line and
   `ClearSelection` are standard grandMA2 commands that were not individually
   re-checked against the manual in this session. The focus preset lines
   (`ClearAll`, `Attribute "Pan" At <degrees>`, `Store Preset 2.N`,
   `Label Preset`) were not checked either: see the list in
   [FOCUS_PRESETS.md](FOCUS_PRESETS.md#in-the-grandma2-script). Nothing was
   run on a desk.
4. The script carries **no fixture positions**. Those travel in the XML or the MVR.

For a database rig with moving heads, the script ends with one **focus
Position preset** per target (DJ booth, dance floor, audience, stage front,
straight down, and any custom points), with guessed positions marked in the
notes. How they are worked out and what to check on the desk:
[FOCUS_PRESETS.md](FOCUS_PRESETS.md).

## grandMA2 starter presets

So a programmer can busk on day one, the handoff pack
(`GET /api/rigs/{id}/handoff-pack`, [HANDOFF_PACK.md](HANDOFF_PACK.md)) also
carries `<rig>_ma2_starter_presets.txt`: command-line text in the same style as
the focus presets (`ClearAll`, select fixtures, `Attribute "..." At ...`,
`Store Preset P.N`, `Label Preset P.N "name"`). Paste it **after** the MA2
script: it selects fixtures by the ids that script patches. It is on by
default; `?starter_presets=false` leaves the file out. Written by
`backend/app/services/console_export/starter_presets.py` from each fixture's
profile channels (the rig's DMX mode). Database rigs only: a demo preset has no
channel lists.

| Pool | Slots | Presets |
|---|---|---|
| 1 Dimmer | 1.1-1.5 | Full, 75, 50, 25, Out |
| 4 Colour | 4.1-4.13 | White, Warm White, Red, Orange, Amber, Yellow, Green, Cyan, Light Blue, Blue, Congo, Magenta, Pink |
| 5 Beam | 5.1-5.5 | Shutter Open, Strobe Slow, Strobe Fast, Zoom Narrow, Zoom Wide |

Every preset keeps its slot even when nothing is stored in it, so Red is
always 4.3. Fixtures given the same values are selected together.

**Colour**, per fixture, in this order:

- **RGB mixing** (red, green and blue channels). With a white channel, the
  common part of R, G and B moves to white (RGBW). With an amber channel, the
  part amber can make moves to it. UV is set for Congo only. Every mix channel
  the fixture has is written, zeros included.
- **CMY**: cyan = 100 - red and so on.
- **Colour wheel**: the slot whose name gives the nearest hue, within 18
  degrees; White takes an Open/White slot, Warm White a CTO/warm slot. Split
  slots ("Red / Yellow"), rotation and rainbow ranges are ignored. A colour no
  slot is close to leaves that fixture out of that preset, and the notes say
  which slot was nearest.

**Dimmer**: fixtures with a dimmer channel. A fixture with no DMX mode is put
in with a dimmer assumed (said in the notes); an RGB fixture with no dimmer
channel is left out.

**Beam**, only where the profile has the channel:

- Shutter Open: the profile's named open value; a shutter channel with no
  ranges is taken as open at 255 (said in the notes).
- Strobe Slow / Fast: 10% and 90% of the profile's plain strobe range, read the
  same way as the identify and output code (`services/dmx/channel_ranges.py`).
  **A profile that names no strobe range gets no strobe preset**: none is
  invented.
- Zoom Narrow / Wide: ranges named narrow/spot and wide/flood; with no such
  names, 0 is taken as narrow and 255 as wide (said in the notes).

**Left out, with the reason in the file's notes**: fixtures with no DMX mode
(channels unknown) from colour and beam; fixtures with no colour control, or
only part of a mix (say red and blue); wheel colours with no close slot; beam
presets for a fixture without that channel or range.

**Unverified on a real desk.** Not run on a grandMA2 or onPC. In particular:

- The attribute names (`Dim`, `ColorRGB1`-`ColorRGB5`, `ColorMixC/M/Y`,
  `Color1`, `Shutter`, `Zoom`) are in one table, `MA2_ATTRIBUTES`, and must be
  checked against the show's fixture types.
- Dimmer and colour mix values are percent. Wheel, shutter, strobe and zoom
  values are the profile's DMX byte as a percent of 255. How the desk reads
  those depends on its fixture type far more than for dimmer and mix.
- Whether `Store Preset` makes a selective or universal preset follows the
  desk's store defaults.

## grandMA2 starter cue lists

On top of the starter presets the pack carries
`<rig>_ma2_starter_cues.txt`: for every group the MA2 script stores, a
**colour** cue list and a **dimmer** cue list, each on its own executor on
page 1. It is on by default; `?starter_cues=false` leaves it out, and
`?starter_presets=false` leaves it out too, because its cues point at those
presets (README.txt says so under **LEFT OUT**). Written by
`backend/app/services/console_export/starter_cues.py` from the same preset
table as the presets file, so a preset that file does not store is never
used here.

**Paste order:** the MA2 script (patch and groups), then
`<rig>_ma2_starter_presets.txt`, then this file. Each cue selects `Group N`
from the script and calls `At Preset P.N` from the presets file.

```
ClearAll
Group 1
At Preset 4.3
Store Sequence 101 Cue 1 /overwrite
Label Sequence 101 Cue 1 "Red"
...
Label Sequence 101 "Dance Floor Spots Colour"
Assign Sequence 101 At Executor 1.101
```

| | Cues | Sequence | Executor |
|---|---|---|---|
| Colour | Red 4.3, Amber 4.5, Green 4.7, Cyan 4.8, Blue 4.10, Magenta 4.12 | 101 + 2i | 1.(101 + 2i) |
| Dimmer | Full 1.1, 50 1.3, Out 1.5 | 102 + 2i | 1.(102 + 2i) |

`i` is the group's place in the script's group list, counted from 0: Group 1
gets 101 and 102, Group 2 gets 103 and 104, and so on. A group that is
skipped keeps its numbers, left empty. The MA2 script and the presets file
store no sequences or executors, so these numbers clash with nothing they
store; they will take over any sequence or executor of yours already there.
Executors stop at 1.190: groups past the 45th get no cue lists, and the notes
list them.

Rules, each reported in the file's notes with the reason:

- **Only stored presets, and only whole ones.** A preset goes in a group's
  cue list only if it holds every fixture of the group that takes that kind
  of preset at all. A wheel spot with no Amber slot keeps Amber out of its
  group's colour cue list; otherwise it would sit on the previous colour
  without anyone saying so. Fixtures that take no preset of that kind (no DMX
  mode, no colour control, no dimmer channel) are named and left aside.
- **At least two cues**, or the cue list is not stored.
- The **Position unconfirmed** group gets no cue lists: it marks guessed
  positions, it is not a group to busk.
- Colour cues carry **no intensity**: raise the group's dimmer cue list or a
  dimmer to see them. Cues refer to presets, so retouching Red changes every
  Red cue.

**Unverified on a real desk.** Not run on a grandMA2 or onPC, and the MA help
pages could not be read when this was written. In particular:

- The command forms `Store Sequence S Cue C /overwrite`,
  `Label Sequence S Cue C "..."`, `Label Sequence S "..."` and
  `Assign Sequence S At Executor 1.X` are written from the MA2 keyword pattern,
  not checked against the manual. `/overwrite` replaces a cue already at that
  number; other cues already in the sequence stay.
- The executors play as **cue lists stepped with Go**. To run one as a
  chase, set it to Chaser in its executor options on the desk: no command for
  that is written, as none was checked.
- Whether page 1 executors 101 to 190 exist as buttons depends on the desk and
  wings.

## grandMA2 starter effects

The pack also carries `<rig>_ma2_starter_effects.txt`: up to three effects per
group the MA2 script stores, kept in the Effects pool, so a programmer has a
dimmer wave and movement on day one. It is on by default;
`?starter_effects=false` leaves it out. The effects select fixtures by group or
fixture number and refer to no preset, so `?starter_presets=false` keeps them.
Written by `backend/app/services/console_export/starter_effects.py`. The shapes
and sizes are copied from the look library (`services/effects/live_looks.py`,
`live_dimmer.py`), and a unit test holds them to the library's values.

**Paste order:** the MA2 script (patch and groups), then the presets file, then
the cues file, then this file. It needs only the script's groups and fixture
ids. Putting it last is just the habit for the whole pack.

| Effect | Number | What it does | For |
|---|---|---|---|
| Dimmer Wave | 101 + 3i | Sine on the dimmer, 0 to 100, phase 0 Thru 360 across the group, so the group chases | Every fixture with a dimmer channel. A fixture with no DMX mode gets one on an assumption, as in the starter presets |
| Circle | 102 + 3i | Sine on pan ±28°, cosine on tilt ±18°, every head together | Fixtures whose profile has pan **and** tilt |
| Tilt Wave | 103 + 3i | Sine on tilt ±18°, phase 0 Thru 180 across the group (a ballyhoo-style ripple) | Fixtures whose profile has pan **and** tilt |

`i` is the group's place in the script's group list, counted from 0: Group 1
gets Effects 101 to 103, Group 2 gets 104 to 106, and so on. The numbers stay
the same when the script stores its groups higher up (`first_group`). An effect
or group that is skipped leaves its numbers empty. Effects stop at 999, so
groups past the 299th get none. The script, presets and cues files store no
effects, so nothing here overwrites what they store. Each effect is stored
with `/overwrite`, so it replaces an effect of yours already at that number.

Every effect runs at **EffectBPM 32**: one cycle every 4 beats at 128 BPM (the
library's chorus cycle). Pan and tilt sizes are degrees either side of the
position the fixtures already hold, so set a position first.

```
ClearAll
Group 1
Attribute "Dim"
EffectForm "Sin"
EffectLow 0
EffectHigh 100
EffectBPM 32
EffectPhase 0 Thru 360
EffectWidth 100
Store Effect 101 /overwrite
Label Effect 101 "Dance Floor Spots Dimmer Wave"
```

Rules. The file's notes give the reason for each one:

- **No executors.** No effect is assigned to an executor or a sequence. The
  starter cue lists use Executor 1.101 to 1.190, and the ten left on the page
  are too few for one per effect. Assign the effects on the desk.
- **Movement only for known moving heads.** A fixture with no DMX mode is not
  taken for a moving head, because its channels are not known. A fixture with
  pan but no tilt (or tilt but no pan) gets neither movement effect.
- **Part of a group.** When some of a group can't take an effect, it selects the
  rest by number (`Fixture 5 + 7`) instead of `Group N`, and lists the ones
  left out and why.
- **Not stored at all** when no fixture in the group can take it, for example
  Circle on a group of static washes. The header lists these before the first
  command.
- The **Position unconfirmed** group gets no effects.

**Unverified on a real desk.** Not run on a grandMA2 or onPC, and the effect
keywords were not checked against the grandMA2 help. In particular:

- The keywords `EffectForm`, `EffectLow`, `EffectHigh`, `EffectBPM`,
  `EffectPhase` and `EffectWidth`, the form names `"Sin"` and `"Cos"`, and
  `Attribute "Pan"` / `"Tilt"` / `"Dim"` as the way to choose what an effect
  line drives. They all come from one table (`MA2_EFFECT_KEYWORDS`, `MA2_FORMS`)
  in `starter_effects.py`, so a desk that reads them differently needs one
  edit. Try one effect on your desk's software before you paste the rest.
- Whether `EffectLow` / `EffectHigh` on pan and tilt are read as degrees
  relative to the held position, as intended, or in the fixture's own units.
- Whether `Store Effect N` stores the programmer's effect values as a
  selective effect for the selected fixtures, and how the desk sets that by
  default.
- Whether the desk's Effects pool goes up to 999.

## grandMA2 look library effects

The pack also carries `<rig>_ma2_look_effects.txt`, with the app's own named
looks from `services/effects/look_library.py` ("drop_fast_chase",
"moonlight_drift", 67 in all) as grandMA2 effects. Each group the MA2 script
stores gets one effect per look. A programmer moving the show to a desk then
gets the looks the engine plays, by name, and not only the starter shapes. The
file is on by default, and `?look_effects=false` leaves it out. It refers to no
preset, so `?starter_presets=false` keeps it, and it does not need the starter
effects file. Written by
`backend/app/services/console_export/look_effects.py`. It reads the library
and the live modules that perform it (`live_library.py`, `live_looks.py`,
`live_dimmer.py`, `live_moves.py`) and changes none of them.

**Paste order:** the MA2 script, the presets file, the cues file, the starter
effects file, then this file. It needs only the script's groups and fixture
ids.

**What a look becomes.** An effect holds up to two parts of a look:

| Part | From the library | As effect lines | For |
|---|---|---|---|
| Movement | `movement_pattern`, read through `live_library.MOVEMENT_TO_LOOK` into `live_looks.LOOKS` | tilt: sine on tilt. sweep: sine on pan. circle: sine on pan and cosine on tilt | Fixtures whose profile has pan **and** tilt |
| Dimmer | `dimmer_effect`, `chase_direction`, `chase_beats`, `chase_width`, read through `live_dimmer.dimmer_of` | Sine on the dimmer, 0 to 100. chase and circular: phase 0 Thru 360 across the group. ramp and left_right_kick: 0 Thru 180. odd_even: 0 Thru 180·(n−1), so neighbours sit half a cycle apart; kick_clap is the same shifted by 180 | Fixtures with a dimmer channel, or no DMX mode (a dimmer is assumed) |

- **Size** is the look's `amplitude_factor` times its section's size
  (`live_looks.SECTION_MOTION` for the look's first section). A section the
  renderer has no motion for, such as `predrop`, moves as a verse does, which
  is what the renderer does. Tilt is ±18° × size, capped at 24° like the
  renderer's. Sweep is ±28° × size.
- **Speed** is cycles a minute (`EffectBPM`) at 128 BPM. For movement it is
  128 × `speed_factor` / the section's cycle beats, with the renderer's
  half-beat floor. For the dimmer it is how often the busiest fixture
  cycles (`live_dimmer.cycles_per_beat`).
- **Width** of a chase pulse follows the library's spot: the share of the
  cycle the pulse is above half matches `chase_width`. A wide spot is a
  full-width sine.

**The limits.** The writer applies both before it writes a number:

- **Head speed.** No pan faster than `live_moves.MAX_PAN_DEG_PER_S` (240°/s) and
  no tilt faster than `MAX_TILT_DEG_PER_S` (180°/s), with the renderer's 5%
  headroom. A movement that would go faster is slowed, never quickened, and its
  notes say so. None of today's looks needs slowing at 128 BPM.
- **Flashes.** No dimmer takes a fixture dark to bright and back more than
  `live_dimmer.MAX_CYCLES_PER_S` (2.5) times a second, with 5% headroom. That is
  under the 3 flashes a second that photosensitivity guidance draws its line at.
  A chase that would pass more often is slowed by doubling its beats
  (`live_dimmer.fit_to_tempo`), as on the live renderer, and then clamped where
  the number is written. Today the fastest dimmer line is 128 cycles a minute
  (2.1 a second). The header gives the speed-master tempo above which that would
  pass 3 a second: 180 BPM.

**Never in an effect, on any look:** brightness levels (`base_dimmer`,
`chase_intensity`), beat bumps, strobe and blinder modes, colour, and
fixture-group isolation (`active_groups`). Strobe and blinder are left out
because the app strobes only at the front of a drop, under the venue's limit,
and a desk effect would strobe for as long as it runs. Colour is left out
because the library names how saturated and contrasting a look is and names no
colours, so there are no colour steps to write. A look's notes say which of its
own modes were left out.

**Looks that cannot be an effect** get no number. The header lists them with
the reason. Today there are three: `ethereal_flyout`, `impact_blackout_flash`
and `predrop_freeze`. Their movement flies from one position to another,
which an effect relative to the held position cannot do, and their dimmer is
level. A look whose only movement holds a position (`snap_look`) or flies is
still an effect when it has a dimmer chase. The movement is then named as left
out.

**Approximations**, listed in each effect's notes. An MA2 phase is one range
across the selection in group order, so:

- A ripple (the library's runs from the centre of each truss outward) becomes
  0 Thru 180 across the group.
- "rows" (alternate trusses half a cycle apart) becomes every head together.
- The library mirrors the two halves of a truss on a sweep or circle. Here
  every head swings the same way.
- A chase that bounces runs one way, as often past each fixture as the bounce.
  A chase from the centre out runs end to end. A circular chase goes round the
  group rather than the rig. A left/right swap puts the two ends half a cycle
  apart.

To read as the library's, order the group left to right on the desk.

**Groups.** An effect selects every fixture in the group that can take at
least one of its parts, in group order. Each attribute line acts on the
fixtures that have that attribute. A group of washes gets the dimmer part
alone, and a group with no dimmer gets the movement alone. An effect with
nothing for the group is not stored, and the header lists it. The
**Position unconfirmed** group gets none.

**Numbering.** The looks that can be effects are numbered in library order
from 0 (their *slot*, listed in the header). The i-th group of the script,
counted from 0, is stored at

    Effect 501 + 64i + slot

64 is the number of looks that can be effects. So Group 1 holds 501 to 564
and Group 2 holds 565 to 628. Effects stop at 999 (`starter_effects.LAST_EFFECT`),
so **seven groups** get look effects and later groups get none. The header says
so. The starter effects take 101 upward, three a group, and reach 501 only on
a rig with 134 groups or more. On such a rig, a look effect on a starter
effect's number is not stored. A change to the library (a look added or
removed) renumbers the slots. No effect goes on an executor.

**Unverified on a real desk.** Everything under the starter effects applies
here too: the keywords, the form names, degrees relative to the held position,
`Store Effect`, and a pool up to 999. Also:

- Whether one effect can hold lines at different speeds (`EffectBPM` per
  line), as the movement and dimmer lines here do.
- Whether a phase range wider than 360 (`0 Thru 540` for odd/even on four
  fixtures) is taken modulo 360, as intended.
- Whether an attribute line is passed over for a selected fixture that lacks
  that attribute (a wash in a mixed group), rather than refused.
- How `EffectWidth` shapes a `Sin`. The pulse width assumes it squeezes one
  cycle of the wave into that share and holds the low value for the rest.

## MVR

A ZIP holding `GeneralSceneDescription.xml` (MVR 1.6) and GDTF files.

```xml
<GeneralSceneDescription verMajor="1" verMinor="6" provider="Intelligent Lighting System" ...>
  <UserData><Data provider="Intelligent Lighting System" ver="1"> ... </Data></UserData>
  <Scene>
    <AUXData><Class uuid="..." name="Dance Floor Spots"/></AUXData>
    <Layers>
      <Layer name="Dance Floor Spots" uuid="...">
        <ChildList>
          <Fixture name="Design Spot A1" uuid="...">
            <Matrix>{1.000000,0.000000,0.000000}{0.000000,1.000000,0.000000}{0.000000,0.000000,1.000000}{-6000.000000,7500.000000,6500.000000}</Matrix>
            <Classing>...</Classing>
            <GDTFSpec>ILS Demo@Demo Spot 16ch.gdtf</GDTFSpec>
            <GDTFMode>Standard 16ch</GDTFMode>
            <Addresses><Address break="0">1</Address></Addresses>
            <FixtureID>1</FixtureID>
            <FixtureIDNumeric>1</FixtureIDNumeric>
```

- `Matrix` is MVR's 4x3 form: the fixture's three axes, then its origin in
  **millimetres**. Rotation is exact for any combination of angles: it is the
  matrix `Ry(rotation_y) * Rx(rotation_x) * Rz(rotation_z)` the 3D view turns
  the fixture by, moved into Z-up axes.
- Every fixture is a direct child of its layer, so its matrix is its place in
  the room.
- `Address` is absolute, on break 0. A fixture has one address here; a second
  DMX break is not modelled.
- A fixture the rig never placed has no `Matrix`.
- UUIDs are derived from the rig's id and the fixture's id (UUID version 5),
  so a fixture keeps its UUID across exports, renames and repatches, and a
  visualiser that matches on UUID updates the fixture instead of duplicating
  it.

### Groups in an MVR

A fixture can be in one layer and one class. The group the patch sheet shows
is written as both the fixture's `Layer` and its `Classing`. Groups overlap
(one spot is in `floor_spots`, `spots_chord_a` and `spots_left`), and MVR has
no element for that short of nesting, which allows one parent. So **every**
group, with its members, is also written in the `UserData` block:

```xml
<FixtureGroups>
  <FixtureGroup name="floor_spots">
    <Member fixture="<uuid>" fixtureId="1"/>
```

MA3D and Capture will not read that block. To get the overlapping groups onto
a desk, use the grandMA2 script.

### GDTF files

The fixture library stores a GDTF's file name, not the file. So the only GDTF
files this system can put in an archive are the ones it can write itself: its
three demo profiles (`ILS Demo@Demo Spot 16ch.gdtf`,
`ILS Demo@Demo Compact Spot 12ch.gdtf`, `ILS Demo@Demo Wash 14ch.gdtf`).

Every other fixture type is **named and not embedded**: `GDTFSpec` holds the
file name the library recorded, or `Maker@Model.gdtf` built from the profile
when it recorded none. The scene carries a comment listing them, and
`console-summary` lists them under `gdtf_not_embedded`. A visualiser will show
those fixtures as unknown until it is given a profile for each: add the real
GDTF files to the archive (it is a ZIP) under exactly those names, or assign
the types in the visualiser.

For the demo presets this means the bars, pars and strobes
(`ILS Demo@Demo LED 12ch.gdtf`, `ILS Demo@Demo Strobe 4ch.gdtf`) have no file.

## Fixtures whose position is unconfirmed

A fixture tagged `position_unconfirmed` (laid out on a template and not yet
tapped in place: see `FLASH_AND_TAP.md`) **is exported, at the position the rig
has for it**, and marked. The choice made here is to leave the fixture's name
alone by default, because a name is what the desk and the importer match on:

| File | Mark |
| --- | --- |
| MVR | listed under `UserData/Data/ConsoleExport/UnconfirmedPositions` by UUID and fixture ID |
| grandMA2 XML | an XML comment before the fixture (a desk ignores it) |
| grandMA2 script | a group `Position unconfirmed` holding those fixtures, and a note |
| all three, with `mark_names=true` | ` (position unconfirmed)` appended to the name |

Only the script's group and `mark_names=true` are visible on a desk or in a
visualiser. If the file is going to someone who will trust the positions, use
`mark_names=true`.

Importing this system's own MVR again reads the `UnconfirmedPositions` list
back, so a guess is still a guess afterwards (it returns with
`position_source:template` and `position_unconfirmed`). The grandMA2 XML has
no such read-back: a guessed position imported from it arrives looking
confirmed.

## Fixture numbers

A console needs each fixture ID once. `fixture_number` in a database rig may be
missing or repeated. The first fixture (in universe, address order) to ask for
a number keeps it; any fixture with no number, or one already taken, is given
the next number above every number that was kept. The summary says how many
were renumbered. A demo preset is numbered as its patch sheet is: 1 upward in
universe, address order.

## Fixtures that are switched off

A fixture switched off in the rig (an unmatched type, or an address clash found
at import) is still exported: the desk needs to know what sits on those
channels. The summary counts them. An address clash here is an address clash on
the desk too.

## Demo presets

A preset fixture is patched on this system's generic demo profile for its type
(16, 14, 12 or 4 channels), not on the real fixture it stands in for. The
export therefore names the demo profile as the type, so the footprint on the
desk matches the addresses. The real fixture is the *Source Fixture* column of
the preset's patch sheet (`docs/venues/`). The LIV preset's disclaimer is
written at the top of every file: it is an approximate recreation, not that
venue's patch.

## Deterministic output

The same rig gives the same bytes, every time and on every machine: fixtures
are written in universe, address, id order; UUIDs are derived, not random; no
clock is read (the XML's `Info datetime` and the ZIP's file dates are fixed);
the ZIP is stored uncompressed with no host information. Tests compare two
exports byte for byte.

## Tests

- `backend/tests/unit/test_console_export.py`: the LIV demo rig (131 fixtures,
  4 universes) exported to MVR and to grandMA2 XML and read back with
  `read_venue_file`: same count, universes, addresses, names, numbers and
  groups, positions within 1 mm. Every other preset the same. A small made-up
  rig covers what LIV lacks: fixtures turned about one and about three axes, an
  unplaced fixture, an unconfirmed one, missing and repeated numbers, names
  with quotes and ampersands. Script syntax, group order, determinism. The
  unconfirmed fixture is still unconfirmed after MVR export and import, and
  the same list under another program's provider name marks nothing.
- `backend/tests/integration/test_api_console_export.py`: the routes, against a
  rig imported into the database; an edit showing in the next export; the
  export matching `/api/demo/rig`; a rig's MVR posted back to
  `/api/import/venue` previews its one guessed position as not confirmed.
- `frontend/src/__tests__/consoleExport.test.ts`: paths and file names.

## What is left

- **Nothing has been loaded into grandMA2, MA3D or Capture.** That is the next
  step, and the import command, the type numbering and the axis direction are
  the three things to check first.
- **No grandMA2 group XML.** Groups go to the desk through the script. The
  desk's group export layout was not verified, so no file imitates it.
- **GDTF files are not kept by the library**, so real fixture types are named
  in the MVR and not embedded. Storing the uploaded `.gdtf` beside the library
  row would fix this.
- **The demo bars, pars and strobes have no GDTF.**
- **Overlapping groups in MVR** are in `UserData` only, which other software
  does not read. This system's importer does not read them back either: after
  export and import a fixture has its patch-sheet group and loses the rest.
- **The grandMA2 XML does not carry the unconfirmed mark back in.**
- **No trusses, room shell or scenery** are exported: fixtures only.
- **One address per fixture.** Multi-break fixtures and multipatch are not
  written.
- **grandMA3** is not targeted. MVR is the route into it.

## Sources for the grandMA2 commands

- Assign / live patch: <https://help.malighting.com/grandMA2/en/help/key_patch_livepatch.html>,
  <https://help.malighting.com/grandMA2/en/help/key_keyword_assign.html>
- Label: <https://help.malighting.com/grandMA2/en/help/key_keyword_label.html>
- Groups: <https://help.malighting.com/grandMA2/en/help/key_groups_create_groups.html>
- Export and import: <https://help.malighting.com/grandMA2/en/help/key_export_and_import.html>
- Layer import (`Import "file" At Layers`): <https://help.malighting.com/utility/en/help/ma_vectorworks_spotlight_plugin/key_vw_spotlight_plugin_import.html>
