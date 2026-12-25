from __future__ import annotations

import unittest
from pathlib import Path

from backend.folder_classifier import FolderRole, classify_single_folder_role
from backend.folder_parser import parse_folder_metadata


class TestFolderParser(unittest.TestCase):
    def test_catalog_prefix_parentheses_and_brackets(self) -> None:
        m1 = parse_folder_metadata(
            Path("(GLR001) L.T.J. Bukem - Demons Theme"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m1.catalog_id, "GLR001")
        self.assertEqual(m1.artist, "L.T.J. Bukem")
        self.assertEqual(m1.album, "Demons Theme")

        m2 = parse_folder_metadata(
            Path("(GLR035) - PFM - One & Only"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m2.catalog_id, "GLR035")
        self.assertEqual(m2.artist, "PFM")
        self.assertEqual(m2.album, "One & Only")

        m3 = parse_folder_metadata(
            Path("[GLR047] Nu Moon \u2013 Dark Matter - Sakhmet [VINYL-FLAC]"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m3.catalog_id, "GLR047")
        self.assertEqual(m3.artist, "Nu Moon")
        self.assertEqual(m3.album, "Dark Matter - Sakhmet")

        m4 = parse_folder_metadata(
            Path("[GLRMA004] Various - Logical Progression [CD-FLAC 1996]"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m4.catalog_id, "GLRMA004")
        self.assertEqual(m4.artist, "Various")
        self.assertEqual(m4.album, "Logical Progression")

        m5 = parse_folder_metadata(
            Path("[AG 001] Artemis - Desideradi [WEB-FLAC]"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m5.catalog_id, "AG 001")
        self.assertEqual(m5.artist, "Artemis")
        self.assertEqual(m5.album, "Desideradi")

        m6 = parse_folder_metadata(
            Path("HDTT1234 Fritz Reiner - Scheherazade-DSF-2822k-1b"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m6.catalog_id, "HDTT1234")
        self.assertEqual(m6.artist, "Fritz Reiner")
        self.assertEqual(m6.album, "Scheherazade")

    def test_leading_release_dates_and_format_suffixes(self) -> None:
        m1 = parse_folder_metadata(
            Path("1977.12.06 - James Williams - Focus (Remastered 2010) [FLAC]"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m1.year, 1977)
        self.assertEqual(m1.artist, "James Williams")
        self.assertEqual(m1.album, "Focus")

        m2 = parse_folder_metadata(
            Path("Beck/2005-03-29 - Guero (DVD-A 5.1)"),
            FolderRole.ALBUM_ROOT,
            parent_role=FolderRole.ARTIST_CONTAINER,
        )
        self.assertEqual(m2.year, 2005)
        self.assertEqual(m2.artist, "Beck")
        self.assertEqual(m2.album, "Guero")

        m3 = parse_folder_metadata(
            Path("2005-03-29 - Guero (DVD-A 5.1)"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m3.year, 2005)
        self.assertIsNone(m3.artist)
        self.assertEqual(m3.album, "Guero")

        m4 = parse_folder_metadata(
            Path("1969 - Bridget St. John - Ask Me No Questions (AIRAC-1102)"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m4.year, 1969)
        self.assertEqual(m4.artist, "Bridget St. John")
        self.assertEqual(m4.album, "Ask Me No Questions")

        m5 = parse_folder_metadata(
            Path("Miles Davis - Kind of Blue HDTracks 24-192"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m5.artist, "Miles Davis")
        self.assertEqual(m5.album, "Kind of Blue")

    def test_band_names_with_commas_ampersands_and_zero_width(self) -> None:
        m1 = parse_folder_metadata(
            Path("Speed, Glue & Shinki - Eve"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m1.artist, "Speed, Glue & Shinki")
        self.assertEqual(m1.album, "Eve")

        m2 = parse_folder_metadata(
            Path("Bukem & The Peshay \u2014 19.5\u200e [24-96]"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m2.artist, "Bukem & The Peshay")
        self.assertEqual(m2.album, "19.5")

        m3 = parse_folder_metadata(
            Path("Aquarius & Tayla - Bringing Me Down"),
            FolderRole.ALBUM_ROOT,
        )
        self.assertEqual(m3.artist, "Aquarius & Tayla")
        self.assertEqual(m3.album, "Bringing Me Down")

    def test_box_set_root_and_disc_subfolder_inheritance(self) -> None:
        role = classify_single_folder_role(
            "Bill Evans - Complete Riverside Recordings",
            child_roles=[FolderRole.DISC_SUBFOLDER, FolderRole.DISC_SUBFOLDER],
        )
        self.assertEqual(role, FolderRole.BOX_SET_ROOT)

        box_meta = parse_folder_metadata(
            Path("Bill Evans - Complete Riverside Recordings"),
            FolderRole.BOX_SET_ROOT,
        )
        self.assertEqual(box_meta.artist, "Bill Evans")
        self.assertEqual(box_meta.album, "Complete Riverside Recordings")

        disc_meta = parse_folder_metadata(
            Path("Bill Evans - Complete Riverside Recordings/Disc 02"),
            FolderRole.DISC_SUBFOLDER,
            parent_role=FolderRole.BOX_SET_ROOT,
            parent_meta=box_meta,
        )
        self.assertEqual(disc_meta.artist, "Bill Evans")
        self.assertEqual(disc_meta.album, "Complete Riverside Recordings")
        self.assertEqual(disc_meta.disc_no, 2)

    def test_parent_artist_container_reconciliation(self) -> None:
        parent_meta = parse_folder_metadata(
            Path("John Coltrane"),
            FolderRole.ARTIST_CONTAINER,
        )
        child_meta = parse_folder_metadata(
            Path("John Coltrane/A Love Supreme (1965) (SACD ISO)"),
            FolderRole.ALBUM_ROOT,
            parent_role=FolderRole.ARTIST_CONTAINER,
            parent_meta=parent_meta,
        )
        self.assertEqual(child_meta.artist, "John Coltrane")
        self.assertEqual(child_meta.album, "A Love Supreme")
        self.assertEqual(child_meta.year, 1965)

        # Various Artists parent must NOT force artist override on self-titled split/album
        va_child = parse_folder_metadata(
            Path("Various Artists/Logical Progression"),
            FolderRole.ALBUM_ROOT,
            parent_role=FolderRole.ARTIST_CONTAINER,
        )
        self.assertIsNone(va_child.artist)
        self.assertEqual(va_child.album, "Logical Progression")


if __name__ == "__main__":
    unittest.main()
