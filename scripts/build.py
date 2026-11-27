#!/usr/bin/env python3
import argparse
import json
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEPOT_TOOLS = ROOT / "depot_tools"
SRC = ROOT / "angle"
OUT = ROOT / "out"
STAGE = ROOT / "stage"
RELEASE = ROOT / "release"
TOOLCHAINS = ROOT / "toolchains"

BUILDS = {("linux", "x64"), ("linux", "arm64"), ("macos", "arm64"), ("windows", "x64"), ("windows", "arm64")}
RIDS = {"linux": "linux", "macos": "osx", "windows": "win"}
FILES = {
    "linux": ["libEGL.so", "libGLESv2.so", "libvk_swiftshader.so", "vk_swiftshader_icd.json", "libvulkan.so.1"],
    "macos": ["libEGL.dylib", "libGLESv2.dylib", "libvk_swiftshader.dylib", "vk_swiftshader_icd.json"],
    "windows": ["libEGL.dll", "libGLESv2.dll", "libEGL.dll.lib", "libGLESv2.dll.lib", "vk_swiftshader.dll",
                "vk_swiftshader_icd.json", "vulkan-1.dll", "d3dcompiler_47.dll"],
}
MACOS_DEPLOYMENT_TARGET = "13.0"

COMMON_ARGS = {
    "is_debug": False,
    "is_component_build": False,
    "dcheck_always_on": False,
    "angle_enable_vulkan": True,
    "angle_enable_swiftshader": True,
    "angle_use_custom_libvulkan": True,
    "angle_enable_gl": True,
    "angle_enable_null": False,
    "angle_enable_wgpu": False,
    "angle_build_tests": False,
    "angle_has_frame_capture": False,
    "angle_enable_trace": False,
    "build_angle_deqp_tests": False,
    "treat_warnings_as_errors": False,
    "symbol_level": 0,
    "use_remoteexec": False,
    "use_siso": False,
    "clang_use_chrome_plugins": False,
}


def gn_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    return f'"{value}"'


def depot_env():
    env = dict(os.environ)
    env["PATH"] = f"{DEPOT_TOOLS}{os.pathsep}{env['PATH']}"
    env["DEPOT_TOOLS_UPDATE"] = "0"
    env["DEPOT_TOOLS_METRICS"] = "0"
    env["DEPOT_TOOLS_WIN_TOOLCHAIN"] = "0"
    return env


def run(args, cwd=None, capture=False):
    result = subprocess.run([str(a) for a in args], cwd=cwd, env=depot_env(), check=True, text=True,
                            stdout=subprocess.PIPE if capture else None)
    return result.stdout if capture else None


def host_arch():
    machine = platform.machine().lower()
    return "arm64" if machine in ("arm64", "aarch64") else "x64"


def chromium_clang_hosts(os_name, arch):
    return os_name == "macos" or arch == "x64"


def linux_llvm():
    roots = sorted((p for p in pathlib.Path("/usr/lib").glob("llvm-*") if (p / "bin" / "clang").exists()),
                   key=lambda p: int(p.name.split("-")[1]))
    if not roots:
        sys.exit("No LLVM in /usr/lib/llvm-*; install one (apt.llvm.org) for a native arm64 build")
    return roots[-1]


def windows_llvm(arch):
    target = TOOLCHAINS / "llvm"
    if (target / "bin" / "clang-cl.exe").exists():
        return target
    triple = "aarch64-pc-windows-msvc" if arch == "arm64" else "x86_64-pc-windows-msvc"
    with urllib.request.urlopen("https://api.github.com/repos/llvm/llvm-project/releases/latest", timeout=60) as r:
        assets = json.load(r)["assets"]
    asset = next(a for a in assets if a["name"].startswith("clang+llvm-") and a["name"].endswith(f"-{triple}.tar.xz"))
    TOOLCHAINS.mkdir(exist_ok=True)
    archive = TOOLCHAINS / asset["name"]
    urllib.request.urlretrieve(asset["browser_download_url"], archive)
    with tarfile.open(archive) as tar:
        tar.extractall(TOOLCHAINS, filter="data")
    shutil.move(str(TOOLCHAINS / asset["name"].removesuffix(".tar.xz")), str(target))
    return target


def clang_major(clang):
    text = subprocess.run([str(clang), "--version"], check=True, text=True, stdout=subprocess.PIPE).stdout
    return int(re.search(r"version (\d+)\.", text).group(1))


def install_sysroots(arch):
    script = SRC / "build" / "linux" / "sysroot_scripts" / "install-sysroot.py"
    for sysroot_arch in sorted({host_arch(), arch}):
        run([sys.executable, script, f"--arch={sysroot_arch}"], cwd=SRC)


