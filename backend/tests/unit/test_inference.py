import sys
from types import SimpleNamespace
from unittest.mock import Mock

from services import inference


def test_directml_serial_session_retries_on_cpu(monkeypatch):
    gpu, cpu = Mock(), Mock()
    gpu.get_providers.return_value = ["DmlExecutionProvider"]
    gpu.run.side_effect = RuntimeError("device lost")
    ort = SimpleNamespace(SessionOptions=Mock, ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL=42),
                          get_available_providers=lambda: ["DmlExecutionProvider", "CPUExecutionProvider"],
                          InferenceSession=Mock(side_effect=[gpu, cpu]))
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.delenv("ULTRASTAR_DEVICE", raising=False)
    session = inference.onnx_session("fcpe.onnx")
    updates = []
    assert inference.run_with_inference_progress(updates.append, session.run, None, {}) is cpu.run.return_value
    assert updates == [
        {"stage": "fcpe.onnx", "device": "GPU (DirectML)"},
        {"stage": "fcpe.onnx", "device": "CPU"},
    ]
    options = ort.InferenceSession.call_args_list[0].kwargs["sess_options"]
    assert options.execution_mode == 42 and not options.enable_mem_pattern
    cached_updates = []
    inference.run_with_inference_progress(cached_updates.append, session.run, None, {})
    assert cached_updates == [{"stage": "fcpe.onnx", "device": "CPU"}]
    assert len(updates) == 2
    assert gpu.run.call_count == 1 and cpu.run.call_count == 2


def test_whisper_retries_on_cpu_and_uses_cuda_for_the_next_request(monkeypatch):
    monkeypatch.delenv("ULTRASTAR_DEVICE", raising=False)
    monkeypatch.setattr(inference, "_whisper_models", {})
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=SimpleNamespace(is_available=lambda: True)))
    monkeypatch.setitem(sys.modules, "ctranslate2", SimpleNamespace(get_cuda_device_count=lambda: 1))
    load = Mock(side_effect=["gpu", "cpu", "gpu"])
    monkeypatch.setitem(sys.modules, "whisperx", SimpleNamespace(load_model=load))
    operation = Mock(side_effect=[RuntimeError("out of memory"), "cpu transcript", "gpu transcript"])
    updates = []
    transcribe = inference.transcribe_with_whisperx
    assert inference.run_with_inference_progress(updates.append, transcribe, "medium", operation) == "cpu transcript"
    assert inference.run_with_inference_progress(updates.append, transcribe, "medium", operation) == "gpu transcript"
    assert [update["device"] for update in updates] == ["GPU (CUDA)", "CPU", "GPU (CUDA)"]
    assert [call.args for call in operation.call_args_list] == [("gpu",), ("cpu",), ("gpu",)]
