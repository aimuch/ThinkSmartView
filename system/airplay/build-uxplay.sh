#!/bin/sh
# Builds airplay/uxplay: UxPlay (https://github.com/FDH2/UxPlay, GPL-3.0) for the device (Ubuntu 24.04 arm64),
# in an arm64 ubuntu:24.04 container (OrbStack / Docker on an Apple-silicon Mac). The device needs the runtime
# packages that `thinksmart-airplay-install mirror-install` puts on it.
#   sh airplay/build-uxplay.sh [TAG]      (default v1.73.7)
set -eu
TAG=${1:-v1.73.7}
OUT=$(cd "$(dirname "$0")" && pwd)
WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT
git clone -q --depth 1 --branch "$TAG" https://github.com/FDH2/UxPlay.git "$WORK/src"
cat > "$WORK/build.sh" <<'IN'
set -e
# ports.ubuntu.com is not always reachable from here: a mirror of it
sed -i "s#http://ports.ubuntu.com/ubuntu-ports/#http://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports/#" /etc/apt/sources.list.d/ubuntu.sources
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq --no-install-recommends cmake make gcc g++ pkg-config libssl-dev libplist-dev \
  libavahi-compat-libdnssd-dev libgstreamer1.0-dev libgstreamer-plugins-base1.0-dev >/dev/null
cd /w/src && mkdir build && cd build
cmake -DCMAKE_BUILD_TYPE=Release .. >/dev/null
make -j8 >/dev/null
strip uxplay
./uxplay -v
IN
docker run --rm --platform linux/arm64 -v "$WORK:/w" ubuntu:24.04 sh /w/build.sh
install -m 0755 "$WORK/src/build/uxplay" "$OUT/uxplay"
ls -la "$OUT/uxplay"
