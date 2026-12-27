"""2.0 启动自检：产物根合法性、库身份（schema_meta）与配置一致性。

只做「认自己的库与产物根」，不一致直接拒绝启动（见 ADR-0050）。
检测旧库/旧产物形状的读路径在数据库初始化时执行，见 services/database。
"""

from pathlib import Path
from typing import Optional

from core import error_codes, release
from core.exceptions import AppError
from core.workspace import resolve_artifact_root

#: 源码目录（仓库根）：产物根必须位于其外，避免把代码仓库当产物卷。
_SOURCE_ROOT = Path(__file__).resolve().parents[3]


def validate_artifact_root() -> Path:
    """解析并校验 ARTIFACT_ROOT；位于源码目录内或与源码目录重叠即拒绝启动。"""
    root = resolve_artifact_root()
    try:
        root_resolved = root.resolve()
    except OSError as exc:
        raise AppError(
            error_codes.ARTIFACT_ROOT_INVALID, details={"root": str(root)}
        ) from exc
    source = _SOURCE_ROOT.resolve()
    if root_resolved == source or source in root_resolved.parents or root_resolved in source.parents:
        raise AppError(
            error_codes.ARTIFACT_ROOT_INVALID, details={"root": str(root_resolved)}
        )
    return root


def validate_schema_meta_identity(
    *,
    release_value: Optional[str],
    namespace_value: Optional[str],
    schema_version: Optional[int],
) -> None:
    """校验 schema_meta 行与当前配置一致；不一致抛对应错误码拒绝启动。"""
    if release_value is None:
        raise AppError(error_codes.DB_SCHEMA_META_MISSING)
    if release_value != release.expected_release():
        raise AppError(
            error_codes.DB_RELEASE_MISMATCH,
            details={"expected": release.expected_release(), "actual": release_value},
        )
    if namespace_value != release.expected_namespace():
        raise AppError(
            error_codes.DB_NAMESPACE_MISMATCH,
            details={"expected": release.expected_namespace(), "actual": namespace_value},
        )
    if schema_version != release.expected_schema_version():
        raise AppError(
            error_codes.DB_SCHEMA_VERSION_MISMATCH,
            details={
                "expected": release.expected_schema_version(),
                "actual": schema_version,
            },
        )
