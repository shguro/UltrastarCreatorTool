import os
import re
import subprocess

import pytest
from PIL import Image

from services.karaoke_video import (
    AudioMix, _audio_args, available_mixes, build_subtitles, chart_tracks, color_presets, preset_look,
    recommended_palette, render_video, select_layout, select_look, select_mix,
)
from services.song_export import ExportTargetError


def syllable(text, start, end, line=0):
    return {"syllable": text, "start": start, "end": end, "line_index": line}


def test_bundle_reuses_the_encoded_picture_only_for_equal_durations(tmp_path, monkeypatch):
    from pathlib import Path
    from zipfile import ZipFile
    import librosa
    from services import karaoke_video as video

    durations = {"original.wav": 5, "backing.wav": 5, "short.wav": 4}
    mixes = {name.split(".")[0]: AudioMix(name) for name in durations}
    monkeypatch.setattr(librosa, "get_duration", lambda *, path: durations[path])
    encoded = []

    def render(ffmpeg, mix, content, title, artist, highlight, background, output, **kwargs):
        encoded.append(mix.backing)
        output.write_bytes(mix.backing.encode())

    def remix(command, **kwargs):
        assert command[command.index("-c:v") + 1] == "copy"
        assert Path(command[command.index("-i") + 1]).read_bytes() == b"original.wav"
        assert os.path.abspath("backing.wav") in command
        assert "1:a:0" in command
        Path(command[-1]).write_bytes(b"remixed")

    monkeypatch.setattr(video, "create_karaoke_video", render)
    monkeypatch.setattr(subprocess, "run", remix)
    chart = "#BPM:300\n#GAP:0\n: 0 4 60 Test\nE"
    archive = tmp_path / "package.zip"
    video.create_karaoke_bundle("ffmpeg", mixes, chart, "Song", "", "fill", None, tmp_path / "song.mp4",
                                archive, "Song", [], look=video.DEFAULT_LOOK, layout=video.DEFAULT_LAYOUT,
                                extras=video.DEFAULT_EXTRAS, annotations={}, singer_names=[])
    assert encoded == ["original.wav", "short.wav"]
    with ZipFile(archive) as bundle:
        assert bundle.read("Song - Karaoke (backing).mp4") == b"remixed"
        assert bundle.read("Song - Karaoke (short).mp4") == b"short.wav"


def test_lyrics_use_absolute_song_time_and_preserve_spaces_between_words():
    timings = [
        syllable("Sing ", 2.0, 2.3),
        syllable("a", 2.5, 2.8),
        syllable("long ", 2.8, 3.2),
        syllable("Nächste Zeile ", 4.0, 4.5, line=1),
    ]
    events = build_subtitles(timings, "Song", "Artist", 6).splitlines()
    assert "Dialogue: 0,0:00:00.00,0:00:00.40,Title,,0,0,0,,Song" in events
    assert any(line.startswith("Dialogue: 0,0:00:00.40,0:00:03.65,Current")
               and line.endswith(r"{\kt160\kf30}Sing {\kt210\kf30}a{\kt240\kf40}long") for line in events)
    assert any(line.startswith("Dialogue: 0,0:00:01.00,0:00:03.65,Next")
               and line.endswith("Nächste Zeile") and r"\pos(960,624)" in line for line in events)
    assert any(line.startswith("Dialogue: 0,0:00:03.65,0:00:04.95,Current")
               and line.endswith(r"{\kt35\kf50}Nächste Zeile") for line in events)


def test_overlapping_lines_switch_at_the_next_onset_and_end_with_the_audio():
    timings = [syllable("Hi ", 1.0, 2.2), syllable("there ", 2.0, 4.5, line=1)]
    events = build_subtitles(timings, "", "", 3).splitlines()
    assert any(line.startswith("Dialogue: 0,0:00:00.00,0:00:02.00,Current")
               and line.endswith(r"{\kt100\kf100}Hi") for line in events)
    assert any(line.startswith("Dialogue: 0,0:00:02.00,0:00:03.00,Current")
               and line.endswith(r"{\kt0\kf100}there") for line in events)


