"""Run the existing song and video pipeline as a background job."""

import asyncio
import json
import shutil
from dataclasses import dataclass
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Callable
from uuid import uuid4

from fastapi import APIRouter, BackgroundTasks, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, UnidentifiedImageError
from starlette.datastructures import Headers

from services.hyphenation import hyphenate_lyrics
from services.inference import run_with_inference_progress
from services.karaoke_extras import load_presets, preset_options
from services.song_export import ExportTargetError
from services.song_files import upload_filename
from services.ultrastar import parse_language_header
from services.youtube import text_language, video_id
from utils.error_handler import ServiceError
from utils.logger import log


_DEFAULT_OPTIONS = {"mix": "instrumental", "highlight": "syllables", "palette": "automatic"}


@dataclass(frozen=True)
class VideoPipeline:
    sessions: dict
    youtube_import: Callable
    upload: Callable
    separate: Callable
    transcribe: Callable
    lyrics_search: Callable
    submit_lyrics: Callable
    generate: Callable
    save_session: Callable
    save_background: Callable
    render: Callable
    video: Callable
    bundle: Callable


def video_options(presets: dict, preset_id: str, has_background: bool) -> dict:
    if preset_id and preset_id not in presets:
        raise HTTPException(400, "That video preset is no longer available.")
    options = presets[preset_id]["options"] if preset_id else _DEFAULT_OPTIONS
    return {**options, "use_background": has_background}


async def import_youtube(pipeline: VideoPipeline, job: dict, vid: str, language: str | None) -> str:
    stream = await pipeline.youtube_import(vid, subtitle_language=language or "")
    async for event in stream.body_iterator:
        message = json.loads(event.removeprefix("data: "))
        if message["phase"] == "done":
            return message["session_id"]
        if message["phase"] == "error":
            raise RuntimeError(message["message"])
        job.update(message=message["message"], percent=message.get("percent"))
    raise RuntimeError("The YouTube download returned no audio.")


async def select_lyrics(pipeline: VideoPipeline, job: dict, session_id: str,
                        requested_language: str | None) -> tuple[str, str, str]:
    session = pipeline.sessions[session_id]
    subtitles = session.get("youtube_subtitles") or {}
    track_language = (subtitles.get("track") or {}).get("language")
    language = requested_language or session.get("language") or track_language
    if track_language and track_language == language and subtitles.get("text", "").strip():
        return subtitles["text"], language, "YouTube subtitles"

    published = ""
    artist, title = session.get("artist"), session.get("title")
    if artist and title:
        job["message"] = "Looking for published lyrics on LRCLIB…"
        try:
            found = await pipeline.lyrics_search(session_id, artist, title)
        except (ServiceError, json.JSONDecodeError) as error:
            log.info("LRCLIB unavailable for automatic session %s: %s", session_id, error)
        else:
            published = (found.get("text") or "").strip() if found.get("found") else ""
            if published:
                detected = await asyncio.to_thread(text_language, published)
                if requested_language and detected and detected != requested_language:
                    published = ""
                else:
                    language = requested_language or detected or language
                    if language:
                        return published, language, "LRCLIB"

    job["message"] = "Detecting the lyrics language…" if published else "Transcribing the vocals…"
    response = await asyncio.to_thread(run_with_inference_progress, lambda device: job.update(inference=device),
                                       pipeline.transcribe, session_id, language, "balanced")
    transcript = json.loads(response.body)
    language = requested_language or transcript.get("language") or language or "en"
    return (published, language, "LRCLIB") if published else (transcript["text"], language, "Transcription")


