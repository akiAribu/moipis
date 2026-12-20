"""Модели данных предметной области и исполнения процессов."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


class _Unset:
    def __repr__(self) -> str:  # pragma: no cover
        return "<UNSET>"


UNSET = _Unset()


@dataclass(frozen=True)
class ParamDef:
    """Описание параметра класса."""

    id: str
    title: str
    type: str
    min: float | int | None = None
    max: float | int | None = None
    default: Any = UNSET
    ref_class: str | None = None
    quantity_min: int | None = None
    quantity_max: int | None = None
    # Новое в 3.2: строгая композиция (один узел — у одного родителя, без циклов)
    strict: bool = False


@dataclass
class DomainObject:
    id: str
    class_id: str
    values: dict[str, Any] = field(default_factory=dict)
    links: dict[str, tuple[str, ...]] = field(default_factory=dict)


@dataclass(frozen=True)
class User:
    id: str
    name: str
    roles: tuple[str, ...] = ()


@dataclass(frozen=True)
class StateDef:
    id: str
    title: str
    initial: bool = False
    final: bool = False
    roles: tuple[str, ...] = ()


@dataclass(frozen=True)
class EmitDef:
    event: str
    link: str


@dataclass(frozen=True)
class SetValue:
    """Новое в 3.2: обновление параметра объекта при срабатывании перехода."""

    param: str
    value: Any = UNSET
    from_meta: str | None = None


@dataclass(frozen=True)
class TransitionDef:
    """Переход шаблона процесса.

    Изменения относительно 3.1.2:
    - `source_link: str | None` → `source_links: tuple[str, ...]` (несколько источников)
    - добавлены `set_values` и `roles`
    """

    from_state: str
    action: str
    to_state: str
    condition: Any
    emits: tuple[EmitDef, ...] = ()
    event: str | None = None
    source_links: tuple[str, ...] = ()
    set_values: tuple[SetValue, ...] = ()
    roles: tuple[str, ...] = ()


@dataclass
class ProcessTemplate:
    id: str
    title: str
    class_id: str
    create_roles: tuple[str, ...]
    actions: dict[str, str]
    states: dict[str, StateDef]
    initial_state: str
    transitions: list[TransitionDef]
    by_key: dict[tuple[str, str], list[TransitionDef]] = field(default_factory=dict)
    by_event_key: dict[tuple[str, str], list[TransitionDef]] = field(
        default_factory=dict
    )


@dataclass
class ProcessInstance:
    object_id: str
    template_id: str
    state: str
    last_action: str | None = None


@dataclass(frozen=True)
class CommandResult:
    result: str
    reason: str | None = None
    reason_code: str | None = None
    state_before: str | None = None
    state_after: str | None = None

    @property
    def accepted(self) -> bool:
        return self.result == "accepted"

    @property
    def rejected(self) -> bool:
        return self.result == "rejected"

    @property
    def error(self) -> bool:
        return self.result == "error"


@dataclass(frozen=True)
class PendingEvent:
    event_id: str
    event: str
    source_id: str
    target_id: str
    caused_by: str


@dataclass(frozen=True)
class EventResult:
    event_id: str
    event: str
    source: str
    target: str
    state_before: str | None
    state_after: str | None
    result: str
    reason: str | None = None
    reason_code: str | None = None
    caused_by: str = ""