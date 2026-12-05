param(
    [Parameter(Mandatory=$true)][string]$Sdk,
    [string]$OutputDirectory = (Join-Path $PSScriptRoot '..\dist')
)
$ErrorActionPreference = 'Stop'
$keyDir = Join-Path $PSScriptRoot 'signing'
$key = Join-Path $keyDir 'reader.p12'
$passwordFile = Join-Path $keyDir 'store.pass'
$null = New-Item -ItemType Directory -Force -Path $keyDir
if (!(Test-Path -LiteralPath $key)) {
    if (!(Test-Path -LiteralPath $passwordFile)) {
        $bytes = New-Object byte[] 48
        $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
        [IO.File]::WriteAllText($passwordFile, [Convert]::ToBase64String($bytes), [Text.Encoding]::ASCII)
    }
    & keytool -genkeypair -keystore $key -storetype PKCS12 -storepass:file $passwordFile -keypass:file $passwordFile -alias reader -keyalg RSA -keysize 3072 -validity 10000 -dname 'CN=JMComic Reader, O=Cookie-Zalea'
    if ($LASTEXITCODE -ne 0) { throw 'Cannot create the project signing key.' }
}
if (!(Test-Path -LiteralPath $passwordFile)) { throw 'Restore the password file for the existing signing key.' }
$buildTools = Join-Path $Sdk 'build-tools\35.0.0'
$unsigned = Join-Path $PSScriptRoot 'app\build\outputs\apk\release\app-release-unsigned.apk'
$null = New-Item -ItemType Directory -Force -Path $OutputDirectory
$versionLine = Select-String -LiteralPath (Join-Path $PSScriptRoot '..\config.py') -Pattern '^VERSION = "([^"]+)"'
$version = $versionLine.Matches[0].Groups[1].Value
$output = Join-Path $OutputDirectory "JMComic-Reader-$version.apk"
& (Join-Path $buildTools 'zipalign.exe') -c -P 16 4 $unsigned
if ($LASTEXITCODE -ne 0) { throw 'APK alignment check failed.' }
& (Join-Path $buildTools 'apksigner.bat') sign --ks $key --ks-key-alias reader --ks-pass "file:$passwordFile" --v4-signing-enabled false --out $output $unsigned
if ($LASTEXITCODE -ne 0) { throw 'APK signing failed.' }
& (Join-Path $buildTools 'apksigner.bat') verify --verbose --print-certs $output
if ($LASTEXITCODE -ne 0) { throw 'APK signature verification failed.' }

