# Local Japanese OCR for trial_news_ocr.py. One base64 PNG per line on stdin.
# The caller keeps the recognized text in memory; do not log the input or output.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType=WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime]
$null = [Windows.Storage.Streams.InMemoryRandomAccessStream, Windows.Storage.Streams, ContentType=WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime]

$asTask = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and
    $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1
} | Select-Object -First 1

function Wait-OcrOperation($Operation, [Type]$ResultType) {
    $task = $asTask.MakeGenericMethod($ResultType).Invoke($null, @($Operation))
    if (-not $task.Wait(30000)) { throw 'OCR operation timed out' }
    return $task.GetAwaiter().GetResult()
}

$language = [Windows.Globalization.Language]::new('ja')
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($language)
if ($null -eq $engine) { throw 'Japanese OCR is unavailable' }

while ($null -ne ($line = [Console]::ReadLine())) {
    $stream = [Windows.Storage.Streams.InMemoryRandomAccessStream]::new()
    $bitmap = $null
    try {
        $bytes = [Convert]::FromBase64String($line)
        $writer = [Windows.Storage.Streams.DataWriter]::new($stream)
        try {
            $writer.WriteBytes($bytes)
            $null = Wait-OcrOperation ($writer.StoreAsync()) ([uint32])
            $null = $writer.DetachStream()
        } finally { $writer.Dispose() }
        $stream.Seek(0)
        $decoder = Wait-OcrOperation ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        if ($decoder.PixelHeight -gt 4096 -or $decoder.PixelWidth -gt 4096) { throw 'Oversize' }
        $bitmap = Wait-OcrOperation ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $result = Wait-OcrOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult])
        $lines = @(
            foreach ($row in $result.Lines) {
                $words = @($row.Words)
                if ($words.Length -eq 0) { continue }
                $first = $words[0].BoundingRect
                $last = $words[-1].BoundingRect
                [PSCustomObject]@{
                    text = $row.Text
                    x = [int]$first.X
                    y = [int]$first.Y
                    right = [int]($last.X + $last.Width)
                    bottom = [int]($last.Y + $last.Height)
                }
            }
        )
        [Console]::WriteLine((ConvertTo-Json -Compress -Depth 4 -InputObject @{lines=$lines}))
    } finally {
        if ($null -ne $bitmap) { $bitmap.Dispose() }
        $stream.Dispose()
    }
}
