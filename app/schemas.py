"""Pydantic 模型：请求校验与响应结构。"""
from __future__ import annotations

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_ALIASES = 50
MAX_ALIAS_LENGTH = 80
MAX_NAME_LENGTH = 120
MAX_DEFINITION_LENGTH = 5000


def canonical_uuid(value: str | uuid.UUID | None) -> str | None:
    """把任意 UUID 写法规范成 36 位小写字符串；空值归一为 None。"""
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return str(value)
    text = str(value).strip()
    if not text:
        return None
    try:
        return str(uuid.UUID(text))
    except (ValueError, AttributeError, TypeError) as exc:
        raise ValueError("不是合法的 UUID") from exc


def normalize_aliases(values: list[str] | None) -> list[str]:
    """去空白、去空串、按大小写不敏感去重，保持输入顺序。"""
    result: list[str] = []
    seen: set[str] = set()
    for raw in values or []:
        text = str(raw).strip()
        if not text:
            continue
        if len(text) > MAX_ALIAS_LENGTH:
            raise ValueError(f"单个别名不能超过 {MAX_ALIAS_LENGTH} 个字符")
        key = text.casefold()
        if key in seen:
            continue
        seen.add(key)
        result.append(text)
    if len(result) > MAX_ALIASES:
        raise ValueError(f"别名不能超过 {MAX_ALIASES} 个")
    return result


class TagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    definition: str = Field(default="", max_length=MAX_DEFINITION_LENGTH)
    parent_id: str | None = None
    aliases: list[str] = Field(default_factory=list, max_length=MAX_ALIASES)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("name 不能为空")
        return text

    @field_validator("aliases")
    @classmethod
    def _clean_aliases(cls, value: list[str]) -> list[str]:
        return normalize_aliases(value)

    @field_validator("parent_id")
    @classmethod
    def _clean_parent(cls, value: str | None) -> str | None:
        return canonical_uuid(value)


class TagUpdate(BaseModel):
    """部分更新。未出现的字段保持原值；parent_id 显式传 null 表示解除上级。"""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=MAX_NAME_LENGTH)
    definition: str | None = Field(default=None, max_length=MAX_DEFINITION_LENGTH)
    parent_id: str | None = None
    aliases: list[str] | None = Field(default=None, max_length=MAX_ALIASES)
    expected_version: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _clean_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        text = value.strip()
        if not text:
            raise ValueError("name 不能为空")
        return text

    @field_validator("aliases")
    @classmethod
    def _clean_aliases(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else normalize_aliases(value)

    @field_validator("parent_id")
    @classmethod
    def _clean_parent(cls, value: str | None) -> str | None:
        return canonical_uuid(value)

    @model_validator(mode="after")
    def _reject_explicit_null(self) -> "TagUpdate":
        for field in ("name", "definition", "aliases"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} 不能显式传 null")
        return self


class TagView(BaseModel):
    """标签在某个版本上的快照；不带 version 时是当前版本。"""

    id: str
    org_id: str
    site_id: str
    version: int
    name: str
    definition: str
    parent_id: str | None
    aliases: list[str]
    is_current: bool
    changed_at: datetime | None
    changed_by: str | None
    created_at: datetime
    created_by: str
    updated_at: datetime
    deleted_at: datetime | None


class TagUpdateResponse(TagView):
    changed_fields: list[str] = Field(default_factory=list)


class HistoryItem(BaseModel):
    id: str
    tag_id: str
    version: int
    name: str
    definition: str
    parent_id: str | None
    aliases: list[str]
    before_name: str
    before_definition: str
    before_parent_id: str | None
    before_aliases: list[str]
    changed_fields: list[str]
    changed_at: datetime
    changed_by: str


class HistoryResponse(BaseModel):
    tag_id: str
    current_version: int
    total: int
    items: list[HistoryItem]


class DeleteResponse(BaseModel):
    id: str
    deleted_at: datetime
