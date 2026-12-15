<# : Conectar Oficina. Este renglon es para cmd; lo de abajo es PowerShell.
@echo off
setlocal
set "DEPOSITO_CONECTOR=%~f0"
powershell.exe -NoProfile -ExecutionPolicy Bypass -Command "$t=[IO.File]::ReadAllText($env:DEPOSITO_CONECTOR,[Text.Encoding]::UTF8); & ([ScriptBlock]::Create($t)) %*"
exit /b %ERRORLEVEL%
: fin de la parte de cmd #>

# Conectar Oficina
#
# Deja en esta PC (Windows) el ícono «Oficina», que abre la pantalla de la
# oficina del programa del depósito. Este archivo no lleva ninguna clave:
#   1. Busca sola la PC del depósito en la red (o usa la dirección que se le pase).
#   2. Le pide permiso: en la pantalla del depósito aparece un aviso con un código.
#   3. Cuando alguien toca «Permitir» allá, recibe la clave del link, crea el ícono
#      en el escritorio y en el menú Inicio, y lo abre.
#
# Es un .cmd para que ande con doble clic: un .ps1 se abre en el Bloc de notas o lo
# frena la política de ejecución. Lo de arriba lo lee cmd y le pasa el resto a
# PowerShell; para PowerShell, eso de arriba es un comentario.
#
# Uso: doble clic. Desde una consola también acepta:
#   conectar-oficina.cmd -Direccion 192.168.0.50       (sin buscar en la red)
#   conectar-oficina.cmd -Escritorio C:\Temp -SinAbrir -SinPausa   (para probar)

param(
    [string]$Direccion = '',
    [int]$Puerto = 8765,
    [string]$Escritorio = '',
    [switch]$SinAbrir,
    [switch]$SinPausa
)

$ErrorActionPreference = 'Stop'
# La PC del depósito completa esta línea cuando el conector se descarga desde ella (/conectar):
$Conocida = ''
$Carpeta = Join-Path $env:LOCALAPPDATA 'deposito\oficina'

function Escribir([string]$texto, [string]$color = 'Gray') {
    Write-Host $texto -ForegroundColor $color
}

function Salir([int]$codigo) {
    if (-not $SinPausa) {
        Write-Host ''
        Read-Host '  Enter para cerrar' | Out-Null
    }
    exit $codigo
}

function Pedir([string]$metodo, [string]$url, $cuerpo = $null, [int]$espera = 8000) {
    # Sin proxy: la PC del depósito está en la red local, y un proxy de Windows no la ve.
    $req = [System.Net.HttpWebRequest]::Create($url)
    $req.Method = $metodo
    $req.Proxy = $null
    $req.Timeout = $espera
    $req.ReadWriteTimeout = $espera
    $req.Headers.Add('X-Deposito', '1')
    if ($null -ne $cuerpo) {
        $bytes = [Text.Encoding]::UTF8.GetBytes(($cuerpo | ConvertTo-Json -Compress))
        $req.ContentType = 'application/json; charset=utf-8'
        $req.ContentLength = $bytes.Length
        $flujo = $req.GetRequestStream()
        $flujo.Write($bytes, 0, $bytes.Length)
        $flujo.Close()
    }
    try {
        $resp = $req.GetResponse()
    } catch {
        # El programa del depósito contesta los errores con {"error": "..."}: se muestra eso.
        $e = $_.Exception
        while ($e -and -not ($e -is [System.Net.WebException])) { $e = $e.InnerException }
        if (-not $e -or -not $e.Response) { throw }
        $lector = New-Object IO.StreamReader($e.Response.GetResponseStream(), [Text.Encoding]::UTF8)
        $texto = $lector.ReadToEnd()
        $lector.Close()
        $mensaje = "HTTP $([int]$e.Response.StatusCode)"
        try { if (($texto | ConvertFrom-Json).error) { $mensaje = ($texto | ConvertFrom-Json).error } } catch { }
        throw $mensaje
    }
    $lector = New-Object IO.StreamReader($resp.GetResponseStream(), [Text.Encoding]::UTF8)
    $texto = $lector.ReadToEnd()
    $lector.Close()
    $resp.Close()
    if ($texto) { return ($texto | ConvertFrom-Json) }
    return $null
}

