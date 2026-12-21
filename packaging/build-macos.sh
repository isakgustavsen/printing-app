#!/bin/sh
# Build and zip the macOS app on a Mac, for Apple silicon (arm64) or Intel (x64).
#
#   packaging/build-macos.sh          # this Mac's architecture
#   packaging/build-macos.sh x64      # Intel build, also on Apple silicon (runs under Rosetta)
#   packaging/build-macos.sh arm64
#
# Output: CardPrint-<version>-macos-<arch>.zip in the project folder, the same
# as the GitHub Actions build. An Intel build on Apple silicon needs Rosetta:
#   softwareupdate --install-rosetta
set -eu
cd "$(dirname "$0")/.."

target="${1:-$( [ "$(uname -m)" = arm64 ] && echo arm64 || echo x64 )}"
case "$target" in
  arm64) arch=arm64;  python=cpython-3.11-macos-aarch64 ;;
  x64)   arch=x86_64; python=cpython-3.11-macos-x86_64 ;;
  *) echo "usage: $0 [arm64|x64]" >&2; exit 2 ;;
esac

export UV_PROJECT_ENVIRONMENT=".venv-$target"
uv sync --locked --group build --python "$python"
venv="$UV_PROJECT_ENVIRONMENT"
version=$("$venv/bin/python" -c "from importlib.metadata import version; print(version('cardprint'))")

rm -rf "build-$target" "dist-$target"
arch -"$arch" "$venv/bin/pyinstaller" --noconfirm --log-level WARN \
  --distpath "dist-$target" --workpath "build-$target" packaging/cardprint.spec

app="dist-$target/CardPrint.app"
arch -"$arch" "$app/Contents/MacOS/CardPrint" --self-test "$PWD/self-test-$target.json" \
  || { cat "self-test-$target.json"; echo "Self-test failed" >&2; exit 1; }

pkg="dist-$target/package/CardPrint"
mkdir -p "$pkg"
cp -R "$app" "$pkg/"
cp packaging/README-macos.txt "$pkg/README.txt"
cp .env.example "$pkg/.env.example"
if find "dist-$target/package" -name .env | grep -q .; then echo ".env must never be shipped" >&2; exit 1; fi
zip="CardPrint-$version-macos-$target.zip"
rm -f "$zip"
ditto -c -k --keepParent "$pkg" "$zip"
rm -f "self-test-$target.json"
echo "Built $zip"
