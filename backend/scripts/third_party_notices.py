# ruff: noqa: E501  (license names, URLs and the notice prose read better unwrapped)
"""Writes THIRD_PARTY_NOTICES.md at the repo root: everything the Tala installer bundles, with licenses.

Run it after any dependency change, from the backend folder, with the dev venv, frontend/node_modules
installed and the backend bundle built (it reads the installed packages, so it lists the versions this
PC builds with, and it checks the bundle against them):

    .venv\\Scripts\\python.exe scripts\\third_party_notices.py

No network needed: every license text the packages don't ship is stored in scripts/notices/.
"""

import ast
import json
import re
import subprocess
import sys
from importlib.metadata import (
    Distribution,
    PackageNotFoundError,
    distribution,
    packages_distributions,
)
from pathlib import Path

import av
from packaging.requirements import Requirement

REPO = Path(__file__).resolve().parents[2]
BACKEND = REPO / "backend"
FRONTEND = REPO / "frontend"
OUT = REPO / "THIRD_PARTY_NOTICES.md"
NOTICES = Path(__file__).resolve().parent / "notices"
SOURCES = Path(__file__).resolve().parent / "gpl-sources.txt"
RELEASES = "https://github.com/Lolillya/tala-meeting-summarizer/releases"
LICENSE_FILE = re.compile(r"(^|/)(LICEN[CS]E|COPYING|NOTICE|ThirdPartyNotices)[^/]*$", re.I)

# The native table and gpl-sources.txt describe this PyAV wheel. Change them together with the av pin.
AV_VERSION, FFMPEG_VERSION = "18.1.1", "8.1.3"

# (name, license, comes with, source link, stored license texts in scripts/notices/)
NATIVE: list[tuple[str, str, str, str, tuple[str, ...]]] = [
    (
        f"FFmpeg {FFMPEG_VERSION} (libavcodec, libavformat, libavutil, libswresample and others), with the pyav-ffmpeg patches",
        "Reports LGPL-3.0-or-later, but links GPL-2.0-or-later x264 and x265, so this build is distributed under the GPL",
        "PyAV (av)",
        "https://ffmpeg.org/download.html",
        ("GPL-2.0", "GPL-3.0", "LGPL-3.0"),
    ),
    (
        "x264 (core 165)",
        "GPL-2.0-or-later",
        "PyAV (av)",
        "https://code.videolan.org/videolan/x264",
        ("GPL-2.0",),
    ),
    (
        "x265 4.3",
        "GPL-2.0-or-later",
        "PyAV (av)",
        "https://bitbucket.org/multicoreware/x265_git",
        ("GPL-2.0",),
    ),
    (
        "LAME (bwlame 4.1.0), linked into libavcodec",
        "LGPL-2.0-or-later",
        "PyAV (av)",
        "https://github.com/basswood-io/bwlame",
        ("lame",),
    ),
    (
        "libiconv 1.19 (libiconv-2.dll)",
        "LGPL-2.1-or-later",
        "PyAV (av)",
        "https://www.gnu.org/software/libiconv/",
        ("LGPL-2.1",),
    ),
    (
        "libiconv 1.19, linked into lxml",
        "LGPL-2.1-or-later",
        "lxml",
        "https://www.gnu.org/software/libiconv/",
        ("LGPL-2.1",),
    ),
    (
        "libxml2 2.11.9, linked into lxml (text: under lxml in the Python licenses below)",
        "MIT",
        "lxml",
        "https://gitlab.gnome.org/GNOME/libxml2",
        (),
    ),
    (
        "libxslt 1.1.45, linked into lxml (text: under lxml in the Python licenses below)",
        "MIT",
        "lxml",
        "https://gitlab.gnome.org/GNOME/libxslt",
        (),
    ),
    (
        "dav1d 1.5.4",
        "BSD-2-Clause",
        "PyAV (av)",
        "https://code.videolan.org/videolan/dav1d",
        ("dav1d",),
    ),
    (
        "libvpx 1.17.0",
        "BSD-3-Clause",
        "PyAV (av)",
        "https://chromium.googlesource.com/webm/libvpx",
        ("libvpx", "libvpx-patents"),
    ),
    (
        "SVT-AV1 4.3.0",
        "BSD-3-Clause-Clear",
        "PyAV (av)",
        "https://gitlab.com/AOMediaCodec/SVT-AV1",
        ("svt-av1", "svt-av1-patents"),
    ),
    (
        "libvmaf 3.2.1",
        "BSD-2-Clause-Patent",
        "PyAV (av)",
        "https://github.com/Netflix/vmaf",
        ("libvmaf",),
    ),
    ("libvpl 2.17", "MIT", "PyAV (av)", "https://github.com/intel/libvpl", ("libvpl",)),
    ("opus 1.6.1", "BSD-3-Clause", "PyAV (av)", "https://opus-codec.org", ("opus",)),
    (
        "libwebp 1.6.0, libsharpyuv",
        "BSD-3-Clause",
        "PyAV (av)",
        "https://chromium.googlesource.com/webm/libwebp",
        ("libwebp", "libwebp-patents"),
    ),
    ("zlib", "Zlib", "PyAV (av)", "https://zlib.net", ("zlib",)),
    (
        "GCC runtime (libgcc_s, libstdc++)",
        "GPL-3.0-or-later WITH GCC-exception-3.1",
        "PyAV (av)",
        "https://gcc.gnu.org",
        ("GPL-3.0", "gcc-exception-3.1"),
    ),
    (
        "mingw-w64 winpthreads",
        "MIT AND BSD-3-Clause",
        "PyAV (av)",
        "https://www.mingw-w64.org",
        ("winpthreads",),
    ),
    ("PortAudio", "MIT", "PyAudioWPatch", "https://www.portaudio.com", ("portaudio",)),
    ("OpenBLAS (scipy-openblas)", "BSD-3-Clause", "numpy", "https://www.openblas.net", ()),
    (
        "Intel OpenMP runtime (libiomp5md.dll); the text is the license in Intel's own intel-openmp package",
        "Intel End User License Agreement for Developer Tools",
        "ctranslate2",
        "https://www.intel.com/content/www/us/en/developer/articles/license/end-user-license-agreement.html",
        ("intel-openmp",),
    ),
    (
        "NVIDIA cuDNN loader (cudnn64_9.dll); Tala loads it only on a PC with an NVIDIA GPU and CUDA, and otherwise runs on the CPU",
        "NVIDIA cuDNN Software License Agreement",
        "ctranslate2",
        "https://docs.nvidia.com/deeplearning/cudnn/backend/latest/reference/eula.html",
        ("cudnn",),
    ),
    (
        "Silero VAD model (silero_vad_v6.onnx)",
        "MIT",
        "faster-whisper",
        "https://github.com/snakers4/silero-vad",
        ("silero-vad",),
    ),
    (
        "Microsoft Visual C++ runtime and Universal C runtime",
        "Microsoft Visual C++ Redistributable license",
        "Python, numpy, onnxruntime",
        "https://visualstudio.microsoft.com/license-terms/",
        (),
    ),
]


