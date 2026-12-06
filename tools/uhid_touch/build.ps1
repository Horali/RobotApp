<#
.SYNOPSIS
    Builds all three artifacts in tools/uhid_touch/:
      1. uhid_touch_arm64  (Android 13 arm64 PIE binary for /dev/uhid touchscreen)
      2. touch_tools.dex   (app_process fallback daemon TouchInject)
      3. MotionProbe.apk   (signed debug probe APK for MotionEvent/verifyInputEvent telemetry)
#>

[CmdletBinding()]
param(
    [string]$AndroidSdk = $(if ($env:ANDROID_SDK_ROOT) { $env:ANDROID_SDK_ROOT } elseif ($env:ANDROID_HOME) { $env:ANDROID_HOME } else { "C:\Users\child\AppData\Local\Android\Sdk" }),
    [string]$NdkVersion = "29.0.13846066",
    [string]$BuildToolsVersion = "35.0.0",
    [string]$CompilePlatform = "android-35",
    [string]$JdkBin = "C:\Program Files\Microsoft\jdk-17.0.20.101-hotspot\bin"
)

$ErrorActionPreference = "Stop"

$RootDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$BuildDir = Join-Path $RootDir "build"

$NdkBin = Join-Path $AndroidSdk "ndk\$NdkVersion\toolchains\llvm\prebuilt\windows-x86_64\bin"
$Clang = Join-Path $NdkBin "aarch64-linux-android33-clang.cmd"
$ReadElf = Join-Path $NdkBin "llvm-readelf.exe"
$BuildTools = Join-Path $AndroidSdk "build-tools\$BuildToolsVersion"
$Aapt2 = Join-Path $BuildTools "aapt2.exe"
$D8 = Join-Path $BuildTools "d8.bat"
$ZipAlign = Join-Path $BuildTools "zipalign.exe"
$ApkSigner = Join-Path $BuildTools "apksigner.bat"
$DexDump = Join-Path $BuildTools "dexdump.exe"
$AndroidJar = Join-Path $AndroidSdk "platforms\$CompilePlatform\android.jar"

$Javac = Join-Path $JdkBin "javac.exe"
$Jar = Join-Path $JdkBin "jar.exe"
$Keytool = Join-Path $JdkBin "keytool.exe"

foreach ($tool in @($Clang, $Aapt2, $D8, $ZipAlign, $ApkSigner, $AndroidJar, $Javac, $Jar, $Keytool)) {
    if (-not (Test-Path $tool)) {
        throw "Required toolchain file not found: $tool"
    }
}

function Invoke-Checked {
    param(
        [string]$Exe,
        [string[]]$ToolArgs,
        [string]$Label
    )
    Write-Host "  -> $Label"
    & $Exe @ToolArgs
    if ($LASTEXITCODE -ne 0) {
        throw "$Label failed with exit code $LASTEXITCODE"
    }
}

# Clean build intermediates
if (Test-Path $BuildDir) {
    Remove-Item -Recurse -Force $BuildDir
}
New-Item -ItemType Directory -Path $BuildDir | Out-Null

# ============================================================================
# 1. Build uhid_touch_arm64
# ============================================================================
Write-Host "[1/3] Building uhid_touch_arm64..."
$UhidSrc = Join-Path $RootDir "uhid_touch.c"
$UhidOut = Join-Path $RootDir "uhid_touch_arm64"

Invoke-Checked -Exe $Clang -Label "clang aarch64-linux-android33" -ToolArgs @(
    "-O2",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-fPIE",
    "-pie",
    "-o", $UhidOut,
    $UhidSrc,
    "-lm"
)

if (Test-Path $ReadElf) {
    Write-Host "  Verifying ELF header:"
    & $ReadElf -h $UhidOut | Select-String "Class:|Type:|Machine:" | ForEach-Object { Write-Host "    $_" }
    & $ReadElf -d $UhidOut | Select-String "NEEDED" | ForEach-Object { Write-Host "    $_" }
}
$uhidSize = (Get-Item $UhidOut).Length
Write-Host "  Built $UhidOut ($uhidSize bytes)"

