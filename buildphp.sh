#!/bin/bash
set -euo pipefail
root=$PWD
w=$HOME/.hermes/profiles/system-general/cache/scratch/hbphp$1
mkdir -p "$w"; cd "$w"
export TMPDIR=$w PATH=/opt/homebrew/bin:/usr/bin:/bin:/usr/sbin:/sbin
export PKG_CONFIG_PATH=/opt/homebrew/opt/libxml2/lib/pkgconfig:/opt/homebrew/opt/icu4c@78/lib/pkgconfig:/opt/homebrew/opt/libpq/lib/pkgconfig:/opt/homebrew/opt/openssl@3/lib/pkgconfig
export CPPFLAGS="-I/opt/homebrew/include" LDFLAGS="-L/opt/homebrew/lib -liconv" CFLAGS='-O1 -g0' CXXFLAGS='-O1 -g0'
if [ "$1" = 84 ]; then v=8.4.29; digest=f9b561a9990affaf48d0bec376a6b8c15c3324db0eac178b2a90a31bd285db47; else v=8.5.14; digest=1aa2b57cb65747377cb76c54c21780b6fb5b1906af431f8e2812e5ab3435e17e; fi
if [ ! -f php.tar.xz ]; then curl -fsSL --retry 2 "https://www.php.net/distributions/php-$v.tar.xz" -o php.tar.xz; fi
printf '%s  php.tar.xz\n' "$digest" | shasum -a 256 -c -
if [ ! -d php-$v ]; then tar -xf php.tar.xz; tar -xf "$root/.downloads/redis-6.4.0.tgz"; mv redis-6.4.0 php-$v/ext/redis; fi
cd php-$v
./buildconf --force > ../conf.log 2>&1
./configure --prefix="$w/install" --disable-cgi --disable-phpdbg --enable-fpm --enable-redis --enable-bcmath --enable-calendar --enable-mbstring --enable-intl --enable-exif --enable-ftp --enable-gd --with-jpeg --with-freetype --with-webp --enable-pcntl --enable-soap --enable-sockets --with-openssl --with-curl --with-mysqli --with-pdo-mysql --with-pgsql=/opt/homebrew/opt/libpq --with-pdo-pgsql=/opt/homebrew/opt/libpq --with-zip --with-sodium --with-zlib --with-iconv="$(xcrun --show-sdk-path)/usr" --disable-opcache-jit >> ../conf.log 2>&1
make -j5 > ../make.log 2>&1
sapi/cli/php -v; sapi/fpm/php-fpm -v
sapi/cli/php -r 'foreach(["redis","pdo_pgsql","pdo_mysql","pdo_sqlite","intl","zip","mbstring"] as $e)if(!extension_loaded($e))exit(1);'
