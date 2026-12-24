# Constrói o instalador do Pluribus. Precisa do Windows 10 ou 11, de internet e do Inno Setup 6 (https://jrsoftware.org).
#   powershell -ExecutionPolicy RemoteSigned -File instalador\construir.ps1
# O resultado fica em build\instalador\Pluribus-Instalador-VERSAO.exe, com o SHA-256 ao lado.

$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$raiz = Split-Path -Parent $PSScriptRoot
$saida = Join-Path $raiz 'build\instalador'
$app = Join-Path $saida 'app'
$python = Join-Path $app 'python'

# O Python que vai junto: python-build-standalone, conferido pelo SHA-256 publicado com ele.
$pyLink = 'https://github.com/astral-sh/python-build-standalone/releases/download/20261215/cpython-3.12.16%2B20261215-x86_64-pc-windows-msvc-install_only_stripped.tar.gz'
$pyHash = '51ce1061f62891598a63d3adefd55d4e6381ac82f2d2dbc7fe352511789831da'

function Conferir($oque) {
    if ($LASTEXITCODE -ne 0) { throw "Falhou: $oque (codigo $LASTEXITCODE)" }
}

$versao = (Select-String -Path (Join-Path $raiz 'pyproject.toml') -Pattern '^version = "([^"]+)"').Matches[0].Groups[1].Value
Write-Host "Pluribus $versao"

if (Test-Path $app) { Remove-Item $app -Recurse -Force }
New-Item -ItemType Directory -Force $app | Out-Null

$pacote = Join-Path $saida 'python.tar.gz'
if (-not (Test-Path $pacote) -or (Get-FileHash $pacote -Algorithm SHA256).Hash -ne $pyHash) {
    Write-Host 'Baixando o Python...'
    Invoke-WebRequest $pyLink -OutFile $pacote -UseBasicParsing
}
if ((Get-FileHash $pacote -Algorithm SHA256).Hash -ne $pyHash) { throw 'O Python baixado nao confere com o SHA-256 esperado.' }
& "$env:SystemRoot\System32\tar.exe" -xzf $pacote -C $app
Conferir 'abrir o Python'

Write-Host 'Instalando o Pluribus e as bibliotecas...'
$env:PYTHONNOUSERSITE = '1'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
& "$python\python.exe" -m pip install --quiet --only-binary=:all: --require-hashes -r (Join-Path $PSScriptRoot 'versoes.txt')
Conferir 'instalar as bibliotecas'
$ferramentas = Join-Path $saida 'ferramentas'
if (Test-Path $ferramentas) { Remove-Item $ferramentas -Recurse -Force }
& "$python\python.exe" -m pip install --quiet --only-binary=:all: --require-hashes --target $ferramentas -r (Join-Path $PSScriptRoot 'ferramentas.txt')
Conferir 'preparar as ferramentas'
$env:PYTHONPATH = $ferramentas
& "$python\python.exe" -m pip install --quiet --no-deps --no-build-isolation $raiz
Conferir 'instalar o Pluribus'
$env:PYTHONPATH = $null
& "$python\python.exe" -m pip check
Conferir 'conferir as bibliotecas'

Write-Host 'Juntando as licencas e tirando o que nao e usado...'
& "$python\python.exe" (Join-Path $PSScriptRoot 'avisos.py') $python (Join-Path $app 'AVISOS-DE-TERCEIROS.txt')
Conferir 'juntar as licencas'
& "$python\python.exe" (Join-Path $PSScriptRoot 'enxugar.py') $python
Conferir 'enxugar'
Copy-Item (Join-Path $raiz 'src\pluribus\desktop\assets\pluribus.ico') $app
Copy-Item (Join-Path $raiz 'LICENSE') (Join-Path $app 'LICENCA.txt')
Copy-Item (Join-Path $raiz 'CREDITOS.md') $app
Copy-Item (Join-Path $raiz 'licencas') $app -Recurse

$inno = @("${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe", "$env:ProgramFiles\Inno Setup 6\ISCC.exe",
          "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe") | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $inno) { throw 'Instale o Inno Setup 6 (winget install JRSoftware.InnoSetup) e rode de novo.' }
& $inno /Q "/DVersao=$versao" "/DOrigem=$app" (Join-Path $PSScriptRoot 'pluribus.iss')
Conferir 'montar o instalador'

$instalador = Join-Path $saida "Pluribus-Instalador-$versao.exe"
$hash = (Get-FileHash $instalador -Algorithm SHA256).Hash.ToLower()
"$hash  Pluribus-Instalador-$versao.exe" | Out-File "$instalador.sha256" -Encoding ascii
Write-Host ("Pronto: {0} ({1:N0} MB)" -f $instalador, ((Get-Item $instalador).Length / 1MB))
Write-Host "SHA-256: $hash"
