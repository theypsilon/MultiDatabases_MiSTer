# RetroTV database

- Database ID [`MultiDatabases/retrotv`](https://theypsilon.github.io/DB-Inspector_MiSTer/?database-url=https%3A%2F%2Fraw.githubusercontent.com%2Ftheypsilon%2FMultiDatabases_MiSTer%2Fdb%2Fretrotv%2Fdb.json.zip)
- Upstream [datagod/RetroTV](https://github.com/datagod/RetroTV)
- Database URL `https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/db/retrotv/db.json.zip`

RetroTV is a hybrid FPGA/ARM TV channel player. This database selects the
MiSTer payload from the latest tagged installer, including the standalone
Main executable, launcher, core, scene artwork and bundled channels.

## Installation

Extract [downloader_MultiDatabases_retrotv.zip](https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/db/retrotv/downloader_MultiDatabases_retrotv.zip)
to `/media/fat` and run the MiSTer updaters. Use only one RetroTV feed.
If switching from the upstream subscription, remove `downloader_retrotv.ini` first.

Run **Scripts → retrotv_setup** once, then reboot and open **Other → RetroTV**.
The script backs up changed files, adds the controller to `linux/user-startup.sh`
and sets the following in `MiSTer.ini`:

```ini
[RetroTV]
main=MiSTer_RetroTV
```

No BIOS or game files are required. Use recent MiSTer Linux with Python 3.9+
and 1080p HDMI for cabinet views. Personal video channels use MPEG-2 Program
Stream `.mpg` with MP2 audio. See the [upstream guide](https://github.com/datagod/RetroTV/blob/codex/retrotv/INSTALL.md)
for optional streaming tools and removal.
