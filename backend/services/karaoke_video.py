"""Render sing-along videos from lyric timings in seconds."""

import math
import os
import subprocess
import unicodedata
from functools import lru_cache
from itertools import groupby
from pathlib import Path
from tempfile import TemporaryDirectory

from services.song_export import ExportTargetError
from services.ultrastar import clean_syllable, strip_added_hyphens

HIGHLIGHTS = ("syllables", "words", "dot")


_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 0
ScaledBorderAndShadow: yes
YCbCr Matrix: TV.709

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Current,Arial,84,&H0073ED45,&H00FFFFFF,&H00130F0B,&H00130F0B,-1,0,0,0,100,100,0,0,1,3,0,5,120,120,0,1
Style: Next,Arial,54,&H00A89886,&H00A89886,&H00130F0B,&H00130F0B,0,0,0,0,100,100,0,0,1,2,0,2,120,120,210,1
Style: Title,Arial,92,&H00FFFFFF,&H00FFFFFF,&H00130F0B,&H00130F0B,-1,0,0,0,100,100,0,0,1,2,0,5,120,120,0,1
Style: Artist,Arial,50,&H0073ED45,&H0073ED45,&H00130F0B,&H00130F0B,0,0,0,0,100,100,0,0,1,2,0,2,120,120,300,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

_LEAD_IN = 160  # centiseconds
_LINE_HOLD = 45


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
            if text.strip() in ("~", "~-"):
                if track and track[-1]["line_index"] == phrase:
                    track[-1]["end"] = max(track[-1]["end"], end)
                    if text.endswith(" "):
                        track[-1]["syllable"] = track[-1]["syllable"].rstrip() + " "
            elif text.strip():
                track.append({"syllable": text, "start": start, "end": end, "line_index": phrase})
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


def _words(line: list[tuple]) -> list[tuple]:
    words = []
    previous_text = ""
    for text, onset, offset in line:
        if words and not (previous_text.endswith(" ") or text.startswith(" ")):
            syllables, start, end = words.pop()
            words.append((syllables + text, start, max(end, offset)))
        else:
            words.append((text, onset, offset))
        previous_text = text
    return words


