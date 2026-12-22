"""
Server酱 Max 推送渠道

使用新版 POST https://<uid>.max.ft07.com/v1/send 接口推送消息。
SendKey 通过 Authorization 请求头传递，避免出现在请求 URL 中。
"""

import re

import requests
from cv2.typing import MatLike

from one_dragon.base.push.push_channel import PushChannel
from one_dragon.base.push.push_channel_config import (
    FieldTypeEnum,
    PushChannelConfigField,
)
from one_dragon.utils.log_utils import log

_MAX_SENDKEY_PATTERN = re.compile(r'^scx-([1-9][0-9]{0,19})-(.+)$')


class ServerChanMax(PushChannel):

    def __init__(self) -> None:
        config_schema = [
            PushChannelConfigField(
                var_suffix="PUSH_KEY",
                title="SendKey",
                icon="MESSAGE",
                field_type=FieldTypeEnum.TEXT,
                placeholder="请输入 Server酱 Max 的 SendKey（scx- 开头）",
                required=True
            ),
            PushChannelConfigField(
                var_suffix="SHORT",
                title="通知栏摘要",
                icon="SEND",
                field_type=FieldTypeEnum.TEXT,
                placeholder="可选，通知栏显示的预览摘要"
            ),
            PushChannelConfigField(
                var_suffix="TAGS",
                title="标签",
                icon="CLOUD",
                field_type=FieldTypeEnum.TEXT,
                placeholder="可选，多个标签用 | 分隔"
            ),
            PushChannelConfigField(
                var_suffix="NOIP",
                title="隐藏来源 IP",
                icon="VPN",
                field_type=FieldTypeEnum.COMBO,
                options=["false", "true"],
                default="false"
            )
        ]

        PushChannel.__init__(
            self,
            channel_id='SERVERCHAN_MAX',
            channel_name='Server酱 Max',
            config_schema=config_schema
        )

    @staticmethod
    def _parse_uid(sendkey: str) -> str | None:
        """从 SendKey 中解析用户 UID，格式不合法时返回 None。"""
        match = _MAX_SENDKEY_PATTERN.fullmatch(sendkey.strip())
        if match is None:
            return None
        return match.group(1)

    def push(
        self,
        config: dict[str, str],
        title: str,
        content: str,
        image: MatLike | None = None,
        proxy_url: str | None = None,
    ) -> tuple[bool, str]:
        """
        推送消息到 Server酱 Max

        Args:
            config: 配置字典，包含 PUSH_KEY 及可选的 SHORT、TAGS、NOIP
            title: 消息标题
            content: 消息内容
            image: 图片数据（Server酱 Max 暂不支持直接发送图片）
            proxy_url: 代理地址

        Returns:
            tuple[bool, str]: 是否成功、错误信息
        """
        ok, msg = self.validate_config(config)
        if not ok:
            return False, msg

        try:
            sendkey = config.get('PUSH_KEY', '').strip()
            uid = self._parse_uid(sendkey)
            if uid is None:
                return False, "PUSH_KEY 格式无效，应为 scx-<uid>-<token>"

            url = f'https://{uid}.max.ft07.com/v1/send'
            data: dict[str, object] = {
                "title": title,
                "desp": content,
            }

            short = config.get('SHORT', '').strip()
            if short:
                data["short"] = short

            tags = config.get('TAGS', '').strip()
            if tags:
                data["tags"] = tags

            noip = config.get('NOIP', '').strip().lower()
            if noip in ('1', 'true', 'yes'):
                data["noip"] = True

            headers = {
                "Authorization": f"Bearer {sendkey}",
                "Content-Type": "application/json",
            }
            response = requests.post(
                url,
                json=data,
                headers=headers,
                proxies=self.get_proxy(proxy_url),
                timeout=15
            )
            response.raise_for_status()
            return True, "推送成功"

        except Exception as e:
            log.error("Server酱 Max 推送异常", exc_info=True)
            return False, f"Server酱 Max 推送异常: {str(e)}"

    def validate_config(self, config: dict[str, str]) -> tuple[bool, str]:
        """
        验证 Server酱 Max 配置

        Args:
            config: 配置字典

        Returns:
            tuple[bool, str]: 验证是否通过、错误信息
        """
        sendkey = config.get('PUSH_KEY', '').strip()

        if len(sendkey) == 0:
            return False, "PUSH_KEY 不能为空"

        if self._parse_uid(sendkey) is None:
            return False, "PUSH_KEY 格式无效，应为 scx-<uid>-<token>"

        return True, "配置验证通过"
