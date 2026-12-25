# Installs standalone modot on Windows, or updates it to the latest release. Run it again to update:
#   irm https://raw.githubusercontent.com/deucebucket/modot/main/install.ps1 | iex
# To go back to an older version on purpose:
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/deucebucket/modot/main/install.ps1))) --allow-older
#
# What it checks:
# - always, that the download matches the release's SHA256SUMS.txt: it arrived whole;
# - releases from before attestations (listed in $Legacy below) install only when the download has the digest
#   written here, whatever the release says;
# - every other release, with the GitHub CLI (gh) signed in, must pass `gh attestation verify`: this repository's
#   release workflow made that file for that release's tag, on GitHub's own runners;
# - an older version than the one installed is refused, unless --allow-older is given.
# Anything else leaves the old version as it was. Where: %LOCALAPPDATA%\modot-standalone-windows-x86_64
# ($env:MODOT_HOME to change it), put on the user's PATH.
# Everything is in one function, called on the last line: a download cut off half way runs nothing.

# Releases made before releases carried attestations, with the SHA-256 of each standalone archive. The first
# release after an attested one removes these lines in its own pull request (see docs/releasing.md).
$Legacy = @(
    'v0.5.0 modot-standalone-linux-x86_64.tar.gz f54bfa88e0b7ac6eae71722cbf77f97f087bf09e69ceadfbc543abb65c5334ee'
    'v0.5.0 modot-standalone-linux-arm64.tar.gz e3078c5ed4dfacd71a27e1efb08003959ed4b484314266580bb740ec3326abac'
    'v0.5.0 modot-standalone-macos-arm64.tar.gz 3c18c18bef1d2edb199612495b5d86b6308f620fa0b98221881bd653991b631f'
    'v0.5.0 modot-standalone-windows-x86_64.zip 6e55b07bc5548d85849ecabeb2a7b9452710875ede9eb01bdcd6d778307fb9f4'
)

