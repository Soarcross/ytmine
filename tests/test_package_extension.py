import importlib.util
import json
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "package_extension", ROOT / "scripts" / "package_extension.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_zip_has_no_key_and_the_right_files(tmp_path):
    source = json.loads((ROOT / "extension" / "manifest.json").read_text(encoding="utf-8"))
    target = _load().package(tmp_path)
    assert target.name == f"ytmine-extension-{source['version']}.zip"
    with zipfile.ZipFile(target) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
    assert "key" not in manifest
    assert {k: v for k, v in source.items() if k != "key"} == manifest
    expected = {
        p.relative_to(ROOT / "extension").as_posix()
        for p in (ROOT / "extension").rglob("*")
        if p.is_file()
        and not any(part.startswith(".") for part in p.relative_to(ROOT / "extension").parts)
    }
    assert names == expected
    assert {"manifest.json", "background.js", "content.js", "overlay.js"} <= names
    assert not any(name.split("/")[-1].startswith(".") for name in names)