def test_layout_moves_the_lyrics_and_controls_when_the_next_line_appears():
    timings = [syllable("First ", 2, 4), syllable("Next", 4, 5, line=1)]
    layout = select_layout({"position": "lower", "text_size": 125, "line_gap": 40, "next_line": "always"})
    events = build_subtitles(timings, "", "", 6, layout=layout).splitlines()
    current = next(line for line in events if ",Current,," in line and line.endswith("First"))
    upcoming = next(line for line in events if ",Next,," in line)
    assert r"\pos(960,755)" in current and r"\fs105" in current
    assert upcoming.startswith("Dialogue: 0,0:00:00.40")
    assert r"\pos(960,883)" in upcoming
    hidden = build_subtitles(timings, "", "", 6, layout=select_layout({"next_line": "off"}))
    assert ",Next,," not in hidden
    with pytest.raises(ExportTargetError, match="long lyrics can wrap"):
        select_layout({"wrap_lyrics": 1})


def test_long_phrases_wrap_at_word_boundaries_and_keep_the_same_syllable_times():
    timings = [syllable("Karaoke ", 1 + index / 4, 1 + (index + 1) / 4) for index in range(10)]
    timed = build_subtitles(timings, "", "", 6)
    rows = [line for line in timed.splitlines() if ",Current,," in line]
    assert 2 <= len(rows) <= 3
    assert all(line.endswith("Karaoke") for line in rows)
    assert sum(line.count("Karaoke") for line in rows) == 10
    starts = [int(value) for line in rows for value in re.findall(r"\\kt(\d+)\\kf25", line)]
    assert starts == list(range(100, 326, 25))
    no_wrap = build_subtitles(timings, "", "", 6, layout=select_layout({"wrap_lyrics": False}))
    assert len([line for line in no_wrap.splitlines() if ",Current,," in line]) == 1


def test_bouncing_dot_moves_to_words_on_the_wrapped_row():
    timings = [syllable("Karaoke ", 1 + index / 4, 1 + (index + 1) / 4) for index in range(10)]
    events = build_subtitles(timings, "", "", 6, "dot").splitlines()
    dots = [line for line in events if line.endswith("●")]
    positions = [int(match.group(1)) for line in dots if (match := re.search(r"\\pos\(\d+,(\d+)\)", line))]
    assert len(positions) == 10
    assert positions[-1] > positions[0]
    assert any(r"\move(" in line for line in dots)


def test_word_spacing_adjusts_lyrics_and_marker_landings_without_retiming():
    timings = [syllable("First ", 2, 2.5), syllable(" second", 2.5, 3),
               syllable("Next line", 4, 5, line=1)]

    def render(spacing, mode):
        layout = select_layout({"word_spacing": spacing})
        return build_subtitles(timings, "", "", 6, mode, layout=layout)

    for mode in ("syllables", "words"):
        narrow = render(40, mode)
        wide = render(180, mode)
        assert wide == narrow.replace(r"\fscx40", r"\fscx180")
        assert r"First{\fscx40}\h{\fscx100}" in narrow and r"Next{\fscx40}\h{\fscx100}line" in narrow

    def distance(spacing):
        points = re.findall(r"\\pos\((\d+),\d+\).*●", render(spacing, "dot"))
        return int(points[1]) - int(points[0])

    assert distance(40) < distance(100) < distance(180)
    with pytest.raises(ExportTargetError, match="Word spacing"):
        select_layout({"word_spacing": 0})


def test_full_phrase_visibility_can_be_limited_to_the_sung_row():
    timings = [syllable("Karaoke ", 1 + index / 4, 1 + (index + 1) / 4) for index in range(10)]
    full = build_subtitles(timings, "", "", 6).splitlines()
    sung = build_subtitles(timings, "", "", 6, layout=select_layout({"keep_phrase_visible": False})).splitlines()
    full_rows = [line.split(",")[1:3] for line in full if ",Current,," in line]
    sung_rows = [line.split(",")[1:3] for line in sung if ",Current,," in line]
    assert len(full_rows) == len(sung_rows) >= 2
    assert all(row == full_rows[0] for row in full_rows)
    assert sung_rows[0][1] == sung_rows[1][0]
    assert sung_rows[-1][1] == full_rows[0][1]


