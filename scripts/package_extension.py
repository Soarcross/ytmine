"""Zip the browser extension for the Chrome Web Store and Edge Add-ons.

    python scripts/package_extension.py [--out DIR]

Writes dist/ytmine-extension-<version>.zip and prints its path. The version comes from
extension/manifest.json. The "key" field is removed from the manifest inside the zip, because
the stores refuse uploads that contain it. Dot-files are left out. Standard library only.
"""

from __future__ import annotations

import argparse
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXTENSION = ROOT / "extension"


def package(out_dir: Path, extension: Path = EXTENSION) -> Path:
    manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
    version = manifest["version"]
    manifest.pop("key", None)
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / f"ytmine-extension-{version}.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(extension.rglob("*")):
            relative = path.relative_to(extension)
            if not path.is_file() or any(part.startswith(".") for part in relative.parts):
                continue
            name = relative.as_posix()
            if name == "manifest.json":
                archive.writestr(name, json.dumps(manifest, indent=2) + "\n")
            else:
                archive.write(path, name)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", type=Path, default=ROOT / "dist", help="output folder")
    print(package(parser.parse_args().out))


if __name__ == "__main__":
    main()
