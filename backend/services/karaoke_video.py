"""Render sing-along videos from lyric timings in seconds."""

import math
import os
import re
import subprocess
import unicodedata
from colorsys import rgb_to_hsv
from dataclasses import dataclass, replace
from io import BytesIO
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from zipfile import ZIP_STORED, ZipFile

from services.karaoke_extras import (
    DEFAULT_EXTRAS, VideoExtras, chapter_file, describe_phrases, logo_image, select_preview_start,
    subtitle_file, video_background,
)
from services.song_export import ExportTargetError
from services.ultrastar import clean_syllable, strip_added_hyphens

HIGHLIGHTS = ("syllables", "words", "dot", "pitch")
MIX_TRACKS = {
    "original": ("original_audio",),
    "instrumental": ("instrumental_audio",),
    "reduced": ("instrumental_audio", "vocal_audio"),
    "manual": ("instrumental_audio", "vocal_audio"),
}
DEFAULT_VOCAL_PERCENT = 30


@dataclass(frozen=True)
class AudioMix:
    backing: str
    vocals: str | None = None
    vocal_percent: int = DEFAULT_VOCAL_PERCENT
    backing_percent: int = 100


@dataclass(frozen=True)
class VideoLook:
    lyrics: str = "#ffffff"
    upcoming: str = "#8698a8"
    highlight: str = "#45ed73"
    pitch_low: str = "#5ddcff"
    pitch_high: str = "#ffc55b"
    background: str = "#101827"
    strength: int = 75


@dataclass(frozen=True)
class VideoLayout:
    position: str = "center"
    text_size: int = 100
    line_gap: int = 14
    word_spacing: int = 100
    next_line: str = "near"
    wrap_lyrics: bool = True
    keep_phrase_visible: bool = True
    marker_target: str = "automatic"
    marker_transition: str = "fade"


DEFAULT_LOOK = VideoLook()
DEFAULT_LAYOUT = VideoLayout()
COLOR_KEYS = ("lyrics", "upcoming", "highlight", "pitch_low", "pitch_high", "background")
COLOR_PRESETS = {
    "standard": ("Standard", {}),
    "rock": ("Rock", {"lyrics": "#ffffff", "upcoming": "#dddddd", "highlight": "#ff323a",
                      "pitch_low": "#cf172b", "pitch_high": "#ff686e", "background": "#080808"}),
    "neon": ("Neon", {"lyrics": "#f8f6ff", "upcoming": "#aaa5d1", "highlight": "#55f2ff",
                      "pitch_low": "#49dfff", "pitch_high": "#ff77df", "background": "#151026"}),
    "sunset": ("Sunset", {"lyrics": "#fff3e7", "upcoming": "#f1beae", "highlight": "#ffac59",
                          "pitch_low": "#fb8bb1", "pitch_high": "#ffd078", "background": "#25131e"}),
    "gold": ("High contrast", {"lyrics": "#ffffff", "upcoming": "#cfcfcf", "highlight": "#ffe34a",
                                "pitch_low": "#ffbf45", "pitch_high": "#fff371", "background": "#121212"}),
}


def _percentage(value, label: str) -> int:
    if type(value) is not int or not 0 <= value <= 100:
        raise ExportTargetError(f"{label} must be a whole percentage from 0 to 100.")
    return value


def select_look(values: dict) -> VideoLook:
    if not isinstance(values, dict):
        raise ExportTargetError("Choose valid video colors and effect strength.")
    colors = {}
    for key in COLOR_KEYS:
        value = values.get(key, getattr(DEFAULT_LOOK, key))
        if not isinstance(value, str) or not re.fullmatch(r"#[a-fA-F0-9]{6}", value):
            raise ExportTargetError("Video colors must use six-digit RGB hex values.")
        colors[key] = value.lower()
    strength = _percentage(values.get("strength", DEFAULT_LOOK.strength), "Effect strength")
    return VideoLook(**colors, strength=strength)


def select_layout(values: dict) -> VideoLayout:
    if not isinstance(values, dict):
        raise ExportTargetError("Choose valid video layout settings.")
    position = values.get("position", DEFAULT_LAYOUT.position)
    if position not in ("upper", "center", "lower"):
        raise ExportTargetError("Choose a supported lyric position.")
    next_line = values.get("next_line", DEFAULT_LAYOUT.next_line)
    if next_line not in ("near", "always", "off"):
        raise ExportTargetError("Choose a supported next line setting.")
    text_size = values.get("text_size", DEFAULT_LAYOUT.text_size)
    if type(text_size) is not int or not 70 <= text_size <= 125:
        raise ExportTargetError("Text size must be from 70% to 125%.")
    line_gap = values.get("line_gap", DEFAULT_LAYOUT.line_gap)
    if type(line_gap) is not int or not 8 <= line_gap <= 72:
        raise ExportTargetError("Line spacing must be from 8 to 72 pixels.")
    word_spacing = values.get("word_spacing", DEFAULT_LAYOUT.word_spacing)
    if type(word_spacing) is not int or not 40 <= word_spacing <= 180:
        raise ExportTargetError("Word spacing must be from 40% to 180%.")
    wrap_lyrics = values.get("wrap_lyrics", DEFAULT_LAYOUT.wrap_lyrics)
    if type(wrap_lyrics) is not bool:
        raise ExportTargetError("Choose whether long lyrics can wrap.")
    keep_phrase_visible = values.get("keep_phrase_visible", DEFAULT_LAYOUT.keep_phrase_visible)
    if type(keep_phrase_visible) is not bool:
        raise ExportTargetError("Choose whether the complete phrase stays visible.")
    marker_target = values.get("marker_target", DEFAULT_LAYOUT.marker_target)
    if marker_target not in ("automatic", "words", "syllables", "notes"):
        raise ExportTargetError("Choose a supported marker target.")
    marker_transition = values.get("marker_transition", DEFAULT_LAYOUT.marker_transition)
    if marker_transition not in ("fade", "cut", "arc"):
        raise ExportTargetError("Choose a supported marker transition.")
    return VideoLayout(position=position, text_size=text_size, line_gap=line_gap, word_spacing=word_spacing, next_line=next_line,
                       wrap_lyrics=wrap_lyrics, keep_phrase_visible=keep_phrase_visible,
                       marker_target=marker_target, marker_transition=marker_transition)


