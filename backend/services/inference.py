"""Hardware selection and CPU retry for local inference."""
import os
from contextvars import ContextVar
from threading import Lock

from utils.logger import log_step


_progress_reporter = ContextVar("inference_progress_reporter", default=None)
_ONNX_DEVICES = {
    "CPUExecutionProvider": "CPU",
    "CUDAExecutionProvider": "GPU (CUDA)",
    "DmlExecutionProvider": "GPU (DirectML)",
}


def run_with_inference_progress(report, operation, *args, **kwargs):
    token = _progress_reporter.set(report)
    try:
        return operation(*args, **kwargs)
    finally:
        _progress_reporter.reset(token)


def report_inference(stage, device="CPU"):
    report = _progress_reporter.get()
    if report is not None:
        report({"stage": stage, "device": device})


def report_torch_inference(stage, device):
    import torch

    if str(device).split(":", 1)[0] == "cuda":
        device = "GPU (ROCm)" if getattr(getattr(torch, "version", None), "hip", None) else "GPU (CUDA)"
    else:
        device = {"cpu": "CPU", "mps": "GPU (Metal)"}.get(str(device), str(device))
    report_inference(stage, device)


class _FallbackSession:
    def __init__(self, session, cpu_factory, stage, provider, label):
        self.session = session
        self.cpu_factory = cpu_factory
        self.stage = stage
        self.provider = provider
        self.label = label
        self.lock = Lock()

    def run(self, names, inputs):
        if self.cpu_factory is None:
            report_inference(self.stage, _ONNX_DEVICES[self.provider])
            return self.session.run(names, inputs)
        # DirectML permits one active Run per session. Serialize the fallback transition too.
        with self.lock:
            report_inference(self.stage, _ONNX_DEVICES[self.provider])
            if self.cpu_factory is not None:
                try:
                    return self.session.run(names, inputs)
                except Exception as error:
                    log_step("INFERENCE", f"{self.label} failed, retrying on CPU: {error}")
                self.session = None
                self.provider = "CPUExecutionProvider"
                self.session = self.cpu_factory()
                self.cpu_factory = None
            return self.session.run(names, inputs)


def onnx_session(path, *, roformer=False, stage=None):
    import onnxruntime as ort

    stage = stage or os.path.basename(path)

    def load(provider):
        report_inference(stage, _ONNX_DEVICES[provider])
        cuda = provider == "CUDAExecutionProvider"
        options = ort.SessionOptions()
        providers = ["CPUExecutionProvider"]
        if roformer:
            options.enable_cpu_mem_arena = False
            options.enable_mem_pattern = cuda
            options.intra_op_num_threads = min(16, os.cpu_count() or 1)
        if cuda:
            ort.preload_dlls()
            settings = {"use_tf32": "0", "arena_extend_strategy": "kSameAsRequested"}
            if roformer:
                options.add_session_config_entry("session.disable_prepacking", "1")
                settings["cudnn_conv_use_max_workspace"] = "0"
            providers.insert(0, (provider, settings))
        elif provider == "DmlExecutionProvider":
            options.enable_mem_pattern = False
            options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
            providers.insert(0, provider)
        return ort.InferenceSession(path, sess_options=options, providers=providers)

    def cpu():
        return load("CPUExecutionProvider")

    def cpu_session():
        return _FallbackSession(cpu(), None, stage, "CPUExecutionProvider", os.path.basename(path))

    if os.getenv("ULTRASTAR_DEVICE") == "cpu" or (roformer and os.getenv("ULTRASTAR_ROFORMER_DEVICE") == "cpu"):
        return cpu_session()
    for provider in ("CUDAExecutionProvider", "DmlExecutionProvider"):
        if provider not in ort.get_available_providers():
            continue
        try:
            session = load(provider)
            if provider in session.get_providers():
                session.disable_fallback()
                label = f"{os.path.basename(path)} ({provider})"
                log_step("INFERENCE", label)
                return _FallbackSession(session, cpu, stage, provider, label)
            del session
        except Exception as error:
            log_step("INFERENCE", f"{provider} could not load {os.path.basename(path)}: {error}")
    return cpu_session()

_whisper_lock = Lock()
_whisper_models = {}


def transcribe_with_whisperx(name, operation):
    import ctranslate2
    import torch
    import whisperx

    with _whisper_lock:
        gpu = os.getenv("ULTRASTAR_DEVICE") != "cpu" and torch.cuda.is_available()
        if gpu:
            try:
                if ctranslate2.get_cuda_device_count():
                    report_inference(f"WhisperX transcription ({name})", "GPU (CUDA)")
                    log_step("WHISPERX", f"Transcribing with {name} on CUDA (float16)")
                    model = whisperx.load_model(name, "cuda", compute_type="float16")
                    try:
                        return operation(model)
                    finally:
                        del model
            except Exception as error:
                log_step("WHISPERX", f"CUDA failed, retrying {name} on CPU: {error}")
        report_inference(f"WhisperX transcription ({name})", "CPU")
        log_step("WHISPERX", f"Transcribing with {name} on CPU (int8)")
        if name not in _whisper_models:
            _whisper_models[name] = whisperx.load_model(name, "cpu", compute_type="int8")
        return operation(_whisper_models[name])


def torch_operation(label, operation, *, stage):
    import torch

    if os.getenv("ULTRASTAR_DEVICE") != "cpu" and torch.cuda.is_available():
        try:
            report_torch_inference(stage, "cuda")
            log_step(label, "Running PyTorch inference on GPU")
            return operation("cuda")  # PyTorch also uses this device name on ROCm.
        except Exception as error:
            log_step(label, f"GPU failed, retrying on CPU: {error}")
    log_step(label, "Running PyTorch inference on CPU")
    report_inference(stage, "CPU")
    return operation("cpu")


def align_with_whisperx(language, segments, audio):
    import whisperx

    def align(device):
        model, metadata = whisperx.load_align_model(language_code=language, device=device)
        return whisperx.align(segments, model, metadata, audio, device, return_char_alignments=True)

    return torch_operation("WHISPERX", align, stage="WhisperX word alignment")
