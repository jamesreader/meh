from mehd.quality import assess, from_arr, from_name


def test_cinema_copies_by_their_release_words():
    # real file names from James's Radarr, 2026-12-19
    assert from_name("It.Ends.with.Us.2024.1080p.Cam.Dual.Audio.Multi.Subs.X264.COLLECTiVE.mkv") == "Cam"
    assert from_name("Here.2024.720p.HDCAM-C1NEM4.mp4") == "Cam"
    assert from_name("Sonic.the.Hedgehog.3.2024.V2.720p.TS-C1NEM4.mp4") == "Telesync"
    assert from_name("Thunderbolts.2025.1080p.HDTS.x264-RGB.mkv") == "Telesync"
    assert from_name("Avatar Fire and Ash (2025) 1080p TELESYNC H264-SyncUP NL SUBS.mkv") == "Telesync"
    assert from_name("A.Minecraft.Movie.2025.1080p.Workprint.HD.director.cut.x264.ENG.YG.mkv") == "Workprint"
    assert from_name("Some.Movie.2019.DVDSCR.XviD.avi") == "Screener"
    # the words before the year are the title: "Cam" and "TS" there are films, not copies
    assert from_name("Cam (2018) WEBDL-1080p.mkv") is None
    assert from_name("TC 2000 (1993) Bluray-1080p.mkv") is None
    assert from_name("Dune Part Two (2024).mp4") is None  # renamed by Radarr: only Radarr knows
    assert from_name("Homestead.S01E04.HDTV.x264.mkv") is None
    assert from_name(None) is None


def test_radarr_knows_a_renamed_cam_but_not_the_resolution():
    assert from_arr({"name": "TELESYNC", "source": "telesync", "resolution": 0}) == "Telesync"
    assert from_arr({"name": "DVDSCR", "source": "dvd", "resolution": 480}) == "Screener"
    assert from_arr({"name": "Bluray-576p", "source": "bluray", "resolution": 576}) is None
    renamed = {"resolution": "1080p", "file": "Dune Part Two (2024).mp4"}
    assert assess(renamed, {"name": "TELESYNC", "source": "telesync"}) == {"kind": "cinema", "label": "Telesync"}
    # Radarr calls this 2160p WEB file "Bluray-576p": Plex's look at the file wins
    assert assess({"resolution": "4K", "file": "Die.Hard.With.a.Vengeance.1995.HDR.2160p.WEB.H265-SLOT.mkv"},
                  {"name": "Bluray-576p", "source": "bluray", "resolution": 576}) is None


def test_sd_copies_and_good_ones():
    assert assess({"resolution": "480p", "file": "Sling Blade (1996) Bluray-480p.avi"}) == {"kind": "sd", "label": "480p"}
    assert assess({"resolution": "SD"}) == {"kind": "sd", "label": "SD"}
    assert assess({"resolution": "720p", "file": "x.2001.720p.mkv"}) is None
    assert assess(None) is None
