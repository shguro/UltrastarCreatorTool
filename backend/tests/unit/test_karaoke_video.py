import subprocess

import pytest

from services.karaoke_video import build_subtitles, chart_tracks, render_video
from services.song_export import ExportTargetError


def syllable(text, start, end, line=0):
    return {"syllable": text, "start": start, "end": end, "line_index": line}


def test_lyrics_use_absolute_song_time_and_preserve_spaces_between_words():
    timings = [
        syllable("Sing ", 2.0, 2.3),
        syllable("a", 2.5, 2.8),
        syllable("long ", 2.8, 3.2),
        syllable("Nächste Zeile ", 4.0, 4.5, line=1),
    ]
    events = build_subtitles(timings, "Song", "Artist", 6).splitlines()
    assert "Dialogue: 0,0:00:00.00,0:00:00.40,Title,,0,0,0,,Song" in events
    assert r"Dialogue: 0,0:00:00.40,0:00:03.65,Current,,0,0,0,,{\kt160\kf30}Sing {\kt210\kf30}a{\kt240\kf40}long" in events
    assert "Dialogue: 0,0:00:00.40,0:00:03.65,Next,,0,0,0,,Nächste Zeile" in events
    assert r"Dialogue: 0,0:00:03.65,0:00:04.95,Current,,0,0,0,,{\kt35\kf50}Nächste Zeile" in events


def test_overlapping_lines_switch_at_the_next_onset_and_end_with_the_audio():
    timings = [syllable("Hi ", 1.0, 2.2), syllable("there ", 2.0, 4.5, line=1)]
    events = build_subtitles(timings, "", "", 3).splitlines()
    assert r"Dialogue: 0,0:00:00.00,0:00:02.00,Current,,0,0,0,,{\kt100\kf100}Hi" in events
    assert r"Dialogue: 0,0:00:02.00,0:00:03.00,Current,,0,0,0,,{\kt0\kf100}there" in events


def test_saved_chart_controls_timings_lines_word_boundaries_and_melismas():
    chart = "#BPM:300,0\r\n#GAP:1000\r\n: -4 5 60 Hel\r\n: 2 4 60 lo\r\n: 6 4 62 ~ \r\nG 14 3 62 world\r\n- 19\r\nF 20 5 62 Again\r\nE"
    [track] = chart_tracks(chart)
    assert [row["syllable"] for row in track] == ["Hel", "lo ", "world", "Again"]
    assert [row["start"] for row in track] == pytest.approx([0.8, 1.1, 1.7, 2])
    assert [row["end"] for row in track] == pytest.approx([1.05, 1.5, 1.85, 2.25])
    assert [row["line_index"] for row in track] == [0, 0, 0, 1]


def test_duet_phrases_use_each_singers_saved_track_and_copy_a_legacy_shared_track():
    chart = "#BPM:300\nP1\n: 0 5 60 First\nP2\n: 2 5 60 Second\nP3\n: 20 5 60 Together\nE"
    first, second = chart_tracks(chart)
    assert [row["syllable"] for row in first] == ["First", "Together"]
    assert [row["syllable"] for row in second] == ["Second", "Together"]


def test_word_highlighting_uses_one_onset_per_word_including_leading_space():
    timings = [syllable("hel", 1, 1.4), syllable("lo", 1.4, 1.6), syllable(" world", 2, 2.8)]
    subtitles = build_subtitles(timings, "", "", 3, "words")
    assert r"{\kt100\k60}hello{\kt200\k80} world" in subtitles


def test_dot_moves_to_the_word_at_its_onset():
    timings = [syllable("hello ", 1, 1.6), syllable("world", 2, 2.8)]
    subtitles = build_subtitles(timings, "", "", 3, "dot")
    first, second = [line for line in subtitles.splitlines() if "●" in line]
    assert "0:00:01.00,0:00:02.00" in first
    assert "0:00:02.00,0:00:03.00" in second
    assert first.split(r"\move(")[1].split(",")[0] != second.split(r"\move(")[1].split(",")[0]


def test_dot_follows_right_to_left_lyrics_in_reading_order():
    timings = [syllable("שלום ", 1, 1.6), syllable("עולם", 2, 2.8)]
    subtitles = build_subtitles(timings, "", "", 3, "dot")
    positions = [int(line.split(r"\move(")[1].split(",")[0]) for line in subtitles.splitlines() if "●" in line]
    assert positions[0] > positions[1]


def test_lyric_text_cannot_insert_ass_tags_or_events():
    timings = [syllable(r"{\pos(5,5)}\N" + "\nSecond", 0, 1)]
    events = build_subtitles(timings, "", "", 2).splitlines()
    dialogue = [line for line in events if line.startswith("Dialogue:")]
    assert len(dialogue) == 1
    assert r"\{" in dialogue[0]
    assert "\\\u2060N Second" in dialogue[0]


def test_timings_outside_the_audio_are_rejected():
    with pytest.raises(ExportTargetError, match="No lyric timings"):
        build_subtitles([syllable("Late", 5, 6)], "", "", 3)


def test_failed_encode_keeps_the_previous_video_and_cleans_up(tmp_path, monkeypatch):
    output = tmp_path / "karaoke.mp4"
    output.write_bytes(b"previous")

    def failed_encode(command, **kwargs):
        assert kwargs["cwd"].joinpath("lyrics.ass").read_text(encoding="utf-8") == "lyrics"
        return subprocess.CompletedProcess(command, 1, b"", b"No such filter: 'ass'")

    monkeypatch.setattr(subprocess, "run", failed_encode)
    with pytest.raises(ExportTargetError, match="libass"):
        render_video("ffmpeg", "instrumental.wav", "lyrics", output, 3)
    assert output.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [output]
