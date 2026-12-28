"""AI 编排层。

把「需求 → 结构化计划 → 界面结构 → 可运行产物」拆成三个可替换的步骤。
所有模型调用都在服务端通过 AIHubService 完成，前端不接触模型名与密钥；
切换档位只需修改 MODEL_PROFILES：每个档位绑定一家供应商与一个已验证免费的模型，
请求先打该家，降级时换用其它家自己的模型（模型名不跨供应商发送）。
"""

import asyncio
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional, Sequence

from core import error_codes
from core.exceptions import ProviderError
from schemas.aihub import ChatMessage, GenTxtRequest
from services import agent_tool_calling, ai_call_archive, ai_usage, model_narrative
from services.aihub import (
    AI_MAX_RETRIES,
    AIHubService,
    _backoff_seconds,
    _env_bool,
    _env_int,
    providers_for,
    stage_timeout,
)

#: 各阶段结构化输出失败时使用的错误码：(通用失败, 内容无效)。
_STAGE_ERROR_CODES: Dict[str, tuple[str, str]] = {
    "plan": (error_codes.STUDIO_PLAN_FAILED, error_codes.STUDIO_PLAN_INVALID),
    "outline": (error_codes.STUDIO_OUTLINE_FAILED, error_codes.STUDIO_OUTLINE_INVALID),
    "assertions": (
        error_codes.STUDIO_ACCEPTANCE_ASSERTION_FAILED,
        error_codes.STUDIO_ACCEPTANCE_ASSERTION_INVALID,
    ),
    "repair": (
        error_codes.STUDIO_ACCEPTANCE_REPAIR_FAILED,
        error_codes.STUDIO_ACCEPTANCE_REPAIR_INVALID,
    ),
}

logger = logging.getLogger(__name__)

DEFAULT_PROFILE = "balanced"

#: 档位 = 供应商 + 该家已实测可用的免费模型（2026-11-04 定案）。
#: 绑定语义：请求先发 ``provider``，模型名只发给这一家；该家失败后降级到其它家时
#: 换成那一家自己的模型（见 ``services.aihub.providers_for``），不跨家传模型名。
#: 三档模型均无付费版本；智谱 429 频发时快速档会先降级到百炼，仍失败才到方舟。
MODEL_PROFILES: Dict[str, Dict[str, str]] = {
    "balanced": {
        "id": "qwen3.8-flash",
        "provider": "aliyun",
        "provider_label": "阿里百炼",
        "model_label": "Qwen3.8-Flash",
        "label": "均衡",
        "hint": "阿里百炼 Qwen3.8-Flash，默认档（该家失败自动换用其它家自有模型）",
    },
    "fast": {
        "id": "glm-4.7-flash",
        "provider": "zhipu",
        "provider_label": "智谱",
        "model_label": "GLM-4.7-Flash",
        "label": "快速",
        "hint": "智谱 GLM-4.7-Flash，低延迟；智谱限流（429）时自动降级到百炼自有模型",
    },
    "quality": {
        "id": "deepseek-v4-1-flash-economy-261017",
        "provider": "ark",
        "provider_label": "火山方舟",
        "model_label": "DeepSeek-V4.1-Flash-Economy",
        "label": "深度",
        "hint": "火山方舟 DeepSeek-V4.1-Flash-Economy，长文与复杂页面更稳（失败自动降级）",
    },
}

PROMPT_SYSTEM = (
    "你是一名资深前端产品工程师，擅长把模糊的一句话需求拆解成可执行的原型开发计划。"
    "你只输出 JSON，不输出任何解释性文字。"
)

ARTIFACT_SYSTEM = """你是资深前端工程师，负责把产品需求实现成一个可以直接运行的单文件 HTML 应用。

硬性规则：
1. 只输出一个完整 HTML 文档，从 <!DOCTYPE html> 开始、到 </html> 结束；不要 Markdown 代码块，不要任何解释。
2. 禁止外部资源：不得引用 CDN、外链字体、外链图片、外部 JS/CSS。样式全部写进 <style>，脚本全部写进 <script>。
3. 用内联 SVG、CSS 渐变或 emoji 表达图形，不要使用 <img src="http...">。
4. 必须实现需求里的核心交互（表单能提交、按钮有反馈、状态会更新、数据有增减），并使用有意义的示例数据。
5. 不允许出现「TODO」「占位」「示例文字」这类未完成痕迹，不要写 tbd。
6. 语义化标签 + 响应式（≤820px 收成单列）+ 可访问性（焦点可见、对比度足够）。
7. 视觉克制：浅色底、充足留白、清晰的层级，主色只用于关键动作，不要霓虹渐变或发光卡片。
8. 输出控制在 400 行以内，代码保持可读。
9. 顶层区块必须使用稳定标记：`<!-- atoms:section id=稳定键 -->` 开始、`<!-- /atoms:section -->` 结束；同一 HTML 内 id 唯一，只使用字母、数字、下划线、短横线或中文。
"""