function Install-Modot {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'  # the progress bar makes downloads many times slower
    $allowOlder = $false
    foreach ($word in $args) {
        if ($word -eq '--allow-older') { $allowOlder = $true }
        else { throw "modot: the installer takes only --allow-older, not $word." }
    }
    $repository = 'deucebucket/modot'
    $github = if ($env:MODOT_GITHUB) { $env:MODOT_GITHUB } else { 'https://github.com' }
    $gh = if ($env:MODOT_GH) { $env:MODOT_GH } else { 'gh' }
    $name = 'modot-standalone-windows-x86_64'
    $archive = "$name.zip"
    $data = if ($env:MODOT_HOME) { $env:MODOT_HOME } else { $env:LOCALAPPDATA }
    $target = Join-Path $data $name
    function Fail($why) { throw "modot: $why Nothing was installed; any older version is as it was." }
    function VersionOf($text) { if ("$text" -match '^modot (\d+(\.\d+)*)') { [version]($Matches[1] + $(if ($Matches[1] -notmatch '\.') { '.0' })) } }

    if ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64') {
        throw "modot: there is no standalone version for $env:PROCESSOR_ARCHITECTURE. The add-on works with your own Godot: https://github.com/$repository#add-on"
    }

    # The latest release's tag comes first, so everything downloaded, and what is checked, is of that one release.
    # With gh signed in, gh says it; otherwise the address github.com/.../releases/latest leads to does.
    $tag = ''
    $proof = ''
    $attest = $false
    if (-not (Get-Command $gh -ErrorAction SilentlyContinue)) {
        $proof = 'checksum only; install gh (https://cli.github.com) to check who made it'
    } else {
        & $gh auth status *> $null
        if ($LASTEXITCODE -ne 0) {
            $proof = 'checksum only; sign gh in (gh auth login) to check who made it'
        } else {
            $attest = $true
            $tag = (& $gh release view --repo $repository --json tagName --jq .tagName | Out-String).Trim()
            if ($LASTEXITCODE -ne 0 -or -not $tag) { Fail 'gh could not find the latest release.' }
        }
    }
    if (-not $tag) {
        try {
            $request = [System.Net.HttpWebRequest]::Create("$github/$repository/releases/latest")
            $request.Method = 'HEAD'
            $request.AllowAutoRedirect = $false
            $response = $request.GetResponse()
            $where = $response.Headers['Location']
            $response.Close()
            if ("$where" -match '/releases/tag/([^/?#]+)') { $tag = $Matches[1] }
        } catch { }
    }
    if (-not $tag) { Fail "Could not find which release is the latest at $github/$repository/releases/latest." }
    $release = "$github/$repository/releases/download/$tag"

    New-Item -ItemType Directory -Force -Path $data | Out-Null
    $work = Join-Path $data (".modot-install." + [guid]::NewGuid().ToString('N').Substring(0, 8))  # beside the target, so the swap is a rename
    New-Item -ItemType Directory -Path $work | Out-Null
    try {
        try {
            Invoke-WebRequest -UseBasicParsing -Uri "$release/SHA256SUMS.txt" -OutFile (Join-Path $work 'SHA256SUMS.txt')
            Invoke-WebRequest -UseBasicParsing -Uri "$release/$archive" -OutFile (Join-Path $work $archive)
        } catch { Fail "Could not download from ${release}: $($_.Exception.Message)." }
        $wanted = $null
        foreach ($line in Get-Content (Join-Path $work 'SHA256SUMS.txt')) {
            $parts = $line.Trim() -split '\s+', 2
            if ($parts.Count -eq 2 -and $parts[1].TrimStart('*') -eq $archive) { $wanted = $parts[0].ToLower() }
        }
        if (-not $wanted) { Fail "SHA256SUMS.txt doesn't list $archive." }
        $got = (Get-FileHash -Algorithm SHA256 (Join-Path $work $archive)).Hash.ToLower()
        if ($got -ne $wanted) { Fail "$archive doesn't match SHA256SUMS.txt (expected $wanted, got $got): changed or damaged on the way." }
        $known = $Legacy | ForEach-Object { $f = $_ -split ' '; [pscustomobject]@{ Tag = $f[0]; File = $f[1]; Digest = $f[2] } } |
            Where-Object { $_.File -eq $archive }
        $pinned = $known | Where-Object { $_.Tag -eq $tag } | Select-Object -First 1
        if ($pinned) {
            if ($got -ne $pinned.Digest) { Fail "$archive of $tag doesn't have the digest this installer knows for it (expected $($pinned.Digest), got $got)." }
            $proof = "the digest this installer knows for $tag, which is from before releases were attested"
        } elseif ($attest) {
            $said = & $gh attestation verify (Join-Path $work $archive) --repo $repository `
                --signer-workflow "$repository/.github/workflows/engine.yml" --source-ref "refs/tags/$tag" `
                --deny-self-hosted-runners 2>&1 | Out-String
            if ($LASTEXITCODE -ne 0) { Fail "$archive has no valid attestation from $repository's release workflow for ${tag}: $($said.Trim())" }
            $proof = "checksum and attestation of $repository's release workflow for $tag"
        }

        $new = Join-Path $work 'new'
        Expand-Archive -Path (Join-Path $work $archive) -DestinationPath $new
        $program = Join-Path $new "$name\modot.exe"
        if (-not (Test-Path $program)) { Fail "$archive has no $name\modot.exe in it." }
        $now = (& $program --version | Out-String).Trim()
        $before = ''
        if (Test-Path (Join-Path $target 'modot.exe')) { $before = (& (Join-Path $target 'modot.exe') --version 2>$null | Out-String).Trim() }
        $old, $newer = (VersionOf $before), (VersionOf $now)
        if ($old -and $newer -and $newer -lt $old -and -not $allowOlder) {
            Fail "The release offers modot $newer, older than the $old installed. To go back on purpose, give --allow-older."
        }
        if (Test-Path $target) {
            try { Move-Item -Path $target -Destination (Join-Path $work 'old') }
            catch { Fail "$target is in use. Stop the games and agents that use modot (modot stop), then run this again." }
        }
        Move-Item -Path (Join-Path $new $name) -Destination $target
    } finally {
        Remove-Item -Recurse -Force -Path $work -ErrorAction SilentlyContinue
    }

    if ($before -and $before -ne $now) { "Updated: $before"; "     to: $now" }
    elseif ($before) { "Already the latest: $now" }
    else { "Installed: $now" }
    "Checked: $proof"
    $path = [Environment]::GetEnvironmentVariable('Path', 'User')
    if (-not (($path -split ';') -contains $target)) {
        if ($env:MODOT_NO_PATH) { "Add $target to your PATH." }
        else {
            [Environment]::SetEnvironmentVariable('Path', ((@($path, $target) | Where-Object { $_ }) -join ';'), 'User')
            "Put $target on your PATH. Open a new terminal to use modot."
        }
    }
}

Install-Modot @args
