$ErrorActionPreference = 'Stop'
$runner = Join-Path $PSScriptRoot 'tools/python.ps1'
$entry = Join-Path $PSScriptRoot 'flow.py'
if ($MyInvocation.ExpectingInput) {
    $input | & $runner -B $entry @args
} else {
    & $runner -B $entry @args
}
exit $LASTEXITCODE
