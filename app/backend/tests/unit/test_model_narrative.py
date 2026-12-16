"""模型说明（思考正文）采集与清洗单测：全部使用受控 provider，零真实 AI 调用。

三种受控返回（纯自然语言 / 自然语言 + 代码块 / 整页 HTML）都通过 mock 客户端
注入 ``AIHubService``，验证只有自然语言会进入消息 meta 的 narrative。
"""

import pytest

from schemas.aihub import GenTxtRequest, ChatMessage, GenTxtResponse
from services import aihub, model_narrative, studio_ai

# ==================== 受控 provider ====================


class _Message:
    def __init__(self, content: str, reasoning: str | None = None):
        self.content = content
        if reasoning is not None:
            self.reasoning_content = reasoning


class _Choice:
    def __init__(self, content: str, reasoning: str | None = None):
        self.message = _Message(content, reasoning)


class _Usage:
    prompt_tokens = 1
    completion_tokens = 1
    total_tokens = 2


class _Response:
    def __init__(self, content: str, reasoning: str | None = None):
        self.choices = [_Choice(content, reasoning)]
        self.usage = _Usage()


class _FakeClient:
    """返回一次受控 completion：正文与思考正文都由用例指定。"""

    def __init__(self, content: str, reasoning: str | None):
        self._content = content
        self._reasoning = reasoning
        self.calls = []
        self.chat = self
        self.completions = self

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        return _Response(self._content, self._reasoning)


def _provider() -> aihub.ProviderConfig:
    return aihub.ProviderConfig(
        name="aliyun",
        base_url="https://aliyun.example/v1",
        api_key="test-key",
        model="qwen3.8-flash",
        max_completion_tokens=64,
        max_concurrency=1,
        timeout=5.0,
    )


def _request() -> GenTxtRequest:
    return GenTxtRequest(
        messages=[ChatMessage(role="user", content="做个记录饮水的页面")],
        model="qwen3.8-flash",
        max_completion_tokens=64,
    )


async def _reasoning_of(content: str, reasoning: str | None) -> str | None:
    client = _FakeClient(content, reasoning)
    service = aihub.AIHubService(providers=[_provider()], client_factory=lambda p: client)
    response = await service.gentxt(_request())
    return response.reasoning


# ==================== provider 透传 ====================


async def test_gentxt_passes_through_provider_reasoning():
    """provider 返回 reasoning_content 时原样透传，正文与旧版一致。"""
    reasoning = await _reasoning_of("纯自然语言正文", "先想清楚数据结构，再决定交互。")
    assert reasoning == "先想清楚数据结构，再决定交互。"


async def test_gentxt_reasoning_is_none_without_field():
    """没有思考字段时保持 None：旧响应形状完全不变。"""
    assert await _reasoning_of("纯自然语言正文", None) is None


async def test_gentxt_reasoning_ignores_blank_value():
    """空白思考正文按「没有思考」处理，不写空字符串。"""
    assert await _reasoning_of("纯自然语言正文", "   ") is None


# ==================== 清洗：三种受控返回 ====================


def test_sanitize_keeps_pure_natural_language():
    cleaned = model_narrative.sanitize("先拆分数据，再实现列表与表单。\n交互保持克制。")
    assert cleaned["text"] == "先拆分数据，再实现列表与表单。\n交互保持克制。"
    assert cleaned["had_code"] is False
    assert cleaned["truncated"] is False


def test_sanitize_strips_code_fence_and_keeps_prose():
    cleaned = model_narrative.sanitize(
        "先搭骨架。\n```html\n<section><h1>演示</h1></section>\n```\n再补交互。"
    )
    assert "先搭骨架。" in cleaned["text"]
    assert "再补交互。" in cleaned["text"]
    assert "<section>" not in cleaned["text"]
    assert "```" not in cleaned["text"]
    assert cleaned["had_code"] is True


def test_sanitize_full_html_page_leaves_no_text():
    cleaned = model_narrative.sanitize(
        "<!DOCTYPE html>\n<html lang=\"zh-CN\"><head><style>body{}</style></head>"
        "<body><h1>演示</h1><script>console.log(1)</script></body></html>"
    )
    assert cleaned["text"] == ""
    assert cleaned["had_code"] is True


def test_sanitize_drops_json_outer_structure():
    cleaned = model_narrative.sanitize(
        '```json\n{"summary": "演示计划", "steps": [{"title": "第一步"}]}\n```'
    )
    assert cleaned["text"] == ""
    assert cleaned["had_code"] is True


def test_sanitize_keeps_prose_next_to_json():
    cleaned = model_narrative.sanitize(
        '计划分两步执行。\n{\n  "summary": "演示计划",\n  "steps": []\n}\n先实现列表。'
    )
    assert "计划分两步执行。" in cleaned["text"]
    assert "先实现列表。" in cleaned["text"]
    assert '"summary"' not in cleaned["text"]
    assert "{" not in cleaned["text"]


