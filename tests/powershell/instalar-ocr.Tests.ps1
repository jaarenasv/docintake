# Pruebas Pester 5 de scripts/instalar-ocr.ps1. Solo cargan las funciones (-SoloFunciones): no
# instalan nada, no descargan nada y no tocan el PATH ni las variables reales del usuario: el acceso
# a [Environment] y a HKCU\Environment pasa por envoltorios (Leer-VariableUsuario,
# Escribir-VariableUsuario, Leer-ValorRegistroCrudo, Escribir-ValorRegistro) que aqui se simulan. La
# unica prueba que usa el registro real lo hace en una subclave temporal propia bajo HKCU\Software.
#   Invoke-Pester tests/powershell

BeforeAll {
    . (Join-Path $PSScriptRoot '..\..\scripts\instalar-ocr.ps1') -SoloFunciones

    function Get-PathUsuarioCrudoReal {
        $clave = [Microsoft.Win32.Registry]::CurrentUser.OpenSubKey('Environment')
        try {
            $opcion = [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames
            '{0}|{1}' -f $clave.GetValue('Path', '<sin valor>', $opcion), $(
                if ($clave.GetValueNames() -contains 'Path') { $clave.GetValueKind('Path') } else { 'ninguno' })
        }
        finally {
            $clave.Close()
        }
    }

    $script:PathCrudoReal = Get-PathUsuarioCrudoReal
    $script:TessdataUsuarioReal = [Environment]::GetEnvironmentVariable('TESSDATA_PREFIX', 'User')
}

AfterAll {
    # Red de seguridad: si una simulacion fallara, el registro real delataria el cambio (valor crudo
    # y tipo del PATH de usuario, y TESSDATA_PREFIX).
    Get-PathUsuarioCrudoReal | Should -Be $script:PathCrudoReal
    [Environment]::GetEnvironmentVariable('TESSDATA_PREFIX', 'User') | Should -Be $script:TessdataUsuarioReal
}

Describe 'Agregar-RutaUsuario' {
    BeforeEach {
        $script:Registro = [pscustomobject]@{
            Valor = 'C:\Windows;C:\Herramientas\'
            Tipo = [Microsoft.Win32.RegistryValueKind]::ExpandString
        }
        Mock Leer-ValorRegistroCrudo { $script:Registro }
        Mock Escribir-ValorRegistro { $script:Registro = [pscustomobject]@{ Valor = $Valor; Tipo = $Tipo } }
        Mock Leer-VariableUsuario { throw 'el PATH no se lee expandido' }
        Mock Escribir-VariableUsuario { throw 'el PATH no se escribe con SetEnvironmentVariable' }
    }

    It 'agrega la ruta una sola vez aunque se llame dos veces' {
        Agregar-RutaUsuario -Ruta 'C:\Program Files\Tesseract-OCR' | Should -BeTrue
        Agregar-RutaUsuario -Ruta 'C:\Program Files\Tesseract-OCR' | Should -BeFalse

        $script:Registro.Valor | Should -Be 'C:\Windows;C:\Herramientas\;C:\Program Files\Tesseract-OCR'
        Should -Invoke Escribir-ValorRegistro -Times 1 -Exactly -ParameterFilter {
            $Subclave -eq 'Environment' -and $Nombre -eq 'Path'
        }
    }

    It 'escribe REG_EXPAND_SZ' {
        Agregar-RutaUsuario -Ruta 'C:\gs\bin'
        $script:Registro.Tipo | Should -Be ([Microsoft.Win32.RegistryValueKind]::ExpandString)
    }

    It 'no duplica por mayusculas ni por la barra final' {
        Agregar-RutaUsuario -Ruta 'c:\herramientas'
        Agregar-RutaUsuario -Ruta 'C:\WINDOWS\'

        $script:Registro.Valor | Should -Be 'C:\Windows;C:\Herramientas\'
        Should -Invoke Escribir-ValorRegistro -Times 0 -Exactly
    }

    It 'crea el PATH de usuario como REG_EXPAND_SZ si no existia' {
        $script:Registro = $null
        Agregar-RutaUsuario -Ruta 'C:\gs\bin'
        $script:Registro.Valor | Should -Be 'C:\gs\bin'
        $script:Registro.Tipo | Should -Be ([Microsoft.Win32.RegistryValueKind]::ExpandString)
    }

    It 'deja sin expandir una entrada %USERPROFILE%\bin existente' {
        $script:Registro.Valor = '%USERPROFILE%\bin;C:\Windows'
        Agregar-RutaUsuario -Ruta 'C:\gs\bin'
        $script:Registro.Valor | Should -Be '%USERPROFILE%\bin;C:\Windows;C:\gs\bin'
    }

    It 'no duplica una ruta ya presente con %VARIABLE% al pedirla expandida' {
        $script:Registro.Valor = '%USERPROFILE%\bin;C:\Windows'
        Agregar-RutaUsuario -Ruta (Join-Path $env:USERPROFILE 'bin\') | Should -BeFalse
        Should -Invoke Escribir-ValorRegistro -Times 0 -Exactly
    }

    It 'no duplica una ruta ya presente expandida al pedirla con %VARIABLE%' {
        $script:Registro.Valor = (Join-Path $env:USERPROFILE 'bin') + ';C:\Windows'
        Agregar-RutaUsuario -Ruta '%userprofile%\bin' | Should -BeFalse
        Should -Invoke Escribir-ValorRegistro -Times 0 -Exactly
    }

    It 'conserva REG_SZ si el PATH de usuario ya era de ese tipo' {
        $script:Registro.Tipo = [Microsoft.Win32.RegistryValueKind]::String
        Agregar-RutaUsuario -Ruta 'C:\gs\bin'
        $script:Registro.Tipo | Should -Be ([Microsoft.Win32.RegistryValueKind]::String)
    }
}

Describe 'Leer-ValorRegistroCrudo y Escribir-ValorRegistro (subclave temporal)' {
    BeforeAll {
        $script:Subclave = 'Software\docintake-pester-' + [guid]::NewGuid().ToString('N')
    }

    AfterAll {
        [Microsoft.Win32.Registry]::CurrentUser.DeleteSubKeyTree($script:Subclave, $false)
    }

    It 'escribe REG_EXPAND_SZ y lo lee sin expandir' {
        Escribir-ValorRegistro -Subclave $script:Subclave -Nombre 'Path' -Valor '%USERPROFILE%\bin' `
            -Tipo ([Microsoft.Win32.RegistryValueKind]::ExpandString)

        $leido = Leer-ValorRegistroCrudo $script:Subclave 'Path'
        $leido.Valor | Should -Be '%USERPROFILE%\bin'
        $leido.Tipo | Should -Be ([Microsoft.Win32.RegistryValueKind]::ExpandString)
    }

    It 'devuelve $null si el valor no existe' {
        Leer-ValorRegistroCrudo $script:Subclave 'NoExiste' | Should -BeNullOrEmpty
    }
}

Describe 'Resultado-Winget' {
    It 'trata <Codigo> como <Esperado>' -ForEach @(
        @{ Codigo = 0; Esperado = 'ok' }
        @{ Codigo = -1978335135; Esperado = 'ok' }       # 0x8A150061 ya instalado
        @{ Codigo = -1978335189; Esperado = 'ok' }       # 0x8A15002B sin actualizacion aplicable
        @{ Codigo = -1978334967; Esperado = 'reinicio' } # 0x8A150109 falta reiniciar
        @{ Codigo = -1978335216; Esperado = 'fallo' }    # 0x8A150010 sin instalador aplicable
        @{ Codigo = 1603; Esperado = 'fallo' }
    ) {
        Resultado-Winget $Codigo | Should -Be $Esperado
    }
}

Describe 'Elegir-MetodoOcrmypdf' {
    It 'venv=<EnVenv> pip=<TienePip> uv=<TieneUv> -> <Esperado>' -ForEach @(
        @{ EnVenv = $false; TienePip = $true; TieneUv = $false; Esperado = 'user' }
        @{ EnVenv = $true; TienePip = $true; TieneUv = $true; Esperado = 'venv-pip' }
        @{ EnVenv = $true; TienePip = $false; TieneUv = $true; Esperado = 'venv-uv' }
        @{ EnVenv = $true; TienePip = $false; TieneUv = $false; Esperado = 'venv-ensurepip' }
    ) {
        Elegir-MetodoOcrmypdf -EnVenv $EnVenv -TienePip $TienePip -TieneUv $TieneUv | Should -Be $Esperado
    }
}

Describe 'Instalar-Ocrmypdf' {
    # Simula el Python con sondas: nada se instala. $script:E describe el entorno simulado.
    BeforeEach {
        $script:Llamadas = @()
        $script:Py = [pscustomobject]@{ Programa = 'python'; Prefijo = @() }
        Mock Escribir-Aviso { }
        Mock Buscar-Uv { $script:E.Uv }
        Mock Existe-Archivo { $Ruta -eq 'C:\usuario\Scripts\ocrmypdf.exe' }
        Mock Invocar-Nativo {
            $script:Llamadas += "$Programa $($Argumentos -join ' ')"
            $script:E.Instalado = $true
            [pscustomobject]@{ Codigo = 0; Salida = @() }
        }
        Mock Invocar-Python {
            $linea = $Argumentos -join ' '
            $script:Llamadas += $linea
            $codigo = 0
            $salida = @()
            if ($linea -like '-c import sys,sysconfig*') {
                $salida = @("$($script:E.EnVenv)", 'C:\venv', 'C:\venv\Scripts\python.exe', 'C:\venv\Scripts')
            }
            elseif ($linea -like '-c import sysconfig,os*') {
                $salida = @('C:\usuario\Scripts', 'C:\py\Scripts')
            }
            elseif ($linea -eq '-c import ocrmypdf') {
                if (-not $script:E.Instalado) { $codigo = 1 }
            }
            elseif ($linea -eq '-m pip --version') {
                if (-not $script:E.TienePip) { $codigo = 1 }
            }
            elseif ($linea -eq '-m ensurepip --upgrade') {
                $script:E.TienePip = $true
            }
            elseif ($linea -like '-m pip install*') {
                # pip rechaza --user dentro de un venv; sin pip no hay nada que ejecutar.
                if (-not $script:E.TienePip -or ($script:E.EnVenv -and $linea -like '*--user*')) {
                    $codigo = 1
                }
                else {
                    $script:E.Instalado = $true
                }
            }
            [pscustomobject]@{ Codigo = $codigo; Salida = $salida }
        }
    }

    It 'fuera de un venv instala con --user y devuelve la carpeta de scripts de usuario' {
        $script:E = @{ EnVenv = $false; TienePip = $true; Uv = $null; Instalado = $false }

        $r = Instalar-Ocrmypdf $script:Py

        $script:Llamadas | Should -Contain '-m pip install --user ocrmypdf'
        $r.Persistente | Should -Be 'C:\usuario\Scripts'
    }

    It 'en un venv con pip instala sin --user y no toca el PATH persistente' {
        $script:E = @{ EnVenv = $true; TienePip = $true; Uv = 'C:\uv\uv.exe'; Instalado = $false }

        $r = Instalar-Ocrmypdf $script:Py

        $script:Llamadas | Should -Contain '-m pip install ocrmypdf'
        @($script:Llamadas | Where-Object { $_ -like '*--user*' }).Count | Should -Be 0
        Should -Invoke Invocar-Nativo -Times 0 -Exactly
        $r.Persistente | Should -BeNullOrEmpty
        $r.Sesion | Should -Be 'C:\venv\Scripts'
        Should -Invoke Escribir-Aviso -Times 1 -Exactly -ParameterFilter {
            $Mensaje -like 'ocrmypdf installed into the virtual environment C:\venv; activate it before using OCR*'
        }
    }

    It 'en un venv sin pip y con uv usa uv pip install --python' {
        $script:E = @{ EnVenv = $true; TienePip = $false; Uv = 'C:\uv\uv.exe'; Instalado = $false }

        $r = Instalar-Ocrmypdf $script:Py

        $script:Llamadas | Should -Contain 'C:\uv\uv.exe pip install --python C:\venv\Scripts\python.exe ocrmypdf'
        @($script:Llamadas | Where-Object { $_ -like '-m pip install*' -or $_ -like '*ensurepip*' }).Count | Should -Be 0
        $r.Persistente | Should -BeNullOrEmpty
    }

    It 'en un venv sin pip ni uv usa ensurepip y luego pip' {
        $script:E = @{ EnVenv = $true; TienePip = $false; Uv = $null; Instalado = $false }

        $r = Instalar-Ocrmypdf $script:Py

        $i = [array]::IndexOf($script:Llamadas, '-m ensurepip --upgrade')
        $i | Should -BeGreaterOrEqual 0
        [array]::IndexOf($script:Llamadas, '-m pip install ocrmypdf') | Should -BeGreaterThan $i
        Should -Invoke Invocar-Nativo -Times 0 -Exactly
        $r.Persistente | Should -BeNullOrEmpty
    }

    It 'en un venv con ocrmypdf ya instalado no instala nada' {
        $script:E = @{ EnVenv = $true; TienePip = $false; Uv = $null; Instalado = $true }

        Instalar-Ocrmypdf $script:Py | Out-Null

        @($script:Llamadas | Where-Object { $_ -like '*install*' -or $_ -like '*ensurepip*' }).Count | Should -Be 0
        Should -Invoke Invocar-Nativo -Times 0 -Exactly
    }
}

Describe 'Agregar-RutaSesion' {
    BeforeEach { $script:PathSesion = $env:PATH }
    AfterEach { $env:PATH = $script:PathSesion }

    It 'antepone la ruta una sola vez' {
        $env:PATH = 'C:\Windows'
        Agregar-RutaSesion 'C:\venv\Scripts'
        Agregar-RutaSesion 'c:\venv\scripts\'
        $env:PATH | Should -Be 'C:\venv\Scripts;C:\Windows'
    }
}


Describe 'Obtener-Spa' {
    BeforeEach {
        $script:Carpeta = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        New-Item -ItemType Directory -Path $script:Carpeta | Out-Null
        $script:Destino = Join-Path $script:Carpeta 'spa.traineddata'
        $script:TessdataSesion = $env:TESSDATA_PREFIX
        Mock Escribir-VariableUsuario { throw 'no debe escribir variables de usuario' }
    }

    It 'con hash distinto borra la descarga, lanza y no define TESSDATA_PREFIX' {
        Mock Invoke-WebRequest { Set-Content -LiteralPath $OutFile -Value 'contenido falso' }

        { Obtener-Spa -Destino $script:Destino -Sha256 ('0' * 64) -Url 'https://descarga.invalid/spa' } |
            Should -Throw '*SHA-256*'

        Should -Invoke Invoke-WebRequest -Times 1 -Exactly
        Test-Path -LiteralPath $script:Destino | Should -BeFalse
        Test-Path -LiteralPath "$($script:Destino).part" | Should -BeFalse
        Should -Invoke Escribir-VariableUsuario -Times 0 -Exactly
        $env:TESSDATA_PREFIX | Should -Be $script:TessdataSesion
    }

    It 'con un archivo local ya valido no descarga' {
        Set-Content -LiteralPath $script:Destino -Value 'idioma de prueba'
        $hash = (Get-FileHash -LiteralPath $script:Destino -Algorithm SHA256).Hash
        Mock Invoke-WebRequest { throw 'no debe descargar' }

        Obtener-Spa -Destino $script:Destino -Sha256 $hash -Url 'https://descarga.invalid/spa'

        Should -Invoke Invoke-WebRequest -Times 0 -Exactly
        Test-Path -LiteralPath $script:Destino | Should -BeTrue
    }

    It 'descarga a .part, verifica y renombra cuando el hash coincide' {
        $origen = Join-Path $script:Carpeta 'origen.bin'
        Set-Content -LiteralPath $origen -Value 'idioma descargado'
        $hash = (Get-FileHash -LiteralPath $origen -Algorithm SHA256).Hash
        Mock Invoke-WebRequest {
            $OutFile | Should -BeLike '*.part'
            Copy-Item -LiteralPath $origen -Destination $OutFile
        }

        Obtener-Spa -Destino $script:Destino -Sha256 $hash.ToLowerInvariant() -Url 'https://descarga.invalid/spa'

        (Get-FileHash -LiteralPath $script:Destino -Algorithm SHA256).Hash | Should -Be $hash
        Test-Path -LiteralPath "$($script:Destino).part" | Should -BeFalse
    }
}

Describe 'Ejecutar-Instalador' {
    BeforeEach {
        Mock Es-Administrador { $true }  # sin RunAs: ninguna ventana de UAC en las pruebas
        $script:Ps = (Get-Command 'powershell.exe' -CommandType Application | Select-Object -First 1).Source
    }

    It 'devuelve el codigo de salida del instalador' {
        Ejecutar-Instalador $script:Ps @('-NoProfile', '-Command', 'exit 7') | Should -Be 7
    }

    It 'no espera a un proceso hijo que sigue vivo' {
        $orden = "Start-Process ping.exe -ArgumentList '-n','30','127.0.0.1' -WindowStyle Hidden; exit 3"
        $reloj = [Diagnostics.Stopwatch]::StartNew()
        Ejecutar-Instalador $script:Ps @('-NoProfile', '-Command', $orden) | Should -Be 3
        $reloj.Elapsed.TotalSeconds | Should -BeLessThan 20
    }
}

Describe 'Instalar-Ghostscript' {
    BeforeEach {
        Mock Escribir-Aviso { }
        $script:Descargado = $null
    }

    It 'no descarga ni instala si gswin64c ya esta' {
        Mock Buscar-Ghostscript { 'C:\gs\bin' }
        Mock Descargar-Verificado { throw 'no debe descargar' }
        Mock Ejecutar-Instalador { throw 'no debe instalar' }

        Instalar-Ghostscript | Should -Be 'C:\gs\bin'
    }

    It 'descarga el instalador fijado, abre su asistente sin /S y borra la carpeta temporal' {
        $script:Llamadas = 0
        Mock Buscar-Ghostscript { $script:Llamadas++; if ($script:Llamadas -gt 1) { 'C:\gs\bin' } }
        Mock Descargar-Verificado {
            $Url | Should -Be $GsUrl
            $Sha256 | Should -Be $GsSha256
            $script:Descargado = $Destino
            Set-Content -LiteralPath $Destino -Value 'instalador'
        }
        Mock Ejecutar-Instalador {
            $Archivo | Should -Be $script:Descargado
            $Argumentos | Should -BeNullOrEmpty  # Ghostscript >= 10.01 ignora /S: asistente
            0
        }

        Instalar-Ghostscript | Should -Be 'C:\gs\bin'

        Should -Invoke Ejecutar-Instalador -Times 1 -Exactly
        Test-Path -LiteralPath (Split-Path -Parent $script:Descargado) | Should -BeFalse
    }

    It 'si el instalador falla lanza con su codigo y borra la carpeta temporal' {
        Mock Buscar-Ghostscript { $null }
        Mock Descargar-Verificado { $script:Descargado = $Destino; Set-Content -LiteralPath $Destino -Value 'x' }
        Mock Ejecutar-Instalador { 1602 }

        { Instalar-Ghostscript } | Should -Throw '*exit code 1602*'
        Test-Path -LiteralPath (Split-Path -Parent $script:Descargado) | Should -BeFalse
    }

    It 'si la descarga no verifica no ejecuta nada' {
        Mock Buscar-Ghostscript { $null }
        Mock Descargar-Verificado { throw 'SHA-256 mismatch' }
        Mock Ejecutar-Instalador { throw 'no debe instalar' }

        { Instalar-Ghostscript } | Should -Throw '*SHA-256*'
        Should -Invoke Ejecutar-Instalador -Times 0 -Exactly
    }
}

Describe 'Preparar-Tessdata' {
    BeforeEach {
        $script:Origen = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        $script:Destino = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        New-Item -ItemType Directory -Path $script:Origen | Out-Null
        'eng' | Set-Content -LiteralPath (Join-Path $script:Origen 'eng.traineddata')
        'osd' | Set-Content -LiteralPath (Join-Path $script:Origen 'osd.traineddata')
        # Como la tessdata de UB Mannheim: configs (con otros ademas de los requeridos),
        # tessconfigs y pdf.ttf.
        New-Item -ItemType Directory -Path (Join-Path $script:Origen 'configs') | Out-Null
        foreach ($nombre in 'hocr', 'txt', 'pdf', 'alto') {
            "tessedit_create_$nombre 1" | Set-Content -LiteralPath (Join-Path $script:Origen "configs\$nombre")
        }
        New-Item -ItemType Directory -Path (Join-Path $script:Origen 'tessconfigs') | Out-Null
        'batch' | Set-Content -LiteralPath (Join-Path $script:Origen 'tessconfigs\batch')
        'fuente' | Set-Content -LiteralPath (Join-Path $script:Origen 'pdf.ttf')
        $script:Variables = @{}
        Mock Leer-VariableUsuario { $script:Variables[$Nombre] }
        Mock Escribir-VariableUsuario { $script:Variables[$Nombre] = $Valor }
    }

    It 'copia eng y osd, obtiene spa y define TESSDATA_PREFIX al final' {
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        foreach ($idioma in 'eng', 'osd', 'spa') {
            Test-Path -LiteralPath (Join-Path $script:Destino "$idioma.traineddata") | Should -BeTrue
        }
        $script:Variables['TESSDATA_PREFIX'] | Should -Be $script:Destino
    }

    It 'avisa del TESSDATA_PREFIX anterior antes de reemplazarlo' {
        $script:Variables['TESSDATA_PREFIX'] = 'C:\idiomas\viejos'
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }
        Mock Escribir-Aviso { }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        Should -Invoke Escribir-Aviso -Times 1 -Exactly -ParameterFilter {
            $Mensaje -like 'Replacing user TESSDATA_PREFIX (was: C:\idiomas\viejos)*'
        }
        Should -Invoke Escribir-Aviso -Times 1 -Exactly -ParameterFilter {
            $Mensaje -like '*C:\idiomas\viejos will no longer be visible*'
        }
        $script:Variables['TESSDATA_PREFIX'] | Should -Be $script:Destino
    }

    It 'copia eng y osd sin dejar archivos .part' {
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        @(Get-ChildItem -LiteralPath $script:Destino -Filter '*.part').Count | Should -Be 0
        Get-Content -LiteralPath (Join-Path $script:Destino 'osd.traineddata') | Should -Be 'osd'
    }

    It 'no define TESSDATA_PREFIX si spa falla' {
        Mock Obtener-Spa { throw 'SHA-256 mismatch' }

        { Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino } | Should -Throw '*SHA-256*'

        Should -Invoke Escribir-VariableUsuario -Times 0 -Exactly
    }

    It 'no define TESSDATA_PREFIX si el instalador no trae osd' {
        Remove-Item -LiteralPath (Join-Path $script:Origen 'osd.traineddata')
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        { Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino } | Should -Throw '*osd*'

        Should -Invoke Escribir-VariableUsuario -Times 0 -Exactly
    }

    It 'no sobrescribe un eng ya presente en el destino' {
        New-Item -ItemType Directory -Path $script:Destino | Out-Null
        'mio' | Set-Content -LiteralPath (Join-Path $script:Destino 'eng.traineddata')
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        Get-Content -LiteralPath (Join-Path $script:Destino 'eng.traineddata') | Should -Be 'mio'
    }

    It 'copia configs, tessconfigs y pdf.ttf sin dejar .part' {
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        foreach ($archivo in 'configs\hocr', 'configs\txt', 'configs\pdf', 'configs\alto', 'tessconfigs\batch', 'pdf.ttf') {
            Test-Path -LiteralPath (Join-Path $script:Destino $archivo) -PathType Leaf | Should -BeTrue
        }
        Get-Content -LiteralPath (Join-Path $script:Destino 'configs\hocr') | Should -Be 'tessedit_create_hocr 1'
        @(Get-ChildItem -LiteralPath $script:Destino -Recurse -Filter '*.part').Count | Should -Be 0
        $script:Variables['TESSDATA_PREFIX'] | Should -Be $script:Destino
    }

    It 'sin configs en el instalador lanza y no define TESSDATA_PREFIX' {
        Remove-Item -LiteralPath (Join-Path $script:Origen 'configs') -Recurse
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        { Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino } |
            Should -Throw '*configs\hocr*TESSDATA_PREFIX was not changed*'

        Should -Invoke Escribir-VariableUsuario -Times 0 -Exactly
    }

    It 'sin configs\pdf en el instalador sigue: doctor no lo exige' {
        Remove-Item -LiteralPath (Join-Path $script:Origen 'configs\pdf')
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        Test-Path -LiteralPath (Join-Path $script:Destino 'configs\pdf') | Should -BeFalse
        $script:Variables['TESSDATA_PREFIX'] | Should -Be $script:Destino
    }

    It 'sin pdf.ttf en el instalador lanza y no define TESSDATA_PREFIX' {
        Remove-Item -LiteralPath (Join-Path $script:Origen 'pdf.ttf')
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        { Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino } | Should -Throw '*pdf.ttf*'

        Should -Invoke Escribir-VariableUsuario -Times 0 -Exactly
    }

    It 'completa una carpeta configs incompleta sin tocar lo que ya tenia' {
        New-Item -ItemType Directory -Path (Join-Path $script:Destino 'configs') -Force | Out-Null
        'mio' | Set-Content -LiteralPath (Join-Path $script:Destino 'configs\hocr')
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }

        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        Get-Content -LiteralPath (Join-Path $script:Destino 'configs\hocr') | Should -Be 'mio'
        Test-Path -LiteralPath (Join-Path $script:Destino 'configs\txt') -PathType Leaf | Should -BeTrue
        Test-Path -LiteralPath (Join-Path $script:Destino 'configs\pdf') -PathType Leaf | Should -BeTrue
        @(Get-ChildItem -LiteralPath $script:Destino -Recurse -Filter '*.part').Count | Should -Be 0
    }

    It 'la segunda vez no copia nada' {
        Mock Obtener-Spa { 'spa' | Set-Content -LiteralPath $Destino }
        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        Mock Copy-Item { throw 'no debe copiar' }
        Mock Escribir-Aviso { }
        Preparar-Tessdata -Origen $script:Origen -Destino $script:Destino

        Should -Invoke Copy-Item -Times 0 -Exactly
        Should -Invoke Escribir-Aviso -Times 0 -Exactly -ParameterFilter { $Mensaje -like 'Copied*' }
        $script:Variables['TESSDATA_PREFIX'] | Should -Be $script:Destino
    }
}

Describe 'Actualizar-EntornoSesion' {
    BeforeEach {
        $script:PathSesion = $env:PATH
        $script:TessdataSesion = $env:TESSDATA_PREFIX
        $script:Variables = @{ Path = 'C:\Windows\;C:\gs\bin'; TESSDATA_PREFIX = 'C:\datos\tessdata' }
        Mock Leer-VariableUsuario { $script:Variables[$Nombre] }
    }

    AfterEach {
        $env:PATH = $script:PathSesion
        $env:TESSDATA_PREFIX = $script:TessdataSesion
    }

    It 'agrega lo nuevo del PATH de usuario sin perder las entradas de la sesion' {
        $env:PATH = 'C:\venv\Scripts;C:\Windows'

        Actualizar-EntornoSesion

        $env:PATH | Should -Be 'C:\venv\Scripts;C:\Windows;C:\gs\bin'
        $env:TESSDATA_PREFIX | Should -Be 'C:\datos\tessdata'
    }
}

Describe 'Es-RechazoDeAmbito' {
    It 'reconoce el codigo de winget sin instalador para el ambito' {
        Es-RechazoDeAmbito -Codigo -1978335216 -Salida @() | Should -BeTrue
    }

    It 'reconoce el mensaje de winget' {
        Es-RechazoDeAmbito -Codigo 1 -Salida @('No applicable installer found; see logs') | Should -BeTrue
    }

    It 'no confunde otros fallos' {
        Es-RechazoDeAmbito -Codigo 1 -Salida @('Installer failed with exit code: 1603') | Should -BeFalse
    }
}
