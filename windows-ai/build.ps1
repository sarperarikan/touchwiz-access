[CmdletBinding()]
param(
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '..\dist\windows-ai'),
    [string]$MakeAppx,
    [string]$NuGetSource = 'https://api.nuget.org/v3/index.json',
    [switch]$UnsignedDevelopment,
    [switch]$KeepLayout,
    [string]$SigningCertificateThumbprint
)

$ErrorActionPreference = 'Stop'
if ($UnsignedDevelopment -and $SigningCertificateThumbprint) {
    throw 'An unsigned-development package cannot use a signing certificate.'
}
if ($SigningCertificateThumbprint -and $SigningCertificateThumbprint -notmatch '^[0-9a-fA-F]{40}$') {
    throw 'The signing certificate thumbprint must be 40 hexadecimal characters.'
}
if (-not $MakeAppx) {
    $kits = Join-Path ([Environment]::GetEnvironmentVariable('ProgramFiles(x86)')) 'Windows Kits\10\bin'
    $MakeAppx = Get-ChildItem -LiteralPath $kits -Directory |
        Where-Object { $_.Name -match '^\d+\.\d+\.\d+\.\d+$' } |
        Sort-Object { [version]$_.Name } -Descending |
        ForEach-Object { Join-Path $_.FullName 'x64\makeappx.exe' } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } |
        Select-Object -First 1
}
if (-not $MakeAppx -or -not (Test-Path -LiteralPath $MakeAppx -PathType Leaf)) {
    throw 'MakeAppx was not found. Install the Windows SDK or pass -MakeAppx with the x64 tool path.'
}

$output = (New-Item -ItemType Directory -Force -Path $OutputDirectory).FullName
$stageName = '.windows-ai-build-' + [guid]::NewGuid().ToString('N')
$stage = (New-Item -ItemType Directory -Path (Join-Path $output $stageName)).FullName
$layout = Join-Path $stage 'layout'
$project = Join-Path $PSScriptRoot 'TouchWizWindowsAI.csproj'
$published = $false
try {
    dotnet restore $project --source $NuGetSource -r win-x64 -p:SelfContained=true
    if ($LASTEXITCODE -ne 0) {
        throw "The .NET restore failed (exit $LASTEXITCODE)."
    }
    dotnet publish $project -c Release -r win-x64 --self-contained true --no-restore --nologo -o $layout -p:DebugType=None
    if ($LASTEXITCODE -ne 0) {
        throw "The .NET publish failed (exit $LASTEXITCODE)."
    }
    Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'Assets') -Destination $layout -Recurse
    [xml]$manifest = Get-Content -LiteralPath (Join-Path $PSScriptRoot 'AppxManifest.xml') -Raw
    $suffix = ''
    if ($UnsignedDevelopment) {
        $manifest.Package.Identity.Publisher += ', OID.2.25.311729368913984317654407730594956997722=1'
        $suffix = '.unsigned-dev'
    }
    $manifest.Save((Join-Path $layout 'AppxManifest.xml'))
    $packageFile = "TouchWizAccess.WindowsAI$suffix.msix"
    $stagedPackage = Join-Path $stage $packageFile
    & $MakeAppx pack /d $layout /p $stagedPackage
    if ($LASTEXITCODE -ne 0) {
        throw "MakeAppx failed (exit $LASTEXITCODE)."
    }

    if ($SigningCertificateThumbprint) {
        $signTool = Join-Path (Split-Path -Parent $MakeAppx) 'signtool.exe'
        if (-not (Test-Path -LiteralPath $signTool -PathType Leaf)) {
            throw 'SignTool was not found alongside MakeAppx.'
        }
        & $signTool sign /fd SHA256 /sha1 $SigningCertificateThumbprint $stagedPackage
        if ($LASTEXITCODE -ne 0) {
            throw "SignTool failed (exit $LASTEXITCODE)."
        }
    }
    Move-Item -LiteralPath $stagedPackage -Destination (Join-Path $output $packageFile) -Force
    $published = $true
    Write-Output (Join-Path $output $packageFile)
    if ($KeepLayout) {
        Write-Output $layout
    }
} finally {
    if (-not ($KeepLayout -and $published) -and (Test-Path -LiteralPath $stage)) {
        $resolved = (Resolve-Path -LiteralPath $stage).ProviderPath
        if ($resolved -ne (Join-Path $output $stageName)) {
            throw 'Unexpected staging directory path.'
        }
        Remove-Item -LiteralPath $resolved -Recurse -Force
    }
}
