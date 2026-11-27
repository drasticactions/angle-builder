#!/usr/bin/env python3
import argparse
import hashlib
import json
import pathlib
import re
import sys


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("dir", type=pathlib.Path)
    parser.add_argument("--tag", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--ref", required=True)
    args = parser.parse_args()

    archives = sorted(args.dir.glob(f"angle-{args.tag}-*.tar.gz"))
    if not archives:
        sys.exit(f"No angle-{args.tag}-*.tar.gz in {args.dir}")
    assets = {}
    sums = []
    for archive in archives:
        match = re.fullmatch(rf"angle-{re.escape(args.tag)}-((linux|osx|win)-(x64|arm64))\.tar\.gz", archive.name)
        if not match:
            sys.exit(f"Unexpected archive name {archive.name}")
        digest = sha256(archive)
        sums.append(f"{digest}  {archive.name}")
        assets[match.group(1)] = {"name": archive.name, "size": archive.stat().st_size, "sha256": digest}

    manifest = {"tag": args.tag, "sha": args.sha, "ref": args.ref, "assets": assets}
    (args.dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    (args.dir / "SHA256SUMS").write_text("\n".join(sums) + "\n")
    notes = [
        f"ANGLE [angle/angle@{args.sha[:12]}](https://chromium.googlesource.com/angle/angle/+/{args.sha}),"
        f" requested as `{args.ref}`.",
        "",
        "| RID | Archive | Size |",
        "|---|---|---|",
    ]
    notes += [f"| {rid} | `{a['name']}` | {a['size'] / 1e6:.1f} MB |" for rid, a in assets.items()]
    (args.dir / "release-notes.md").write_text("\n".join(notes) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
