#!/usr/bin/env python3

from __future__ import annotations

import hashlib
import importlib.util
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.parse
import zipfile
import zlib
from pathlib import Path
from types import ModuleType
from typing import Sequence
from unittest.mock import call, patch
from xml.etree import ElementTree

import db_helpers


ROOT = Path(__file__).resolve().parents[1]


def load_generator(folder: str) -> ModuleType:
    path = ROOT / folder / "generate_db.py"
    spec = importlib.util.spec_from_file_location(
        f"test_{folder.replace('-', '_')}_generator", path
    )
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Unable to load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ThreeSArmMappingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("3s-arm")

    def test_maps_release_payload_to_mister_paths(self) -> None:
        destination_for = self.generator.destination_for
        self.assertEqual(
            "MiSTer_3S-ARM",
            destination_for("release/MiSTer_3S-ARM"),
        )
        self.assertEqual(
            "_Other/3S-ARM_20261021.rbf",
            destination_for("release/_Other/3S-ARM_20261021.rbf"),
        )
        # A dated core packed at the root of the ZIP lands in _Other all the
        # same; sole_core then holds whatever name it landed under to the
        # reviewed shape.
        self.assertEqual(
            "_Other/3S-ARM_20261021.rbf",
            destination_for("release/3S-ARM_20261021.rbf"),
        )
        self.assertEqual(
            "games/3s-arm/bin/3s-arm",
            destination_for("release/games/3s-arm/bin/3s-arm"),
        )

    def test_excludes_documentation_and_game_data(self) -> None:
        destination_for = self.generator.destination_for
        self.assertIsNone(destination_for("release/README.txt"))
        self.assertIsNone(
            destination_for("release/games/3s-arm/resources/SF33RD.AFS")
        )
        self.assertIsNone(destination_for("release/SF33RD.AFS"))
        # An undated core at the ZIP root is not a name this entry installs,
        # so it is not lifted into _Other either: sole_core then reports the
        # release as shipping no core at all.
        self.assertIsNone(destination_for("release/3S-ARM.rbf"))


class ThreeSArmReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("3s-arm")

    TAG = "v20261119"
    ASSET_NAME = "3s-mister-arm-2026-11-19.zip"
    ARCHIVE_URL = (
        "https://github.com/kimchiman52/3s-mister-arm/releases/download/"
        f"{TAG}/{ASSET_NAME}"
    )
    # The core as upstream dates it since v20261117. Only this datecode may
    # move (pull request #23), so the tests below vary it and vary nothing else
    # about the name without being refused.
    CORE = "_Other/3S-ARM_20261021.rbf"

    def archive(
        self, *, cores: Sequence[str] | None = None, exclude: str = ""
    ) -> bytes:
        """The layout of the release this database installs."""
        payload = {
            "MiSTer_3S-ARM": b"\x7fELF launcher",
            "games/3s-arm/bin/3s-arm": b"\x7fELF game",
            "games/3s-arm/lib/libSDL3.so.0": b"sdl",
            "games/3s-arm/lib/libminiupnpc.so.17": b"upnp",
            "games/3s-arm/licenses/LICENSE": b"agpl",
            "games/3s-arm/scripts/run-3s-arm.sh": b"#!/bin/sh\n",
            # Upstream's own notes, and the optional game data the user
            # supplies from their own PS2 copy: neither is published.
            "README.txt": b"notes",
            "games/3s-arm/resources/SF33RD.AFS": b"game data",
        }
        for index, core in enumerate((self.CORE,) if cores is None else cores):
            payload[core] = b"\xff\xff\xff\xffcore" + bytes([index])
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("games/3s-arm/resources/", "")
            for path, data in payload.items():
                if path != exclude:
                    archive.writestr(path, data)
        return output.getvalue()

    def run_generator(self, archive: bytes, output: Path | None = None) -> int:
        release = {
            "tag_name": self.TAG,
            "assets": [
                {
                    "name": self.ASSET_NAME,
                    "browser_download_url": self.ARCHIVE_URL,
                }
            ],
        }

        def apply_tags(database, **_kwargs):
            database["tag_dictionary"] = {"3s-arm": 0}
            for descriptions in (database["files"], database["folders"]):
                for description in descriptions.values():
                    description["tags"] = [0]
            for entry in database["archives"].values():
                for key in ("files", "folders"):
                    for description in entry["summary_inline"][key].values():
                        description["tags"] = [0]

        argv = ["generate_db.py"]
        if output is not None:
            argv += [
                "--output", str(output),
                "--repository", "theypsilon/MultiDatabases_MiSTer",
                "--timestamp", "1",
            ]
        with (
            patch("sys.argv", argv),
            patch.object(
                self.generator, "github_latest_release", return_value=release
            ),
            patch.object(self.generator, "http_get_bytes", return_value=archive),
            patch("db_helpers.apply_standard_tags", side_effect=apply_tags),
        ):
            return self.generator.main()

    def generated_database(self, archive: bytes) -> dict:
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "3s-arm"
            self.assertEqual(0, self.run_generator(archive, output))
            return json.loads((output / "db.json").read_bytes())

    def test_generates_the_database_from_the_release_zip(self) -> None:
        database = self.generated_database(self.archive())

        self.assertEqual("MultiDatabases/3s-arm", database["db_id"])
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            "db/3s-arm/db.json",
            database["db_url"],
        )
        self.assertEqual({}, database["files"])
        # The folder the README tells users to drop their own SF33RD.AFS into
        # is created even though nothing is installed in it.
        self.assertIn("games/3s-arm/resources", database["folders"])

        archive = database["archives"]["release"]
        self.assertEqual(self.ARCHIVE_URL, archive["archive_file"]["url"])
        self.assertEqual(f"Installing 3S-ARM {self.TAG}", archive["description"])
        self.assertEqual(
            [
                "MiSTer_3S-ARM",
                self.CORE,
                "games/3s-arm/bin/3s-arm",
                "games/3s-arm/lib/libSDL3.so.0",
                "games/3s-arm/lib/libminiupnpc.so.17",
                "games/3s-arm/licenses/LICENSE",
                "games/3s-arm/scripts/run-3s-arm.sh",
            ],
            sorted(archive["summary_inline"]["files"]),
        )

    def test_rejects_a_release_missing_any_required_file(self) -> None:
        for path in self.generator.REQUIRED:
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, f"missing.*{path}"):
                    self.run_generator(self.archive(exclude=path))

    def test_installs_the_core_at_whatever_date_upstream_ships(self) -> None:
        """Reviewed on pull request #23: the datecode MiSTer puts in a core
        filename is upstream's to move, so a rebuilt core publishes without a
        human. The core is installed where upstream publishes it, and the
        `[3S-ARM]` section of MiSTer.ini still applies because MiSTer derives
        a core's identity from the name with the datecode stripped."""
        for core in (
            self.CORE,
            "_Other/3S-ARM_19991231.rbf",
            # 2028 is a leap year, so this one is a date; see below for the
            # same day in a year that is not.
            "_Other/3S-ARM_20280229.rbf",
        ):
            with self.subTest(core=core):
                database = self.generated_database(self.archive(cores=(core,)))
                installed = database["archives"]["release"]["summary_inline"]["files"]
                self.assertEqual(
                    [core], [path for path in installed if path.endswith(".rbf")]
                )

    def test_rejects_a_core_whose_datecode_is_not_a_date(self) -> None:
        """The shape is not the whole of it: a core has to be dated with a
        calendar date, so eight digits that are not one stop the build rather
        than install a core nobody can place in upstream's history."""
        for core in (
            "_Other/3S-ARM_20261332.rbf",
            "_Other/3S-ARM_20270229.rbf",
            "_Other/3S-ARM_00000000.rbf",
        ):
            with self.subTest(core=core):
                with self.assertRaisesRegex(
                    RuntimeError,
                    f"not dated with a calendar date: {re.escape(core)}",
                ):
                    self.run_generator(self.archive(cores=(core,)))

    def test_rejects_a_core_renamed_beyond_its_date(self) -> None:
        """Everything but the date is still a reviewed contract. The `_Other`
        mapping passes any name in that folder straight through, so without
        this gate a rename would move the core file users have installed, or
        install it somewhere the MiSTer menu does not look."""
        for core in (
            # The undated name upstream shipped up to v20260417: coming back
            # to it is as much a rename as leaving it was.
            "_Other/3S-ARM.rbf",
            "_Other/3s-arm_20261021.rbf",
            "_Other/3S-ARM-20261021.rbf",
            "_Other/3S-ARM_2026102.rbf",
            "_Other/cores/3S-ARM_20261021.rbf",
        ):
            with self.subTest(core=core):
                with self.assertRaisesRegex(
                    RuntimeError, f"exactly one .* core, found: {re.escape(core)}"
                ):
                    self.run_generator(self.archive(cores=(core,)))

    def test_rejects_a_release_shipping_more_than_one_core(self) -> None:
        """The MiSTer menu lists every `.rbf` in `_Other` separately, so two
        cores would show 3S-ARM twice -- what upstream's own README warns
        about -- and the Downloader would keep both installed. This entry had
        no such check while its core name was pinned to a single string."""
        for cores in (
            (self.CORE, "_Other/3S-ARM_20261119.rbf"),
            (self.CORE, "_Other/3S-ARM.rbf"),
            (self.CORE, "_Other/SomethingElse.rbf"),
        ):
            with self.subTest(cores=cores):
                with self.assertRaisesRegex(RuntimeError, "exactly one .* core"):
                    self.run_generator(self.archive(cores=cores))

    def test_rejects_a_release_shipping_no_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "exactly one .* core, found: none"):
            self.run_generator(self.archive(cores=()))


class Mms2GbReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("mms2-gb")

    def test_selects_newest_dated_rbf(self) -> None:
        entries = [
            {
                "name": "Gameboy_20251023.rbf",
                "download_url": "https://example.com/Gameboy_20251023.rbf",
                "type": "file",
            },
            {
                "name": "GameboyColor.mgl",
                "download_url": "https://example.com/GameboyColor.mgl",
                "type": "file",
            },
            {
                "name": "Gameboy_20260623.rbf",
                "download_url": "https://example.com/Gameboy_20260623.rbf",
                "type": "file",
            },
        ]

        self.assertEqual(
            "Gameboy_20260623.rbf",
            self.generator.latest_rbf(entries)["name"],
        )

    def test_rejects_a_listing_without_a_dated_rbf(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Gameboy_YYYYMMDD"):
            self.generator.latest_rbf(
                [
                    {
                        "name": "GameboyColor.mgl",
                        "download_url": "https://example.com/GameboyColor.mgl",
                        "type": "file",
                    }
                ]
            )


class BrickBoyDmgReleaseTests(unittest.TestCase):
    CORE_URL = (
        "https://github.com/kandowontu2/BrickBoy_MiSTer/releases/download/"
        "0.5.1/BrickBoy.rbf"
    )
    MGL_REVISION = "c" * 40

    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("brickboy-dmg")

    @staticmethod
    def asset(name: str, url: str | None = None) -> dict[str, str]:
        return {
            "name": name,
            "browser_download_url": url or f"https://example.com/{name}",
        }

    def release(self) -> dict[str, object]:
        """A release shaped like kandowontu2/BrickBoy_MiSTer 0.5.1."""
        return {
            "tag_name": "0.5.1",
            "assets": [
                self.asset("BrickBoy.rbf", self.CORE_URL),
                self.asset("BrickBoy_0.5.1_Other.zip"),
            ],
        }

    def test_selects_the_exact_rbf_asset(self) -> None:
        release = self.release()

        self.assertIs(
            release["assets"][0],
            self.generator.select_rbf_asset(release),
        )

    def test_rejects_the_removed_upstream_core_name(self) -> None:
        """The old account's BrickBoy_DMG.rbf must not satisfy this entry."""
        with self.assertRaisesRegex(RuntimeError, "exactly one BrickBoy.rbf"):
            self.generator.select_rbf_asset(
                {
                    "tag_name": "v0.2.0",
                    "assets": [self.asset("BrickBoy_DMG.rbf")],
                }
            )

    def test_rejects_the_identically_named_pocket_project(self) -> None:
        """kathoc/brickboy-dmg-fpgacore v0.2.0 ships no MiSTer core."""
        with self.assertRaisesRegex(RuntimeError, "exactly one BrickBoy.rbf"):
            self.generator.select_rbf_asset(
                {
                    "tag_name": "v0.2.0",
                    "assets": [self.asset("brickboy-dmg-pocket.zip")],
                }
            )

    def test_rejects_an_ambiguous_release(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "found 2"):
            self.generator.select_rbf_asset(
                {
                    "tag_name": "0.5.2",
                    "assets": [
                        self.asset("BrickBoy.rbf", "https://one.example/core"),
                        self.asset("brickboy.rbf", "https://two.example/core"),
                    ],
                }
            )

    def test_the_shipped_mgl_keeps_the_brickboy_dmg_identity(self) -> None:
        mgl_path = ROOT / "brickboy-dmg" / "BrickBoy_DMG.mgl"

        self.generator.validate_mgl(mgl_path.read_bytes())

    def test_rejects_an_mgl_still_pointing_at_the_removed_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "must launch"):
            self.generator.validate_mgl(
                b"<mistergamedescription>\n"
                b"    <rbf>_Custom Cores/Cores/BrickBoy_DMG</rbf>\n"
                b'    <setname same_dir="1">BrickBoy_DMG</setname>\n'
                b"</mistergamedescription>\n"
            )

    def test_rejects_an_mgl_that_renames_the_save_directory(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "reviewed BrickBoy_DMG setname"):
            self.generator.validate_mgl(
                b"<mistergamedescription>\n"
                b"    <rbf>_Custom Cores/Cores/BrickBoy</rbf>\n"
                b'    <setname same_dir="1">BrickBoy</setname>\n'
                b"</mistergamedescription>\n"
            )

    def test_generates_the_database_from_the_release_asset(self) -> None:
        core = b"core bytes"
        mgl = (ROOT / "brickboy-dmg" / "BrickBoy_DMG.mgl").read_bytes()

        def apply_tags(database, **_kwargs):
            database["tag_dictionary"] = {"brickboy": 0}
            for descriptions in (database["files"], database["folders"]):
                for description in descriptions.values():
                    description["tags"] = [0]

        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "brickboy-dmg"
            with (
                patch(
                    "sys.argv",
                    [
                        "generate_db.py",
                        "--output", str(output),
                        "--repository", "theypsilon/MultiDatabases_MiSTer",
                        "--timestamp", "1",
                    ],
                ),
                patch.object(
                    self.generator, "github_latest_release", return_value=self.release()
                ),
                patch.object(
                    self.generator, "http_get_bytes", return_value=core
                ),
                patch.object(
                    self.generator, "git_file_revision", return_value=self.MGL_REVISION
                ),
                patch("db_helpers.apply_standard_tags", side_effect=apply_tags),
            ):
                self.assertEqual(0, self.generator.main())

            database = json.loads((output / "db.json").read_bytes())

        self.assertEqual("MultiDatabases/brickboy-dmg", database["db_id"])
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            "db/brickboy-dmg/db.json",
            database["db_url"],
        )
        self.assertEqual(
            ["Custom Cores/BrickBoy_DMG.mgl", "_Custom Cores/Cores/BrickBoy.rbf"],
            sorted(database["files"]),
        )

        installed_core = database["files"]["_Custom Cores/Cores/BrickBoy.rbf"]
        self.assertEqual(self.CORE_URL, installed_core["url"])
        self.assertEqual(hashlib.md5(core).hexdigest(), installed_core["hash"])
        self.assertEqual(len(core), installed_core["size"])

        launcher = database["files"]["Custom Cores/BrickBoy_DMG.mgl"]
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            f"{self.MGL_REVISION}/brickboy-dmg/BrickBoy_DMG.mgl",
            launcher["url"],
        )
        self.assertEqual(hashlib.md5(mgl).hexdigest(), launcher["hash"])

    def test_an_mgl_inconsistent_with_the_core_fails_the_generator(self) -> None:
        with (
            patch("sys.argv", ["generate_db.py"]),
            patch.object(
                self.generator, "github_latest_release", return_value=self.release()
            ),
            patch.object(self.generator, "http_get_bytes", return_value=b"core"),
            patch.object(
                self.generator, "git_file_revision", return_value=self.MGL_REVISION
            ),
            patch.object(self.generator, "MGL_SETNAME", "BrickBoy"),
        ):
            with self.assertRaisesRegex(RuntimeError, "reviewed BrickBoy setname"):
                self.generator.main()


class MisterFinGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("misterfin")

    def member(self, path: str):
        return self.generator.ArchiveMember(
            archive_path=path,
            path=path,
            data=b"data",
        )

    def release_members(self, *extra: str):
        return [
            self.member(path)
            for path in (
                "misterfin/MiSTerFin.sh",
                "misterfin/about.png",
                "misterfin/font/font.desc",
                "misterfin/jellyfin.conf.example",
                "misterfin/misterfin-arm",
                "misterfin/mplayer-arm",
                "misterfin/subfont/font.desc",
                "misterfin/toasty/asset1/asset1_1.png",
                *extra,
            )
        ]

    def test_moves_only_the_launcher_into_the_scripts_menu(self) -> None:
        destination_for = self.generator.destination_for
        self.assertEqual(
            "Scripts/MiSTerFin.sh", destination_for("misterfin/MiSTerFin.sh")
        )
        self.assertEqual(
            "misterfin/misterfin-arm", destination_for("misterfin/misterfin-arm")
        )
        self.assertEqual(
            "misterfin/toasty/asset1/asset1_1.png",
            destination_for("misterfin/toasty/asset1/asset1_1.png"),
        )

    def test_installs_every_published_file(self) -> None:
        members = self.release_members()
        selected = self.generator.selected_files(list(reversed(members)))

        self.assertEqual(len(members), len(selected))
        self.assertEqual(
            [
                "Scripts/MiSTerFin.sh",
                "misterfin/about.png",
                "misterfin/font/font.desc",
                "misterfin/jellyfin.conf.example",
                "misterfin/misterfin-arm",
                "misterfin/mplayer-arm",
                "misterfin/subfont/font.desc",
                "misterfin/toasty/asset1/asset1_1.png",
            ],
            [destination for destination, _ in selected],
        )

    def test_rejects_files_outside_the_app_folder(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "outside misterfin/"):
            self.generator.selected_files(self.release_members("docs/README.md"))

    def test_rejects_a_packaged_user_config(self) -> None:
        # Installing it would overwrite the user's Jellyfin URL and API key on
        # every downloader run.
        with self.assertRaisesRegex(RuntimeError, "server URL and API key"):
            self.generator.selected_files(
                self.release_members("misterfin/jellyfin.conf")
            )

    def test_rejects_a_release_missing_the_player(self) -> None:
        members = [
            member
            for member in self.release_members()
            if member.path != "misterfin/mplayer-arm"
        ]
        with self.assertRaisesRegex(RuntimeError, "misterfin/mplayer-arm"):
            self.generator.selected_files(members)

    def test_pins_the_zipped_database_url(self) -> None:
        source = (ROOT / "misterfin" / "generate_db.py").read_text(encoding="utf-8")
        self.assertIn("compressed_db_url=True", source)

    def test_asset_pattern_accepts_two_and_three_part_versions(self) -> None:
        pattern = self.generator.ASSET_PATTERN
        self.assertEqual("v0.9", pattern.fullmatch("misterfin-v0.9.zip").group(1))
        self.assertEqual(
            "v0.9.1", pattern.fullmatch("misterfin-v0.9.1.zip").group(1)
        )
        self.assertIsNone(pattern.fullmatch("misterfin-source.zip"))


