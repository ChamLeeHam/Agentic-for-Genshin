"""Fetch the pinned public plugin and its source/notices; no local launcher required."""
import argparse
import hashlib
import io
import json
from pathlib import Path
import zipfile
import requests


def fetch(url, expected=None):
    if not url.startswith("https://"):
        raise ValueError("Only HTTPS sources are allowed")
    response = requests.get(url, timeout=(8, 40))
    response.raise_for_status()
    raw = response.content
    if len(raw) > 4_000_000:
        raise ValueError("Pinned plugin/source archive is unexpectedly large")
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError("Upstream file does not match the pinned SHA-256")
    return raw


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="D:/Apps/GenshinAssistantPluginPackages/FuFuPlugin")
    args = parser.parse_args()
    target = Path(args.output).resolve()
    if target.drive.upper() != "D:" or target == Path("D:/"):
        raise ValueError("Use a dedicated plugin package directory on D:")
    lock = json.loads((Path(__file__).resolve().parents[1] / "packaging/FuFuPlugin.lock.json").read_text("utf-8"))
    binary = fetch(lock["binary_url"], lock["binary_archive_sha256"])
    with zipfile.ZipFile(io.BytesIO(binary)) as archive:
        dll = archive.read(lock["dll"])
    if hashlib.sha256(dll).hexdigest() != lock["dll_sha256"]:
        raise ValueError("Plugin DLL does not match the pinned SHA-256")
    files = {lock["dll"]: dll,
             "plugin-source.zip": fetch(lock["source_url"], lock["source_archive_sha256"]),
             "LICENSE-AGPL-3.0.txt": fetch(lock["license_url"]),
             "MinHook-source.zip": fetch(lock["minhook_source_url"], lock["minhook_source_sha256"]),
             "LICENSE-MinHook.txt": fetch(lock["minhook_license_url"])}
    manifest = {"name": lock["name"], "dll": lock["dll"], "version": lock["version"],
                "dll_sha256": lock["dll_sha256"], "license": "AGPL-3.0",
                "source_commit": lock["source_commit"], "source_archive": "plugin-source.zip",
                "source_archive_sha256": lock["source_archive_sha256"],
                "binary_origin": lock["binary_url"], "upstream_archive_sha256": lock["binary_archive_sha256"],
                "binary_matches_upstream_archive": True, "binary_reproducible_build_verified": False,
                "minhook_source_url": lock["minhook_source_url"], "minhook_source_sha256": lock["minhook_source_sha256"]}
    files["manifest.json"] = json.dumps(manifest, indent=2).encode("utf-8")
    files["NOTICE.txt"] = ("FuFuPlugin: Copyright (c) FufuLauncher Dev Team. AGPL-3.0.\n"
                           "Unmodified DLL; plugin source and full license accompany this package.\n"
                           "Upstream: https://github.com/FufuLauncher/FufuLauncher.UnlockerIsland\n"
                           "MinHook: Copyright (C) 2009-2017 Tsuda Kageyu. MIT license.\n"
                           "Windows startup/loading code: independently implemented in native_injector/.\n").encode()
    target.mkdir(parents=True, exist_ok=True)
    for name, data in files.items():
        path = target / name
        if path.exists() and path.read_bytes() != data:
            raise FileExistsError(f"Existing package differs: {name}; use a new directory")
        if not path.exists():path.write_bytes(data)
    print(json.dumps({"package": str(target), "sha256": lock["dll_sha256"], "files": len(files)}))


if __name__ == "__main__":
    main()
