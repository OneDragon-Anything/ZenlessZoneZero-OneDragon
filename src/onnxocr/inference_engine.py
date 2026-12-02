import hashlib
import os
import platform
import shutil
from collections.abc import Sequence
from enum import Enum
from pathlib import Path
from typing import Any

import onnxruntime

from onnxocr.logger import get_logger

log = get_logger("inference_engine")


Provider = str | tuple[str, dict[str, Any]]


InferenceSession = onnxruntime.InferenceSession
SessionOptions = onnxruntime.SessionOptions
GraphOptimizationLevel = onnxruntime.GraphOptimizationLevel


class EP(Enum):
    CPU = "CPUExecutionProvider"
    CUDA = "CUDAExecutionProvider"
    DIRECTML = "DmlExecutionProvider"
    COREML = "CoreMLExecutionProvider"
    CANN = "CANNExecutionProvider"


DEFAULT_CPU_EP_CFG: dict[str, Any] = {}
DEFAULT_CUDA_EP_CFG: dict[str, Any] = {
    "cudnn_conv_algo_search": "DEFAULT",
    "device_id": 0,
}
DEFAULT_DML_EP_CFG: dict[str, Any] = {}
DEFAULT_COREML_EP_CFG: dict[str, Any] = {
    "ModelFormat": "MLProgram",
    "MLComputeUnits": "ALL",
    "RequireStaticInputShapes": "1",
}
DEFAULT_CANN_EP_CFG: dict[str, Any] = {}


def get_available_providers() -> list[str]:
    return onnxruntime.get_available_providers()


def get_device() -> str:
    return onnxruntime.get_device()


def is_session(value: Any) -> bool:
    return isinstance(value, InferenceSession)


def _prepare_coreml_cache_dir(model_path: str) -> Path | None:
    """按模型文件内容哈希生成 CoreML 缓存目录，并清理同名模型的旧缓存。"""
    onnx_path = Path(model_path)
    if not onnx_path.is_file():
        return None
    try:
        with onnx_path.open("rb") as f:
            model_hash = hashlib.file_digest(f, "sha256").hexdigest()[:16]
        cache_root = onnx_path.parent / "coreml_cache"
        prefix = f"{onnx_path.stem}_"
        cache_dir = cache_root / f"{prefix}{model_hash}"
        cache_dir.mkdir(parents=True, exist_ok=True)
        for old_dir in cache_root.iterdir():
            if (
                old_dir != cache_dir
                and old_dir.is_dir()
                and old_dir.name.rsplit("_", 1)[0] == onnx_path.stem
            ):
                shutil.rmtree(old_dir, ignore_errors=True)
        return cache_dir
    except OSError:
        log.warning("Failed to prepare CoreML cache dir, skipping cache: {}", onnx_path)
        return None


def build_providers(
    use_gpu: bool = False,
    gpu_id: int = 0,
    providers: Sequence[Provider] | None = None,
    model_path: str | None = None,
) -> list[Provider]:
    if providers is not None:
        return list(providers)

    if use_gpu:
        available = get_available_providers()
        if EP.CUDA.value in available:
            cuda_cfg = dict(DEFAULT_CUDA_EP_CFG)
            cuda_cfg["device_id"] = gpu_id
            return [(EP.CUDA.value, cuda_cfg), EP.CPU.value]
        elif EP.DIRECTML.value in available:
            return [EP.DIRECTML.value, EP.CPU.value]
        elif EP.COREML.value in available:
            coreml_cfg = dict(DEFAULT_COREML_EP_CFG)
            if model_path:
                cache_dir = _prepare_coreml_cache_dir(model_path)
                if cache_dir is not None:
                    coreml_cfg["ModelCacheDirectory"] = str(cache_dir)
            return [(EP.COREML.value, coreml_cfg), EP.CPU.value]
        elif EP.CANN.value in available:
            return [EP.CANN.value, EP.CPU.value]
    return [EP.CPU.value]


