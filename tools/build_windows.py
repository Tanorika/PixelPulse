"""Build a portable windowless EXE, with dynamically replaceable Qt libraries."""

from __future__ import annotations

from importlib.metadata import distributions
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent


def generate_icon() -> Path:
    pixels = json.loads((ROOT / "pixelpulse" / "assets" / "pixels.json").read_text(encoding="utf-8"))
    icons = ROOT / "tools" / "generated"
    icons.mkdir(parents=True, exist_ok=True)
    icon = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(icon)
    cells = {(x, y) for y, row in enumerate(pixels["heart"]) for x, value in enumerate(row) if value == "#"}
    for x, y in cells:
        for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            if (x + dx, y + dy) not in cells:
                px, py = 6 + (x + dx) * 4, 10 + (y + dy) * 4
                draw.rectangle((px, py, px + 3, py + 3), fill="#1e1e1e")
    for x, y in cells:
        color = "#7dd4ff" if x < 4 and y < 4 else "#3588b3" if x > 8 or y > 6 else "#4cc2ff"
        draw.rectangle((6 + x * 4, 10 + y * 4, 9 + x * 4, 13 + y * 4), fill=color)
    draw.rectangle((14, 18, 21, 21), fill="#e5f7ff")
    ico_path = icons / "pixelpulse.ico"
    icon.save(ico_path, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)])
    return ico_path


def licenses() -> None:
    folder = ROOT / "tools" / "generated" / "licenses"
    folder.mkdir(parents=True, exist_ok=True)
    inventory = []
    seen = set()
    for distribution in distributions():
        name = distribution.metadata.get("Name", "")
        normalized = name.casefold().replace("_", "-")
        if normalized in seen:
            continue
        if normalized not in {"bleak", "python-osc", "pyside6", "pyside6-essentials", "shiboken6", "typing-extensions", "async-timeout", "pyinstaller"} \
                and not normalized.startswith("winrt-"):
            continue
        seen.add(normalized)
        inventory.append({"name":name, "version":distribution.version,
                          "license":distribution.metadata.get("License-Expression") or distribution.metadata.get("License", "")})
        destination = folder / (name + "-" + distribution.version)
        destination.mkdir(exist_ok=True)
        (destination / "METADATA.txt").write_text(distribution.read_text("METADATA") or "", encoding="utf-8")
        for file in distribution.files or []:
            if "license" in str(file).casefold() or Path(str(file)).name.casefold().startswith(("copying", "notice")):
                source = Path(distribution.locate_file(file))
                if source.is_file():
                    shutil.copyfile(source, destination / Path(str(file)).name)
    (folder / "dependency-inventory.json").write_text(json.dumps(inventory, indent=2), encoding="utf-8")
    vendored = ROOT / "tools" / "licenses"
    if not (vendored / "LGPL-3.0-only.txt").exists() or not (vendored / "GPL-3.0-only.txt").exists():
        raise SystemExit("Missing vendored Qt license texts; run tools/collect_qt_licenses.py first.")
    shutil.copytree(vendored, folder, dirs_exist_ok=True)
    for path in (Path(sys.base_prefix) / "LICENSE.txt", Path(sys.base_prefix) / "LICENSE"):
        if path.exists():
            shutil.copyfile(path, folder / "Python-LICENSE.txt")
            break
    (folder / "THIRD-PARTY-NOTICES.md").write_text('''# Third-party notices

PixelPulse uses Python, Bleak, python-osc, PyWinRT, PySide6/Shiboken6 and Qt.
Exact installed versions and wheel metadata are in dependency-inventory.json and the package subdirectories.

Qt and PySide6/Shiboken6 are distributed under the LGPL version 3 option. The LGPL and GPL base license texts are included.
Qt/PySide6 DLLs are dynamically linked in the _internal folder and may be replaced with compatible modified versions.
Do not remove recipients' rights to replace/debug these libraries in a downstream product license.

Corresponding source for Qt 6.8.1:
https://download.qt.io/archive/qt/6.8/6.8.1/submodules/qtbase-everywhere-src-6.8.1.tar.xz
Qt for Python source and build instructions:
https://code.qt.io/cgit/pyside/pyside-setup.git/
https://doc.qt.io/qtforpython-6/building_from_source/index.html
PyWinRT source and MIT license:
https://github.com/pywinrt/pywinrt
Bleak source:
https://github.com/hbldh/bleak
python-osc source:
https://github.com/attwad/python-osc

The application contains no bundled third-party font. It uses the recipient's Windows system fonts.
Avatar SDK, Modular Avatar and lilToon are external Unity project dependencies and are not bundled in this desktop archive.
''', encoding="utf-8")


def build() -> None:
    if sys.platform != "win32":
        raise SystemExit("Build the Windows executable on Windows.")
    generate_icon()
    licenses()
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "PixelPulse.spec"], cwd=ROOT, check=True)
    application = ROOT / "dist" / "PixelPulse"
    for doc in ("README.md", "使用说明.md"):
        doc_path = ROOT / doc
        if doc_path.exists():
            shutil.copyfile(doc_path, application / doc)
    # A visible license folder is provided alongside the executable as well.
    shutil.copytree(ROOT / "tools" / "generated" / "licenses", application / "licenses", dirs_exist_ok=True)
    release = ROOT / "release"
    release.mkdir(exist_ok=True)
    archive = release / "PixelPulse-Windows-v1.0.0.zip"
    with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as output:
        for file in application.rglob("*"):
            if file.is_file():
                output.write(file, file.relative_to(application.parent))
    print(archive)


if __name__ == "__main__":
    build()