def test_ball_targets_syllable_centers_without_changing_the_visible_phrase():
    timings = [syllable("Hel", 1, 1.3), syllable("lo ", 1.3, 1.6), syllable("world", 2, 2.8)]
    syllables = build_subtitles(timings, "", "", 3, "pitch").splitlines()
    words = build_subtitles(timings, "", "", 3, "pitch", layout=select_layout({"marker_target": "words"})).splitlines()

    def landings(events):
        return [int(match.group(1)) for line in events if r"\p1}m 0 16 b" in line
                and (match := re.search(r"\\pos\((\d+),\d+\)", line))]

    syllable_x, word_x = landings(syllables), landings(words)
    assert len(syllable_x) == 3 and len(word_x) == 2
    assert syllable_x[0] < word_x[0] < syllable_x[1] < syllable_x[2]
    assert [line for line in syllables if r"\kf" in line] == [line for line in words if r"\kf" in line]


def test_marker_can_fade_cut_or_jump_between_phrases():
    timings = [syllable("One ", 1, 1.3), syllable("two", 1.4, 1.9),
               syllable("Three ", 2, 2.3, line=1), syllable("four", 2.4, 2.8, line=1)]

    def transitions(mode):
        rendered = build_subtitles(timings, "", "", 4, "dot", layout=select_layout({"marker_transition": mode}))
        markers = [line for line in rendered.splitlines() if line.endswith("●")]
        return sum(r"\move" in line for line in markers), any(r"\fad" in line for line in markers)

    assert transitions("fade") == (8, True)
    assert transitions("cut") == (8, False)
    assert transitions("arc") == (12, False)


def test_saved_chart_controls_timings_lines_word_boundaries_and_melismas():
    chart = "#BPM:300,0\r\n#GAP:1000\r\n: -4 5 60 Hel\r\n: 2 4 60 lo\r\n: 6 4 62 ~ \r\nG 14 3 62 world\r\n- 19\r\nF 20 5 62 Again\r\nE"
    [track] = chart_tracks(chart)
    assert [row["syllable"] for row in track] == ["Hel", "lo ", "world", "Again"]
    assert [row["start"] for row in track] == pytest.approx([0.8, 1.1, 1.7, 2])
    assert [row["end"] for row in track] == pytest.approx([1.05, 1.5, 1.85, 2.25])
    assert [row["line_index"] for row in track] == [0, 0, 0, 1]
    assert [span[2] for span in track[1]["pitches"]] == [60, 62]
    assert track[2]["pitches"] == track[3]["pitches"] == []


def test_duet_phrases_use_each_singers_saved_track_and_copy_a_legacy_shared_track():
    chart = "#BPM:300\nP1\n: 0 5 60 First\nP2\n: 2 5 60 Second\nP3\n: 20 5 60 Together\nE"
    first, second = chart_tracks(chart)
    assert [row["syllable"] for row in first] == ["First", "Together"]
    assert [row["syllable"] for row in second] == ["Second", "Together"]


def test_word_highlighting_uses_one_onset_per_word_including_leading_space():
    timings = [syllable("hel", 1, 1.4), syllable("lo", 1.4, 1.6), syllable(" world", 2, 2.8)]
    subtitles = build_subtitles(timings, "", "", 3, "words")
    assert r"{\kt100\k60}hello{\kt200\k80} world" in subtitles


def test_dot_jumps_between_words_and_lands_at_onset_while_syllables_fill():
    timings = [syllable("hel", 1, 1.3), syllable("lo ", 1.3, 1.6), syllable("world", 2, 2.8)]
    subtitles = build_subtitles(timings, "", "", 3, "dot")
    dots = [line for line in subtitles.splitlines() if "●" in line]
    assert "0:00:01.00,0:00:01.76" in dots[0]
    assert "0:00:01.94,0:00:02.00" in dots[-2]
    assert "0:00:02.00,0:00:03.00" in dots[-1]
    assert r"\kf30}hel{\kt130\kf30}lo" in subtitles
    assert r"\kf80}world" in subtitles
    assert len([line for line in dots if r"\move(" in line]) == 4
    assert r"\t(0,140,\fscx100\fscy100)" in dots[-1]