function Probar([string]$direccion) {
    # ¿Contesta el programa del depósito en esa dirección? («ip», «ip:puerto» o un link entero)
    $direccion = (($direccion -replace '^\s*https?://', '') -replace '[/?].*$', '').Trim()
    if (-not $direccion) { return $null }
    if ($direccion -notmatch ':\d+$') { $direccion = "${direccion}:$Puerto" }
    try {
        $r = Pedir 'GET' "http://$direccion/api/ping" $null 2500
        if ($r.app -eq 'deposito') { return @{ Direccion = $direccion; Ping = $r } }
    } catch { }
    return $null
}

function IPs-DeLaRed {
    # Todas las IP de la red de esta PC (x.y.z.1 a x.y.z.254 de cada placa de red conectada).
    $ips = New-Object System.Collections.Generic.List[string]
    $interfaces = [System.Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() |
        Where-Object { $_.OperationalStatus -eq 'Up' -and
                       $_.NetworkInterfaceType -ne [System.Net.NetworkInformation.NetworkInterfaceType]::Loopback }
    foreach ($interfaz in $interfaces) {
        foreach ($u in $interfaz.GetIPProperties().UnicastAddresses) {
            if ($u.Address.AddressFamily -ne [System.Net.Sockets.AddressFamily]::InterNetwork) { continue }
            $b = $u.Address.GetAddressBytes()
            if ($b[0] -eq 127 -or ($b[0] -eq 169 -and $b[1] -eq 254)) { continue }
            for ($i = 1; $i -le 254; $i++) { $ips.Add("$($b[0]).$($b[1]).$($b[2]).$i") }
        }
    }
    return @($ips | Select-Object -Unique)
}

function Buscar-EnLaRed([string[]]$ips) {
    # Prueba el puerto del programa en todas esas IP a la vez, y a las que contestan
    # les pregunta si son el programa del depósito.
    if (-not $ips -or -not $ips.Count) { return @() }
    $intentos = foreach ($ip in $ips) {
        $cliente = New-Object System.Net.Sockets.TcpClient
        [pscustomobject]@{ Ip = $ip; Cliente = $cliente; Tarea = $cliente.ConnectAsync($ip, $Puerto) }
    }
    $hasta = (Get-Date).AddMilliseconds(2500)
    while ((Get-Date) -lt $hasta -and @($intentos | Where-Object { -not $_.Tarea.IsCompleted }).Count) {
        Start-Sleep -Milliseconds 100
    }
    $abiertas = @($intentos | Where-Object { $_.Tarea.Status -eq 'RanToCompletion' } | ForEach-Object { $_.Ip })
    foreach ($x in $intentos) { try { $x.Cliente.Close() } catch { } }
    $halladas = @()
    foreach ($ip in $abiertas) {
        $r = Probar $ip
        if ($r) { $halladas += $r }
    }
    return $halladas
}

function Buscar-Edge {
    $candidatos = @()
    foreach ($base in @(${env:ProgramFiles(x86)}, $env:ProgramFiles)) {
        if ($base) { $candidatos += (Join-Path $base 'Microsoft\Edge\Application\msedge.exe') }
    }
    try {
        $candidatos += (Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe' -ErrorAction Stop).'(default)'
    } catch { }
    foreach ($c in $candidatos) {
        if ($c -and (Test-Path -LiteralPath $c)) { return $c }
    }
    throw 'No encontré Microsoft Edge en esta PC.'
}

try {
    $host.UI.RawUI.WindowTitle = 'Conectar Oficina'
    Escribir ''
    Escribir '  Conectar esta PC con el programa del depósito' 'White'
    Escribir ''

    # 1. La PC del depósito: la dirección que se pasó, la que venía en el archivo, la
    #    de la última vez, y si no, se busca en la red.
    $guardada = ''
    $archivoGuardado = Join-Path $Carpeta 'deposito.txt'
    if (Test-Path -LiteralPath $archivoGuardado) { $guardada = (Get-Content -LiteralPath $archivoGuardado -TotalCount 1) }
    $deposito = $null
    foreach ($d in @($Direccion, $Conocida, $guardada)) {
        if (-not $deposito -and $d) { $deposito = Probar $d }
    }
    if (-not $deposito) {
        Escribir '  Buscando la PC del depósito en la red...'
        $halladas = @(Buscar-EnLaRed (IPs-DeLaRed))
        if ($halladas.Count) { $deposito = $halladas[0] }
    }
    if (-not $deposito) {
        Escribir '  No encontré la PC del depósito en la red.' 'Yellow'
        Escribir '  Fijate que esté prendida, con el programa abierto, y en la misma red que esta PC.'
        Escribir '  Si sabés su IP (el programa del depósito la muestra en «Ajustes»), escribila acá.'
        $d = Read-Host '  IP de la PC del depósito (Enter para salir)'
        if ($d) { $deposito = Probar $d }
        if (-not $deposito) { throw 'No encontré el programa del depósito.' }
    }
    $base = "http://$($deposito.Direccion)"
    Escribir "  Encontré la PC del depósito: $($deposito.Ping.nombre) ($($deposito.Direccion))." 'Green'
    if (-not $deposito.Ping.conectar) {
        throw ('El programa de la PC del depósito no puede conectar otras PCs: o es de una versión ' +
               'vieja (hay que actualizarlo) o no está abierto a la red.')
    }

    # 2. El permiso: se toca «Permitir» en la pantalla del depósito.
    $pedido = Pedir 'POST' "$base/api/conectar" @{ pc = $env:COMPUTERNAME; usuario = $env:USERNAME }
    Escribir ''
    Escribir "  Código: $($pedido.codigo)" 'Cyan'
    Escribir '  En la pantalla de la PC del depósito apareció un aviso con este mismo código.'
    Escribir '  Tocá «Permitir» ahí. Tenés 5 minutos; esta ventana sigue sola.'
    $hasta = (Get-Date).AddSeconds([int]$pedido.vence_seg + 5)
    $clave = $null
    $fallas = 0
    while ((Get-Date) -lt $hasta) {
        Start-Sleep -Seconds 2
        try {
            $r = Pedir 'GET' "$base/api/conectar/$($pedido.id)"
            $fallas = 0
        } catch {
            $fallas++
            if ($fallas -ge 5) { throw }
            continue
        }
        if ($r.estado -eq 'aprobada') { $clave = $r.clave; break }
        if ($r.estado -eq 'rechazada') { throw 'En la PC del depósito tocaron «No»: esta PC no quedó conectada.' }
        if ($r.estado -ne 'esperando') { break }
    }
    if (-not $clave) {
        throw 'Nadie tocó «Permitir» en la PC del depósito a tiempo. Volvé a abrir este archivo y probá de nuevo.'
    }
    Escribir '  Permiso recibido.' 'Green'

    # 3. El ícono: Edge en modo aplicación, con el link que lleva la clave.
    $link = "$base/oficina?clave=$clave"
    $edge = Buscar-Edge
    New-Item -ItemType Directory -Force -Path $Carpeta | Out-Null
    $icono = Join-Path $Carpeta 'oficina.ico'
    try {
        $web = New-Object System.Net.WebClient
        $web.Proxy = $null
        $web.DownloadFile("$base/static/icono.ico", $icono)
    } catch {
        $icono = ''
    }
    Set-Content -LiteralPath $archivoGuardado -Value $deposito.Direccion -Encoding ASCII
    if ($Escritorio) {
        $destinos = @(Join-Path $Escritorio 'Oficina.lnk')
    } else {
        $destinos = @((Join-Path ([Environment]::GetFolderPath('Desktop')) 'Oficina.lnk'),
                      (Join-Path ([Environment]::GetFolderPath('Programs')) 'Oficina.lnk'))
    }
    $shell = New-Object -ComObject WScript.Shell
    foreach ($ruta in $destinos) {
        $lnk = $shell.CreateShortcut($ruta)
        $lnk.TargetPath = $edge
        $lnk.Arguments = "--app=`"$link`" --window-size=1280,900"
        $lnk.WorkingDirectory = Split-Path -Parent $edge
        if ($icono) { $lnk.IconLocation = "$icono,0" } else { $lnk.IconLocation = "$edge,0" }
        $lnk.Description = 'Mandar pedidos de Odoo al depósito'
        $lnk.Save()
    }
    if (-not $SinAbrir) {
        Start-Process -FilePath $edge -ArgumentList @("--app=$link", '--window-size=1280,900')
    }
    Escribir ''
    Escribir '  Listo: esta PC quedó conectada con el depósito.' 'Green'
    Escribir '  El ícono «Oficina» quedó en el escritorio y en el menú Inicio.'
    Escribir '  Para tenerlo siempre a mano: clic derecho en el ícono > «Anclar a la barra de tareas».'
    Salir 0
} catch {
    Escribir ''
    Escribir "  No se pudo: $($_.Exception.Message)" 'Red'
    Salir 1
}
