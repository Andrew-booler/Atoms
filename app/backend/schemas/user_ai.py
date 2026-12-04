"""用户自选 AI 接入的请求/响应形状。"""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


def _normalize_base_url(value: str) -> str:
    url = value.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise ValueError("Base URL 必须以 http:// 或 https:// 开头")
    return url


class AIConfigCreate(BaseModel):
    #: 选项名；留空时由服务端按已有数量生成「模型N」。
    name: str = Field(default="", max_length=80)
    base_url: str = Field(min_length=1, max_length=500)
    api_key: str = Field(min_length=1, max_length=500)
    model: str = Field(min_length=1, max_length=200)

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: str) -> str:
        return _normalize_base_url(value)

    @field_validator("model")
    @classmethod
    def _validate_model(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("模型名称不能为空")
        return cleaned


class AIConfigTestRequest(BaseModel):
    """可测试尚未保存的配置；字段缺省时回退到已保存配置。"""

    config_id: Optional[int] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: Optional[str] = None

    @field_validator("base_url")
    @classmethod
    def _validate_base_url(cls, value: Optional[str]) -> Optional[str]:
        return _normalize_base_url(value) if value else None


class AIConfigItem(BaseModel):
    id: int
    name: str
    base_url: str
    model: str
    api_key_masked: str
    updated_at: Optional[datetime] = None


class AIConfigResponse(BaseModel):
    configured: bool
    configs: List[AIConfigItem] = []
    max_configs: int
    message: Optional[str] = None


class AIConfigTestResponse(BaseModel):
    ok: bool
    message: str
    status_code: Optional[int] = None
    latency_ms: Optional[int] = None
