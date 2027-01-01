"""安装级使用统计选项，独立于游戏账号和一条龙实例。"""
import uuid

from one_dragon.base.config.yaml_config import YamlConfig
from one_dragon.base.config.yaml_operator import invalidate_cache


class TelemetryConfig(YamlConfig):
    def __init__(self) -> None:
        super().__init__('telemetry')
        # 外部修改可能保留相同的 mtime，下一次检查同意状态必须重新读盘。
        invalidate_cache(self.file_path)

    @property
    def enabled(self) -> bool:
        # 历史嵌套配置的默认开启值不代表用户主动选择。
        return self.get('enabled') is True

    @enabled.setter
    def enabled(self, value: bool) -> None:
        if not isinstance(self.data, dict):
            raise ValueError('使用统计配置应为映射')
        if not isinstance(value, bool):
            raise ValueError('使用统计开关应为布尔值')
        # YamlOperator.update 按相等性去重，数值 0/1 会被误判为已经保存的布尔值。
        if self.get('enabled') is not value:
            self.data['enabled'] = value
            self.save()

    def get_or_create_install_id(self) -> str:
        """只复用本地的随机 UUID，不接受主机名、旧版派生 ID 或任意文本。"""
        stored = self.get('install_id')
        if isinstance(stored, str):
            try:
                parsed = uuid.UUID(stored)
            except ValueError:
                pass
            else:
                if parsed.version == 4:
                    return str(parsed)

        install_id = str(uuid.uuid4())
        self.update('install_id', install_id)
        return install_id
