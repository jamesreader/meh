from mehd import tracks as tr


def sub(id, lang="en", forced=False, plex_id=None):
    return {"id": id, "label": f"s{id}", "language": lang, "forced": forced, "external": False,
            "selected": False, "plex_id": plex_id}


def test_subtitles_default_on():
    # Plex's remembered choice wins
    subs = [sub(1, forced=True, plex_id=4), sub(2, plex_id=5), sub(3, plex_id=6)]
    assert tr.pick_subtitle(subs, plex_selected=6)["id"] == 3
    # ...unless it's forced-only and a full English track exists
    assert tr.pick_subtitle(subs, plex_selected=4)["id"] == 2
    # nothing selected in Plex: still on, full English first
    assert tr.pick_subtitle(subs)["id"] == 2
    # only forced English: take it
    assert tr.pick_subtitle([sub(1, "fr"), sub(2, forced=True)])["id"] == 2
    # no English at all: any full track beats nothing
    assert tr.pick_subtitle([sub(1, "fr", forced=True), sub(2, "de")])["id"] == 2
    assert tr.pick_subtitle([sub(1, "fr", forced=True)])["id"] == 1
    assert tr.pick_subtitle([]) is None


def test_language_codes():
    assert tr.lang2("eng") == "en" and tr.lang2("en-US") == "en" and tr.lang2(None) is None


def test_merge_labels_from_plex():
    from mehd.plex.client import normalize_detail
    from .conftest import GT_DETAIL, GT_TRACKS

    streams = normalize_detail(GT_DETAIL)
    streams = streams["audio_tracks"] + streams["subtitle_tracks"]
    tracks = GT_TRACKS + [{"id": 3, "type": "sub", "external": True, "lang": "eng",
                           "external-filename": "http://x/library/streams/6?X-Plex-Token=t"},
                          {"id": 4, "type": "sub", "lang": "ger", "codec": "ass", "title": "Signs"}]
    m = tr.merge(tracks, streams)
    assert [a["label"] for a in m["audio"]] == ["English (EAC3 5.1)", "Español (AC3 5.1)"]
    assert [(s["label"], s["plex_id"]) for s in m["subtitle"]] == [
        ("English Forced (SRT)", 4), ("English (SRT)", 5), ("English SDH (SRT External)", 6), ("Signs · ASS", None)]
    assert m["subtitle"][3]["language"] == "de"
    assert tr.pick_audio(m["audio"], plex_selected=3)["id"] == 2
    assert tr.pick_audio(m["audio"], None) is None
