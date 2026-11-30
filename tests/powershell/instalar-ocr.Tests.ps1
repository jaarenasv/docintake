# Pruebas Pester 5 de scripts/instalar-ocr.ps1. Solo cargan las funciones (-SoloFunciones): no
# instalan nada, no descargan nada y no tocan el PATH ni las variables reales del usuario (el acceso
# a [Environment] pasa por Leer-VariableUsuario / Escribir-VariableUsuario, que aqui se simulan).
#   Invoke-Pester tests/powershell

BeforeAll {
    . (Join-Path $PSScriptRoot '..\..\scripts\instalar-ocr.ps1') -SoloFunciones
    $script:PathUsuarioReal = [Environment]::GetEnvironmentVariable('Path', 'User')
    $script:TessdataUsuarioReal = [Environment]::GetEnvironmentVariable('TESSDATA_PREFIX', 'User')
}

AfterAll {
    # Red de seguridad: si una simulacion fallara, las variables reales delatarian el cambio.
    [Environment]::GetEnvironmentVariable('Path', 'User') | Should -Be $script:PathUsuarioReal
    [Environment]::GetEnvironmentVariable('TESSDATA_PREFIX', 'User') | Should -Be $script:TessdataUsuarioReal
}

Describe 'Agregar-RutaUsuario' {
    BeforeEach {
        $script:Variables = @{ Path = 'C:\Windows;C:\Herramientas\' }
        Mock Leer-VariableUsuario { $script:Variables[$Nombre] }
        Mock Escribir-VariableUsuario { $script:Variables[$Nombre] = $Valor }
    }

    It 'agrega la ruta una sola vez aunque se llame dos veces' {
        Agregar-RutaUsuario -Ruta 'C:\Program Files\Tesseract-OCR'
        Agregar-RutaUsuario -Ruta 'C:\Program Files\Tesseract-OCR'

        $entradas = $script:Variables['Path'] -split ';'
        @($entradas | Where-Object { $_ -eq 'C:\Program Files\Tesseract-OCR' }).Count | Should -Be 1
        $script:Variables['Path'] | Should -Be 'C:\Windows;C:\Herramientas\;C:\Program Files\Tesseract-OCR'
        Should -Invoke Escribir-VariableUsuario -Times 1 -Exactly
    }

    It 'no duplica por mayusculas ni por la barra final' {
        Agregar-RutaUsuario -Ruta 'c:\herramientas'
        Agregar-RutaUsuario -Ruta 'C:\WINDOWS\'

        $script:Variables['Path'] | Should -Be 'C:\Windows;C:\Herramientas\'
        Should -Invoke Escribir-VariableUsuario -Times 0 -Exactly
    }

    It 'funciona con el PATH de usuario vacio' {
        $script:Variables['Path'] = $null
        Agregar-RutaUsuario -Ruta 'C:\gs\bin'
        $script:Variables['Path'] | Should -Be 'C:\gs\bin'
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

Describe 'Preparar-Tessdata' {
    BeforeEach {
        $script:Origen = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        $script:Destino = Join-Path $TestDrive ([guid]::NewGuid().ToString())
        New-Item -ItemType Directory -Path $script:Origen | Out-Null
        'eng' | Set-Content -LiteralPath (Join-Path $script:Origen 'eng.traineddata')
        'osd' | Set-Content -LiteralPath (Join-Path $script:Origen 'osd.traineddata')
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
