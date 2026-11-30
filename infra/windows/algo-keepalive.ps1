# Keepalive канонического WSL-дистрибутива algo-recover на Windows Server.
# Владелец — SERVER\zelenytunec (= «Зелёный тунец»), InteractiveToken.
# Поднимает дистрибутив, сервисы проекта и пересчитывает portproxy по текущему IP.
# Секретов не содержит; лог — C:\Users\zelenytunec\wsl\algo-keepalive.log.
$ErrorActionPreference = 'Stop'
$log = 'C:\Users\zelenytunec\wsl\algo-keepalive.log'
$distro = 'algo-recover'
function Write-Log { param($m) Add-Content -Path $log -Value ("{0} {1}" -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $m) }
try {
    $state = (& wsl.exe -l -v 2>$null | Out-String)
    if ($state -notmatch [regex]::Escape($distro) + '\s+Running') { & wsl.exe -d $distro -u root -- true 2>$null | Out-Null }
    $raw = & wsl.exe -d $distro -u root -- hostname -I 2>$null
    $ips = $raw -split '\s+' | Where-Object { $_ -match '^\d+\.\d+\.\d+\.\d+$' -and $_ -notlike '127.*' }
    $ip = $ips | Where-Object { $_ -like '192.168.*' } | Select-Object -First 1
    if (-not $ip) { $ip = $ips | Select-Object -First 1 }
    if (-not $ip) { throw "WSL IP not found for $distro" }
    & wsl.exe -d $distro -u root -- systemctl start ssh postgresql algotrading-web algotrading-scheduler 2>$null | Out-Null
    $show = (& netsh interface portproxy show v4tov4) -join "`n"
    $rules = @(
        @{a='0.0.0.0'; l=2222; c=22},
        @{a='192.168.0.230'; l=80; c=8080}
    )
    foreach ($r in $rules) {
        $pat = '(?m)^\s*' + [regex]::Escape($r.a) + '\s+' + $r.l + '\s+(\S+)\s+' + $r.c + '\s*$'
        $m = [regex]::Match($show, $pat)
        if ($m.Success -and $m.Groups[1].Value -eq $ip) { continue }
        & netsh interface portproxy delete v4tov4 listenport=$($r.l) listenaddress=$($r.a) 2>$null | Out-Null
        & netsh interface portproxy add v4tov4 listenport=$($r.l) listenaddress=$($r.a) connectport=$($r.c) connectaddress=$ip 2>$null | Out-Null
    }
    # Правило 80 перепроверяем по свежему выводу: netsh иногда не создаёт его
    # с первого вызова, и тогда панель остаётся недоступной после ребута.
    $show2 = (& netsh interface portproxy show v4tov4) -join "`n"
    $want = "^\s*192\.168\.0\.230\s+80\s+" + [regex]::Escape($ip) + "\s+8080\s*$"
    if (-not [regex]::IsMatch($show2, $want)) {
        & netsh interface portproxy delete v4tov4 listenport=80 listenaddress=192.168.0.230 2>$null | Out-Null
        & netsh interface portproxy add v4tov4 listenport=80 listenaddress=192.168.0.230 connectport=8080 connectaddress=$ip 2>$null | Out-Null
    }
    Write-Log "OK ip=$ip"
} catch {
    Write-Log ("ERR " + $_.Exception.Message)
}