def stored(name: str) -> str:
    p = NOTICES / f"{name}.txt"
    if not p.is_file():
        sys.exit(f"missing license text {p}")
    return p.read_text("utf-8")


def norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def check_versions() -> None:
    if (av.__version__, av.ffmpeg_version_info) != (AV_VERSION, FFMPEG_VERSION):
        sys.exit(
            f"PyAV {av.__version__} with FFmpeg {av.ffmpeg_version_info} is installed, but the notices describe "
            f"PyAV {AV_VERSION} with FFmpeg {FFMPEG_VERSION}. Update NATIVE here and scripts/gpl-sources.txt "
            "(from pyav-ffmpeg's scripts/pkg.py at the new tag), then change AV_VERSION and FFMPEG_VERSION."
        )


def check_bundle(listed: set[str]) -> None:
    """Fail when the built backend ships a Python distribution these notices don't list."""
    toc = BACKEND / "build/tala-backend/PYZ-00.toc"
    internal = BACKEND / "dist/tala-backend/_internal"
    if not toc.is_file() or not internal.is_dir():
        sys.exit("no backend bundle to check: run backend\\scripts\\build-backend.ps1 first")
    modules = {m[0].split(".")[0] for m in ast.literal_eval(toc.read_text("utf-8"))[1]}
    shipped: set[str] = set()
    for p in internal.iterdir():
        if p.name.endswith(".dist-info"):
            shipped.add(norm(p.name.removesuffix(".dist-info").rsplit("-", 1)[0]))
        else:
            modules.add(p.name.split(".")[0])
    owners = packages_distributions()
    for m in modules:
        shipped.update(norm(d) for d in owners.get(m, []))
    missing = sorted(shipped - listed - {"tala"})
    if missing:
        sys.exit(
            "the backend bundle ships distributions that are not in the notices: "
            + ", ".join(missing)
            + ". Add dev tools to the excludes in tala-backend.spec, or to tala's dependencies if the app needs them."
        )


