# Installs metr on Windows (Docker Desktop with the WSL 2 backend). Same result as install.sh, without Bash.
# Works with Windows PowerShell 5.1 and PowerShell 7. This file is plain ASCII on purpose (no BOM needed).
#
#   Invoke-WebRequest -UseBasicParsing https://raw.githubusercontent.com/marchapunkt/metr/main/paket/install.ps1 -OutFile install.ps1
#   powershell -ExecutionPolicy Bypass -File .\install.ps1
#
# Options (each also as an environment variable METR_...; the parameter wins):
#   -Dir <folder>          METR_DIR            default: <your user folder>\metr
#   -Project <name>        METR_PROJECT        default: metr (a-z, 0-9, _ and -)
#   -Port <n>              METR_PORT           default: 8095
#   -IngestPort <n>        METR_INGEST_PORT    default: 8098
#   -Version <tag>         METR_VERSION        default: latest
#   -TimeZone <IANA name>  METR_TIMEZONE       default: Europe/Berlin
#   -Language de|en        METR_LANGUAGE       default: language of Windows (de or en)
#   -Updater on|off        METR_UPDATER        default: on (update button in the web interface)
#   -Start yes|no          METR_START          default: yes
#   -Pull yes|no           METR_PULL           default: yes
#   -Source <URL|folder>   METR_SOURCE         where docker-compose.yml and .env.example come from
#   -Image, -UpdaterImage  METR_IMAGE, METR_UPDATER_IMAGE
# The script creates nothing outside the folder and never overwrites an existing installation (.env).
[CmdletBinding()]
param(
    [string]$Dir, [string]$Project, [string]$Port, [string]$IngestPort, [string]$Version, [string]$TimeZone,
    [string]$Language, [string]$Updater, [string]$Start, [string]$Pull, [string]$Source, [string]$Image,
    [string]$UpdaterImage
)
Set-StrictMode -Version 2
$ErrorActionPreference = 'Stop'

$Product = 'metr'
$Owner = 'marchapunkt'

function Get-Setting([string]$Value, [string]$EnvName, [string]$Default) {
    if ($Value) { return $Value }
    $e = [Environment]::GetEnvironmentVariable($EnvName)
    if ($e) { return $e }
    return $Default
}
function Test-On([string]$Value) { return @('on', 'yes', 'true', '1', 'an', 'ja') -contains $Value.ToLowerInvariant() }
function Write-Step([string]$Text) { Write-Host ''; Write-Host "==> $Text" }
function Stop-Install([string]$Text) { Write-Host ''; Write-Host "ERROR: $Text" -ForegroundColor Red; exit 1 }
# After the folder and .env exist a second run of this script refuses to start (it never overwrites .env), so say how to go on.
function Stop-After-Setup([string]$Text) {
    Stop-Install "$Text`nThe folder and .env are kept ($Dir). Fix the cause (for example a busy port: change METR_PORT or METR_INGEST_PORT in .env), then run 'docker compose up -d' in that folder. Do not run this script again; it would not change anything."
}

# Runs docker with the given arguments. Native error output must not turn into PowerShell errors (Windows PowerShell 5.1).
function Invoke-Docker([string[]]$DockerArgs, [switch]$Quiet) {
    $old = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        if ($Quiet) { & docker @DockerArgs 2>&1 | Out-Null } else { & docker @DockerArgs }
        return ($LASTEXITCODE -eq 0)
    } finally { $ErrorActionPreference = $old }
}

