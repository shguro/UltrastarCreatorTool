# Windows Build & Debug

> **Status:** Current · **Last updated:** 2026-12-10

## Prerequisites

1. **Rust** — [rustup.rs](https://rustup.rs) (includes `cargo`)
2. **Visual Studio Build Tools** — "Desktop development with C++" workload
3. **Node.js + npm** — [nodejs.org](https://nodejs.org)
4. **Python 3.10+** — [python.org](https://python.org)
5. **WebView2** — pre-installed on Windows 10/11

---

## First-Time Setup

```powershell
cd C:\Users\retok\Projects\UltrastarCreatorTool

# Create venv and install backend dependencies
python -m venv .venv
.venv\Scripts\activate
pip install -r backend/requirements.txt
pip install pyinstaller

# Install AI packages (bundled into the sidecar at build time — not downloaded by the user)
# The Python CODE must be in the sidecar; model WEIGHTS (~2 GB) are downloaded on first app launch.
# CPU-only PyTorch for the bundled build. See below for local NVIDIA acceleration.
pip install torch torchaudio --index-url https://download.pytorch.org/whl/cpu
pip install whisperx demucs

# Install frontend dependencies
cd frontend
npm install
```

---

## Local NVIDIA GPU acceleration

For WhisperX transcription and word alignment and for Demucs, use CUDA-enabled PyTorch. Match the versions of
PyTorch, TorchAudio and TorchVision already required by your environment. For example, with PyTorch 2.8:

```powershell
python -m pip install torch==2.8.0+cu128 torchaudio==2.8.0+cu128 torchvision==0.23.0+cu128 --index-url https://download.pytorch.org/whl/cu128
$torchLib = python -c "import torch; from pathlib import Path; print(Path(torch.__file__).parent / 'lib')"
$env:PATH = "$torchLib;$env:PATH"
python -c "import torch, ctranslate2; print(torch.cuda.is_available(), ctranslate2.get_cuda_device_count())"
```

Launch the backend from the same shell so CTranslate2 can find the CUDA 12 cuBLAS and cuDNN 9 DLLs.
The backend log records the selected WhisperX and PyTorch devices and any CPU fallback.

### ONNX models

For a local Python backend on an NVIDIA GPU, install the CUDA variant of ONNX Runtime after the other AI
dependencies. The variants share the `onnxruntime` import. New Windows release builds bundle DirectML for ONNX models on compatible AMD, Intel and NVIDIA GPUs. For the same setup locally, replace the CPU wheel with `onnxruntime-directml==1.24.4` after installing WhisperX.

```powershell
python -m pip uninstall -y onnxruntime onnxruntime-directml
python -m pip install "onnxruntime-gpu[cuda,cudnn]==1.24.4"
```

Run the backend from that environment. RoFormer tries CUDA automatically and reports the selected device in the
backend log. The CUDA wheel needs a driver compatible with CUDA 12.8 and several gigabytes of free GPU memory.
For a CPU run in that environment, set `$env:ULTRASTAR_ROFORMER_DEVICE = 'cpu'` before launching the backend.
See the [ONNX Runtime CUDA requirements](https://onnxruntime.ai/docs/execution-providers/CUDA-ExecutionProvider.html).

---

## Update an Existing Checkout

New commits can bring new Python or npm packages; install them before building:

```powershell
cd C:\Users\retok\Projects\UltrastarCreatorTool
git fetch
git checkout feat/forced-alignment   # or the branch you are testing
git pull
.venv\Scripts\activate
pip install -r backend/requirements.txt
cd frontend
npm install
```

---

## Build

Run from project root:

```powershell
cd C:\Users\retok\Projects\UltrastarCreatorTool

# 1. Build Python sidecar
.venv\Scripts\pyinstaller.exe backend/backend.spec --distpath dist-backend --noconfirm --clean

# 2. Copy sidecar to Tauri resources
Remove-Item -Recurse -Force frontend\src-tauri\resources\backend -ErrorAction SilentlyContinue
Copy-Item -Recurse dist-backend\backend frontend\src-tauri\resources\backend

# 3. Set Tauri build target to MSI only
# The NSIS (.exe) installer cannot handle the large sidecar binary.
# Before building, ensure tauri.conf.json has: "targets": ["msi"]
# (The repo has ["dmg"] for Mac; don't commit the change.)

# 4. Build Tauri app
cd frontend
npm run tauri build
```

> **Important:** `tauri.conf.json` must have `"targets": ["msi"]` when building on Windows.
> The NSIS `.exe` installer fails with the Python sidecar due to file size limits.
> On Mac the repo has `"targets": ["dmg"]`; `build_local.sh` builds the `.app` and makes the `.dmg` itself.

Output: `frontend\src-tauri\target\release\bundle\msi\UltrastarCreatorTool_x.x.x_x64_en-US.msi`

---

## Install

Before installing a new build, kill any running instance first (otherwise the installer
cannot overwrite locked DLLs):

```powershell
Stop-Process -Name "backend" -Force -ErrorAction SilentlyContinue
Stop-Process -Name "ultrastar-creator" -Force -ErrorAction SilentlyContinue
```

Then run the `.msi` installer.

---

## Debug / Logs

The backend writes logs to:
```
%LOCALAPPDATA%\com.ultrastar.creator\logs\backend.log
```

**Open in Notepad** (quick read):
```powershell
notepad "$env:LOCALAPPDATA\com.ultrastar.creator\logs\backend.log"
```

**Clear the log** (start fresh before a new test run):
```powershell
Clear-Content "$env:LOCALAPPDATA\com.ultrastar.creator\logs\backend.log"
```

**Simple tail** (fails if the file doesn't exist yet):
```powershell
Get-Content "$env:LOCALAPPDATA\com.ultrastar.creator\logs\backend.log" -Wait -Tail 50
```

**Safe tail** (waits for the file to appear first — use this one):
```powershell
while (-not (Test-Path "$env:LOCALAPPDATA\com.ultrastar.creator\logs\backend.log")) {
    Write-Host "Waiting for backend to start..."; Start-Sleep 1
}
Get-Content "$env:LOCALAPPDATA\com.ultrastar.creator\logs\backend.log" -Wait -Tail 50
```

---

## Clean App Data

To fully reset (remove sessions, uploads, logs):
```powershell
Remove-Item -Recurse -Force "$env:APPDATA\com.ultrastar.creator" -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\com.ultrastar.creator" -ErrorAction SilentlyContinue
```

---

## Full Reset Before a New Build

Run these 4 steps in order before installing a fresh build:

**1. Kill running processes** (so the installer can overwrite locked files):
```powershell
Stop-Process -Name "backend" -Force -ErrorAction SilentlyContinue
Stop-Process -Name "ultrastar-creator" -Force -ErrorAction SilentlyContinue
```

**2. Uninstall the app** via Windows Settings → Apps → UltrastarCreatorTool → Uninstall.

**3. Clean app data** (sessions, logs):
```powershell
Remove-Item -Recurse -Force "$env:APPDATA\com.ultrastar.creator" -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$env:LOCALAPPDATA\com.ultrastar.creator" -ErrorAction SilentlyContinue
```

**4. Delete AI model cache** (optional — only needed to force a full re-download of the ~2 GB models):
```powershell
Remove-Item -Recurse -Force "$env:USERPROFILE\.cache\huggingface" -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force "$env:USERPROFILE\.cache\torch" -ErrorAction SilentlyContinue
```

> Step 4 is not required for normal builds — the new version will find the cached models automatically.

---

## Windows-Specific Differences from macOS

| Topic | macOS | Windows |
|---|---|---|
| Backend binary | `backend` | `backend.exe` |
| Tauri WebView origin | `tauri://localhost` | `http://tauri.localhost` |
| App data dir | `~/Library/Application Support/com.ultrastar.creator` | `%APPDATA%\com.ultrastar.creator` |
| Log dir | `~/Library/Logs/com.ultrastar.creator` | `%LOCALAPPDATA%\com.ultrastar.creator\logs` |
| Build script | `./build_local.sh` | Manual steps above |


## Tauri dev
**backend:
```
cd C:\Users\retok\Projects\UltrastarCreatorTool
.venv\Scripts\activate
cd backend
python main.py
```

**frontend:
```
cd C:\Users\retok\Projects\UltrastarCreatorTool\frontend
npm run tauri dev
```
