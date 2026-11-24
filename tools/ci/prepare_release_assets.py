# ruff: noqa: E402

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from urllib.parse import urlsplit


class _DownloadRedirectHandler(urllib.request.HTTPRedirectHandler):
    """仅同源重定向保留凭据，拒绝携带凭据的 HTTPS 请求降级。"""

    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: object,
        code: int,
        msg: str,
        headers: object,
        newurl: str,
    ) -> urllib.request.Request | None:
        source = urlsplit(req.full_url)
        target = urlsplit(newurl)
        if req.has_header('Authorization') and source.scheme == 'https' and target.scheme == 'http':
            raise urllib.error.HTTPError(req.full_url, code, '拒绝携带凭据的 HTTPS 请求重定向到 HTTP', headers, fp)
        redirected = super().redirect_request(req, fp, code, msg, headers, newurl)
        source_origin = (source.scheme, source.hostname, source.port if source.port is not None else (443 if source.scheme == 'https' else 80))
        target_origin = (target.scheme, target.hostname, target.port if target.port is not None else (443 if target.scheme == 'https' else 80))
        if redirected is not None and source_origin != target_origin:
            redirected.remove_header('Authorization')
        return redirected

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC_ROOT = _REPO_ROOT / 'src'
if str(_SRC_ROOT) not in sys.path:
    sys.path.insert(0, str(_SRC_ROOT))

from one_dragon.launcher.runtime_launcher_bootstrap.build import (
    load_runtime_launcher_build,
)
from one_dragon.launcher.runtime_launcher_bootstrap.profile import (
    RuntimeLauncherProfile,
)
from one_dragon.launcher.runtime_launcher_bootstrap.runtime_layout import (
    BUILTIN_MANIFEST,
    BUILTIN_SOURCE_DIR,
    BUILTIN_SOURCE_SUBDIR,
    EXTERNAL_SOURCE_DIR,
    RUNTIME_DIR,
    RUNTIME_LAUNCHER_EXE,
)


def _log(msg: str) -> None:
    print(msg, flush=True)


def _run(cmd: list[str], cwd: Path) -> None:
    subprocess.run(cmd, cwd=str(cwd), check=True)


