# Instala los componentes de OCR de docintake en Windows: Tesseract (UB Mannheim) con spa/eng/osd,
# Ghostscript (gswin64c) y OCRmyPDF. Es idempotente: lo ya instalado no se vuelve a instalar.
#
#   powershell -ExecutionPolicy Bypass -File scripts\instalar-ocr.ps1 [-Python <ruta a python.exe>]
#
# - Tesseract con winget, primero con --scope user; sin el solo si el paquete no tiene instalador de
#   usuario (entonces el instalador puede pedir elevacion).
# - Ghostscript no esta en winget: se descarga el instalador oficial de 64 bits de una version fija
#   (releases de ArtifexSoftware/ghostpdl-downloads), se verifica su SHA-256 y se abre su asistente
#   (desde la 10.01 Artifex no permite instalarlo en silencio): el usuario acepta la licencia AGPL y
#   termina el asistente. Se instala para todos los usuarios (pide elevacion si la consola no la tiene).
# - OCRmyPDF con el Python que tiene docintake (`py -3` o `python`, o el indicado con -Python):
#   fuera de un entorno virtual, `<python> -m pip install --user ocrmypdf` y su carpeta de scripts de
#   usuario al PATH de usuario; dentro de un venv, en el venv (pip; si no tiene pip, `uv pip install
#   --python` o ensurepip) y sin tocar el PATH persistente: hay que activar el venv para usar el OCR.
# - Idioma spa fijado a un commit de tesseract-ocr/tessdata y verificado con SHA-256; eng y osd se
#   copian del instalador, junto con la carpeta configs (OCRmyPDF ejecuta Tesseract con hocr y txt)
#   y pdf.ttf. Todo queda en %LOCALAPPDATA%\docintake\tessdata y TESSDATA_PREFIX (de
#   usuario) apunta ahi, definido solo al final, con todos los archivos presentes.
# - Solo variables de usuario (PATH y TESSDATA_PREFIX), nunca de maquina. El PATH de usuario se lee
#   y se escribe crudo en HKCU\Environment (REG_EXPAND_SZ): las entradas con %VARIABLES% se conservan
#   sin expandir. Al final se difunde WM_SETTINGCHANGE para que las terminales nuevas lo vean.
# Termina ejecutando `<python> -X utf8 -m docintake doctor` y sale con su codigo (0, 1 o 2).
# Codigo propio: 3 = no se pudo instalar o preparar algo (sin winget, sin Python con docintake,
# descarga corrupta...).
#
# Compatible con Windows PowerShell 5.1 y PowerShell 7. Archivo en ASCII puro a proposito: 5.1 lee
# mal el UTF-8 sin BOM.
#
# Con -SoloFunciones solo define las funciones (para las pruebas Pester) y no hace nada mas.

# Los nombres de las funciones (Agregar-RutaUsuario, Obtener-Spa...) estan fijados por la
# especificacion y las pruebas, en espanol como el resto del proyecto; no usan verbos aprobados.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSUseApprovedVerbs', '',
    Justification = 'Function names are mandated by the spec and tests (Spanish verbs).')]
# Es un instalador interactivo: los mensajes son para la consola, no datos del pipeline.
[Diagnostics.CodeAnalysis.SuppressMessageAttribute('PSAvoidUsingWriteHost', '',
    Justification = 'Interactive installer: messages are for the console, not pipeline data.')]
param(
    [switch]$SoloFunciones,
    [string]$Python
)

# --- Constantes -------------------------------------------------------------------------------

$IdTesseract = 'UB-Mannheim.TesseractOCR'

# Instalador oficial de Ghostscript (64 bits) fijado a una version, con su SHA-256.
$GsVersion = '10.08.0'
$GsUrl = 'https://github.com/ArtifexSoftware/ghostpdl-downloads/releases/download/gs10080/gs10080w64.exe'
$GsSha256 = '52a91b8bf09298788d7a57b9206127026c23eacd75405f0a131e26dc381dce50'
$GsPaginaManual = 'https://ghostscript.com/releases/gsdnld.html'

# spa.traineddata fijado a un commit de tesseract-ocr/tessdata (18256019 bytes).
$SpaCommit = 'ced78752cc61322fb554c280d13360b35b8684e4'
$SpaUrl = "https://raw.githubusercontent.com/tesseract-ocr/tessdata/$SpaCommit/spa.traineddata"
$SpaSha256 = '0b0fcbb4665189e01ab8019e591f014dd7260460de072543edd4b2cb4ede7c96'