# ============================================================================
# 2. Build touch_tools.dex (TouchInject)
# ============================================================================
Write-Host "[2/3] Building touch_tools.dex..."
$InjectSrc = Join-Path $RootDir "TouchInject.java"
$InjectClasses = Join-Path $BuildDir "touch_inject_classes"
$InjectDexDir = Join-Path $BuildDir "touch_inject_dex"
$DexOut = Join-Path $RootDir "touch_tools.dex"

New-Item -ItemType Directory -Path $InjectClasses, $InjectDexDir | Out-Null

Invoke-Checked -Exe $Javac -Label "javac TouchInject.java" -ToolArgs @(
    "-source", "11",
    "-target", "11",
    "-encoding", "UTF-8",
    "-Xlint:deprecation",
    "-classpath", $AndroidJar,
    "-d", $InjectClasses,
    $InjectSrc
)

$injectClassFiles = @(Get-ChildItem -Recurse -File -Filter "*.class" -Path $InjectClasses | ForEach-Object { $_.FullName })
if ($injectClassFiles.Count -eq 0) {
    throw "No .class files produced for TouchInject"
}

$d8Args = @("--min-api", "26", "--lib", $AndroidJar, "--output", $InjectDexDir) + $injectClassFiles
Invoke-Checked -Exe $D8 -Label "d8 touch_tools.dex" -ToolArgs $d8Args

Copy-Item -Force (Join-Path $InjectDexDir "classes.dex") $DexOut

# Verify DEX magic header
$dexBytes = [System.IO.File]::ReadAllBytes($DexOut)
$dexMagic = [System.Text.Encoding]::ASCII.GetString($dexBytes, 0, 7) -replace "`n", "\n"
Write-Host "  DEX header: $dexMagic ($($dexBytes.Length) bytes)"
if (Test-Path $DexDump) {
    & $DexDump -f $DexOut | Select-String "Class descriptor" | ForEach-Object { Write-Host "    $_" }
}

# ============================================================================
# 3. Build & sign MotionProbe.apk
# ============================================================================
Write-Host "[3/3] Building MotionProbe.apk..."
$ProbeDir = Join-Path $RootDir "motion_probe"
$ProbeManifest = Join-Path $ProbeDir "AndroidManifest.xml"
$ProbeResDir = Join-Path $ProbeDir "res"
$ProbeSrcDir = Join-Path $ProbeDir "src"

$ProbeFlatDir = Join-Path $BuildDir "probe_flat"
$ProbeGenDir = Join-Path $BuildDir "probe_gen"
$ProbeClassesDir = Join-Path $BuildDir "probe_classes"
$ProbeDexDir = Join-Path $BuildDir "probe_dex"
$ProbeUnaligned = Join-Path $BuildDir "probe_unaligned.apk"
$ProbeAligned = Join-Path $BuildDir "probe_aligned.apk"
$ApkOut = Join-Path $RootDir "MotionProbe.apk"
$ApkIdsig = "$ApkOut.idsig"

New-Item -ItemType Directory -Path $ProbeFlatDir, $ProbeGenDir, $ProbeClassesDir, $ProbeDexDir | Out-Null

Invoke-Checked -Exe $Aapt2 -Label "aapt2 compile resources" -ToolArgs @(
    "compile",
    "--dir", $ProbeResDir,
    "-o", $ProbeFlatDir
)

$flatFiles = @(Get-ChildItem -File -Filter "*.flat" -Path $ProbeFlatDir | ForEach-Object { $_.FullName })
$linkArgs = @(
    "link",
    "-I", $AndroidJar,
    "--manifest", $ProbeManifest,
    "--min-sdk-version", "26",
    "--target-sdk-version", "33",
    "--java", $ProbeGenDir,
    "-o", $ProbeUnaligned
) + $flatFiles
Invoke-Checked -Exe $Aapt2 -Label "aapt2 link APK" -ToolArgs $linkArgs