def color_presets() -> dict:
    return {
        key: {"label": label, "colors": {color: choices.get(color, getattr(DEFAULT_LOOK, color)) for color in COLOR_KEYS}}
        for key, (label, choices) in COLOR_PRESETS.items()
    }


@lru_cache(maxsize=24)
def _image_palette(path: str, _modified_ns: int) -> str:
    """Vote for a palette using the colorful parts of the cropped image."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            image.thumbnail((48, 27), Image.Resampling.BILINEAR)
            pixels = image.convert("RGB").tobytes()
    except (OSError, ValueError, Image.DecompressionBombError):
        return "standard"

    votes = dict.fromkeys(COLOR_PRESETS, 0)
    for red, green, blue in zip(pixels[::3], pixels[1::3], pixels[2::3]):
        chroma = max(red, green, blue) - min(red, green, blue)
        if chroma < 24 or max(red, green, blue) < 40:
            continue
        hue = rgb_to_hsv(red, green, blue)[0] * 360
        if hue < 16 or hue >= 345:
            key = "rock"
        elif hue < 52:
            key = "sunset"
        elif hue < 74:
            key = "gold"
        elif hue < 166:
            key = "standard"
        else:
            key = "neon"
        votes[key] += chroma
    return max(votes, key=votes.get)


def recommended_palette(path: str | None) -> str:
    if path:
        try:
            return _image_palette(path, os.stat(path).st_mtime_ns)
        except OSError:
            pass
    return "standard"


def preset_look(preset: str, values: dict, background: str | None) -> VideoLook:
    if not isinstance(values, dict):
        raise ExportTargetError("Choose valid video colors and effect strength.")
    if preset == "custom":
        return select_look(values)
    if preset == "automatic":
        preset = recommended_palette(background)
    if not isinstance(preset, str) or preset not in COLOR_PRESETS:
        raise ExportTargetError("Choose a supported color preset.")
    return select_look({**COLOR_PRESETS[preset][1], "strength": values.get("strength", DEFAULT_LOOK.strength)})


def available_mixes(session: dict) -> list[str]:
    return [mode for mode, keys in MIX_TRACKS.items()
            if all(os.path.isfile(session.get(key) or "") for key in keys)]


def select_mix(session: dict, mode: str, vocal_percent: int, backing_percent: int = 100) -> AudioMix:
    if mode not in available_mixes(session):
        raise ExportTargetError("This mix needs the original track or both separated stems. Check the audio in Upload.")
    if mode not in ("reduced", "manual"):
        return AudioMix(session[MIX_TRACKS[mode][0]])
    vocals = _percentage(vocal_percent, "Vocal level")
    backing = _percentage(backing_percent, "Instrumental level") if mode == "manual" else 100
    return AudioMix(session["instrumental_audio"], session["vocal_audio"], vocals, backing)


_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Current,Arial,84,&H00{accent},&H00{lyrics},&H00130F0B,&H00130F0B,-1,0,0,0,100,100,0,0,1,3,0,5,120,120,0,1
Style: Next,Arial,54,&H00{upcoming},&H00{upcoming},&H00130F0B,&H00130F0B,0,0,0,0,100,100,0,0,1,2,0,2,120,120,210,1
Style: Title,Arial,92,&H00{lyrics},&H00{lyrics},&H00130F0B,&H00130F0B,-1,0,0,0,100,100,0,0,1,2,0,5,120,120,0,1
Style: Artist,Arial,50,&H00{accent},&H00{accent},&H00130F0B,&H00130F0B,0,0,0,0,100,100,0,0,1,2,0,2,120,120,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

_LEAD_IN = 160  # centiseconds
_LINE_HOLD = 45
_NEXT_LINE_LEAD = 300


def _bgr(color: str) -> str:
    return (color[5:7] + color[3:5] + color[1:3]).upper()


def _blend(first: str, second: str, amount: float) -> str:
    channels = [round(int(first[i:i + 2], 16) * (1 - amount) + int(second[i:i + 2], 16) * amount)
                for i in (1, 3, 5)]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def _active_color(color: str, look: VideoLook) -> str:
    return _blend(look.lyrics, color, 0.35 + 0.65 * look.strength / 100)


def _subtitle_header(look: VideoLook) -> str:
    return _ASS_HEADER.format(lyrics=_bgr(look.lyrics), upcoming=_bgr(look.upcoming),
                              accent=_bgr(_active_color(look.highlight, look)))


def chart_tracks(content: str) -> list[list[dict]]:
    """Read the chart's phrases and convert the saved beat positions to seconds."""
    from services.reference_comparison import parse_ultrastar_file

    try:
        chart = parse_ultrastar_file(strip_added_hyphens(content), lyric_layout=True)
    except ValueError as error:
        raise ExportTargetError("The chart needs valid BPM and GAP values.") from error
    bpm, gap = chart["bpm"], chart["gap"] / 1000
    if not (math.isfinite(bpm) and bpm > 0 and math.isfinite(gap)):
        raise ExportTargetError("The chart needs valid BPM and GAP values.")
    seconds_per_beat = 15 / bpm
    tracks = []
    for singer in (1, 2) if chart["duet"] else (None,):
        track = []
        for note in chart["notes"]:
            if note.get("singer") not in (None, "both", singer):
                continue
            text = clean_syllable(note["syllable"])
            start = gap + note["start_beat"] * seconds_per_beat
            end = start + note["duration"] * seconds_per_beat
            phrase = note["phrase"]
            pitch = None if note["is_rap"] or note["is_freestyle"] else note["pitch"]
            if text.strip() in ("~", "~-"):
                if track and track[-1]["line_index"] == phrase:
                    track[-1]["end"] = max(track[-1]["end"], end)
                    if pitch is not None:
                        track[-1]["pitches"].append((start, end, pitch))
                    if text.endswith(" "):
                        track[-1]["syllable"] = track[-1]["syllable"].rstrip() + " "
            elif text.strip():
                track.append({"syllable": text, "start": start, "end": end, "line_index": phrase,
                              "pitches": [] if pitch is None else [(start, end, pitch)]})
        if track:
            tracks.append(track)
    if not tracks:
        raise ExportTargetError("Add timed lyrics in the editor before rendering a karaoke video.")
    return tracks


