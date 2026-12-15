"""Phase 5：Reviewer 质检纯函数（结构校验 + 安全扫描）单元测试。"""
import json

from core import error_codes
from services import reviewer_gate

_VALID_HTML = (
    "<!DOCTYPE html><html><head><title>t</title></head>"
    "<body><h1>你好</h1></body></html>"
)
_BLOCKED_HTML = (
    "<!DOCTYPE html><html><body>"
    '<script src="https://cdn.example.com/app.js"></script>'
    "</body></html>"
)


def test_valid_artifact_passes_with_counts():
    report = reviewer_gate.review_artifact(_VALID_HTML, source="artifact")

    assert report["passed"] is True
    assert report["blocked"] is False
    assert report["structure_ok"] is True
    assert report["error_code"] is None
    # 缺 CSP 属中危提示，不构成阻断。
    assert report["counts"]["medium"] >= 1
    assert report["counts"]["high"] == 0


def test_incomplete_structure_fails_with_existing_error_code():
    report = reviewer_gate.review_artifact("<div>缺少文档结构</div>")

    assert report["passed"] is False
    assert report["structure_ok"] is False
    assert report["error_code"] == error_codes.STUDIO_ARTIFACT_INVALID


def test_blocking_finding_fails_and_counts_high():
    report = reviewer_gate.review_artifact(_BLOCKED_HTML, source="change")

    assert report["structure_ok"] is True
    assert report["blocked"] is True
    assert report["passed"] is False
    assert report["counts"]["high"] >= 1
    assert report["error_code"] == error_codes.STUDIO_ARTIFACT_INVALID


def test_summary_payload_excludes_html_and_evidence():
    payload = reviewer_gate.summary_payload(
        reviewer_gate.review_artifact(_BLOCKED_HTML)
    )
    serialized = json.dumps(payload, ensure_ascii=False)

    assert set(payload) == {"passed", "blocked", "structure_ok", "counts", "findings"}
    assert "<script" not in serialized
    assert "cdn.example.com" not in serialized


def test_summary_text_covers_three_outcomes():
    passed = reviewer_gate.summary_text(reviewer_gate.review_artifact(_VALID_HTML))
    invalid = reviewer_gate.summary_text(reviewer_gate.review_artifact("<div>x</div>"))
    blocked = reviewer_gate.summary_text(reviewer_gate.review_artifact(_BLOCKED_HTML))

    assert passed.startswith("Reviewer 质检通过")
    assert invalid.startswith("Reviewer 质检未通过")
    assert blocked.startswith("Reviewer 质检阻断")
