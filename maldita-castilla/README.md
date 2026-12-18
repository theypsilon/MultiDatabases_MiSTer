# Maldita Castilla MiSTer database

- Database ID:
  [`MultiDatabases/maldita-castilla`](https://theypsilon.github.io/DB-Inspector_MiSTer/?database-url=https%3A%2F%2Fraw.githubusercontent.com%2Ftheypsilon%2FMultiDatabases_MiSTer%2Fdb%2Fmaldita-castilla%2Fdb.json)
- Upstream:
  [`gmcnaught/maldita.castilla-mister`](https://github.com/gmcnaught/maldita.castilla-mister)
- Database URL:
  `https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/db/maldita-castilla/db.json`

Maldita Castilla MiSTer is a hybrid FPGA/ARM port of Locomalito's GameMaker
game. The ARM-side `gmloader` engine runs the original game and, since upstream
v0.5.0, draws through OpenGL ES 2.0 on Pinedra GPU's ES2 profile core (renamed
"Maldita Castilla") with Mesa's pinedra driver. The database follows the latest
stable, versioned upstream release and installs its dated core and Cores-menu
MGL, the ARM engine and its launcher, the mister-hybrid `main=` hook with this
core's registry entry, the GL runtime libraries, Pinedra GPU's licences and
source note, the included game, and the `Scripts/MalditaCastilla.sh` and
`Scripts/MalditaCastilla_CoresMenu.sh` menu entries. Everything else lands
under `_Other/` and `games/gmloader/`.

The original `game.droid` data is byte-identical to Locomalito's original
`data.win`. Locomalito publishes the original game—not the commercial EX
edition—under
[CC BY-NC-ND 4.0](https://creativecommons.org/licenses/by-nc-nd/4.0/legalcode.en).
That permits noncommercial sharing of unmodified material with attribution.
See the [official game page](https://locomalito.com/games/maldita-castilla) and
the [license terms](https://creativecommons.org/licenses/by-nc-nd/4.0/legalcode.en).

## Installation

Download
[`downloader_MultiDatabases_maldita-castilla.zip`](https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/db/maldita-castilla/downloader_MultiDatabases_maldita-castilla.zip),
extract it to `/media/fat` on the MiSTer SD card, and run the MiSTer updaters.

No manual `MiSTer.ini` edit is required. Run **MalditaCastilla** from the
MiSTer **Scripts** menu once. That first run adds

```ini
[Maldita Castilla]
main=/media/fat/games/gmloader/platform/MiSTer_hybrid
```

to `/media/fat/MiSTer.ini` (backing the file up first) and starts the game.
After that, selecting `/media/fat/_Other/Maldita Castilla.mgl` or the dated
`/media/fat/_Other/MalditaCastilla_YYYYMMDD.rbf` from MiSTer's **_Other** menu
is enough: the core loads, and the `main=` hook starts the ARM engine through
`games/gmloader/launch.sh`, which its entry in
`games/gmloader/platform/hybrid.d/` names. **Scripts → MalditaCastilla_CoresMenu**
turns that `main=` line off and on again. Do not point `main=` at `launch.sh`
or another shell script. Creating an empty
`/media/fat/games/gmloader/NOENGINE` file stops the hook from starting the
engine without editing `MiSTer.ini`.

**Upgrading from the v0.3.x database:** its instructions set
`main=games/gmloader/MiSTer_Maldita`. Upstream v0.4.2 and later install a
small script at that path which, on the next core load, rewrites the line to
the one above (backing `MiSTer.ini` up first) and starts the game. Running
**Scripts → MalditaCastilla** once makes the same change. The update removes
the `games/Maldita Castilla/` launcher and module files.

**Upgrading to v0.5.0 (Pinedra GPU):** nothing to set up; every path and the
`main=` line stay the same. The update removes the older dated fabric core, the
`mem_wc` kernel modules and `mesa/libtinfo.so.6`, none of which this release
uses. No BIOS file or separately supplied game file is required.

No daemon is required. When upgrading an older manual installation, delete a
leftover `/media/fat/games/Maldita Castilla/_handler.sh` before launching: the
Master_Daemon treats that filename as a hook and can otherwise start a second
engine. Older dated `_Other/MalditaCastilla_*.rbf` files left by a manual
install are deleted by the launcher on its next start (upstream v0.5.0 and later).