def fit_windows_sdk():
    kits = pathlib.Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Windows Kits" / "10" / "Include"
    installed = sorted((d.name for d in kits.iterdir() if re.fullmatch(r"10\.0\.\d+\.\d+", d.name)),
                       key=lambda v: tuple(int(p) for p in v.split(".")))
    if not installed:
        sys.exit(f"No Windows SDK in {kits}")
    sdk = installed[-1]
    toolchain = SRC / "build" / "toolchain" / "win" / "setup_toolchain.py"
    text = toolchain.read_text()
    pinned = re.search(r"SDK_VERSION = '([^']+)'", text).group(1)
    if pinned not in installed:
        toolchain.write_text(text.replace(f"SDK_VERSION = '{pinned}'", f"SDK_VERSION = '{sdk}'"))
        print(f"Windows SDK {pinned} is not installed; using {sdk}")
    header = (kits / sdk / "shared" / "sdkddkver.h").read_text()
    defined = re.findall(r"#define\s+(NTDDI_WIN\w+)\s", header)
    config = SRC / "build" / "config" / "win" / "BUILD.gn"
    text = config.read_text()
    match = re.search(r"NTDDI_VERSION=(NTDDI_\w+)", text)
    if match and match.group(1) not in defined:
        config.write_text(text.replace(match.group(0), f"NTDDI_VERSION={defined[-1]}"))
        print(f"{match.group(1)} is not defined by SDK {sdk}; using {defined[-1]}")


def args_for(os_name, arch):
    args = dict(COMMON_ARGS, target_cpu=arch)
    if host_arch() == "arm64":
        args["host_cpu"] = "arm64"
    if os_name == "macos":
        args["angle_enable_metal"] = True
        args["mac_deployment_target"] = MACOS_DEPLOYMENT_TARGET
    if os_name == "linux":
        args["use_sysroot"] = True
    if not chromium_clang_hosts(os_name, arch):
        llvm = linux_llvm() if os_name == "linux" else windows_llvm(arch)
        clang = llvm / "bin" / ("clang-cl.exe" if os_name == "windows" else "clang")
        args["clang_base_path"] = str(llvm).replace("\\", "/")
        args["clang_version"] = str(clang_major(clang))
        args["enable_rust"] = False
    return args


def build(os_name, arch, out):
    args = args_for(os_name, arch)
    text = "\n".join(f"{key}={gn_value(value)}" for key, value in args.items())
    run([sys.executable, DEPOT_TOOLS / "gn.py", "gen", out, f"--args={text}"], cwd=SRC)
    jobs = os.environ.get("JOBS")
    run([sys.executable, DEPOT_TOOLS / "autoninja.py", "-C", out, *(["-j", jobs] if jobs else []), "libEGL", "libGLESv2"],
        cwd=SRC)
    return args


def copy_licenses(out, dest):
    dest.mkdir(parents=True)
    shutil.copy2(SRC / "LICENSE", dest / "ANGLE-LICENSE")
    names = {"SwiftShader", "vulkan-loader"}
    for target in ("//:libEGL", "//:libGLESv2"):
        text = run([sys.executable, DEPOT_TOOLS / "gn.py", "desc", out, target, "deps", "--all"], cwd=SRC, capture=True)
        names |= {m.group(1) for m in re.finditer(r"^//third_party/([^/:]+)", text, re.M)}
    for name in sorted(names):
        for base in (SRC / "third_party" / name, SRC / "third_party" / name / "src"):
            found = sorted(base.glob("LICENSE*")) + sorted(base.glob("COPYING*"))
            if found:
                for license in found:
                    if license.is_file():
                        shutil.copy2(license, dest / f"{name}-{license.name}")
                break


def package(os_name, arch, tag, sha, args, out):
    rid = f"{RIDS[os_name]}-{arch}"
    name = f"angle-{tag}-{rid}"
    stage = STAGE / name
    shutil.rmtree(stage, ignore_errors=True)
    (stage / "lib").mkdir(parents=True)
    files = [f for f in FILES[os_name] if (out / f).exists()]
    for required in FILES[os_name][:2]:
        if required not in files:
            sys.exit(f"{required} was not built")
    for f in files:
        shutil.copy2(out / f, stage / "lib" / f)
    shutil.copytree(SRC / "include", stage / "include")
    shutil.copy2(out / "args.gn", stage / "args.gn")
    copy_licenses(out, stage / "licenses")
    info = {"sha": sha, "tag": tag, "rid": rid, "os": os_name, "arch": arch, "files": files, "args": args,
            "host": platform.machine()}
    (stage / "build-info.json").write_text(json.dumps(info, indent=2) + "\n")
    RELEASE.mkdir(exist_ok=True)
    archive = RELEASE / f"{name}.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(stage, arcname=name)
    print(f"{archive} {archive.stat().st_size / 1e6:.1f} MB")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("os", choices=sorted(RIDS))
    parser.add_argument("arch", choices=["x64", "arm64"])
    parser.add_argument("--tag", required=True)
    parser.add_argument("--sha", required=True)
    args = parser.parse_args()
    if (args.os, args.arch) not in BUILDS:
        sys.exit(f"No build for {args.os} {args.arch}")
    out = OUT / f"{args.os}-{args.arch}"
    if args.os == "linux":
        install_sysroots(args.arch)
    if args.os == "windows":
        fit_windows_sdk()
    gn_args = build(args.os, args.arch, out)
    package(args.os, args.arch, args.tag, args.sha, gn_args, out)


if __name__ == "__main__":
    main()
