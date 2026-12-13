#!/usr/bin/env python3
"""Verify a clean Supermodel core candidate and package immutable release assets."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def git(*args: str) -> str:
    return subprocess.check_output(["git", "-C", str(ROOT), *args], text=True).strip()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_candidate(candidate: Path) -> tuple[dict, str, list[dict]]:
    config = json.loads((ROOT / "retrom-fork.json").read_text())
    if git("status", "--porcelain"):
        raise ValueError("RETROM_CORE_RELEASE_SOURCE_DIRTY")
    descriptor = json.loads((candidate / "retrom-core-candidate.json").read_text())
    commit = git("rev-parse", "HEAD")
    source_digest = subprocess.check_output(
        [sys.executable, str(ROOT / ".github/rpg-runtime/candidate_descriptor.py"), "digest", str(candidate)],
        text=True,
    ).strip()
    if (
        descriptor.get("dirty") is not False
        or descriptor.get("commit") != commit
        or descriptor.get("coreId") != "supermodel"
        or descriptor.get("repository") != config["forkRepository"]
        or descriptor.get("adapterAbi") != config["adapterAbi"]
        or descriptor.get("sourceTreeSha256") != source_digest
    ):
        raise ValueError("RETROM_CORE_RELEASE_SOURCE_INVALID")
    expected = set(config["releaseAssets"]) - {"rpg-runtime-release.json"}
    records = descriptor["files"]
    if (
        len(records) != len(expected)
        or {record["filename"] for record in records} != expected
        or {path.name for path in candidate.iterdir()} != expected | {"retrom-core-candidate.json"}
    ):
        raise ValueError("RETROM_CORE_RELEASE_FILES_INVALID")
    for record in records:
        path = candidate / record["filename"]
        if (
            path.is_symlink()
            or not path.is_file()
            or path.stat().st_size != record["sizeBytes"]
            or sha256_file(path) != record["sha256"]
        ):
            raise ValueError("RETROM_CORE_RELEASE_INTEGRITY_INVALID")
    with tempfile.TemporaryDirectory() as temporary:
        subprocess.run(
            ["7z", "x", "-bd", "-bso0", "-bsp0", f"-o{temporary}", str(candidate / "supermodel-wasm.data")],
            check=True,
        )
        extracted = Path(temporary)
        members = {"supermodel_libretro.js", "supermodel_libretro.wasm", "core.json", "build.json", "license.txt"}
        if {p.name for p in extracted.iterdir()} != members or any(
            not p.is_file() or p.is_symlink() for p in extracted.iterdir()
        ):
            raise ValueError("RETROM_CORE_ARCHIVE_INVALID")
        if (extracted / "supermodel_libretro.wasm").read_bytes()[:8] != b"\0asm\x01\0\0\0":
            raise ValueError("RETROM_CORE_WASM_INVALID")
        if json.loads((extracted / "core.json").read_text()).get("name") != "supermodel":
            raise ValueError("RETROM_CORE_ARCHIVE_INVALID")
        notice = (candidate / "LICENSE").read_bytes()
        if (extracted / "license.txt").read_bytes() != notice or b"GNU GENERAL PUBLIC LICENSE" not in notice:
            raise ValueError("RETROM_CORE_LICENSE_INVALID")
        subprocess.run(
            [
                sys.executable,
                str(ROOT / ".github/rpg-runtime/test-expose-content-io-asyncify.py"),
                "--built-js",
                str(extracted / "supermodel_libretro.js"),
            ],
            check=True,
        )
    return config, commit, records


def release(candidate: Path, output: Path, tag: str) -> None:
    config, commit, records = verify_candidate(candidate)
    if not re.fullmatch(config["releaseTagPattern"], tag):
        raise ValueError("RETROM_CORE_RELEASE_TAG_INVALID")
    expected = sorted(set(config["releaseAssets"]) - {"rpg-runtime-release.json"})
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("RETROM_CORE_RELEASE_OUTPUT_NOT_EMPTY")
    for name in expected:
        shutil.copyfile(candidate / name, output / name)
    assets = [
        {
            "filename": record["filename"],
            "observedSha256": record["sha256"],
            "sizeBytes": record["sizeBytes"],
        }
        for record in sorted(records, key=lambda item: item["filename"])
    ]
    metadata = {
        "adapterAbi": config["adapterAbi"],
        "assets": assets,
        "commit": commit,
        "digestPolicy": "OBSERVED_CACHE_INTEGRITY_ONLY",
        "repository": config["forkRepository"],
        "schemaVersion": 1,
        "tag": tag,
    }
    (output / "rpg-runtime-release.json").write_text(json.dumps(metadata, indent=2, sort_keys=True) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--candidate", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--tag")
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    if args.verify_only:
        verify_candidate(args.candidate)
        print("Supermodel candidate verification: PASS")
        return
    if not args.output or not args.tag:
        raise SystemExit("--output and --tag are required unless --verify-only is set")
    release(args.candidate, args.output, args.tag)


if __name__ == "__main__":
    main()