SECTION_PATCH_SYSTEM = """你是前端增量修改助手。只输出本次真正需要替换的区块，不要输出完整 HTML、解释或 Markdown 代码块。

硬性规则：
1. 每个区块必须用 `<!-- atoms:section id=稳定键 -->` 开始、`<!-- /atoms:section -->` 结束。
2. 只输出受影响的 add/update 区块；remove 由确定性逻辑删除，不要输出删除块。
3. 保留父产物已有视觉语言与设计令牌，不要引入外部资源。
4. 区块内部必须是合法 HTML 片段，不要包含 <html>、<head> 或 <body>。
5. 未在本次需求中要求删除的旧功能必须原样保留；父页面只读参考，不要整页重写。
"""

REPAIR_SYSTEM = """你是验收失败后的定向修复助手。只输出 JSON，不要输出完整 HTML、解释或 Markdown 代码块。

硬性规则：
1. 只允许修改指定的 <style>、<script> 或带 atoms:section 标记的 HTML 区块内部；不得改动其他块、区块标记或页面结构。
2. 只输出一个 JSON 对象：style/script 字段为 target 与 content；section 还需提供 section_key（必须与给定 key 完全一致）。
3. 修改 section 时 content 只包含标记内部的 HTML，不要包含 <!-- atoms:section --> 标记；不得新增 <style>、<script>、<link> 或整页标签。
4. content 不能包含 </style> 或 </script>，不能引入外部资源。
5. 修复必须针对失败断言描述的行为，不要顺便重写无关逻辑或样式。
6. 保持父产物已有的设计语言、变量与未受影响的功能。
"""

#: 回退整份生成时父页面进入提示词的上限；超出只送前缀并显式标注已截断。
ARTIFACT_PARENT_MAX_CHARS = 8000
#: 分节替换重试时“完整父页面”的上限，避免把父页面挤满上下文预算。
SECTION_PARENT_MAX_CHARS = 4000
#: 定向修复时当前样式/脚本块进入提示词的上限。
REPAIR_BLOCK_MAX_CHARS = 6000


def _clip(text: Optional[str], limit: int, note: str) -> str:
    """按字符上限裁剪父页面文本，并显式标注已截断。"""
    raw = (text or "").strip()
    if not raw:
        return ""
    if len(raw) <= limit:
        return raw
    return raw[:limit] + f"\n…（{note}已截断）"


def _with_role(system: str, role_instruction: Optional[str]) -> str:
    """把角色指令追加到系统提示词；未提供时原样返回，保证旧路径逐字一致。"""
    text = (role_instruction or "").strip()
    return f"{system}\n\n{text}" if text else system


def _profile(profile: Optional[str]) -> Dict[str, str]:
    key = (profile or DEFAULT_PROFILE).strip()
    return MODEL_PROFILES.get(key, MODEL_PROFILES[DEFAULT_PROFILE])


# 各阶段输出预算：可用环境变量覆盖，避免硬编码；plan/outline 保持原值，
# artifact 需要容纳完整单文件 HTML；请求总量另按思考开关换算（见 _stage_request_tokens）。
STAGE_MAX_TOKENS_DEFAULTS: Dict[str, int] = {
    "plan": 1600,
    "outline": 2200,
    "artifact": 6144,
    "assertions": 1200,
    "repair": 3072,
}


def _stage_max_tokens(stage: str) -> int:
    """阶段可见正文预算（不含思考与余量）。"""
    raw = os.environ.get(f"APP_STUDIO_{stage.upper()}_MAX_TOKENS")
    if raw and raw.strip():
        try:
            return int(raw)
        except ValueError:
            pass
    return STAGE_MAX_TOKENS_DEFAULTS[stage]


#: 请求总量余量：覆盖模型附加开销，避免正文恰好触顶。
OUTPUT_TOKEN_MARGIN = 1024
THINKING_BUDGET_DEFAULT = 2048


def _stage_request_tokens(stage: str) -> int:
    """按是否开启思考换算 max_completion_tokens 请求总量。

    开启思考 = 可见正文 + thinking_budget + 余量；关闭思考 = 可见正文 + 余量。
    仅百炼的 thinking_budget 生效，但该总量对两家供应商都安全（都包含思考）。
    """
    visible = _stage_max_tokens(stage)
    if _env_bool("APP_AI_ENABLE_THINKING", False):
        budget = _env_int("APP_STUDIO_THINKING_BUDGET", THINKING_BUDGET_DEFAULT) or THINKING_BUDGET_DEFAULT
        return visible + budget + OUTPUT_TOKEN_MARGIN
    return visible + OUTPUT_TOKEN_MARGIN


def resolve_model(profile: Optional[str] = None) -> str:
    return _profile(profile)["id"]


def resolve_provider(profile: Optional[str] = None) -> str:
    """档位绑定的供应商名（aliyun/ark/zhipu），用于诊断与前端展示。"""
    return _profile(profile).get("provider", "")


def available_models() -> List[Dict[str, str]]:
    return [
        {
            "key": key,
            "model": value["id"],
            "label": value["label"],
            "hint": value["hint"],
            "provider": value.get("provider", ""),
            "provider_label": value.get("provider_label", ""),
            "model_label": value.get("model_label", ""),
        }
        for key, value in MODEL_PROFILES.items()
    ]


