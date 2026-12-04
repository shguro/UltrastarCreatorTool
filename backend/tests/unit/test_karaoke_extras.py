from dataclasses import asdict, replace

import pytest

from services.karaoke_extras import (
    DEFAULT_EXTRAS, chapter_file, describe_phrases, load_presets, preset_options, save_presets,
    select_preview_start, subtitle_file, validate_annotations, video_background, video_extras,
)
from services.karaoke_video import DEFAULT_LOOK, _presentation_events, build_subtitles, chart_tracks
from services.song_export import ExportTargetError


CHART = """#BPM:300
#GAP:4000
: 0 6 54 One\x20
: 6 6 59 two\x20
: 12 6 64 three
- 20
: 22 6 61 Short\x20
: 28 8 64 verse
- 40
: 190 6 62 Back\x20
: 197 8 68 again
E
"""


def test_video_only_marks_keep_their_identity_after_retiming():
    original = describe_phrases(chart_tracks(CHART))
    changed = describe_phrases(chart_tracks(CHART.replace("#GAP:4000", "#GAP:5000")))
    first = original[0]["id"]
    assert first == changed[0]["id"]
    assert changed[0]["start"] == original[0]["start"] + 1
    annotations = validate_annotations({first: {"breaks": [2, 1, 2], "section": "chorus"}}, original, {})
    assert annotations[first]["breaks"] == [1, 2]
    with pytest.raises(ExportTargetError):
        validate_annotations({first: {"breaks": [3]}}, original, {})
    assert original[0]["text"] == "One two three"


def test_manual_rows_chorus_pitch_guide_and_line_slide():
    [timings] = chart_tracks(CHART)
    normal = build_subtitles(timings, "", "", 18)
    extras = replace(DEFAULT_EXTRAS, slide=True, section_style=True, pitch_guide=True)
    advanced = build_subtitles(timings, "", "", 18, extras=extras,
                               annotations=[{"breaks": [2], "section": "chorus"}, {}, {"section": "verse"}])
    assert advanced.count(",Current,,") == normal.count(",Current,,") + 1
    assert r"\move(960," in advanced
    assert r"\fad(0,240)" in advanced
    assert "●" in advanced
    assert r"\1c&H" in advanced


def test_pause_markers_skip_duet_overlap_and_export_chapters():
    phrases = describe_phrases(chart_tracks(CHART))
    extras = replace(DEFAULT_EXTRAS, countdown=True, pause="progress", pause_seconds=5)
    annotations = {phrases[-1]["id"]: {"section": "instrumental", "label": "Guitar solo"}}
    subtitles = _presentation_events(phrases, annotations, "Song", "Artist", DEFAULT_LOOK, extras, 100, 1600, 1700)
    assert "Guitar solo" in subtitles
    assert r"\clip(" in subtitles
    assert "●●●" in subtitles
    overlapping = [*phrases, dict(phrases[1], lane=1, start=4.5, end=13.0)]
    duet = _presentation_events(overlapping, annotations, "", "", DEFAULT_LOOK, extras, 0, 1600, 1600)
    assert "Guitar solo" not in duet
    assert chapter_file(phrases, annotations, 20) == "00:00 Intro\n00:13 Guitar solo\n"
    captions = subtitle_file(overlapping, 20, ["Ada", "Sam"])
    assert "Ada: One two three\nSam: Short verse" in captions
    assert "00:00:04,500 --> " in captions


def test_intro_digits_count_to_the_song_onset_and_share_the_count_in_size():
    phrases = [{"start": 8.4, "end": 9.0, "id": "first"}]
    extras = replace(DEFAULT_EXTRAS, countdown=True, countdown_size=106)
    events = _presentation_events(phrases, {}, "Song", "Artist", DEFAULT_LOOK, extras, 540, 1000, 1000)
    digits = [line for line in events.splitlines() if ",Title,," in line and line[-1].isdigit()]
    assert digits[0].startswith("Dialogue: 0,0:00:00.00,0:00:00.40") and digits[0].endswith("9")
    assert digits[-1].startswith("Dialogue: 0,0:00:04.40,0:00:05.40") and digits[-1].endswith("4")
    assert all(r"\fs106" in line for line in digits)
    assert any(line.startswith("Dialogue: 0,0:00:05.40,0:00:06.40") and r"\fs106" in line and line.endswith("●●●")
               for line in events.splitlines())
    disabled = _presentation_events(phrases, {}, "Song", "Artist", DEFAULT_LOOK,
                                    replace(extras, title_countdown=False), 540, 1000, 1000)
    assert all(line not in disabled for line in digits)
    assert "●●●" in disabled
    numeric_only = _presentation_events(phrases, {}, "Song", "Artist", DEFAULT_LOOK,
                                        replace(extras, countdown=False), 680, 1000, 1000)
    assert any(line.startswith("Dialogue: 0,0:00:07.40,0:00:08.40") and line.endswith("1")
               for line in numeric_only.splitlines())


def test_preset_keeps_portable_choices_and_round_trips(tmp_path):
    settings = preset_options({"highlight": "pitch", "mix": "original", "palette": "rock",
                               "extras": {"brand": "Studio", "outro_seconds": 2, "intro_cover": True},
                               "variants": ["manual"], "attachments": ["thumbnail", "chapters"],
                               "preview_at": 25, "annotations": {"song-specific": True}})
    path = tmp_path / "presets.json"
    assert load_presets(path) == {}
    save_presets(path, {"key": {"name": "Rock & Pop", "options": settings}})
    entries = load_presets(path)
    assert entries["key"]["options"] == settings
    assert settings["variants"] == ["manual"]
    assert "annotations" not in settings and "preview_at" not in settings
    assert settings["extras"]["intro_cover"]
    assert asdict(video_extras({})) == asdict(DEFAULT_EXTRAS)
    with pytest.raises(ExportTargetError):
        preset_options({**settings, "extras": {"logo": "data:image/png;base64,abc"}})


def test_preview_start_clamps_to_audio_and_gradient_darkens_its_center():
    assert select_preview_start(None, 1, 10) == 1
    assert select_preview_start(2.237, 1, 10) == 2.24
    assert select_preview_start(12, 1, 10) == 9
    with pytest.raises(ExportTargetError):
        select_preview_start(-1, 1, 10)
    image = video_background(None, (96, 54), "#ffffff", replace(DEFAULT_EXTRAS, gradient=True), "center")
    assert image.getpixel((40, 28))[0] < image.getpixel((40, 3))[0]
