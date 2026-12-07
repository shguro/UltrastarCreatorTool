import asyncio
from dataclasses import replace
from io import BytesIO

import httpx
from fastapi import FastAPI
from fastapi.responses import JSONResponse, Response, StreamingResponse
from PIL import Image

from services.automatic_video import VideoPipeline, create_router, lan_access, select_lyrics
from services.karaoke_extras import preset_options, save_presets
from utils.error_handler import ServiceError


def fake_pipeline(stages, subtitle_language=""):
    sessions = {}

    async def upload(audio):
        assert audio.filename == "Song.wav"
        assert await audio.read() == b"audio"
        sessions["song"] = {"title": "Song"}
        stages.append("upload")
        return {"session_id": "song"}

    async def youtube_import(vid, **options):
        assert options["subtitle_language"] == subtitle_language
        sessions["song"] = {"artist": "Artist", "title": "Song", "language": "de", "youtube_subtitles": {
            "track": {"language": "de"}, "text": "Ein Lied für dich",
        }}
        stages.append("youtube")
        return StreamingResponse(iter(['data: {"phase":"done","session_id":"song"}\n\n']))

    async def save_background(session_id, background):
        assert background.content_type == "image/png"
        assert (await background.read()).startswith(b"\x89PNG")
        stages.append("background")

    async def separate(session, session_id, send):
        stages.append("separate")
        yield send("heartbeat", percent=50)
        yield send("done", "Vocals extracted successfully!")

    def transcribe(session_id, language, preset):
        assert language is None and preset == "balanced"
        stages.append("transcribe")
        return JSONResponse({"text": "A song for you", "language": "en"})

    async def lyrics_search(session_id, artist, title):
        raise AssertionError("This job should not need LRCLIB")

    async def submit(session_id, lyrics, artist, title, language):
        assert "song" in lyrics if language == "en" else "Lied" in lyrics
        stages.append("lyrics")
        return {"syllable_count": 4}

    def generate(session_id):
        stages.append("chart")

    def save_session(session_id):
        assert sessions[session_id]["automatic_video_job"]["phase"] == "ready"

    async def render(session_id, options, tasks):
        assert options["mix"] == "instrumental"
        assert options["use_background"] == ("background" in stages)
        if "background" in stages:
            assert options["palette"] == "rock"
            assert options["highlight"] == "pitch"

        async def complete():
            sessions[session_id]["karaoke_filename"] = "Song - Karaoke.mp4"
            stages.append("video")

        tasks.add_task(complete)

    async def video(session_id, request, download):
        assert download
        return Response(b"video", media_type="video/mp4")

    async def bundle(session_id):
        raise AssertionError("This job does not have a bundle")

    return VideoPipeline(sessions, youtube_import, upload, separate, transcribe, lyrics_search, submit,
                         generate, save_session, save_background, render, video, bundle)


async def finish_job(client, job_id):
    for _ in range(100):
        status = (await client.get(f"/api/automatic-video/jobs/{job_id}")).json()
        if status["phase"] in ("ready", "error"):
            assert status["phase"] == "ready", status
            return status
        await asyncio.sleep(.01)
    raise AssertionError("Video job did not finish")