async def run_video(pipeline: VideoPipeline, job: dict, options: dict, vid: str | None,
                    audio: UploadFile | None, background: UploadFile | None, language: str | None) -> None:
    job.update(phase="import", message="Importing audio…", percent=None)
    session_id = (await import_youtube(pipeline, job, vid, language) if vid else
                  (await pipeline.upload(audio))["session_id"])
    session = pipeline.sessions[session_id]
    artist = session.get("artist") or "Unknown Artist"
    title = session.get("title") or "Unknown Song"
    job.update(title=title, artist=artist, session_id=session_id)
    if background is not None:
        await pipeline.save_background(session_id, background)

    job.update(phase="vocals", message="Separating vocals with Mel-Band RoFormer…", percent=None)
    def separation_event(phase, message="", **details):
        return {"phase": phase, "message": message, **details}

    async for event in pipeline.separate(session, session_id, separation_event):
        if event["phase"] in ("error", "cancelled"):
            raise RuntimeError(event["message"])
        if event.get("message"):
            job["message"] = event["message"]
        if "percent" in event:
            job["percent"] = event["percent"]
        if "inference" in event:
            job["inference"] = event["inference"]

    job.update(phase="lyrics", message="Preparing the lyrics…", percent=None, inference=None)
    text, language, source = await select_lyrics(pipeline, job, session_id, language)
    if not text.strip():
        raise RuntimeError("No sung lyrics were found in this audio.")
    job["inference"] = {"stage": "Hyphenation", "device": "CPU"}
    lyrics = hyphenate_lyrics(text, language)["hyphenated"]
    submitted = await pipeline.submit_lyrics(session_id, lyrics, artist, title, language)
    if not submitted["syllable_count"]:
        raise RuntimeError("There are no syllables to render in this song.")

    job.update(phase="chart", message="Generating the karaoke chart…", lyrics_source=source, language=language,
               inference=None)
    await asyncio.to_thread(pipeline.generate, session_id)

    job.update(phase="video", message="Rendering the MP4…",
               inference={"stage": "Video encoding (libx264)", "device": "CPU"})
    render_tasks = BackgroundTasks()
    await pipeline.render(session_id, options, render_tasks)
    await render_tasks()
    if session.get("karaoke_error"):
        raise RuntimeError(session["karaoke_error"])
    filename = session.get("karaoke_filename")
    if not filename:
        raise RuntimeError("The video renderer returned no MP4.")
    job.update(phase="ready", message="Your video is ready.", percent=100, filename=filename,
               bundle=bool(session.get("karaoke_bundle")), inference=None)
    session["automatic_video_job"] = {key: value for key, value in job.items() if key != "session_id"}
    pipeline.save_session(session_id)


async def copy_upload(upload: UploadFile, content_type: str | None = None) -> UploadFile:
    # FastAPI closes request files after the response. Own a separate copy for the job.
    headers = Headers({"content-type": content_type}) if content_type else upload.headers
    copy = UploadFile(SpooledTemporaryFile(max_size=1 << 20), filename=upload_filename(upload.filename), headers=headers)
    try:
        await asyncio.to_thread(shutil.copyfileobj, upload.file, copy.file)
        await copy.seek(0)
        return copy
    except BaseException:
        await copy.close()
        raise