function New-RandomBytes([int]$Count) {
    $bytes = New-Object byte[] $Count
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return ,$bytes
}
function New-Secret {
    # 40 letters and digits (about 230 bits), same as install.sh
    $text = ''
    while ($text.Length -lt 40) { $text += ([Convert]::ToBase64String((New-RandomBytes 32)) -replace '[^A-Za-z0-9]', '') }
    return $text.Substring(0, 40)
}
function New-FernetKey {
    # 32 random bytes, URL-safe Base64 (encrypts stored broker passwords)
    return ([Convert]::ToBase64String((New-RandomBytes 32))).Replace('+', '-').Replace('/', '_')
}
function Get-LocalAddress {
    # address of the network card that leads outside; a UDP connect sends no packet
    try {
        $s = New-Object System.Net.Sockets.Socket([System.Net.Sockets.AddressFamily]::InterNetwork,
            [System.Net.Sockets.SocketType]::Dgram, [System.Net.Sockets.ProtocolType]::Udp)
        try { $s.Connect('192.0.2.1', 9); return $s.LocalEndPoint.Address.ToString() } finally { $s.Close() }
    } catch { return 'localhost' }
}
function Get-File([string]$From, [string]$Name, [string]$To) {
    if (Test-Path -LiteralPath $From -PathType Container) {
        Copy-Item -LiteralPath (Join-Path $From $Name) -Destination (Join-Path $To $Name)
    } else {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        Invoke-WebRequest -UseBasicParsing -Uri ($From.TrimEnd('/') + '/' + $Name) -OutFile (Join-Path $To $Name)
    }
}
function Set-PrivateFile([string]$Path) {
    # only the current user may read the file (it contains passwords)
    $onWindows = ($PSVersionTable.PSVersion.Major -lt 6) -or $IsWindows
    if ($onWindows) {
        $sid = [System.Security.Principal.WindowsIdentity]::GetCurrent().User.Value
        & icacls.exe $Path /inheritance:r /grant:r "*${sid}:(R,W)" | Out-Null
    } else {
        & chmod 600 $Path
    }
}

# ---------- settings ----------
$homeDir = [Environment]::GetFolderPath('UserProfile')
if (-not $homeDir) { $homeDir = $HOME }
$Dir = Get-Setting $Dir 'METR_DIR' (Join-Path $homeDir $Product)
$Project = Get-Setting $Project 'METR_PROJECT' $Product
$Port = Get-Setting $Port 'METR_PORT' '8095'
$IngestPort = Get-Setting $IngestPort 'METR_INGEST_PORT' '8098'
$Version = Get-Setting $Version 'METR_VERSION' 'latest'
$TimeZone = Get-Setting $TimeZone 'METR_TIMEZONE' 'Europe/Berlin'
$Language = (Get-Setting $Language 'METR_LANGUAGE' '').ToLowerInvariant()
if ($Language.Length -gt 2) { $Language = $Language.Substring(0, 2) }
if (@('de', 'en') -notcontains $Language) {
    if ((Get-Culture).TwoLetterISOLanguageName -eq 'de') { $Language = 'de' } else { $Language = 'en' }
}
$Updater = Get-Setting $Updater 'METR_UPDATER' 'on'
$Start = Get-Setting $Start 'METR_START' 'yes'
$Pull = Get-Setting $Pull 'METR_PULL' 'yes'
$Source = Get-Setting $Source 'METR_SOURCE' "https://raw.githubusercontent.com/$Owner/$Product/main/paket"
$ownerLower = $Owner.ToLowerInvariant()   # ghcr.io knows only lower case
$Image = Get-Setting $Image 'METR_IMAGE' "ghcr.io/$ownerLower/$Product"
$UpdaterImage = Get-Setting $UpdaterImage 'METR_UPDATER_IMAGE' "ghcr.io/$ownerLower/$Product-updater"

if ($Project -notmatch '^[a-z0-9_-]+$') { Stop-Install 'Project: only a-z, 0-9, _ and -' }
if ($Port -notmatch '^[0-9]+$' -or $IngestPort -notmatch '^[0-9]+$') { Stop-Install 'Port and IngestPort: digits only' }

Write-Step "Installing $Product"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Stop-Install 'Docker is missing. Please install Docker Desktop first: https://docs.docker.com/desktop/setup/install/windows-install/'
}
if (-not (Invoke-Docker @('info') -Quiet)) { Stop-Install 'Docker does not answer. Please start Docker Desktop and wait until it runs.' }
$old = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
$composeVersion = (& docker compose version --short 2>$null | Out-String).Trim()
$ErrorActionPreference = $old
if (-not $composeVersion) { Stop-Install "The Compose plugin is missing ('docker compose'). Please update Docker Desktop." }
$m = [regex]::Match($composeVersion, '(\d+)\.(\d+)')
if ($m.Success -and ([int]$m.Groups[1].Value -lt 2 -or ([int]$m.Groups[1].Value -eq 2 -and [int]$m.Groups[2].Value -lt 20))) {
    Stop-Install "Docker Compose $composeVersion is too old; 2.20 or newer is required. Please update Docker Desktop."
}

