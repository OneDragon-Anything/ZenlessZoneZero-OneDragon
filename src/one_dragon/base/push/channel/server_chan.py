import re

import requests
from cv2.typing import MatLike

from one_dragon.base.push.push_channel import PushChannel
from one_dragon.base.push.push_channel_config import (
    FieldTypeEnum,
    PushChannelConfigField,
)


class ServerChan(PushChannel):

    _SCX_KEY_PATTERN = re.compile(r'^scx-([1-9][0-9]{0,19})-(.+)$')
    _SCTP_KEY_PATTERN = re.compile(r'^sctp(\d+)t', re.ASCII)

    def __init__(self) -> None:
        config_schema = [
            PushChannelConfigField(
                var_suffix="PUSH_KEY",
                title="PUSH_KEY",
                icon="MESSAGE",
                field_type=FieldTypeEnum.TEXT,
                placeholder="请输入 Server酱 的 PUSH_KEY（支持 Turbo / 3 / Max）",
                required=True
            )
        ]

        PushChannel.__init__(
            self,
            channel_id='SERVERCHAN',
            channel_name='Server酱',
            config_schema=config_schema
        )

    @classmethod
    def _build_url(cls, sendkey: str) -> str:
        """
        根据 sendkey 构造 Server酱 推送接口 URL

        Args:
            sendkey: Server酱 SendKey

        Returns:
            str: 推送接口 URL

        Raises:
            ValueError: sendkey 格式无效
        """
        key = sendkey.strip()
        if not key:
            raise ValueError('PUSH_KEY 不能为空')

        # Server酱 Max（区分大小写，格式无效时直接报错，不回退到 Turbo）
        if key.startswith('scx-'):
            match = cls._SCX_KEY_PATTERN.fullmatch(key)
            if match is None:
                raise ValueError('无效的 Server酱 Max sendkey 格式')
            uid = match.group(1)
            return f'https://{uid}.max.ft07.com/{key}.send'

        # Server酱³
        if key.startswith('sctp'):
            match = cls._SCTP_KEY_PATTERN.match(key)
            if match is None:
                raise ValueError('无效的 Server酱³ sendkey 格式')
            uid = match.group(1)
            return f'https://{uid}.push.ft07.com/send/{key}.send'

        # Server酱 Turbo
        return f'https://sctapi.ftqq.com/{key}.send'

    def push(
        self,
        config: dict[str, str],
        title: str,
        content: str,
        image: MatLike | None = None,
        proxy_url: str | None = None,
    ) -> tuple[bool, str]:
        """
        推送消息到 Server酱

        Args:
            config: 配置字典，包含 PUSH_KEY
            title: 消息标题
            content: 消息内容
            image: 图片数据（Server酱暂不支持图片推送）
            proxy_url: 代理地址

        Returns:
            tuple[bool, str]: 是否成功、错误信息
        """
        sendkey = (config.get('PUSH_KEY') or '').strip()
        try:
            ok, msg = self.validate_config(config)
            if not ok:
                return False, msg

            url = self._build_url(sendkey)

            # 构建请求数据
            message_data = {
                "title": title,
                "desp": content
            }

            # 发送请求
            headers = {'Content-Type': 'application/json;charset=utf-8'}
            response = requests.post(url, json=message_data, headers=headers, timeout=10)

            if response.status_code == 200:
                result = response.json()
                if result.get('code') == 0:
                    return True, "推送成功"
                else:
                    err_detail = result.get('message') or result.get('msg') or '未知错误'
                    return False, f"Server酱推送失败: {err_detail}"
            else:
                return False, f"HTTP请求失败，状态码: {response.status_code}"

        except Exception as e:
            err_msg = str(e).replace(sendkey, '***') if sendkey else str(e)
            return False, f"Server酱推送异常: {err_msg}"

    def validate_config(self, config: dict[str, str]) -> tuple[bool, str]:
        """
        验证 Server酱配置

        Args:
            config: 配置字典

        Returns:
            tuple[bool, str]: 验证是否通过、错误信息
        """
        push_key = (config.get('PUSH_KEY') or '').strip()

        if len(push_key) == 0:
            return False, "PUSH_KEY 不能为空"

        try:
            self._build_url(push_key)
        except ValueError as e:
            return False, str(e)

        return True, "配置验证通过"
