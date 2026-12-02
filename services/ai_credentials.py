"""使用当前 Windows 用户的 DPAPI 保护本机 AI 凭据。"""

import base64

import win32crypt
from pywintypes import error as WindowsError


LEGACY_KEY = 'ai_api_key'
PROTECTED_KEY = 'ai_api_key_dpapi'
KEY_FIELDS = (LEGACY_KEY, PROTECTED_KEY)
CRYPTPROTECT_UI_FORBIDDEN = 1


class CredentialError(ValueError):
    pass


def protect_settings(settings):
    protected = dict(settings)
    if LEGACY_KEY not in protected:
        return protected
    key = protected.pop(LEGACY_KEY)
    if key:
        try:
            blob = win32crypt.CryptProtectData(
                key.encode('utf-8'), 'QuickReply AI', None, None, None, CRYPTPROTECT_UI_FORBIDDEN,
            )
        except (AttributeError, UnicodeError, WindowsError):
            raise CredentialError('Windows 无法加密 API Key，已取消写入。') from None
        protected[PROTECTED_KEY] = base64.b64encode(blob).decode('ascii')
    else:
        protected.pop(PROTECTED_KEY, None)
    return protected


def read_api_key(settings):
    if LEGACY_KEY in settings:
        key = settings[LEGACY_KEY]
        return key if isinstance(key, str) else ''
    token = settings.get(PROTECTED_KEY)
    if not token:
        return ''
    try:
        blob = base64.b64decode(token, validate=True)
        _, value = win32crypt.CryptUnprotectData(
            blob, None, None, None, CRYPTPROTECT_UI_FORBIDDEN,
        )
        return value.decode('utf-8')
    except (TypeError, ValueError, WindowsError):
        raise CredentialError('当前 Windows 用户无法解密 API Key，请在 AI 设置中重新填写。') from None


def strip_credentials(settings):
    return {key: value for key, value in settings.items() if key not in KEY_FIELDS}
