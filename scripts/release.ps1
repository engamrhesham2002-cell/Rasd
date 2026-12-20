<#
.SYNOPSIS
    Production Windows release pipeline for Rasd (راصد).

.DESCRIPTION
    Verifies toolchain & version sync across package.json, Cargo.toml,
    src-tauri/Cargo.toml, and src-tauri/tauri.conf.json; runs tests and
    frontend builds; builds the x86_64-pc-windows-msvc NSIS installer;
    packages RasdSetup.exe, Rasd_v<version>_x64-setup.exe,
    Rasd_v<version>_portable_x64.zip, and SHA256SUMS.txt into
    release_artifacts/rasd-rust version <major.minor>/; and optionally
    creates a draft GitHub Release.

.PARAMETER Version
    Optional semver string (e.g. 1.0.0 or v1.0.0). If supplied, asserts
    all 4 version manifests match this exact version.

.PARAMETER SkipTests
    Skip cargo test, tsc --noEmit, and standalone npm run build before
    invoking the Tauri NSIS build.

.PARAMETER Publish
    After packaging, create a draft GitHub Release (v<version>) on
    engamrhesham2002-cell/Rasd via the authenticated `gh` CLI.
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [switch]$SkipTests,
    [switch]$Publish
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoSlug = "engamrhesham2002-cell/Rasd"
$TargetTriple = "x86_64-pc-windows-msvc"
$ProjectRoot = Split-Path -Parent $PSScriptRoot

# Pinned official PDFium binary matching pdfium-render 0.8.37 (`pdfium_7543`).
# Bundled directly next to rasd.exe in both RasdSetup.exe (via bundle.resources)
# and Rasd_v<version>_portable_x64.zip so PDF preview, page counts, and N-up
# printing work 100% offline with zero manual downloads.
$PdfiumVersion = "chromium/7543"
$PdfiumArchiveUrl = "https://github.com/bblanchon/pdfium-binaries/releases/download/$PdfiumVersion/pdfium-win-x64.tgz"
$PdfiumArchiveSha256 = "0b08b606792a6cc593426efdefc6622611bce446d9e0270743846956ea1554ca"
$RequiredRuntimeDlls = @(
    "pdfium.dll"
)

function Ensure-PdfiumDll {
    param([string]$Root)
    $resourcesDir = Join-Path $Root "src-tauri\resources"
    $dllPath = Join-Path $resourcesDir "pdfium.dll"
    if ((Test-Path $dllPath) -and ((Get-Item $dllPath).Length -gt 1MB)) {
        $existingSizeMb = [math]::Round((Get-Item $dllPath).Length / 1MB, 2)
        Write-Host "    pdfium.dll : present ($existingSizeMb MB)"
        return $dllPath
    }

    Write-Host "    pdfium.dll : downloading $PdfiumVersion from bblanchon/pdfium-binaries..."
    $tmpDir = Join-Path ([System.IO.Path]::GetTempPath()) ("rasd_pdfium_" + [guid]::NewGuid().ToString("N"))
    New-Item -ItemType Directory -Path $tmpDir -Force | Out-Null
    try {
        $tgzPath = Join-Path $tmpDir "pdfium-win-x64.tgz"
        Invoke-WebRequest -Uri $PdfiumArchiveUrl -OutFile $tgzPath -UseBasicParsing
        $actualHash = (Get-FileHash -Path $tgzPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualHash -ne $PdfiumArchiveSha256) {
            throw "SHA-256 mismatch for pdfium-win-x64.tgz! Expected $PdfiumArchiveSha256, got $actualHash"
        }
        Invoke-Checked -FilePath "tar" -Arguments @("-xzf", $tgzPath, "-C", $tmpDir)
        $extractedDll = Join-Path $tmpDir "bin\pdfium.dll"
        if (-not (Test-Path $extractedDll)) {
            throw "bin\pdfium.dll not found inside downloaded pdfium archive."
        }
        New-Item -ItemType Directory -Path $resourcesDir -Force | Out-Null
        Copy-Item -Path $extractedDll -Destination $dllPath -Force
        $sizeMb = [math]::Round((Get-Item $dllPath).Length / 1MB, 2)
        Write-Host "    pdfium.dll : installed & verified ($sizeMb MB)" -ForegroundColor Green
        return $dllPath
    } finally {
        if (Test-Path $tmpDir) {
            Remove-Item -Path $tmpDir -Recurse -Force -ErrorAction SilentlyContinue
        }
    }
}