def _ass_text(value: str) -> str:
    # Break literal backslash commands and escape override braces before embedding lyrics.
    return (value.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")
            .replace("\r", " ").replace("\n", " "))


def _timestamp(centiseconds: int) -> str:
    seconds, fraction = divmod(centiseconds, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{fraction:02}"


def _dialogue(start: int, end: int, style: str, text: str) -> str:
    if end <= start or not text:
        return ""
    return f"Dialogue: 0,{_timestamp(start)},{_timestamp(end)},{style},,0,0,0,,{text}\n"


def _words(line: list[tuple]) -> list[list[tuple]]:
    words = []
    previous_text = ""
    for syllable in line:
        text = syllable[0]
        if not words or previous_text.endswith(" ") or text.startswith(" "):
            words.append([])
        words[-1].append(syllable)
        previous_text = text
    return words


@lru_cache(maxsize=2)
def _lyric_font(font_size: int):
    from PIL import ImageFont

    for font_file in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(font_file, font_size)
        except OSError:
            continue
    return ImageFont.load_default(size=font_size)


def _word_text(word: list[tuple]) -> str:
    return "".join(part[0] for part in word)


def _normalized_word_gaps(units: list[tuple]) -> list[tuple]:
    result = []
    for index, (text, *timing) in enumerate(units):
        gap = index + 1 < len(units) and (text.endswith(" ") or units[index + 1][0].startswith(" "))
        result.append((text.strip(" ") + (" " if gap else ""), *timing))
    return result


def _ass_lyric(text: str, spacing: int) -> str:
    escaped = _ass_text(text)
    if spacing == 100:
        return escaped
    space = rf"{{\fscx{spacing}}}\h{{\fscx100}}"
    return re.sub(r" +", lambda _: space, escaped)


def _highlighted(units: list[tuple], start: int, end: int, tag: str, colors: list[str] | None = None,
                 spacing: int = 100) -> str:
    following = [part[1] for part in units[1:]] + [end]
    return "".join(
        rf"{{{colors[index] if colors else ''}\kt{max(0, onset - start)}\{tag}{max(1, min(offset, following[index]) - onset)}}}"
        + _ass_lyric(text, spacing)
        for index, (text, onset, offset, *_) in enumerate(units)
    ).rstrip()


def _word_layout(words: list[list[tuple]], font_size: int, word_spacing: int = 100) -> tuple[list[int], int, str]:
    font = _lyric_font(font_size)
    texts = [_word_text(word).strip() for word in words]
    widths = [font.getlength(text) for text in texts]
    spacing = font.getlength(" ") * word_spacing / 100
    total_width = sum(widths) + spacing * (len(words) - 1)
    scale = min(1, 1640 / max(total_width, 1))
    x = (1920 - total_width * scale) / 2
    rtl = _is_rtl("".join(texts))
    centers = []
    for width in widths:
        center = round(x + width * scale / 2)
        centers.append(1920 - center if rtl else center)
        x += (width + spacing) * scale
    return centers, max(1, int(font_size * scale)), font.getname()[0]


def _is_rtl(text: str) -> bool:
    directions = (unicodedata.bidirectional(character) for character in text)
    return next((direction for direction in directions if direction in ("L", "R", "AL")), "L") != "L"


def _syllable_centers(units: list[tuple], x: int, size: int) -> list[int]:
    font = _lyric_font(size)
    text = _word_text(units)
    width = font.getlength(text)
    direction = -1 if _is_rtl(text) else 1
    centers = []
    prefix = ""
    for syllable, _, _ in units:
        start = font.getlength(prefix)
        end = font.getlength(prefix + syllable.rstrip())
        centers.append(x + direction * round((start + end - width) / 2))
        prefix += syllable
    return centers


def _fit_text(text: str, font_size: int, word_spacing: int = 100) -> tuple[int, str]:
    font = _lyric_font(font_size)
    width = font.getlength(text) + text.count(" ") * font.getlength(" ") * (word_spacing - 100) / 100
    size = int(font_size * min(1, 1640 / max(1, width)))
    return max(1, size), font.getname()[0]


def _wrap_rows(words: list[list[tuple]], font_size: int, max_rows: int, word_spacing: int = 100) -> tuple[list, int]:
    if max_rows == 1:
        return [words], font_size
    while True:
        font = _lyric_font(font_size)
        space = font.getlength(" ") * word_spacing / 100
        rows = [[]]
        width = 0
        for word in words:
            word_width = font.getlength(_word_text(word).strip())
            if rows[-1] and width + space + word_width > 1640:
                rows.append([])
                width = 0
            width += (space if rows[-1] else 0) + word_width
            rows[-1].append(word)
        if len(rows) <= max_rows:
            return rows, font_size
        if font_size == 1:
            return [words], font_size
        font_size = max(1, int(font_size * 0.85))


def _positioned(text: str, y: int, size: int, color: str, *, fade: int = 0) -> str:
    size, family = _fit_text(text, size)
    return rf"{{\an5\pos(960,{y})\fn{family}\fs{size}\1c&H{_bgr(color)}&\fad({fade},{fade})}}" + _ass_text(text)


def _pitch_guide(line, start: int, end: int, y: int, look: VideoLook) -> str:
    pitches = [pitch for unit in line for pitch in unit[3]][:16]
    if not pitches or end <= start:
        return ""
    center = median(note[2] for note in pitches)
    first, last = pitches[0][0], max(note[1] for note in pitches)
    events = []
    for onset, _, pitch in pitches:
        x = round(730 + 460 * (onset - first) / max(.01, last - first))
        height = round(y - max(-22, min(22, (pitch - center) * 3)))
        color = _pitch_color(pitch, center, look)
        events.append(_dialogue(start, end, "Next",
                                rf"{{\an5\pos({x},{height})\fs25\1c&H{_bgr(color)}&}}●"))
    return "".join(events)


@dataclass(frozen=True)
class MarkerCue:
    onset: int
    offset: int
    x: int
    y: int
    color: str
    row: tuple[int, int]
    visible_until: int
    strength: int


_BALL_DRAWING = "m 0 16 b 0 7 7 0 16 0 b 25 0 32 7 32 16 b 32 25 25 32 16 32 b 7 32 0 25 0 16"
_GLEAM_DRAWING = "m 0 4 b 0 2 2 0 4 0 b 6 0 8 2 8 4 b 8 6 6 8 4 8 b 2 8 0 6 0 4"


def _marker(start: int, end: int, at: tuple[int, int], towards: tuple[int, int] | None,
            color: str, intensity: int, ball: bool, landing: bool = False,
            fade_in: bool = False, fade_out: bool = False) -> str:
    if end <= start:
        return ""
    x, y = at
    strength = intensity / 100

    def position(dx: int = 0, dy: int = 0) -> str:
        if towards is None:
            return rf"\pos({x + dx},{y + dy})"
        return rf"\move({x + dx},{y + dy},{towards[0] + dx},{towards[1] + dy},0,{(end - start) * 10})"

    # The pitch ball has its own vector silhouette and reflected highlight.
    size = round(100 + 35 * strength) if ball else 100
    pop = round(4 + 30 * strength) if landing else 0
    scale = rf"\fscx{size + pop}\fscy{size + pop}"
    if pop:
        scale += rf"\t(0,140,\fscx{size}\fscy{size})"
    color_tag = rf"\1c&H{_bgr(color)}&\3c&H{_bgr(color)}&"
    halo = rf"\bord{2 + round(7 * strength) if ball else 2}\3a&H80&\blur{0.6 + 2.4 * strength:.1f}"
    fade_limit = (end - start) * 10 // 3
    fade = ""
    if fade_in or fade_out:
        fade = rf"\fad({min(60, fade_limit) if fade_in else 0},{min(80, fade_limit) if fade_out else 0})"
    style = rf"\an5\shad0{position()}{scale}{color_tag}{halo}{fade}"
    if not ball:
        return _dialogue(start, end, "Current", rf"{{{style}\fs35}}●")
    body = _dialogue(start, end, "Current", rf"{{{style}\p1}}{_BALL_DRAWING}")
    gleam = rf"\an5\shad0\bord0\blur1\1c&HFFFFFF&\1a&H50&{position(-7, -8)}{fade}\p1"
    return body + _dialogue(start, end, "Current", rf"{{{gleam}}}{_GLEAM_DRAWING}")


def _bounce_events(cues: list[MarkerCue], transition: str, *, ball: bool) -> list[str]:
    events = []
    jumps = [0] + [
        min(24, (cue.onset - previous.onset) // 2)
        if (transition == "arc" or cue.row == previous.row) and cue.onset - previous.offset <= 65 else 0
        for previous, cue in zip(cues, cues[1:])
    ]
    for index, (cue, jump) in enumerate(zip(cues, jumps)):
        if jump:
            previous = cues[index - 1]
            apex = min(70, 30 + abs(cue.x - previous.x) // 5) * (0.25 + 0.75 * cue.strength / 100)
            arc = [(cue.onset - jump + round(jump * fraction),
                    round(previous.x + (cue.x - previous.x) * fraction),
                    round(previous.y + (cue.y - previous.y) * fraction - apex * math.sin(math.pi * fraction)))
                   for fraction in (0, 0.25, 0.5, 0.75, 1)]
            for step, ((begin, x1, y1), (arrive, x2, y2)) in enumerate(zip(arc, arc[1:])):
                color = _blend(previous.color, cue.color, (step + 1) / 4)
                events.append(_marker(begin, arrive, (x1, y1), (x2, y2), color, cue.strength, ball))
        following = cues[index + 1] if index + 1 < len(cues) else None
        next_jump = jumps[index + 1] if following else 0
        hold_end = min(cue.visible_until, following.onset - next_jump if following else cue.visible_until)
        if not next_jump:
            hold_end = min(hold_end, cue.offset + _LINE_HOLD)
        fade_in = transition == "fade" and (index == 0 or cue.row != cues[index - 1].row)
        fade_out = transition == "fade" and (following is None or cue.row != following.row)
        events.append(_marker(cue.onset, hold_end, (cue.x, cue.y), None, cue.color, cue.strength, ball,
                              landing=True, fade_in=fade_in, fade_out=fade_out))
    return events


def _pitch_color(pitch: int | None, center: float, look: VideoLook) -> str:
    if pitch is None:
        return look.highlight
    level = max(0, min(1, 0.5 + (pitch - center) / 18))
    return _blend(look.pitch_low, look.pitch_high, level)


def _styled_words(rows: list, positions: list[int], windows: list[tuple[int, int]], font_size: int,
                  phrase: int, highlight: str, pitch_center: float, look: VideoLook,
                  target: str, accent: str = "", fade: str = "", word_spacing: int = 100) -> tuple[list[str], list[MarkerCue]]:
    events = []
    cues = []
    ball = highlight == "pitch"
    if target == "automatic":
        target = "syllables" if ball else "words"
    for row_index, (words, center_y, (start, end)) in enumerate(zip(rows, positions, windows)):
        centers, size, family = _word_layout(words, font_size, word_spacing)
        for word, x in zip(words, centers):
            position = rf"{{\an5\pos({x},{center_y})\fn{family}\fs{size}\q2{accent}{fade}}}"
            units = [(text.lstrip() if i == 0 else text, onset, offset)
                     for i, (text, onset, offset, *_) in enumerate(word)]
            units[-1] = (units[-1][0].rstrip(), *units[-1][1:])
            colors = None
            if ball:
                colors = []
                for _, _, _, spans in word:
                    pitch_color = _pitch_color(spans[0][2] if spans else None, pitch_center, look)
                    colors.append(rf"\1c&H{_bgr(_active_color(pitch_color, look))}&")
            if target == "words":
                pitch = next((spans[0][2] for _, _, _, spans in word if spans), None)
                anchors = [(word[0][1], max(part[2] for part in word), pitch, x)]
            else:
                anchors = []
                for (_, onset, offset, spans), syllable_x in zip(word, _syllable_centers(units, x, size)):
                    if target == "notes" and spans:
                        anchors.extend((round(a * 100), round(b * 100), pitch, syllable_x) for a, b, pitch in spans)
                    else:
                        anchors.append((onset, offset, spans[0][2] if spans else None, syllable_x))
            for onset, offset, pitch, anchor_x in anchors:
                pitch_delta = 0 if pitch is None else max(-9, min(9, pitch - pitch_center))
                if ball:
                    y = center_y - size // 2 - 52 - round(pitch_delta * (2 + 2 * look.strength / 100))
                    color = _pitch_color(pitch, pitch_center, look)
                else:
                    y = center_y - size // 2 - 25
                    color = _active_color(look.highlight, look)
                if max(start, onset) < min(end, offset):
                    cues.append(MarkerCue(max(start, onset), offset, anchor_x, y, color, (phrase, row_index), end, look.strength))
            events.append(_dialogue(start, end, "Current", position + _highlighted(units, start, end, "kf", colors)))
    return events, cues


def build_subtitles(timings: list[dict], title: str, artist: str, duration: float,
                    highlight: str = "syllables", *, lane: int | None = None, look: VideoLook = DEFAULT_LOOK,
                    layout: VideoLayout = DEFAULT_LAYOUT, extras: VideoExtras = DEFAULT_EXTRAS,
                    annotations: list[dict] | None = None, singer: str = "", include_cards: bool = True,
                    override_accent: bool = False) -> str:
    """Make ASS events with one current phrase and a preview of the following phrase."""
    limit = round(duration * 100)
    pitches = [pitch for row in timings for _, _, pitch in row.get("pitches", [])]
    pitch_center = median(pitches) if pitches else 60
    lines = []
    line_options = []
    for phrase_index, (_, syllables) in enumerate(groupby(timings, key=lambda row: row["line_index"])):
        line = []
        for row in syllables:
            start, end = row["start"], row["end"]
            if not (math.isfinite(start) and math.isfinite(end) and start < duration and end > 0):
                continue
            start = max(0, round(start * 100), line[-1][1] if line else 0)
            line.append((row["syllable"], start, max(start + 1, round(end * 100)), row.get("pitches", [])))
        if line:
            lines.append(line)
            line_options.append(annotations[phrase_index] if annotations else {})
    if not lines:
        raise ExportTargetError("No lyric timings overlap the selected audio track.")

    intro_end = max(0, lines[0][0][1] - _LEAD_IN) if lane is None and include_cards else 0
    events = [_dialogue(0, intro_end, "Title", _ass_text(title)),
              _dialogue(0, intro_end, "Artist", _ass_text(artist))]
    cues = []
    previous_end = 0
    if lane is None:
        center_y = {"upper": 320, "center": 540, "lower": 755}[layout.position]
    else:
        center_y = 310 + lane * 400 + {"upper": -68, "center": 0, "lower": 70}[layout.position]
    font_size = round((84 if lane is None else 68) * layout.text_size / 100)
    active_section = ""
    previous_note_end = 0
    base_look = look
    for index, line in enumerate(lines):
        annotation = line_options[index]
        active_section = annotation.get("section") or active_section
        look = base_look
        phrase_size = font_size
        if extras.section_style and active_section == "chorus":
            color = extras.chorus_color
            look = replace(base_look, highlight=color, pitch_high=color, pitch_low=_blend(color, "#ffffff", .42),
                           strength=extras.chorus_strength)
            phrase_size = round(font_size * extras.chorus_size / 100)
        accent = rf"\1c&H{_bgr(_active_color(look.highlight, look))}&" if override_accent or look != base_look else ""
        next_line = lines[index + 1] if index + 1 < len(lines) else []
        next_start = next_line[0][1] if next_line else limit
        onset = line[0][1]
        lead = 300 if extras.countdown and (index == 0 or onset - previous_note_end >= extras.pause_seconds * 100) else _LEAD_IN
        start = max(previous_end, onset - lead)
        previous_note_end = max(syllable[2] for syllable in line)
        end = min(limit, next_start, previous_note_end + _LINE_HOLD)
        if end <= start:
            continue
        preview_start = start if layout.next_line == "always" or extras.slide else max(start, next_start - _NEXT_LINE_LEAD)
        show_next = layout.next_line != "off" or extras.slide
        upcoming = _word_text(next_line).strip() if next_line and show_next and preview_start < end else ""
        slide_start = max(preview_start, end - 24) if upcoming and extras.slide and next_start == end else end
        fade = rf"\fad(0,{(end - slide_start)*10})" if slide_start < end else ""
        row_limit = (3 if lane is None else 2) if layout.wrap_lyrics else 1
        words = _words(line)
        breaks = [word for word in annotation.get("breaks", []) if word < len(words)]
        if breaks:
            boundaries = [0, *breaks, len(words)]
            rows, size = [words[a:b] for a, b in zip(boundaries, boundaries[1:])], phrase_size
        else:
            rows, size = _wrap_rows(words, phrase_size, row_limit, layout.word_spacing)
        row_padding = {"pitch": 76, "dot": 38}.get(highlight, 10)
        headroom = {"pitch": 190, "dot": 125}.get(highlight, 55)
        ceiling = 1000 if lane is None else min(1000, center_y + (132 if lane == 0 else 160))
        floor = headroom if lane is None else max(headroom, center_y - (45 if lane == 1 and highlight == "pitch" else 140))
        steps = len(rows) - 1
        fixed_space = steps * row_padding + (layout.line_gap if upcoming else 0)
        text_units = steps + 0.5 + (0.68 if upcoming else 0)
        size = min(size, max(1, int((ceiling - floor - fixed_space) / text_units)))
        # Wrapped rows use one size. A single overlong word still shrinks to fit its row.
        if highlight in ("dot", "pitch"):
            size = min(_word_layout(row, size, layout.word_spacing)[1] for row in rows)
        else:
            size = min(_fit_text(" ".join(_word_text(word).strip() for word in row), size, layout.word_spacing)[0]
                       for row in rows)
        upcoming = " ".join(upcoming.split())
        next_size, next_family = _fit_text(upcoming, max(1, round(size * 0.68)), layout.word_spacing)
        next_offset = (size + next_size) // 2 + layout.line_gap
        row_step = size + row_padding
        span = steps * row_step
        bottom_space = next_offset + next_size // 2 if upcoming else size // 2
        first_y = max(floor, min(center_y - span // 2, ceiling - span - bottom_space))
        positions = [first_y + row * row_step for row in range(len(rows))]
        cue_end = min(end, line[0][1])
        guide_y = max(floor - 28, first_y - size // 2 - (110 if highlight == "pitch" else 58))
        if singer:
            events.append(_dialogue(start, end, "Next", _positioned(singer, max(32, guide_y - 40), 30, base_look.highlight)))
        if extras.pitch_guide:
            events.append(_pitch_guide(line, start, cue_end, guide_y, look))
        if layout.keep_phrase_visible:
            windows = [(start, end)] * len(rows)
        else:
            boundaries = [start] + [min(end, max(start, row[0][0][1])) for row in rows[1:]] + [end]
            windows = list(zip(boundaries, boundaries[1:]))
        if highlight in ("dot", "pitch"):
            lyric_events, phrase_cues = _styled_words(rows, positions, windows, size, index, highlight,
                                                     pitch_center, look, layout.marker_target, accent, fade, layout.word_spacing)
            events.extend(lyric_events)
            cues.extend(phrase_cues)
        else:
            family = _lyric_font(size).getname()[0]
            # Explicit offsets preserve pauses. Word color changes at onset; syllable color wipes across.
            tag = "k" if highlight == "words" else "kf"
            for row, y, (row_start, row_end) in zip(rows, positions, windows):
                current_style = rf"{{\an5\pos(960,{y})\fn{family}\fs{size}\q2{accent}{fade}}}"
                units = ([(_word_text(word), word[0][1], max(part[2] for part in word)) for word in row]
                         if highlight == "words" else [part for word in row for part in word])
                if layout.word_spacing != 100:
                    # Preserve the karaoke units and their timing while rendering one gap per word boundary.
                    units = _normalized_word_gaps(units)
                events.append(_dialogue(row_start, row_end, "Current",
                                        current_style + _highlighted(units, row_start, row_end, tag, spacing=layout.word_spacing)))
        if upcoming:
            next_y = positions[-1] + next_offset
            next_style = rf"{{\an5\pos(960,{next_y})\fn{next_family}\fs{next_size}\q2}}"
            next_text = _ass_lyric(upcoming, layout.word_spacing)
            events.append(_dialogue(preview_start, slide_start, "Next", next_style + next_text))
            if slide_start < end:
                goal_size, _ = _fit_text(upcoming, size, layout.word_spacing)
                slide_style = rf"{{\an5\move(960,{next_y},960,{first_y})\fn{next_family}\fs{next_size}\t(\fs{goal_size})\q2\bord3}}"
                events.append(_dialogue(slide_start, end, "Next", slide_style + next_text))
        previous_end = end
    cues.sort(key=lambda cue: cue.onset)
    events.extend(_bounce_events(cues, layout.marker_transition, ball=highlight == "pitch"))
    return _subtitle_header(base_look) + "".join(events)


def _audio_args(mix: AudioMix, start: float) -> tuple[list[str], list[str]]:
    seek = ["-ss", str(start)] if start else []
    inputs = [*seek, "-i", os.path.abspath(mix.backing)]
    if not mix.vocals or mix.vocal_percent == 0:
        filters = ["-af", f"volume={mix.backing_percent / 100}"] if mix.backing_percent != 100 else []
        return inputs, ["-map", "1:a:0", *filters]
    inputs += [*seek, "-i", os.path.abspath(mix.vocals)]
    filter_graph = (
        "[1:a:0]aformat=sample_rates=48000:channel_layouts=stereo,"
        f"volume={mix.backing_percent / 100}[backing];"
        "[2:a:0]aformat=sample_rates=48000:channel_layouts=stereo,"
        f"volume={mix.vocal_percent / 100}[vocals];"
        "[backing][vocals]amix=inputs=2:duration=first:normalize=0,"
        "alimiter=limit=0.99:level=false:latency=true[mix]"
    )
    return inputs, ["-filter_complex", filter_graph, "-map", "[mix]"]


def _video_audio_args(mix: AudioMix, start: float, outro_seconds: int):
    inputs, mapping = _audio_args(mix, start)
    if outro_seconds:
        if "-filter_complex" in mapping:
            mapping = ["-filter_complex", mapping[1] + ";[mix]apad[padded]", "-map", "[padded]"]
        elif "-af" in mapping:
            mapping[-1] += ",apad"
        else:
            mapping += ["-af", "apad"]
    return inputs, mapping


def render_video(ffmpeg: str, mix: AudioMix, subtitles: str, output: Path, duration: float,
                 background: bytes | None = None, *, preview_start: float | None = None,
                 look: VideoLook = DEFAULT_LOOK, layout: VideoLayout = DEFAULT_LAYOUT,
                 extras: VideoExtras = DEFAULT_EXTRAS, cards: tuple[int, int, int] = (0, 0, 0),
                 cover: bytes | None = None) -> None:
    """Encode the selected audio mix and subtitles, then publish the MP4 atomically."""
    output = output.resolve()
    try:
        with TemporaryDirectory(prefix="karaoke-", dir=output.parent) as work_dir:
            work = Path(work_dir)
            (work / "lyrics.ass").write_text(subtitles, encoding="utf-8")
            partial = work / "karaoke.mp4"
            preview = preview_start is not None
            width, height = (854, 480) if preview else (1920, 1080)
            video_input = ["-f", "lavfi", "-i", f"color=c=0x{look.background[1:]}:s={width}x{height}:r=30"]
            filters = []
            if background is not None or extras.gradient:
                video_background(background, (width, height), look.background, extras, layout.position).save(work / "background.png")
                # Decode the still once and reuse the converted frame for the whole song.
                # A demuxer loop repeatedly reads and decodes the PNG and can exhaust FFmpeg's buffers.
                video_input = ["-threads:v", "1", "-f", "image2", "-framerate", "30",
                               "-pattern_type", "none", "-i", "background.png"]
                filters.extend(("format=yuv420p", "loop=loop=-1:size=1:start=0", "settb=1/30", "setpts=N"))
            if preview_start:
                # libass reads song-relative timestamps; the encoded sample starts at zero.
                filters.append(f"setpts=PTS+{preview_start}/TB")
            intro, outro, total = cards
            filters.append("setsar=1")
            if cover and intro:
                # The cover fills only the title card. Keep song-background settings for lyrics.
                title_options = replace(extras, dim=max(extras.dim, 42))
                video_background(cover, (width, height), look.background, title_options, layout.position).save(work / "cover.png")
                filters[-1] += f"[base];movie=cover.png:dec_threads=1[cover];[base][cover]overlay=enable='lt(t,{intro/100})'"
            filters.append("ass=lyrics.ass")
            if extras.logo and (intro or outro < total):
                logo = logo_image(extras.logo)
                logo.thumbnail((round(width * .13), round(height * .14)))
                logo.save(work / "logo.png")
                windows = []
                if intro:
                    windows.append(f"lt(t,{intro/100})")
                if outro < total:
                    windows.append(f"gte(t,{outro/100})")
                enable = "+".join(windows)
                filters[-1] += f"[base];movie=logo.png:dec_threads=1[logo];[base][logo]overlay=(W-w)/2:H*0.13:enable='{enable}'"
            if preview_start:
                filters.append("setpts=PTS-STARTPTS")
            audio_inputs, audio_map = _video_audio_args(mix, preview_start or 0, extras.outro_seconds)
            command = [
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-filter_threads", "2",
                *video_input, *audio_inputs,
                "-map", "0:v:0", *audio_map, "-vf", ",".join(filters),
                "-c:v", "libx264", "-threads:v", "4", "-profile:v", "high", "-preset", "veryfast" if preview else "fast",
                "-crf", "23" if preview else "19",
                "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", "-shortest", "-t", str(duration), str(partial),
            ]
            result = subprocess.run(command, cwd=work, capture_output=True, timeout=3600)
            if result.returncode:
                details = result.stderr.decode("utf-8", errors="replace")
                if "No such filter: 'ass'" in details or "Unknown encoder 'libx264'" in details:
                    raise ExportTargetError("Karaoke video needs FFmpeg with libass and libx264.")
                raise ExportTargetError(f"Couldn't render the karaoke video. {details.strip()[-600:]}")
            os.replace(partial, output)
    except subprocess.TimeoutExpired as error:
        raise ExportTargetError("Rendering the karaoke video took too long.") from error
    except OSError as error:
        raise ExportTargetError(f"Couldn't write the karaoke video. {error}") from error


def create_karaoke_video(ffmpeg: str, mix: AudioMix, content: str, title: str, artist: str,
                         highlight: str, background: bytes | None, output: Path, *,
                         preview: bool = False, look: VideoLook = DEFAULT_LOOK,
                         layout: VideoLayout = DEFAULT_LAYOUT, extras: VideoExtras = DEFAULT_EXTRAS,
                         annotations: dict | None = None, preview_at: float | None = None,
                         singer_names: list[str] | None = None, cover: bytes | None = None) -> None:
    """Render the saved editor chart with the selected audio mix."""
    import librosa

    tracks = chart_tracks(content)
    duration = librosa.get_duration(path=mix.backing)
    annotations = annotations or {}
    phrases = describe_phrases(tracks)
    names = singer_names or ["Singer 1", "Singer 2"]
    lanes = list(range(len(tracks)))
    if len(tracks) > 1 and extras.duet != "both":
        lanes = [0 if extras.duet == "first" else 1]
    phrases = [phrase for phrase in phrases if phrase["lane"] in lanes]
    first = min((row["start"] for row in phrases if row["start"] < duration and row["end"] > 0), default=None)
    if first is None:
        raise ExportTargetError("No lyric timings overlap the selected audio track.")
    song_end = round(duration * 100)
    total = song_end + extras.outro_seconds * 100
    available_intro = max(0, round(first * 100) - (300 if extras.countdown else _LEAD_IN))
    intro = {"off": 0, "automatic": available_intro, "custom": min(available_intro, extras.intro_seconds * 100)}[extras.intro]
    header = _subtitle_header(look)
    countdown_y = 100 if layout.position == "lower" or len(lanes) > 1 else 920
    subtitles = header + _presentation_events(phrases, annotations, title, artist, look, extras, intro, song_end, total,
                                               countdown_y=countdown_y)
    for index in lanes:
        lane = (1 - index if extras.duet_swap else index) if len(lanes) > 1 else None
        singer = names[index] if len(tracks) > 1 and extras.singer_labels else ""
        lane_look = look
        if len(tracks) > 1 and extras.duet_colors:
            hue = extras.singer_one if index == 0 else extras.singer_two
            lane_look = replace(look, highlight=hue, pitch_low=_blend(hue, "#ffffff", .42), pitch_high=hue)
        settings = [annotations.get(row["id"], {}) for row in phrases if row["lane"] == index]
        events = build_subtitles(tracks[index], title, artist, duration, highlight, lane=lane, look=lane_look,
                                 layout=layout, extras=extras, annotations=settings, singer=singer, include_cards=False,
                                 override_accent=lane_look != look)
        subtitles += events.removeprefix(_subtitle_header(lane_look))
    render_options = {"look": look, "layout": layout, "extras": extras, "cards": (intro, song_end, total), "cover": cover}
    if preview:
        default_start = available_intro
        if extras.title_countdown and intro and available_intro - intro <= 300:
            default_start = max(0, intro - 300)
        start = select_preview_start(preview_at, default_start / 100, total / 100)
        render_video(ffmpeg, mix, subtitles, output, min(12.0, total / 100 - start), background,
                     preview_start=start, **render_options)
    else:
        render_video(ffmpeg, mix, subtitles, output, total / 100, background, **render_options)


def _presentation_events(phrases, annotations, title, artist, look, extras, intro, song_end, total, *, countdown_y=920):
    events = []
    for start, end, rows in (
        (0, intro, ((title, 495, 92, look.lyrics), (artist, 605, 54, look.highlight),
                    (extras.brand, 800, 42, look.lyrics))),
        (song_end, total, ((title, 480, 86, look.lyrics), (extras.credits or artist, 610, 46, look.highlight),
                          (extras.brand, 800, 42, look.lyrics))),
    ):
        for value, y, size, color in rows:
            if value and end > start:
                events.append(_dialogue(start, end, "Title", _positioned(value, y, size, color, fade=220)))

    if intro and extras.title_countdown:
        onset = max(0, round(min(phrase["start"] for phrase in phrases if phrase["end"] > 0) * 100))
        events.extend(_countdown_numbers(0, intro, onset, 920, extras.countdown_size, look.highlight))
        if not extras.countdown:
            events.extend(_countdown_numbers(max(intro, onset - _LEAD_IN), onset, onset,
                                             countdown_y, extras.countdown_size, look.highlight))

    previous_end = 0
    for phrase in sorted(phrases, key=lambda row: row["start"]):
        onset = round(phrase["start"] * 100)
        long_gap = onset - previous_end >= extras.pause_seconds * 100
        if long_gap and previous_end and extras.pause != "off":
            start, end = previous_end + _LINE_HOLD, onset - (320 if extras.countdown else _LEAD_IN)
            annotation = annotations.get(phrase["id"], {})
            label = annotation.get("label") if annotation.get("section") == "instrumental" else ""
            events.append(_dialogue(start, end, "Next", _positioned(label or "Instrumental", 540, 63, look.lyrics)))
            if extras.pause == "progress" and end > start:
                track = r"m 710 606 l 1210 606 1210 617 710 617"
                events.append(_dialogue(start, end, "Next", rf"{{\an7\pos(0,0)\bord0\p1\1c&H{_bgr(look.upcoming)}&}}{track}"))
                events.append(_dialogue(start, end, "Next",
                                        rf"{{\an7\pos(0,0)\bord0\p1\1c&H{_bgr(look.highlight)}&\clip(710,600,710,625)\t(0,{(end-start)*10},\clip(710,600,1210,625))}}{track}"))
        if extras.countdown and (long_gap or previous_end == 0):
            for remaining in (3, 2, 1):
                start = onset - remaining * 100
                if start >= previous_end:
                    dots = "●" * remaining + "○" * (3 - remaining)
                    events.append(_dialogue(start, start + 100, "Next",
                                            _positioned(dots, countdown_y, extras.countdown_size, look.highlight)))
        previous_end = max(previous_end, round(phrase["end"] * 100))
    return "".join(events)


def _countdown_numbers(start: int, end: int, onset: int, y: int, size: int, color: str) -> list[str]:
    events = []
    for remaining in range(math.ceil((onset - start) / 100), 0, -1):
        begin = max(start, onset - remaining * 100)
        if begin >= end:
            break
        finish = min(end, onset - (remaining - 1) * 100)
        events.append(_dialogue(begin, finish, "Title", _positioned(str(remaining), y, size, color)))
    return events


def create_karaoke_bundle(ffmpeg, mixes, content, title, artist, highlight, background, output, archive,
                          song, attachments, *, look, layout, extras, annotations, singer_names, cover=None):
    """Prepare all versions before publishing a package."""
    import librosa
    from PIL import ImageDraw

    modes = list(mixes)
    with TemporaryDirectory(prefix="karaoke-package-", dir=output.parent) as temp:
        work = Path(temp)
        rendered = {}
        for mode, mix in mixes.items():
            duration = librosa.get_duration(path=mix.backing)
            destination = work / f"{mode}.mp4"
            if duration in rendered:
                # The lyric timeline and artwork are identical for mixes of the same length.
                inputs, mapping = _video_audio_args(mix, 0, extras.outro_seconds)
                command = [ffmpeg, "-nostdin", "-v", "error", "-i", str(rendered[duration]), *inputs,
                           "-map", "0:v:0", *mapping, "-c:v", "copy", "-c:a", "aac", "-b:a", "256k",
                           "-ar", "48000", "-ac", "2", "-movflags", "+faststart", "-shortest",
                           "-t", str(round(duration * 100) / 100 + extras.outro_seconds), str(destination)]
                try:
                    subprocess.run(command, capture_output=True, check=True, timeout=3600)
                except subprocess.CalledProcessError as error:
                    details = error.stderr.decode("utf-8", errors="replace").strip()
                    raise ExportTargetError(f"Couldn't export the {mode} mix. {details[-600:]}") from error
                except subprocess.TimeoutExpired as error:
                    raise ExportTargetError(f"Exporting the {mode} mix took too long.") from error
                except OSError as error:
                    raise ExportTargetError(f"Couldn't write the {mode} mix. {error}") from error
                continue
            create_karaoke_video(ffmpeg, mix, content, title, artist, highlight, background, destination,
                                 look=look, layout=layout, extras=extras, annotations=annotations, singer_names=singer_names,
                                 cover=cover)
            rendered[duration] = destination
        if len(modes) > 1 or attachments:
            tracks = chart_tracks(content)
            phrases = describe_phrases(tracks)
            if len(tracks) > 1 and extras.duet != "both":
                phrases = [row for row in phrases if row["lane"] == (0 if extras.duet == "first" else 1)]
            duration = librosa.get_duration(path=mixes[modes[0]].backing)
            with ZipFile(work / "package.zip", "w", ZIP_STORED) as bundle:
                for mode in modes:
                    bundle.write(work / f"{mode}.mp4", f"{song} - Karaoke ({mode}).mp4")
                if "subtitles" in attachments:
                    bundle.writestr(f"{song}.srt", subtitle_file(phrases, duration, singer_names if len(tracks) > 1 else []))
                if "chapters" in attachments:
                    bundle.writestr(f"{song} - Chapters.txt", chapter_file(phrases, annotations, duration))
                if "thumbnail" in attachments:
                    image = video_background(background or cover, (1280, 720), look.background, extras, layout.position)
                    if extras.logo:
                        logo = logo_image(extras.logo)
                        logo.thumbnail((145, 105))
                        image.paste(logo, (60, 55), logo)
                    draw = ImageDraw.Draw(image)
                    for value, y, size, color in ((title, 296, 80, look.lyrics), (artist, 396, 50, look.highlight),
                                                  (extras.brand, 575, 35, look.lyrics)):
                        if value:
                            font = _lyric_font(size)
                            font = _lyric_font(max(1, int(size * min(1, 1070 / max(1, font.getlength(value))))))
                            draw.text((640, y), value, font=font, fill=color, anchor="mm", stroke_width=3, stroke_fill="#121212")
                    buffer = BytesIO()
                    image.save(buffer, format="JPEG", quality=91)
                    bundle.writestr(f"{song} - Thumbnail.jpg", buffer.getvalue())
            os.replace(work / "package.zip", archive)
        os.replace(work / f"{modes[0]}.mp4", output)
