# PyInstaller spec for the Tala backend (Phase 6, P1). Build with scripts\build-backend.ps1.
# One-folder, console exe (Electron needs stdin/stdout), no UPX (antivirus false positives).
# Output: dist/tala-backend/tala-backend.exe + _internal/, which electron-builder copies to resources/backend.
from PyInstaller.utils.hooks import collect_all, collect_data_files, copy_metadata

datas = collect_data_files("faster_whisper")  # assets/silero_vad_v6.onnx (vad_filter=True)
datas += copy_metadata("tala")  # /health reads the version from the dist-info
datas += copy_metadata("hf_xet")  # huggingface_hub finds xet by its dist-info, as in dev
binaries = []
hiddenimports = [
    "_portaudiowpatch",  # PyAudioWPatch's C extension, imported by name
    "uvicorn.logging",
    "uvicorn.loops.auto",
    "uvicorn.protocols.http.auto",
    "uvicorn.lifespan.on",
]
for pkg in ("onnxruntime", "ctranslate2", "av", "pyaudiowpatch"):  # native DLLs and data
    d, b, h = collect_all(pkg)
    datas, binaries, hiddenimports = datas + d, binaries + b, hiddenimports + h

a = Analysis(
    ["tala/__main__.py"],  # absolute imports only, so it runs as the entry script
    pathex=["."],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # Dev and build tools that fsspec.conftest and setuptools hooks would otherwise drag in (CI installs .[dev,build]).
    excludes=[
        "tkinter",
        "pytest",
        "_pytest",
        "pluggy",
        "iniconfig",
        "py",
        "pygments",
        "setuptools",
        "pkg_resources",
        "_distutils_hack",
        "jaraco",
    ],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="tala-backend",
    console=True,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="tala-backend", upx=False)