# Codigos de winget (HRESULT como entero con signo, como los devuelve $LASTEXITCODE), segun
# doc/windows/package-manager/winget/returnCodes.md de winget-cli.
$WingetSinInstaladorAplicable = -1978335216  # 0x8A150010 NO_APPLICABLE_INSTALLER (p. ej. por ambito)
$WingetSinActualizacion = -1978335189        # 0x8A15002B UPDATE_NOT_APPLICABLE: instalado, sin version nueva
$WingetYaInstalado = -1978335135             # 0x8A150061 PACKAGE_ALREADY_INSTALLED
$WingetReinicioPendiente = -1978334967       # 0x8A150109 INSTALL_REBOOT_REQUIRED_TO_FINISH

# --- Envoltorios (simulables en las pruebas) ----------------------------------------------------

function Escribir-Aviso([string]$Mensaje) {
    Write-Host $Mensaje
}

function Leer-VariableUsuario([string]$Nombre) {
    # Valor expandido; solo para leer (refrescar la sesion, TESSDATA_PREFIX).
    [Environment]::GetEnvironmentVariable($Nombre, 'User')
}

function Escribir-VariableUsuario([string]$Nombre, [string]$Valor) {
    # REG_SZ; solo para valores literales nuevos (TESSDATA_PREFIX), nunca para el PATH.
    [Environment]::SetEnvironmentVariable($Nombre, $Valor, 'User')
}