def create_router(pipeline: VideoPipeline, preset_path: Path) -> APIRouter:
    router = APIRouter(prefix="/api/automatic-video")
    jobs = {}
    tasks = set()
    queue = asyncio.Lock()

    def find_job(job_id):
        if job_id in jobs:
            return jobs[job_id]
        for session_id, session in pipeline.sessions.items():
            saved = session.get("automatic_video_job") or {}
            if saved.get("id") == job_id:
                return {**saved, "session_id": session_id}
        raise HTTPException(404, "Video job not found.")

    def status(job):
        progress = pipeline.sessions.get(job.get("session_id"), {}).get("generation_progress") or {}
        result = {key: value for key, value in job.items() if key != "session_id"}
        if job["phase"] == "chart":
            result.update(step=progress.get("step"), percent=progress.get("percent"),
                          inference=progress.get("inference"))
        return result

    @router.get("/presets")
    async def presets():
        from services.karaoke_video import color_presets

        return {"presets": {key: preset["name"] for key, preset in load_presets(preset_path).items()},
                "palettes": {key: preset["label"] for key, preset in color_presets().items()},
                "language_selection": True}

    @router.post("/jobs", status_code=202)
    async def start(request: Request, url: str = Form(""), preset: str = Form(""),
                    audio: UploadFile | None = File(None), image: UploadFile | None = File(None),
                    mix: str = Form(""), palette: str = Form(""), highlight: str = Form(""), language: str = Form("")):
        if request.headers.get("x-ultrastar-automatic") != "1":
            raise HTTPException(403, "Open the automatic video page to start a job.")
        vid = video_id(url.strip()) if url.strip() else None
        if (url.strip() and not vid) or bool(vid) == bool(audio and audio.filename):
            raise HTTPException(400, "Provide one YouTube link or one audio file.")
        requested_language, second_language = parse_language_header(language)
        if language and (not requested_language or second_language):
            raise HTTPException(400, "Choose one supported song language.")
        image_type = None
        if image and image.filename:
            try:
                with Image.open(image.file, formats=["JPEG", "PNG", "WEBP"]) as picture:
                    image_type = Image.MIME[picture.format]
                    picture.verify()
            except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as error:
                raise HTTPException(400, "Choose a valid JPG, PNG or WebP background image.") from error
            await image.seek(0)
        options = video_options(load_presets(preset_path), preset, image_type is not None)
        overrides = {key: value for key, value in (("mix", mix), ("palette", palette), ("highlight", highlight)) if value}
        if overrides:
            try:
                options = preset_options({**options, **overrides})
            except ExportTargetError as error:
                raise HTTPException(400, str(error)) from error
        audio_copy = await copy_upload(audio) if audio and audio.filename else None
        try:
            image_copy = await copy_upload(image, image_type) if image_type else None
        except BaseException:
            if audio_copy:
                await audio_copy.close()
            raise

        job_id = uuid4().hex
        job = jobs[job_id] = {"id": job_id, "phase": "queued", "message": "Waiting to start…"}

        async def work():
            try:
                async with queue:
                    await run_video(pipeline, job, options, vid, audio_copy, image_copy, requested_language)
            except (HTTPException, ServiceError, RuntimeError) as error:
                log.exception("Automatic video job %s failed", job_id)
                job.update(phase="error", message=str(getattr(error, "detail", None) or error), percent=None)
            except Exception:
                log.exception("Automatic video job %s failed", job_id)
                job.update(phase="error", message="Video creation failed. Check the backend log.", percent=None)
            finally:
                for source in (audio_copy, image_copy):
                    if source is not None:
                        await source.close()

        task = asyncio.create_task(work())
        tasks.add(task)
        task.add_done_callback(tasks.discard)
        return status(job)

    @router.get("/jobs/{job_id}")
    async def job_status(job_id: str):
        return status(find_job(job_id))

    @router.get("/jobs/{job_id}/download")
    async def download(job_id: str, request: Request, bundle: bool = False):
        job = find_job(job_id)
        if job["phase"] != "ready" or (bundle and not job["bundle"]):
            raise HTTPException(404, "The requested video file is not ready.")
        if bundle:
            return await pipeline.bundle(job["session_id"])
        return await pipeline.video(job["session_id"], request, download=True)

    return router


def lan_access(local_app: FastAPI, router: APIRouter, dist: Path, lan_host: str):
    """The LAN socket only serves the automatic UI and its job API."""
    share = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    share.include_router(router)
    share.mount("/assets", StaticFiles(directory=dist / "assets"), name="automatic-assets")

    @share.get("/")
    @share.get("/automatic.html")
    async def page():
        return FileResponse(dist / "automatic.html", headers={"Cache-Control": "no-store"})

    async def dispatch(scope, receive, send):
        if scope["type"] == "lifespan" or scope["server"][0] in ("127.0.0.1", "::1"):
            await local_app(scope, receive, send)
        elif scope["server"][0] == lan_host:
            request = Request(scope)
            expected_host = f"{lan_host}:{scope['server'][1]}"
            expected_origin = f"http://{expected_host}"
            if request.headers.get("host") != expected_host:
                await Response(status_code=421)(scope, receive, send)
            elif request.headers.get("origin") not in (None, expected_origin):
                await Response(status_code=403)(scope, receive, send)
            else:
                await share(scope, receive, send)
        else:
            response = Response(status_code=404)
            await response(scope, receive, send)

    return dispatch
