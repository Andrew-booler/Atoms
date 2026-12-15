"""用户级工具开关的请求/响应形状。"""
from typing import List, Optional

from pydantic import BaseModel, Field


class UserToolItem(BaseModel):
    """一个可开关工具：本阶段只包含只读内置工具。"""

    key: str
    name: str
    description: str
    operation: str
    project_scoped: bool
    enabled: bool


class UserToolSettingsResponse(BaseModel):
    framework_enabled: bool
    tools: List[UserToolItem] = []
    message: Optional[str] = None


class UserToolToggle(BaseModel):
    key: str = Field(min_length=1, max_length=64)
    enabled: bool


class UserToolSettingsUpdate(BaseModel):
    tools: List[UserToolToggle] = Field(min_length=1, max_length=50)