def _extract_json_block(text: str) -> str:
    raw = text.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", raw, re.DOTALL)
    if fence:
        raw = fence.group(1).strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start >= 0 and end > start:
        return raw[start : end + 1]
    return raw


def sanitize_html(raw: str) -> str:
    """从模型输出中取出完整 HTML 文档。"""
    text = raw.strip()
    fence = re.search(r"```(?:html)?\s*(.*?)```", text, re.DOTALL)
    if fence:
        text = fence.group(1).strip()

    lower = text.lower()
    start = lower.find("<!doctype")
    if start < 0:
        start = lower.find("<html")
    end = lower.rfind("</html>")
    if start < 0 or end < 0:
        raise ValueError("模型输出不是完整的 HTML 文档")

    document = text[start : end + len("</html>")].strip()
    if "<body" not in document.lower():
        raise ValueError("模型输出缺少 body")
    return document


def _message_text(content: Any) -> str:
    """把 ChatMessage.content 归一成纯文本，供留档摘要使用（不改变请求本身）。"""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts = [str(getattr(item, "text", "") or "") for item in content]
        return "\n".join(part for part in parts if part)
    return str(content or "")


async def _chat_turn(
    service: Any,
    spec: Dict[str, str],
    messages: List[ChatMessage],
    tools: Optional[List[Dict[str, Any]]],
    *,
    stage: str,
    max_completion_tokens: int,
    temperature: float,
    request_timeout: float,
) -> "agent_tool_calling.ToolTurn":
    """单次模型往返（可选携带工具定义），空正文且无工具请求时退避重试。"""
    request = GenTxtRequest(
        messages=messages,
        model=spec["id"],
        max_completion_tokens=max_completion_tokens,
        temperature=temperature,
        tools=tools,
        tool_choice="auto" if tools else None,
    )
    prompt_chars = sum(len(str(getattr(message, "content", "") or "")) for message in messages)
    # 留档用的输入摘要：每次往返的提示词原文交给 ai_call_archive 现算摘要与哈希，
    # 默认不落全文（见 ADR-0055）。
    prompt_text = "\n".join(
        f"{message.role}: {_message_text(message.content)}" for message in messages
    )
    for attempt in range(AI_MAX_RETRIES + 1):
        try:
            ai_usage.ensure_budget(
                stage=stage,
                max_completion_tokens=max_completion_tokens,
                prompt_chars=prompt_chars,
            )
        except ai_usage.BudgetExceededError as exc:
            raise ProviderError(
                error_codes.STUDIO_AI_BUDGET_EXCEEDED, details=exc.details
            ) from exc
        started = time.monotonic()
        try:
            response = await service.gentxt(request, timeout=request_timeout)
        except Exception as exc:
            # 供应商失败也留档：只有错误码与输入摘要，便于按构建复核失败原因。
            ai_call_archive.record_call(
                provider=spec.get("provider"),
                model=spec.get("id"),
                duration_ms=int((time.monotonic() - started) * 1000),
                error_code=type(exc).__name__,
                input_text=prompt_text,
            )
            raise
        duration_ms = int((time.monotonic() - started) * 1000)
        # 阶段级 token 用量：模拟提供者没有 usage 时不会累加，最终为 None。
        ai_usage.record_usage(getattr(response, "usage", None))
        # 思考正文只进对话展示，不参与阶段输出与重试判定；未开启采集时为空操作。
        model_narrative.record(response, stage=stage)
        content = (response.content or "").strip()
        tool_calls = tuple(getattr(response, "tool_calls", None) or ())
        ai_call_archive.record_call(
            provider=ai_call_archive.provider_of_usage(getattr(response, "usage", None))
            or spec.get("provider"),
            model=getattr(response, "model", None) or spec.get("id"),
            duration_ms=duration_ms,
            usage=getattr(response, "usage", None),
            input_text=prompt_text,
            output_text=getattr(response, "content", None) or "",
            tool_name=",".join(str(getattr(call, "name", "")) for call in tool_calls) or None,
            tool_args="\n".join(str(getattr(call, "arguments", "") or "") for call in tool_calls)
            or None,
        )
        if content or tool_calls:
            tokens = int((getattr(response, "usage", None) or {}).get("total_tokens") or 0)
            return agent_tool_calling.ToolTurn(
                content=content, tool_calls=tool_calls, total_tokens=tokens
            )
        delay = _backoff_seconds(attempt)
        logger.warning(
            "AI 返回空响应，第 %d/%d 次退避重试，等待 %.2f 秒",
            attempt + 1, AI_MAX_RETRIES, delay,
        )
        await asyncio.sleep(delay)
    return agent_tool_calling.ToolTurn()


