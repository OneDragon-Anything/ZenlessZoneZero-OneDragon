#!/bin/bash
# 默认只在当前项目内安装。已有 Conda 的机器可以直接复用其管理器。
set -euo pipefail
cd "$(dirname "$0")/../.."
[[ "$(uname -s)-$(uname -m)" == Darwin-arm64 ]] || { echo '需要 Apple Silicon Mac'; exit 1; }
base="$PWD/.install/macos"
mkdir -p "$base"
export CONDA_REGISTER_ENVS=false CONDA_PKGS_DIRS="$base/pkgs"
export PYTHONNOUSERSITE=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PIP_NO_CACHE_DIR=1
unset PYTHONHOME PYTHONPATH
conda_exe="$base/conda/bin/conda"
if [[ ! -x "$conda_exe" ]]; then
    if command -v conda >/dev/null; then
        conda_exe=$(command -v conda)
    else
        if [[ "$base" == *' '* ]]; then
            echo 'Miniforge 的安装目录不能包含空格。请将项目移到无空格的路径，或先安装原生 Conda 再重试。' >&2
            exit 1
        fi
        installer_dir=$(mktemp -d "$base/miniforge.XXXXXXXX")
        installer="$installer_dir/Miniforge3.sh"
        trap 'rm -f "$installer"; rmdir "$installer_dir"' EXIT
        curl -fL --retry 3 'https://github.com/conda-forge/miniforge/releases/download/26.9.4-2/Miniforge3-MacOSX-arm64.sh' -o "$installer"
        echo "fb567612b76f4ef46de326f04425dbe381b6afc6a66c545f5043255a5ef34258  $installer" | shasum -a 256 -c -
        bash "$installer" -b -p "$base/conda"
    fi
fi
if [[ ! -x "$base/env/bin/python" ]]; then
    "$conda_exe" create --no-default-packages -p "$base/env" -y --override-channels -c conda-forge python=3.11 pip
fi
"$base/env/bin/python" tools/macos/install.py "$@"
