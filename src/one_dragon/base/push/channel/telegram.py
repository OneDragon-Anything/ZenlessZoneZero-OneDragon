import re
import urllib.parse

import requests
from cv2.typing import MatLike

from one_dragon.base.push.push_channel import PushChannel
from one_dragon.base.push.push_channel_config import (
    FieldTypeEnum,
    PushChannelConfigField,
)
from one_dragon.utils.log_utils import log

_DEFAULT_API_HOST: str = 'https://api.telegram.org'
_CHAT_ID_PATTERN: re.Pattern[str] = re.compile(
    r'^(?:-?[1-9][0-9]*|@[A-Za-z0-9_]{1,64})$'
)
_THREAD_ID_PATTERN: re.Pattern[str] = re.compile(r'^[1-9][0-9]*$')
_BOT_URL_TOKEN_PATTERN: re.Pattern[str] = re.compile(r'\bbot[0-9]+:[^/\s?#]+')
_TRUE_VALUES: tuple[str, ...] = ('1', 'true', 'yes')
_FALSE_VALUES: tuple[str, ...] = ('', '0', 'false', 'no')


def _redact_token(text: str, bot_token: str) -> str:
    """脱敏文本中的 Telegram Bot Token。

    Args:
        text: 待脱敏文本
        bot_token: 当前配置的 Bot Token

    Returns:
        str: 脱敏后的文本
    """
    if not text:
        return ''

    redacted = text
    if bot_token:
        redacted = redacted.replace(bot_token, '***')
        encoded_token = urllib.parse.quote(bot_token, safe='')
        if encoded_token:
            redacted = redacted.replace(encoded_token, '***')

    # 兜底替换 URL 路径中的 bot<token> 片段，防止异常文本泄露令牌。
    return _BOT_URL_TOKEN_PATTERN.sub('bot***', redacted)


