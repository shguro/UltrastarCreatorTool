import numpy as np
import pytest

from services import bpm_detection as bpm


@pytest.mark.parametrize("mix_path", ["mix.wav", None])
def test_tempo_and_phase_decode_audio_once(monkeypatch, mix_path):
    audio = np.arange(20)
    trimmed = audio[2:]
    sample_rate = 22050
    loads = []
    tracks = []

    def load(path, *, sr):
        loads.append(path)
        assert sr == sample_rate
        return audio, sr

    def beat_track(*, y, sr, **kwargs):
        assert sr == sample_rate
        tracks.append((y, kwargs))
        return np.array([100.0]), np.array([1, 26, 51, 76])

    monkeypatch.setattr(bpm.librosa, "load", load)
    monkeypatch.setattr(bpm.librosa.effects, "trim", lambda y, top_db: (trimmed, (2, 20)))
    monkeypatch.setattr(bpm.librosa.beat, "beat_track", beat_track)
    monkeypatch.setattr(bpm, "_detect_bpm_essentia", lambda path: [])

    tempo, phase = bpm.detect_bpm_and_phase("vocals.wav", mix_path)

    assert loads == [mix_path or "vocals.wav"]
    assert len(tracks) == 2
    assert tracks[0][0] is trimmed and tracks[0][1] == {}
    assert tracks[1][0] is audio and tracks[1][1] == {"bpm": 200.0}
    assert tempo == 400.0
    assert 0 < phase < 0.3


def test_silent_audio_uses_tempo_fallback(monkeypatch):
    monkeypatch.setattr(bpm, "_detect_bpm_essentia", lambda path: [])
    monkeypatch.setattr(bpm, "_detect_bpm_librosa", lambda y, sr: [("librosa-beat_track", 0.0)])
    assert bpm._detect_bpm("silent.wav", np.zeros(2048), 22050) == 240.0