$probeJavaFiles = @(
    Get-ChildItem -Recurse -File -Filter "*.java" -Path $ProbeSrcDir, $ProbeGenDir |
    ForEach-Object { $_.FullName }
)
$probeJavacArgs = @(
    "-source", "11",
    "-target", "11",
    "-encoding", "UTF-8",
    "-classpath", $AndroidJar,
    "-d", $ProbeClassesDir
) + $probeJavaFiles
Invoke-Checked -Exe $Javac -Label "javac MotionProbe" -ToolArgs $probeJavacArgs

$probeClassFiles = @(Get-ChildItem -Recurse -File -Filter "*.class" -Path $ProbeClassesDir | ForEach-Object { $_.FullName })
$probeD8Args = @("--min-api", "26", "--lib", $AndroidJar, "--output", $ProbeDexDir) + $probeClassFiles
Invoke-Checked -Exe $D8 -Label "d8 MotionProbe classes.dex" -ToolArgs $probeD8Args

# Pack classes.dex at root of APK
Push-Location $ProbeDexDir
try {
    Invoke-Checked -Exe $Jar -Label "jar add classes.dex to APK" -ToolArgs @("uf", $ProbeUnaligned, "classes.dex")
} finally {
    Pop-Location
}

Invoke-Checked -Exe $ZipAlign -Label "zipalign MotionProbe.apk" -ToolArgs @(
    "-f", "-p", "4",
    $ProbeUnaligned,
    $ProbeAligned
)

# Resolve or generate debug keystore
$UserDebugKeystore = Join-Path $env:USERPROFILE ".android\debug.keystore"
$LocalDebugKeystore = Join-Path $RootDir "debug.keystore"
if (Test-Path $UserDebugKeystore) {
    $KeystorePath = $UserDebugKeystore
} else {
    $KeystorePath = $LocalDebugKeystore
    if (-not (Test-Path $KeystorePath)) {
        Invoke-Checked -Exe $Keytool -Label "keytool generate debug.keystore" -ToolArgs @(
            "-genkeypair", "-v",
            "-keystore", $KeystorePath,
            "-storepass", "android",
            "-alias", "androiddebugkey",
            "-keypass", "android",
            "-keyalg", "RSA",
            "-keysize", "2048",
            "-validity", "10000",
            "-dname", "CN=Android Debug,O=Android,C=US"
        )
    }
}

if (Test-Path $ApkIdsig) {
    Remove-Item -Force $ApkIdsig
}

Invoke-Checked -Exe $ApkSigner -Label "apksigner sign MotionProbe.apk" -ToolArgs @(
    "sign",
    "--ks", $KeystorePath,
    "--ks-key-alias", "androiddebugkey",
    "--ks-pass", "pass:android",
    "--key-pass", "pass:android",
    "--v1-signing-enabled", "true",
    "--v2-signing-enabled", "true",
    "--v3-signing-enabled", "true",
    "--out", $ApkOut,
    $ProbeAligned
)

if (Test-Path $ApkIdsig) {
    Remove-Item -Force $ApkIdsig
}

Invoke-Checked -Exe $ApkSigner -Label "apksigner verify MotionProbe.apk" -ToolArgs @(
    "verify",
    "--verbose",
    $ApkOut
)

Write-Host "  APK badging:"
& $Aapt2 dump badging $ApkOut | Select-String "^package:|^sdkVersion:|^targetSdkVersion:|^launchable-activity:" | ForEach-Object { Write-Host "    $_" }

Write-Host ""
Write-Host "ALL 3 ARTIFACTS BUILT AND VERIFIED:"
Get-Item $UhidOut, $DexOut, $ApkOut | Format-Table Name, Length, LastWriteTime -AutoSize
