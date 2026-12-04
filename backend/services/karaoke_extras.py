"""Optional video settings, song annotations and companion exports."""

import base64
import binascii
import hashlib
import json
import math
import os
from collections import Counter
from dataclasses import asdict, dataclass
from io import BytesIO
from itertools import groupby
from pathlib import Path
from tempfile import NamedTemporaryFile

from services.song_export import ExportTargetError


@dataclass(frozen=True)
class VideoExtras:
    countdown: bool = False
    countdown_size: int = 78
    title_countdown: bool = True
    slide: bool = False
    pitch_guide: bool = False
    pause: str = "off"
    pause_seconds: int = 6
    dim: int = 36
    gradient: bool = False
    intro: str = "automatic"
    intro_cover: bool = False
    intro_seconds: int = 3
    outro_seconds: int = 0
    credits: str = ""
    brand: str = ""
    logo: str = ""
    section_style: bool = False
    chorus_color: str = "#ff635f"
    chorus_size: int = 110
    chorus_strength: int = 85
    duet: str = "both"
    duet_swap: bool = False
    duet_colors: bool = False
    singer_one: str = "#65dafa"
    singer_two: str = "#ffa8eb"
    singer_labels: bool = False


DEFAULT_EXTRAS = VideoExtras()
ATTACHMENTS = ("thumbnail", "subtitles", "chapters")


def export_choices(values: dict) -> tuple[list[str], list[str]]:
    from services.karaoke_video import MIX_TRACKS

    choices = []
    for key, allowed in (("variants", tuple(MIX_TRACKS)), ("attachments", ATTACHMENTS)):
        items = values.get(key, [])
        if not isinstance(items, list) or len(items) > len(allowed) or any(item not in allowed for item in items):
            raise ExportTargetError("Choose supported video versions and companion files.")
        choices.append(sorted(set(items)))
    return tuple(choices)


def preset_options(values: dict) -> dict:
    from services.karaoke_video import COLOR_PRESETS, HIGHLIGHTS, MIX_TRACKS, _percentage, select_layout, select_look

    if not isinstance(values, dict):
        raise ExportTargetError("Choose valid preset options.")
    highlight, mix, palette = (values.get(key) for key in ("highlight", "mix", "palette"))
    if highlight not in HIGHLIGHTS or mix not in tuple(MIX_TRACKS) or palette not in (*COLOR_PRESETS, "automatic", "custom"):
        raise ExportTargetError("Choose valid preset colors, lyric effects and a mix.")
    variants, attachments = export_choices(values)
    return {
        "highlight": highlight, "mix": mix, "palette": palette, "use_background": values.get("use_background") is True,
        "vocal_percent": _percentage(values.get("vocal_percent", 30), "Vocal level"),
        "backing_percent": _percentage(values.get("backing_percent", 100), "Instrumental level"),
        "look": asdict(select_look(values.get("look", {}))), "layout": asdict(select_layout(values.get("layout", {}))),
        "extras": asdict(video_extras(values.get("extras", {}))), "variants": variants, "attachments": attachments,
    }


def video_extras(values: dict) -> VideoExtras:
    if not isinstance(values, dict):
        raise ExportTargetError("Choose valid video extras.")
    settings = asdict(DEFAULT_EXTRAS)
    choices = {"pause": ("off", "label", "progress"), "intro": ("automatic", "off", "custom"),
               "duet": ("both", "first", "second")}
    ranges = {"pause_seconds": (4, 30), "dim": (0, 90), "intro_seconds": (1, 15), "outro_seconds": (0, 15),
              "chorus_size": (80, 125), "chorus_strength": (0, 100), "countdown_size": (44, 128)}
    for key, default in settings.items():
        value = values.get(key, default)
        if key in choices:
            valid = value in choices[key]
        elif key in ranges:
            low, high = ranges[key]
            valid = type(value) is int and low <= value <= high
        elif isinstance(default, bool):
            valid = type(value) is bool
        elif default.startswith("#"):
            valid = isinstance(value, str) and len(value) == 7 and value.startswith("#") and all(
                char in "0123456789abcdefABCDEF" for char in value[1:]
            )
        elif key == "logo":
            valid = isinstance(value, str) and len(value) <= 350_000
            if valid and value:
                logo_image(value)
        else:
            valid = isinstance(value, str) and len(value) <= 100
        if not valid:
            raise ExportTargetError(f"Invalid video option: {key.replace('_', ' ')}.")
        settings[key] = value
    return VideoExtras(**settings)


def describe_phrases(tracks: list[list[dict]]) -> list[dict]:
    phrases = []
    for lane, track in enumerate(tracks):
        occurrences = Counter()
        for _, group in groupby(track, key=lambda row: row["line_index"]):
            parts = list(group)
            words = []
            previous = ""
            for part in parts:
                text = part["syllable"]
                if not words or previous.endswith(" ") or text.startswith(" "):
                    words.append("")
                words[-1] += text.strip()
                previous = text
            text = " ".join(words)
            occurrences[text] += 1
            identity = hashlib.sha256(f"{lane}:{occurrences[text]}:{text}".encode()).hexdigest()[:20]
            phrases.append({"id": identity, "lane": lane, "words": words, "text": text,
                            "start": parts[0]["start"], "end": max(part["end"] for part in parts)})
    return phrases