def python_packages() -> list[Distribution]:
    seen: dict[str, Distribution] = {}

    def walk(name: str) -> None:
        key = norm(name)
        if key in seen:
            return
        try:
            d = distribution(name)
        except PackageNotFoundError:
            return
        seen[key] = d
        for r in d.requires or []:
            req = Requirement(r)
            if req.marker and not req.marker.evaluate({"extra": ""}):
                continue  # extras (dev, build) never reach the bundle
            walk(req.name)

    walk("tala")
    seen.pop("tala")
    return sorted(seen.values(), key=lambda d: d.name.lower())


def py_license(d: Distribution) -> str:
    m = d.metadata
    if m.get("License-Expression"):
        return m["License-Expression"]
    if m.get("License") and len(m["License"]) < 40:  # a name, not the whole text
        return m["License"]
    cls = [c.split(" :: ")[-1] for c in m.get_all("Classifier") or [] if c.startswith("License ::")]
    first = (m.get("License") or "").strip().splitlines()
    return " OR ".join(cls) or (first[0] if first else "unknown")


def py_texts(d: Distribution) -> list[str]:
    texts = []
    for f in d.files or []:
        if LICENSE_FILE.search(str(f)) and not str(f).endswith((".py", ".pyc", ".rst")):
            texts.append(Path(str(d.locate_file(f))).read_text("utf-8", errors="replace"))
    if (
        not texts and (NOTICES / f"{d.name.lower()}.txt").is_file()
    ):  # the wheel ships none: the stored upstream text
        texts.append(stored(d.name.lower()))
    if not texts:
        sys.exit(f"no license text for {d.name}: store it as scripts/notices/{d.name.lower()}.txt")
    return texts


def npm_packages() -> list[tuple[str, str, str, Path]]:
    run = subprocess.run(
        "npm ls --omit=dev --all --json --long",
        cwd=FRONTEND,
        shell=True,
        capture_output=True,
        text=True,
    )
    try:
        tree = json.loads(run.stdout)
    except json.JSONDecodeError:
        tree = None
    if run.returncode or not isinstance(
        tree, dict
    ):  # npm ls also exits 1 for missing or invalid installs
        sys.exit(
            f"npm ls failed in frontend/ (run `npm ci` there first):\n{(run.stderr or run.stdout)[:600]}"
        )
    found: dict[tuple[str, str], tuple[str, str, str, Path]] = {}

    def walk(deps: dict) -> None:  # type: ignore[type-arg]
        for name, info in (deps or {}).items():
            if info.get("version") and not name.startswith(
                "@types/"
            ):  # type definitions only: nothing ships
                key = (name, info["version"])
                if key not in found:
                    # the path npm gives, so a nested copy of another version is read from where it lives
                    folder = Path(info.get("path") or FRONTEND / "node_modules" / name)
                    pkg = json.loads((folder / "package.json").read_text("utf-8"))
                    found[key] = (name, info["version"], pkg.get("license", "?"), folder)
            walk(info.get("dependencies", {}))

    walk(tree.get("dependencies", {}))
    electron = json.loads((FRONTEND / "node_modules/electron/package.json").read_text("utf-8"))
    found[("electron", electron["version"])] = (
        "electron",
        electron["version"],
        electron["license"],
        FRONTEND / "node_modules/electron",
    )
    return sorted(found.values(), key=lambda p: (p[0], p[1]))


def npm_text(folder: Path) -> str:
    for p in sorted(folder.iterdir()):
        if LICENSE_FILE.search(p.name) and p.is_file():
            return p.read_text("utf-8", errors="replace")
    pkg = json.loads((folder / "package.json").read_text("utf-8"))
    if (
        pkg.get("license") == "MIT"
    ):  # some packages ship no LICENSE file: the MIT text, their author
        author = pkg.get("author")
        author = author.get("name") if isinstance(author, dict) else author
        body = re.split(r"\r?\n\r?\n", (REPO / "LICENSE").read_text("utf-8"), maxsplit=2)[2]
        return f"MIT License\n\nCopyright (c) {author or pkg['name'] + ' authors'}\n\n{body}"
    sys.exit(f"no license text in {folder}")