def test_dot_follows_right_to_left_lyrics_in_reading_order():
    timings = [syllable("שלום ", 1, 1.6), syllable("עולם", 2, 2.8)]
    subtitles = build_subtitles(timings, "", "", 3, "dot")
    positions = [int(line.split(r"\pos(")[1].split(",")[0])
                 for line in subtitles.splitlines() if "●" in line and r"\pos(" in line]
    assert positions[0] > positions[1]


def test_pitch_ball_bounces_between_notes_in_a_melisma():
    chart = "#BPM:300\n: 20 8 55 Sing\n: 28 8 67 ~\nE"
    [track] = chart_tracks(chart)
    subtitles = build_subtitles(track, "", "", 3, "pitch", layout=select_layout({"marker_target": "notes"}))
    ball = [line for line in subtitles.splitlines() if r"\p1}m 0 16 b" in line]
    assert len(ball) == 6
    low, high = ball[0], ball[-1]
    assert "0:00:01.00,0:00:01.20" in low and "0:00:01.40,0:00:02.25" in high
    assert r"\pos(960,467)" in low and r"\pos(960,425)" in high
    assert r"\move(960,467,960," in ball[1]
    assert low.split(r"\1c")[1].split("&")[1] != high.split(r"\1c")[1].split("&")[1]
    assert r"\kt100\kf80}Sing" in subtitles


def test_video_palette_changes_lyric_styles_and_effect_strength():
    timings = [syllable("A ", 1, 1.6), syllable("test", 2, 2.8)]
    colors = {"lyrics": "#202020", "upcoming": "#abcdef", "highlight": "#EC5500"}
    subtle = build_subtitles(timings, "", "", 3, "dot", look=select_look({**colors, "strength": 0}))
    strong = build_subtitles(timings, "", "", 3, "dot", look=select_look({**colors, "strength": 100}))
    assert "&H000055EC,&H00202020" in strong and "&H00EFCDAB,&H00EFCDAB" in strong
    assert r"\blur3.0" in strong and r"\blur0.6" in subtle
    assert "&H000055EC,&H00202020" not in subtle
    with pytest.raises(ExportTargetError, match="hex"):
        select_look({"highlight": r"{\pos(20,30)}"})
    with pytest.raises(ExportTargetError, match="Effect strength"):
        select_look({"strength": -1})


def test_rock_preset_has_black_red_and_white_and_preserves_effect_strength():
    look = preset_look("rock", {"strength": 30, "lyrics": "#123456"}, None)
    assert (look.background, look.highlight, look.lyrics, look.strength) == ("#080808", "#ff323a", "#ffffff", 30)
    assert color_presets()["rock"]["colors"]["highlight"] == look.highlight
    custom = preset_look("custom", {"lyrics": "#123456", "highlight": look.highlight, "strength": 30}, None)
    assert (custom.lyrics, custom.highlight, custom.strength) == ("#123456", "#ff323a", 30)
    with pytest.raises(ExportTargetError, match="supported color preset"):
        preset_look("missing", {}, None)


def test_automatic_palette_tracks_the_background_and_defaults_without_color(tmp_path):
    background = tmp_path / "background.png"
    assert recommended_palette(None) == "standard"
    Image.new("RGB", (192, 108), "#303030").save(background)
    assert recommended_palette(str(background)) == "standard"

    def replace_background(color):
        previous = background.stat()
        Image.new("RGB", (192, 108), color).save(background)
        os.utime(background, ns=(previous.st_atime_ns, previous.st_mtime_ns + 1_000_000_000))

    replace_background("#e51e29")
    assert recommended_palette(str(background)) == "rock"
    assert preset_look("automatic", {}, str(background)).highlight == "#ff323a"
    replace_background("#3266dd")
    assert recommended_palette(str(background)) == "neon"
    assert preset_look("automatic", {"strength": 25}, str(background)).highlight == "#55f2ff"
    assert preset_look("standard", {}, str(background)) == select_look({})


