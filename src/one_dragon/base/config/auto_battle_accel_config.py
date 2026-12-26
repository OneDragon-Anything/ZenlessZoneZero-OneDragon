"""自动战斗加速版本的总开关配置。

开关按机器保存在 config/auto_battle_accel.yml，由主程序和 zzz_battle_rs 插件共同读取：
- 开启（默认）：Rust 插件启用两处原生加速；主程序连携头像识别把本场已命中的头像模板放在前面，
  都不达标再做原版全量候选扫描；
- 关闭：Rust 补丁恢复原方法，连携识别恢复原版顺序。

其余实机回归过的激进改动不随加速开关启用：改动 OCR 线程上限、连携识别时间窗与
按队伍已知角色重排候选、闪光 YOLO 线程或画面/声音识别顺序，都可能改变识别时序，
导致闪避或连携切人出错。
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