def test_lan_accepts_an_audio_job_and_serves_the_result_after_reconnecting(tmp_path):
    stages = []
    preset_path = tmp_path / "presets.json"
    options = preset_options({"highlight": "syllables", "mix": "instrumental", "palette": "rock"})
    save_presets(preset_path, {"rock": {"name": "Rock", "options": options}})
    (tmp_path / "assets").mkdir()
    (tmp_path / "automatic.html").write_text("Automatic video")
    local = FastAPI()

    @local.get("/api/sessions")
    async def private():
        return []

    pipeline = fake_pipeline(stages)
    share = lan_access(local, create_router(pipeline, preset_path), tmp_path, "192.168.1.25")
    image = BytesIO()
    Image.new("RGB", (5, 5)).save(image, format="PNG")

    async def check():
        transport = httpx.ASGITransport(app=share)
        origin = "http://192.168.1.25:8001"
        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            assert (await client.get("/")).text == "Automatic video"
            assert (await client.get("/api/sessions")).status_code == 404
            assert (await client.get("/api/automatic-video/presets")).json()["presets"] == {"rock": "Rock"}
            assert (await client.post("/api/automatic-video/jobs")).status_code == 403
            response = await client.post("/api/automatic-video/jobs", data={"preset": "rock", "highlight": "pitch"},
                                         headers={"X-Ultrastar-Automatic": "1"},
                                         files={"audio": ("Song.wav", b"audio", "audio/wav"),
                                                "image": ("picture.png", image.getvalue(), "application/octet-stream")})
            assert response.status_code == 202
            job_id = response.json()["id"]

        async with httpx.AsyncClient(transport=transport, base_url=origin) as client:
            job = await finish_job(client, job_id)
            assert job["filename"] == "Song - Karaoke.mp4" and "session_id" not in job
            assert (job["lyrics_source"], job["language"]) == ("Transcription", "en")
            result = await client.get(f"/api/automatic-video/jobs/{job_id}/download")
            assert result.headers["content-type"] == "video/mp4" and result.content == b"video"
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8001") as client:
            assert (await client.get("/api/sessions")).status_code == 200

        restarted = FastAPI()
        restarted.include_router(create_router(pipeline, preset_path))
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=restarted), base_url=origin) as client:
            assert (await finish_job(client, job_id))["filename"] == "Song - Karaoke.mp4"
            assert (await client.get(f"/api/automatic-video/jobs/{job_id}/download")).content == b"video"

    asyncio.run(check())
    assert stages == ["upload", "background", "separate", "transcribe", "lyrics", "chart", "video"]


def test_automatic_video_uses_matching_youtube_subtitles(tmp_path):
    stages = []
    app = FastAPI()
    app.include_router(create_router(fake_pipeline(stages), tmp_path / "presets.json"))

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            response = await client.post("/api/automatic-video/jobs", headers={"X-Ultrastar-Automatic": "1"},
                                         data={"url": "https://www.youtube.com/watch?v=jNQXAC9IVRw"})
            assert response.status_code == 202
            job = await finish_job(client, response.json()["id"])
            assert (job["lyrics_source"], job["language"]) == ("YouTube subtitles", "de")

    asyncio.run(check())
    assert stages == ["youtube", "separate", "lyrics", "chart", "video"]


def test_automatic_video_uses_lrclib_when_the_subtitle_language_differs(tmp_path):
    stages = []

    async def lyrics_search(session_id, artist, title):
        assert (session_id, artist, title) == ("song", "Artist", "Song")
        stages.append("lrclib")
        return {"found": True, "text": "A song for you"}

    app = FastAPI()
    pipeline = replace(fake_pipeline(stages, subtitle_language="en"), lyrics_search=lyrics_search)
    app.include_router(create_router(pipeline, tmp_path / "presets.json"))

    async def check():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost") as client:
            response = await client.post("/api/automatic-video/jobs", headers={"X-Ultrastar-Automatic": "1"},
                                         data={"url": "https://www.youtube.com/watch?v=jNQXAC9IVRw", "language": "en"})
            assert response.status_code == 202
            job = await finish_job(client, response.json()["id"])
            assert (job["lyrics_source"], job["language"]) == ("LRCLIB", "en")

    asyncio.run(check())
    assert stages == ["youtube", "separate", "lrclib", "lyrics", "chart", "video"]


def test_automatic_lyrics_fall_back_to_transcription_in_the_selected_language():
    async def lyrics_search(session_id, artist, title):
        raise ServiceError("Lyrics search failed", "LRCLIB is unavailable")

    def transcribe(session_id, language, preset):
        assert language == "fr"
        return JSONResponse({"text": "Une chanson", "language": "fr"})

    pipeline = replace(fake_pipeline([]), sessions={"song": {"artist": "Artist", "title": "Song"}},
                       lyrics_search=lyrics_search, transcribe=transcribe)
    result = asyncio.run(select_lyrics(pipeline, {}, "song", "fr"))
    assert result == ("Une chanson", "fr", "Transcription")


def test_automatic_language_uses_the_language_of_the_published_lyrics(monkeypatch):
    text = "Ein Lied für dich"

    async def lyrics_search(session_id, artist, title):
        return {"found": True, "text": text}

    monkeypatch.setattr("services.automatic_video.text_language", lambda lyrics: "de")
    pipeline = replace(fake_pipeline([]), sessions={"song": {"artist": "Artist", "title": "Song"}},
                       lyrics_search=lyrics_search)
    assert asyncio.run(select_lyrics(pipeline, {}, "song", None)) == (text, "de", "LRCLIB")