function Leer-ValorRegistroCrudo([string]$Subclave, [string]$Nombre) {
    # Valor de HKCU\<Subclave> SIN expandir %VARIABLES% y su tipo; $null si no existe.
    $clave = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey($Subclave)
    if ($null -eq $clave) {
        return $null
    }
    try {
        if ($clave.GetValueNames() -notcontains $Nombre) {
            return $null
        }
        $opcion = [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
        [pscustomobject]@{
            Valor = [string]$clave.GetValue($Nombre, '', $opcion)
            Tipo = $clave.GetValueKind($Nombre)
        }
    }
    finally {
        $clave.Close()
    }
}

function Escribir-ValorRegistro {
    param([string]$Subclave, [string]$Nombre, [string]$Valor, [Microsoft.Win32.RegistryValueKind]$Tipo)
    $clave = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey($Subclave)
    try {
        $clave.SetValue($Nombre, $Valor, $Tipo)
    }
    finally {
        $clave.Close()
    }
}

function Anunciar-CambioEntorno {
    # Difunde WM_SETTINGCHANGE("Environment") para que Explorer y las terminales nuevas vean el PATH
    # escrito en el registro (SetEnvironmentVariable lo difunde solo; la escritura directa no).
    try {
        if (-not ('DocintakeEntorno.Mensajes' -as [type])) {
            Add-Type -Namespace 'DocintakeEntorno' -Name 'Mensajes' -MemberDefinition @'
[System.Runtime.InteropServices.DllImport("user32.dll", CharSet = System.Runtime.InteropServices.CharSet.Unicode)]
public static extern System.IntPtr SendMessageTimeout(System.IntPtr hWnd, uint Msg, System.UIntPtr wParam,
    string lParam, uint fuFlags, uint uTimeout, out System.UIntPtr lpdwResult);
'@
        }
        $resultado = [UIntPtr]::Zero
        # HWND_BROADCAST = 0xffff, WM_SETTINGCHANGE = 0x1a, SMTO_ABORTIFHUNG = 2, 5000 ms.
        [void][DocintakeEntorno.Mensajes]::SendMessageTimeout([IntPtr]0xffff, 0x1a, [UIntPtr]::Zero,
            'Environment', 2, 5000, [ref]$resultado)
    }
    catch {
        Escribir-Aviso 'Could not broadcast the environment change; sign out and back in if new terminals miss it.'
    }
}

function Invocar-Nativo {
    # Ejecuta un programa externo mostrando su salida y devuelve su codigo y sus lineas. En 5.1, con
    # ErrorActionPreference=Stop, redirigir el stderr de un programa nativo lanza: aqui se relaja.
    param([string]$Programa, [string[]]$Argumentos, [switch]$Silencioso)
    $ErrorActionPreference = 'Continue'
    $lineas = @()
    if ($Silencioso) {
        $lineas = @(& $Programa @Argumentos 2>&1 | ForEach-Object { "$_" })
    }
    else {
        & $Programa @Argumentos 2>&1 | ForEach-Object { "$_" } | Tee-Object -Variable lineas | Out-Host
    }
    [pscustomobject]@{ Codigo = $LASTEXITCODE; Salida = @($lineas) }
}

# --- PATH y variables de usuario ----------------------------------------------------------------

function Normalizar-Ruta([string]$Ruta) {
    [Environment]::ExpandEnvironmentVariables($Ruta.Trim()).TrimEnd('\')
}

function Formas-Ruta([string]$Ruta) {
    # Forma cruda y expandida, sin barra final: '%USERPROFILE%\bin' y su expansion son la misma.
    @($Ruta.Trim().TrimEnd('\'), (Normalizar-Ruta $Ruta))
}

function Agregar-RutaUsuario {
    # Agrega $Ruta al final del PATH de usuario si no esta ya (sin distinguir mayusculas, la barra
    # final ni la forma %VARIABLE% o expandida). Lee y escribe el valor crudo de HKCU\Environment:
    # no expande las entradas existentes y conserva REG_EXPAND_SZ (o lo crea asi si no existia).
    # Devuelve $true si lo cambio.
    param([Parameter(Mandatory = $true)][string]$Ruta)
    $actual = Leer-ValorRegistroCrudo 'Environment' 'Path'
    $entradas = @()
    $tipo = [Microsoft.Win32.RegistryValueKind]::ExpandString
    if ($null -ne $actual) {
        $entradas = @($actual.Valor -split ';' | Where-Object { $_.Trim() })
        if ($actual.Tipo -eq [Microsoft.Win32.RegistryValueKind]::String) {
            $tipo = $actual.Tipo
        }
    }
    $buscadas = Formas-Ruta $Ruta
    foreach ($entrada in $entradas) {
        foreach ($forma in (Formas-Ruta $entrada)) {
            if ($buscadas -contains $forma) {
                return $false
            }
        }
    }
    $nuevo = ($entradas + $Ruta.Trim().TrimEnd('\')) -join ';'
    Escribir-ValorRegistro -Subclave 'Environment' -Nombre 'Path' -Valor $nuevo -Tipo $tipo
    Escribir-Aviso "Added to user PATH: $Ruta"
    return $true
}

function Actualizar-EntornoSesion {
    # Refleja en la sesion actual el PATH de usuario y TESSDATA_PREFIX: agrega al $env:PATH las
    # entradas de usuario que le falten, sin quitar las propias de la sesion (p. ej. un venv activo).
    $sesion = @($env:PATH -split ';' | Where-Object { $_.Trim() })
    $normalizadas = @($sesion | ForEach-Object { Normalizar-Ruta $_ })
    $usuario = Leer-VariableUsuario 'Path'
    if ($usuario) {
        foreach ($entrada in @($usuario -split ';' | Where-Object { $_.Trim() })) {
            if ($normalizadas -notcontains (Normalizar-Ruta $entrada)) {
                $sesion += $entrada
                $normalizadas += Normalizar-Ruta $entrada
            }
        }
    }
    $env:PATH = $sesion -join ';'
    $prefijo = Leer-VariableUsuario 'TESSDATA_PREFIX'
    if ($prefijo) {
        $env:TESSDATA_PREFIX = $prefijo
    }
}

# --- Idiomas ------------------------------------------------------------------------------------

function Calcular-Sha256([string]$Archivo) {
    (Get-FileHash -LiteralPath $Archivo -Algorithm SHA256 -ErrorAction Stop).Hash
}

function Descargar-Verificado {
    # Descarga $Url a "$Destino.part", verifica el SHA-256 y renombra a $Destino; si no coincide,
    # borra la descarga y lanza.
    param(
        [Parameter(Mandatory = $true)][string]$Url,
        [Parameter(Mandatory = $true)][string]$Destino,
        [Parameter(Mandatory = $true)][string]$Sha256,
        [Parameter(Mandatory = $true)][string]$Nombre
    )
    $parte = "$Destino.part"
    if (Test-Path -LiteralPath $parte) {
        Remove-Item -LiteralPath $parte -Force -ErrorAction Stop
    }
    # 5.1 no negocia TLS 1.2 por defecto; sin barra de progreso Invoke-WebRequest es mucho mas rapido.
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor
        [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    try {
        Invoke-WebRequest -Uri $Url -OutFile $parte -UseBasicParsing -ErrorAction Stop
        $obtenido = Calcular-Sha256 $parte
        if ($obtenido -ne $Sha256) {
            throw "SHA-256 mismatch for ${Nombre}: expected $Sha256, got $obtenido. The download was deleted."
        }
        Move-Item -LiteralPath $parte -Destination $Destino -Force -ErrorAction Stop
    }
    catch {
        Remove-Item -LiteralPath $parte -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Obtener-Spa {
    # Deja en $Destino el spa.traineddata fijado. Si ya existe con el hash correcto no descarga.
    param(
        [Parameter(Mandatory = $true)][string]$Destino,
        [string]$Sha256 = $SpaSha256,
        [string]$Url = $SpaUrl
    )
    if (Test-Path -LiteralPath $Destino -PathType Leaf) {
        if ((Calcular-Sha256 $Destino) -eq $Sha256) {
            Escribir-Aviso "spa.traineddata already present and verified: $Destino"
            return
        }
        Escribir-Aviso "spa.traineddata at $Destino does not match the pinned version; downloading it again."
        Remove-Item -LiteralPath $Destino -Force -ErrorAction Stop
    }

    Escribir-Aviso "Downloading spa.traineddata (tessdata $($SpaCommit.Substring(0, 7)))..."
    Descargar-Verificado -Url $Url -Destino $Destino -Sha256 $Sha256 -Nombre 'spa.traineddata'
    Escribir-Aviso "spa.traineddata verified: $Destino"
}

function Copiar-Atomico([string]$Origen, [string]$Destino) {
    # Copia a "$Destino.part" y renombra: una copia interrumpida no deja un archivo truncado que
    # luego se daria por bueno.
    $parte = "$Destino.part"
    try {
        Copy-Item -LiteralPath $Origen -Destination $parte -Force -ErrorAction Stop
        Move-Item -LiteralPath $parte -Destination $Destino -Force -ErrorAction Stop
    }
    catch {
        Remove-Item -LiteralPath $parte -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Copiar-CarpetaAtomica([string]$Origen, [string]$Destino) {
    # Copia la carpeta a "$Destino.part" y la renombra: una copia interrumpida no deja una carpeta a
    # medias que luego se daria por buena.
    $parte = "$Destino.part"
    if (Test-Path -LiteralPath $parte) {
        Remove-Item -LiteralPath $parte -Recurse -Force -ErrorAction Stop
    }
    try {
        Copy-Item -LiteralPath $Origen -Destination $parte -Recurse -Force -ErrorAction Stop
        Move-Item -LiteralPath $parte -Destination $Destino -ErrorAction Stop
    }
    catch {
        Remove-Item -LiteralPath $parte -Recurse -Force -ErrorAction SilentlyContinue
        throw
    }
}

function Carpeta-TessdataUsuario {
    Join-Path $env:LOCALAPPDATA 'docintake\tessdata'
}

# Ademas de los idiomas, OCRmyPDF necesita de la tessdata en uso los configs con que ejecuta
# Tesseract (`hocr txt`) y la fuente pdf.ttf. Tesseract los busca en $TESSDATA_PREFIX\configs (o
# tessconfigs): sin ellos no produce nada y todo OCR falla. Son los mismos que exige doctor.
$ConfigsRequeridos = @('hocr', 'txt')
# `pdf` solo lo usa el renderizador sandwich, que docintake no pide: se copia si esta, no se exige.
$ConfigsOpcionales = @('pdf')

function Copiar-SiFalta([string]$Fuente, [string]$Copia, [switch]$Carpeta) {
    # Copia $Fuente a $Copia (atomico) si $Copia no existe y $Fuente si; devuelve $true si copio.
    $tipo = if ($Carpeta) { 'Container' } else { 'Leaf' }
    if ((Test-Path -LiteralPath $Copia -PathType $tipo) -or -not (Test-Path -LiteralPath $Fuente -PathType $tipo)) {
        return $false
    }
    if ($Carpeta) {
        Copiar-CarpetaAtomica $Fuente $Copia
    }
    else {
        Copiar-Atomico $Fuente $Copia
    }
    return $true
}

function Preparar-Tessdata {
    # Copia eng y osd, la carpeta configs (y tessconfigs si esta) y pdf.ttf desde la tessdata del
    # instalador si faltan en $Destino, obtiene spa y, solo con todo presente, define TESSDATA_PREFIX
    # de usuario apuntando a $Destino.
    param(
        [Parameter(Mandatory = $true)][string]$Origen,
        [string]$Destino = (Carpeta-TessdataUsuario)
    )
    if (-not (Test-Path -LiteralPath $Destino -PathType Container)) {
        New-Item -ItemType Directory -Path $Destino -Force -ErrorAction Stop | Out-Null
    }
    foreach ($idioma in 'eng', 'osd') {
        $archivo = "$idioma.traineddata"
        $copia = Join-Path $Destino $archivo
        if (Test-Path -LiteralPath $copia -PathType Leaf) {
            continue
        }
        $fuente = Join-Path $Origen $archivo
        if (-not (Test-Path -LiteralPath $fuente -PathType Leaf)) {
            throw "$archivo not found in the Tesseract installation ($Origen); reinstall $IdTesseract."
        }
        Copiar-Atomico $fuente $copia
        Escribir-Aviso "Copied $archivo to $Destino"
    }

    foreach ($carpeta in 'configs', 'tessconfigs') {
        if (Copiar-SiFalta (Join-Path $Origen $carpeta) (Join-Path $Destino $carpeta) -Carpeta) {
            Escribir-Aviso "Copied the $carpeta folder to $Destino"
        }
    }
    # Una carpeta configs que ya estaba pero incompleta: se completan solo los archivos que usa OCRmyPDF.
    $configsDestino = Join-Path $Destino 'configs'
    if (Test-Path -LiteralPath $configsDestino -PathType Container) {
        foreach ($nombre in @($ConfigsRequeridos) + @($ConfigsOpcionales)) {
            if (Copiar-SiFalta (Join-Path $Origen "configs\$nombre") (Join-Path $configsDestino $nombre)) {
                Escribir-Aviso "Copied configs\$nombre to $Destino"
            }
        }
    }
    if (Copiar-SiFalta (Join-Path $Origen 'pdf.ttf') (Join-Path $Destino 'pdf.ttf')) {
        Escribir-Aviso "Copied pdf.ttf to $Destino"
    }

    Obtener-Spa -Destino (Join-Path $Destino 'spa.traineddata')

    $requeridos = @('spa.traineddata', 'eng.traineddata', 'osd.traineddata', 'pdf.ttf') +
        @($ConfigsRequeridos | ForEach-Object { "configs\$_" })
    foreach ($archivo in $requeridos) {
        if (-not (Test-Path -LiteralPath (Join-Path $Destino $archivo) -PathType Leaf)) {
            throw "$archivo is missing in $Destino and could not be copied from the Tesseract installation ($Origen); reinstall $IdTesseract. TESSDATA_PREFIX was not changed."
        }
    }
    $anterior = Leer-VariableUsuario 'TESSDATA_PREFIX'
    if ($anterior -ne $Destino) {
        if ($anterior) {
            Escribir-Aviso "Replacing user TESSDATA_PREFIX (was: $anterior)."
            Escribir-Aviso "Languages in $anterior will no longer be visible to Tesseract unless you copy their .traineddata files to $Destino."
        }
        Escribir-VariableUsuario 'TESSDATA_PREFIX' $Destino
        Escribir-Aviso "Set user TESSDATA_PREFIX=$Destino"
    }
}

# --- winget -------------------------------------------------------------------------------------

function Es-RechazoDeAmbito {
    # Verdadero si winget fallo porque el paquete no tiene instalador para el ambito pedido.
    param([int]$Codigo, [string[]]$Salida)
    if ($Codigo -eq $WingetSinInstaladorAplicable) {
        return $true
    }
    return [bool](@($Salida) -match 'No applicable installer')
}

function Resultado-Winget([int]$Codigo) {
    # 'ok' (instalado o ya estaba), 'reinicio' (instalado, falta reiniciar) o 'fallo'.
    if ($Codigo -eq 0 -or $Codigo -eq $WingetYaInstalado -or $Codigo -eq $WingetSinActualizacion) {
        return 'ok'
    }
    if ($Codigo -eq $WingetReinicioPendiente) {
        return 'reinicio'
    }
    return 'fallo'
}

function Instalar-PaqueteWinget([string]$Id) {
    $lista = Invocar-Nativo 'winget' @('list', '--id', $Id, '-e', '--accept-source-agreements') -Silencioso
    if ($lista.Codigo -eq 0) {
        Escribir-Aviso "Already installed: $Id"
        return
    }
    $base = @('install', '--id', $Id, '-e', '--source', 'winget',
        '--accept-package-agreements', '--accept-source-agreements', '--silent')
    Escribir-Aviso "Installing $Id (user scope)..."
    $r = Invocar-Nativo 'winget' ($base + @('--scope', 'user'))
    $resultado = Resultado-Winget $r.Codigo
    if ($resultado -eq 'fallo' -and (Es-RechazoDeAmbito -Codigo $r.Codigo -Salida $r.Salida)) {
        Escribir-Aviso "$Id has no per-user installer; installing it for all users (it may ask for elevation)..."
        $r = Invocar-Nativo 'winget' $base
        $resultado = Resultado-Winget $r.Codigo
    }
    if ($resultado -eq 'reinicio') {
        Escribir-Aviso "$Id was installed, but a restart may be required to finish; if a later step fails, restart Windows and run this script again."
        return
    }
    if ($resultado -eq 'fallo') {
        throw "winget could not install $Id (exit code $($r.Codigo)). Install it manually: winget install $Id"
    }
}

# --- Ubicaciones --------------------------------------------------------------------------------

function Buscar-Tesseract {
    # Carpeta que contiene tesseract.exe: la del PATH o las de instalacion habituales de UB Mannheim.
    $comando = Get-Command 'tesseract.exe' -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    $candidatas = @()
    if ($comando) {
        $candidatas += Split-Path -Parent $comando.Source
    }
    foreach ($base in @($env:ProgramFiles, (Join-Path $env:LOCALAPPDATA 'Programs'), ${env:ProgramFiles(x86)})) {
        if ($base) {
            $candidatas += Join-Path $base 'Tesseract-OCR'
        }
    }
    foreach ($carpeta in $candidatas) {
        if (Test-Path -LiteralPath (Join-Path $carpeta 'tesseract.exe') -PathType Leaf) {
            return $carpeta
        }
    }
    throw "tesseract.exe not found after installing $IdTesseract."
}

function Clave-Version([string]$Nombre) {
    # gs10.05.1 -> 000010.000005.000001, para ordenar por version y no alfabeticamente.
    (@([regex]::Matches($Nombre, '\d+') | ForEach-Object { '{0:D6}' -f [int]$_.Value })) -join '.'
}

function Buscar-Ghostscript {
    # La carpeta bin del gswin64c.exe que vera ocrmypdf: el del PATH o el mas nuevo bajo
    # %ProgramFiles%\gs (donde lo deja el instalador oficial). $null si no hay ninguno.
    $comando = Get-Command 'gswin64c.exe' -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($comando) {
        return Split-Path -Parent $comando.Source
    }
    $raiz = Join-Path $env:ProgramFiles 'gs'
    $versiones = @(Get-ChildItem -LiteralPath $raiz -Directory -Filter 'gs*' -ErrorAction SilentlyContinue |
            Where-Object { Test-Path -LiteralPath (Join-Path $_.FullName 'bin\gswin64c.exe') -PathType Leaf } |
            Sort-Object -Property @{ Expression = { Clave-Version $_.Name } } -Descending)
    if ($versiones.Count -eq 0) {
        return $null
    }
    Join-Path $versiones[0].FullName 'bin'
}

function Es-Administrador {
    $identidad = [Security.Principal.WindowsIdentity]::GetCurrent()
    ([Security.Principal.WindowsPrincipal]$identidad).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
}

function Ejecutar-Instalador([string]$Archivo, [string[]]$Argumentos = @(), [int]$Minutos = 60) {
    # Ejecuta un instalador y devuelve su codigo de salida; sin elevacion la pide (UAC). Si el usuario
    # la rechaza, Start-Process lanza. Se espera solo al proceso del instalador, no con -Wait: en
    # Windows PowerShell, -Wait espera tambien a todo proceso hijo que quede vivo y se colgaba (CI).
    $opciones = @{ FilePath = $Archivo; PassThru = $true }
    if ($Argumentos.Count -gt 0) {
        $opciones['ArgumentList'] = $Argumentos
    }
    if (-not (Es-Administrador)) {
        $opciones['Verb'] = 'RunAs'
    }
    $proceso = Start-Process @opciones -ErrorAction Stop
    $null = $proceso.Handle  # sin abrir el handle antes de que termine, 5.1 puede dar ExitCode vacio
    if (-not $proceso.WaitForExit($Minutos * 60 * 1000)) {
        $hijos = @(Get-CimInstance Win32_Process -Filter "ParentProcessId = $($proceso.Id)" -ErrorAction SilentlyContinue |
                ForEach-Object { $_.Name })
        throw "$([IO.Path]::GetFileName($Archivo)) did not finish in $Minutos minutes (child processes: $($hijos -join ', '))."
    }
    $proceso.ExitCode
}

function Instalar-Ghostscript {
    # Ghostscript no esta en winget: instalador oficial fijado y verificado. Desde la 10.01 ignora /S
    # (Artifex lo quito a proposito), asi que se abre su asistente y el usuario lo completa.
    # Devuelve la carpeta bin de gswin64c.
    $bin = Buscar-Ghostscript
    if ($bin) {
        Escribir-Aviso "Already installed: Ghostscript ($bin)"
        return $bin
    }
    $carpeta = Join-Path ([IO.Path]::GetTempPath()) ('docintake-gs-' + [guid]::NewGuid().ToString('N'))
    New-Item -ItemType Directory -Path $carpeta -Force -ErrorAction Stop | Out-Null
    try {
        $instalador = Join-Path $carpeta ($GsUrl.Split('/')[-1])
        Escribir-Aviso "Downloading the Ghostscript $GsVersion installer..."
        Descargar-Verificado -Url $GsUrl -Destino $instalador -Sha256 $GsSha256 -Nombre "the Ghostscript $GsVersion installer"
        Escribir-Aviso "Opening the Ghostscript $GsVersion installer (it may ask for elevation). Accept the license and click through to Finish; this script waits for it."
        $codigo = Ejecutar-Instalador $instalador
        if ($codigo -ne 0) {
            throw "the Ghostscript installer did not finish (exit code $codigo; cancelled?). Run this script again, or install it manually from $GsPaginaManual (64-bit)."
        }
    }
    finally {
        Remove-Item -LiteralPath $carpeta -Recurse -Force -ErrorAction SilentlyContinue
    }
    $bin = Buscar-Ghostscript
    if (-not $bin) {
        throw "gswin64c.exe not found after installing Ghostscript $GsVersion. Install it manually from $GsPaginaManual (64-bit)."
    }
    return $bin
}

# --- Python -------------------------------------------------------------------------------------

function Invocar-Python($Py, [string[]]$Argumentos, [switch]$Silencioso) {
    Invocar-Nativo $Py.Programa (@($Py.Prefijo) + $Argumentos) -Silencioso:$Silencioso
}

function Resolver-Python([string]$Indicado) {
    # El Python que tiene docintake: el indicado con -Python o, si no, `py -3` o `python`.
    $candidatos = @()
    if ($Indicado) {
        $candidatos += [pscustomobject]@{ Programa = $Indicado; Prefijo = @() }
    }
    else {
        if (Get-Command 'py' -CommandType Application -ErrorAction SilentlyContinue) {
            $candidatos += [pscustomobject]@{ Programa = 'py'; Prefijo = @('-3') }
        }
        # Ruta absoluta: el python que se probo es el mismo que ejecuta doctor al final.
        $python = Get-Command 'python' -CommandType Application -ErrorAction SilentlyContinue |
            Select-Object -First 1
        if ($python) {
            $candidatos += [pscustomobject]@{ Programa = $python.Source; Prefijo = @() }
        }
    }
    foreach ($py in $candidatos) {
        $prueba = Invocar-Python $py @('-c', 'import docintake') -Silencioso
        if ($prueba.Codigo -eq 0) {
            return $py
        }
    }
    if ($Indicado) {
        throw "$Indicado cannot import docintake; install it there first (pip install docintake)."
    }
    throw 'No Python with docintake found (tried py -3 and python). Install docintake, or pass -Python <path to python.exe>.'
}

function Buscar-Uv {
    # Ruta de uv si esta en el PATH, o $null.
    $uv = Get-Command 'uv' -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($uv) {
        return $uv.Source
    }
    return $null
}

function Sondear-Python($Py) {
    # Si el Python es de un entorno virtual, su prefijo, su ejecutable y su carpeta de scripts.
    $codigo = "import sys,sysconfig;print(sys.prefix!=sys.base_prefix);print(sys.prefix);print(sys.executable);print(sysconfig.get_path('scripts'))"
    $r = Invocar-Python $Py @('-c', $codigo) -Silencioso
    $lineas = @($r.Salida | ForEach-Object { $_.Trim() } | Where-Object { $_ })
    if ($r.Codigo -ne 0 -or $lineas.Count -lt 4) {
        throw 'Could not inspect the Python environment (sys.prefix / sysconfig).'
    }
    [pscustomobject]@{
        EnVenv = ($lineas[0] -eq 'True')
        Prefijo = $lineas[1]
        Ejecutable = $lineas[2]
        Scripts = $lineas[3]
    }
}

function Elegir-MetodoOcrmypdf([bool]$EnVenv, [bool]$TienePip, [bool]$TieneUv) {
    # Como instalar ocrmypdf: 'user' (pip --user, fuera de un venv; pip rechaza --user dentro),
    # 'venv-pip', 'venv-uv' (venv sin pip, como los de uv) o 'venv-ensurepip' (sin pip ni uv).
    if (-not $EnVenv) {
        return 'user'
    }
    if ($TienePip) {
        return 'venv-pip'
    }
    if ($TieneUv) {
        return 'venv-uv'
    }
    return 'venv-ensurepip'
}

function Comprobar-Codigo($Resultado, [string]$Que) {
    if ($Resultado.Codigo -ne 0) {
        throw "$Que failed (exit code $($Resultado.Codigo))."
    }
}

function Instalar-Ocrmypdf($Py) {
    # Instala ocrmypdf si falta. Devuelve { Persistente; Sesion }: la carpeta con ocrmypdf.exe que
    # se agrega al PATH de usuario (solo fuera de un venv: la de scripts de usuario) y la que basta
    # agregar al PATH de esta sesion para que doctor lo encuentre (la Scripts del venv).
    $entorno = Sondear-Python $Py
    $instalado = (Invocar-Python $Py @('-c', 'import ocrmypdf') -Silencioso).Codigo -eq 0

    if ($entorno.EnVenv) {
        if ($instalado) {
            Escribir-Aviso "Already installed: ocrmypdf (virtual environment $($entorno.Prefijo))"
        }
        else {
            $tienePip = (Invocar-Python $Py @('-m', 'pip', '--version') -Silencioso).Codigo -eq 0
            $uv = $null
            if (-not $tienePip) {
                $uv = Buscar-Uv
            }
            $metodo = Elegir-MetodoOcrmypdf -EnVenv $true -TienePip $tienePip -TieneUv ([bool]$uv)
            Escribir-Aviso "Installing ocrmypdf into the virtual environment $($entorno.Prefijo) ($metodo)..."
            switch ($metodo) {
                'venv-pip' {
                    Comprobar-Codigo (Invocar-Python $Py @('-m', 'pip', 'install', 'ocrmypdf')) 'pip install ocrmypdf'
                }
                'venv-uv' {
                    $argumentos = @('pip', 'install', '--python', $entorno.Ejecutable, 'ocrmypdf')
                    Comprobar-Codigo (Invocar-Nativo $uv $argumentos) 'uv pip install ocrmypdf'
                }
                default {
                    Comprobar-Codigo (Invocar-Python $Py @('-m', 'ensurepip', '--upgrade')) 'python -m ensurepip'
                    Comprobar-Codigo (Invocar-Python $Py @('-m', 'pip', 'install', 'ocrmypdf')) 'pip install ocrmypdf'
                }
            }
            Comprobar-Codigo (Invocar-Python $Py @('-c', 'import ocrmypdf') -Silencioso) 'import ocrmypdf after installing it'
        }
        # La Scripts de un venv no va al PATH persistente: es de ese entorno.
        Escribir-Aviso "ocrmypdf installed into the virtual environment $($entorno.Prefijo); activate it before using OCR."
        return [pscustomobject]@{ Persistente = $null; Sesion = $entorno.Scripts }
    }

    if ($instalado) {
        Escribir-Aviso 'Already installed: ocrmypdf'
    }
    else {
        Escribir-Aviso 'Installing ocrmypdf (pip --user)...'
        Comprobar-Codigo (Invocar-Python $Py @('-m', 'pip', 'install', '--user', 'ocrmypdf')) 'pip install --user ocrmypdf'
    }
    # Carpeta de scripts de usuario (donde pip --user deja ocrmypdf.exe) y, por si ocrmypdf ya
    # estaba instalado fuera del ambito de usuario, la del propio Python.
    $codigo = "import sysconfig,os;print(sysconfig.get_path('scripts',os.name+'_user'));print(sysconfig.get_path('scripts'))"
    $r = Invocar-Python $Py @('-c', $codigo) -Silencioso
    foreach ($carpeta in @($r.Salida | Where-Object { $_.Trim() })) {
        if (Existe-Archivo (Join-Path $carpeta.Trim() 'ocrmypdf.exe')) {
            return [pscustomobject]@{ Persistente = $carpeta.Trim(); Sesion = $carpeta.Trim() }
        }
    }
    throw 'ocrmypdf.exe not found in the Python scripts folders after installing it.'
}

function Existe-Archivo([string]$Ruta) {
    Test-Path -LiteralPath $Ruta -PathType Leaf
}

function Agregar-RutaSesion([string]$Ruta) {
    # Antepone $Ruta al PATH de esta sesion si no esta (no persiste).
    $buscada = Normalizar-Ruta $Ruta
    foreach ($entrada in @($env:PATH -split ';' | Where-Object { $_.Trim() })) {
        if ((Normalizar-Ruta $entrada) -eq $buscada) {
            return
        }
    }
    $env:PATH = "$Ruta;$env:PATH"
}

# --- Programa principal -------------------------------------------------------------------------

function Instalar-Ocr([string]$Indicado) {
    # Instala y prepara todo; devuelve el Python elegido, o $null si algo fallo (ya informado).
    $ErrorActionPreference = 'Stop'
    try {
        if (-not (Get-Command 'winget' -CommandType Application -ErrorAction SilentlyContinue)) {
            throw "winget not found. Install 'App Installer' from the Microsoft Store, or install manually: winget install $IdTesseract; Ghostscript (64-bit) from $GsPaginaManual; pip install --user ocrmypdf"
        }
        $py = Resolver-Python $Indicado
        Escribir-Aviso "Using Python: $($py.Programa) $($py.Prefijo -join ' ')"

        Instalar-PaqueteWinget $IdTesseract
        $ghostscript = Instalar-Ghostscript
        $ocrmypdf = Instalar-Ocrmypdf $py

        $tesseract = Buscar-Tesseract
        foreach ($ruta in @($ocrmypdf.Persistente, $tesseract, $ghostscript)) {
            if ($ruta) {
                Agregar-RutaUsuario -Ruta $ruta | Out-Null
            }
        }

        Preparar-Tessdata -Origen (Join-Path $tesseract 'tessdata')
        Anunciar-CambioEntorno
        Actualizar-EntornoSesion
        # En un venv, doctor solo encuentra ocrmypdf con el venv "activo": se simula en esta sesion.
        Agregar-RutaSesion $ocrmypdf.Sesion
    }
    catch {
        Write-Host "error: $($_.Exception.Message)" -ForegroundColor Red
        return $null
    }
    return $py
}

if ($SoloFunciones) {
    return
}

$py = Instalar-Ocr $Python
if ($null -eq $py) {
    exit 3
}
Escribir-Aviso ''
# doctor se ejecuta aqui, en el nivel del script y sin capturar su salida, para que escriba directo
# en la consola; en UTF-8 para que una ruta fuera de la pagina de codigos no lo haga fallar con un
# 1 que pareceria un diagnostico.
$codificacionAnterior = $env:PYTHONIOENCODING
$env:PYTHONIOENCODING = 'utf-8'
& $py.Programa @($py.Prefijo) -X utf8 -m docintake doctor
$codigoDoctor = $LASTEXITCODE
$env:PYTHONIOENCODING = $codificacionAnterior
Escribir-Aviso 'Open a new terminal so it picks up the updated PATH and TESSDATA_PREFIX.'
exit $codigoDoctor
