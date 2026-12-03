# Windows x64, Python 3.12 and an enabled WSL 1 feature.
$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$runtime = Join-Path $PSScriptRoot '.runtime'
New-Item -ItemType Directory -Force -Path $runtime | Out-Null
function Assert-Exit { if ($LASTEXITCODE -ne 0) { throw "Command failed ($LASTEXITCODE)" } }
function Get-Asset($name,$url,$digest) {
    $path = Join-Path $runtime $name
    if (!(Test-Path -LiteralPath $path)) {
        curl.exe -fLsS --retry 2 $url -o "$path.part"
        Assert-Exit
        if ((Get-FileHash -LiteralPath "$path.part").Hash -ne $digest) { throw "Invalid checksum for $name" }
        Move-Item -LiteralPath "$path.part" -Destination $path
    }
    if ((Get-FileHash -LiteralPath $path).Hash -ne $digest) { throw "Invalid checksum for $name" }
}
Get-Asset 'ubuntu-base.tar.gz' 'https://cdimage.ubuntu.com/ubuntu-base/releases/24.04/release/ubuntu-base-24.04.4-base-amd64.tar.gz' 'c1e67ef7b17a6300e136118bd1dc04725009cb376c1aad10abcf8cd453628d58'
Get-Asset 'meko.tgz' 'https://github.com/yugabyte/meko/releases/download/meko-v1.20261126.1/meko-1.20261126.1-linux-x64.tar.gz' 'fb7ff5ea588108d184890b2ae1ad63198c302cb7eebfa89fbc5824e55a8d9d91'
Get-Asset 'qwen.gguf' 'https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q4_k_m.gguf' '74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db'
$distro = 'ContextCon-Meko-09'
$installed = ((wsl.exe -l -q) -join "`n").Replace([string][char]0,'') -split '\r?\n'
if ($installed -notcontains $distro) {
    wsl --import $distro (Join-Path $runtime 'ubuntu') (Join-Path $runtime 'ubuntu-base.tar.gz') --version 1
    Assert-Exit
}
elseif (!(Test-Path -LiteralPath (Join-Path $runtime 'ubuntu/rootfs'))) { throw 'The distro name already belongs to another install.' }
wsl -d $distro --exec sh -c 'set -e; mkdir -p /opt/contest-meko /var/lib/relay; if [ ! -x /opt/contest-meko/meko-1.20261126.1/bin/meko ]; then tar -xzf .runtime/meko.tgz -C /opt/contest-meko; fi; if [ ! -f /var/lib/relay/config.toml ]; then printf "[call_home]\nenabled = false\n" > /var/lib/relay/config.toml; fi'
Assert-Exit
if (!(Test-Path -LiteralPath '.runtime/venv/Scripts/python.exe')) {py -3.12 -m venv .runtime/venv; Assert-Exit}
$wheel = 'https://github.com/abetlen/llama-cpp-python/releases/download/v0.3.19/llama_cpp_python-0.3.19-cp312-cp312-win_amd64.whl#sha256=1843b30d90e35296dbd9bd0b2b753b42f0fafa6aec6d2b1c0fff352f801bc89b'
& .runtime/venv/Scripts/python.exe -m pip install --disable-pip-version-check --no-cache-dir $wheel 'requests==2.34.2'
Assert-Exit
Get-Asset 'yb218.tgz' 'https://software.yugabyte.com/releases/2.18.0.0/yugabyte-2.18.0.0-b65-linux-x86_64.tar.gz' '1262ff6f9406e5d7e3c9e64ee07f7df5134647dd874b232b03a227444c9e8878'
wsl -d ContextCon-Meko-09 --exec sh -c 'set -e; if [ ! -x /opt/relay-yb218/bin/yb-master ]; then mkdir -p /opt/relay-yb218; tar -xzf .runtime/yb218.tgz -C /opt/relay-yb218 --strip-components=1; (cd /opt/relay-yb218 && bin/post_install.sh); fi; id relaydb >/dev/null 2>&1 || useradd -m relaydb; install -d -o relaydb -g relaydb /var/lib/relay-yb /var/lib/relay-yb/master /var/lib/relay-yb/tserver'
Assert-Exit
& .runtime/venv/Scripts/python.exe -m pip install --disable-pip-version-check 'psycopg[binary]==3.3.9'
Assert-Exit
Write-Host 'Ready. Run .\start.ps1.'