New-Item -ItemType Directory -Force -Path $Dir | Out-Null
$Dir = (Resolve-Path -LiteralPath $Dir).Path
$envFile = Join-Path $Dir '.env'
if (Test-Path -LiteralPath $envFile) {
    Stop-Install "There is already an installation here (.env exists). Nothing changed. To update: use the web interface or run 'docker compose pull' and 'docker compose up -d' in $Dir"
}

Write-Step 'Downloading the Compose file'
Get-File $Source 'docker-compose.yml' $Dir
Get-File $Source '.env.example' $Dir

Write-Step 'Generating passwords and keys'
$address = Get-LocalAddress
if (Test-On $Updater) { $profiles = 'db,updater'; $updaterUrl = 'http://updater:8097' } else { $profiles = 'db'; $updaterUrl = '' }
$stamp = Get-Date -Format 'yyyy-MM-dd HH:mm'
$lines = @(
    "# Generated by install.ps1 on $stamp. Contains passwords: never share, but back up.",
    '# All settings: .env.example and README ("Settings in .env"). After a change: docker compose up -d',
    "COMPOSE_PROJECT_NAME=$Project",
    "COMPOSE_PROFILES=$profiles",
    "METR_IMAGE=$Image",
    "METR_UPDATER_IMAGE=$UpdaterImage",
    "METR_VERSION=$Version",
    "METR_PORT=$Port",
    "METR_INGEST_PORT=$IngestPort",
    "METR_BASE_URL=http://${address}:$Port",
    "METR_TIMEZONE=$TimeZone",
    "METR_LANGUAGE=$Language",
    'METR_LOGIN=on',
    'METR_MCP_NO_TOKEN=off',
    'METR_UPDATE_CHECK=on',
    "METR_UPDATE_REPO=$Owner/$Product",
    "METR_UPDATER_URL=$updaterUrl",
    'METR_BACKUP_DAILY=on',
    '# backups stay in the Docker volume "backups"; copy them out with: docker compose cp sicherung:/sicherung .\backups',
    'METR_BACKUP_VOLUME=backups',
    "METR_DB_PASSWORD=$(New-Secret)",
    "METR_READER_PASSWORD=$(New-Secret)",
    "METR_AGENT_PASSWORD=$(New-Secret)",
    "METR_UPDATER_TOKEN=$(New-Secret)$(New-Secret)",
    "METR_SECRET_KEY=$(New-FernetKey)"
)
# LF line ends and UTF-8 without BOM, like the file from install.sh
[System.IO.File]::WriteAllText($envFile, (($lines -join "`n") + "`n"), (New-Object System.Text.UTF8Encoding($false)))
Set-PrivateFile $envFile

Push-Location -LiteralPath $Dir
try {
    if (Test-On $Pull) {
        Write-Step 'Pulling the images (this takes a few minutes the first time)'
        if (-not (Invoke-Docker @('compose', 'pull'))) { Stop-After-Setup 'docker compose pull failed (see above).' }
    }
    if (-not (Test-On $Start)) {
        Write-Step "Not started (Start=no). Start with: docker compose up -d (in the folder $Dir)"
        exit 0
    }
    Write-Step 'Starting the services'
    if (-not (Invoke-Docker @('compose', 'up', '-d'))) { Stop-After-Setup 'docker compose up -d failed (see above).' }

    Write-Step 'Waiting for the web interface to answer (3 minutes at most)'
    $until = (Get-Date).AddMinutes(3)
    $ready = $false
    while ((Get-Date) -lt $until) {
        try {
            $r = Invoke-WebRequest -UseBasicParsing -TimeoutSec 3 -Uri "http://127.0.0.1:$Port/api/anmeldung"
            if ($r.StatusCode -eq 200) { $ready = $true; break }
        } catch { Start-Sleep -Seconds 3 }
    }
    if (-not $ready) {
        Stop-After-Setup "The web interface does not answer yet. Check the state with: docker compose ps and docker compose logs app (in the folder $Dir)"
    }
} finally { Pop-Location }

Write-Step 'Done.'
Write-Host "Open in the browser: http://${address}:$Port"
Write-Host 'Sign in with user admin and password admin. You must then choose your own password.'
Write-Host "Important: back up the folder (above all .env). Without the key in it, stored broker passwords can no longer be read. ($Dir)"