async def _gentxt(
    system: str,
    user: str,
    *,
    stage: str,
    profile: Optional[str] = None,
    max_completion_tokens: int,
    temperature: float = 0.6,
) -> str:
    spec = _profile(profile)
    # 档位绑定的供应商排最前；降级家各自使用自己的模型，模型名不跨家发送。
    service = AIHubService(providers=providers_for(spec.get("provider") or None, spec.get("id")))
    messages = [
        ChatMessage(role="system", content=system),
        ChatMessage(role="user", content=user),
    ]
    # 阶段级超时：artifact 默认 120s（上游实测 46–80s），plan/outline 维持 60s，
    # 避免所有阶段都长时间占用供应商并发槽位；可用 APP_AI_STAGE_<STAGE>_TIMEOUT 覆盖。
    request_timeout = stage_timeout(stage)
    runner = agent_tool_calling.current_runner()
    if runner is not None and runner.active:
        # 工具循环：请求参数增加 tools，结果回注后继续有限轮往返。
        return await runner.run(
            messages,
            lambda turns, tools: _chat_turn(
                service,
                spec,
                turns,
                tools,
                stage=stage,
                max_completion_tokens=max_completion_tokens,
                temperature=temperature,
                request_timeout=request_timeout,
            ),
            stage=stage,
        )
    # 开关关闭或无可用工具：请求体与旧版逐字一致（tools 为 None 时不写入请求）。
    return (
        await _chat_turn(
            service,
            spec,
            messages,
            None,
            stage=stage,
            max_completion_tokens=max_completion_tokens,
            temperature=temperature,
            request_timeout=request_timeout,
        )
    ).content


async def _gentxt_json(
    system: str,
    user: str,
    *,
    stage: str,
    profile: Optional[str] = None,
    max_completion_tokens: int,
    required: List[str],
    temperature: float = 0.6,
) -> Dict[str, Any]:
    failure_code, invalid_code = _STAGE_ERROR_CODES[stage]
    raw = await _gentxt(
        system,
        user,
        stage=stage,
        profile=profile,
        max_completion_tokens=max_completion_tokens,
        temperature=temperature,
    )
    payload_text = _extract_json_block(raw)
    if not payload_text.strip():
        raise ProviderError(failure_code, details={"stage": stage, "reason": "empty_response"})

    payload: Optional[Dict[str, Any]] = None
    try:
        parsed = json.loads(payload_text)
        if isinstance(parsed, dict):
            payload = parsed
    except json.JSONDecodeError:
        payload = None

    if payload is None or any(field not in payload for field in required):
        repaired = await _gentxt(
            "你只输出合法 JSON，字段齐全，不要解释。修复下面这段内容，返回合法 JSON。",
            payload_text,
            stage=stage,
            profile=profile,
            max_completion_tokens=max_completion_tokens,
            temperature=0,
        )
        try:
            parsed = json.loads(_extract_json_block(repaired))
        except json.JSONDecodeError as exc:
            raise ProviderError(
                invalid_code, details={"stage": stage, "reason": "json_parse_failed"}
            ) from exc
        if not isinstance(parsed, dict) or any(field not in parsed for field in required):
            raise ProviderError(
                invalid_code, details={"stage": stage, "reason": "missing_fields"}
            )
        payload = parsed

    return payload


def _normalize_plan(payload: Dict[str, Any]) -> Dict[str, Any]:
    steps: List[Dict[str, str]] = []
    for item in payload.get("steps") or []:
        if isinstance(item, str):
            steps.append({"title": item, "detail": ""})
        elif isinstance(item, dict):
            title = str(item.get("title") or item.get("name") or "").strip()
            if not title:
                continue
            steps.append({"title": title, "detail": str(item.get("detail") or "").strip()})

    files: List[Dict[str, str]] = []
    for item in payload.get("files") or []:
        if isinstance(item, str):
            files.append({"path": item, "purpose": ""})
        elif isinstance(item, dict):
            path = str(item.get("path") or item.get("name") or "").strip()
            if not path:
                continue
            files.append({"path": path, "purpose": str(item.get("purpose") or "").strip()})

    stack = [str(item).strip() for item in (payload.get("stack") or []) if str(item).strip()]

    return {
        "summary": str(payload.get("summary") or "").strip() or "根据需求生成可运行原型",
        "stack": stack[:6],
        "steps": steps[:8] or [{"title": "生成可运行原型", "detail": ""}],
        "files": files[:8],
    }


def _normalize_outline(payload: Dict[str, Any]) -> Dict[str, Any]:
    sections: List[Dict[str, Any]] = []
    for item in payload.get("sections") or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or item.get("title") or "").strip()
        if not name:
            continue
        blocks = [str(block).strip() for block in (item.get("blocks") or []) if str(block).strip()]
        section = {"name": name, "blocks": blocks[:6]}
        key = str(item.get("key") or "").strip()
        if key:
            section["key"] = key
        sections.append(section)

    seed_data = [str(item).strip() for item in (payload.get("seed_data") or []) if str(item).strip()]
    interactions = [
        str(item).strip() for item in (payload.get("interactions") or []) if str(item).strip()
    ]
    features = [str(item).strip() for item in (payload.get("features") or []) if str(item).strip()]

    contract = payload.get("contract")
    return {
        "title": str(payload.get("title") or "Prototype").strip(),
        "sections": sections[:8],
        "features": features[:12],
        "interactions": interactions[:8],
        "seed_data": seed_data[:10],
        "contract": contract if isinstance(contract, dict) else None,
    }