def validate_annotations(values: dict, phrases: list[dict], existing: dict) -> dict:
    if not isinstance(values, dict):
        raise ExportTargetError("Choose valid video lyric annotations.")
    annotations = {}
    for phrase in phrases:
        key = phrase["id"]
        row = values.get(key, {})
        if not isinstance(row, dict):
            raise ExportTargetError("Choose valid settings for each lyric line.")
        breaks, section, label = row.get("breaks", []), row.get("section", ""), row.get("label", "")
        if (not isinstance(breaks, list) or any(type(word) is not int or not 0 < word < len(phrase["words"]) for word in breaks)
                or section not in ("", "verse", "chorus", "bridge", "instrumental")
                or not isinstance(label, str) or len(label) > 80):
            raise ExportTargetError("Check the lyric break positions and section names.")
        if breaks or section or label.strip():
            annotations[key] = {"breaks": sorted(set(breaks))[:2], "section": section, "label": " ".join(label.split())}
    # Keep temporarily unmatched annotations so undoing a lyric edit can restore them.
    present = {phrase["id"] for phrase in phrases}
    return {**{key: row for key, row in existing.items() if key not in present}, **annotations}


def select_preview_start(value, default: float, duration: float) -> float:
    if value is None:
        return default
    if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
        raise ExportTargetError("Enter a valid preview start time in seconds.")
    return min(round(value, 2), max(0, duration - min(1.0, duration)))


def _clock(seconds: float) -> str:
    minutes, seconds = divmod(int(max(0, seconds)), 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}" if hours else f"{minutes:02}:{seconds:02}"


def subtitle_file(phrases: list[dict], duration: float, names: list[str]) -> str:
    def timestamp(value):
        seconds, milliseconds = divmod(round(max(0, value) * 1000), 1000)
        minutes, seconds = divmod(seconds, 60)
        hours, minutes = divmod(minutes, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02},{milliseconds:03}"

    phrases = [row for row in phrases if row["start"] < duration and row["end"] > 0]
    phrases.sort(key=lambda row: row["start"])
    points = sorted({max(0, min(duration, row[key])) for row in phrases for key in ("start", "end")})
    cues = []
    for start, end in zip(points, points[1:]):
        active = [row for row in phrases if row["start"] < end and row["end"] > start]
        if active:
            lines = [f'{names[row["lane"]]}: {row["text"]}' if names else row["text"] for row in active]
            cues.append(f"{len(cues)+1}\n{timestamp(start)} --> {timestamp(end)}\n" + "\n".join(lines))
    return "\n\n".join(cues) + ("\n" if cues else "")


def chapter_file(phrases: list[dict], annotations: dict, duration: float) -> str:
    chapters = {}
    for row in sorted(phrases, key=lambda row: row["start"]):
        annotation = annotations.get(row["id"], {})
        label = annotation.get("label") or annotation.get("section", "").title()
        if label and row["start"] < duration:
            chapters.setdefault(int(max(0, row["start"])), label)
    if 0 not in chapters:
        chapters[0] = "Intro"
    return "\n".join(f"{_clock(start)} {chapters[start]}" for start in sorted(chapters)) + "\n"


def save_presets(path: Path, presets: dict) -> None:
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as file:
        temporary = Path(file.name)
    try:
        temporary.write_text(json.dumps(presets, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def load_presets(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def video_background(background, size, color, options: VideoExtras, position: str):
    from PIL import Image, ImageOps

    if background:
        with Image.open(BytesIO(background)) as original:
            canvas = ImageOps.fit(ImageOps.exif_transpose(original).convert("RGB"), size)
    else:
        canvas = Image.new("RGB", size, color)
    if background and options.dim:
        canvas = Image.blend(canvas, Image.new("RGB", size), options.dim / 100)
    if options.gradient:
        mask = Image.new("L", (1, size[1]))
        center = {"upper": .33, "center": .52, "lower": .72}[position] * size[1]
        width = .30 * size[1]
        mask.putdata([round(145 * max(0, 1 - abs(y - center) / width) ** 2) for y in range(size[1])])
        canvas.paste("black", (0, 0, *size), mask.resize(size))
    return canvas


def logo_image(value: str):
    from PIL import Image

    try:
        prefix, encoded = value.split(",", 1)
        if prefix != "data:image/png;base64":
            raise ValueError
        with Image.open(BytesIO(base64.b64decode(encoded, validate=True))) as image:
            if image.format != "PNG" or max(image.size) > 512:
                raise ValueError
            return image.convert("RGBA")
    except (ValueError, OSError, binascii.Error, Image.DecompressionBombError) as error:
        raise ExportTargetError("Choose a valid logo image.") from error
