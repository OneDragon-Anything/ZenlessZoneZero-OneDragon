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

_MAX_SENDKEY_PATTERN = re.compile(r'^scx-([1-9][0-9]{0,19})-([0-9A-Za-z]{24})$')
_INVALID_KEY_MESSAGE = 'PUSH_KEY 格式无效，应为 scx-<uid>-24位base62'
_ERROR_HINTS: dict[str, str] = {
    'invalid_title': '标题不能为空',
    'invalid_body': '消息正文超过 32KB 或格式无效',
    'invalid_key': 'SendKey 无效或已删除，请检查配置',
    'host_mismatch': 'SendKey 与专属推送域名不匹配',
    'key_disabled': 'SendKey 已停用',
    'banned': '账号已被封禁',
    'rate_limited': '发送过于频繁，请稍后重试',
    'too_many_requests': '请求次数超过限制，请稍后重试',
    'forbidden': '请求被拒绝，请检查网络环境或稍后重试',
}


def parse_serverchan_max_uid(sendkey: str) -> str | None:
    """
    从 Server酱 Max SendKey 中解析用户 UID。

    Args:
        sendkey: 形如 scx-<uid>-<24位base62> 的 SendKey

    Returns:
        UID；格式不合法时返回 None
    """
    match = _MAX_SENDKEY_PATTERN.fullmatch(sendkey.strip())
    if match is None:
        return None
    return match.group(1)


def validate_serverchan_max_key(sendkey: str) -> tuple[bool, str]:
    """
    校验 Server酱 Max SendKey。

    Args:
        sendkey: SendKey

    Returns:
        tuple[bool, str]: 是否通过、错误信息
    """
    key = sendkey.strip()
    if len(key) == 0:
        return False, 'PUSH_KEY 不能为空'
    if parse_serverchan_max_uid(key) is None:
        return False, _INVALID_KEY_MESSAGE
    return True, '配置验证通过'


def _extract_error_code(payload: object) -> str | None:
    if not isinstance(payload, dict):
        return None
    for field in ('code', 'error'):
        value = payload.get(field)
        if isinstance(value, str) and value in _ERROR_HINTS:
            return value
    return None


def _error_response_message(response: requests.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        payload = None
    error_code = _extract_error_code(payload)
    if error_code is not None:
        return f'Server酱 Max 推送失败：{_ERROR_HINTS[error_code]}'
    if response.status_code == 429:
        return f'Server酱 Max 推送失败：{_ERROR_HINTS["too_many_requests"]}'
    return f'Server酱 Max 推送失败：HTTP {response.status_code}'


def send_serverchan_max(
    config: dict[str, str],
    title: str,
    content: str,
    proxies: dict[str, str | None],
) -> tuple[bool, str]:
    """
    使用 Server酱 Max 新版接口发送消息。

    Args:
        config: 配置字典，包含 PUSH_KEY 及可选的 SHORT、TAGS、NOIP
        title: 消息标题
        content: 消息内容
        proxies: requests 代理配置

    Returns:
        tuple[bool, str]: 是否成功、错误信息
    """
    sendkey = config.get('PUSH_KEY', '').strip()
    uid = parse_serverchan_max_uid(sendkey)
    if uid is None:
        if len(sendkey) == 0:
            return False, 'PUSH_KEY 不能为空'
        return False, _INVALID_KEY_MESSAGE

    url = f'https://{uid}.max.ft07.com/v1/send'
    data: dict[str, object] = {
        'title': title,
        'desp': content,
    }

    short = config.get('SHORT', '').strip()
    if short:
        data['short'] = short

    tags = config.get('TAGS', '').strip()
    if tags:
        data['tags'] = tags

    noip = config.get('NOIP', '').strip().lower()
    if noip in ('1', 'true', 'yes'):
        data['noip'] = True

    headers = {
        'Authorization': f'Bearer {sendkey}',
        'Content-Type': 'application/json',
    }
    try:
        response = requests.post(
            url,
            json=data,
            headers=headers,
            proxies=proxies,
            timeout=15,
        )
    except requests.RequestException as e:
        # 请求异常可能包含 Authorization 请求头，日志只记录异常类型。
        log.error('Server酱 Max 推送异常: %s', type(e).__name__)
        if isinstance(e, requests.Timeout):
            return False, 'Server酱 Max 推送超时，请检查网络或代理配置'
        if isinstance(e, requests.ConnectionError):
            return False, 'Server酱 Max 无法连接推送服务，请检查网络或代理配置'
        return False, 'Server酱 Max 推送请求失败'

    if not 200 <= response.status_code < 300:
        return False, _error_response_message(response)

    try:
        result = response.json()
    except ValueError:
        return False, 'Server酱 Max 响应格式异常'

    if not isinstance(result, dict):
        return False, 'Server酱 Max 响应格式异常'

    error_code = _extract_error_code(result)
    if error_code is not None:
        return False, f'Server酱 Max 推送失败：{_ERROR_HINTS[error_code]}'

    if not result.get('pushid') and not result.get('message_id'):
        return False, 'Server酱 Max 响应异常：未返回消息 ID'

    return True, '推送成功'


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
        return send_serverchan_max(
            config,
            title,
            content,
            self.get_proxy(proxy_url),
        )

    def validate_config(self, config: dict[str, str]) -> tuple[bool, str]:
        """
        验证 Server酱 Max 配置

        Args:
            config: 配置字典

        Returns:
            tuple[bool, str]: 验证是否通过、错误信息
        """
        return validate_serverchan_max_key(config.get('PUSH_KEY', ''))
