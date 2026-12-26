# Prepare an x64 Pillow build in the current PowerShell environment.
# Use a private staging directory so vcpkg's shared package files stay intact.
$ErrorActionPreference = 'Stop'
$triplet = 'x64-windows-static-md'
$vcpkgRoot = $env:VCPKG_ROOT
if (!$vcpkgRoot) { $vcpkgRoot = $env:VCPKG_INSTALLATION_ROOT }
if (!$vcpkgRoot) { throw 'Set VCPKG_ROOT to the vcpkg installation directory.' }
& (Join-Path $vcpkgRoot 'vcpkg.exe') install "libjpeg-turbo:$triplet" "zlib:$triplet"
if ($LASTEXITCODE) { throw 'Could not build JPEG and zlib with vcpkg.' }
$root = Join-Path $vcpkgRoot "installed/$triplet"
$env:JPEG_ROOT = $root
$env:ZLIB_ROOT = Join-Path ([IO.Path]::GetTempPath()) ("pillow-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path "$env:ZLIB_ROOT/include", "$env:ZLIB_ROOT/lib" | Out-Null
Copy-Item -Path "$root/include/zlib.h", "$root/include/zconf.h" -Destination "$env:ZLIB_ROOT/include"
# vcpkg's static zlib 1.4 ships libzs.lib. Pillow searches for zlib.lib.
$library = 'libzs.lib', 'zlib.lib', 'zlibstatic.lib' |
    ForEach-Object { Join-Path "$root/lib" $_ } |
    Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
    Select-Object -First 1
if (!$library) { throw "Static zlib library missing in $root/lib" }
Copy-Item -LiteralPath $library -Destination "$env:ZLIB_ROOT/lib/zlib.lib"
Write-Output "Using $library for the Pillow source build"