async def generate_plan(
    requirement: str,
    *,
    project_name: str,
    context: str = "",
    profile: Optional[str] = None,
    project_context: Optional[str] = None,
    change_context: Optional[str] = None,
    role_instruction: Optional[str] = None,
) -> Dict[str, Any]:
    project_block = ""
    if project_context and not change_context:
        project_block = f"\n项目长期上下文（工作区说明与知识，只读参考）：\n{project_context}\n"
    change_block = ""
    if change_context:
        change_block = f"\n分层上下文（L0–L3，已按预算裁剪）：\n{change_context}\n"
    user = f"""把下面这条需求拆解成可执行的单文件原型开发计划。

项目名：{project_name}
需求：{requirement}
已有上下文：{context or "无，这是第一个版本"}
{change_block}
{project_block}

返回 JSON，字段：
- summary: 一句话说明这次要交付什么（中文，≤40 字）
- stack: 实现要点的短标签数组（2-4 个）
- steps: 数组，元素为 {{"title": 步骤名（≤12 字）, "detail": 该步骤具体做什么（≤40 字）}}
- files: 数组，元素为 {{"path": 计划产出的文件路径, "purpose": 该文件职责（≤24 字）}}

要求：steps 为 3-5 个，必须是实现该需求真正需要的步骤，不要写“需求分析”这种空话。"""
    payload = await _gentxt_json(
        _with_role(PROMPT_SYSTEM, role_instruction),
        user, stage="plan", profile=profile,
        max_completion_tokens=_stage_request_tokens("plan"), required=["summary", "steps"],
    )
    return _normalize_plan(payload)


async def generate_questions(
    requirement: str,
    *,
    profile: Optional[str] = None,
    role_instruction: Optional[str] = None,
) -> Dict[str, Any]:
    """问题卡：让模型判断需求是否缺少必要信息，最多提出 3 个澄清问题。"""
    user = f"""判断下面这条原型需求是否缺少必要信息。

需求：{requirement}

返回 JSON，字段：
- questions: 数组，元素为 {{"id": 短英文标识, "prompt": 中文问题（≤60 字）, "options": 可选项数组（没有则空数组）}}

要求：最多 3 个问题；只问真正影响实现且需求未说明的信息；信息足够时返回空数组。"""
    return await _gentxt_json(
        _with_role(PROMPT_SYSTEM, role_instruction),
        user,
        stage="plan",
        profile=profile,
        max_completion_tokens=_stage_request_tokens("plan"),
        required=[],
    )


async def generate_outline(
    requirement: str,
    plan: Dict[str, Any],
    *,
    profile: Optional[str] = None,
    tools_context: Optional[str] = None,
    project_context: Optional[str] = None,
    change_context: Optional[str] = None,
    artifact_contract: Optional[Dict[str, Any]] = None,
    role_instruction: Optional[str] = None,
) -> Dict[str, Any]:
    tools_block = ""
    if tools_context and not change_context:
        tools_block = f"\n可用项目上下文（只读工具提供）：{tools_context}\n"
    project_block = ""
    if project_context and not change_context:
        project_block = f"\n项目长期上下文（工作区说明与知识，只读参考）：\n{project_context}\n"
    change_block = ""
    if change_context:
        change_block = f"\n分层上下文（L0–L3，已按预算裁剪）：\n{change_context}\n"
    contract_block = ""
    if artifact_contract:
        contract_block = (
            "\n产物契约（只读；initial_state 是运行时初始值，"
            "display_samples 仅展示且 runtime=false，不得写入运行状态）：\n"
            + json.dumps(artifact_contract, ensure_ascii=False)[:2400]
            + "\n"
        )
    user = f"""根据需求和计划，设计这个原型的界面结构与示例数据。

需求：{requirement}
计划摘要：{plan.get("summary", "")}
计划步骤：{json.dumps(plan.get("steps", []), ensure_ascii=False)}
{contract_block}
{change_block}
{tools_block}
{project_block}

返回 JSON，字段：
- title: 产品内显示的应用名（≤14 字）
- sections: 数组，元素为 {{"name": 区块名, "blocks": [该区块包含的具体内容元素，2-5 个]}}
- features: 数组，列出这个版本必须具备的用户功能（每项一句短句，3-8 个）
- interactions: 数组，列出必须真正可用的交互（如“新增一条记录后列表立即更新”）
- seed_data: 数组，3-8 条可直接展示的真实示例数据文案
- contract: 原样回传输入契约；不得修改 initial_state 与 display_samples 的 runtime 标记

要求：sections 为 3-5 个；内容要具体，能直接写成界面，不要抽象占位。"""
    payload = await _gentxt_json(
        _with_role(PROMPT_SYSTEM, role_instruction),
        user, stage="outline", profile=profile,
        max_completion_tokens=_stage_request_tokens("outline"), required=["title", "sections"],
    )
    return _normalize_outline(payload)


