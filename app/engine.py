"""Исполнитель процессов: запуск, выбор перехода, обновление состояния, события."""

from __future__ import annotations

import uuid
from collections import deque
from typing import Iterable

from .classes import ClassRegistry
from .models import (
    CommandResult,
    DomainObject,
    EventResult,
    PendingEvent,
    ProcessInstance,
    User,
)
from .predicates import AggregateRegistry, EvalContext
from .templates import TemplateCatalog


def _new_event_id() -> str:
    return f"evt-{uuid.uuid4().hex[:10]}"


class ProcessRepository:
    """Экземпляры процессов в памяти: не более одного на объект."""

    def __init__(self) -> None:
        self._by_object: dict[str, ProcessInstance] = {}

    def get(self, object_id: str) -> ProcessInstance | None:
        return self._by_object.get(object_id)

    def add(self, instance: ProcessInstance) -> None:
        self._by_object[instance.object_id] = instance

    def all(self) -> Iterable[ProcessInstance]:
        return tuple(self._by_object.values())


class ProcessEngine:
    """Общий табличный автомат, не знающий имён конкретного варианта."""

    def __init__(
        self,
        registry: ClassRegistry,
        objects: dict[str, DomainObject],
        users: dict[str, User],
        templates: TemplateCatalog,
        aggregates: AggregateRegistry,
    ) -> None:
        self.registry = registry
        self.objects = objects
        self.users = users
        self.templates = templates
        self.aggregates = aggregates
        self.repository = ProcessRepository()
        self._pending_events: deque[PendingEvent] = deque()

    # ------------------------------------------------------------------ start
    def start(self, user_id: str, object_id: str) -> CommandResult:
        user = self.users.get(user_id)
        if user is None:
            return _rejected(
                "user_not_found",
                f"Пользователь {user_id!r} не найден",
            )

        obj = self.objects.get(object_id)
        if obj is None:
            return _rejected(
                "object_not_found",
                f"Объект {object_id!r} не найден",
            )

        template = self.templates.for_class(obj.class_id)
        if template is None:
            return _rejected(
                "template_not_found",
                f"Для класса {obj.class_id!r} нет шаблона процесса",
            )

        existing = self.repository.get(object_id)
        if existing is not None:
            return _rejected(
                "process_already_started",
                "Процесс над этим объектом уже запущен",
                existing.state,
                existing.state,
            )

        if not _has_any_role(user, template.create_roles):
            return _rejected(
                "role_not_allowed",
                f"Для запуска требуется одна из ролей: "
                f"{', '.join(template.create_roles)}",
            )

        instance = ProcessInstance(
            object_id=object_id,
            template_id=template.id,
            state=template.initial_state,
        )
        self.repository.add(instance)
        return CommandResult(
            result="accepted",
            state_before=None,
            state_after=instance.state,
        )

    # -------------------------------------------------------------------- act
    def act(
        self,
        user_id: str,
        object_id: str,
        action_id: str,
        caused_by: str | None = None,
    ) -> CommandResult:
        instance = self.repository.get(object_id)
        user = self.users.get(user_id)

        if user is None:
            state = instance.state if instance is not None else None
            return _rejected(
                "user_not_found",
                f"Пользователь {user_id!r} не найден",
                state,
                state,
            )

        obj = self.objects.get(object_id)
        if obj is None:
            return _rejected(
                "object_not_found",
                f"Объект {object_id!r} не найден",
            )

        if instance is None:
            return _rejected(
                "process_not_started",
                "Процесс над этим объектом не запущен",
            )

        state = instance.state
        template = self.templates.for_class(obj.class_id)
        if template is None:
            return _error(
                "template_not_found",
                f"Для класса {obj.class_id!r} нет шаблона процесса",
                state,
            )

        state_def = template.states.get(state)
        if state_def is None:
            return _error(
                "state_not_found",
                f"Состояние {state!r} отсутствует в шаблоне",
                state,
            )

        if state_def.final:
            return _rejected(
                "process_finished",
                "Процесс уже завершён",
                state,
                state,
            )

        candidates = template.by_key.get((state, action_id), [])
        if not candidates:
            return _rejected(
                "action_not_allowed",
                f"Действие {action_id!r} недопустимо в состоянии {state!r}",
                state,
                state,
            )

        if not _has_any_role(user, state_def.roles):
            return _rejected(
                "role_not_allowed",
                f"В состоянии {state!r} требуется одна из ролей: "
                f"{', '.join(state_def.roles) or '—'}",
                state,
                state,
            )

        context = EvalContext(
            object=obj,
            registry=self.registry,
            objects=self.objects,
            aggregates=self.aggregates,
            repository=self.repository,
        )
        matched = [
            transition
            for transition in candidates
            if transition.condition.evaluate(context)
        ]

        if not matched:
            return _rejected(
                "condition_not_met",
                "Условие перехода не выполнено",
                state,
                state,
            )

        if len(matched) > 1:
            return _error(
                "ambiguous_transition",
                "Неоднозначный переход: подходит несколько переходов",
                state,
            )

        transition = matched[0]

        # Проверяем возможность отправки событий до изменения состояния.
        for emit_def in transition.emits:
            if not obj.links.get(emit_def.link):
                return _rejected(
                    "emit_link_missing",
                    f"Связь {emit_def.link!r} для отправки события "
                    "отсутствует или пуста",
                    state,
                    state,
                )

        # Применяем переход.
        instance.state = transition.to_state
        instance.last_action = action_id

        # Ставим события в очередь.
        for emit_def in transition.emits:
            for target_id in obj.links[emit_def.link]:
                self._pending_events.append(
                    PendingEvent(
                        event_id=_new_event_id(),
                        event=emit_def.event,
                        source_id=object_id,
                        target_id=target_id,
                        caused_by=caused_by or "",
                    )
                )

        return CommandResult(
            result="accepted",
            state_before=state,
            state_after=transition.to_state,
        )

    # ---------------------------------------------------------- event draining
    def drain_events(self) -> list[EventResult]:
        """Разбирает очередь событий в порядке создания.

        Событие, порождённое получателем, добавляется в конец очереди и
        обрабатывается в этом же вызове.
        """
        results: list[EventResult] = []
        while self._pending_events:
            event = self._pending_events.popleft()
            results.append(self._process_event(event))
        return results

    def _process_event(self, event: PendingEvent) -> EventResult:
        def _reject(
            code: str,
            reason: str,
            state_before: str | None = None,
            state_after: str | None = None,
        ) -> EventResult:
            return EventResult(
                event_id=event.event_id,
                event=event.event,
                source=event.source_id,
                target=event.target_id,
                state_before=state_before,
                state_after=state_after,
                result="rejected",
                reason=reason,
                reason_code=code,
                caused_by=event.caused_by,
            )

        def _error(code: str, reason: str, state: str | None = None) -> EventResult:
            return EventResult(
                event_id=event.event_id,
                event=event.event,
                source=event.source_id,
                target=event.target_id,
                state_before=state,
                state_after=state,
                result="error",
                reason=reason,
                reason_code=code,
                caused_by=event.caused_by,
            )

        instance = self.repository.get(event.target_id)
        if instance is None:
            return _reject(
                "process_not_started",
                f"Процесс над объектом {event.target_id!r} не запущен",
            )

        target_obj = self.objects.get(event.target_id)
        if target_obj is None:
            return _error(
                "object_not_found",
                f"Объект {event.target_id!r} не найден",
                instance.state,
            )

        template = self.templates.for_class(target_obj.class_id)
        if template is None:
            return _error(
                "template_not_found",
                f"Для класса {target_obj.class_id!r} нет шаблона процесса",
                instance.state,
            )

        state = instance.state
        state_def = template.states.get(state)
        if state_def is None:
            return _error(
                "state_not_found",
                f"Состояние {state!r} отсутствует в шаблоне",
                state,
            )

        if state_def.final:
            return _reject(
                "process_finished",
                "Процесс уже завершён",
                state,
                state,
            )

        candidates = template.by_event_key.get((state, event.event), [])
        if not candidates:
            return _reject(
                "event_not_allowed",
                f"Событие {event.event!r} не обрабатывается в состоянии {state!r}",
                state,
                state,
            )

        # Проверка отправителя по связи у получателя.
        allowed: list = []
        for transition in candidates:
            link = transition.source_link or ""
            if event.source_id in target_obj.links.get(link, ()):
                allowed.append(transition)

        if not allowed:
            source_links = ", ".join(
                sorted({t.source_link for t in candidates if t.source_link})
            )
            return _reject(
                "source_not_allowed",
                f"Источник {event.source_id!r} не входит в связь ({source_links})",
                state,
                state,
            )

        context = EvalContext(
            object=target_obj,
            registry=self.registry,
            objects=self.objects,
            aggregates=self.aggregates,
            repository=self.repository,
        )
        matched = [
            transition
            for transition in allowed
            if transition.condition.evaluate(context)
        ]

        if not matched:
            return _reject(
                "condition_not_met",
                "Условие перехода по событию не выполнено",
                state,
                state,
            )

        if len(matched) > 1:
            return _error(
                "ambiguous_transition",
                "Неоднозначный переход по событию",
                state,
            )

        transition = matched[0]

        # Проверка исходящих событий этого перехода до изменения состояния.
        for emit_def in transition.emits:
            if not target_obj.links.get(emit_def.link):
                return _reject(
                    "emit_link_missing",
                    f"Связь {emit_def.link!r} для отправки события "
                    "отсутствует или пуста",
                    state,
                    state,
                )

        new_state = transition.to_state
        instance.state = new_state
        # last_action не меняем: обработка события не является действием пользователя.

        for emit_def in transition.emits:
            for next_target_id in target_obj.links[emit_def.link]:
                self._pending_events.append(
                    PendingEvent(
                        event_id=_new_event_id(),
                        event=emit_def.event,
                        source_id=event.target_id,
                        target_id=next_target_id,
                        caused_by=event.event_id,
                    )
                )

        return EventResult(
            event_id=event.event_id,
            event=event.event,
            source=event.source_id,
            target=event.target_id,
            state_before=state,
            state_after=new_state,
            result="accepted",
            caused_by=event.caused_by,
        )


def _has_any_role(user: User, required: Iterable[str]) -> bool:
    required_set = set(required)
    return bool(required_set and (set(user.roles) & required_set))


def _rejected(
    code: str,
    reason: str,
    state_before: str | None = None,
    state_after: str | None = None,
) -> CommandResult:
    return CommandResult(
        result="rejected",
        reason=reason,
        reason_code=code,
        state_before=state_before,
        state_after=state_after,
    )


def _error(
    code: str,
    reason: str,
    state: str | None = None,
) -> CommandResult:
    return CommandResult(
        result="error",
        reason=reason,
        reason_code=code,
        state_before=state,
        state_after=state,
    )