Set-Location $PSScriptRoot
$env:GRADIO_ANALYTICS_ENABLED='False'
& (Join-Path $PSScriptRoot '.venv/Scripts/python.exe') -m frontend.gradio_app