class Telegram(PushChannel):
    """Telegram 机器人推送渠道。"""

    def __init__(self) -> None:
        config_schema = [
            PushChannelConfigField(
                var_suffix='BOT_TOKEN',
                title='BOT_TOKEN',
                icon='VPN',
                field_type=FieldTypeEnum.TEXT,
                placeholder='1234567890:AAAAAA-BBBBBBBBBBBBBBBBBBBBBBBBBBB',
                required=True,
            ),
            PushChannelConfigField(
                var_suffix='USER_ID',
                title='用户 / 群组 Chat ID',
                icon='PEOPLE',
                field_type=FieldTypeEnum.TEXT,
                placeholder='如 1234567890、-1001234567890 或 @channel',
                required=True,
            ),
            PushChannelConfigField(
                var_suffix='MESSAGE_THREAD_ID',
                title='话题 ID',
                icon='CHAT',
                field_type=FieldTypeEnum.TEXT,
                placeholder='可选，开启话题的超级群组填写 message_thread_id',
            ),
            PushChannelConfigField(
                var_suffix='DISABLE_NOTIFICATION',
                title='静默推送',
                icon='MESSAGE',
                field_type=FieldTypeEnum.COMBO,
                options=['false', 'true'],
                default='false',
            ),
            PushChannelConfigField(
                var_suffix='API_HOST',
                title='API_HOST',
                icon='CLOUD',
                field_type=FieldTypeEnum.TEXT,
                placeholder='可选，默认 https://api.telegram.org',
            ),
        ]

        super().__init__(
            channel_id='TG',
            channel_name='Telegram',
            config_schema=config_schema,
        )

    def push(
        self,
        config: dict[str, str],
        title: str,
        content: str,
        image: MatLike | None = None,
        proxy_url: str | None = None,
    ) -> tuple[bool, str]:
        """推送消息到 Telegram 机器人。

        Args:
            config: 配置字典，包含 BOT_TOKEN、USER_ID 及可选话题、静默与 API 地址配置
            title: 消息标题
            content: 消息内容
            image: 图片数据（可选）
            proxy_url: 代理地址（可选）

        Returns:
            tuple[bool, str]: 是否成功与提示信息
        """
        bot_token = ''
        try:
            ok, msg = self.validate_config(config)
            if not ok:
                return False, msg

            bot_token = (config.get('BOT_TOKEN') or '').strip()
            chat_id = (config.get('USER_ID') or '').strip()
            thread_id_str = (config.get('MESSAGE_THREAD_ID') or '').strip()
            thread_id: int | None = int(thread_id_str) if thread_id_str else None
            disable_notification: bool = (
                config.get('DISABLE_NOTIFICATION') or ''
            ).strip().lower() in _TRUE_VALUES
            api_host = (config.get('API_HOST') or '').strip()
            base_url = api_host.rstrip('/') if api_host else _DEFAULT_API_HOST
            proxies = self.get_proxy(proxy_url)
            message_text = f'{title}\n{content}' if title else content

            if image is not None:
                image_bytes = self.image_to_bytes(image)
                if image_bytes is None:
                    return False, '图片处理失败'

                image_bytes.seek(0)
                data: dict[str, str] = {
                    'chat_id': chat_id,
                    'caption': message_text,
                }
                if thread_id is not None:
                    data['message_thread_id'] = str(thread_id)
                if disable_notification:
                    data['disable_notification'] = 'true'

                files = {
                    'photo': ('image.jpg', image_bytes.getvalue(), 'image/jpeg'),
                }
                response = requests.post(
                    f'{base_url}/bot{bot_token}/sendPhoto',
                    data=data,
                    files=files,
                    proxies=proxies,
                    timeout=30,
                )
            else:
                payload: dict[str, object] = {
                    'chat_id': chat_id,
                    'text': message_text,
                }
                if thread_id is not None:
                    payload['message_thread_id'] = thread_id
                if disable_notification:
                    payload['disable_notification'] = True

                response = requests.post(
                    f'{base_url}/bot{bot_token}/sendMessage',
                    json=payload,
                    proxies=proxies,
                    timeout=15,
                )

            # 非 2xx 响应也可能包含 Telegram 的 JSON description，优先提取具体原因。
            try:
                result = response.json()
            except ValueError:
                result = None

            if isinstance(result, dict):
                if response.ok and result.get('ok') is True:
                    return True, '推送成功'

                description = result.get('description')
                if isinstance(description, str) and description.strip():
                    safe_desc = _redact_token(description.strip(), bot_token)
                    error_msg = f'Telegram 推送失败: {safe_desc}'
                    log.error(error_msg)
                    return False, error_msg

            if not response.ok:
                error_msg = f'Telegram 推送失败: HTTP {response.status_code}'
                log.error(error_msg)
                return False, error_msg

            error_msg = 'Telegram 响应格式异常'
            log.error(error_msg)
            return False, error_msg

        except requests.RequestException as e:
            # 异常文本可能携带含 Bot Token 的完整 URL，日志与返回值均不输出原始异常。
            log.error('Telegram 推送请求异常: %s', type(e).__name__)
            if isinstance(e, requests.Timeout):
                return False, 'Telegram 推送超时，请检查网络或代理配置'
            if isinstance(e, requests.ConnectionError):
                return (
                    False,
                    'Telegram 无法连接服务器，请检查网络、代理或 API_HOST 配置',
                )
            return False, 'Telegram 推送请求失败'
        except Exception as e:
            log.error('Telegram 推送异常: %s', type(e).__name__)
            safe_err = _redact_token(str(e), bot_token)
            return (
                False,
                f'Telegram 推送异常: {safe_err}' if safe_err else 'Telegram 推送异常',
            )

    def validate_config(self, config: dict[str, str]) -> tuple[bool, str]:
        """验证 Telegram 配置。

        Args:
            config: 配置字典

        Returns:
            tuple[bool, str]: 验证是否通过与提示信息
        """
        bot_token = (config.get('BOT_TOKEN') or '').strip()
        if not bot_token:
            return False, 'BOT_TOKEN 不能为空'
        # Bot Token 会直接拼进 /bot<token>/ 路径，禁含空白、控制符或 URL 分隔符。
        if any(ch.isspace() or ord(ch) < 32 or ch in '/?#' for ch in bot_token):
            return False, 'BOT_TOKEN 格式无效'

        user_id = (config.get('USER_ID') or '').strip()
        if not user_id:
            return False, 'USER_ID 不能为空'
        if _CHAT_ID_PATTERN.fullmatch(user_id) is None:
            return False, 'USER_ID 格式无效，应为用户/群组数字 ID 或 @频道名'

        message_thread_id = (config.get('MESSAGE_THREAD_ID') or '').strip()
        if (
            message_thread_id
            and _THREAD_ID_PATTERN.fullmatch(message_thread_id) is None
        ):
            return False, '话题 ID 必须为正整数'

        disable_notification = (
            (config.get('DISABLE_NOTIFICATION') or '').strip().lower()
        )
        if (
            disable_notification not in _TRUE_VALUES
            and disable_notification not in _FALSE_VALUES
        ):
            return False, '静默推送配置无效'

        api_host = (config.get('API_HOST') or '').strip()
        if api_host:
            base_url = api_host.rstrip('/')
            has_invalid_chars = any(ch.isspace() or ord(ch) < 32 for ch in base_url)
            try:
                parsed = urllib.parse.urlsplit(base_url)
            except ValueError:
                return False, 'API_HOST 格式无效，需以 http:// 或 https:// 开头'
            if (
                has_invalid_chars
                or parsed.scheme not in ('http', 'https')
                or not parsed.netloc
                or parsed.query
                or parsed.fragment
            ):
                return False, 'API_HOST 格式无效，需以 http:// 或 https:// 开头'

        return True, '配置验证通过'
