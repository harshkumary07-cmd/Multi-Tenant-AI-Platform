"""Offline, single-host volume snapshots. Never writes to existing destination volumes."""

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import time
from contextlib import closing
from pathlib import Path

IMAGE = "atlas09-cpu:local"
PARTS = ("identity", "chroma-data")


def checksum(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inventory(root):
    files = {}
    for part in PARTS:
        if (root / part).is_symlink() or not (root / part).is_dir():
            raise ValueError("Unsafe snapshot root")
        for path in sorted((root / part).rglob("*")):
            if path.is_symlink() or not (path.is_dir() or path.is_file()):
                raise ValueError("Unsupported filesystem entry")
            if path.is_file():
                files[path.relative_to(root).as_posix()] = checksum(path)
    return files


def verify(root):
    if (root / "manifest.json").is_symlink():
        raise ValueError("Invalid manifest")
    manifest = json.loads((root / "manifest.json").read_text())
    if (
        manifest["version"] != 1
        or manifest["image"] != IMAGE
        or not isinstance(manifest["created"], int)
        or isinstance(manifest["created"], bool)
        or manifest["files"] != inventory(root)
    ):
        raise ValueError("Backup checksum mismatch")
    for name in ("identity/auth.sqlite3", "chroma-data/chroma.sqlite3"):
        if name not in manifest["files"]:
            raise ValueError("Missing required database")


def copy_snapshot(restore):
    os.umask(0o077)
    archive = Path("/archive")
    volumes = Path("/volumes")
    source, target = (archive, volumes) if restore else (volumes, archive)
    if restore:
        verify(source)
    else:
        if any(archive.iterdir()):
            raise ValueError("Backup volume must be empty")
        inventory(source)
    for part in PARTS:
        out = target / part
        out.mkdir(exist_ok=True)
        if any(out.iterdir()):
            raise ValueError("Destination must be empty")
        for src in (source / part).rglob("*"):
            dest = out / src.relative_to(source / part)
            if part == "identity" and src.name.removesuffix("-wal").removesuffix(
                "-shm"
            ).removesuffix("-journal") not in {
                "auth.sqlite3",
                "auth.events.sqlite3",
                "evaluations.json",
            }:
                raise ValueError("Unexpected identity file")
            if src.is_dir():
                dest.mkdir(exist_ok=True)
            elif src.name.endswith(("-wal", "-shm", "-journal")):
                continue
            elif src.suffix == ".sqlite3":
                # Both services must be stopped. A nonempty WAL requires operator recovery.
                wal = Path(str(src) + "-wal")
                journal = Path(str(src) + "-journal")
                if any(p.exists() and p.stat().st_size for p in (wal, journal)):
                    raise RuntimeError("Quiesce and checkpoint databases before copying")
                with (
                    closing(sqlite3.connect(src.as_uri() + "?immutable=1", uri=True)) as db,
                    closing(sqlite3.connect(dest)) as new,
                ):
                    db.backup(new)
                    if new.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                        raise RuntimeError("Integrity check failed")
                    if restore and src.name == "auth.sqlite3":
                        # Never resurrect a bearer session from the recovery point.
                        with new:
                            new.execute("DELETE FROM sessions")
            elif part == "identity" and src.name != "evaluations.json":
                raise ValueError("Unexpected identity file")
            else:
                shutil.copyfile(src, dest)
        if restore and part == "identity":
            for item in [out, *out.rglob("*")]:
                os.chown(item, 999, 999)
    if not restore:
        (archive / "manifest.json").write_text(
            json.dumps(
                dict(version=1, created=int(time.time()), image=IMAGE, files=inventory(target)),
                sort_keys=True,
            )
        )
        verify(archive)


def docker(*args):
    return subprocess.check_output(["docker", *args], text=True).strip()


def run(operation, project, archive):
    for value in (project, archive):
        if not re.fullmatch("[a-z][a-z0-9-]{2,45}", value):
            raise ValueError("Use simple dedicated project and snapshot names")
    if operation not in {"backup", "restore"}:
        raise ValueError("Unknown snapshot operation")
    volumes = [project + "_" + p for p in PARTS]
    restore = operation == "restore"
    existing = set(docker("volume", "ls", "-q").splitlines())
    sources, destinations = ([archive], volumes) if restore else (volumes, [archive])
    if any(v in existing for v in destinations) or any(v not in existing for v in sources):
        raise ValueError("Require existing sources and entirely new destinations")
    if any(docker("ps", "-q", "--filter", "volume=" + v) for v in sources):
        raise ValueError("Stop the stack before backup or restore")
    for volume in destinations:
        args = ["volume", "create"]
        if restore:
            args += [
                "--label",
                "com.docker.compose.project=" + project,
                "--label",
                "com.docker.compose.volume=" + volume.split("_", 1)[1],
            ]
        docker(*args, volume)
    args = [
        "run",
        "--rm",
        "--network",
        "none",
        "--read-only",
        "--user",
        "0:0",
        "--security-opt",
        "no-new-privileges",
        "-v",
        archive + ":/archive:" + ("ro" if restore else "rw"),
    ]
    for name, part in zip(volumes, PARTS, strict=True):
        args += ["-v", name + ":/volumes/" + part + ":" + ("rw" if restore else "ro")]
    args += [
        "-i",
        IMAGE,
        "python",
        "-c",
        "import sys; exec(sys.stdin.read());copy_snapshot(" + str(restore) + ")",
    ]
    code = Path(__file__).read_text().rsplit("if __name__ ==", 1)[0]
    subprocess.run(["docker", *args], input=code, text=True, check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=["backup", "restore"])
    parser.add_argument("project")
    parser.add_argument("archive")
    opts = parser.parse_args()
    started = time.monotonic()
    run(opts.operation, opts.project, opts.archive)
    print(opts.operation, round(time.monotonic() - started, 3), "seconds")