function Write-Step {
    param([string]$Message)
    Write-Host "`n==> $Message" -ForegroundColor Cyan
}

function Invoke-Checked {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @()
    )
    Write-Host "    $FilePath $($Arguments -join ' ')" -ForegroundColor DarkGray
    & $FilePath @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "Command failed with exit code ${LASTEXITCODE}: $FilePath $($Arguments -join ' ')"
    }
}

function Test-CommandVersion {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @("--version")
    )
    try {
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        $output = & $FilePath @Arguments 2>&1
        $code = $LASTEXITCODE
        $ErrorActionPreference = $prevPref
        if ($code -eq 0) {
            return ($output | Out-String).Trim()
        }
        return $null
    } catch {
        return $null
    }
}

function Get-TomlSectionKey {
    param(
        [string]$FilePath,
        [string]$Section,
        [string]$Key
    )
    $inSection = $false
    foreach ($rawLine in Get-Content -Path $FilePath -Encoding UTF8) {
        $line = $rawLine.Trim()
        if ($line -match '^\[(.+)\]$') {
            $inSection = ($Matches[1].Trim() -eq $Section)
            continue
        }
        if ($inSection) {
            if ($line -match "^$([regex]::Escape($Key))\s*=\s*""([^""]+)""") {
                return $Matches[1].Trim()
            }
            if ($line -match "^$([regex]::Escape($Key))\s*=\s*(true|false)\b") {
                return $Matches[1].Trim()
            }
        }
    }
    return $null
}

