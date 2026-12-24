# Confere o que foi instalado, numa maquina limpa: o codigo e o do repositorio, nada aponta para a maquina de quem montou
# mais do que o necessario, o antivirus nao acusa nada e o app aberto nao escuta nem procura a rede.
#   powershell -File instalador\vigiar.ps1 PASTA_DO_REPOSITORIO
param([string]$raiz)
$ErrorActionPreference = 'Stop'
$app = "$env:LOCALAPPDATA\Programs\Pluribus"
$pacote = "$app\python\Lib\site-packages\pluribus"
$falhas = @()

$origem = Join-Path $raiz 'src\pluribus'
$iguais = 0
foreach ($arquivo in Get-ChildItem $pacote -Recurse -File | Where-Object { $_.FullName -notmatch '__pycache__' }) {
    $nome = $arquivo.FullName.Substring($pacote.Length + 1)
    $par = Join-Path $origem $nome
    if (-not (Test-Path $par) -or (Get-FileHash $par).Hash -ne (Get-FileHash $arquivo.FullName).Hash) { $falhas += "diferente do repositorio: $nome" } else { $iguais++ }
}
Write-Host "Codigo igual ao do repositorio: $iguais arquivos"

$segredo = 'sk-ant-api\w|sk-proj-\w{8}|AIza[\w-]{30}|gh[pousr]_\w{30}|-----BEGIN [A-Z ]*PRIVATE KEY'
Get-ChildItem $pacote -Recurse -File -Include *.py, *.qml, *.json, *.html, *.txt | Select-String -Pattern $segredo | ForEach-Object { $falhas += "segredo: $($_.Path)" }
$extras = Get-ChildItem $app -Recurse -File -Include *.log, *.env, settings.json, uso.json, *.sqlite, *.pem, *.pfx | Where-Object { $_.Name -ne 'cacert.pem' }
$extras | ForEach-Object { $falhas += "arquivo inesperado: $($_.FullName)" }

$antivirus = "$env:ProgramFiles\Windows Defender\MpCmdRun.exe"
if (Test-Path $antivirus) {
    foreach ($alvo in $app, (Get-Item (Join-Path $raiz 'build\instalador\Pluribus-Instalador-*.exe')).FullName) {
        $saida = & $antivirus -Scan -ScanType 3 -File $alvo -DisableRemediation 2>&1 | Out-String
        Write-Host "Antivirus ($LASTEXITCODE) em $(Split-Path $alvo -Leaf): $($saida.Trim() -replace '\s+', ' ')"
        if ($saida -match 'found [1-9]\d* threat') { $falhas += "antivirus: $alvo" }
    }
}

Start-Process "$app\python\pythonw.exe" -ArgumentList '-s', '-m', 'pluribus.desktop' -WorkingDirectory $app
$vistas = @{}; $programas = @{}
foreach ($vez in 1..60) {
    Start-Sleep -Milliseconds 500
    $meus = Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$app\*" }
    foreach ($um in $meus) { $programas[$um.Name] = $true }
    foreach ($c in Get-NetTCPConnection -ErrorAction SilentlyContinue | Where-Object { $meus.ProcessId -contains $_.OwningProcess }) {
        $vistas["TCP $($c.State) $($c.LocalAddress):$($c.LocalPort) > $($c.RemoteAddress):$($c.RemotePort)"] = $true }
    foreach ($c in Get-NetUDPEndpoint -ErrorAction SilentlyContinue | Where-Object { $meus.ProcessId -contains $_.OwningProcess }) {
        $vistas["UDP $($c.LocalAddress):$($c.LocalPort)"] = $true }
}
Write-Host "Programas abertos: $($programas.Keys -join ', ')"
if ($programas.Count -eq 0) { $falhas += 'o app nao abriu' }
if ($vistas.Count) { $vistas.Keys | ForEach-Object { $falhas += "rede: $_" } } else { Write-Host 'Rede: nenhuma porta aberta e nenhuma conexao em 30 segundos' }
Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -like "$app\*" } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$registro = "$env:LOCALAPPDATA\Pluribus\logs\pluribus.log"
if (Test-Path $registro) { Write-Host "Registro do app:"; Get-Content $registro -Tail 20 }

if ($falhas) { $falhas | ForEach-Object { Write-Host "FALHA $_" }; exit 1 }
Write-Host 'Nada encontrado.'
