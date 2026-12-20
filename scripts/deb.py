#!/usr/bin/env python3
"""Builds binvim's .deb packages from a GitHub Release's Linux tarballs.

    python3 -I scripts/deb.py 0.8.5                  # amd64 and arm64
    python3 -I scripts/deb.py 0.8.5 --arch amd64
    python3 -I scripts/deb.py 0.8.5 --arch amd64 --tarball path/to/binvim-v0.8.5-x86_64-unknown-linux-musl.tar.gz

Each tarball is checked against the `.sha256` file the release publishes beside
it (or, with --tarball, used as given), and the packages land in target/deb/.
The binaries are musl-static, so the package depends on nothing. It installs
binvim, binvim-install and the `bim` link into /usr/bin, as install.sh does.

Plain Python rather than dpkg-deb, so a package can be built on macOS too: a
.deb is an ar archive of `debian-binary`, `control.tar.gz` and `data.tar.gz`,
and the tar members here are written owned by root with fixed modes, whatever
the machine building them.
"""

import argparse
import email.utils
import gzip
import hashlib
import io
import os
import sys
import tarfile
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO = "bgunnarsson/binvim"
TARGETS = {"amd64": "x86_64-unknown-linux-musl", "arm64": "aarch64-unknown-linux-musl"}
MAINTAINER = "B. Gunnarsson <dentadesign@gmail.com>"
DESCRIPTION = """\
Vim-grammar TUI editor with batteries included
 binvim is a modal editor in one binary: tree-sitter highlighting, several
 language servers per buffer, debugging over DAP, multi-cursor editing,
 sessions and crash recovery, with no plugin system. binvim-install sets up
 the language servers, formatters and debug adapters it drives."""


def fetch(url):
    with urllib.request.urlopen(url) as response:
        return response.read()


def release_tarball(version, target):
    name = f"binvim-v{version}-{target}.tar.gz"
    base = f"https://github.com/{REPO}/releases/download/v{version}/{name}"
    data = fetch(base)
    expected = fetch(base + ".sha256").split()[0].decode()
    actual = hashlib.sha256(data).hexdigest()
    if actual != expected:
        sys.exit(f"deb: {name} is {actual}, its .sha256 says {expected}")
    return data


def member(tar, path, data=None, mode=0o644, link=None, mtime=0):
    info = tarfile.TarInfo(path)
    info.uid = info.gid = 0
    info.uname = info.gname = "root"
    info.mtime = mtime
    if link is not None:
        info.type = tarfile.SYMTYPE
        info.linkname = link
        info.mode = 0o777
        tar.addfile(info)
    elif data is None:
        info.type = tarfile.DIRTYPE
        info.mode = 0o755
        tar.addfile(info)
    else:
        info.size = len(data)
        info.mode = mode
        tar.addfile(info, io.BytesIO(data))


def tar_gz(fill):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz", format=tarfile.GNU_FORMAT) as tar:
        fill(tar)
    return buf.getvalue()


def ar(members):
    out = [b"!<arch>\n"]
    now = int(time.time())
    for name, data in members:
        header = f"{name:<16}{now:<12}{0:<6}{0:<6}{0o100644:<8o}{len(data):<10}`\n"
        out.append(header.encode())
        out.append(data)
        if len(data) % 2:
            out.append(b"\n")
    return b"".join(out)


def build(version, arch, tarball):
    files = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as tar:
        for name in ("binvim", "binvim-install", "README.md", "LICENSE"):
            files[name] = tar.extractfile(name).read()

    mtime = int(time.time())
    doc = "usr/share/doc/binvim"
    # Debian policy wants a changelog in every package; the real one is the
    # release's notes, so this one entry points there.
    changelog = gzip.compress(
        (
            f"binvim ({version}) unstable; urgency=medium\n\n"
            f"  * https://github.com/{REPO}/releases/tag/v{version}\n\n"
            f" -- {MAINTAINER}  {email.utils.formatdate(mtime)}\n"
        ).encode(),
        compresslevel=9,
        mtime=mtime,
    )

    def data(tar):
        for d in ("usr", "usr/bin", "usr/share", "usr/share/doc", doc):
            member(tar, f"./{d}", mtime=mtime)
        member(tar, "./usr/bin/binvim", files["binvim"], 0o755, mtime=mtime)
        member(tar, "./usr/bin/binvim-install", files["binvim-install"], 0o755, mtime=mtime)
        member(tar, "./usr/bin/bim", link="binvim", mtime=mtime)
        member(tar, f"./{doc}/README.md", files["README.md"], mtime=mtime)
        member(tar, f"./{doc}/copyright", files["LICENSE"], mtime=mtime)
        member(tar, f"./{doc}/changelog.gz", changelog, mtime=mtime)

    installed_kib = sum(len(v) for v in files.values()) // 1024 + 1
    control = (
        f"Package: binvim\n"
        f"Version: {version}\n"
        f"Architecture: {arch}\n"
        f"Maintainer: {MAINTAINER}\n"
        f"Installed-Size: {installed_kib}\n"
        f"Section: editors\n"
        f"Priority: optional\n"
        f"Homepage: https://binvim.dev\n"
        f"Description: {DESCRIPTION}\n"
    ).encode()

    def control_tar(tar):
        member(tar, "./", mtime=mtime)
        member(tar, "./control", control, mtime=mtime)

    return ar([
        ("debian-binary", b"2.0\n"),
        ("control.tar.gz", tar_gz(control_tar)),
        ("data.tar.gz", tar_gz(data)),
    ])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("version", help="the release, without the v: 0.8.5")
    ap.add_argument("--arch", choices=sorted(TARGETS), action="append")
    ap.add_argument("--tarball", help="a local release tarball, for one --arch")
    args = ap.parse_args()
    version = args.version.removeprefix("v")
    arches = args.arch or sorted(TARGETS)
    if args.tarball and len(arches) != 1:
        sys.exit("deb: --tarball builds one package, so name its --arch")

    out_dir = os.path.join(ROOT, "target", "deb")
    os.makedirs(out_dir, exist_ok=True)
    for arch in arches:
        if args.tarball:
            with open(args.tarball, "rb") as f:
                tarball = f.read()
        else:
            tarball = release_tarball(version, TARGETS[arch])
        path = os.path.join(out_dir, f"binvim_{version}_{arch}.deb")
        with open(path, "wb") as f:
            f.write(build(version, arch, tarball))
        print(path)


if __name__ == "__main__":
    main()
