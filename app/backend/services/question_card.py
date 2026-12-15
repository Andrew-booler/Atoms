"""Phase 5 交互卡：问题卡的校验、文案与答案归一化。

只做纯数据处理：不访问数据库、不调用模型。问题卡数据来自 provider，
路由负责持久化与鉴权；答案会被拼进下一次需求，由既有计划链路继续执行。
"""
from typing import Any, Dict, List

MAX_QUESTIONS = 3
MAX_OPTIONS = 6
MAX_PROMPT_CHARS = 200
MAX_OPTION_CHARS = 80
MAX_ANSWER_CHARS = 500
MAX_ID_CHARS = 32


class QuestionPayloadError(ValueError):
    """问题卡结构不合法（provider 输出或用户答案）。"""


def normalize_questions(raw: Any) -> List[Dict[str, Any]]:
    """把 provider 输出收敛为 ``[{id,prompt,options}]``；空值返回空列表。"""
    if isinstance(raw, dict):
        raw = raw.get("questions")
    if not isinstance(raw, (list, tuple)):
        return []
    questions: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for index, item in enumerate(raw[:MAX_QUESTIONS], start=1):
        if not isinstance(item, dict):
            raise QuestionPayloadError("问题项必须是对象")
        prompt = str(item.get("prompt") or item.get("question") or "").strip()
        if not prompt:
            raise QuestionPayloadError("问题缺少描述")
        if len(prompt) > MAX_PROMPT_CHARS:
            raise QuestionPayloadError("问题描述过长")
        identifier = str(item.get("id") or f"q{index}").strip()[:MAX_ID_CHARS] or f"q{index}"
        if identifier in seen:
            raise QuestionPayloadError("问题 id 重复")
        seen.add(identifier)
        raw_options = item.get("options") or []
        if not isinstance(raw_options, (list, tuple)):
            raise QuestionPayloadError("问题选项必须是数组")
        options = [
            str(option).strip()[:MAX_OPTION_CHARS]
            for option in raw_options
            if str(option).strip()
        ][:MAX_OPTIONS]
        questions.append({"id": identifier, "prompt": prompt, "options": options})
    return questions


def question_text(questions: List[Dict[str, Any]]) -> str:
    """问题卡在对话区的可读文案（与卡片内容一致，便于刷新后回看）。"""
    return "\n".join(
        f"{index}. {question['prompt']}" for index, question in enumerate(questions, start=1)
    )


def normalize_answers(
    questions: List[Dict[str, Any]], raw: Any
) -> Dict[str, str]:
    """校验用户答案：每个问题都必须回答，且不允许未知问题 id。"""
    if not isinstance(raw, list):
        raise QuestionPayloadError("答案必须是数组")
    mapping: Dict[str, str] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise QuestionPayloadError("答案项必须是对象")
        identifier = str(item.get("id") or "").strip()
        answer = str(item.get("answer") or "").strip()
        if not identifier or not answer:
            raise QuestionPayloadError("答案缺少问题 id 或内容")
        if len(answer) > MAX_ANSWER_CHARS:
            raise QuestionPayloadError("答案过长")
        if identifier in mapping:
            raise QuestionPayloadError("同一问题重复回答")
        mapping[identifier] = answer
    required = [question["id"] for question in questions]
    missing = [identifier for identifier in required if identifier not in mapping]
    if missing:
        raise QuestionPayloadError("存在未回答的问题")
    unknown = [identifier for identifier in mapping if identifier not in required]
    if unknown:
        raise QuestionPayloadError("存在未知问题 id")
    return {identifier: mapping[identifier] for identifier in required}


def serialize_answers(
    questions: List[Dict[str, Any]], answers: Dict[str, str]
) -> List[Dict[str, str]]:
    """答案落库结构：保留问题原文，刷新后仍能还原问答对。"""
    return [
        {
            "id": question["id"],
            "prompt": question["prompt"],
            "answer": answers[question["id"]],
        }
        for question in questions
    ]


def compose_requirement(
    requirement: str, questions: List[Dict[str, Any]], answers: Dict[str, str]
) -> str:
    """把问答拼回需求文本；计划链路原样接收，不需要新的 provider 契约。"""
    lines = ["补充信息（来自问题卡）："]
    for question in questions:
        lines.append(f"- {question['prompt']}：{answers[question['id']]}")
    return f"{requirement.strip()}\n\n" + "\n".join(lines)
