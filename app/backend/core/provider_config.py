"""输出提供者按配置切换：真实模型 / 假实现，不静默退化。

``APP_PROVIDER`` 必须显式配置为 ``real`` 或 ``mock``：缺失或非法时启动失败，
调用侧也必须抛错，禁止回退到假实现（见开发规范 §2 替换原则）。

测试通过同一份配置切到 ``mock``，端点代码不判断"是否测试"。
"""

import os

from core import error_codes
from core.exceptions import AppError

PROVIDER_REAL = "real"
PROVIDER_MOCK = "mock"

_VALID_KINDS = (PROVIDER_REAL, PROVIDER_MOCK)


def resolve_provider_kind() -> str:
    """解析 APP_PROVIDER；缺失或非法抛 AppError，不做任何默认回退。"""
    raw = os.environ.get("APP_PROVIDER", "").strip().lower()
    if not raw:
        raise AppError(error_codes.PROVIDER_CONFIG_MISSING)
    if raw not in _VALID_KINDS:
        raise AppError(
            error_codes.PROVIDER_CONFIG_INVALID, details={"value": raw}
        )
    return raw


def validate_provider_config() -> str:
    """启动期校验：缺失或非法即失败，禁止静默使用假模型。"""
    return resolve_provider_kind()