async def generate_assertions(
    requirement: str,
    *,
    revision_note: str = "",
    parent_features: Optional[Sequence[str]] = None,
    outline: Optional[Dict[str, Any]] = None,
    profile: Optional[str] = None,
    role_instruction: Optional[str] = None,
) -> Any:
    """模型补全验收断言：输入修改意见与父功能/Outline，输出最多 5 条原始断言。

    只负责产出原始 JSON；闭集原语、来源可追溯与数量上限由
    ``services.acceptance_assertions.normalize_model_assertions`` 校验。
    """
    source_lines = [str(item).strip() for item in (parent_features or []) if str(item).strip()]
    if isinstance(outline, dict):
        if outline.get("title"):
            source_lines.append(str(outline["title"]))
        for section in outline.get("sections") or []:
            if isinstance(section, dict):
                if section.get("name"):
                    source_lines.append(str(section["name"]))
                source_lines.extend(str(item) for item in section.get("blocks") or [] if item)
        source_lines.extend(str(item) for item in outline.get("features") or [] if item)
        source_lines.extend(str(item) for item in outline.get("interactions") or [] if item)
    source_block = "\n".join(dict.fromkeys(source_lines))[:2000] or "（无父版本功能清单）"

    user = f"""根据修改意见和父版本功能清单，为本次改动设计 1–5 条可在浏览器里执行的行为断言。

修改意见：{revision_note or requirement}
原始需求：{requirement}
父版本功能/界面来源（source_quote 必须逐字取自这里）：
{source_block}

返回 JSON，字段：
- assertions: 数组，最多 5 条，每条包含：
  - id: 小写字母/数字/下划线，全局唯一
  - source_quote: 必须逐字出现在上面“父版本功能/界面来源”中，用于追溯
  - primitive: 只能是 initial_state / count / text_value / attribute / post_interaction / geometry / persistence / no_errors
  - target: CSS 选择器（如 #score、.tile）
  - expectation: {{"steps": [...], "reload": false, "checks": [...]}}
    - steps 可选，最多 8 个；元素为 {{"type": "click"|"key"|"wait", "selector"|"key"|"millis"}}
    - checks 至少 1 个、最多 5 个；元素为 {{"kind": "count"|"text"|"number"|"attribute"|"geometry"|"no_errors", "selector": "...", "equals"|"minimum"|"maximum"|"attribute"|"container"|"relation": ...}}
  - 判定必须与 primitive 兼容：count→count；text_value→text/number；attribute→attribute；geometry→geometry；no_errors→no_errors。

要求：只写能从页面 DOM 直接验证的断言；不写视觉像素对比；不要输出解释或代码块。"""
    payload = await _gentxt_json(
        _with_role(PROMPT_SYSTEM, role_instruction),
        user,
        stage="assertions",
        profile=profile,
        max_completion_tokens=_stage_request_tokens("assertions"),
        required=["assertions"],
    )
    return payload.get("assertions") if isinstance(payload, dict) else []


async def generate_outline_patch(
    requirement: str,
    parent_outline: Dict[str, Any],
    *,
    revision_note: str = "",
    profile: Optional[str] = None,
    change_context: Optional[str] = None,
    strict_keys: bool = False,
    failure_reason: str = "",
    role_instruction: Optional[str] = None,
) -> Dict[str, Any]:
    """基于父 Outline 生成 add/update/remove 操作，而不是重写整份 Outline。

    ``strict_keys`` 只在第一次补丁校验失败后的重试中启用：把父 Outline 的完整
    key 列表逐字送进提示词，避免模型继续用名称或臆造 key 导致同一个错误。
    """
    change_block = ""
    if change_context:
        change_block = f"\n分层上下文（L0–L3，已按预算裁剪）：\n{change_context}\n"
    strict_block = ""
    if strict_keys:
        from services import artifact_patching

        parent_keys = [
            section["key"]
            for section in artifact_patching.ensure_outline_keys(parent_outline)["sections"]
        ]
        strict_block = (
            "\n上一次补丁未通过校验："
            f"{failure_reason or 'key 校验失败'}\n"
            "父 Outline 的全部合法 key（update/remove 必须逐字复用其中之一，"
            "不得翻译、改写或臆造）：\n"
            f"{json.dumps(parent_keys, ensure_ascii=False)}\n"
        )
    user = f"""根据本次修改意见，对父 Outline 输出最小增量操作。

本次需求：{requirement}
修改意见：{revision_note or requirement}
父 Outline：{json.dumps(parent_outline, ensure_ascii=False)}
{change_block}{strict_block}
返回 JSON，字段：
- operations: 数组，元素为 {{"op":"add|update|remove","key":"稳定键","section":{{"name":"区块名","blocks":[...]}},"reason":"原因"}}
- update/add 的 section 必须完整；remove 不返回 section
- key 必须逐字等于父 Outline 中对应区块的 key；add 使用新 key
- 只有本次需求明确要求删除某个区块时，才允许 remove

不要输出完整 Outline，只输出操作。"""
    return await _gentxt_json(
        _with_role(PROMPT_SYSTEM, role_instruction),
        user,
        stage="outline",
        profile=profile,
        max_completion_tokens=_stage_request_tokens("outline"),
        required=["operations"],
    )