@lru_cache(maxsize=2)
def _dot_font(font_size: int):
    from PIL import ImageFont

    for font_file in ("arialbd.ttf", "Arial Bold.ttf", "DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(font_file, font_size)
        except OSError:
            continue
    return ImageFont.load_default(size=font_size)


def _dot_events(words: list[tuple], start: int, end: int, center_y: int, font_size: int) -> list[str]:
    font = _dot_font(font_size)
    font_name = font.getname()[0]
    widths = [font.getlength(text.strip()) for text, _, _ in words]
    spacing = font.getlength("  ")
    total_width = sum(widths) + spacing * (len(words) - 1)
    scale = min(1, 1640 / max(total_width, 1))
    x = (1920 - total_width * scale) / 2
    directions = (unicodedata.bidirectional(character) for text, _, _ in words for character in text)
    rtl = next((direction for direction in directions if direction in ("L", "R", "AL")), "L") != "L"
    events = []
    for index, ((text, onset, offset), width) in enumerate(zip(words, widths)):
        center = round(x + width * scale / 2)
        if rtl:
            center = 1920 - center
        x += (width + spacing) * scale
        text_style = rf"{{\an5\pos({center},{center_y})\fn{font_name}\fs{int(font_size * scale)}\1c&HFFFFFF&}}"
        events.append(_dialogue(start, end, "Current", text_style + _ass_text(text.strip())))
        next_onset = words[index + 1][1] if index + 1 < len(words) else end
        dot_end = min(end, next_onset, offset + _LINE_HOLD)
        dot_y = center_y - round(font_size * scale / 2) - 25
        dot_style = rf"{{\an5\move({center},{dot_y - 22},{center},{dot_y},0,160)\fs34}}"
        events.append(_dialogue(max(start, onset), dot_end, "Current", dot_style + "●"))
    return events


def build_subtitles(timings: list[dict], title: str, artist: str, duration: float,
                    highlight: str = "syllables", *, lane: int | None = None) -> str:
    """Make ASS events with one current phrase and a preview of the following phrase."""
    limit = round(duration * 100)
    lines = []
    for _, syllables in groupby(timings, key=lambda row: row["line_index"]):
        line = []
        for row in syllables:
            start, end = row["start"], row["end"]
            if not (math.isfinite(start) and math.isfinite(end) and start < duration and end > 0):
                continue
            start = max(0, round(start * 100), line[-1][1] if line else 0)
            line.append((row["syllable"], start, max(start + 1, round(end * 100))))
        if line:
            lines.append(line)
    if not lines:
        raise ExportTargetError("No lyric timings overlap the instrumental track.")

    intro_end = max(0, lines[0][0][1] - _LEAD_IN) if lane is None else 0
    events = [_dialogue(0, intro_end, "Title", _ass_text(title)),
              _dialogue(0, intro_end, "Artist", _ass_text(artist))]
    previous_end = 0
    center_y = 540 if lane is None else 325 + lane * 360
    font_size = 84 if lane is None else 68
    current_style = "" if lane is None else rf"{{\pos(960,{center_y})\fs{font_size}}}"
    next_style = "" if lane is None else rf"{{\an5\pos(960,{center_y + 122})\fs46}}"
    for index, line in enumerate(lines):
        next_line = lines[index + 1] if index + 1 < len(lines) else []
        next_start = next_line[0][1] if next_line else limit
        start = max(previous_end, line[0][1] - _LEAD_IN)
        end = min(limit, next_start, max(syllable[2] for syllable in line) + _LINE_HOLD)
        if end <= start:
            continue
        if highlight == "dot":
            events.extend(_dot_events(_words(line), start, end, center_y, font_size))
        else:
            units = _words(line) if highlight == "words" else line
            # Explicit offsets preserve pauses. Word color changes at onset; syllable color wipes across.
            tag = "k" if highlight == "words" else "kf"
            following = [part[1] for part in units[1:]] + [end]
            highlighted = "".join(
                rf"{{\kt{max(0, onset - start)}\{tag}{max(1, min(offset, next_onset) - onset)}}}{_ass_text(text)}"
                for (text, onset, offset), next_onset in zip(units, following)
            ).rstrip()
            events.append(_dialogue(start, end, "Current", current_style + highlighted))
        if next_line:
            upcoming = _ass_text("".join(part[0] for part in next_line).strip())
            events.append(_dialogue(max(start, next_start - 450), end, "Next", next_style + upcoming))
        previous_end = end
    return _ASS_HEADER + "".join(events)


def render_video(ffmpeg: str, instrumental: str, subtitles: str, output: Path, duration: float,
                 background: bytes | None = None) -> None:
    """Encode the instrumental and subtitles, then publish the complete MP4 atomically."""
    output = output.resolve()
    try:
        with TemporaryDirectory(prefix="karaoke-", dir=output.parent) as work_dir:
            work = Path(work_dir)
            (work / "lyrics.ass").write_text(subtitles, encoding="utf-8")
            partial = work / "karaoke.mp4"
            video_input = ["-f", "lavfi", "-i", "color=c=0x101827:s=1920x1080:r=30"]
            video_filter = "ass=lyrics.ass"
            if background is not None:
                (work / "background.jpg").write_bytes(background)
                video_input = ["-loop", "1", "-framerate", "30", "-i", "background.jpg"]
                video_filter = ("scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
                                "setsar=1,format=yuv420p,drawbox=c=black@0.36:t=fill,ass=lyrics.ass")
            command = [
                ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", *video_input,
                "-i", os.path.abspath(instrumental), "-map", "0:v:0", "-map", "1:a:0",
                "-vf", video_filter,
                "-c:v", "libx264", "-profile:v", "high", "-preset", "fast", "-crf", "19",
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


def create_karaoke_video(ffmpeg: str, instrumental: str, content: str, title: str, artist: str,
                         highlight: str, background: bytes | None, output: Path) -> None:
    """Render the saved editor chart over its instrumental track."""
    import librosa

    tracks = chart_tracks(content)
    duration = librosa.get_duration(path=instrumental)
    subtitles = _ASS_HEADER
    for index, timings in enumerate(tracks):
        lane = index if len(tracks) > 1 else None
        events = build_subtitles(timings, title, artist, duration, highlight, lane=lane)
        subtitles += events.removeprefix(_ASS_HEADER)
    render_video(ffmpeg, instrumental, subtitles, output, duration, background)
