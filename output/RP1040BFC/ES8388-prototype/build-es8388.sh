#!/bin/sh
# Build the two unmodified Raspberry Pi codec modules against this Pi's kernel.
# The script runs unprivileged. It writes the results to a new temporary directory.
set -eu

release=$(uname -r)
headers=/lib/modules/$release/build
case "$release" in
    6.12.*)
        revision=8f5f2e15840330091c7116b2ef9454108d4bc423
        i2c_hash=9f3f30e5483ecf33f0ecfcdfc5cf0a23c64751e6bad54100d96215f4ac3fa726
        ;;
    6.18.*)
        revision=16ae2649dcfadf9d81445b1177a3191efa3cb82e
        i2c_hash=1688a91b50b1d37089c521045076210247abfd458a4ace2e00778d7cc066cca5
        ;;
    *)
        echo "For $release, use the codec sources from your matching Raspberry Pi kernel tree." >&2
        exit 1
        ;;
esac
if [ ! -r "$headers/Makefile" ] || [ ! -r "$headers/Module.symvers" ]; then
    echo "Install the prepared headers for the running kernel $release, then rerun." >&2
    exit 1
fi
build=$(mktemp -d "${TMPDIR:-/tmp}/birdnet-es8388.XXXXXX")
cd "$build"
base=https://raw.githubusercontent.com/raspberrypi/linux/$revision/sound/soc/codecs
for file in es8328.c es8328.h es8328-i2c.c; do
    curl --fail --silent --show-error --location "$base/$file" -o "$file"
done
cat > checksums <<END
9be0fc8478aefe0f727433012655f8f8afaa99a9f90d9bdbb3c5fa92b553369f  es8328.c
b88695e3978ebd3b5ca86771f6f10148faa63bef21bb25bef8f9cd1079090b21  es8328.h
$i2c_hash  es8328-i2c.c
END
sha256sum --check checksums
cat > Kbuild <<'END'
obj-m += snd-soc-es8328.o
snd-soc-es8328-y := es8328.o
obj-m += snd-soc-es8328-i2c.o
snd-soc-es8328-i2c-y := es8328-i2c.o
END
make -C "$headers" M="$build" modules
for module in snd-soc-es8328.ko snd-soc-es8328-i2c.ko; do
    vermagic=$(modinfo -F vermagic "./$module")
    if [ "${vermagic%% *}" != "$release" ]; then
        echo "Module $module has a different kernel release: $vermagic" >&2
        exit 1
    fi
done
cat <<END
Built both modules for $release. To install for this kernel, run
  sudo install -D -m 0644 -t '/lib/modules/$release/updates' '$build/snd-soc-es8328.ko' '$build/snd-soc-es8328-i2c.ko'
  sudo depmod -a '$release'
  sudo modprobe snd-soc-es8328-i2c
END
