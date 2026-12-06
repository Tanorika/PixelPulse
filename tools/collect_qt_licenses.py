"""Vendor license texts and copyright notices from Qt's exact source release."""

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
from pathlib import Path
import posixpath
import re
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "tools" / "licenses"
QT = "https://code.qt.io/cgit/qt/qtbase.git/"
VERSION = "v6.8.1"


def fetch(path: str) -> bytes:
    url = QT + "plain/" + urllib.parse.quote(path, safe="/") + "?h=" + VERSION
    for attempt in range(2):
        try:
            with urllib.request.urlopen(url, timeout=12) as response:
                return response.read()
        except Exception:
            if attempt:
                raise


def collect() -> None:
    OUT.mkdir(exist_ok=True)
    names = json.loads((OUT / "qt-license-files.json").read_text())
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(fetch, "LICENSES/" + name): name for name in names if not (OUT / name).exists()}
        for future in as_completed(futures):
            name = futures[future]
            (OUT / name).write_bytes(future.result())
    print("Qt license texts collected", flush=True)
    url = "https://api.github.com/repos/qt/qtbase/git/trees/" + VERSION + "?recursive=1"
    with urllib.request.urlopen(url, timeout=20) as response:
        tree = json.load(response)
    paths = {item["path"] for item in tree["tree"] if item["type"] == "blob"}
    attribution_paths = sorted(p for p in paths if p.endswith("qt_attribution.json"))
    records = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(fetch, path): path for path in attribution_paths}
        for future in as_completed(futures):
            path = futures[future]
            raw = future.result().decode("utf-8")
            try:
                records[path] = json.loads(raw, strict=False)
            except json.JSONDecodeError:
                # Some upstream attribution records contain multiline strings
                # or nonstandard JSON. Preserve the complete original notice.
                files = re.findall(r'"LicenseFiles?"\s*:\s*"([^"]+)"', raw)
                records[path] = {"RawAttribution": raw, "LicenseFiles": files}
    (OUT / "Qt-6.8.1-attributions.json").write_text(json.dumps(records, indent=2, ensure_ascii=False), encoding="utf-8")
    licenses = set()
    for path, data in records.items():
        for item in data if isinstance(data, list) else [data]:
            file_names = item.get("LicenseFiles", item.get("LicenseFile", []))
            if isinstance(file_names, str):
                file_names = [file_names]
            for name in file_names:
                source = posixpath.normpath(posixpath.join(posixpath.dirname(path), name))
                if source in paths:
                    licenses.add(source)
    mapping = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {pool.submit(fetch, path): path for path in licenses}
        for future in as_completed(futures):
            path = futures[future]
            name = "source-" + hashlib.sha256(path.encode()).hexdigest()[:10] + "-" + posixpath.basename(path)
            (OUT / name).write_bytes(future.result())
            mapping[path] = name
    (OUT / "Qt-6.8.1-license-sources.json").write_text(json.dumps(mapping, indent=2), encoding="utf-8")
    print(f"Qt {VERSION}: {len(names)} license texts, {len(records)} attribution records, {len(mapping)} source license files", flush=True)


if __name__ == "__main__":
    collect()