Push-Location $ProjectRoot
try {
    # -------------------------------------------------------------------------
    # 1. Toolchain verification
    # -------------------------------------------------------------------------
    Write-Step "Checking required toolchain"

    $cargoVer = Test-CommandVersion -FilePath "cargo"
    if (-not $cargoVer) { throw "Required tool 'cargo' not found in PATH." }
    Write-Host "    cargo      : $cargoVer"

    $nodeVer = Test-CommandVersion -FilePath "node"
    if (-not $nodeVer) { throw "Required tool 'node' not found in PATH." }
    Write-Host "    node       : $nodeVer"

    $npmVer = Test-CommandVersion -FilePath "npm"
    if (-not $npmVer) { throw "Required tool 'npm' not found in PATH." }
    Write-Host "    npm        : $npmVer"

    $tauriRunner = $null
    $tauriVer = Test-CommandVersion -FilePath "cargo" -Arguments @("tauri", "--version")
    if ($tauriVer) {
        $tauriRunner = "cargo"
        Write-Host "    cargo-tauri: $tauriVer"
    } else {
        $npxTauriVer = Test-CommandVersion -FilePath "npx" -Arguments @("--no-install", "tauri", "--version")
        if ($npxTauriVer) {
            $tauriRunner = "npx"
            Write-Host "    tauri-cli  : $npxTauriVer (via npx)"
        } else {
            throw "Tauri CLI not found. Install 'cargo-tauri' or run 'npm ci' to install @tauri-apps/cli."
        }
    }

    if ($Publish) {
        $ghVer = Test-CommandVersion -FilePath "gh"
        if (-not $ghVer) {
            throw "-Publish requested, but GitHub CLI ('gh') is not installed."
        }
        $prevPref = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        & gh auth status 2>&1 | Out-Null
        $ghAuthCode = $LASTEXITCODE
        $ErrorActionPreference = $prevPref
        if ($ghAuthCode -ne 0) {
            throw "-Publish requested, but 'gh' CLI is not authenticated. Run 'gh auth login' first."
        }
        Write-Host "    gh         : authenticated"
    }

    # -------------------------------------------------------------------------
    # 1.5. Ensure required native runtime libraries (pdfium.dll)
    # -------------------------------------------------------------------------
    Write-Step "Checking bundled native runtime libraries"
    $null = Ensure-PdfiumDll -Root $ProjectRoot

    # -------------------------------------------------------------------------
    # 2. Version consistency verification across all 4 manifests
    # -------------------------------------------------------------------------
    Write-Step "Verifying version consistency across manifests"

    $pkgJsonPath = Join-Path $ProjectRoot "package.json"
    $rootCargoPath = Join-Path $ProjectRoot "Cargo.toml"
    $tauriCargoPath = Join-Path $ProjectRoot "src-tauri\Cargo.toml"
    $tauriConfPath = Join-Path $ProjectRoot "src-tauri\tauri.conf.json"

    $pkgJson = Get-Content -Path $pkgJsonPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $tauriConf = Get-Content -Path $tauriConfPath -Raw -Encoding UTF8 | ConvertFrom-Json

    $pkgVersion = [string]$pkgJson.version
    $tauriConfVersion = [string]$tauriConf.version
    $workspaceVersion = Get-TomlSectionKey -FilePath $rootCargoPath -Section "workspace.package" -Key "version"

    $tauriCargoWorkspaceFlag = Get-TomlSectionKey -FilePath $tauriCargoPath -Section "package" -Key "version.workspace"
    if ($tauriCargoWorkspaceFlag -eq "true") {
        $tauriCargoVersion = $workspaceVersion
        $tauriCargoSource = "$workspaceVersion (via workspace)"
    } else {
        $tauriCargoVersion = Get-TomlSectionKey -FilePath $tauriCargoPath -Section "package" -Key "version"
        $tauriCargoSource = $tauriCargoVersion
    }

    Write-Host "    package.json            : $pkgVersion"
    Write-Host "    Cargo.toml (workspace)  : $workspaceVersion"
    Write-Host "    src-tauri/Cargo.toml    : $tauriCargoSource"
    Write-Host "    src-tauri/tauri.conf    : $tauriConfVersion"

    $semverPattern = '^\d+\.\d+\.\d+(-[0-9A-Za-z.-]+)?(\+[0-9A-Za-z.-]+)?$'
    foreach ($entry in @(
        @{ Name = "package.json"; Val = $pkgVersion },
        @{ Name = "Cargo.toml"; Val = $workspaceVersion },
        @{ Name = "src-tauri/Cargo.toml"; Val = $tauriCargoVersion },
        @{ Name = "src-tauri/tauri.conf.json"; Val = $tauriConfVersion }
    )) {
        if ([string]::IsNullOrWhiteSpace($entry.Val) -or ($entry.Val -notmatch $semverPattern)) {
            throw "Invalid or missing semver in $($entry.Name): '$($entry.Val)'"
        }
    }

    $uniqueVersions = @(@($pkgVersion, $workspaceVersion, $tauriCargoVersion, $tauriConfVersion) | Select-Object -Unique)
    if ($uniqueVersions.Count -ne 1) {
        throw "Version mismatch across manifests! Ensure package.json, Cargo.toml, src-tauri/Cargo.toml, and src-tauri/tauri.conf.json all share the exact same version."
    }

    $canonicalVersion = $pkgVersion

    if (-not [string]::IsNullOrWhiteSpace($Version)) {
        $expectedVersion = $Version.Trim().TrimStart('v', 'V')
        if ($expectedVersion -notmatch $semverPattern) {
            throw "Invalid -Version parameter '$Version'. Expected semver such as '1.0.0'."
        }
        if ($expectedVersion -ne $canonicalVersion) {
            throw "-Version '$expectedVersion' does not match manifest version '$canonicalVersion'."
        }
        Write-Host "    -Version validated      : $expectedVersion" -ForegroundColor Green
    }

    # -------------------------------------------------------------------------
    # 3. Tests and frontend verification
    # -------------------------------------------------------------------------
    if (-not $SkipTests) {
        Write-Step "Running workspace tests & frontend build"
        Invoke-Checked -FilePath "cargo" -Arguments @("test", "--workspace")
        Invoke-Checked -FilePath "npx" -Arguments @("--no-install", "tsc", "--noEmit")
        Invoke-Checked -FilePath "npm" -Arguments @("run", "build")
    } else {
        Write-Step "Skipping tests (-SkipTests)"
    }

    # -------------------------------------------------------------------------
    # 4. Build NSIS installer for x86_64-pc-windows-msvc
    # -------------------------------------------------------------------------
    Write-Step "Building Windows NSIS installer ($TargetTriple)"
    if ($tauriRunner -eq "cargo") {
        Invoke-Checked -FilePath "cargo" -Arguments @("tauri", "build", "--bundles", "nsis", "--target", $TargetTriple)
    } else {
        Invoke-Checked -FilePath "npx" -Arguments @("--no-install", "tauri", "build", "--bundles", "nsis", "--target", $TargetTriple)
    }

    # -------------------------------------------------------------------------
    # 5. Locate built binary and NSIS installer
    # -------------------------------------------------------------------------
    Write-Step "Locating build outputs"

    $candidateReleaseDirs = @(
        (Join-Path $ProjectRoot "target\$TargetTriple\release"),
        (Join-Path $ProjectRoot "target\release"),
        (Join-Path $ProjectRoot "src-tauri\target\$TargetTriple\release"),
        (Join-Path $ProjectRoot "src-tauri\target\release")
    )

    $releaseDir = $null
    $nsisExe = $null
    $appExe = $null

    foreach ($dir in $candidateReleaseDirs) {
        $nsisDir = Join-Path $dir "bundle\nsis"
        $exePath = Join-Path $dir "rasd.exe"
        if ((Test-Path $nsisDir) -and (Test-Path $exePath)) {
            $foundInstallers = @(Get-ChildItem -Path $nsisDir -Filter "*.exe" -File |
                Where-Object { $_.Name -ine "RasdSetup.exe" } |
                Sort-Object LastWriteTime -Descending)
            if ($foundInstallers.Count -gt 0) {
                $releaseDir = $dir
                $nsisExe = $foundInstallers[0].FullName
                $appExe = $exePath
                break
            }
        }
    }

    if (-not $releaseDir -or -not $nsisExe -or -not $appExe) {
        throw "Could not locate built rasd.exe and NSIS installer. Checked:`n  $($candidateReleaseDirs -join "`n  ")"
    }

    Write-Host "    Release dir   : $releaseDir"
    Write-Host "    NSIS installer: $nsisExe"
    Write-Host "    App binary    : $appExe"

    # -------------------------------------------------------------------------
    # 6. Assemble release_artifacts/rasd-rust version <major.minor>/
    # -------------------------------------------------------------------------
    if ($canonicalVersion -notmatch '^(\d+\.\d+)\.') {
        throw "Could not extract major.minor from canonical version '$canonicalVersion'."
    }
    $majorMinor = $Matches[1]
    $versionFolderName = "rasd-rust version $majorMinor"

    Write-Step "Packaging release_artifacts/$versionFolderName/ for v$canonicalVersion"

    $artifactsRoot = Join-Path $ProjectRoot "release_artifacts"
    if (-not (Test-Path $artifactsRoot)) {
        New-Item -ItemType Directory -Path $artifactsRoot -Force | Out-Null
    }
    # Clean up any stale loose files directly in release_artifacts/ root while preserving older version folders.
    Get-ChildItem -Path $artifactsRoot -File -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue

    $artifactsDir = Join-Path $artifactsRoot $versionFolderName
    if (Test-Path $artifactsDir) {
        Remove-Item -Path $artifactsDir -Recurse -Force
    }
    New-Item -ItemType Directory -Path $artifactsDir -Force | Out-Null

    $canonicalInstallerName = "RasdSetup.exe"
    $versionedInstallerName = "Rasd_v${canonicalVersion}_x64-setup.exe"
    $portableZipName = "Rasd_v${canonicalVersion}_portable_x64.zip"
    $sha256SumsName = "SHA256SUMS.txt"

    $canonicalInstallerPath = Join-Path $artifactsDir $canonicalInstallerName
    $versionedInstallerPath = Join-Path $artifactsDir $versionedInstallerName
    $portableZipPath = Join-Path $artifactsDir $portableZipName
    $sha256SumsPath = Join-Path $artifactsDir $sha256SumsName

    Copy-Item -Path $nsisExe -Destination $canonicalInstallerPath -Force
    Copy-Item -Path $nsisExe -Destination $versionedInstallerPath -Force

    # Build portable ZIP with rasd.exe + any required runtime DLLs
    $stagingRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("rasd_portable_" + [guid]::NewGuid().ToString("N"))
    $portableFolderName = "Rasd_v${canonicalVersion}_portable_x64"
    $portableFolder = Join-Path $stagingRoot $portableFolderName
    New-Item -ItemType Directory -Path $portableFolder -Force | Out-Null

    try {
        Copy-Item -Path $appExe -Destination (Join-Path $portableFolder "rasd.exe") -Force

        # Collect any DLLs declared in src-tauri/tauri.conf.json bundle.resources
        $resourceDllPaths = [System.Collections.Generic.List[string]]::new()
        if (($tauriConf.PSObject.Properties.Name -contains "bundle") -and $tauriConf.bundle -and ($tauriConf.bundle.PSObject.Properties.Name -contains "resources") -and $tauriConf.bundle.resources) {
            $resourcesObj = $tauriConf.bundle.resources
            $srcTauriDir = Join-Path $ProjectRoot "src-tauri"
            if ($resourcesObj -is [System.Array]) {
                foreach ($res in $resourcesObj) {
                    $resolved = Resolve-Path -Path (Join-Path $srcTauriDir $res) -ErrorAction SilentlyContinue
                    if ($resolved) {
                        foreach ($item in @($resolved)) {
                            if ($item.Path -like "*.dll") {
                                $resourceDllPaths.Add($item.Path)
                            }
                        }
                    }
                }
            } else {
                foreach ($prop in $resourcesObj.PSObject.Properties) {
                    $resolved = Resolve-Path -Path (Join-Path $srcTauriDir $prop.Name) -ErrorAction SilentlyContinue
                    if ($resolved) {
                        foreach ($item in @($resolved)) {
                            if ($item.Path -like "*.dll") {
                                $resourceDllPaths.Add($item.Path)
                            }
                        }
                    }
                }
            }
        }

        # Copy required runtime DLLs (e.g. pdfium.dll) — fail loudly if missing
        foreach ($dllName in $RequiredRuntimeDlls) {
            $candidates = @(
                (Join-Path $releaseDir $dllName),
                (Join-Path $ProjectRoot "src-tauri\$dllName"),
                (Join-Path $ProjectRoot "src-tauri\resources\$dllName")
            )
            $foundDll = $candidates | Where-Object { Test-Path $_ } | Select-Object -First 1
            if ($foundDll) {
                $resourceDllPaths.Add($foundDll)
            } else {
                throw "Required runtime DLL '$dllName' not found! Checked:`n  $($candidates -join "`n  ")"
            }
        }

        $seenDllNames = [System.Collections.Generic.HashSet[string]]::new([System.StringComparer]::OrdinalIgnoreCase)
        foreach ($dllPath in $resourceDllPaths) {
            $leaf = Split-Path -Leaf $dllPath
            if (-not $seenDllNames.Add($leaf)) {
                continue
            }
            $destDll = Join-Path $portableFolder $leaf
            Copy-Item -Path $dllPath -Destination $destDll -Force
            Write-Host "    Bundled DLL   : $leaf"
        }

        Compress-Archive -Path $portableFolder -DestinationPath $portableZipPath -CompressionLevel Optimal -Force
    } finally {
        if (Test-Path $stagingRoot) {
            Remove-Item -Path $stagingRoot -Recurse -Force -ErrorAction SilentlyContinue
        }
    }

    # Generate SHA256SUMS.txt (standard sha256sum format: "<hex>  <filename>", LF, UTF-8 without BOM)
    $releaseFiles = @(
        @{ Name = $canonicalInstallerName; Path = $canonicalInstallerPath },
        @{ Name = $versionedInstallerName; Path = $versionedInstallerPath },
        @{ Name = $portableZipName; Path = $portableZipPath }
    )

    $sumLines = [System.Collections.Generic.List[string]]::new()
    foreach ($rf in $releaseFiles) {
        $hash = (Get-FileHash -Path $rf.Path -Algorithm SHA256).Hash.ToLowerInvariant()
        $sumLines.Add("$hash  $($rf.Name)")
        $sizeMb = [math]::Round((Get-Item $rf.Path).Length / 1MB, 2)
        Write-Host ("    {0,-42} {1,7} MB  sha256:{2}" -f $rf.Name, $sizeMb, $hash)
    }

    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($sha256SumsPath, ($sumLines -join "`n") + "`n", $utf8NoBom)
    Write-Host "    $sha256SumsName written."

    # -------------------------------------------------------------------------
    # 7. Optional draft GitHub Release publication
    # -------------------------------------------------------------------------
    if ($Publish) {
        Write-Step "Publishing draft GitHub Release v$canonicalVersion to $RepoSlug"
        $tagName = "v$canonicalVersion"
        Invoke-Checked -FilePath "gh" -Arguments @(
            "release", "create", $tagName,
            "--repo", $RepoSlug,
            "--draft",
            "--title", "Rasd $tagName",
            "--generate-notes",
            $canonicalInstallerPath,
            $versionedInstallerPath,
            $portableZipPath,
            $sha256SumsPath
        )
        Write-Host "    Draft release $tagName created on $RepoSlug." -ForegroundColor Green
    }

    Write-Step "Release artifacts ready in $artifactsDir"
} finally {
    Pop-Location
}