class MisterVisionGeneratorTests(unittest.TestCase):
    ARM_BINARY = (
        b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(600_000)
    )

    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("mister-vision")

    def release_members(self, *extra: str, **overrides: bytes):
        contents = {
            "INSTALL.txt": b"notes",
            "SHA256SUMS": b"sums",
            "Scripts/MiSTerVision.sh": b"#!/bin/bash\n",
            "mistervision/InterlacedMenu.rbf": b"core",
            "mistervision/VERSION": b"v1.4.1\n",
            "mistervision/licenses/mplayer/LICENSE": b"license",
            "mistervision/mistervision": self.ARM_BINARY,
            "mistervision/mplayer-arm": self.ARM_BINARY,
            "mistervision/settings.example.json": b"{}",
            **{path: b"data" for path in extra},
            **overrides,
        }
        return [
            self.generator.ArchiveMember(archive_path=path, path=path, data=data)
            for path, data in contents.items()
        ]

    def test_installs_the_mister_files_at_their_archive_paths(self) -> None:
        selected = self.generator.selected_files(
            list(reversed(self.release_members())), "v1.4.1"
        )

        self.assertEqual(
            [
                "Scripts/MiSTerVision.sh",
                "mistervision/InterlacedMenu.rbf",
                "mistervision/VERSION",
                "mistervision/licenses/mplayer/LICENSE",
                "mistervision/mistervision",
                "mistervision/mplayer-arm",
                "mistervision/settings.example.json",
            ],
            [destination for destination, _ in selected],
        )
        for destination, member in selected:
            self.assertEqual(destination, member.archive_path)

    def test_rejects_unreviewed_files_outside_the_app_folder(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Scripts/Other.sh"):
            self.generator.selected_files(
                self.release_members("Scripts/Other.sh"), "v1.4.1"
            )

    def test_rejects_packaged_user_settings_and_state(self) -> None:
        for path in (
            "mistervision/settings.json",
            "mistervision/jellyfin.conf",
            "mistervision/state/session.json",
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "settings and saved state"):
                    self.generator.selected_files(
                        self.release_members(path), "v1.4.1"
                    )

    def test_rejects_a_release_missing_the_player(self) -> None:
        members = [
            member
            for member in self.release_members()
            if member.path != "mistervision/mplayer-arm"
        ]
        with self.assertRaisesRegex(RuntimeError, "mistervision/mplayer-arm"):
            self.generator.selected_files(members, "v1.4.1")

    def test_rejects_a_zip_packaging_another_version(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "named v1.4.2 but packages"):
            self.generator.selected_files(self.release_members(), "v1.4.2")

    def test_rejects_a_non_arm_client(self) -> None:
        members = self.release_members(
            **{"mistervision/mistervision": b"#!/bin/sh\n" + bytes(600_000)}
        )
        with self.assertRaisesRegex(RuntimeError, "not an ELF binary"):
            self.generator.selected_files(members, "v1.4.1")

    def test_asset_pattern_follows_only_the_progressive_zip(self) -> None:
        pattern = self.generator.ASSET_PATTERN
        self.assertEqual(
            "v1.4.1",
            pattern.fullmatch("mistervision-v1.4.1-progressive.zip").group(1),
        )
        self.assertIsNone(pattern.fullmatch("mistervision-v1.4.1-interlaced.zip"))
        self.assertIsNone(pattern.fullmatch("mistervision-v1.4.1-source.tar.gz"))
        # The pre-1.4.1 name: a return to it must fail instead of going stale.
        self.assertIsNone(pattern.fullmatch("mistervision-v1.4.0-mister.zip"))


class ScriptsAppEntryTests:
    """Shared checks for the entries that ship a Scripts launcher plus payload."""

    APP_FOLDER: str
    LAUNCHER: str
    BINARY: str
    EXTRA = ""
    # 32-bit little-endian EM_ARM header, then enough bytes to look like a build.
    ARM_BINARY = (
        b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(600_000)
    )

    def launcher_script(self) -> bytes:
        app, binary = self.APP_FOLDER.rsplit("/", 1)[-1], self.BINARY.rsplit("/", 1)[-1]
        return (
            b"#!/bin/bash\n"
            b'VERSION="9.9.9"\n'
            b'BASE="/media/fat/Scripts/.config/' + app.encode() + b'"\n'
            b'exec "$BASE/' + binary.encode() + b'" "$@"\n'
        )

    def member(self, path: str, data: bytes = b"data"):
        return self.generator.ArchiveMember(archive_path=path, path=path, data=data)

    def release_members(self, *extra):
        published = [
            self.member(self.LAUNCHER, self.launcher_script()),
            self.member(self.BINARY, self.ARM_BINARY),
        ]
        if self.EXTRA:
            published.append(self.member(self.EXTRA, b"{}"))
        return [*published, *extra]

    def test_reads_the_published_release_layout(self) -> None:
        app = self.generator.read_app(self.release_members())

        self.assertEqual(self.APP_FOLDER, app.folder)
        self.assertEqual(
            sorted(member.path for member in self.release_members()),
            [destination for destination, _ in app.files],
        )


class MisterHiFiGeneratorTests(ScriptsAppEntryTests, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("mister-hifi")

    APP_FOLDER = "Scripts/.config/MiSTerHiFi"
    LAUNCHER = "Scripts/misterhifi.sh"
    BINARY = f"{APP_FOLDER}/mister_hifi"
    EXTRA = f"{APP_FOLDER}/smb.example.json"

    def test_rejects_packaged_settings_and_credentials(self) -> None:
        # Installing them would overwrite the settings MiSTer Hi-Fi writes on
        # first launch and the user's own SMB share credentials.
        self.assertEqual(("config.json", "smb.json"), self.generator.USER_OWNED)
        for name in self.generator.USER_OWNED:
            with self.subTest(name=name):
                with self.assertRaisesRegex(RuntimeError, "belong to the user"):
                    self.generator.read_app(
                        self.release_members(
                            self.member(f"{self.APP_FOLDER}/{name}", b"{}")
                        )
                    )

    def test_keeps_the_example_share_configuration(self) -> None:
        # smb.example.json is the template the user copies; only the real
        # smb.json is off limits.
        app = self.generator.read_app(self.release_members())

        self.assertIn(self.EXTRA, [destination for destination, _ in app.files])


class CollectionLauncherGeneratorTests(ScriptsAppEntryTests, unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("collection-launcher")

    APP_FOLDER = "Scripts/.config/CollectionLauncher"
    LAUNCHER = "Scripts/CollectionLauncher.sh"
    BINARY = f"{APP_FOLDER}/collection_launcher"

    def test_rejects_packaged_collections_and_runtime_files(self) -> None:
        # Collections holds the user's own collections and tmp the launcher's
        # log; a release packing either would overwrite them on every run.
        self.assertEqual(("Collections/", "tmp/"), self.generator.USER_OWNED)
        for path in ("Collections/MyGames/collection.json", "tmp/CollectionLauncher.log"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "belong to the user"):
                    self.generator.read_app(
                        self.release_members(
                            self.member(f"{self.APP_FOLDER}/{path}", b"x")
                        )
                    )

    def test_creates_the_collections_folder_beside_the_binary(self) -> None:
        # The ZIP only carries it as an empty folder, so the database has to
        # declare it - and it follows the folder the release actually uses.
        app = self.generator.read_app(self.release_members())
        self.assertEqual(
            (f"{self.APP_FOLDER}/Collections",), self.generator.extra_folders(app)
        )

        renamed = self.generator.ScriptsApp(
            launcher=self.member(self.LAUNCHER),
            binary=self.member(self.BINARY),
            folder="Scripts/.config/Renamed",
            files=(),
        )
        self.assertEqual(
            ("Scripts/.config/Renamed/Collections",),
            self.generator.extra_folders(renamed),
        )

class DiscToolsGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("disc-tools")

    ARM_BINARY = (
        b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(600_000)
    )
    ARM_HELPER = b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(64)

    def member(self, path: str, data: bytes = b"data"):
        return self.generator.ArchiveMember(archive_path=path, path=path, data=data)

    def release_members(self, *extra):
        launcher = (
            b"#!/bin/bash\n"
            b'VERSION="1.0.0"\n'
            b'BASE="/media/fat/Scripts/.config/disctools"\n'
            b'BIN="$BASE/disctools"\n'
            b'exec "$BIN" "$@"\n'
        )
        return [
            self.member(self.generator.LAUNCHER, launcher),
            self.member(self.generator.MAIN_BINARY, self.ARM_BINARY),
            *[
                self.member(path, self.ARM_HELPER)
                for path in self.generator.HELPERS
            ],
            self.member(f"{self.generator.APP_FOLDER}/licenses/GPL-2.0.txt", b"GPL"),
            *extra,
        ]

    def test_installs_the_complete_release_zip_payload(self) -> None:
        members = self.release_members()
        selected = self.generator.selected_files(list(reversed(members)))
        self.assertEqual(
            sorted(member.path for member in members),
            [destination for destination, _ in selected],
        )

    def test_rejects_files_outside_the_packaged_mister_layout(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "installs outside"):
            self.generator.selected_files(
                self.release_members(self.member("README.md", b"source tree"))
            )

    def test_rejects_files_inside_runtime_log_or_temp_directories(self) -> None:
        for path in (
            f"{self.generator.APP_FOLDER}/logs/disctools.log",
            f"{self.generator.APP_FOLDER}/temp/work.bin",
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "runtime log/temp"):
                    self.generator.selected_files(
                        self.release_members(self.member(path, b"runtime"))
                    )

    def test_requires_every_bundled_helper(self) -> None:
        missing = self.generator.HELPERS[0]
        members = [m for m in self.release_members() if m.path != missing]
        with self.assertRaisesRegex(RuntimeError, "missing required files"):
            self.generator.selected_files(members)

    def test_rejects_non_arm_helper_binaries(self) -> None:
        helper = self.generator.HELPERS[-1]
        members = [
            self.member(m.path, b"not-arm" if m.path == helper else m.data)
            for m in self.release_members()
        ]
        with self.assertRaisesRegex(RuntimeError, "not a 32-bit little-endian ARM ELF"):
            self.generator.selected_files(members)


class PhysicalDiscGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("physical-disc")

    ROOT_FOLDER = "_Physical Disc Cores"

    def member(self, path: str, data: bytes = b"data"):
        return self.generator.ArchiveMember(
            archive_path=path,
            path=path,
            data=data,
        )

    def mgl(self, rbf: str, setname: str, same_dir: str = "1"):
        attribute = f' same_dir="{same_dir}"' if same_dir is not None else ""
        return self.member(
            f"{self.ROOT_FOLDER}/{setname}.mgl",
            (
                "<mistergamedescription>"
                f"<rbf>{rbf}</rbf>"
                f"<setname{attribute}>{setname}</setname>"
                "</mistergamedescription>"
            ).encode("utf-8"),
        )

    def bundle_members(self):
        # Most launchers point at official stable cores that ship with the
        # standard MiSTer distribution; CD-i is the exception whose forked core
        # is bundled inside the ZIP.
        return [
            self.member("MiSTer_Physical-CD"),
            self.mgl("_Console/PSX", "A0CD-PSX"),
            self.mgl("_Console/MegaCD", "A0CD-MegaCD"),
            self.mgl(f"{self.ROOT_FOLDER}/Cores/CDi", "A0CD-CDi"),
            self.member(f"{self.ROOT_FOLDER}/Cores/CDi.rbf"),
        ]

    def build_main(self, members):
        return self.generator.main_archive(
            "Main_MiSTer_Physical_Disc",
            "v0.30",
            (
                "https://github.com/Anime0t4ku/Main_MiSTer_Physical_Disc/"
                "releases/download/v0.30/MiSTer_Physical-CD.zip"
            ),
            b"zip",
            members,
        )

    def test_allows_multiple_release_zips(self) -> None:
        release = {
            "tag_name": "v1",
            "assets": [
                {"name": "first.zip"},
                {"name": "second.ZIP"},
            ],
        }
        self.assertEqual(
            tuple(release["assets"]),
            self.generator.zip_assets(release, "Anime0t4ku/example"),
        )

    def test_requires_at_least_one_release_zip(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "does not contain a ZIP"):
            self.generator.zip_assets(
                {"tag_name": "v1", "assets": [{"name": "core.rbf"}]},
                "Anime0t4ku/example",
            )

    def test_bundles_main_launchers_and_forked_core(self) -> None:
        members = self.bundle_members()
        archive = self.build_main(members)

        self.assertEqual(self.generator.ARCHIVE_ID, archive.archive_id)
        self.assertEqual(("MiSTer_Physical-CD",), archive.reboot_paths)
        destinations = [destination for destination, _ in archive.selected_files]
        # Every packaged file installs: the main, all MGLs, and the CD-i core.
        self.assertEqual(sorted(member.path for member in members), sorted(destinations))
        self.assertIn(f"{self.ROOT_FOLDER}/Cores/CDi.rbf", destinations)
        self.assertIn(f"{self.ROOT_FOLDER}/A0CD-PSX.mgl", destinations)

    def test_selects_compatible_zip_without_parsing_release_notes(self) -> None:
        release = {
            "tag_name": "v0.30",
            # Human-facing prose must not influence artifact selection.
            "body": "[A0CD-*]\nmain=MiSTer_Untrusted-Release-Note\n",
            "assets": [
                {
                    "name": "documentation.zip",
                    "browser_download_url": (
                        "https://github.com/example/project/releases/"
                        "download/v0.30/documentation.zip"
                    ),
                },
                {
                    "name": "MiSTer_Physical-CD.zip",
                    "browser_download_url": (
                        "https://github.com/example/project/releases/"
                        "download/v0.30/MiSTer_Physical-CD.zip"
                    ),
                },
            ],
        }
        with patch.object(
            self.generator,
            "github_latest_release",
            return_value=release,
        ):
            with patch.object(
                self.generator,
                "http_get_bytes",
                side_effect=(b"documentation", b"bundle"),
            ):
                with patch.object(
                    self.generator,
                    "read_archive_members",
                    side_effect=(
                        [self.member("README.md")],
                        self.bundle_members(),
                    ),
                ):
                    archive = self.generator.release_archive(
                        "Anime0t4ku/Main_MiSTer_Physical_Disc"
                    )

        self.assertTrue(archive.url.endswith("/MiSTer_Physical-CD.zip"))

    def test_rejects_an_unreviewed_main_executable_rename(self) -> None:
        members = [
            self.member("MiSTer_Different"),
            self.mgl("_Console/PSX", "A0CD-PSX"),
        ]
        with self.assertRaisesRegex(RuntimeError, "expected MiSTer_Physical-CD"):
            self.build_main(members)

    def test_rejects_mgl_that_selects_a_missing_bundled_core(self) -> None:
        members = [
            self.member("MiSTer_Physical-CD"),
            self.mgl(f"{self.ROOT_FOLDER}/Cores/CDi", "A0CD-CDi"),
        ]
        with self.assertRaisesRegex(RuntimeError, "missing from the"):
            self.build_main(members)

    def test_rejects_bundled_core_that_no_mgl_launches(self) -> None:
        members = [
            self.member("MiSTer_Physical-CD"),
            self.mgl("_Console/PSX", "A0CD-PSX"),
            self.member(f"{self.ROOT_FOLDER}/Cores/CDi.rbf"),
        ]
        with self.assertRaisesRegex(RuntimeError, "no MGL launches"):
            self.build_main(members)

    def test_rejects_mgl_without_a0cd_setname(self) -> None:
        members = [
            self.member("MiSTer_Physical-CD"),
            self.mgl("_Console/PSX", "PSX"),
        ]
        with self.assertRaisesRegex(RuntimeError, r"A0CD-\* setname"):
            self.build_main(members)

    def test_rejects_mgl_using_the_retired_cd_setname(self) -> None:
        # The old CD-* namespace also matched the stock CD-i core setname, so
        # upstream moved the launchers to A0CD-* and MiSTer.ini follows.
        members = [
            self.member("MiSTer_Physical-CD"),
            self.mgl("_Console/PSX", "CD-PSX"),
        ]
        with self.assertRaisesRegex(RuntimeError, r"A0CD-\* setname"):
            self.build_main(members)

class SolarusGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("solarus")

    def member(self, path: str):
        return self.generator.ArchiveMember(
            archive_path=path,
            path=path,
            data=b"data",
        )

    def release_members(self, *extra: str):
        return [
            self.member(path)
            for path in (
                "Scripts/Solarus.sh",
                "Scripts/Solarus_CoresMenu.sh",
                "_Other/Solarus.mgl",
                "_Other/Solarus_20260723.rbf",
                "docs/Solarus/README.md",
                "games/Solarus/launch.sh",
                "games/Solarus/libs/libsolarus.so.1",
                "games/Solarus/platform/MiSTer_hybrid",
                "games/Solarus/platform/hybrid.d/Solarus.conf",
                "games/Solarus/platform/launch_lib.sh",
                "games/Solarus/platform/mem_wc/mem_wc-6.18.38-MiSTer.ko",
                "games/Solarus/quests/PUT-QUESTS-HERE.txt",
                "games/Solarus/solarus-run",
                *extra,
            )
        ]

    def test_installs_every_published_file_in_path_order(self) -> None:
        members = self.release_members()
        selected = self.generator.selected_files(list(reversed(members)))

        self.assertEqual(
            [member.path for member in members],
            [destination for destination, _ in selected],
        )

    def test_rejects_files_outside_the_mister_folders(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "outside its MiSTer folders"):
            self.generator.selected_files(
                self.release_members("build/solarus-mister.tar.gz")
            )

    def test_drops_the_release_provenance_file(self) -> None:
        expected = self.release_members()
        selected = self.generator.selected_files(
            self.release_members("BUILD-INFO.txt")
        )

        self.assertEqual(
            [member.path for member in expected],
            [destination for destination, _ in selected],
        )

    def test_rejects_a_release_without_exactly_one_dated_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Solarus_YYYYMMDD.rbf"):
            self.generator.selected_files(
                self.release_members("_Other/Solarus_20260724.rbf")
            )

        undated = [
            member
            for member in self.release_members()
            if member.path != "_Other/Solarus_20260723.rbf"
        ]
        undated.append(self.member("_Other/Solarus.rbf"))
        with self.assertRaisesRegex(RuntimeError, "Solarus_YYYYMMDD.rbf"):
            self.generator.selected_files(undated)

    def test_rejects_a_release_missing_the_engine(self) -> None:
        members = [
            member
            for member in self.release_members()
            if member.path != "games/Solarus/solarus-run"
        ]
        with self.assertRaisesRegex(RuntimeError, "games/Solarus/solarus-run"):
            self.generator.selected_files(members)

    def test_rejects_a_release_missing_the_main_hook_or_its_entry(self) -> None:
        for path in (
            "games/Solarus/platform/MiSTer_hybrid",
            "games/Solarus/platform/hybrid.d/Solarus.conf",
        ):
            with self.subTest(path=path):
                members = [
                    member
                    for member in self.release_members()
                    if member.path != path
                ]
                with self.assertRaisesRegex(RuntimeError, "missing required"):
                    self.generator.selected_files(members)

    def test_rejects_the_linux_layout_no_database_can_install(self) -> None:
        # Upstream v1.3.0: the main= hook and its registry under linux/, which
        # the Downloader refuses as a root folder for every database.
        members = [
            member
            for member in self.release_members()
            if "/platform/MiSTer_hybrid" not in member.path
            and "/hybrid.d/" not in member.path
        ]
        members += [
            self.member("linux/MiSTer_hybrid"),
            self.member("linux/hybrid.d/Solarus.conf"),
        ]
        with self.assertRaisesRegex(RuntimeError, "outside its MiSTer folders"):
            self.generator.selected_files(members)

    def test_module_pattern_marks_only_the_platform_kernel_modules(self) -> None:
        pattern = self.generator.MODULE_PATTERN
        self.assertIsNotNone(
            pattern.fullmatch("games/Solarus/platform/mem_wc/mem_wc-5.15.1-MiSTer.ko")
        )
        self.assertIsNone(pattern.fullmatch("games/Solarus/libs/libsolarus.so.1"))

    def test_asset_pattern_only_accepts_versioned_release_zips(self) -> None:
        pattern = self.generator.ASSET_PATTERN
        self.assertEqual(
            "v1.0.1", pattern.fullmatch("solarus-mister-v1.0.1.zip").group(1)
        )
        self.assertIsNone(pattern.fullmatch("solarus-mister-v1.0.1-debug.zip"))
        self.assertIsNone(pattern.fullmatch("solarus-mister-source.zip"))


class MalditaCastillaGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("maldita-castilla")

    ARM_ELF = (
        b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(32)
    )
    ARM_BINARY = ARM_ELF + bytes(600_000) + b"GLIBC_2.29\0"

    def member(self, path: str, data: bytes = b"data"):
        return self.generator.ArchiveMember(
            archive_path=path,
            path=path,
            data=data,
        )

    def apk(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("lib/armeabi-v7a/libopenal.so", b"openal")
            archive.writestr("lib/armeabi-v7a/libyoyo.so", b"runner")
        return output.getvalue()

    def release_members(self, *extra):
        generator = self.generator
        gles = self.ARM_ELF + b"gles"
        contents = {
            "README.md": b"release instructions",
            "_Other/MalditaCastilla_20260808.rbf": bytes(1_000_000),
            "_Other/Maldita Castilla.mgl": (
                b"<mistergamedescription>\n"
                b"\t<rbf>_Other/MalditaCastilla</rbf>\n"
                b"</mistergamedescription>\n"
            ),
            "Scripts/MalditaCastilla.sh": (
                b"#!/bin/bash\n"
                b'GAMEDIR="/media/fat/games/gmloader"\n'
                b'HOOK="/media/fat/games/gmloader/platform/MiSTer_hybrid"\n'
                b'RBF_GLOB="/media/fat/_Other/MalditaCastilla_*.rbf"\n'
            ),
            "Scripts/MalditaCastilla_CoresMenu.sh": (
                b"#!/bin/bash\n"
                b'WRAPPER="${MH_HOOK:-/media/fat/games/gmloader/platform/'
                b'MiSTer_hybrid}"\n'
                b'MH_INI_FILE="${MH_INI:-/media/fat/MiSTer.ini}"\n'
            ),
            generator.ENGINE_LAUNCHER: (
                b"#!/bin/bash\n"
                b'MH_GAMEDIR="${MH_ROOT:-}/media/fat/games/gmloader"\n'
                b'MH_ENGINE_CMD=("nice" "-n" "-10" "./gmloader" "-c" '
                b'"gmloader.json")\n'
                b'. "$MH_GAMEDIR/platform/launch_lib.sh"\n'
                b"mh_main\n"
            ),
            generator.PLATFORM_LAUNCHER: (
                b"# shellcheck shell=bash\nmh_main() {\n    :\n}\n"
            ),
            generator.MEMORY_MODULE_LOADER: (
                b"# shellcheck shell=sh\n"
                b'KERNEL="$(uname -r)"\n'
                b'MODULE="mem_wc-$KERNEL.ko"\n'
            ),
            "games/gmloader/platform/mem_wc/mem_wc-5.15.1-MiSTer.ko": self.ARM_ELF,
            "games/gmloader/platform/ini_main.sh": b"# shellcheck shell=sh\n",
            generator.ENGINE: self.ARM_BINARY,
            generator.WRAPPER: self.ARM_BINARY + generator.WRAPPER_MARKER,
            generator.REGISTRY: (
                b"launcher=/media/fat/games/gmloader/launch.sh\n"
                b"log=/media/fat/logs/MalditaCastilla/launch.log\n"
                b"noengine=/media/fat/games/gmloader/NOENGINE\n"
                b"profile=gm-fabric\n"
            ),
            generator.CONFIG: json.dumps(
                {
                    "save_dir": "saves",
                    "apk_path": "mygame.apk",
                    "blitter": 2,
                    "force_platform": "os_android",
                }
            ).encode(),
            generator.APK: self.apk(),
            generator.GAME_DATA: b"original game data",
            "games/gmloader/saves/options.ini": b"[Maldita Castilla]\n",
            generator.LICENCE: (
                b"Attribution-NonCommercial-NoDerivatives 4.0 International\n"
            ),
            generator.CREDITS: b"Maldita Castilla by Locomalito\n",
            "games/gmloader/APKs/README.txt": b"user APK folder",
            "games/gmloader/lib/armeabi-v7a/libstdc++.so": self.ARM_ELF,
            "games/gmloader/libGLES_sw.so": gles,
            "games/gmloader/mesa/libEGL.so.1": self.ARM_ELF,
            "games/gmloader/mesa/libGLESv2.so.2": gles,
            "games/gmloader/mesa/libdrm.so.2": self.ARM_ELF,
            "games/gmloader/mesa/libglapi.so.0": self.ARM_ELF,
            "games/gmloader/mesa/libtinfo.so.6": self.ARM_ELF,
            "games/gmloader/mesa/swrast_dri.so": self.ARM_ELF,
        }
        return [self.member(path, data) for path, data in contents.items()] + list(
            extra
        )

    def fixture_hashes(self, members) -> dict[str, str]:
        by_path = {member.path: member for member in members}
        return {
            path: hashlib.sha256(by_path[path].data).hexdigest()
            for path in self.generator.GAME_FILE_SHA256
            if path in by_path
        }

    def select(self, members):
        with patch.object(
            self.generator,
            "GAME_FILE_SHA256",
            self.fixture_hashes(members),
        ):
            return self.generator.selected_files(members)

    def replace(self, members, path: str, data: bytes):
        return [
            self.member(path, data) if member.path == path else member
            for member in members
        ]

    def test_installs_the_runtime_and_menu_scripts(self) -> None:
        members = self.release_members()
        selected = self.select(list(reversed(members)))

        expected = sorted(
            member.path for member in members if member.path != "README.md"
        )
        self.assertEqual(expected, [path for path, _ in selected])
        self.assertEqual(27, len(selected))
        self.assertEqual(
            sorted(self.generator.MENU_SCRIPTS),
            [path for path, _ in selected if path.startswith("Scripts/")],
        )

    def test_requires_the_menu_scripts(self) -> None:
        # They are the only way the database sets MiSTer.ini's main= line.
        for path in sorted(self.generator.MENU_SCRIPTS):
            with self.subTest(path=path):
                members = [
                    member
                    for member in self.release_members()
                    if member.path != path
                ]
                with self.assertRaisesRegex(RuntimeError, "missing required"):
                    self.select(members)

    def test_rejects_a_menu_script_that_does_not_set_the_hook(self) -> None:
        members = self.replace(
            self.release_members(),
            self.generator.MENU_SCRIPT,
            b"#!/bin/bash\n"
            b'RBF_GLOB="/media/fat/_Other/MalditaCastilla_*.rbf"\n',
        )
        with self.assertRaisesRegex(RuntimeError, "MiSTer_hybrid"):
            self.select(members)

    LEGACY_MAIN_SCRIPT = (
        b"#!/bin/sh\n"
        b'HOOK="${MH_HOOK:-/media/fat/games/gmloader/platform/MiSTer_hybrid}"\n'
        b'STOCK="${MH_STOCK:-/media/fat/MiSTer}"\n'
        b'exec "$HOOK" "$@"\n'
    )

    def test_installs_the_legacy_main_stand_in(self) -> None:
        members = self.release_members(
            self.member(self.generator.LEGACY_MAIN, self.LEGACY_MAIN_SCRIPT)
        )
        self.assertIn(self.generator.LEGACY_MAIN, dict(self.select(members)))

    def test_rejects_a_legacy_main_that_does_not_exec_the_hook(self) -> None:
        for data in (
            bytes(self.ARM_BINARY),  # the v0.3.x wrapper binary
            self.LEGACY_MAIN_SCRIPT.replace(b'exec "$HOOK" "$@"\n', b""),
        ):
            with self.subTest(data=data[:16]):
                members = self.release_members(
                    self.member(self.generator.LEGACY_MAIN, data)
                )
                with self.assertRaises(RuntimeError):
                    self.select(members)

    def test_rejects_files_outside_the_mister_install_roots(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "outside its MiSTer folders"):
            self.select(
                self.release_members(self.member("build/debug-symbols.tar.gz"))
            )

    def test_rejects_new_scripts_menu_entries(self) -> None:
        for path in ("Scripts/update_all.sh", "Scripts/MalditaCastilla_Debug.sh"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(
                    RuntimeError, "outside its MiSTer folders"
                ):
                    self.select(
                        self.release_members(self.member(path, b"#!/bin/bash\n"))
                    )

    def test_rejects_user_owned_and_daemon_controlled_files(self) -> None:
        unsafe = (
            "games/gmloader/NOENGINE",
            "games/gmloader/bench.env",
            "games/gmloader/saves/slot1.sav",
            "games/gmloader/APKs/MyGame.apk",
        )
        for path in unsafe:
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "user|daemon"):
                    self.select(self.release_members(self.member(path)))

    def test_rejects_case_collisions_that_are_ambiguous_on_fat(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "Case-colliding"):
            self.select(
                self.release_members(
                    self.member("scripts/malditacastilla.sh", b"#!/bin/bash\n")
                )
            )

    def test_rejects_a_second_or_undated_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            self.select(
                self.release_members(
                    self.member(
                        "_Other/MalditaCastilla_20260809.rbf", bytes(1_000_000)
                    )
                )
            )

        renamed = [
            self.member("_Other/MalditaCastilla.rbf", member.data)
            if member.path == "_Other/MalditaCastilla_20260808.rbf"
            else member
            for member in self.release_members()
        ]
        with self.assertRaisesRegex(RuntimeError, "unexpected files under _Other"):
            self.select(renamed)

    def test_rejects_a_missing_engine(self) -> None:
        members = [
            member
            for member in self.release_members()
            if member.path != self.generator.ENGINE
        ]
        with self.assertRaisesRegex(RuntimeError, self.generator.ENGINE):
            self.select(members)

    def test_rejects_an_incompatible_arm_engine(self) -> None:
        members = self.replace(
            self.release_members(), self.generator.ENGINE, b"MZ" + bytes(600_000)
        )
        with self.assertRaisesRegex(RuntimeError, "not an ELF"):
            self.select(members)

    def test_rejects_a_wrapper_without_the_launch_hook(self) -> None:
        members = self.replace(
            self.release_members(), self.generator.WRAPPER, self.ARM_BINARY
        )
        with self.assertRaisesRegex(RuntimeError, "main= hook build"):
            self.select(members)

    def test_rejects_a_registry_entry_for_another_launcher(self) -> None:
        members = self.replace(
            self.release_members(),
            self.generator.REGISTRY,
            b"launcher=/media/fat/games/gmloader/other.sh\n",
        )
        with self.assertRaisesRegex(RuntimeError, "does not start"):
            self.select(members)

    def test_rejects_an_mgl_that_loads_anything_but_the_core(self) -> None:
        members = self.replace(
            self.release_members(),
            self.generator.CORE_MGL,
            b"<mistergamedescription><rbf>_Other/MalditaCastilla</rbf>"
            b'<file delay="1" type="f" index="0" path="../x"/>'
            b"</mistergamedescription>",
        )
        with self.assertRaisesRegex(RuntimeError, "must only load"):
            self.select(members)

    def test_rejects_the_linux_layout_no_database_can_install(self) -> None:
        # Upstream v0.4.0: the hook and its registry under linux/, which the
        # Downloader refuses as a root folder for every database.
        generator = self.generator
        moved = {
            generator.WRAPPER: "linux/MiSTer_hybrid",
            generator.REGISTRY: "linux/hybrid.d/Maldita Castilla.conf",
        }
        members = [
            self.member(moved.get(member.path, member.path), member.data)
            for member in self.release_members()
        ]
        with self.assertRaisesRegex(
            RuntimeError,
            r"outside its MiSTer folders: linux/MiSTer_hybrid, "
            r"linux/hybrid\.d/Maldita Castilla\.conf",
        ):
            self.select(members)

    def test_rejects_the_pre_platform_layout(self) -> None:
        # Upstream v0.3.x: engine launcher and modules in games/Maldita Castilla/.
        members = self.release_members(
            self.member("games/Maldita Castilla/launch.sh", b"#!/bin/bash\n")
        )
        with self.assertRaisesRegex(RuntimeError, "outside its MiSTer folders"):
            self.select(members)

    def test_rejects_changed_game_bytes_until_they_are_reviewed(self) -> None:
        members = self.release_members()
        expected = self.fixture_hashes(members)
        changed = self.replace(members, self.generator.GAME_DATA, b"changed")

        with patch.object(self.generator, "GAME_FILE_SHA256", expected):
            with self.assertRaisesRegex(RuntimeError, "reviewed, unmodified"):
                self.generator.selected_files(changed)

    def test_release_bundle_version_must_match_the_release_tag(self) -> None:
        release = {
            "tag_name": "v1.2.3",
            "assets": [
                {
                    "name": "MalditaCastilla-MiSTer-v1.2.3.zip",
                    "browser_download_url": (
                        "https://github.com/gmcnaught/maldita.castilla-mister/"
                        "releases/"
                        "download/v1.2.3/MalditaCastilla-MiSTer-v1.2.3.zip"
                    ),
                }
            ],
        }
        asset, version = self.generator.release_asset(release)
        self.assertEqual("v1.2.3", version)
        self.assertEqual(release["assets"][0], asset)

        release["tag_name"] = "v1.2.4"
        with self.assertRaisesRegex(RuntimeError, "version differ"):
            self.generator.release_asset(release)

        release["tag_name"] = "v1.2.3"
        release["assets"].append(dict(release["assets"][0]))
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            self.generator.release_asset(release)

    def test_download_validation_checks_digest_and_expansion_limits(self) -> None:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("file.bin", b"four")
        data = output.getvalue()
        asset = {
            "size": len(data),
            "digest": f"sha256:{hashlib.sha256(data).hexdigest()}",
        }

        with patch.object(self.generator, "MIN_ARCHIVE_SIZE", 0):
            self.generator.validate_archive_download(asset, data)
            with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                self.generator.validate_archive_download(
                    {**asset, "digest": f"sha256:{'0' * 64}"}, data
                )
            with patch.object(self.generator, "MAX_MEMBER_SIZE", 3):
                with self.assertRaisesRegex(RuntimeError, "Oversized file"):
                    self.generator.validate_archive_download(asset, data)

    def test_keeps_the_database_url_uncompressed(self) -> None:
        source = (ROOT / "maldita-castilla" / "generate_db.py").read_text(
            encoding="utf-8"
        )
        self.assertNotIn("compressed_db_url=True", source)


class MisterDiscGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("mister-disc")

    def test_mgl_destinations_land_in_disc_cores(self) -> None:
        self.assertEqual(
            "_Disc_Cores/PlayStation.mgl",
            self.generator.mgl_destination("PlayStation.mgl"),
        )
        destinations = [
            self.generator.mgl_destination(name)
            for name in self.generator.MGL_FILES
        ]
        self.assertEqual(7, len(destinations))
        self.assertEqual(len(destinations), len(set(destinations)))
        for destination in destinations:
            self.assertTrue(destination.startswith("_Disc_Cores/"))
            self.assertTrue(destination.endswith(".mgl"))

    def test_asset_patterns_do_not_cross_match(self) -> None:
        self.assertIsNotNone(self.generator.PLAIN_ASSET.fullmatch("MiSTer-disc"))
        self.assertIsNone(self.generator.PLAIN_ASSET.fullmatch("MiSTer-disc-RA"))
        self.assertIsNotNone(self.generator.RA_ASSET.fullmatch("MiSTer-disc-RA"))
        self.assertIsNone(self.generator.RA_ASSET.fullmatch("MiSTer-disc"))

    def test_shipped_mgls_pass_validation(self) -> None:
        mgl_dir = ROOT / "mister-disc" / "mgl"
        for name in self.generator.MGL_FILES:
            data = (mgl_dir / name).read_bytes()
            self.generator.validate_mgl(name, data)

    def test_mgl_validation_rejects_missing_same_dir(self) -> None:
        bad = (
            b"<mistergamedescription>\n"
            b"    <rbf>_Console/PSX</rbf>\n"
            b"    <setname>CD-PSX</setname>\n"
            b"</mistergamedescription>\n"
        )
        with self.assertRaises(RuntimeError):
            self.generator.validate_mgl("PlayStation.mgl", bad)

    def test_binary_validation_requires_elf(self) -> None:
        with self.assertRaises(RuntimeError):
            self.generator.validate_main_binary("MiSTer-disc", b"MZ" + b"\0" * 600000)
        self.generator.validate_main_binary(
            "MiSTer-disc", b"\x7fELF" + b"\0" * 600000
        )

    def test_translate_payload_ships_and_validates(self) -> None:
        payload_dir = ROOT / "mister-disc" / "payload"
        self.assertEqual(4, len(self.generator.TRANSLATE_FILES))
        for rel in self.generator.TRANSLATE_FILES:
            data = (payload_dir / rel).read_bytes()
            self.generator.validate_script(rel, data)

    def test_translate_payload_excludes_user_owned_files(self) -> None:
        joined = " ".join(self.generator.TRANSLATE_FILES)
        self.assertNotIn("translate.ini", joined)
        self.assertNotIn("hotkey.cfg", joined)


class MegaVgmDriveReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("megavgmdrive")

    STABLE_DATE = "2026-07-29T15:20:37Z"
    NEWER_DATE = "2026-08-23T13:32:59Z"
    OLDER_DATE = "2026-07-23T04:06:42Z"

    def release(self, tag: str, *assets: str, date: str, **flags):
        return {
            "tag_name": tag,
            "published_at": date,
            "draft": flags.get("draft", False),
            "prerelease": flags.get("prerelease", False),
            "assets": [
                {
                    "name": name,
                    "browser_download_url": (
                        "https://github.com/dai-VGM/MegaVGMDrive/releases/"
                        f"download/{tag}/{name}"
                    ),
                }
                for name in assets
            ],
        }

    def stable_release(self, *assets: str):
        """The newest stable release, shipping its core unless told otherwise."""
        if not assets:
            assets = ("MegaVGMDrive_MiSTer_v1.0.1.rbf", "SHA256SUMS.txt")
        return self.release("v1.0.1", *assets, date=self.STABLE_DATE)

    def select(self, *releases):
        """Selection with the reviewed pin lifted, exercising the rule below."""
        with patch.object(self.generator, "PINNED_RELEASE", None):
            return self.generator.select_core_release(list(releases))

    def select_pinned(self, *releases):
        """Selection as the generator runs today, pinned to a reviewed tag."""
        return self.generator.select_core_release(list(releases))

    def pinned_release(self, *assets: str, **flags):
        if not assets:
            assets = ("MegaVGMDrive_MiSTer_v1.0.2.rbf", "SHA256SUMS.txt")
        return self.release(
            self.generator.PINNED_RELEASE, *assets, date=self.NEWER_DATE, **flags
        )

    def test_follows_the_highest_stable_release(self) -> None:
        release, asset = self.select(
            self.stable_release(),
            self.release(
                "v1.0", "MegaVGMDrive_MiSTer_v1.0.rbf", date="2026-07-29T08:50:42Z"
            ),
        )
        self.assertEqual("v1.0.1", release["tag_name"])
        self.assertEqual("MegaVGMDrive_MiSTer_v1.0.1.rbf", asset["name"])

    def test_ignores_a_newer_snapshot_that_ships_no_core(self) -> None:
        release, _ = self.select(
            self.release("YM2610-2160-beta", date=self.NEWER_DATE),
            self.release(
                "YM2610-player-beta", "MegaVGMPlayer_beta.zip", date=self.NEWER_DATE
            ),
            self.stable_release(),
        )
        self.assertEqual("v1.0.1", release["tag_name"])

    def test_rejects_a_newer_snapshot_that_ships_a_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "YM2610-2160-beta"):
            self.select(
                self.release(
                    "YM2610-2160-beta",
                    "VGM_MD_MiSTer_YM2610.rbf",
                    date=self.NEWER_DATE,
                ),
                self.stable_release(),
            )

    def test_ignores_a_reviewed_snapshot_that_ships_a_core(self) -> None:
        with patch.object(
            self.generator, "REVIEWED_SNAPSHOTS", ("YM2610-2160-beta",)
        ):
            release, _ = self.select(
                self.release(
                    "YM2610-2160-beta",
                    "VGM_MD_MiSTer_YM2610.rbf",
                    date=self.NEWER_DATE,
                ),
                self.stable_release(),
            )
        self.assertEqual("v1.0.1", release["tag_name"])

    def test_ignores_snapshots_superseded_by_the_stable_release(self) -> None:
        release, _ = self.select(
            self.stable_release(),
            self.release(
                "audio-gold-ym2203-segapcm",
                "MegaVGMdrive_MiSTer_20260723.rbf",
                date=self.OLDER_DATE,
            ),
        )
        self.assertEqual("v1.0.1", release["tag_name"])

    def test_ignores_prereleases_and_drafts(self) -> None:
        release, _ = self.select(
            self.release(
                "v2.0",
                "MegaVGMDrive_MiSTer_v2.0.rbf",
                date=self.NEWER_DATE,
                prerelease=True,
            ),
            self.release(
                "crt-15khz-test",
                "VGM_MD_MiSTer_CRT.rbf",
                date=self.NEWER_DATE,
                prerelease=True,
            ),
            self.release(
                "v1.1", "MegaVGMDrive_MiSTer_v1.1.rbf", date=self.NEWER_DATE, draft=True
            ),
            self.stable_release(),
        )
        self.assertEqual("v1.0.1", release["tag_name"])

    def test_rejects_the_newest_stable_release_without_a_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "found: none"):
            self.select(
                self.stable_release("MegaVGMPlayer_v1.0.1.zip", "SHA256SUMS.txt")
            )

    def test_rejects_a_stable_release_whose_core_was_renamed(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "MegaVGMDrive_v1.0.1.rbf"):
            self.select(self.stable_release("MegaVGMDrive_v1.0.1.rbf"))

    def test_rejects_a_stable_release_shipping_several_cores(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            self.select(
                self.stable_release(
                    "MegaVGMDrive_MiSTer_v1.0.1.rbf",
                    "MegaVGMDrive_MiSTer_CRT_v1.0.1.rbf",
                )
            )

    def test_rejects_a_release_list_without_a_stable_release(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "No stable"):
            self.select(
                self.release("YM2610-2160-beta", date=self.NEWER_DATE),
                self.release(
                    "audio-gold", "MegaVGMdrive_MiSTer.rbf", date=self.OLDER_DATE
                ),
            )

    PINNED_DATE = "2026-09-08T14:20:20Z"

    def test_serves_the_reviewed_pinned_core_instead_of_the_v2_0_package(self) -> None:
        release, asset = self.select_pinned(
            self.release(
                "v2.0",
                "MegaVGMPlayer_v2.0.zip",
                "MegaVGMPlayer_v2.0.zip.sha256",
                date=self.PINNED_DATE,
            ),
            self.pinned_release(),
            self.stable_release(),
        )
        self.assertEqual("v1.0.2", release["tag_name"])
        self.assertEqual("MegaVGMDrive_MiSTer_v1.0.2.rbf", asset["name"])

    def test_the_pin_holds_over_a_newer_stable_release_shipping_a_core(self) -> None:
        release, asset = self.select_pinned(
            self.release(
                "v2.1", "MegaVGMDrive_MiSTer_v2.1.rbf", date=self.PINNED_DATE
            ),
            self.pinned_release(),
        )
        self.assertEqual(self.generator.PINNED_RELEASE, release["tag_name"])
        self.assertEqual("MegaVGMDrive_MiSTer_v1.0.2.rbf", asset["name"])

    def test_the_pin_holds_over_a_newer_snapshot_shipping_a_core(self) -> None:
        release, _ = self.select_pinned(
            self.release(
                "YM2610-2160-beta", "VGM_MD_MiSTer_YM2610.rbf", date=self.PINNED_DATE
            ),
            self.pinned_release(),
        )
        self.assertEqual(self.generator.PINNED_RELEASE, release["tag_name"])

    def test_rejects_a_pinned_release_upstream_stopped_publishing(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "no longer publishes v1.0.2"):
            self.select_pinned(self.stable_release())

    def test_rejects_a_pinned_release_turned_into_a_prerelease(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "no longer publishes v1.0.2"):
            self.select_pinned(self.pinned_release(prerelease=True))

    def test_rejects_a_pinned_release_that_stopped_shipping_its_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "found: none"):
            self.select_pinned(self.pinned_release("MegaVGMPlayer_v1.0.2.zip"))

    def test_rejects_a_pinned_release_whose_core_was_renamed(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "MegaVGMDrive_v1.0.2.rbf"):
            self.select_pinned(self.pinned_release("MegaVGMDrive_v1.0.2.rbf"))


class Sm64H2xGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("sm64-h2x")

    TAG = "v1.0-rc1"
    DATE = "2026-09-01T22:16:53Z"
    ASSET_NAME = "SM64-H2X-Hi-res-Hack-dataDave-v1.0-RC1.zip"
    RELEASE_FOLDER = "SM64 - H2X Hi-res (Hack) dataDave v1.0 RC1"

    @staticmethod
    def bps_number(value: int) -> bytes:
        encoded = bytearray()
        while True:
            byte = value & 0x7F
            value >>= 7
            if value == 0:
                encoded.append(byte | 0x80)
                return bytes(encoded)
            encoded.append(byte)
            value -= 1

    def bps_patch(self, source_crc: int | None = None) -> bytes:
        size = self.generator.EXPECTED_SOURCE_SIZE
        data = bytearray(b"BPS1")
        data += self.bps_number(size)
        data += self.bps_number(size)
        data += self.bps_number(0)
        data += self.bps_number(((size - 1) << 2) | 0)
        crc = self.generator.CLEAN_ROM_CRC32 if source_crc is None else source_crc
        data += crc.to_bytes(4, "little")
        data += crc.to_bytes(4, "little")
        data += zlib.crc32(data).to_bytes(4, "little")
        return bytes(data)

    def asset(self, name: str | None = None, tag: str | None = None):
        name = self.ASSET_NAME if name is None else name
        tag = self.TAG if tag is None else tag
        return {
            "name": name,
            "browser_download_url": (
                f"https://github.com/DavidFallows/sm64/releases/download/{tag}/{name}"
            ),
        }

    def release(self, *, tag=None, date=None, asset=None, **flags):
        return {
            "tag_name": self.TAG if tag is None else tag,
            "published_at": self.DATE if date is None else date,
            "draft": flags.get("draft", False),
            "prerelease": flags.get("prerelease", True),
            "assets": [self.asset() if asset is None else asset],
        }

    def members(self, *extra: str):
        files = {
            "CHANGELOG.txt": b"changes",
            "README.txt": b"instructions",
            f"{self.RELEASE_FOLDER}.bps": self.bps_patch(),
        }
        files.update({path: b"unexpected" for path in extra})
        return [
            self.generator.ArchiveMember(
                archive_path=f"{self.RELEASE_FOLDER}/{name}",
                path=f"{self.RELEASE_FOLDER}/{name}",
                data=data,
            )
            for name, data in files.items()
        ]

    def test_follows_the_newest_release_candidate(self) -> None:
        older = self.release(
            tag="v0.9",
            date="2026-08-31T12:00:00Z",
            asset=self.asset(
                "SM64-H2X-Hi-res-Hack-dataDave-v0.9.zip", "v0.9"
            ),
            prerelease=False,
        )
        selected, asset = self.generator.select_release_asset(
            [older, self.release()]
        )
        self.assertEqual(self.TAG, selected["tag_name"])
        self.assertEqual(self.ASSET_NAME, asset["name"])

    def test_skips_drafts(self) -> None:
        draft = self.release(
            tag="v2.0",
            date="2026-09-02T12:00:00Z",
            asset=self.asset(
                "SM64-H2X-Hi-res-Hack-dataDave-v2.0.zip", "v2.0"
            ),
            draft=True,
        )
        selected, _ = self.generator.select_release_asset(
            [draft, self.release()]
        )
        self.assertEqual(self.TAG, selected["tag_name"])

    def test_rejects_an_incompatible_newest_release(self) -> None:
        newer = self.release(
            tag="v1.1",
            date="2026-09-02T12:00:00Z",
            asset=self.asset("source-code.zip", "v1.1"),
            prerelease=False,
        )
        with self.assertRaisesRegex(RuntimeError, "source-code.zip"):
            self.generator.select_release_asset([newer, self.release()])

    def test_release_tag_must_match_the_asset_version(self) -> None:
        release = self.release(tag="v1.0-rc2")
        with self.assertRaisesRegex(RuntimeError, "version differ"):
            self.generator.release_asset(release)

    def test_maps_the_complete_release_to_stable_n64_paths(self) -> None:
        selected = self.generator.selected_files(self.members(), self.TAG)
        self.assertEqual(
            [
                "games/N64/SM64 H2X/README.txt",
                "games/N64/SM64 H2X/SM64 H2X.bps",
            ],
            [destination for destination, _ in selected],
        )

    def test_rejects_an_unexpected_release_file(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "exactly three"):
            self.generator.selected_files(self.members("SOURCE.txt"), self.TAG)

    def test_rejects_a_patch_for_another_source_rom(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "clean USA"):
            self.generator.validate_bps_patch(self.bps_patch(source_crc=0))


class MisterDvdGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("mister-dvd")

    def member(self, path: str):
        return self.generator.ArchiveMember(
            archive_path=path,
            path=path,
            data=b"data",
        )

    def release_members(self, *extra: str):
        return [
            self.member("DVD_INSTALL.txt"),
            self.member("MiSTer_DVDcss"),
            self.member("_Other/DVD_20260830.rbf"),
            self.member("Scripts/dvd_report.py"),
            self.member("Scripts/install_dvdcss.sh"),
            *(self.member(path) for path in extra),
        ]

    def installer(self) -> bytes:
        return b"#!/bin/bash\n"

    def release_zip(self, installer):
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("DVD_INSTALL.txt", b"instructions")
            archive.writestr("MiSTer_DVDcss", b"main")
            archive.writestr("_Other/DVD_20260830.rbf", b"core")
            archive.writestr("Scripts/dvd_report.py", b"report")
            archive.writestr("Scripts/install_dvdcss.sh", installer)
        return output.getvalue()

    def test_installs_the_complete_release_layout(self) -> None:
        selected = self.generator.selected_files(self.release_members())
        self.assertEqual(
            [
                "MiSTer_DVDcss",
                "Scripts/dvd_report.py",
                "_Other/DVD_20260830.rbf",
            ],
            [destination for destination, _ in selected],
        )

    def test_uses_the_installer_bundled_in_the_release_zip(self) -> None:
        installer = self.installer()
        archive_data = self.release_zip(installer)
        release = {
            "tag_name": "v0.4.0",
            "assets": [
                {
                    "name": "MiSTer_DVD_v0.4.0.zip",
                    "browser_download_url": "https://example.com/MiSTer_DVD_v0.4.0.zip",
                }
            ],
        }
        captured = (
            self.generator.CapturedFile(
                install_path="dvdcss/libdvdcss.so.2", data=b"library"
            ),
        )

        with (
            patch.object(self.generator, "github_latest_release", return_value=release),
            patch.object(
                self.generator, "http_get_bytes", return_value=archive_data
            ) as download,
            patch.object(
                self.generator, "run_installer", return_value=(captured, ())
            ) as run_installer,
        ):
            payload = self.generator.prepare_payload()

        download.assert_called_once_with(
            "https://example.com/MiSTer_DVD_v0.4.0.zip"
        )
        run_installer.assert_called_once_with(installer)
        self.assertEqual(
            "https://example.com/MiSTer_DVD_v0.4.0.zip#Scripts/install_dvdcss.sh",
            payload.installer_url,
        )

    def test_withholds_the_region_setting_script(self) -> None:
        selected = self.generator.selected_files(
            self.release_members("Scripts/set_dvd_region.sh")
        )

        self.assertEqual(
            [
                "MiSTer_DVDcss",
                "Scripts/dvd_report.py",
                "_Other/DVD_20260830.rbf",
            ],
            [destination for destination, _ in selected],
        )

    def test_withholding_the_region_script_still_stops_another_new_script(
        self,
    ) -> None:
        with self.assertRaisesRegex(
            RuntimeError, r"unexpected files: Scripts/set_dvd_zone\.sh$"
        ):
            self.generator.selected_files(
                self.release_members(
                    "Scripts/set_dvd_region.sh", "Scripts/set_dvd_zone.sh"
                )
            )

    def test_install_note_is_optional(self) -> None:
        members = [
            member
            for member in self.release_members()
            if member.path != "DVD_INSTALL.txt"
        ]

        selected = self.generator.selected_files(members)

        self.assertEqual(
            [
                "MiSTer_DVDcss",
                "Scripts/dvd_report.py",
                "_Other/DVD_20260830.rbf",
            ],
            [destination for destination, _ in selected],
        )

    def test_capture_excludes_only_the_seeded_installer(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            media_fat = Path(temporary_directory)
            installer = media_fat / self.generator.INSTALLER_PATH
            installer.parent.mkdir(parents=True)
            installer.write_bytes(self.installer())
            (media_fat / "dvdcss").mkdir()
            (media_fat / "dvdcss/libdvdcss.so.2").write_bytes(b"library")

            captured = self.generator.capture_installed_files(media_fat)

        self.assertEqual(
            ["dvdcss/libdvdcss.so.2"],
            [item.install_path for item in captured],
        )

    def test_capture_retains_other_files_in_scripts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            media_fat = Path(temporary_directory)
            installer = media_fat / self.generator.INSTALLER_PATH
            installer.parent.mkdir(parents=True)
            installer.write_bytes(self.installer())
            (installer.parent / "dvd_helper.sh").write_bytes(b"helper")
            (media_fat / "config").mkdir()
            (media_fat / "config/dvd.ini").write_bytes(b"config")

            captured = self.generator.capture_installed_files(media_fat)

        self.assertEqual(
            ["Scripts/dvd_helper.sh", "config/dvd.ini"],
            [item.install_path for item in captured],
        )

    def test_capture_rejects_a_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            media_fat = Path(temporary_directory)
            installer = media_fat / self.generator.INSTALLER_PATH
            installer.parent.mkdir(parents=True)
            installer.write_bytes(self.installer())
            (media_fat / "dvdcss").symlink_to("/tmp")

            with self.assertRaisesRegex(RuntimeError, "unsupported directory"):
                self.generator.capture_installed_files(media_fat)

    IMAGE_ID = f"sha256:{'e' * 64}"

    def test_every_registry_is_asked_for_the_pinned_digest(self) -> None:
        digest, references = self.generator.sandbox_image_references()

        self.assertTrue(self.generator.SANDBOX_IMAGE.endswith(f"@{digest}"))
        self.assertEqual(f"docker.io/library/python@{digest}", references[0])
        self.assertEqual(
            [
                f"{repository}@{digest}"
                for repository in self.generator.SANDBOX_IMAGE_REPOSITORIES
            ],
            list(references),
        )

    def test_rejects_a_sandbox_image_that_is_not_pinned_to_a_digest(self) -> None:
        with patch.object(
            self.generator, "SANDBOX_IMAGE", "python:3.12-slim-bookworm"
        ):
            with self.assertRaisesRegex(RuntimeError, "not pinned to a digest"):
                self.generator.sandbox_image_references()

    def test_pull_falls_back_to_a_mirror_of_the_same_digest_without_waiting(
        self,
    ) -> None:
        digest, references = self.generator.sandbox_image_references()
        asked = []

        def simulate_pull(reference, pinned):
            asked.append(reference)
            self.assertEqual(digest, pinned)
            if reference == references[0]:
                raise subprocess.CalledProcessError(1, "docker pull")
            return self.IMAGE_ID

        with (
            patch.object(self.generator, "pulled_image_id", side_effect=simulate_pull),
            patch.object(self.generator.time, "sleep") as sleep,
        ):
            image_id = self.generator.sandbox_image_id()

        self.assertEqual(self.IMAGE_ID, image_id)
        self.assertEqual(list(references[:2]), asked)
        sleep.assert_not_called()

    def test_pull_retries_every_registry_before_failing_the_sandbox(self) -> None:
        _, references = self.generator.sandbox_image_references()
        refusal = subprocess.CalledProcessError(1, "docker pull")

        with (
            patch.object(
                self.generator, "pulled_image_id", side_effect=refusal
            ) as pull,
            patch.object(self.generator.time, "sleep") as sleep,
        ):
            with self.assertRaisesRegex(RuntimeError, "from any of"):
                self.generator.sandbox_image_id()

        attempts = len(db_helpers.DOWNLOAD_RETRY_DELAYS_SECONDS) + 1
        self.assertEqual(attempts * len(references), pull.call_count)
        self.assertEqual(
            [call(delay) for delay in db_helpers.DOWNLOAD_RETRY_DELAYS_SECONDS],
            sleep.call_args_list,
        )

    def simulate_docker_pull(self, image):
        def simulate(command, **kwargs):
            if command[:2] == ["docker", "pull"]:
                return subprocess.CompletedProcess(command, 0)
            self.assertEqual(["docker", "image", "inspect"], command[:3])
            return subprocess.CompletedProcess(
                command, 0, stdout=json.dumps([image])
            )

        return simulate

    def test_pull_returns_the_local_id_of_the_pinned_image(self) -> None:
        digest, references = self.generator.sandbox_image_references()
        mirror = references[1]
        simulate = self.simulate_docker_pull(
            {"Id": self.IMAGE_ID, "RepoDigests": [mirror]}
        )

        with patch.object(
            self.generator.subprocess, "run", side_effect=simulate
        ) as run:
            image_id = self.generator.pulled_image_id(mirror, digest)

        self.assertEqual(self.IMAGE_ID, image_id)
        self.assertEqual(
            ["docker", "pull", "--platform", "linux/amd64", mirror],
            run.call_args_list[0].args[0],
        )

    def test_pull_rejects_an_image_that_does_not_carry_the_pinned_digest(self) -> None:
        digest, references = self.generator.sandbox_image_references()
        simulate = self.simulate_docker_pull(
            {
                "Id": self.IMAGE_ID,
                "RepoDigests": [f"mirror.gcr.io/library/python@sha256:{'c' * 64}"],
            }
        )

        with patch.object(self.generator.subprocess, "run", side_effect=simulate):
            with self.assertRaisesRegex(RuntimeError, "does not carry"):
                self.generator.pulled_image_id(references[1], digest)

    def test_published_payload_does_not_depend_on_the_registry(self) -> None:
        digest, _ = self.generator.sandbox_image_references()
        source = json.loads(
            self.generator.source_metadata(
                "https://example.com/install_dvdcss.sh", self.installer(), ()
            )
        )

        # The provenance metadata feeds runtime_digest, so it names the pinned
        # image and never the registry that happened to serve it.
        self.assertEqual(self.generator.SANDBOX_IMAGE, source["sandbox_image"])
        self.assertIn(digest, source["sandbox_image"])

    def test_runs_installer_in_a_locked_down_docker_sandbox(self) -> None:
        command_seen = []

        def simulate_docker(command, **kwargs):
            command_seen.extend(command)
            mounts = [
                command[index + 1]
                for index, argument in enumerate(command)
                if argument == "--mount"
            ]
            media_mount = next(
                mount for mount in mounts if mount.endswith(",dst=/media/fat")
            )
            audit_mount = next(
                mount for mount in mounts if mount.endswith(",dst=/sandbox/audit")
            )
            media_fat = Path(
                media_mount.removeprefix("type=bind,src=").split(",dst=", 1)[0]
            )
            audit = Path(
                audit_mount.removeprefix("type=bind,src=").split(",dst=", 1)[0]
            )
            (media_fat / "dvdcss").mkdir()
            (media_fat / "dvdcss/libdvdcss.so.2").write_bytes(b"library")
            scripts = media_fat / "Scripts"
            (scripts / "generated.sh").write_bytes(b"script")
            (audit / "fetches.jsonl").write_text(
                json.dumps(
                    {
                        "requested_url": "http://example.com/library.deb",
                        "resolved_url": "https://example.com/library.deb",
                        "sha256": "a" * 64,
                        "size": 123,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

        with (
            patch.object(
                self.generator.subprocess, "run", side_effect=simulate_docker
            ),
            patch.object(
                self.generator, "sandbox_image_id", return_value=self.IMAGE_ID
            ),
        ):
            captured, downloads = self.generator.run_installer(self.installer())

        self.assertEqual(
            ["Scripts/generated.sh", "dvdcss/libdvdcss.so.2"],
            [item.install_path for item in captured],
        )
        self.assertEqual("http://example.com/library.deb", downloads[0]["requested_url"])
        self.assertIn("--read-only", command_seen)
        self.assertIn("--cap-drop=ALL", command_seen)
        self.assertIn("linux/amd64", command_seen)
        # The container runs the image whose digest was verified on the way in,
        # so no registry reference is resolved a second time here.
        self.assertIn(self.IMAGE_ID, command_seen)
        self.assertNotIn(self.generator.SANDBOX_IMAGE, command_seen)
        self.assertNotIn("GITHUB_TOKEN", " ".join(command_seen))

    def test_prepared_payload_round_trip_keeps_only_installable_release_files(
        self,
    ) -> None:
        installer = self.installer()
        archive_data = self.release_zip(installer)
        captured = (
            self.generator.CapturedFile(
                install_path="Scripts/generated.sh", data=b"script"
            ),
            self.generator.CapturedFile(
                install_path="dvdcss/libdvdcss.so.2", data=b"library"
            ),
        )
        installer_url = (
            "https://github.com/owenb321/MiSTer_DVD/releases/"
            "download/v0.2.0/install_dvdcss.sh"
        )
        source_data = self.generator.source_metadata(
            installer_url,
            installer,
            (
                {
                    "requested_url": "http://example.com/library.deb",
                    "resolved_url": "https://example.com/library.deb",
                    "sha256": "a" * 64,
                    "size": 123,
                },
            ),
        )
        asset_root = (
            f"mister-dvd/runtime/"
            f"{self.generator.runtime_digest(captured, source_data)}"
        )
        payload = self.generator.PreparedPayload(
            archive_url=(
                "https://github.com/owenb321/MiSTer_DVD/releases/"
                "download/v0.2.0/MiSTer_DVD_v0.2.0.zip"
            ),
            archive_data=archive_data,
            selected_files=(),
            installer_url=installer_url,
            installer_data=installer,
            asset_root=asset_root,
            files=tuple(
                self.generator.PreparedFile(
                    install_path=item.install_path,
                    asset_path=f"{asset_root}/{item.install_path}",
                    data=item.data,
                )
                for item in captured
            ),
            source_data=source_data,
            version="v0.2.0",
        )

        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "prepared"
            self.generator.write_prepared_payload(payload, output)
            restored = self.generator.read_prepared_payload(output)

        self.assertEqual(
            ["Scripts/generated.sh", "dvdcss/libdvdcss.so.2"],
            [item.install_path for item in restored.files],
        )
        self.assertEqual(
            [
                "MiSTer_DVDcss",
                "Scripts/dvd_report.py",
                "_Other/DVD_20260830.rbf",
            ],
            [destination for destination, _ in restored.selected_files],
        )

    def test_rejects_an_unexpected_release_file(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "unexpected files"):
            self.generator.selected_files(self.release_members("README.md"))

    def test_requires_a_single_dated_core(self) -> None:
        members = [
            member
            for member in self.release_members()
            if not member.path.endswith(".rbf")
        ]
        with self.assertRaisesRegex(RuntimeError, "exactly one"):
            self.generator.selected_files(members)

    def test_requires_the_custom_main_and_installer(self) -> None:
        for required in (
            "MiSTer_DVDcss",
            "Scripts/dvd_report.py",
            "Scripts/install_dvdcss.sh",
        ):
            with self.subTest(required=required):
                members = [
                    member
                    for member in self.release_members()
                    if member.path != required
                ]
                with self.assertRaisesRegex(RuntimeError, required):
                    self.generator.selected_files(members)

    def test_accepts_semantic_version_release_assets(self) -> None:
        self.assertIsNotNone(
            self.generator.ASSET_PATTERN.fullmatch("MiSTer_DVD_v0.2.0.zip")
        )
        self.assertIsNone(
            self.generator.ASSET_PATTERN.fullmatch("MiSTer_DVD_source.zip")
        )


class NBloodGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("nblood")

    REVISION = "a" * 40
    OTHER_REVISION = "b" * 40
    ARM_BINARY = (
        b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(600_000)
    )
    PAYLOADS = {
        "Mister_NBlood": ARM_BINARY + b"wrapper",
        "_Other/NBlood.rbf": bytes(1_000_000),
        "games/NBlood/NBlood": ARM_BINARY + b"engine",
        "games/NBlood/README_DATA.md": b"# Game data\n\nSupply your own copy.\n",
    }

    def upstream_database(self):
        return {
            "v": 1,
            "db_id": self.generator.UPSTREAM_DATABASE_ID,
            "db_url": self.generator.UPSTREAM_DATABASE_URL,
            "timestamp": 1_788_510_185,
            "base_files_url": (
                "https://raw.githubusercontent.com/meathax/blood/"
                f"{self.REVISION}/"
            ),
            "files": {
                path: {
                    "hash": hashlib.md5(data).hexdigest(),
                    "size": len(data),
                }
                for path, data in self.PAYLOADS.items()
            },
            "folders": {},
            "tag_dictionary": {},
        }

    def upstream_archive(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("db.json", json.dumps(self.upstream_database()))
        return output.getvalue()

    def test_reads_the_single_upstream_database_document(self) -> None:
        self.assertEqual(
            self.upstream_database(),
            self.generator.read_upstream_database(self.upstream_archive()),
        )

    def test_mirrors_only_the_reviewed_files_at_their_upstream_paths(self) -> None:
        selected = self.generator.select_published_files(self.upstream_database())

        self.assertEqual(
            ["Mister_NBlood", "_Other/NBlood.rbf", "games/NBlood/NBlood"],
            [item.path for item in selected],
        )
        for item in selected:
            self.assertEqual(self.REVISION, item.revision)
            self.assertEqual(
                "https://raw.githubusercontent.com/meathax/blood/"
                f"{self.REVISION}/{item.path}",
                item.url,
            )

    def test_rejects_unreviewed_upstream_files(self) -> None:
        database = self.upstream_database()
        database["files"]["_Computer/NBlood.rbf"] = dict(
            database["files"]["_Other/NBlood.rbf"]
        )
        database["files"]["games/NBlood/nblood_install"] = {
            "hash": "0" * 32,
            "size": 1_000_000,
        }
        database["files"]["docs/unrelated.txt"] = {"hash": "0" * 32, "size": 12}

        with self.assertRaisesRegex(
            RuntimeError,
            "unreviewed files: _Computer/NBlood.rbf, docs/unrelated.txt, "
            "games/NBlood/nblood_install",
        ):
            self.generator.select_published_files(database)

    def test_rejects_a_missing_required_file(self) -> None:
        for path in ("games/NBlood/NBlood", "_Other/NBlood.rbf"):
            with self.subTest(path=path):
                database = self.upstream_database()
                del database["files"][path]
                with self.assertRaisesRegex(
                    RuntimeError, f"missing required file {path}"
                ):
                    self.generator.select_published_files(database)

    def test_rejects_implausible_upstream_sizes(self) -> None:
        database = self.upstream_database()
        database["files"]["_Other/NBlood.rbf"]["size"] = 1_024

        with self.assertRaisesRegex(
            RuntimeError, "NBlood.rbf has an implausible size"
        ):
            self.generator.select_published_files(database)

    def test_requires_immutable_payload_urls_from_one_source_commit(self) -> None:
        database = self.upstream_database()
        database["base_files_url"] = (
            "https://raw.githubusercontent.com/meathax/blood/main/"
        )
        with self.assertRaisesRegex(RuntimeError, "full commit SHA"):
            self.generator.select_published_files(database)

        database = self.upstream_database()
        engine = database["files"]["games/NBlood/NBlood"]
        engine["url"] = (
            "https://raw.githubusercontent.com/meathax/blood/"
            f"{self.OTHER_REVISION}/games/NBlood/NBlood"
        )
        with self.assertRaisesRegex(RuntimeError, "must come from one commit"):
            self.generator.select_published_files(database)

    def test_downloaded_files_must_match_metadata_and_payload_types(self) -> None:
        selected = self.generator.select_published_files(self.upstream_database())
        for item in selected:
            self.generator.validate_published_file(item, self.PAYLOADS[item.path])
        by_path = {item.path: item for item in selected}

        wrapper = by_path["Mister_NBlood"]
        bad_wrapper = b"not-elf" + bytes(wrapper.size - len(b"not-elf"))
        with self.assertRaisesRegex(RuntimeError, "not an ELF"):
            self.generator.validate_published_file(
                wrapper._replace(digest=hashlib.md5(bad_wrapper).hexdigest()),
                bad_wrapper,
            )

        with self.assertRaisesRegex(RuntimeError, "does not match its MD5"):
            self.generator.validate_published_file(
                wrapper, self.PAYLOADS[wrapper.path][:-1] + b"x"
            )

        core = by_path["_Other/NBlood.rbf"]
        with self.assertRaisesRegex(RuntimeError, "wrong size"):
            self.generator.validate_published_file(
                core, self.PAYLOADS[core.path][:-1]
            )

    def test_keeps_the_database_url_uncompressed(self) -> None:
        upstream = self.upstream_database()
        downloads = {
            upstream["base_files_url"] + path: data
            for path, data in self.PAYLOADS.items()
        }
        downloads[self.generator.UPSTREAM_DATABASE_URL] = self.upstream_archive()

        # Tag discovery uses an external module; keep this output test offline.
        def apply_tags(database, **kwargs):
            database["tag_dictionary"] = {"nblood": 0}
            for descriptions in (database["files"], database["folders"]):
                for description in descriptions.values():
                    description["tags"] = [0]

        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "nblood"
            with (
                patch(
                    "sys.argv",
                    [
                        "generate_db.py",
                        "--output", str(output),
                        "--repository", "theypsilon/MultiDatabases_MiSTer",
                        "--timestamp", "1",
                    ],
                ),
                patch.object(
                    self.generator, "http_get_bytes", side_effect=downloads.__getitem__
                ),
                patch("db_helpers.apply_standard_tags", side_effect=apply_tags),
            ):
                self.assertEqual(0, self.generator.main())

            database = json.loads((output / "db.json").read_bytes())

        self.assertEqual("MultiDatabases/nblood", database["db_id"])
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            "db/nblood/db.json",
            database["db_url"],
        )


class DiabloGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("diablo")

    REVISION = "a" * 40
    OTHER_REVISION = "b" * 40
    ARM_BINARY = (
        b"\x7fELF\x01\x01\x01" + bytes(9) + b"\x02\x00\x28\x00" + bytes(600_000)
    )
    RETAIL_URL = "https://archive.org/download/diablohellfire/Diablo.iso/"
    PAYLOADS = {
        "Diablo": ARM_BINARY + b"frontend",
        "_Other/Diablo.rbf": bytes(1_000_000),
        "_Other/Hellfire.rbf": bytes(1_000_001),
        "_Other/Diablo/Diablo.rbf": bytes(1_000_000),
        "_Other/Diablo/devilutionx": ARM_BINARY + b"engine",
        "_Other/Diablo/diablo_launcher.py": b"print('launch')\n",
        "_Other/Diablo/Diablo.sh": b"#!/bin/sh\n",
        "_Other/Diablo/assets/ASSETS_VERSION": b"1\n",
        "_Other/Diablo/assets/lua/mods/Floating Numbers - XP/init.lua": b"-- x\n",
        "_Other/Diablo/licenses/INDEX.md": b"# Licenses\n",
        "games/Diablo/README_DATA.md": b"# Game data\n",
        "games/Diablo/devilutionx.mpq": bytes(3_000),
        "games/Diablo/spawn.mpq": bytes(4_000),
    }
    RETAIL = {
        "games/Diablo/DIABDAT.MPQ": 517_501_282,
        "games/Diablo/hellfire.mpq": 65_502_336,
        "games/Diablo/hfmonk.mpq": 37_658_368,
        "games/Diablo/hfmusic.mpq": 34_379_360,
        "games/Diablo/hfvoice.mpq": 37_743_520,
    }
    FORWARDED = [
        "_Other/Diablo.rbf",
        "_Other/Diablo/Diablo.rbf",
        "_Other/Diablo/Diablo.sh",
        "_Other/Diablo/assets/ASSETS_VERSION",
        "_Other/Diablo/assets/lua/mods/Floating Numbers - XP/init.lua",
        "_Other/Diablo/devilutionx",
        "_Other/Diablo/diablo_launcher.py",
        "_Other/Diablo/licenses/INDEX.md",
        "_Other/Hellfire.rbf",
        "games/Diablo/README_DATA.md",
        "games/Diablo/devilutionx.mpq",
        "games/Diablo/spawn.mpq",
    ]

    def upstream_database(self):
        files = {
            path: {
                "hash": hashlib.md5(data).hexdigest(),
                "size": len(data),
                "tags": [0],
            }
            for path, data in self.PAYLOADS.items()
        }
        for path, size in self.RETAIL.items():
            files[path] = {
                "hash": "0" * 32,
                "size": size,
                "url": self.RETAIL_URL + path.rsplit("/", 1)[1],
                "overwrite": True,
                "path": "pext",
                "tags": [0],
            }
        return {
            "v": 1,
            "db_id": self.generator.UPSTREAM_DATABASE_ID,
            "db_url": self.generator.UPSTREAM_DATABASE_URL,
            "timestamp": 1_789_438_960,
            "base_files_url": (
                "https://raw.githubusercontent.com/meathax/dbdiablo/"
                f"{self.REVISION}/"
            ),
            "files": files,
            "folders": {"_Other": {"tags": [0]}, "games": {"path": "pext", "tags": [0]}},
            "tag_dictionary": {"other": 0},
        }

    def upstream_archive(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("db.json", json.dumps(self.upstream_database()))
        return output.getvalue()

    def test_reads_the_single_upstream_database_document(self) -> None:
        self.assertEqual(
            self.upstream_database(),
            self.generator.read_upstream_database(self.upstream_archive()),
        )

    def test_rejects_a_foreign_upstream_database(self) -> None:
        database = self.upstream_database()
        database["db_id"] = "meathax/blood"
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("db.json", json.dumps(database))
        with self.assertRaisesRegex(RuntimeError, "Unexpected Diablo upstream database ID"):
            self.generator.read_upstream_database(output.getvalue())

    def test_forwards_only_the_reviewed_scope_at_upstream_paths(self) -> None:
        selected = self.generator.select_published_files(self.upstream_database())

        self.assertEqual(self.FORWARDED, [item.path for item in selected])
        for item in selected:
            self.assertEqual(self.REVISION, item.revision)
            self.assertEqual(
                "https://raw.githubusercontent.com/meathax/dbdiablo/"
                f"{self.REVISION}/{urllib.parse.quote(item.path)}",
                item.url,
            )
            self.assertEqual(len(self.PAYLOADS[item.path]), item.size)

    def test_never_forwards_files_outside_the_scope(self) -> None:
        database = self.upstream_database()
        outside = {
            "Scripts/diablo.sh": b"#!/bin/sh\n",
            "_Other/Other.rbf": bytes(1_000_000),
            "_Other/DiabloTools/x.txt": b"x",
            "_OtherDiablo/x.txt": b"x",
            "_other/diablo/x.txt": b"x",
            "games/DiabloX/x.mpq": b"x",
            "games/diablo/x.mpq": b"x",
            "MiSTer": b"x",
            "../_Other/Diablo/x.txt": b"x",
        }
        for path, data in outside.items():
            database["files"][path] = {
                "hash": hashlib.md5(data).hexdigest(),
                "size": len(data),
            }

        selected = self.generator.select_published_files(database)

        self.assertEqual(self.FORWARDED, [item.path for item in selected])

    def test_never_forwards_the_retail_archives(self) -> None:
        database = self.upstream_database()
        for path in self.RETAIL:
            # Even when upstream serves them from its own pinned commit.
            del database["files"][path]["url"]

        selected = self.generator.select_published_files(database)

        self.assertEqual(self.FORWARDED, [item.path for item in selected])

    def test_rejects_forwarded_files_served_from_elsewhere(self) -> None:
        database = self.upstream_database()
        database["files"]["games/Diablo/spawn.mpq"]["url"] = (
            self.RETAIL_URL + "spawn.mpq"
        )
        with self.assertRaisesRegex(
            RuntimeError, "concrete GitHub release or commit"
        ):
            self.generator.select_published_files(database)

        database = self.upstream_database()
        database["files"]["games/Diablo/spawn.mpq"]["url"] = (
            "https://raw.githubusercontent.com/meathax/blood/"
            f"{self.REVISION}/games/Diablo/spawn.mpq"
        )
        with self.assertRaisesRegex(RuntimeError, "must use its immutable"):
            self.generator.select_published_files(database)

        database = self.upstream_database()
        database["files"]["_Other/Diablo.rbf"]["url"] = (
            "https://raw.githubusercontent.com/meathax/dbdiablo/"
            f"{self.REVISION}/_Other/Diablo/Diablo.rbf"
        )
        with self.assertRaisesRegex(RuntimeError, "must use its immutable"):
            self.generator.select_published_files(database)

    def test_requires_immutable_payload_urls_from_one_source_commit(self) -> None:
        database = self.upstream_database()
        database["base_files_url"] = (
            "https://raw.githubusercontent.com/meathax/dbdiablo/main/"
        )
        with self.assertRaisesRegex(RuntimeError, "full commit SHA"):
            self.generator.select_published_files(database)

        database = self.upstream_database()
        database["files"]["_Other/Diablo/devilutionx"]["url"] = (
            "https://raw.githubusercontent.com/meathax/dbdiablo/"
            f"{self.OTHER_REVISION}/_Other/Diablo/devilutionx"
        )
        with self.assertRaisesRegex(RuntimeError, "must all come from one commit"):
            self.generator.select_published_files(database)

    def test_rejects_unsafe_paths_inside_the_scope(self) -> None:
        for path in (
            "_Other/Diablo/../../MiSTer",
            "_Other/Diablo//x",
            "games/Diablo/..",
        ):
            with self.subTest(path=path):
                database = self.upstream_database()
                database["files"][path] = {"hash": "0" * 32, "size": 1}
                with self.assertRaisesRegex(RuntimeError, "Invalid install path"):
                    self.generator.select_published_files(database)

    def test_rejects_a_missing_required_file(self) -> None:
        for path in sorted(self.generator.REQUIRED_FILES):
            with self.subTest(path=path):
                database = self.upstream_database()
                del database["files"][path]
                with self.assertRaisesRegex(
                    RuntimeError, f"missing required files: {path}"
                ):
                    self.generator.select_published_files(database)

    def test_forwards_whatever_upstream_puts_inside_the_folders(self) -> None:
        database = self.upstream_database()
        for path in list(database["files"]):
            if path.startswith(("_Other/Diablo/", "games/Diablo/")):
                del database["files"][path]
        database["files"]["_Other/Diablo/renamed/engine"] = {
            "hash": "1" * 32,
            "size": 7_000_000,
        }
        database["files"]["games/Diablo/new-language.mpq"] = {
            "hash": "2" * 32,
            "size": 0,
        }

        selected = self.generator.select_published_files(database)

        self.assertEqual(
            [
                "_Other/Diablo.rbf",
                "_Other/Diablo/renamed/engine",
                "_Other/Hellfire.rbf",
                "games/Diablo/new-language.mpq",
            ],
            [item.path for item in selected],
        )

    def test_rejects_malformed_upstream_metadata(self) -> None:
        database = self.upstream_database()
        database["files"]["games/Diablo/spawn.mpq"]["hash"] = "ABC"
        with self.assertRaisesRegex(RuntimeError, "spawn.mpq needs a lowercase MD5"):
            self.generator.select_published_files(database)

        database = self.upstream_database()
        database["files"]["games/Diablo/spawn.mpq"]["size"] = -1
        with self.assertRaisesRegex(RuntimeError, "spawn.mpq needs a non-negative"):
            self.generator.select_published_files(database)

    def test_downloaded_files_must_match_upstream_metadata(self) -> None:
        selected = self.generator.select_published_files(self.upstream_database())
        for item in selected:
            self.generator.validate_published_file(item, self.PAYLOADS[item.path])
        by_path = {item.path: item for item in selected}

        engine = by_path["_Other/Diablo/devilutionx"]
        with self.assertRaisesRegex(RuntimeError, "does not match its MD5"):
            self.generator.validate_published_file(
                engine, self.PAYLOADS[engine.path][:-1] + b"x"
            )

        core = by_path["_Other/Diablo.rbf"]
        with self.assertRaisesRegex(RuntimeError, "wrong size"):
            self.generator.validate_published_file(
                core, self.PAYLOADS[core.path][:-1]
            )

    def test_publishes_the_forwarded_slice_under_a_compressed_url(self) -> None:
        upstream = self.upstream_database()
        downloads = {
            upstream["base_files_url"] + urllib.parse.quote(path): data
            for path, data in self.PAYLOADS.items()
        }
        downloads[self.generator.UPSTREAM_DATABASE_URL] = self.upstream_archive()

        # Tag discovery uses an external module; keep this output test offline.
        def apply_tags(database, **kwargs):
            database["tag_dictionary"] = {"diablo": 0}
            for descriptions in (database["files"], database["folders"]):
                for description in descriptions.values():
                    description["tags"] = [0]

        requested: list[str] = []

        def download(url: str) -> bytes:
            requested.append(url)
            return downloads[url]

        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "diablo"
            with (
                patch(
                    "sys.argv",
                    [
                        "generate_db.py",
                        "--output", str(output),
                        "--repository", "theypsilon/MultiDatabases_MiSTer",
                        "--timestamp", "1",
                    ],
                ),
                patch.object(self.generator, "http_get_bytes", side_effect=download),
                patch("db_helpers.apply_standard_tags", side_effect=apply_tags),
            ):
                self.assertEqual(0, self.generator.main())

            database = json.loads((output / "db.json").read_bytes())

        self.assertEqual("MultiDatabases/diablo", database["db_id"])
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            "db/diablo/db.json.zip",
            database["db_url"],
        )
        self.assertEqual(self.FORWARDED, sorted(database["files"]))
        self.assertEqual(
            [
                "_Other",
                "_Other/Diablo",
                "_Other/Diablo/assets",
                "_Other/Diablo/assets/lua",
                "_Other/Diablo/assets/lua/mods",
                "_Other/Diablo/assets/lua/mods/Floating Numbers - XP",
                "_Other/Diablo/licenses",
                "games",
                "games/Diablo",
            ],
            sorted(database["folders"]),
        )
        self.assertFalse(any("archive.org" in url for url in requested))
        self.assertFalse(
            any(url.endswith("/Diablo") for url in requested),
            "the root Diablo frontend must not be downloaded",
        )
        for path, description in database["files"].items():
            self.assertEqual(
                f"{upstream['base_files_url']}{urllib.parse.quote(path)}",
                description["url"],
            )
            self.assertEqual(hashlib.md5(self.PAYLOADS[path]).hexdigest(), description["hash"])
            self.assertNotIn("path", description)


class DistributionMisterPinnedLinuxGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("distribution-mister-pinned-linux")

    PINNED_LINUX = {
        "hash": "7cec2206e2a1133aa307c541219aa08f",
        "size": 126_546_478,
        "url": (
            "https://github.com/MiSTer-devel/Distribution_MiSTer/releases/"
            "download/all_releases/linux_release_20260912.7z"
        ),
        "version": "260912",
    }

    def upstream_database(self) -> dict:
        return {
            "v": 1,
            "db_id": "distribution_mister",
            "db_url": self.generator.UPSTREAM_DATABASE_URL,
            "timestamp": 1_788_930_836,
            "base_files_url": "https://raw.githubusercontent.com/MiSTer-devel/Distribution_MiSTer/b704343568bfd3aab8a1c62671c9e58c52ea14e3/",
            "files": {
                "MiSTer": {"hash": "1" * 32, "path": "system", "reboot": True, "size": 1_162_128, "tags": [0]},
                "linux/pdfviewer": {"hash": "3" * 32, "path": "system", "size": 42_122_340, "tags": [0]},
            },
            "folders": {"linux": {"tags": [0]}},
            "tag_dictionary": {"essential": 0},
            "archives": {"nes_palettes": {"format": "zip", "extract": "all", "summary_file": {}}},
            "linux": {
                "hash": "8" * 32,
                "size": 117_936_766,
                "url": (
                    "https://github.com/MiSTer-devel/Distribution_MiSTer/releases/"
                    "download/all_releases/linux_release_20260907.7z"
                ),
                "version": "260907",
            },
        }

    def upstream_archive(self, database: dict | None = None) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr(
                "db.json", json.dumps(database or self.upstream_database())
            )
        return output.getvalue()

    def test_reads_the_official_database_document(self) -> None:
        self.assertEqual(
            self.upstream_database(),
            self.generator.read_upstream_database(self.upstream_archive()),
        )

    def test_rejects_another_database(self) -> None:
        database = self.upstream_database()
        database["db_id"] = "MultiDatabases/other"
        with self.assertRaisesRegex(RuntimeError, "Unexpected Distribution database ID"):
            self.generator.read_upstream_database(self.upstream_archive(database))

    def test_accepts_an_upstream_document_without_a_linux_section(self) -> None:
        # Reviewed exception: upstream stopped emitting the section this entry
        # replaces, and the pin is published anyway.
        self.assertTrue(self.generator.UPSTREAM_LINUX_SECTION_OPTIONAL)
        database = self.upstream_database()
        del database["linux"]
        self.assertEqual(
            database,
            self.generator.read_upstream_database(self.upstream_archive(database)),
        )

    def test_rejects_a_linux_section_that_is_not_an_object(self) -> None:
        # An omission is the reviewed case; any other shape is a change
        # upstream made to the section itself and must come back for review.
        for section in (None, [], "260907", 260907):
            with self.subTest(section=section):
                database = dict(self.upstream_database(), linux=section)
                with self.assertRaisesRegex(
                    RuntimeError, "linux section that is not an object"
                ):
                    self.generator.read_upstream_database(
                        self.upstream_archive(database)
                    )

    def test_keeps_failing_closed_when_the_exception_is_withdrawn(self) -> None:
        database = self.upstream_database()
        del database["linux"]
        with patch.object(self.generator, "UPSTREAM_LINUX_SECTION_OPTIONAL", False):
            with self.assertRaisesRegex(
                RuntimeError, "no longer carries a linux section"
            ):
                self.generator.read_upstream_database(self.upstream_archive(database))

    def test_replaces_only_the_linux_section(self) -> None:
        upstream = self.upstream_database()
        database = self.generator.pin_linux(upstream)

        expected = dict(upstream)
        expected["linux"] = self.PINNED_LINUX
        self.assertEqual(expected, database)
        self.assertEqual(self.upstream_database(), upstream)

    def test_adds_the_linux_section_when_upstream_ships_none(self) -> None:
        upstream = self.upstream_database()
        del upstream["linux"]
        database = self.generator.pin_linux(upstream)

        expected = dict(upstream, linux=self.PINNED_LINUX)
        self.assertEqual(expected, database)
        self.assertNotIn("linux", upstream)

    def test_downloaded_linux_release_must_match_its_pin(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "not a 7z archive"):
            self.generator.validate_linux_payload(b"PK")
        with self.assertRaisesRegex(RuntimeError, "wrong size"):
            self.generator.validate_linux_payload(b"7z\xbc\xaf'\x1c")
        with self.assertRaisesRegex(RuntimeError, "does not match its MD5"):
            self.generator.validate_linux_payload(
                b"7z\xbc\xaf'\x1c" + bytes(self.PINNED_LINUX["size"] - 6)
            )

    def test_publishes_the_document_as_is_and_preserves_an_unchanged_bundle(self) -> None:
        database = self.generator.pin_linux(self.upstream_database())
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "distribution-mister-pinned-linux"
            self.assertTrue(self.generator.write_bundle(database, output))
            self.assertEqual(
                ["db.json", "db.json.zip"],
                sorted(path.name for path in output.iterdir()),
            )
            encoded = (output / "db.json").read_bytes()
            self.assertEqual(database, json.loads(encoded))
            with zipfile.ZipFile(output / "db.json.zip") as archive:
                self.assertEqual(encoded, archive.read("db.json"))

            # An upstream regeneration with the same content changes only the
            # timestamp, which must not republish the bundle.
            retimed = dict(database, timestamp=database["timestamp"] + 1)
            self.assertFalse(self.generator.write_bundle(retimed, output))
            self.assertEqual(encoded, (output / "db.json").read_bytes())

            changed = dict(database, tag_dictionary={"essential": 0, "nes": 1})
            self.assertTrue(self.generator.write_bundle(changed, output))
            self.assertEqual(changed, json.loads((output / "db.json").read_bytes()))

    def bundle_files(self, bundle: Path) -> dict[str, bytes]:
        return {path.name: path.read_bytes() for path in bundle.iterdir()}

    def test_serves_its_previous_folder_as_a_copy_of_the_bundle(self) -> None:
        database = self.generator.pin_linux(self.upstream_database())
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "distribution-mister-pinned-linux"
            mirror = Path(temporary_directory) / self.generator.LEGACY_FOLDER
            mirror.mkdir()
            (mirror / "stale.txt").write_text("", encoding="utf-8")
            self.generator.write_bundle(database, output)

            self.generator.mirror_bundle(output, mirror)
            self.assertEqual(self.bundle_files(output), self.bundle_files(mirror))

            # Nothing to publish, nothing to mirror.
            shutil.rmtree(output)
            self.generator.mirror_bundle(output, mirror)
            self.assertFalse(mirror.exists())

    def test_a_failed_run_keeps_serving_the_previous_folder(self) -> None:
        # generate_all.py keeps the previously published bundle when the
        # generator fails, and the previous folder must keep matching it.
        database = self.generator.pin_linux(self.upstream_database())
        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "distribution-mister-pinned-linux"
            mirror = Path(temporary_directory) / self.generator.LEGACY_FOLDER
            self.generator.write_bundle(database, output)
            argv = ["generate_db.py", "--output", str(output)]

            with patch.object(sys, "argv", argv):
                with patch.object(
                    self.generator,
                    "http_get_bytes",
                    side_effect=RuntimeError("upstream unreachable"),
                ):
                    with self.assertRaisesRegex(RuntimeError, "upstream unreachable"):
                        self.generator.main()

            self.assertEqual(self.bundle_files(output), self.bundle_files(mirror))


class ShmupDeckGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("shmup-deck")

    VERSION = "1.4.3"
    SERVICE = b'#!/usr/bin/env python3\nimport os\n\nVERSION = "1.4.3"\n'
    APP_FOLDER = "Scripts/.config/shmup_deck"
    RELEASE_FILES = (
        "shmup_deck/app/art.json",
        "shmup_deck/app/cores.json",
        "shmup_deck/app/games.json",
        "shmup_deck/app/icons/icon-192.png",
        "shmup_deck/app/index.html",
        "shmup_deck/shmup_deck.py",
    )
    LAUNCHER_URL = (
        "https://github.com/searchsolved/shmup-deck/releases/download/v1.4.3/"
        "shmup_deck.sh"
    )
    ARCHIVE_URL = (
        "https://github.com/searchsolved/shmup-deck/releases/download/v1.4.3/"
        "shmup_deck.zip"
    )
    # The owner this entry tracked until upstream was transferred, and which
    # the reviewed owner replaced on pull request #18. The tests below use it
    # as the other repository: a move back needs its own review like any other.
    FORMER_UPSTREAM = "searchsolved/shmup-deck"

    def member(self, path: str, data: bytes = b"data"):
        return self.generator.ArchiveMember(archive_path=path, path=path, data=data)

    def release_members(self, *extra, exclude: str = ""):
        return [
            self.member(path, self.SERVICE if path.endswith(".py") else b"data")
            for path in self.RELEASE_FILES
            if path != exclude
        ] + list(extra)

    def launcher(
        self,
        *,
        repo: str = "",
        home: str = "/media/fat/Scripts/.config/shmup_deck",
        startup: str = "/media/fat/linux/user-startup.sh",
        mark: str = "# shmup_deck",
        uninstall: bool = True,
    ) -> bytes:
        # The shape of upstream's launcher: the reviewed constants, the
        # uninstall branch, the marked boot entry and the service start. REPO
        # follows the generator's own reviewed owner rather than a second copy
        # of it, so reviewing that owner again stays a one-line change to
        # UPSTREAM and leaves the tests about the launcher contract alone.
        repo = repo or self.generator.UPSTREAM
        removal = (
            '  [ -f "$STARTUP" ] && sed -i "/$MARK/d" "$STARTUP"\n' if uninstall else ""
        )
        return (
            "#!/bin/bash\n"
            f'REPO="{repo}"\n'
            "PORT=8190\n"
            f"HOME_DIR={home}\n"
            "PID_FILE=/tmp/shmup_deck.pid\n"
            "LOG=/tmp/shmup_deck.log\n"
            f"STARTUP={startup}\n"
            f'MARK="{mark}"\n'
            "start_service() {\n"
            '  cd "$HOME_DIR" || exit 1\n'
            '  nohup python3 "$HOME_DIR/shmup_deck.py" --port "$PORT" >"$LOG" 2>&1 &\n'
            "}\n"
            'if [ "$1" = "uninstall" ]; then\n'
            f"{removal}"
            "  exit 0\n"
            "fi\n"
            'if ! grep -q "$MARK" "$STARTUP"; then\n'
            '  echo "[ -f $HOME_DIR/shmup_deck.py ] && (cd $HOME_DIR && nohup '
            'python3 shmup_deck.py --port $PORT >$LOG 2>&1 &) $MARK" >>"$STARTUP"\n'
            "fi\n"
            "start_service\n"
        ).encode()

    def test_installs_the_zip_under_the_app_folder(self) -> None:
        selected = self.generator.selected_files(
            list(reversed(self.release_members())), version=self.VERSION
        )

        self.assertEqual(
            [
                f"{self.APP_FOLDER}/app/art.json",
                f"{self.APP_FOLDER}/app/cores.json",
                f"{self.APP_FOLDER}/app/games.json",
                f"{self.APP_FOLDER}/app/icons/icon-192.png",
                f"{self.APP_FOLDER}/app/index.html",
                f"{self.APP_FOLDER}/shmup_deck.py",
            ],
            [destination for destination, _ in selected],
        )
        self.assertEqual(
            "shmup_deck/shmup_deck.py",
            dict(selected)[f"{self.APP_FOLDER}/shmup_deck.py"].archive_path,
        )

    def test_strips_the_wrapping_folder_only_when_present(self) -> None:
        # The launcher installs the ZIP the same way: members outside the
        # shmup_deck/ folder land at their own path.
        members = [
            self.member(path.removeprefix("shmup_deck/"), self.SERVICE if path.endswith(".py") else b"data")
            for path in self.RELEASE_FILES
        ]
        selected = self.generator.selected_files(members, version=self.VERSION)

        self.assertEqual(
            sorted(f"{self.APP_FOLDER}/{path.removeprefix('shmup_deck/')}" for path in self.RELEASE_FILES),
            [destination for destination, _ in selected],
        )

        with self.assertRaisesRegex(RuntimeError, "same file"):
            self.generator.selected_files(
                self.release_members(self.member("app/index.html")),
                version=self.VERSION,
            )

    def test_rejects_files_outside_the_service_and_its_app(self) -> None:
        for path in ("shmup_deck/README.md", "shmup_deck/tools/build_rom_list.py", "LICENSE"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "outside"):
                    self.generator.selected_files(
                        self.release_members(self.member(path)), version=self.VERSION
                    )

    def test_rejects_packaged_user_files(self) -> None:
        self.assertEqual(
            (
                "VERSION",
                "art/",
                "favourites.json",
                "mra_index.json",
                "mra_index_seen.json",
                "plays.json",
            ),
            self.generator.USER_OWNED,
        )
        for path in (
            "VERSION",
            "art/gunbird.img",
            "favourites.json",
            "mra_index.json",
            "mra_index_seen.json",
            "plays.json",
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "belong to the user"):
                    self.generator.selected_files(
                        self.release_members(self.member(f"shmup_deck/{path}")),
                        version=self.VERSION,
                    )

    def test_rejects_a_release_missing_required_files(self) -> None:
        for path in ("shmup_deck/shmup_deck.py", "shmup_deck/app/games.json"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "missing required files"):
                    self.generator.selected_files(
                        self.release_members(exclude=path), version=self.VERSION
                    )

    def test_rejects_binaries(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "ships binaries"):
            self.generator.selected_files(
                self.release_members(
                    self.member("shmup_deck/app/helper", b"\x7fELF" + bytes(64))
                ),
                version=self.VERSION,
            )

    def test_rejects_a_service_whose_version_differs_from_the_tag(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "declares version 1.4.3, but .* v1.5.0"):
            self.generator.selected_files(self.release_members(), version="1.5.0")

        members = self.release_members(exclude="shmup_deck/shmup_deck.py")
        members.append(self.member("shmup_deck/shmup_deck.py", b"print('x')\n"))
        with self.assertRaisesRegex(RuntimeError, "no VERSION constant"):
            self.generator.selected_files(members, version=self.VERSION)

    def test_release_tags_must_be_semantic_versions(self) -> None:
        self.assertEqual("1.4.3", self.generator.release_version({"tag_name": "v1.4.3"}))
        for tag in ("1.4.3", "v1.4", "release-1.4.3"):
            with self.subTest(tag=tag):
                with self.assertRaisesRegex(RuntimeError, "not vX.Y.Z"):
                    self.generator.release_version({"tag_name": tag})

    def test_accepts_the_reviewed_launcher(self) -> None:
        self.generator.validate_launcher(self.launcher())

    def test_rejects_a_launcher_that_moves_or_renames_the_boot_entry(self) -> None:
        cases = {
            "repo": dict(repo="someone/shmup-deck"),
            "home": dict(home="/media/fat/Scripts/.config/shmupdeck"),
            "startup": dict(startup="/media/fat/linux/user-startup-custom.sh"),
            "mark": dict(mark="# shmupdeck"),
        }
        for name, overrides in cases.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(RuntimeError, "launcher must set"):
                    self.generator.validate_launcher(self.launcher(**overrides))

    def test_pins_the_reviewed_upstream_owner(self) -> None:
        """Upstream was transferred to the shmupfan organization and the v1.12.5
        launcher self-updates from it. Whose code the launcher replaces itself
        with is a reviewed value, so the move failed the generator instead of
        being followed because GitHub redirects, until the repository owner
        accepted it on pull request #18. The accepted owner is pinned here, and
        the launcher check still refuses any other -- the owner this entry
        tracked before it included."""
        self.assertEqual("shmupfan/shmup-deck", self.generator.UPSTREAM)
        with self.assertRaisesRegex(RuntimeError, "launcher must set REPO"):
            self.generator.validate_launcher(self.launcher(repo=self.FORMER_UPSTREAM))

    def test_discovery_holds_the_reviewed_upstream_to_its_name(self) -> None:
        """A transfer leaves no trace in discovery on its own: GitHub redirects
        the old path to the same repository, and that is how the bundle
        published on 2026-10-02 came to carry shmupfan payload URLs before
        anything noticed. Accepting shmupfan did not spend that check -- it now
        pins the reviewed owner, so the next rename or transfer fails before
        any asset is fetched, the same way this one did."""

        def answer(repository: str) -> bytes:
            release = {
                "tag_name": "v1.12.12",
                "url": f"https://api.github.com/repos/{repository}/releases/1",
            }
            return json.dumps(release).encode("utf-8")

        with patch.object(
            db_helpers, "http_get_bytes", return_value=answer(self.generator.UPSTREAM)
        ):
            release = self.generator.github_latest_release(self.generator.UPSTREAM)
        self.assertEqual("v1.12.12", release["tag_name"])

        with patch.object(
            db_helpers, "http_get_bytes", return_value=answer(self.FORMER_UPSTREAM)
        ):
            with self.assertRaisesRegex(RuntimeError, "renamed or transferred"):
                self.generator.github_latest_release(self.generator.UPSTREAM)

    def test_rejects_a_launcher_that_cannot_uninstall_its_boot_entry(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "on uninstall"):
            self.generator.validate_launcher(self.launcher(uninstall=False))

    def test_rejects_a_launcher_that_is_not_a_script(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "not a script"):
            self.generator.validate_launcher(b"REPO=searchsolved/shmup-deck\n")

    def archive(self) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w") as archive:
            archive.writestr("shmup_deck/", "")
            for member in self.release_members():
                archive.writestr(member.path, member.data)
        return output.getvalue()

    def test_generates_the_database_from_the_release_assets(self) -> None:
        release = {
            "tag_name": "v1.4.3",
            "assets": [
                {"name": "shmup_deck.sh", "browser_download_url": self.LAUNCHER_URL},
                {"name": "shmup_deck.zip", "browser_download_url": self.ARCHIVE_URL},
            ],
        }
        launcher = self.launcher()
        downloads = {self.LAUNCHER_URL: launcher, self.ARCHIVE_URL: self.archive()}

        def apply_tags(database, **_kwargs):
            database["tag_dictionary"] = {"shmupdeck": 0}
            for descriptions in (database["files"], database["folders"]):
                for description in descriptions.values():
                    description["tags"] = [0]
            for archive in database["archives"].values():
                for key in ("files", "folders"):
                    for description in archive["summary_inline"][key].values():
                        description["tags"] = [0]

        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "shmup-deck"
            with (
                patch(
                    "sys.argv",
                    [
                        "generate_db.py",
                        "--output", str(output),
                        "--repository", "theypsilon/MultiDatabases_MiSTer",
                        "--timestamp", "1",
                    ],
                ),
                patch.object(
                    self.generator, "github_latest_release", return_value=release
                ),
                patch.object(
                    self.generator, "http_get_bytes", side_effect=downloads.__getitem__
                ),
                patch("db_helpers.apply_standard_tags", side_effect=apply_tags),
            ):
                self.assertEqual(0, self.generator.main())

            database = json.loads((output / "db.json").read_bytes())

        self.assertEqual("MultiDatabases/shmup-deck", database["db_id"])
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            "db/shmup-deck/db.json",
            database["db_url"],
        )
        self.assertEqual(["Scripts/shmup_deck.sh"], list(database["files"]))
        self.assertEqual(self.LAUNCHER_URL, database["files"]["Scripts/shmup_deck.sh"]["url"])
        self.assertEqual(
            hashlib.md5(launcher).hexdigest(),
            database["files"]["Scripts/shmup_deck.sh"]["hash"],
        )

        archive = database["archives"]["release"]
        self.assertEqual(self.ARCHIVE_URL, archive["archive_file"]["url"])
        self.assertEqual("Installing Shmup Deck v1.4.3", archive["description"])
        files = archive["summary_inline"]["files"]
        self.assertEqual(
            [
                f"{self.APP_FOLDER}/app/art.json",
                f"{self.APP_FOLDER}/app/cores.json",
                f"{self.APP_FOLDER}/app/games.json",
                f"{self.APP_FOLDER}/app/icons/icon-192.png",
                f"{self.APP_FOLDER}/app/index.html",
                f"{self.APP_FOLDER}/shmup_deck.py",
            ],
            list(files),
        )
        self.assertTrue(files[f"{self.APP_FOLDER}/shmup_deck.py"]["reboot"])
        self.assertNotIn("reboot", files[f"{self.APP_FOLDER}/app/index.html"])
        self.assertEqual(
            [
                "Scripts",
                "Scripts/.config",
                self.APP_FOLDER,
                f"{self.APP_FOLDER}/app",
                f"{self.APP_FOLDER}/app/icons",
            ],
            list(archive["summary_inline"]["folders"]),
        )

    def test_a_release_without_both_assets_fails(self) -> None:
        release = {
            "tag_name": "v1.4.3",
            "assets": [
                {"name": "shmup_deck.zip", "browser_download_url": self.ARCHIVE_URL},
            ],
        }
        with (
            patch("sys.argv", ["generate_db.py"]),
            patch.object(self.generator, "github_latest_release", return_value=release),
            patch.object(self.generator, "http_get_bytes", side_effect=AssertionError),
        ):
            with self.assertRaisesRegex(RuntimeError, "No matching release asset"):
                self.generator.main()


class CifsScriptsGeneratorTests(unittest.TestCase):
    MOUNT_SHA = "a" * 40
    UMOUNT_SHA = "b" * 40

    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("cifs-scripts")

    def test_pins_each_script_to_its_own_latest_commit(self) -> None:
        requested: list[str] = []

        def commits(url: str) -> list[dict[str, str]]:
            requested.append(url)
            self.assertIn("sha=master", url)
            self.assertIn("per_page=1", url)
            if "path=cifs_mount.sh" in url:
                return [{"sha": self.MOUNT_SHA}]
            if "path=cifs_umount.sh" in url:
                return [{"sha": self.UMOUNT_SHA}]
            raise AssertionError(url)

        with (
            patch.object(self.generator, "github_json", side_effect=commits),
            patch.object(
                self.generator, "http_get_bytes", return_value=b"#!/bin/bash\n"
            ),
        ):
            files = [
                self.generator.script_file(script)
                for script in self.generator.SCRIPTS
            ]

        self.assertEqual(2, len(requested))
        self.assertEqual(
            [
                (
                    "Scripts/cifs_mount.sh",
                    "https://raw.githubusercontent.com/MiSTer-devel/"
                    f"Scripts_MiSTer/{self.MOUNT_SHA}/cifs_mount.sh",
                ),
                (
                    "Scripts/cifs_umount.sh",
                    "https://raw.githubusercontent.com/MiSTer-devel/"
                    f"Scripts_MiSTer/{self.UMOUNT_SHA}/cifs_umount.sh",
                ),
            ],
            [(item.path, item.url) for item in files],
        )

    def test_never_overwrites_an_installed_script(self) -> None:
        # Both scripts carry an options block that users edit by hand, and the
        # unmount one has to keep matching the mount one.
        with (
            patch.object(
                self.generator,
                "github_json",
                return_value=[{"sha": self.MOUNT_SHA}],
            ),
            patch.object(
                self.generator, "http_get_bytes", return_value=b"#!/bin/bash\n"
            ),
        ):
            files = [
                self.generator.script_file(script)
                for script in self.generator.SCRIPTS
            ]

        self.assertEqual([False, False], [item.overwrite for item in files])

    def test_fails_when_a_script_vanishes_upstream(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "removed or renamed"):
            self.generator.latest_commit_sha([], "cifs_mount.sh")

    def test_rejects_an_unresolved_commit(self) -> None:
        for commits in ({"message": "Not Found"}, [{"sha": "master"}], ["x"]):
            with self.assertRaises(RuntimeError):
                self.generator.latest_commit_sha(commits, "cifs_mount.sh")

    def test_rejects_a_payload_that_is_not_a_script(self) -> None:
        with (
            patch.object(
                self.generator, "github_json", return_value=[{"sha": self.MOUNT_SHA}]
            ),
            patch.object(
                self.generator, "http_get_bytes", return_value=b"<html></html>"
            ),
        ):
            with self.assertRaisesRegex(RuntimeError, "not a shell script"):
                self.generator.script_file("cifs_mount.sh")



class Imsai8080GeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.generator = load_generator('imsai8080')

    def release(self, date='20261028-games', prerelease=False):
        g = self.generator
        name = f'IMSAI8080-MiSTer-Downloader-{date}-community.zip'
        return {'tag_name':f'mister-downloader-{date}','prerelease':prerelease,
                'draft':False,'assets':[{'name':name,'browser_download_url':
                f'https://github.com/{g.UPSTREAM}/releases/download/mister-downloader-{date}/{name}'}]}

    def payload(self, change=None):
        g = self.generator
        files = {'SD/'+p:b'notice' for p in g.REQUIRED}
        files['manifest.json']=b'{}'
        files['SD/'+g.CORE]=b'R'*1_000_001
        files['SD/'+g.DEMO]=b'\x76'
        files['SD/'+g.LAUNCHER]=(
            f'<mistergamedescription><rbf>{g.CORE[:-4]}</rbf>'
            f'<file type="f" index="0" path="/media/fat/{g.DEMO}"/>'
            '<setname same_dir="1">IMSAI8080_Downloader</setname></mistergamedescription>').encode()
        for path in g.GAME_REQUIRED - g.REQUIRED:
            files['SD/' + path] = b'notice'
        for launcher, (program, index) in (g.GAME_LAUNCHERS | g.OPTIONAL_LAUNCHERS).items():
            files['SD/' + launcher] = (
                f'<mistergamedescription><rbf>{g.CORE[:-4]}</rbf>'
                f'<file type="f" index="{index}" path="/media/fat/{program}"/>'
                '<setname same_dir="1">IMSAI8080_Downloader</setname></mistergamedescription>'
            ).encode()
        if change: change(files)
        buffer=io.BytesIO()
        with zipfile.ZipFile(buffer,'w') as archive:
            for name,data in files.items(): archive.writestr(name,data)
        data=buffer.getvalue()
        asset=self.release()['assets'][0]
        asset.update(size=len(data),digest='sha256:'+hashlib.sha256(data).hexdigest())
        return asset,data

    def test_ignores_mega65_and_unreviewed_prereleases(self):
        g=self.generator
        r=self.release()
        self.assertEqual(g.select_release([
            {'tag_name':'mega65-20261030','assets':[]},self.release('20261029-games',True),r])[0],r)

    def test_newest_stable_missing_asset_fails_instead_of_freezing(self):
        r=self.release('20261029-games',False); r['assets']=[]
        with self.assertRaisesRegex(RuntimeError,'exactly one'):
            self.generator.select_release([self.release(),r])

    def test_renamed_mister_release_family_requires_review(self):
        r={'tag_name':'v-next','prerelease':False,'assets':[{'name':'IMSAI8080-MiSTer-New.zip'}]}
        with self.assertRaisesRegex(RuntimeError,'release family'):
            self.generator.select_release([self.release(),r])

    def test_duplicate_asset_fails(self):
        r=self.release(); r['assets']*=2
        with self.assertRaises(RuntimeError): self.generator.select_release([r])

    def test_draft_is_not_selected(self):
        r=self.release(); r['draft']=True
        with self.assertRaises(RuntimeError): self.generator.select_release([r])

    def test_wrong_upstream_url_fails(self):
        r=self.release(); r['assets'][0]['browser_download_url']='https://example.org/file.zip'
        with self.assertRaises(RuntimeError): self.generator.select_release([r])

    def test_digest_and_size_mismatch_fail(self):
        a,data=self.payload()
        with self.assertRaisesRegex(RuntimeError,'size'): self.generator.build_database(a,data+b'x','x/y',1)
        a['digest']='sha256:'+'0'*64
        with self.assertRaisesRegex(RuntimeError,'SHA256'): self.generator.build_database(a,data,'x/y',1)

    def test_unexpected_runtime_or_config_in_archive_rejected(self):
        for name in ('SD/games/IMSAI8080/basic8k40.bin','SD/config/personal.CFG','../escape'):
            a,data=self.payload(lambda f:f.update({name:b'forbidden'}))
            with self.assertRaises(RuntimeError): self.generator.build_database(a,data,'x/y',1)

    def test_missing_program_or_wrong_launcher_rejected(self):
        g=self.generator
        for change in (lambda f:f.pop('SD/'+g.DEMO),
                       lambda f:f.update({'SD/'+g.LAUNCHER:b'<mistergamedescription/>'})):
            a,data=self.payload(change)
            with self.assertRaises(RuntimeError): g.build_database(a,data,'x/y',1)

    def test_example_is_preserved_and_paths_are_isolated(self):
        g=self.generator; a,data=self.payload()
        db=g.build_database(a,data,'x/y',1)
        files=db['archives']['release']['summary_inline']['files']
        self.assertEqual(set(files),g.GAME_REQUIRED)
        self.assertFalse(files[g.DEMO]['overwrite'])
        self.assertTrue(files[g.CORE]['overwrite'])
        self.assertNotIn('config',db['folders'])

    def test_same_payload_keeps_bundle_bytes_and_timestamp(self):
        g=self.generator; a,data=self.payload()
        db=g.build_database(a,data,'x/y',1)
        with tempfile.TemporaryDirectory() as d:
            output=Path(d)/'bundle'
            db_helpers.write_bundle(db,output)
            before={p.name:p.read_bytes() for p in output.iterdir()}
            db['timestamp']=2
            self.assertFalse(db_helpers.write_bundle(db,output))
            self.assertEqual(before,{p.name:p.read_bytes() for p in output.iterdir()})



    def test_only_regular_games_channel_selected(self):
        stable = self.release()
        candidates = [self.release('20261201'), self.release('20261202-games', True), stable]
        self.assertEqual(self.generator.select_release(candidates)[0], stable)

    def test_optional_binaries_are_never_distributed(self):
        g = self.generator
        asset, data = self.payload()
        files = g.build_database(asset, data, 'x/y', 1)['archives']['release']['summary_inline']['files']
        for path, _ in g.OPTIONAL_LAUNCHERS.values():
            self.assertNotIn(path, files)
            bad_asset, bad_data = self.payload(lambda members: members.update({'SD/' + path: b'x'}))
            with self.assertRaisesRegex(RuntimeError, 'archive files'):
                g.build_database(bad_asset, bad_data, 'x/y', 1)
        for program, _ in g.GAME_LAUNCHERS.values():
            self.assertFalse(files[program]['overwrite'])

    def test_kill_lights_requires_game_input_mode(self):
        path = 'SD/' + next(k for k in self.generator.OPTIONAL_LAUNCHERS if 'Kill the Lights' in k)
        def wrong_mode(files):
            files[path] = files[path].replace(b'index="1"', b'index="0"')
        asset, data = self.payload(wrong_mode)
        with self.assertRaisesRegex(RuntimeError, 'Launcher/program mismatch'):
            self.generator.build_database(asset, data, 'x/y', 1)


class PapriumGeneratorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.generator = load_generator("paprium")

    VERSION = "0.3.1"
    ARCHIVE_URL = (
        "https://github.com/thekoalakoa/Paprium_MiSTer/releases/download/"
        "v0.3.1/Paprium_MiSTer_0.3.1.zip"
    )
    MGL_REVISION = "d" * 40
    CORE = bytes(1_200_000)
    FIRMWARE = bytes(262_144)
    # The repository this entry tracked until it retired itself, named `final`
    # and archived read-only, and whose successor the repository owner accepted
    # on pull request #22. The tests below use it as the other repository: going
    # back to it, or to its dated-core releases, needs its own review.
    RETIRED_UPSTREAM = "MisterPezz82/Paprium_MegaDrive_MiSTer"

    def launcher(
        self,
        *,
        rbf: str = "_Console/Paprium",
        firmware: str = "/media/fat/games/Paprium/little_man_firmware.bin",
        index: str = "4",
        game_index: str = "1",
    ) -> bytes:
        """The shape of upstream's own launcher, comment included."""
        return (
            "<mistergamedescription>\n"
            f"    <rbf>{rbf}</rbf>\n"
            "    <!-- 0.3.0: load the Little-Man firmware first, then the game. -->\n"
            f'    <file delay="1" type="f" index="{index}" path="{firmware}"/>\n'
            f'    <file delay="1" type="f" index="{game_index}" '
            'path="/media/fat/games/Paprium/Paprium/Paprium.md"/>\n'
            "</mistergamedescription>\n"
        ).encode("utf-8")

    @staticmethod
    def shipped_launcher(*files: str) -> bytes:
        """This entry's launcher with the given load entries."""
        return (
            "<mistergamedescription>\n"
            "\t<rbf>_Custom Cores/Cores/Paprium</rbf>\n"
            "\t<setname>PapriumMD</setname>\n"
            + "".join(f"\t{file}\n" for file in files)
            + "</mistergamedescription>\n"
        ).encode("utf-8")

    def member(self, path: str, data: bytes = b"data"):
        return self.generator.ArchiveMember(archive_path=path, path=path, data=data)

    def release_members(self, *extra, exclude: str = ""):
        payload = {
            "_Console/Paprium.rbf": self.CORE,
            "_Console/Paprium.mgl": self.launcher(),
            "games/Paprium/little_man_firmware.bin": self.FIRMWARE,
        }
        return [
            self.member(path, data)
            for path, data in payload.items()
            if path != exclude
        ] + list(extra)

    @staticmethod
    def asset(name: str, url: str | None = None) -> dict[str, str]:
        return {
            "name": name,
            "browser_download_url": url or f"https://example.com/{name}",
        }

    def release(self) -> dict[str, object]:
        """A release shaped like thekoalakoa/Paprium_MiSTer v0.3.1."""
        return {
            "tag_name": "v0.3.1",
            "assets": [self.asset("Paprium_MiSTer_0.3.1.zip", self.ARCHIVE_URL)],
        }

    def archive(self, *, members=None) -> bytes:
        output = io.BytesIO()
        with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
            for member in self.release_members() if members is None else members:
                archive.writestr(member.path, member.data)
        return output.getvalue()

    def test_selects_the_one_versioned_bundle_of_the_release(self) -> None:
        """0.2.6 attached an unrelated cpu-mate-brain ZIP next to the bundle, so
        the bundle is picked by name and its version comes from that name."""
        release = self.release()
        release["assets"] = [
            self.asset("cpu-mate-brain_0.3.1.zip"),
            *release["assets"],
        ]

        asset, version = self.generator.release_asset(release)

        self.assertEqual("Paprium_MiSTer_0.3.1.zip", asset["name"])
        self.assertEqual("0.3.1", version)

    def test_rejects_a_release_without_exactly_one_bundle(self) -> None:
        for assets in (
            [],
            [self.asset("cpu-mate-brain_0.3.1.zip")],
            [
                self.asset("Paprium_MiSTer_0.3.1.zip", self.ARCHIVE_URL),
                self.asset("Paprium_MiSTer_0.3.2.zip"),
            ],
        ):
            with self.subTest(assets=[asset["name"] for asset in assets]):
                with self.assertRaisesRegex(RuntimeError, "exactly one"):
                    self.generator.release_asset(
                        {"tag_name": "v0.3.1", "assets": assets}
                    )

    def test_rejects_the_retired_projects_release_shapes(self) -> None:
        """Neither the retired project's V.08 (a dated core, a cue sheet and two
        launchers) nor its assetless retirement release can satisfy this entry,
        so a move back to it fails the generator instead of publishing."""
        for tag, names in (
            (
                "V.08",
                (
                    "MegaDrive_Paprium_20261013.rbf",
                    "MegaDrive_Paprium_V08.zip",
                    "paprium.cue",
                    "Paprium.mgl",
                    "Paprium_PCM.mgl",
                ),
            ),
            ("final", ()),
        ):
            with self.subTest(tag=tag):
                with self.assertRaisesRegex(RuntimeError, "exactly one"):
                    self.generator.release_asset(
                        {
                            "tag_name": tag,
                            "assets": [self.asset(name) for name in names],
                        }
                    )

    def test_rejects_a_bundle_url_from_another_release(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "does not belong to release"):
            self.generator.release_asset(
                {
                    "tag_name": "v0.3.2",
                    "assets": [
                        self.asset("Paprium_MiSTer_0.3.1.zip", self.ARCHIVE_URL)
                    ],
                }
            )

    def test_installs_the_core_and_firmware_into_this_entrys_folders(self) -> None:
        """The reviewed layout decision: the core keeps this entry's
        "_Custom Cores/Cores" folder instead of upstream's "_Console", the
        firmware lands in the games/PapriumMD folder the shipped launcher's
        setname opens, and upstream's own launcher is read but not installed."""
        selected = self.generator.selected_files(self.release_members())

        self.assertEqual(
            [
                ("_Custom Cores/Cores/Paprium.rbf", "_Console/Paprium.rbf"),
                (
                    "games/PapriumMD/little_man_firmware.bin",
                    "games/Paprium/little_man_firmware.bin",
                ),
            ],
            [(destination, member.path) for destination, member in selected],
        )

    def test_rejects_a_bundle_with_unexpected_files(self) -> None:
        for path in ("_Console/Paprium_alt.rbf", "README.md", "linux/user-startup.sh"):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "does not expect"):
                    self.generator.selected_files(
                        self.release_members(self.member(path))
                    )

    def test_rejects_a_bundle_missing_any_reviewed_file(self) -> None:
        for path in (
            "_Console/Paprium.rbf",
            "_Console/Paprium.mgl",
            "games/Paprium/little_man_firmware.bin",
        ):
            with self.subTest(path=path):
                with self.assertRaisesRegex(RuntimeError, "missing required files"):
                    self.generator.selected_files(self.release_members(exclude=path))

    def test_rejects_implausible_core_and_firmware_payloads(self) -> None:
        cases = {
            "_Console/Paprium.rbf": ("implausible RBF size", b"not a core"),
            "games/Paprium/little_man_firmware.bin": ("implausible size", b""),
        }
        for path, (message, data) in cases.items():
            with self.subTest(path=path):
                members = self.release_members(exclude=path)
                members.append(self.member(path, data))
                with self.assertRaisesRegex(RuntimeError, message):
                    self.generator.selected_files(members)

    def test_rejects_an_upstream_launcher_that_moved_the_payload(self) -> None:
        """Upstream's launcher is the structured statement of which member is
        the core and that the firmware is one of its load entries. A release
        that moves either fails for review instead of being guessed at."""
        cases = {
            "core": (dict(rbf="_Console/Paprium_v2"), "must launch"),
            "firmware": (
                dict(firmware="/media/fat/games/Paprium/firmware.bin"),
                "must load",
            ),
            "index": (dict(index="3"), "must load"),
            "game index": (dict(game_index="2"), "must load"),
        }
        for name, (overrides, message) in cases.items():
            with self.subTest(name=name):
                members = self.release_members(exclude="_Console/Paprium.mgl")
                members.append(
                    self.member("_Console/Paprium.mgl", self.launcher(**overrides))
                )
                with self.assertRaisesRegex(RuntimeError, message):
                    self.generator.selected_files(members)

    def test_rejects_an_upstream_launcher_that_is_not_an_mgl(self) -> None:
        for data in (b"Paprium 0.3.1\n", b"<mistergame><rbf>x</rbf></mistergame>"):
            with self.subTest(data=data):
                members = self.release_members(exclude="_Console/Paprium.mgl")
                members.append(self.member("_Console/Paprium.mgl", data))
                with self.assertRaisesRegex(
                    RuntimeError, "not a readable MGL|not a MiSTer launcher"
                ):
                    self.generator.selected_files(members)

    def test_the_shipped_launcher_follows_the_renamed_core(self) -> None:
        self.generator.validate_mgl(
            (ROOT / "paprium" / "PapriumMD.mgl").read_bytes()
        )

    def test_the_shipped_launcher_loads_the_firmware_and_then_the_game(self) -> None:
        """Like upstream's own launcher, it loads the installed firmware and then
        the game, so users no longer load the firmware from the OSD each time.
        The game path is relative, so MiSTer resolves it in the PapriumMD games
        folder on whichever drive holds it."""
        root = ElementTree.fromstring(
            (ROOT / "paprium" / "PapriumMD.mgl").read_text(encoding="utf-8")
        )

        self.assertEqual(
            [
                ("f", "4", "/media/fat/games/PapriumMD/little_man_firmware.bin"),
                ("f", "1", "Paprium.md"),
            ],
            [
                (file.get("type"), file.get("index"), file.get("path"))
                for file in root.findall("file")
            ],
        )
        self.assertEqual(
            "/media/fat/" + self.generator.FIRMWARE_PATH,
            self.generator.MGL_FIRMWARE_LOAD_PATH,
        )

    def test_rejects_a_launcher_that_does_not_load_the_firmware_then_the_game(self) -> None:
        firmware = (
            '<file delay="1" type="f" index="4" '
            'path="/media/fat/games/PapriumMD/little_man_firmware.bin"/>'
        )
        game = '<file delay="1" type="f" index="1" path="Paprium.md"/>'
        cases = {
            "no load entries": (),
            "firmware only": (firmware,),
            "game first": (game, firmware),
            "upstream firmware folder": (
                firmware.replace("games/PapriumMD/", "games/Paprium/"),
                game,
            ),
            "absolute game path": (
                firmware,
                game.replace('"Paprium.md"', '"/media/fat/games/PapriumMD/Paprium.md"'),
            ),
            "firmware index": (firmware.replace('index="4"', 'index="3"'), game),
            "mounted instead of loaded": (firmware, game.replace('type="f"', 'type="s"')),
        }
        for name, files in cases.items():
            with self.subTest(name=name):
                with self.assertRaisesRegex(RuntimeError, "must load"):
                    self.generator.validate_mgl(self.shipped_launcher(*files))

    def test_rejects_a_launcher_still_pointing_at_the_retired_core(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "must launch"):
            self.generator.validate_mgl(
                b"<mistergamedescription>\n"
                b"\t<rbf>_Custom Cores/Cores/MegaDrive_Paprium</rbf>\n"
                b"\t<setname>PapriumMD</setname>\n"
                b"</mistergamedescription>\n"
            )

    def test_rejects_a_launcher_that_renames_the_game_folder(self) -> None:
        """Following upstream's Paprium naming would move the ROM folder and
        the saves of every existing user, which this review decided against."""
        with self.assertRaisesRegex(RuntimeError, "reviewed PapriumMD setname"):
            self.generator.validate_mgl(
                b"<mistergamedescription>\n"
                b"\t<rbf>_Custom Cores/Cores/Paprium</rbf>\n"
                b"\t<setname>Paprium</setname>\n"
                b"</mistergamedescription>\n"
            )

    def test_follows_the_reviewed_successor_repository(self) -> None:
        """The retired repository named its successor in a retirement notice and
        in its description, both prose, so the generator failed closed until the
        repository owner accepted the move on pull request #22. The accepted
        repository is pinned here."""
        self.assertEqual("thekoalakoa/Paprium_MiSTer", self.generator.UPSTREAM)
        self.assertNotEqual(self.RETIRED_UPSTREAM, self.generator.UPSTREAM)

    def test_discovery_holds_the_reviewed_upstream_to_its_name(self) -> None:
        """Archiving left no redirect behind, so the identity check could not
        see this handover: the retired path still answered under its own name.
        Accepting the successor did not spend that gate -- it now pins the new
        repository, so the next rename or transfer fails before any asset is
        fetched."""

        def answer(repository: str) -> bytes:
            return json.dumps(
                {
                    "tag_name": "v0.3.1",
                    "url": f"https://api.github.com/repos/{repository}/releases/1",
                }
            ).encode("utf-8")

        with patch.object(
            db_helpers, "http_get_bytes", return_value=answer(self.generator.UPSTREAM)
        ):
            release = self.generator.github_latest_release(self.generator.UPSTREAM)
        self.assertEqual("v0.3.1", release["tag_name"])

        with patch.object(
            db_helpers, "http_get_bytes", return_value=answer(self.RETIRED_UPSTREAM)
        ):
            with self.assertRaisesRegex(RuntimeError, "renamed or transferred"):
                self.generator.github_latest_release(self.generator.UPSTREAM)

    def test_generates_the_database_from_the_release_bundle(self) -> None:
        archive = self.archive()
        mgl = (ROOT / "paprium" / "PapriumMD.mgl").read_bytes()

        def apply_tags(database, **_kwargs):
            database["tag_dictionary"] = {"paprium": 0}
            for descriptions in (database["files"], database["folders"]):
                for description in descriptions.values():
                    description["tags"] = [0]
            for entry in database["archives"].values():
                for key in ("files", "folders"):
                    for description in entry["summary_inline"][key].values():
                        description["tags"] = [0]

        with tempfile.TemporaryDirectory() as temporary_directory:
            output = Path(temporary_directory) / "paprium"
            with (
                patch(
                    "sys.argv",
                    [
                        "generate_db.py",
                        "--output", str(output),
                        "--repository", "theypsilon/MultiDatabases_MiSTer",
                        "--timestamp", "1",
                    ],
                ),
                patch.object(
                    self.generator, "github_latest_release", return_value=self.release()
                ),
                patch.object(
                    self.generator, "http_get_bytes", return_value=archive
                ),
                patch.object(
                    self.generator, "git_file_revision", return_value=self.MGL_REVISION
                ),
                patch("db_helpers.apply_standard_tags", side_effect=apply_tags),
            ):
                self.assertEqual(0, self.generator.main())

            database = json.loads((output / "db.json").read_bytes())

        self.assertEqual("MultiDatabases/paprium", database["db_id"])
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            "db/paprium/db.json",
            database["db_url"],
        )

        self.assertEqual(["_Custom Cores/PapriumMD.mgl"], list(database["files"]))
        launcher = database["files"]["_Custom Cores/PapriumMD.mgl"]
        self.assertEqual(
            "https://raw.githubusercontent.com/theypsilon/MultiDatabases_MiSTer/"
            f"{self.MGL_REVISION}/paprium/PapriumMD.mgl",
            launcher["url"],
        )
        self.assertEqual(hashlib.md5(mgl).hexdigest(), launcher["hash"])

        entry = database["archives"]["release"]
        self.assertEqual(self.ARCHIVE_URL, entry["archive_file"]["url"])
        self.assertEqual(hashlib.md5(archive).hexdigest(), entry["archive_file"]["hash"])
        self.assertEqual("Installing Paprium for MiSTer 0.3.1", entry["description"])

        files = entry["summary_inline"]["files"]
        self.assertEqual(
            [
                "_Custom Cores/Cores/Paprium.rbf",
                "games/PapriumMD/little_man_firmware.bin",
            ],
            list(files),
        )
        core = files["_Custom Cores/Cores/Paprium.rbf"]
        self.assertEqual("_Console/Paprium.rbf", core["arc_at"])
        self.assertEqual(hashlib.md5(self.CORE).hexdigest(), core["hash"])
        self.assertTrue(core["reboot"])
        firmware = files["games/PapriumMD/little_man_firmware.bin"]
        self.assertEqual("games/Paprium/little_man_firmware.bin", firmware["arc_at"])
        self.assertEqual(hashlib.md5(self.FIRMWARE).hexdigest(), firmware["hash"])
        self.assertNotIn("reboot", firmware)
        self.assertEqual(
            ["_Custom Cores", "_Custom Cores/Cores", "games", "games/PapriumMD"],
            list(entry["summary_inline"]["folders"]),
        )

    def test_an_mgl_inconsistent_with_the_installed_core_fails_the_generator(
        self,
    ) -> None:
        with (
            patch("sys.argv", ["generate_db.py"]),
            patch.object(
                self.generator, "github_latest_release", return_value=self.release()
            ),
            patch.object(self.generator, "http_get_bytes", return_value=self.archive()),
            patch.object(self.generator, "git_file_revision", side_effect=AssertionError),
            patch.object(self.generator, "MGL_RBF", "_Custom Cores/Cores/MegaDrive_Paprium"),
        ):
            with self.assertRaisesRegex(RuntimeError, "must launch"):
                self.generator.main()


if __name__ == "__main__":
    unittest.main()