async def generate_section_patch(
    requirement: str,
    plan: Dict[str, Any],
    outline: Dict[str, Any],
    operations: List[Dict[str, Any]],
    affected_html: str,
    design_tokens: str,
    *,
    profile: Optional[str] = None,
    change_context: Optional[str] = None,
    parent_html: Optional[str] = None,
    role_instruction: Optional[str] = None,
) -> str:
    """只为受影响分节生成替换块，输出由确定性逻辑应用到父 HTML。

    ``parent_html`` 只在“分节失败后带完整旧页重试”时传入：模型仍被要求只输出
    目标区块，完整父页面仅作为只读参考，用于保持视觉与未受影响区块一致。
    """
    change_block = ""
    if change_context:
        change_block = f"\n分层上下文（L0–L3，已按预算裁剪）：\n{change_context}\n"
    parent_block = ""
    clipped_parent = _clip(parent_html, SECTION_PARENT_MAX_CHARS, "完整父页面")
    if clipped_parent:
        parent_block = (
            "\n完整父页面（只读参考：保持视觉与未受影响区块一致；"
            "仍然只输出本次需要替换的区块，不要整页重写）：\n"
            f"{clipped_parent}\n"
        )
    user = f"""只修改下面这些受影响的顶层区块，输出带 atoms:section 标记的替换块。

需求：{requirement}
计划摘要：{plan.get("summary", "")}
当前 Outline：{json.dumps(outline, ensure_ascii=False)}
受影响操作：{json.dumps(operations, ensure_ascii=False)}
父产物中受影响区块：
{affected_html}
必要设计令牌：
{design_tokens or "无，沿用父产物现有样式"}
{parent_block}{change_block}

只输出 add/update 区块，每个区块使用父 Outline 的 key 作为标记 id。"""
    return await _gentxt(
        _with_role(SECTION_PATCH_SYSTEM, role_instruction),
        user,
        stage="artifact",
        profile=profile,
        max_completion_tokens=_stage_request_tokens("artifact"),
        temperature=0.3,
    )


async def generate_repair_patch(
    requirement: str,
    *,
    target: str,
    failed: List[Dict[str, Any]],
    parent_block: str,
    revision_note: str = "",
    allowed_scope: str = "",
    plan_reason: str = "",
    selectors: Optional[List[str]] = None,
    section_key: str = "",
    block_index: Optional[int] = None,
    block_id: str = "",
    profile: Optional[str] = None,
    role_instruction: Optional[str] = None,
) -> Dict[str, Any]:
    """验收失败后的定向修复：只根据失败证据与目标块生成替换内容。

    不注入完整 HTML 或截图；返回原始 JSON，由
    ``services.acceptance_repair.parse_patch`` 做目标、范围、长度与逃逸校验。
    section 目标必须回传完全一致的 ``section_key``。
    """
    failed_lines = []
    for item in failed or []:
        if not isinstance(item, dict):
            continue
        failed_lines.append(
            "- [{}] 选择器 {}：期望 {}，实际 {}，错误 {}".format(
                item.get("id") or "未记录",
                item.get("selector") or "未记录",
                _repair_value(item.get("expected")),
                _repair_value(item.get("actual")),
                item.get("error") or "未记录",
            )
        )
        if len(failed_lines) >= 5:
            break
    if target == "style":
        block_name = "<style>"
        block_note = "目标样式块在当前产物中的唯一索引为 {}；只输出 CSS 内部文本。".format(
            block_index if block_index is not None else 0
        )
        schema = '{"target": "style", "content": "替换后的 <style> 内部内容"}'
    elif target == "script":
        block_name = "<script>"
        block_note = "目标脚本块在当前产物中的唯一索引为 {}；只输出 JS 内部文本。".format(
            block_index if block_index is not None else 0
        )
        schema = '{"target": "script", "content": "替换后的 <script> 内部内容"}'
    else:
        block_name = f"HTML 区块 {section_key}"
        block_note = (
            f"目标区块的稳定 key 为 {section_key}（索引 {block_index if block_index is not None else 0}）；"
            "只输出标记内部的 HTML，不要包含 atoms:section 标记。"
        )
        schema = (
            '{"target": "section", "section_key": "'
            + section_key
            + '", "content": "替换后的区块内部 HTML"}'
        )
    block_id_line = f"\n目标块稳定标记 id：{block_id}" if block_id else ""
    user = f"""本次改动没有通过行为验收。请只修复下面目标块的内容。

原始需求：{requirement}
修改意见：{revision_note or requirement}
修复计划：目标 {block_name}；原因 {plan_reason or "验收失败"}；选择器 {", ".join(selectors or []) or "未记录"}
允许修改范围：{allowed_scope or f"只允许修改 {block_name} 内部内容"}
{block_note}{block_id_line}
失败断言证据：
{chr(10).join(failed_lines) or "（未记录失败断言）"}

当前目标块内容（只读参考，输出时替换它）：
```{target}
{_clip(parent_block, REPAIR_BLOCK_MAX_CHARS, "目标块")}
```

返回 JSON：{schema}。
只输出这个 JSON 对象。"""
    required = ["target", "content"] + (["section_key"] if target == "section" else [])
    payload = await _gentxt_json(
        _with_role(REPAIR_SYSTEM, role_instruction),
        user,
        stage="repair",
        profile=profile,
        max_completion_tokens=_stage_request_tokens("repair"),
        required=required,
        temperature=0.2,
    )
    return payload


def _repair_value(value: Any) -> str:
    if value is None:
        return "未记录"
    if isinstance(value, str):
        return value[:160]
    return json.dumps(value, ensure_ascii=False)[:160]


