#!/usr/bin/env bash
# Points the winget and AUR packaging at a published GitHub Release.
#
# Usage: ./scripts/packages.sh <version>
#
#   scripts/winget/manifests/b/bgunnarsson/binvim/<version>/
#       a copy of the newest manifest set, with the version, release date,
#       zip URL and SHA-256 of this release. This is the directory a pull
#       request to microsoft/winget-pkgs adds under manifests/.
#   scripts/aur/PKGBUILD and scripts/aur/.SRCINFO
#       pkgver, pkgrel=1 and both tarballs' checksums. These two files are
#       what the binvim-bin AUR repository holds.
#
# The checksums come from the `.sha256` files release.yml publishes beside
# each archive, so this only works once the release build has finished.
# Nothing is committed, pushed or submitted: review the diff, commit it, and
# send the files on by hand. The .deb packages are built by scripts/deb.py.

set -euo pipefail

if [[ $# -ne 1 ]]; then
    echo "Usage: $0 <version>" >&2
    exit 1
fi

VERSION="${1#v}"
TAG="v${VERSION}"
REPO="bgunnarsson/binvim"
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WINGET="${ROOT}/scripts/winget/manifests/b/bgunnarsson/binvim"
AUR="${ROOT}/scripts/aur"

sha_of() {
    local sha
    sha="$(gh release download "$TAG" -R "$REPO" --pattern "$1.sha256" --output - 2>/dev/null \
        | awk '{print $1}')"
    if ! [[ "$sha" =~ ^[0-9a-f]{64}$ ]]; then
        echo "$1.sha256 is not on Release ${TAG} (CI still building?)." >&2
        exit 1
    fi
    echo "$sha"
}

released="$(gh release view "$TAG" -R "$REPO" --json publishedAt --jq '.publishedAt[0:10]')"
zip="binvim-${TAG}-x86_64-pc-windows-msvc.zip"
zip_sha="$(sha_of "$zip" | tr 'a-f' 'A-F')"
x86_sha="$(sha_of "binvim-${TAG}-x86_64-unknown-linux-musl.tar.gz")"
arm_sha="$(sha_of "binvim-${TAG}-aarch64-unknown-linux-musl.tar.gz")"

# ─── winget ──────────────────────────────────────────────────────────────────
previous="$(ls "$WINGET" | sort -V | tail -1)"
if [[ "$previous" != "$VERSION" ]]; then
    cp -R "${WINGET}/${previous}" "${WINGET}/${VERSION}"
fi
for f in "${WINGET}/${VERSION}"/*.yaml; do
    perl -pi -e 's|^(PackageVersion:) .*|$1 '"${VERSION}"'|;
        s|^(ReleaseDate:) .*|$1 '"${released}"'|;
        s|/releases/download/v[^/]+/binvim-v[^-]+-|/releases/download/'"${TAG}"'/binvim-'"${TAG}"'-|;
        s|/releases/tag/v\S+|/releases/tag/'"${TAG}"'|;
        s|^(\s*InstallerSha256:) .*|$1 '"${zip_sha}"'|' "$f"
done
if ! grep -qF "InstallerSha256: ${zip_sha}" "${WINGET}/${VERSION}/bgunnarsson.binvim.installer.yaml" \
    || ! grep -qF "/download/${TAG}/${zip}" "${WINGET}/${VERSION}/bgunnarsson.binvim.installer.yaml"; then
    echo "Couldn't rewrite the winget installer manifest — has its layout changed?" >&2
    exit 1
fi

# ─── AUR ─────────────────────────────────────────────────────────────────────
# .SRCINFO is what `makepkg --printsrcinfo` prints for the PKGBUILD. makepkg
# isn't on macOS, so the same lines are rewritten in both files instead.
perl -pi -e 's|^pkgver=.*|pkgver='"${VERSION}"'|; s|^pkgrel=.*|pkgrel=1|;
    s|^(sha256sums_x86_64=).*|$1('"'${x86_sha}'"')|;
    s|^(sha256sums_aarch64=).*|$1('"'${arm_sha}'"')|' "${AUR}/PKGBUILD"
perl -pi -e 's|^(\tpkgver =) .*|$1 '"${VERSION}"'|; s|^(\tpkgrel =) .*|$1 1|;
    s|/releases/download/v[^/]+/binvim-v[^-]+-|/releases/download/'"${TAG}"'/binvim-'"${TAG}"'-|;
    s|^(\tsha256sums_x86_64 =) .*|$1 '"${x86_sha}"'|;
    s|^(\tsha256sums_aarch64 =) .*|$1 '"${arm_sha}"'|' "${AUR}/.SRCINFO"
for f in "${AUR}/PKGBUILD" "${AUR}/.SRCINFO"; do
    if ! grep -qF "$x86_sha" "$f" || ! grep -qF "$arm_sha" "$f"; then
        echo "Couldn't rewrite ${f} — has its layout changed?" >&2
        exit 1
    fi
done

echo "winget: ${WINGET}/${VERSION}/"
echo "AUR:    ${AUR}/PKGBUILD and .SRCINFO"
echo "Review with git diff, then commit."
