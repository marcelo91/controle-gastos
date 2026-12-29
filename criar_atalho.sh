#!/usr/bin/env bash
# Cria o atalho "Controle de Gastos" na área de trabalho do Windows. Rode uma vez, no WSL.
set -euo pipefail
PASTA=$(dirname "$(readlink -f "$0")")
: "${WSL_DISTRO_NAME:?Rode este script dentro do WSL.}"
if [[ "$PASTA" == *[\"\']* ]]; then
    echo "O caminho do projeto não pode ter aspas: $PASTA" >&2
    exit 1
fi

cd /mnt/c  # o PowerShell não gosta de iniciar em pasta do WSL
/mnt/c/Windows/System32/WindowsPowerShell/v1.0/powershell.exe -NoProfile -Command "
\$ErrorActionPreference = 'Stop'
\$caminho = Join-Path ([Environment]::GetFolderPath('Desktop')) 'Controle de Gastos.lnk'
\$atalho = (New-Object -ComObject WScript.Shell).CreateShortcut(\$caminho)
\$atalho.TargetPath = Join-Path \$env:SystemRoot 'System32\\wsl.exe'
\$atalho.Arguments = '-d $WSL_DISTRO_NAME --cd \"$PASTA\" -- ./iniciar.sh'
\$atalho.WorkingDirectory = \$env:USERPROFILE
\$atalho.IconLocation = (Join-Path \$env:SystemRoot 'System32\\imageres.dll') + ',144'
\$atalho.WindowStyle = 7
\$atalho.Description = 'Abre o controle de gastos no navegador'
\$atalho.Save()
Write-Output \"Atalho criado: \$caminho\"
"
