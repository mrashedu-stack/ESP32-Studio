# ESP32 Studio - automatic setup (called by start.bat).
# Puts a private, portable Python in the "runtime" folder (no admin rights, no system install)
# and installs numpy, scipy and pyserial into it. The ESP32Studio folder can then be copied to
# any PC (USB stick, other lab bench) and it works there without internet.

$ErrorActionPreference = 'Continue'   # native tools write to stderr; failures are checked explicitly
$ProgressPreference = 'SilentlyContinue'
try { [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12 } catch {}

$Root = Split-Path -Parent $PSScriptRoot
$Rt   = Join-Path $Root 'runtime'
$Py   = Join-Path $Rt 'python.exe'
$Req  = Join-Path $Root 'requirements.txt'

$PythonZips = @(
  'https://www.python.org/ftp/python/3.13.17/python-3.13.17-embed-amd64.zip',
  'https://www.python.org/ftp/python/3.12.10/python-3.12.10-embed-amd64.zip'
)
function Say($msg, $color = 'Gray') { Write-Host " $msg" -ForegroundColor $color }

function Download($url, $out) {
  $curl = Join-Path $env:SystemRoot 'System32\curl.exe'
  if (Test-Path $curl) {
    & $curl -L --fail --silent --show-error -o $out $url
    if ($LASTEXITCODE -eq 0 -and (Test-Path $out)) { return $true }
  }
  try { Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $out; return $true } catch { return $false }
}

function UrlExists($url) {
  try {
    $r = Invoke-WebRequest -UseBasicParsing -Uri $url -Method Head -TimeoutSec 20
    return ($r.StatusCode -eq 200)
  } catch { return $false }
}

function Test-Runtime {
  if (-not (Test-Path $Py)) { return $false }
  & $Py -c "import numpy, scipy, serial" 2>$null
  return ($LASTEXITCODE -eq 0)
}

function Install-Runtime {
  Write-Host ''
  Say 'Setting up ESP32 Studio (one time only, needs internet, a few minutes)...' 'Cyan'
  if (Test-Path $Rt) { Remove-Item -Recurse -Force $Rt -ErrorAction Stop }
  New-Item -ItemType Directory -Path $Rt -ErrorAction Stop | Out-Null
  $zip = Join-Path $env:TEMP 'esp32studio_python_embed.zip'

  $ok = $false
  foreach ($u in $PythonZips) {
    Say "Downloading portable Python: $(Split-Path -Leaf $u)"
    if (Download $u $zip) { $ok = $true; break }
  }
  if (-not $ok) { throw 'Could not download Python. Check the internet connection (or proxy) and try again.' }
  Expand-Archive -Path $zip -DestinationPath $Rt -Force -ErrorAction Stop
  Remove-Item $zip -Force

  # Enable site-packages in the embeddable Python
  $pth = Get-ChildItem -Path $Rt -Filter 'python*._pth' | Select-Object -First 1
  if (-not $pth) { throw 'The Python download looks incomplete.' }
  $lines = Get-Content $pth.FullName | ForEach-Object { if ($_ -match '^\s*#\s*import site') { 'import site' } else { $_ } }
  if (-not ($lines -contains 'Lib\site-packages')) { $lines += 'Lib\site-packages' }
  Set-Content -Path $pth.FullName -Value $lines -Encoding ASCII -ErrorAction Stop

  Say 'Installing pip...'
  $gp = Join-Path $Rt 'get-pip.py'
  if (-not (Download 'https://bootstrap.pypa.io/get-pip.py' $gp)) { throw 'Could not download get-pip.py.' }
  & $Py $gp --no-warn-script-location --disable-pip-version-check
  if ($LASTEXITCODE -ne 0) { throw 'pip installation failed.' }
  Remove-Item $gp -Force

  Say 'Installing numpy, scipy, pyserial...'
  & $Py -m pip install --no-warn-script-location --disable-pip-version-check -r $Req
  if ($LASTEXITCODE -ne 0) { throw 'Package installation failed.' }
  if (-not (Test-Runtime)) { throw 'Python packages did not install correctly.' }
  Say 'Python runtime ready.' 'Green'
}

try {
  # a .venv copied from another PC points to a Python folder that does not exist here - remove it
  $venv = Join-Path $Root '.venv'
  if (Test-Path $venv) { Remove-Item -Recurse -Force $venv -ErrorAction SilentlyContinue }
  if (-not (Test-Runtime)) { Install-Runtime }
  exit 0
} catch {
  Write-Host ''
  Say "SETUP FAILED: $($_.Exception.Message)" 'Red'
  Say 'Fix the problem above and run start.bat again.' 'Red'
  exit 1
}