async def generate_artifact(
    requirement: str,
    plan: Dict[str, Any],
    outline: Dict[str, Any],
    *,
    profile: Optional[str] = None,
    context: Optional[str] = None,
    tools_context: Optional[str] = None,
    project_context: Optional[str] = None,
    change_context: Optional[str] = None,
    artifact_contract: Optional[Dict[str, Any]] = None,
    role_instruction: Optional[str] = None,
) -> str:
    context_block = ""
    if context and not change_context:
        context_block = (
            "\n需要在其基础上修改的现有 HTML（保持单文件、无外部依赖）：\n"
            f"{context}\n"
        )
    elif context:
        # 分层上下文只带相关分节；整份回退生成时父页面本身必须进入提示词，
        # 否则模型看不到旧页面结构，会把修改做成整页重写。
        context_block = (
            "\n父版本完整 HTML（只读参考：保持其中未被要求删除的功能、数据与视觉；"
            "本次只改需求涉及的部分）：\n"
            f"{_clip(context, ARTIFACT_PARENT_MAX_CHARS, '父版本 HTML')}\n"
        )
    tools_block = ""
    if tools_context and not change_context:
        tools_block = f"\n可用项目上下文（只读工具提供）：{tools_context}\n"
    project_block = ""
    if project_context and not change_context:
        project_block = f"\n项目长期上下文（工作区说明与知识，只读参考）：\n{project_context}\n"
    change_block = ""
    if change_context:
        change_block = f"\n分层上下文（L0–L3，已按预算裁剪）：\n{change_context}\n"
    section_keys = [
        {
            "key": str(section.get("key") or section.get("name") or f"section-{index}"),
            "name": str(section.get("name") or ""),
        }
        for index, section in enumerate(outline.get("sections") or [], start=1)
        if isinstance(section, dict)
    ]
    if artifact_contract:
        initial_block = json.dumps(
            artifact_contract.get("initial_state", []), ensure_ascii=False
        )
        sample_block = json.dumps(
            artifact_contract.get("display_samples", []), ensure_ascii=False
        )
        selector_block = json.dumps(
            artifact_contract.get("selectors", []), ensure_ascii=False
        )
        invariant_block = json.dumps(
            artifact_contract.get("invariants", []), ensure_ascii=False
        )
        contract_block = f"""
运行初始状态（唯一来源，所有运行时初值必须来自这里）：{initial_block}
展示样例（不得写入运行状态；每项 runtime 必须为 false，只能用于静态占位、说明或演示面板）：{sample_block}
验收选择器（页面必须提供这些选择器，供验收定位）：{selector_block}
核心不变量（不得违反）：{invariant_block}
"""
    else:
        contract_block = f"示例数据：{json.dumps(outline.get('seed_data', []), ensure_ascii=False)}\n"
    user = f"""实现下面这个原型，输出完整的单文件 HTML 应用。

需求：{requirement}
计划摘要：{plan.get("summary", "")}
应用名：{outline.get("title", "Prototype")}
界面结构：{json.dumps(outline.get("sections", []), ensure_ascii=False)}
区块标记 key（标记 id 必须逐字使用这些 key）：{json.dumps(section_keys, ensure_ascii=False)}
必须可用的交互：{json.dumps(outline.get("interactions", []), ensure_ascii=False)}
{contract_block}{change_block}
{tools_block}
{project_block}
{context_block}
界面语言与需求语言保持一致。现在直接输出 HTML。"""

    raw = await _gentxt(
        _with_role(ARTIFACT_SYSTEM, role_instruction),
        user,
        stage="artifact",
        profile=profile,
        max_completion_tokens=_stage_request_tokens("artifact"),
        temperature=0.7,
    )
    try:
        return sanitize_html(raw)
    except ValueError:
        repaired = await _gentxt(
            _with_role(ARTIFACT_SYSTEM, role_instruction),
            "上一次输出不是完整 HTML。请重新输出完整文档，从 <!DOCTYPE html> 开始、到 </html> 结束，只输出 HTML。\n\n需求："
            + requirement,
            stage="artifact",
            profile=profile,
            max_completion_tokens=_stage_request_tokens("artifact"),
            temperature=0.4,
        )
        try:
            return sanitize_html(repaired)
        except ValueError as exc:
            raise ProviderError(
                error_codes.STUDIO_ARTIFACT_INVALID,
                details={"stage": "artifact", "reason": "invalid_html"},
            ) from exc


async def generate_feature_removal_confirmation(
    requirement: str,
    removed: List[Dict[str, Any]],
    retained: List[str],
    *,
    profile: Optional[str] = None,
) -> Dict[str, Any]:
    """功能契约疑似静默移除时的小模型确认；只送功能文案，不送完整 HTML。"""
    from services.feature_contract import confirm_payload

    system, user = confirm_payload(requirement, removed, retained)
    payload = await _gentxt_json(
        system,
        user,
        stage="outline",
        profile=profile,
        max_completion_tokens=768,
        required=["removal_intended"],
        temperature=0,
    )
    return {
        "removal_intended": bool(payload.get("removal_intended")),
        "reason": str(payload.get("reason") or "").strip(),
        "model": resolve_model(profile),
    }
