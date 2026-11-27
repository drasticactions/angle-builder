#!/usr/bin/env python3
import argparse
import json
import os
import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPOT_TOOLS = ROOT / "depot_tools"
SRC = ROOT / "angle"
URL = "https://chromium.googlesource.com/angle/angle.git"
DEPOT_TOOLS_URL = "https://chromium.googlesource.com/chromium/tools/depot_tools.git"
TARGET_OS = {"linux": "linux", "macos": "mac", "windows": "win"}


def run(args, cwd=None, env=None, capture=False):
    result = subprocess.run([str(a) for a in args], cwd=cwd, env=env, check=True, text=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout if capture else None


def resolve(ref):
    if re.fullmatch(r"[0-9a-f]{40}", ref):
        return ref
    out = run(["git", "ls-remote", URL, f"refs/heads/{ref}", f"refs/tags/{ref}", f"refs/tags/{ref}^{{}}"], capture=True)
    refs = dict(reversed(line.split("\t")) for line in out.splitlines() if line)
    for key in (f"refs/heads/{ref}", f"refs/tags/{ref}^{{}}", f"refs/tags/{ref}"):
        if key in refs:
            return refs[key]
    sys.exit(f"{ref} is not a branch, tag or full commit SHA of ANGLE")


def depot_env():
    env = dict(os.environ)
    env["PATH"] = f"{DEPOT_TOOLS}{os.pathsep}{env['PATH']}"
    env["DEPOT_TOOLS_UPDATE"] = "0"
    env["DEPOT_TOOLS_METRICS"] = "0"
    env["DEPOT_TOOLS_WIN_TOOLCHAIN"] = "0"
    return env


def checkout(sha, target_os):
    if not (DEPOT_TOOLS / ".git").exists():
        run(["git", "clone", "--depth", "1", DEPOT_TOOLS_URL, DEPOT_TOOLS])
    env = depot_env()
    gclient = DEPOT_TOOLS / ("gclient.bat" if os.name == "nt" else "gclient")
    run([gclient, "--version"], env=dict(env, DEPOT_TOOLS_UPDATE="1"))
    if not (SRC / ".git").exists():
        run(["git", "init", "-q", SRC])
        run(["git", "remote", "add", "origin", URL], cwd=SRC)
    run(["git", "fetch", "-q", "--depth", "1", "origin", sha], cwd=SRC)
    run(["git", "checkout", "-q", "--force", sha], cwd=SRC)
    (SRC / ".gclient").write_text(
        "solutions = [{\n"
        f'  "name": ".", "url": "{URL}", "deps_file": "DEPS", "managed": False,\n'
        '  "custom_deps": {},\n'
        '  "custom_vars": {"checkout_angle_internal": False, "checkout_angle_mesa": False,\n'
        '                  "checkout_angle_restricted_traces": False, "generate_location_tags": False},\n'
        "}]\n"
        f'target_os = ["{TARGET_OS[target_os]}"]\n')
    jobs = ["--jobs", "1"] if os.name == "nt" else []
    run([gclient, "sync", "--no-history", "--shallow", "--nohooks", "--reset", "--force", *jobs, "-r", f".@{sha}"],
        cwd=SRC, env=env)
    run([gclient, "runhooks"], cwd=SRC, env=env)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--ref", required=True)
    parser.add_argument("--os", choices=sorted(TARGET_OS))
    parser.add_argument("--resolve-only", action="store_true")
    parser.add_argument("--github-output", action="store_true")
    args = parser.parse_args()

    sha = resolve(args.ref)
    result = {"sha": sha, "tag": sha[:12]}
    print(json.dumps(result))
    if args.github_output:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            for key, value in result.items():
                out.write(f"{key}={value}\n")
    if args.resolve_only:
        return
    if not args.os:
        sys.exit("--os is required to check out ANGLE")
    checkout(sha, args.os)


if __name__ == "__main__":
    main()
