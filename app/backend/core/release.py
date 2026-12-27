"""2.0 发布身份与启动隔离常量。

启动只认自己的库与产物根：``schema_meta`` 里的 ``release/namespace/schema_version``
必须与环境变量 ``APP_RELEASE`` / ``APP_DATA_NAMESPACE`` / ``APP_SCHEMA_VERSION`` 一致，
不一致拒绝启动（见 ADR-0050）。
"""

import os

RELEASE = "2.0"
NAMESPACE = "atoms2"
SCHEMA_VERSION = 1


def expected_release() -> str:
    """APP_RELEASE 缺省取 2.0，显式覆盖优先。"""
    return os.environ.get("APP_RELEASE", "").strip() or RELEASE


def expected_namespace() -> str:
    """APP_DATA_NAMESPACE 缺省取 atoms2。"""
    return os.environ.get("APP_DATA_NAMESPACE", "").strip() or NAMESPACE


def expected_schema_version() -> int:
    """APP_SCHEMA_VERSION 缺省取 1；非法值失败快，避免误判为一致。"""
    raw = os.environ.get("APP_SCHEMA_VERSION", "").strip()
    if not raw:
        return SCHEMA_VERSION
    return int(raw)
