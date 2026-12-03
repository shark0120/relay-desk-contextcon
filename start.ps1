param([int]$Port=8769, [string]$Workspace='.runtime/demo.json')
$ErrorActionPreference='Stop'
Set-Location -LiteralPath $PSScriptRoot
wsl -d ContextCon-Meko-09 --exec env MEKO_HOME=/var/lib/relay /opt/contest-meko/meko-1.20261126.1/bin/meko start --port 17777
if($LASTEXITCODE -ne 0){throw 'Meko failed to start. Run setup.ps1 first.'}
if (!$env:RELAY_YSQL_DSN) {
    wsl -d ContextCon-Meko-09 -u relaydb --exec sh ./start-yugabyte.sh
    if ($LASTEXITCODE -ne 0) {throw "YugabyteDB YSQL failed to start. Run setup.ps1 first."}
}
& .runtime/venv/Scripts/python.exe -X utf8 app.py --port $Port --workspace $Workspace


