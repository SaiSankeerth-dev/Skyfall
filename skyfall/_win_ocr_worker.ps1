$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)

Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Storage.StorageFile, Windows.Foundation, ContentType=WindowsRuntime]

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}

$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
[Console]::Out.WriteLine('READY')
[Console]::Out.Flush()

while ($true) {
    $imgPath = [Console]::In.ReadLine()
    if ($null -eq $imgPath -or $imgPath -eq '__QUIT__') { break }
    $imgPath = $imgPath.Trim()
    if (-not $imgPath) {
        [Console]::Out.WriteLine('[]')
        [Console]::Out.Flush()
        continue
    }
    $stream = $null
    $bitmap = $null
    try {
        if (-not $engine) {
            [Console]::Out.WriteLine('[]')
            [Console]::Out.Flush()
            continue
        }
        $file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($imgPath)) ([Windows.Storage.StorageFile])
        $stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bitmap = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Await ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])

        $lines = @()
        foreach ($ln in $result.Lines) {
            $x1 = 1e9; $y1 = 1e9; $x2 = 0.0; $y2 = 0.0
            foreach ($w in $ln.Words) {
                $r = $w.BoundingRect
                if ($r.X -lt $x1) { $x1 = $r.X }
                if ($r.Y -lt $y1) { $y1 = $r.Y }
                if (($r.X + $r.Width) -gt $x2) { $x2 = $r.X + $r.Width }
                if (($r.Y + $r.Height) -gt $y2) { $y2 = $r.Y + $r.Height }
            }
            $cleanTxt = ($ln.Text -replace '[\x00-\x1F]', ' ').Trim()
            $lines += [pscustomobject]@{
                text = $cleanTxt
                x1 = [math]::Round($x1, 1)
                y1 = [math]::Round($y1, 1)
                x2 = [math]::Round($x2, 1)
                y2 = [math]::Round($y2, 1)
            }
        }
        $json = $lines | ConvertTo-Json -Compress -Depth 3
        if (-not $json) { $json = '[]' }
        [Console]::Out.WriteLine($json)
    } catch {
        [Console]::Out.WriteLine('[]')
    } finally {
        if ($bitmap) { try { $bitmap.Dispose() } catch {} }
        if ($stream) { try { $stream.Dispose() } catch {} }
        [Console]::Out.Flush()
    }
}
