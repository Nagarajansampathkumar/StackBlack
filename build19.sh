#!/bin/bash
set -euo pipefail
root=$PWD
w=$HOME/.hermes/profiles/system-general/cache/scratch/hbpg19
mkdir -p "$w"
cd "$w"
export TMPDIR=$w
tar -xzf "$(HOMEBREW_NO_AUTO_UPDATE=1 brew --cache --force-bottle bison)"
export PATH=$w/bison/3.8.2/bin:$PATH BISON_PKGDATADIR=$w/bison/3.8.2/share/bison M4=/usr/bin/m4
export CPPFLAGS='-I/opt/homebrew/include -I/opt/homebrew/opt/libxml2/include' LDFLAGS='-L/opt/homebrew/lib -L/opt/homebrew/opt/libxml2/lib' PKG_CONFIG_PATH=/opt/homebrew/opt/libxml2/lib/pkgconfig:/opt/homebrew/opt/icu4c@78/lib/pkgconfig
if [ ! -x "$root/tools/pg19/bin/postgres" ]; then
curl -fsSL --retry 2 https://ftp.postgresql.org/pub/source/v19.0/postgresql-19.0.tar.bz2 -o pg.tar.bz2
printf 'a89fd70efbad6a08c7dbed8d4872e3af30170d9e5ca9dc7906523be95b4e692d  pg.tar.bz2\n' | shasum -a 256 -c -
tar -xf pg.tar.bz2
cd postgresql-19.0
./configure --prefix="$root/tools/pg19" --without-icu --without-readline --with-lz4 --with-zstd > "$w/pgbuild.log" 2>&1
make -j8 >> "$w/pgbuild.log" 2>&1 && make install >> "$w/pgbuild.log" 2>&1
fi
"$root/tools/pg19/bin/postgres" --version
cd "$w"
curl -fsSL --retry 2 https://download.osgeo.org/postgis/source/postgis-3.7.1.tar.gz -o gis.tar.gz
printf '2ea6a877939b9c9dcaad640d588f47e3e691b65df2159bfea55d5c910a213aad  gis.tar.gz\n' | shasum -a 256 -c -
tar -xf gis.tar.gz
cd postgis-3.7.1
./configure --with-pgconfig="$root/tools/pg19/bin/pg_config" --without-raster --without-topology --without-protobuf --with-projdir=/opt/homebrew --with-xml2config=/opt/homebrew/opt/libxml2/bin/xml2-config > "$w/gisbuild.log" 2>&1
make -j6 -C liblwgeom >> "$w/gisbuild.log" 2>&1
make -j6 -C libpgcommon >> "$w/gisbuild.log" 2>&1
make -j6 -C postgis >> "$w/gisbuild.log" 2>&1
make -C postgis install >> "$w/gisbuild.log" 2>&1
make -C extensions postgis_extension_helper.sql >> "$w/gisbuild.log" 2>&1
make -C extensions/postgis install >> "$w/gisbuild.log" 2>&1
