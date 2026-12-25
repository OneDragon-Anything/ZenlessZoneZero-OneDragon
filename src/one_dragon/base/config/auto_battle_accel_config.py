"""自动战斗加速版本的总开关配置。

开关按机器保存在 config/auto_battle_accel.yml，供主程序热路径与
zzz_battle_rs 插件共同读取：
- 开启（默认）：Rust 插件启用两处原生加速；主程序启用 OCR 会话的 ONNX
  线程上限（2）与连携识别的红条时间窗、候选角色裁剪；
- 关闭：Rust 补丁恢复原方法，连携两项退回原版逻辑，OCR 用回 ORT 默认线程数。

闪光 YOLO 的线程数与“画面 / 声音”的识别顺序保持原版，不随开关改变：
实测把 YOLO 限到 2 线程并让音频先跑会错过短暂的红光 / 黄光闪避窗口。
"""

from __future__ import annotations

import threading

from one_dragon.base.config.yaml_config import YamlConfig

DEFAULT_AUTO_BATTLE_ACCEL_ENABLED = True


class AutoBattleAccelConfig(YamlConfig):

    def __init__(self) -> None:
        YamlConfig.__init__(self, module_name='auto_battle_accel')

    @property
    def enabled(self) -> bool:
        value = self.get('enabled', DEFAULT_AUTO_BATTLE_ACCEL_ENABLED)
        if isinstance(value, bool):
            return value
        if isinstance(value, str):
            return value.strip().lower() in ('1', 'true', 'yes', 'on')
        return DEFAULT_AUTO_BATTLE_ACCEL_ENABLED

    @enabled.setter
    def enabled(self, new_value: bool) -> None:
        self.update('enabled', bool(new_value))


_instance: AutoBattleAccelConfig | None = None
_instance_lock = threading.Lock()


def get_auto_battle_accel_config() -> AutoBattleAccelConfig:
    global _instance
    if _instance is None:
        with _instance_lock:
            if _instance is None:
                _instance = AutoBattleAccelConfig()
    return _instance


def is_auto_battle_accel_enabled() -> bool:
    """读取总开关；配置异常时按默认开启处理，避免影响自动战斗主流程。"""
    try:
        return get_auto_battle_accel_config().enabled
    except Exception:  # noqa: BLE001
        return DEFAULT_AUTO_BATTLE_ACCEL_ENABLED
