"""AI 调用留档表的 schema 契约：字段齐全、定位与清理所需的索引存在。"""

from models.ai_call_records import AiCallRecord

_REQUIRED_COLUMNS = {
    "created_at",
    "user_id",
    "project_id",
    "build_id",
    "iteration_id",
    "stage",
    "provider",
    "model",
    "duration_ms",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "error_code",
    "input_summary",
    "input_sha256",
    "input_length",
    "output_summary",
    "output_sha256",
    "output_length",
    "tool_name",
    "tool_args_summary",
    "full_text",
    "input_full",
    "output_full",
}


def test_table_name_is_ai_call_records():
    assert AiCallRecord.__tablename__ == "ai_call_records"


def test_required_columns_exist():
    columns = set(AiCallRecord.__table__.columns.keys())
    missing = _REQUIRED_COLUMNS - columns
    assert not missing, f"留档表缺少字段：{sorted(missing)}"


def test_lookup_indexes_exist():
    indexed = {column.name for column in AiCallRecord.__table__.columns if column.index}
    assert {"created_at", "user_id", "project_id", "build_id"} <= indexed


def test_full_text_is_not_nullable_and_defaults_to_false():
    column = AiCallRecord.__table__.columns["full_text"]
    assert column.nullable is False
    assert column.default is not None and column.default.arg is False
