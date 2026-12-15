"""Phase 5：Reviewer 质检节点（本地结构与安全校验，不调用模型）。

Reviewer 是默认交接链的末端（Team Leader → Architect → Engineer → Reviewer）：
产物生成后做一次确定性的结构与安全检查，给出「通过 / 失败」结论，多 Agent
开启时由编排器写一条 ``stage="review"`` 的交接记录。

质检只做审计与观测，不阻断产物保存与预览，也不调用任何模型；多 Agent 关闭时
编排器不会触发本模块，既有单 Agent 路径零扫描、零写入。
"""
from typing import Any, Dict

from core import error_codes
from services import security_scan, studio_validation

#: 交接记录中的阶段标识；须与 ``agent_handoffs.stage`` 的列宽（32）兼容。
REVIEW_STAGE = "review"
#: 默认交接链上的上下游角色，与 ``services/agent_roles.py`` 保持一致。
UPSTREAM_ROLE = "engineer"
REVIEWER_ROLE = "reviewer"

_SEVERITIES = ("critical", "high", "medium", "low")


def review_artifact(html: str, *, source: str = "") -> Dict[str, Any]:
    """结构校验 + 安全扫描，返回可审计判定摘要。

    返回值不含产物 HTML 与扫描证据原文；结构不完整或存在阻断级发现即判定失败，
    错误码复用既有 ``STUDIO_ARTIFACT_INVALID``，不新增错误码。
    """
    structure_ok = True
    try:
        studio_validation.validate_artifact_html(html or "")
    except ValueError:
        structure_ok = False

    report = security_scan.scan_artifact(html or "", source=source)
    blocked = bool(report.get("blocked"))
    findings = report.get("findings") or []
    passed = structure_ok and not blocked
    return {
        "passed": passed,
        "blocked": blocked,
        "structure_ok": structure_ok,
        "counts": dict(report.get("counts") or {}),
        "findings": len(findings),
        "error_code": None if passed else error_codes.STUDIO_ARTIFACT_INVALID,
    }


def summary_payload(report: Dict[str, Any]) -> Dict[str, Any]:
    """交接记录 payload：只存判定与计数摘要，绝不写入产物 HTML 或证据。"""
    return {
        "passed": bool(report.get("passed")),
        "blocked": bool(report.get("blocked")),
        "structure_ok": bool(report.get("structure_ok")),
        "counts": {severity: int((report.get("counts") or {}).get(severity) or 0) for severity in _SEVERITIES},
        "findings": int(report.get("findings") or 0),
    }


def summary_text(report: Dict[str, Any]) -> str:
    """构建终端一行摘要（既有 ``log`` 事件文案，不新增事件类型）。"""
    counts = report.get("counts") or {}
    detail = "、".join(
        f"{severity} {int(counts.get(severity) or 0)}" for severity in _SEVERITIES
    )
    if not report.get("structure_ok"):
        return f"Reviewer 质检未通过：页面结构不完整（{detail}）。"
    if report.get("blocked"):
        return f"Reviewer 质检阻断：发现高风险问题（{detail}）。"
    return f"Reviewer 质检通过：结构与安全检查无阻断项（{detail}）。"