def test_mix_selection_uses_the_original_or_requires_the_separated_stems(tmp_path):
    original, backing, vocals = [tmp_path / name for name in ("original.wav", "backing.wav", "vocals.wav")]
    original.touch()
    session = {"original_audio": str(original), "instrumental_audio": str(backing), "vocal_audio": str(vocals)}
    assert available_mixes(session) == ["original"]
    assert select_mix(session, "original", 30) == AudioMix(str(original))
    with pytest.raises(ExportTargetError, match="separated stems"):
        select_mix(session, "reduced", 30)
    backing.touch()
    vocals.touch()
    assert available_mixes(session) == ["original", "instrumental", "reduced", "manual"]
    assert select_mix(session, "reduced", 25) == AudioMix(str(backing), str(vocals), 25)
    assert select_mix(session, "manual", 40, 15) == AudioMix(str(backing), str(vocals), 40, 15)
    with pytest.raises(ExportTargetError, match="whole percentage"):
        select_mix(session, "reduced", 101)
    with pytest.raises(ExportTargetError, match="Instrumental level"):
        select_mix(session, "manual", 50, 101)


def test_preview_seeks_both_stems_and_only_scales_vocals(tmp_path):
    backing, vocals = tmp_path / "backing.wav", tmp_path / "vocals.wav"
    inputs, mapping = _audio_args(AudioMix(str(backing), str(vocals), 25), 5.2)
    assert inputs == ["-ss", "5.2", "-i", str(backing), "-ss", "5.2", "-i", str(vocals)]
    assert "[2:a:0]aformat=sample_rates=48000:channel_layouts=stereo,volume=0.25[vocals]" in mapping[1]
    assert "normalize=0" in mapping[1]
    assert _audio_args(AudioMix(str(backing), str(vocals), 0), 0) == (["-i", str(backing)], ["-map", "1:a:0"])


def test_manual_mix_scales_both_stems_and_keeps_backing_gain_with_muted_vocals(tmp_path):
    backing, vocals = tmp_path / "backing.wav", tmp_path / "vocals.wav"
    _, mapping = _audio_args(AudioMix(str(backing), str(vocals), 75, 35), 0)
    assert "volume=0.35[backing]" in mapping[1]
    assert "volume=0.75[vocals]" in mapping[1]
    _, mapping = _audio_args(AudioMix(str(backing), str(vocals), 0, 35), 0)
    assert mapping == ["-map", "1:a:0", "-af", "volume=0.35"]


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
        render_video("ffmpeg", AudioMix("instrumental.wav"), "lyrics", output, 3)
    assert output.read_bytes() == b"previous"
    assert list(tmp_path.iterdir()) == [output]


def test_still_background_is_decoded_once_and_reused_at_song_timestamps(tmp_path, monkeypatch):
    from io import BytesIO
    from PIL import Image

    image = BytesIO()
    Image.new("RGB", (192, 108), "white").save(image, format="PNG")

    def encode(command, *, cwd, **kwargs):
        image_input = command.index("background.png")
        assert command[image_input - 7:image_input] == [
            "-f", "image2", "-framerate", "30", "-pattern_type", "none", "-i",
        ]
        assert "-loop" not in command
        filters = command[command.index("-vf") + 1].split(",")
        assert filters[:5] == ["format=yuv420p", "loop=loop=-1:size=1:start=0", "settb=1/30",
                               "setpts=N", "setpts=PTS+77/TB"]
        assert filters[-2:] == ["ass=lyrics.ass", "setpts=PTS-STARTPTS"]
        (cwd / "karaoke.mp4").write_bytes(b"encoded")
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", encode)
    output = tmp_path / "preview.mp4"
    render_video("ffmpeg", AudioMix("instrumental.wav"), "lyrics", output, 12, image.getvalue(), preview_start=77)
    assert output.read_bytes() == b"encoded"
