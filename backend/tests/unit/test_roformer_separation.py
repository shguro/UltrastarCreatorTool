"""Mel-Band RoFormer separation: the spectrogram round trip, the chunk stitching, the model download, cancelling."""

import hashlib
import sys
from types import SimpleNamespace
from unittest.mock import Mock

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


def fake_runtime(monkeypatch, cuda_session, cpu_session):
    def load(model_path, sess_options, providers):
        return cpu_session if providers == ["CPUExecutionProvider"] else cuda_session()

    ort = SimpleNamespace(
        get_available_providers=lambda: ["CUDAExecutionProvider", "CPUExecutionProvider"],
        preload_dlls=Mock(),
        SessionOptions=Mock,
        InferenceSession=Mock(side_effect=load),
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.delenv("ULTRASTAR_ROFORMER_DEVICE", raising=False)
    return ort


def test_cuda_error_retries_only_the_failing_chunk_on_cpu(monkeypatch):
    cuda = Mock()
    cuda.get_providers.return_value = ["CUDAExecutionProvider", "CPUExecutionProvider"]
    cuda.run.side_effect = ["first chunk", RuntimeError("GPU allocation failed")]
    cpu = Mock()
    ort = fake_runtime(monkeypatch, lambda: cuda, cpu)
    session = rs._session("model")

    assert session.run(["stems_spec"], {"mix_spec": "first"}) == "first chunk"
    session.run(["stems_spec"], {"mix_spec": "second"})
    session.run(["stems_spec"], {"mix_spec": "third"})

    cuda.disable_fallback.assert_called_once()
    assert cuda.run.call_count == 2
    assert [call.args[1] for call in cpu.run.call_args_list] == [{"mix_spec": "second"}, {"mix_spec": "third"}]
    assert ort.InferenceSession.call_count == 2
    assert ort.InferenceSession.call_args_list[0].kwargs["sess_options"].enable_mem_pattern is True
    assert ort.InferenceSession.call_args_list[1].kwargs["sess_options"].enable_mem_pattern is False


@pytest.mark.parametrize("cuda_disabled", [False, True])
def test_uses_cpu_when_cuda_fails_to_load_or_is_disabled(monkeypatch, cuda_disabled):
    cuda = Mock(side_effect=RuntimeError("GPU unavailable"))
    cpu = Mock()
    fake_runtime(monkeypatch, cuda, cpu)
    if cuda_disabled:
        monkeypatch.setenv("ULTRASTAR_ROFORMER_DEVICE", "cpu")
    assert rs._session("model").run(["stems_spec"], {}) is cpu.run.return_value
    cpu.run.assert_called_once_with(["stems_spec"], {})
    assert cuda.call_count == (0 if cuda_disabled else 1)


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
    starts = range(0, len(song) + rs.CHUNK - rs.STEP, rs.STEP)
    assert len(observed) == len(starts)
    for chunk, start in zip(observed, starts):
        expected = padded[start:start + rs.CHUNK]
        np.testing.assert_array_equal(chunk, np.pad(expected, (0, rs.CHUNK - len(expected))))


def test_skips_inference_for_chunks_that_only_cover_reflected_padding(monkeypatch):
    calls = []

    def echo(session, left, right):
        calls.append(len(left))
        return left, right

    monkeypatch.setattr(rs, "run_chunk", echo)
    # The third chunk starts in trailing padding, 0.5 s after the crop ends.
    song = np.random.default_rng(42).standard_normal(int(9.5 * rs.SAMPLE_RATE), dtype=np.float32)
    progress = []
    left, right = rs._separate_chunks(None, song, song, progress.append, None)
    assert calls == [rs.CHUNK, rs.CHUNK]
    assert progress == [50, 100]
    np.testing.assert_allclose(left, song, atol=1e-6)
    np.testing.assert_allclose(right, song, atol=1e-6)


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