def build_providers_from_engine_cfg(engine_cfg: Any) -> list[Provider]:
    """Build ONNXRuntime execution providers from the common engine_cfg shape.

    RapidTable, RapidLayout and RapidDoc use slightly different vendored copies of
    an ``engine_cfg`` object. This function is the single compatibility point so
    downstream vendors only need to customize provider behavior here.
    """

    available = get_available_providers()
    providers: list[Provider] = [(EP.CPU.value, _cfg_dict(engine_cfg, "cpu_ep_cfg", DEFAULT_CPU_EP_CFG))]

    if _cfg_bool(engine_cfg, "use_cuda") and EP.CUDA.value in available:
        providers.insert(0, (EP.CUDA.value, _cfg_dict(engine_cfg, "cuda_ep_cfg", DEFAULT_CUDA_EP_CFG)))

    if _cfg_bool(engine_cfg, "use_dml") and _is_windows() and EP.DIRECTML.value in available:
        providers.insert(0, (EP.DIRECTML.value, _cfg_dict(engine_cfg, "dm_ep_cfg", DEFAULT_DML_EP_CFG)))

    if _cfg_bool(engine_cfg, "use_coreml") and _is_macos() and EP.COREML.value in available:
        providers.insert(0, (EP.COREML.value, _cfg_dict(engine_cfg, "coreml_ep_cfg", DEFAULT_COREML_EP_CFG)))

    if _cfg_bool(engine_cfg, "use_cann") and EP.CANN.value in available:
        providers.insert(0, (EP.CANN.value, _cfg_dict(engine_cfg, "cann_ep_cfg", DEFAULT_CANN_EP_CFG)))

    return providers


class ProviderConfig:
    """Compatibility wrapper used by vendored RapidAI modules."""

    def __init__(self, engine_cfg: Any):
        self.engine_cfg = engine_cfg

    def get_ep_list(self) -> list[Provider]:
        return build_providers_from_engine_cfg(self.engine_cfg)

    def verify_providers(self, session_providers: Sequence[str]) -> None:
        if not session_providers:
            raise ValueError("Session providers is empty.")


def _cfg_bool(engine_cfg: Any, key: str, default: bool = False) -> bool:
    value = _cfg_get(engine_cfg, key, default)
    return bool(value)


def _cfg_dict(engine_cfg: Any, key: str, default: dict[str, Any]) -> dict[str, Any]:
    result = dict(default)
    value = _cfg_get(engine_cfg, key, default)
    if value is not None:
        result.update(dict(value))

    prefix = f"{key}."
    if hasattr(engine_cfg, "items"):
        for cfg_key, cfg_value in engine_cfg.items():
            if isinstance(cfg_key, str) and cfg_key.startswith(prefix):
                result[cfg_key[len(prefix) :]] = cfg_value
    return result


def _cfg_get(engine_cfg: Any, key: str, default: Any = None) -> Any:
    if engine_cfg is None:
        return default
    if hasattr(engine_cfg, "get"):
        return engine_cfg.get(key, default)
    return getattr(engine_cfg, key, default)


def _is_windows() -> bool:
    return platform.system() == "Windows"


def _is_macos() -> bool:
    return platform.system() == "Darwin"


def _uses_provider(providers: Sequence[Provider], provider_name: str) -> bool:
    return any(
        (provider[0] if isinstance(provider, tuple) and len(provider) > 0 else provider) == provider_name
        for provider in providers
    )


def _default_session_options() -> SessionOptions:
    """Build a SessionOptions with graph optimization and memory pattern enabled.

    These settings provide 10-30% CPU inference speedup with no accuracy impact.
    """
    opts = SessionOptions()
    opts.graph_optimization_level = GraphOptimizationLevel.ORT_ENABLE_ALL
    opts.enable_mem_pattern = True
    # 关闭线程池自旋：ORT 默认线程空闲时忙等不睡，会持续占用 CPU 并拖慢推理
    opts.add_session_config_entry('session.intra_op.allow_spinning', '0')
    opts.add_session_config_entry('session.inter_op.allow_spinning', '0')
    return opts


def create_session(
    model_path: str,
    providers: Sequence[Provider] | None = None,
    use_gpu: bool = False,
    gpu_id: int = 0,
    sess_options: SessionOptions | None = None,
) -> InferenceSession:
    if not os.path.exists(model_path):
        raise FileNotFoundError(
            f"Model file not found: {model_path}. "
            f"Please download models first: python scripts/download_models.py"
        )
    if sess_options is None:
        sess_options = _default_session_options()
    session_providers = build_providers(
        use_gpu=use_gpu,
        gpu_id=gpu_id,
        providers=providers,
        model_path=model_path,
    )
    log.info("Creating ONNX session: {}, providers={}", model_path, session_providers)
    try:
        return InferenceSession(
            model_path,
            sess_options=sess_options,
            providers=session_providers,
        )
    except Exception as e:
        if providers is None and _uses_provider(session_providers, EP.COREML.value):
            log.warning(
                "CoreML session creation failed for {}, falling back to CPUExecutionProvider: {}",
                model_path,
                e,
            )
            try:
                return InferenceSession(
                    model_path,
                    sess_options=sess_options,
                    providers=[EP.CPU.value],
                )
            except Exception as fallback_err:
                log.error("Failed to load model on CPU fallback: {}, error: {}", model_path, fallback_err)
                raise
        log.error("Failed to load model: {}, error: {}", model_path, e)
        raise