def source_archives() -> list[tuple[str, str]]:
    rows = []
    for line in SOURCES.read_text("utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            _sha, name, url = line.split()
            rows.append((name, url))
    return rows


def main() -> None:
    check_versions()
    texts: dict[str, list[str]] = {}  # license text -> the components it covers

    def add(text: str, who: str) -> None:
        covered = texts.setdefault(text.strip().replace("\r\n", "\n"), [])
        if who not in covered:  # one package can ship the same text twice
            covered.append(who)

    py_rows = []
    pkgs = python_packages()
    check_bundle({norm(d.name) for d in pkgs})
    for d in pkgs:
        py_rows.append(f"| {d.name} | {d.version} | {py_license(d)} |")
        for t in py_texts(d):
            add(t, f"{d.name} {d.version}")
    base = Path(sys.base_prefix) / "LICENSE.txt"
    add(base.read_text("utf-8"), f"Python {sys.version_info.major}.{sys.version_info.minor}")

    npm_rows = []
    for name, version, lic, folder in npm_packages():
        npm_rows.append(f"| {name} | {version} | {lic} |")
        add(npm_text(folder), f"{name} {version}")
    add(npm_text(FRONTEND / "node_modules/tailwindcss"), "Tailwind CSS (generated stylesheet)")

    native_rows = []
    for n, lic, via, url, files in NATIVE:
        native_rows.append(f"| {n} | {lic} | {via} | <{url}> |")
        for f in files:
            add(stored(f), n.split(" (")[0].split(",")[0].split(" linked")[0])

    archives = source_archives()
    parts = [
        "# Third-party notices",
        "",
        "Tala itself is released under the MIT license (see [LICENSE](LICENSE)). The Tala installer also contains the open-source components below. Each one keeps its own license, and those licenses apply to that component, not to Tala.",
        "",
        "This file is generated by `backend/scripts/third_party_notices.py` from the packages Tala is built with. Don't edit it by hand.",
        "",
        "## Source code for the GPL and LGPL parts",
        "",
        f"The audio decoder in Tala's backend comes from the PyAV wheel, which bundles FFmpeg {FFMPEG_VERSION} as built by the pyav-ffmpeg project. That build reports LGPL-3.0-or-later, but it links the GPL-2.0-or-later libraries x264 and x265, so this libavcodec build is distributed under the GPL. It also links LAME (LGPL-2.0-or-later) and ships libiconv (LGPL-2.1-or-later). The lxml wheel statically links its own copy of libiconv 1.19. pyav-ffmpeg applies patches to FFmpeg, x265 and other libraries; they are in the pyav-ffmpeg archive below. Tala uses these wheels as published and adds no changes of its own.",
        "",
        f"The exact source of these libraries, as used to build the bundled versions, is attached to each Tala release on GitHub: <{RELEASES}>. Each archive has the file name shown here, and a SHA-256 checksum is checked before it is attached.",
        "",
        "| Archive | Upstream URL |",
        "|---|---|",
        *[f"| {name} | <{url}> |" for name, url in archives],
        "",
        "The pyav-ffmpeg archive holds the build scripts and the patches. Upstream source for the other libraries is linked in the table below.",
        "",
        "tqdm is partly under the MPL-2.0. Its source is at <https://github.com/tqdm/tqdm>. The source of every Python package listed below is on <https://pypi.org>.",
        "",
        "## Python runtime",
        "",
        f"The backend runs on Python {sys.version_info.major}.{sys.version_info.minor} (PSF-2.0, with the licenses of the libraries Python bundles), packaged with PyInstaller. PyInstaller's bootloader is GPL-2.0 with an exception that allows distributing programs built with it under any license.",
        "",
        "## Python packages (backend)",
        "",
        "| Package | Version | License |",
        "|---|---|---|",
        *py_rows,
        "",
        "## Native libraries inside those packages",
        "",
        "| Library | License | Comes with | Source |",
        "|---|---|---|---|",
        *native_rows,
        "",
        "## App window (Electron and JavaScript)",
        "",
        "Electron includes Chromium and Node.js. Their licenses are in `LICENSE.electron.txt` and `LICENSES.chromium.html`, next to `Tala.exe` in the install folder.",
        "",
        "| Package | Version | License |",
        "|---|---|---|",
        *npm_rows,
        "",
        "The Inter and JetBrains Mono fonts are under the SIL Open Font License 1.1. Tailwind CSS (MIT) generates part of the app's stylesheet at build time.",
        "",
        "## License texts",
        "",
        "The components a license text covers are named above that text.",
        "",
    ]
    for text, who in texts.items():
        parts += [
            "---",
            "",
            "**" + "; ".join(who) + "**",
            "",
            "```text",
            text.replace("```", "'''"),
            "```",
            "",
        ]
    OUT.write_text("\n".join(parts), encoding="utf-8", newline="\n")
    print(f"wrote {OUT} ({OUT.stat().st_size // 1024} KB, {len(texts)} license texts)")


if __name__ == "__main__":
    main()
