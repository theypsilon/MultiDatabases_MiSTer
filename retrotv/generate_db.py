#!/usr/bin/env python3
"""Install the reviewed MiSTer payload from RetroTV's release ZIP."""
from pathlib import Path
import re
import sys
from xml.etree import ElementTree

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / ".github"))
from db_helpers import (
    SelectiveArchive, build_multi_selective_archive_database,
    generation_timestamp, generator_parser, github_latest_release,
    http_get_bytes, read_archive_members, release_asset_url, write_bundle,
)

FOLDER = "retrotv"
UPSTREAM = "datagod/RetroTV"
RUNTIME = "Scripts/.config/retrotv/"
CHANNELS = "games/RetroTV/channels/"
REQUIRED = {
    "MiSTer_RetroTV", "_Other/RetroTV.mgl", "_Other/.retrotv/RetroTV.rbf",
    "Scripts/retrotv_setup.sh", "Scripts/retrotv_remove.sh",
    "Scripts/Analyze_RetroTV_Channels.sh", "games/RetroTV/v2/cabinet.raw",
    RUNTIME + "install.py", RUNTIME + "retrotv-menu.sh",
    RUNTIME + "retrotv-broadcast.py", RUNTIME + "retrotv-news.py",
    RUNTIME + "retrotv-music.py", RUNTIME + "retrotv_overlay.so",
    RUNTIME + "retrotv-news-ca.pem", RUNTIME + "retrotv-news-font.mem",
}
DIRECTORIES = (RUNTIME, CHANNELS, "games/RetroTV/scenes/", "games/RetroTV/compact/",
               "games/RetroTV/backgrounds/", "games/RetroTV/frames/")


def select_payload(data):
    selected = {}
    seen = set()
    for member in read_archive_members(data):
        if member.archive_path != member.path:
            raise RuntimeError(f"Noncanonical archive path: {member.archive_path}")
        if not member.path.startswith("payload/"):
            continue
        dest = member.path.removeprefix("payload/")
        if dest not in REQUIRED and not dest.startswith(DIRECTORIES):
            raise RuntimeError(f"Unexpected RetroTV destination: {dest}")
        if dest.casefold() in seen or not member.data:
            raise RuntimeError(f"Duplicate or empty RetroTV file: {dest}")
        seen.add(dest.casefold())
        selected[dest] = member

    missing = REQUIRED.difference(selected)
    if missing:
        raise RuntimeError(f"Missing RetroTV files: {sorted(missing)}")
    launcher = ElementTree.fromstring(selected["_Other/RetroTV.mgl"].data)
    if (len(launcher.findall("rbf")) != 1
            or launcher.findtext("rbf") != "_Other/.retrotv/RetroTV"
            or launcher.findtext("setname") != "RetroTV"):
        raise RuntimeError("Unexpected RetroTV launcher target")
    return tuple(sorted(selected.items()))


def release_archive(release):
    tag = release.get("tag_name", "")
    if not re.fullmatch(r"retrotv-v[0-9]+\.[0-9]+\.[0-9]+", tag):
        raise RuntimeError(f"Unexpected RetroTV release tag: {tag}")
    version = tag.removeprefix("retrotv-")
    name = f"RetroTV-{version}-mister.zip"
    assets = [a for a in release["assets"] if a["name"].lower().endswith("-mister.zip")]
    if len(assets) != 1 or assets[0]["name"] != name:
        raise RuntimeError(f"Expected exactly one RetroTV installer named {name}")
    url = release_asset_url(assets[0])
    if url != f"https://github.com/{UPSTREAM}/releases/download/{tag}/{name}":
        raise RuntimeError("Unexpected RetroTV release URL")
    data = http_get_bytes(url)
    return SelectiveArchive(FOLDER, url, data, select_payload(data), f"RetroTV {version}")


def main():
    args = generator_parser(FOLDER, __doc__).parse_args()
    archive = release_archive(github_latest_release(UPSTREAM))
    database = build_multi_selective_archive_database(
        folder=FOLDER, repository=args.repository, timestamp=generation_timestamp(args.timestamp),
        archives=(archive,), filter_terms=(FOLDER, "other"), compressed_db_url=True,
    )
    files = database["archives"][FOLDER]["summary_inline"]["files"]
    for path, entry in files.items():
        if path.startswith(CHANNELS):
            entry["overwrite"] = False
    write_bundle(database, args.output)


if __name__ == "__main__":
    main()
