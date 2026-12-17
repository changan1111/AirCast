# Stops the automatic AirCast tasks and removes them.
foreach ($s in "api", "worker", "indexer") {
    Stop-ScheduledTask -TaskName "AirCast-$s" -ErrorAction SilentlyContinue
    Unregister-ScheduledTask -TaskName "AirCast-$s" -Confirm:$false -ErrorAction SilentlyContinue
}
Get-CimInstance Win32_Process -Filter "Name='python.exe'" | Where-Object { $_.CommandLine -match "app\.(worker|indexer)|uvicorn app\.main" } |
    ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
Write-Host "Automatic start removed and AirCast stopped."
