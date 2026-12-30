# Windows PowerShell 5.1 and PowerShell 7+. Keep the script ASCII for 5.1.
$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $false
$oldUtf8 = $env:PYTHONUTF8
$oldConsole = [Console]::OutputEncoding
try {
    $env:PYTHONUTF8 = '1'
    $OutputEncoding = [Text.UTF8Encoding]::new($false)
    [Console]::OutputEncoding = $OutputEncoding
    $candidates = @('python3', 'python')
    if ($env:OS -eq 'Windows_NT') { $candidates = @('python', 'py', 'python3') }
    if ($env:VIRTUAL_ENV) { $candidates = @('python') + $candidates }
    foreach ($name in $candidates) {
        $cmd = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        if (!$cmd) { continue }
        $prefix = @()
        if ($name -eq 'py') { $prefix = @('-3') }
        try {
            & $cmd.Source @prefix -c 'import sys; sys.exit(sys.version_info < (3, 10))' *> $null
            if ($LASTEXITCODE -ne 0) { continue }
        } catch { continue }
        # PowerShell pipeline input lives in $input. Leave the OS stdin handle
        # untouched for direct calls, including redirection into pwsh -File.
        if ($MyInvocation.ExpectingInput) {
            $input | & $cmd.Source @prefix -X utf8 @args
        } else {
            & $cmd.Source @prefix -X utf8 @args
        }
        exit $LASTEXITCODE
    }
    [Console]::Error.WriteLine('Python 3.10+ is required. Check PATH or activate a virtual environment.')
    exit 127
} finally {
    [Console]::OutputEncoding = $oldConsole
    $env:PYTHONUTF8 = $oldUtf8
}
