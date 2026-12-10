"""Mel-Band RoFormer separation: the spectrogram round trip, the chunk stitching, the model download, cancelling."""

import hashlib

import numpy as np
import pytest

import services.roformer_separation as rs


def test_stft_and_istft_give_the_chunk_back():
    x = np.random.default_rng(0).standard_normal(rs.CHUNK).astype(np.float32)
    assert np.abs(rs.istft(rs.stft(x)) - x).max() < 1e-4


def test_model_input_preserves_stereo_channels_and_float32():
    class EchoSession:
        def run(self, names, inputs):
            data = inputs["mix_spec"]
            assert data.dtype == np.float32
            assert data.shape == (1, 4, rs.BINS, rs.FRAMES)
            return [data]

    channels = np.random.default_rng(42).standard_normal((2, rs.CHUNK)).astype(np.float32)
    result = rs.run_chunk(EchoSession(), *channels)
    np.testing.assert_allclose(result, channels, atol=1e-5)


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


@pytest.mark.parametrize("channels", [1, 2])
def test_native_wav_writes_both_stems_in_blocks(tmp_path, monkeypatch, channels):
    import soundfile as sf

    n = rs.CHUNK + 97
    song = np.random.default_rng(42).uniform(-.8, .8, (n, channels)).astype(np.float32)
    original = tmp_path / "mix.wav"
    sf.write(original, song, rs.SAMPLE_RATE, subtype="FLOAT")
    monkeypatch.setattr(rs, "separate", lambda path, left, right, *args: (left * .25, right * .25))
    voice, backing = rs.separate_vocals(str(original), str(tmp_path), str(tmp_path))
    stereo = np.broadcast_to(song, (n, 2))
    for path, gain in ((voice, .25), (backing, .75)):
        samples, rate = sf.read(path)
        assert rate == rs.SAMPLE_RATE
        np.testing.assert_allclose(samples, stereo * gain, atol=1 / 32768)


def test_inference_chunks_match_whole_track_reflect_padding(monkeypatch):
    song = np.arange(rs.CHUNK + 137, dtype=np.float32)
    observed = []

    def echo(session, left, right):
        observed.append(left.copy())
        return left, right

    monkeypatch.setattr(rs, "run_chunk", echo)
    rs._separate_chunks(None, song, song, None, None)
    padded = np.pad(song, rs.CHUNK - rs.STEP, mode="reflect")
    starts = range(0, len(padded), rs.STEP)
    assert len(observed) == len(starts)
    for chunk, start in zip(observed, starts):
        expected = padded[start:start + rs.CHUNK]
        np.testing.assert_array_equal(chunk, np.pad(expected, (0, rs.CHUNK - len(expected))))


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