def test_sanitize_truncates_long_text():
    cleaned = model_narrative.sanitize("思考内容" * 400)
    assert cleaned["truncated"] is True
    assert len(cleaned["text"]) <= model_narrative.MAX_NARRATIVE_CHARS + 1
    assert cleaned["text"].endswith("…")


def test_sanitize_redacts_secrets_and_absolute_paths():
    cleaned = model_narrative.sanitize(
        "使用 sk-abcdefgh12345678 调用接口，密钥写在 C:\\Users\\demo\\secret.txt，"
        "api_key=plain-secret 不要外传。"
    )
    assert "sk-abcdefgh12345678" not in cleaned["text"]
    assert "plain-secret" not in cleaned["text"]
    assert "C:\\Users" not in cleaned["text"]
    assert "[已隐藏]" in cleaned["text"]
    assert "[路径已省略]" in cleaned["text"]


# ==================== 采集：阶段隔离与去重 ====================


def test_capture_records_only_matching_stage_and_dedupes():
    token = model_narrative.begin_stage("artifact")
    try:
        model_narrative.record("实现列表与表单。", stage="plan")
        model_narrative.record("实现列表与表单。", stage="artifact")
        model_narrative.record("实现列表与表单。", stage="artifact")
        model_narrative.record("补充键盘可达性。", stage="artifact")
        payload = model_narrative.peek()
    finally:
        model_narrative.finish_stage(token)

    assert payload is not None
    assert payload["source"] == model_narrative.SOURCE_REASONING
    assert payload["text"] == "实现列表与表单。\n\n补充键盘可达性。"
    assert payload["truncated"] is False


def test_capture_keeps_recent_entries_only():
    token = model_narrative.begin_stage("artifact")
    try:
        for index in range(model_narrative.MAX_NARRATIVE_ENTRIES + 2):
            model_narrative.record(f"第{index}次思考。")
        payload = model_narrative.peek()
    finally:
        model_narrative.finish_stage(token)

    assert payload is not None
    assert "第0次思考" not in payload["text"]
    assert "第3次思考" in payload["text"]


def test_finish_stage_clears_capture():
    token = model_narrative.begin_stage("plan")
    model_narrative.record("一次思考。")
    assert model_narrative.finish_stage(token) is not None
    assert model_narrative.peek() is None
    model_narrative.record("阶段外记录不生效。")
    assert model_narrative.peek() is None


def test_capture_ignores_code_only_reasoning():
    token = model_narrative.begin_stage("artifact")
    try:
        model_narrative.record("<html><body><div>演示</div></body></html>")
        assert model_narrative.peek() is None
    finally:
        model_narrative.finish_stage(token)


def test_record_accepts_gen_txt_response():
    token = model_narrative.begin_stage("artifact")
    try:
        model_narrative.record(GenTxtResponse(content="正文", model="m", reasoning="先设计数据"))
        payload = model_narrative.peek()
    finally:
        model_narrative.finish_stage(token)

    assert payload is not None
    assert payload["text"] == "先设计数据"


async def test_chat_turn_records_reasoning_without_touching_content():
    """生成链路只多记一条思考：正文、阶段与返回值形状都不变。"""

    class _Service:
        async def gentxt(self, request, *, timeout=None):
            return GenTxtResponse(
                content="先设计数据结构，再实现列表。",
                model="qwen3.8-flash",
                reasoning="需求里有列表与表单，先定字段再写交互。",
            )

    token = model_narrative.begin_stage("plan")
    try:
        turn = await studio_ai._chat_turn(
            _Service(),
            {"id": "qwen3.8-flash"},
            [],
            None,
            stage="plan",
            max_completion_tokens=64,
            temperature=0.2,
            request_timeout=5.0,
        )
        payload = model_narrative.peek()
    finally:
        model_narrative.finish_stage(token)

    assert turn.content == "先设计数据结构，再实现列表。"
    assert payload is not None
    assert payload["text"] == "需求里有列表与表单，先定字段再写交互。"


# ==================== 结构化字段回退 ====================


def test_from_outline_uses_model_features():
    payload = model_narrative.from_outline(
        {
            "features": [
                "记录饮水量",
                "查看当日进度",
                "撤销最后一次记录",
                "切换目标值",
                "第五项应被截断",
            ]
        }
    )
    assert payload is not None
    assert payload["source"] == model_narrative.SOURCE_OUTLINE
    assert payload["text"].startswith("本次实现：记录饮水量")
    assert "第五项应被截断" not in payload["text"]


def test_from_outline_without_features_returns_none():
    assert model_narrative.from_outline({"features": []}) is None
    assert model_narrative.from_outline(None) is None


@pytest.mark.parametrize("text", ["", "   ", None])
def test_sanitize_empty_input(text):
    cleaned = model_narrative.sanitize(text)
    assert cleaned == {"text": "", "had_code": False, "truncated": False}