def _download(url: str, dest: Path, *, token: str | None = None, retries: int = 3, timeout: int = 60) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)

    headers = {
        "User-Agent": "ZenlessZoneZero-OneDragon CI",
        "Accept": "application/octet-stream",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            opener = urllib.request.build_opener(_DownloadRedirectHandler())
            with opener.open(req, timeout=timeout) as resp, dest.open("wb") as f:
                shutil.copyfileobj(resp, f)
            return
        except Exception as e:
            _log(f"[attempt {attempt}/{retries}] Download failed: {url} — {e}")
            if attempt < retries:
                time.sleep(2 * attempt)
            else:
                raise


def _fetch_json(url: str, *, token: str | None = None, retries: int = 3, timeout: int = 60) -> object:
    headers = {
        "User-Agent": "ZenlessZoneZero-OneDragon CI",
        "Accept": "application/vnd.github+json",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    for attempt in range(1, retries + 1):
        try:
            req = urllib.request.Request(url, headers=headers)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            _log(f"[attempt {attempt}/{retries}] JSON fetch failed: {url} — {e}")
            if attempt < retries:
                time.sleep(2 * attempt)
            else:
                raise


def _get_latest_model_asset(repo: str, pattern: str, *, token: str | None = None) -> dict | None:
    api_url = f"https://api.github.com/repos/{repo}/releases"
    data = _fetch_json(api_url, token=token)
    if not isinstance(data, list):
        return None

    rx = re.compile(pattern)
    best: dict | None = None
    max_number = -1

    for release in data:
        if not isinstance(release, dict):
            continue
        assets = release.get("assets")
        if not isinstance(assets, list):
            continue

        for asset in assets:
            if not isinstance(asset, dict):
                continue
            name = asset.get("name")
            if not isinstance(name, str):
                continue
            if not rx.search(name):
                continue

            url = asset.get("browser_download_url")
            if not isinstance(url, str) or not url:
                continue

            m = re.search(r"(\d{8})\.zip$", name)
            if m:
                number = int(m.group(1))
                if number > max_number:
                    max_number = number
                    best = {
                        "url": url,
                        "name": name,
                        "version_number": number,
                    }
            elif best is None:
                best = {
                    "url": url,
                    "name": name,
                    "version_number": 0,
                }

    return best


def _extract_zip(zip_path: Path, dest_dir: Path) -> None:
    dest_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(dest_dir)


def _zip_dir_contents(
    root_dir: Path,
    zip_path: Path,
    *,
    root_prefix: str,
    exclude_prefixes: set[str] | None = None,
) -> None:
    """把 root_dir 下的内容打进 zip，可选 root_prefix 和排除前缀。"""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        _write_dir_contents(
            zf,
            root_dir,
            root_prefix=root_prefix,
            exclude_prefixes=exclude_prefixes,
        )


def _write_dir_contents(
    zf: zipfile.ZipFile,
    root_dir: Path,
    *,
    root_prefix: str,
    exclude_prefixes: set[str] | None = None,
) -> None:
    """把目录内容写入已打开的 zip，支持多个来源复用同一压缩包。"""
    prefix = root_prefix.strip("/\\")

    for path in root_dir.rglob("*"):
        if not path.is_file():
            continue

        relative_path = path.relative_to(root_dir).as_posix()
        if exclude_prefixes and any(relative_path.startswith(item) for item in exclude_prefixes):
            continue

        arcname = f"{prefix}/{relative_path}" if prefix else relative_path
        zf.write(path, arcname)


def _validate_runtime_launcher_dir(
    runtime_launcher_dir: Path,
    release_version: str,
    profile: RuntimeLauncherProfile,
) -> None:
    """确认三种集成启动器发行包需要的两棵源码树都已准备。"""
    builtin_root = runtime_launcher_dir / RUNTIME_DIR / BUILTIN_SOURCE_DIR
    manifest_path = builtin_root / BUILTIN_MANIFEST
    required_paths = [
        runtime_launcher_dir / RUNTIME_LAUNCHER_EXE,
        manifest_path,
        *(
            runtime_launcher_dir / EXTERNAL_SOURCE_DIR / relative_path
            for relative_path in profile.required_external_files
        ),
        *(
            builtin_root / BUILTIN_SOURCE_SUBDIR / relative_path
            for relative_path in profile.required_builtin_files
        ),
    ]
    missing = [str(path) for path in required_paths if not path.exists()]
    if missing:
        raise SystemExit(
            f'RuntimeLauncher build is incomplete: {", ".join(missing)}'
        )

    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    if manifest.get('release_version') != release_version:
        raise SystemExit(
            'RuntimeLauncher builtin source version mismatch: '
            f'{manifest.get("release_version")} != {release_version}'
        )


def _zip_runtime_with_models(runtime_launcher_dir: Path, model_dir: Path, zip_path: Path) -> None:
    """打包集成启动器，并把 Full 包已准备好的模型叠加到 assets/models。"""
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        _write_dir_contents(zf, runtime_launcher_dir, root_prefix="")
        _write_dir_contents(zf, model_dir, root_prefix="assets/models")


def _zip_single_file(file_path: Path, zip_path: Path) -> None:
    zip_path.parent.mkdir(parents=True, exist_ok=True)
    if zip_path.exists():
        zip_path.unlink()

    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        zf.write(file_path, file_path.name)


# ---- 模型资源配置 ----

_MODEL_CONFIGS: list[dict[str, str]] = [
    {
        "label": "ppocrv6",
        "repo": "OneDragon-Anything/OneDragon-Env",
        "pattern": r"ppocrv6\.zip$",
        "dest_folder": "onnx_ocr",
        "fallback_url": "https://github.com/OneDragon-Anything/OneDragon-Env/releases/download/ppocrv6/ppocrv6.zip",
        "fallback_name": "ppocrv6",
    },
    {
        "label": "flash",
        "repo": "OneDragon-Anything/OneDragon-YOLO",
        "pattern": r"flash.*\.zip$",
        "dest_folder": "flash_classifier",
        "fallback_url": "https://github.com/OneDragon-Anything/OneDragon-YOLO/releases/download/zzz_model/yolov8n-640-flash-0127.zip",
        "fallback_name": "yolov8n-640-flash-0127",
    },
    {
        "label": "hollow",
        "repo": "OneDragon-Anything/OneDragon-YOLO",
        "pattern": r"hollow.*\.zip$",
        "dest_folder": "hollow_zero_event",
        "fallback_url": "https://github.com/OneDragon-Anything/OneDragon-YOLO/releases/download/zzz_model/yolov8s-736-hollow-zero-event-0126.zip",
        "fallback_name": "yolov8s-736-hollow-zero-event-0126",
    },
    {
        "label": "lost_void_det",
        "repo": "OneDragon-Anything/OneDragon-YOLO",
        "pattern": r"lost.*\.zip$",
        "dest_folder": "lost_void_det",
        "fallback_url": "https://github.com/OneDragon-Anything/OneDragon-YOLO/releases/download/zzz_model/yolov8n-736-lost-void-det-20250612.zip",
        "fallback_name": "yolov8n-736-lost-void-det-20250612",
    },
]


def _download_models(model_base: Path, temp_dir: Path, *, token: str | None) -> None:
    """根据 _MODEL_CONFIGS 下载并解压所有模型到 assets/models/。"""
    for cfg in _MODEL_CONFIGS:
        dest = model_base / cfg["dest_folder"]
        dest.mkdir(parents=True, exist_ok=True)

        _log(f"Resolve {cfg['label']} model")
        asset = _get_latest_model_asset(cfg["repo"], cfg["pattern"], token=token)

        tmp_zip = temp_dir / f"{cfg['label']}.zip"
        if asset:
            folder_name = asset["name"].removesuffix(".zip")
            url = asset["url"]
        else:
            folder_name = cfg["fallback_name"]
            url = cfg["fallback_url"]

        _log(f"Download: {url}")
        _download(url, tmp_zip, token=token)
        target = dest / folder_name
        target.mkdir(parents=True, exist_ok=True)
        _extract_zip(tmp_zip, target)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Prepare release assets and package Full/Full-Environment/WithRuntime-Full."
    )
    parser.add_argument("--repo-root", default=".", help="Repository root (default: .)")
    parser.add_argument("--build-config", type=Path, help="项目构建适配文件，默认 deploy/runtime_launcher_build.py")
    parser.add_argument("--release-version", required=True, help="Release version")
    parser.add_argument("--dist-src", default="deploy/dist", help="Downloaded dist artifact directory")
    parser.add_argument("--dist-name", default="dist", help="Name of dist directory after moving to parent")
    parser.add_argument("--env-dir", default=".install", help="Offline env directory in repo root")
    args = parser.parse_args()

    repo_root = Path(args.repo_root).resolve()
    release_version = args.release_version
    project_build = load_runtime_launcher_build(
        args.build_config or repo_root / 'deploy' / 'runtime_launcher_build.py'
    )

    # token通过环境变量注入
    token = os.environ.get("GITHUB_TOKEN", "")

    dist_src = (repo_root / args.dist_src).resolve()
    if not dist_src.exists():
        raise SystemExit(f"dist-src not found: {dist_src}")

    parent_dir = repo_root.parent
    dist_dir = (parent_dir / args.dist_name).resolve()

    # 1. 先把 deploy/dist 挪到 repo 外，避免后续 git clean 把产物删掉
    if dist_dir.exists():
        shutil.rmtree(dist_dir)
    _log(f"Move dist: {dist_src} -> {dist_dir}")
    shutil.move(str(dist_src), str(dist_dir))

    # 2. 清理工作区（仅清理 repo 内），确保打包内容可控
    _log("Clean repo via git reset/clean")
    _run(["git", "reset", "--hard", "HEAD"], cwd=repo_root)
    _run(["git", "clean", "-fd"], cwd=repo_root)

    # 3. 准备 .install 离线资源
    env_dir = repo_root / args.env_dir
    env_dir.mkdir(parents=True, exist_ok=True)

    _log("Download offline uv + cpython")
    _download(
        "https://github.com/OneDragon-Anything/OneDragon-Env/releases/download/ZenlessZoneZero-OneDragon/uv-x86_64-pc-windows-msvc.zip",
        env_dir / "uv-x86_64-pc-windows-msvc.zip",
        token=token or None,
    )
    _download(
        "https://github.com/OneDragon-Anything/OneDragon-Env/releases/download/ZenlessZoneZero-OneDragon/cpython-3.11.zip",
        env_dir / "cpython-3.11.zip",
        token=token or None,
    )

    # 4. 检查是否有已签名的可执行文件，如果有则替换
    signed_dir = dist_dir / "signed"
    if signed_dir.exists():
        _log("Found signed executables, replacing...")
        for exe_name, parent in [
            ("OneDragon-Installer.exe", dist_dir),
            ("OneDragon-Launcher.exe", dist_dir),
            (RUNTIME_LAUNCHER_EXE, dist_dir / "OneDragon-RuntimeLauncher"),
        ]:
            signed = signed_dir / exe_name
            if signed.exists():
                _log(f"  Replacing {exe_name}")
                shutil.copy2(signed, parent / exe_name)

    # 5. 打包启动器
    installer_exe = dist_dir / "OneDragon-Installer.exe"
    launcher_exe = dist_dir / "OneDragon-Launcher.exe"
    runtime_launcher_dir = dist_dir / "OneDragon-RuntimeLauncher"
    runtime_launcher_exe = runtime_launcher_dir / RUNTIME_LAUNCHER_EXE

    if not installer_exe.exists():
        raise SystemExit(f"Missing {installer_exe}")
    if not launcher_exe.exists():
        raise SystemExit(f"Missing {launcher_exe}")
    if not runtime_launcher_dir.exists():
        raise SystemExit(f"Missing {runtime_launcher_dir}")
    if not runtime_launcher_exe.exists():
        raise SystemExit(f"Missing {runtime_launcher_exe}")
    _validate_runtime_launcher_dir(runtime_launcher_dir, release_version, project_build.profile)

    shutil.copy2(installer_exe, repo_root / "OneDragon-Installer.exe")
    shutil.copy2(launcher_exe, repo_root / "OneDragon-Launcher.exe")

    # 打包两个启动器（集成启动器不复制到 repo_root，避免混入 Full/Full-Environment）
    launcher_zip = dist_dir / "ZenlessZoneZero-OneDragon-Launcher.zip"
    _zip_single_file(launcher_exe, launcher_zip)

    runtime_launcher_zip = dist_dir / "ZenlessZoneZero-OneDragon-RuntimeLauncher.zip"
    _zip_dir_contents(runtime_launcher_dir, runtime_launcher_zip, root_prefix="", exclude_prefixes={f"{EXTERNAL_SOURCE_DIR}/"})

    # WithRuntime: 集成启动器 + src（首次安装用，无需 git clone）
    with_runtime_zip = dist_dir / f"ZenlessZoneZero-OneDragon-{release_version}-WithRuntime.zip"
    _log(f"Create WithRuntime zip: {with_runtime_zip}")
    _zip_dir_contents(runtime_launcher_dir, with_runtime_zip, root_prefix="")

    # 6. 下载并解压模型到 assets/models
    temp_dir = repo_root / "temp_models"
    if temp_dir.exists():
        shutil.rmtree(temp_dir)
    temp_dir.mkdir(parents=True, exist_ok=True)

    model_dir = repo_root / "assets/models"
    _download_models(model_dir, temp_dir, token=token or None)

    # 清理模型下载临时目录，只保留解压后的模型用于后续多个完整包
    shutil.rmtree(temp_dir, ignore_errors=True)

    # 7. WithRuntime-Full：复用 Full 已准备的模型，不重复下载或复制到构建目录
    with_runtime_full_zip = dist_dir / f"ZenlessZoneZero-OneDragon-{release_version}-WithRuntime-Full.zip"
    _log(f"Create WithRuntime-Full zip: {with_runtime_full_zip}")
    _zip_runtime_with_models(runtime_launcher_dir, model_dir, with_runtime_full_zip)

    # 8. Full 包清单 + 打包（在 repo_root 下打包全部内容；zip 输出在 dist_dir 以避免自包含）
    _log("Generate install manifest (Full)")
    _run([sys.executable, "tools/ci/generate_install_manifest.py"], cwd=repo_root)

    full_zip = dist_dir / f"ZenlessZoneZero-OneDragon-{release_version}-Full.zip"
    _log(f"Create Full zip: {full_zip}")
    _zip_dir_contents(repo_root, full_zip, root_prefix=f"ZenlessZoneZero-OneDragon-{release_version}-Full")

    # 9. Full-Environment：把环境包放入 .install 后重新生成清单并打包
    env_zip = dist_dir / "ZenlessZoneZero-OneDragon-Environment.zip"
    if not env_zip.exists():
        raise SystemExit(f"Missing {env_zip}")

    shutil.copy2(env_zip, env_dir / "ZenlessZoneZero-OneDragon-Environment.zip")

    _log("Generate install manifest (Full-Environment)")
    _run([sys.executable, "tools/ci/generate_install_manifest.py"], cwd=repo_root)

    full_env_zip = dist_dir / f"ZenlessZoneZero-OneDragon-{release_version}-Full-Environment.zip"
    _log(f"Create Full-Environment zip: {full_env_zip}")
    _zip_dir_contents(repo_root, full_env_zip, root_prefix=f"ZenlessZoneZero-OneDragon-{release_version}-Full-Environment")

    # 10. 复制安装器到版本化文件名
    shutil.copy2(repo_root / "OneDragon-Installer.exe", repo_root / f"ZenlessZoneZero-OneDragon-{release_version}-Installer.exe")

    # 11. 把 dist_dir 下所有 zip 移到 repo_root，供 release step 上传
    for z in dist_dir.glob("*.zip"):
        _log(f"Move zip to repo root: {z.name}")
        shutil.move(str(z), str(repo_root / z.name))

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
