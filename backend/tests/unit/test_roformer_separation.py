"""Mel-Band RoFormer separation: the spectrogram round trip, the chunk stitching, the model download, cancelling."""

import hashlib

import numpy as np
import pytest

import services.roformer_separation as rs


def test_stft_and_istft_give_the_chunk_back():
    x = np.random.default_rng(0).standard_normal(rs.CHUNK).astype(np.float32)
    assert np.abs(rs.istft(rs.stft(x)) - x).max() < 1e-4


def test_chunks_are_stitched_back_seamlessly(monkeypatch):
    # a model that returns the mix itself: the stitched result must be the input again (crossfades sum to 1)
    model_session = object()
    loaded_models = []

    def load_model(model_path):
        loaded_models.append(model_path)
        return model_session

    def echo_chunk(session, left, right):
        assert session is model_session
        return left, right

    monkeypatch.setattr(rs, "_session", load_model)
    monkeypatch.setattr(rs, "run_chunk", echo_chunk)
    n = int(rs.SAMPLE_RATE * 21.3)
    left = np.sin(np.arange(n) / 50).astype(np.float32)
    right = np.cos(np.arange(n) / 70).astype(np.float32)
    seen = []
    out_left, out_right = rs.separate("model", left, right, on_progress=seen.append)
    assert len(out_left) == n and np.abs(out_left - left).max() < 1e-5 and np.abs(out_right - right).max() < 1e-5
    assert seen[-1] == 100
    assert loaded_models == ["model"]


def test_cancel_stops_between_chunks(monkeypatch):
    monkeypatch.setattr(rs, "_session", lambda model_path: object())
    monkeypatch.setattr(rs, "run_chunk", lambda session, left, right: (left, right))
    samples = np.zeros(rs.CHUNK * 3, np.float32)
    seen = []
    with pytest.raises(rs.Cancelled):
        rs.separate("model", samples, samples, on_progress=seen.append, cancelled=lambda: bool(seen))
    assert len(seen) == 1 and seen[0] < 100


@pytest.mark.parametrize("error", [MemoryError(), RuntimeError("ONNX Runtime: bad allocation")])
def test_model_memory_errors_suggest_using_demucs(monkeypatch, error):
    def load_model(model_path):
        raise error

    monkeypatch.setattr(rs, "_session", load_model)
    samples = np.zeros(1, np.float32)
    with pytest.raises(rs.SeparationMemoryError, match="Demucs") as raised:
        rs.separate("model", samples, samples)
    assert raised.value.__cause__ is error


class TestDownload:
    def fake(self, tmp_path, monkeypatch, data=b"model bytes"):
        source = tmp_path / "model.onnx"
        source.write_bytes(data)
        monkeypatch.setattr(rs, "MODEL_URL", source.as_uri())
        monkeypatch.setattr(rs, "MODEL_SHA256", hashlib.sha256(data).hexdigest())
        monkeypatch.setattr(rs, "MODEL_BYTES", len(data))
        return str(tmp_path / "models")

    def test_installs_the_checked_model(self, tmp_path, monkeypatch):
        models = self.fake(tmp_path, monkeypatch)
        assert not rs.is_downloaded(models)
        assert rs.download(models) == rs.model_path(models) and rs.is_downloaded(models)

    def test_a_damaged_download_is_refused_and_removed(self, tmp_path, monkeypatch):
        models = self.fake(tmp_path, monkeypatch)
        monkeypatch.setattr(rs, "MODEL_SHA256", "0" * 64)
        with pytest.raises(RuntimeError, match="damaged"):
            rs.download(models)
        assert not rs.is_downloaded(models) and not (tmp_path / "models" / rs.MODEL_FILE).with_suffix(".onnx.part").exists()
