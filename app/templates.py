"""Загрузка шаблонов процессов и каталог шаблонов."""

from __future__ import annotations

from typing import Any

from .classes import ClassRegistry
from .errors import ConfigError
from .expressions import Expression, compile_condition
from .models import EmitDef, ProcessTemplate, SetValue, StateDef, TransitionDef, UNSET
from .predicates import AggregateRegistry, Predicate

_ALLOWED_OPS = {"filled", "=", "!=", "<", "<=", ">", ">=", "in_range", "class", "links_empty"}
_NUMERIC_OPS = {"<", "<=", ">", ">="}
_PROCESS_OPS = {"=", "!="}
_PROCESS_FIELDS = {"state", "last_action"}


class TemplateCatalog:
    """Хранит шаблоны и находит их по классу с учётом наследования (новое в 3.2)."""

    def __init__(
        self,
        templates: list[ProcessTemplate],
        registry: ClassRegistry,
    ):
        self._by_class: dict[str, ProcessTemplate] = {}
        for template in templates:
            if template.class_id in self._by_class:
                raise ConfigError(
                    f"Для класса {template.class_id!r} описано более одного шаблона"
                )
            self._by_class[template.class_id] = template
        self._registry = registry

    def for_class(self, class_id: str) -> ProcessTemplate | None:
        current: str | None = class_id
        seen: set[str] = set()
        while current is not None:
            if current in self._by_class:
                return self._by_class[current]
            if current in seen:
                return None
            seen.add(current)
            try:
                raw = self._registry.raw(current)
            except ConfigError:
                return None
            parent = raw.get("parent")
            current = parent if isinstance(parent, str) else None
        return None

    def all(self) -> tuple[ProcessTemplate, ...]:
        return tuple(self._by_class.values())


def load_templates(
    raw_processes: list[dict[str, Any]] | None,
    registry: ClassRegistry,
    aggregates: AggregateRegistry,
    role_ids: set[str],
) -> TemplateCatalog:
    if raw_processes is None:
        raw_processes = []
    if not isinstance(raw_processes, list):
        raise ConfigError("Раздел processes должен быть списком")

    templates: list[ProcessTemplate] = []
    for raw in raw_processes:
        templates.append(_load_template(raw, registry, aggregates, role_ids))
    return TemplateCatalog(templates, registry)


def _load_template(
    raw: Any,
    registry: ClassRegistry,
    aggregates: AggregateRegistry,
    role_ids: set[str],
) -> ProcessTemplate:
    if not isinstance(raw, dict):
        raise ConfigError("Описание процесса должно быть объектом")

    template_id = raw.get("id")
    if not isinstance(template_id, str) or not template_id:
        raise ConfigError("У шаблона процесса отсутствует id")
    class_id = raw.get("class")
    if not isinstance(class_id, str) or not class_id:
        raise ConfigError(f"Шаблон {template_id!r}: не указан класс")
    if class_id not in registry.class_ids():
        raise ConfigError(
            f"Шаблон {template_id!r}: неизвестный класс {class_id!r}"
        )

    title = raw.get("title") or template_id

    create_roles = _parse_roles(
        raw.get("create_roles"), role_ids, f"Шаблон {template_id!r}: create_roles"
    )
    if not create_roles:
        raise ConfigError(f"Шаблон {template_id!r}: create_roles не может быть пустым")

    actions = _parse_actions(template_id, raw.get("actions"))
    states, initial_state = _parse_states(template_id, raw.get("states"), role_ids)
    predicates = _parse_predicates(
        template_id, raw.get("predicates"), class_id, registry, aggregates
    )
    transitions = _parse_transitions(
        template_id, raw.get("transitions"), actions, states, predicates,
        registry, class_id, role_ids,  # новое в 3.2
    )

    by_key: dict[tuple[str, str], list[TransitionDef]] = {}
    by_event_key: dict[tuple[str, str], list[TransitionDef]] = {}
    for transition in transitions:
        if transition.event is not None:
            by_event_key.setdefault(
                (transition.from_state, transition.event), []
            ).append(transition)
        else:
            by_key.setdefault(
                (transition.from_state, transition.action), []
            ).append(transition)

    return ProcessTemplate(
        id=template_id,
        title=title,
        class_id=class_id,
        create_roles=create_roles,
        actions=actions,
        states=states,
        initial_state=initial_state,
        transitions=transitions,
        by_key=by_key,
        by_event_key=by_event_key,
    )


def _parse_roles(raw: Any, role_ids: set[str], where: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list) or any(not isinstance(item, str) for item in raw):
        raise ConfigError(f"{where} должен быть списком строк")
    for role_id in raw:
        if role_id not in role_ids:
            raise ConfigError(f"{where}: неизвестная роль {role_id!r}")
    return tuple(raw)


def _parse_actions(template_id: str, raw: Any) -> dict[str, str]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError(
            f"Шаблон {template_id!r}: actions должен быть непустым списком"
        )
    actions: dict[str, str] = {}
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError(f"Шаблон {template_id!r}: действие должно быть объектом")
        action_id = item.get("id")
        if not isinstance(action_id, str) or not action_id:
            raise ConfigError(f"Шаблон {template_id!r}: у действия отсутствует id")
        if action_id in actions:
            raise ConfigError(
                f"Шаблон {template_id!r}: действие {action_id!r} описано дважды"
            )
        actions[action_id] = item.get("title") or action_id
    return actions


def _parse_states(
    template_id: str, raw: Any, role_ids: set[str]
) -> tuple[dict[str, StateDef], str]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError(
            f"Шаблон {template_id!r}: states должен быть непустым списком"
        )
    states: dict[str, StateDef] = {}
    initial: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError(f"Шаблон {template_id!r}: состояние должно быть объектом")
        state_id = item.get("id")
        if not isinstance(state_id, str) or not state_id:
            raise ConfigError(f"Шаблон {template_id!r}: у состояния отсутствует id")
        if state_id in states:
            raise ConfigError(
                f"Шаблон {template_id!r}: состояние {state_id!r} описано дважды"
            )
        is_initial = bool(item.get("initial", False))
        is_final = bool(item.get("final", False))
        roles = _parse_roles(
            item.get("roles"), role_ids,
            f"Шаблон {template_id!r}, состояние {state_id!r}",
        )
        state = StateDef(
            id=state_id,
            title=item.get("title") or state_id,
            initial=is_initial,
            final=is_final,
            roles=roles,
        )
        states[state_id] = state
        if is_initial:
            initial.append(state_id)
    if len(initial) != 1:
        raise ConfigError(
            f"Шаблон {template_id!r}: должно быть ровно одно начальное состояние, "
            f"найдено {len(initial)}"
        )
    return states, initial[0]


def _parse_predicates(
    template_id: str, raw: Any, template_class: str,
    registry: ClassRegistry, aggregates: AggregateRegistry,
) -> dict[str, Predicate]:
    if raw is None:
        return {}
    if not isinstance(raw, list):
        raise ConfigError(f"Шаблон {template_id!r}: predicates должен быть списком")
    predicates: dict[str, Predicate] = {}
    for item in raw:
        predicate = _parse_predicate(template_id, item, template_class, registry, aggregates)
        if predicate.id in predicates:
            raise ConfigError(
                f"Шаблон {template_id!r}: предикат {predicate.id!r} описан дважды"
            )
        predicates[predicate.id] = predicate
    return predicates


def _parse_predicate(
    template_id: str, raw: Any, template_class: str,
    registry: ClassRegistry, aggregates: AggregateRegistry,
) -> Predicate:
    if not isinstance(raw, dict):
        raise ConfigError(f"Шаблон {template_id!r}: предикат должен быть объектом")
    predicate_id = raw.get("id")
    if not isinstance(predicate_id, str) or not predicate_id:
        raise ConfigError(f"Шаблон {template_id!r}: у предиката отсутствует id")

    if raw.get("process") is not None:
        if raw.get("param") is not None:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                "нельзя одновременно задавать param и process"
            )
        return _parse_process_predicate(template_id, raw, predicate_id, aggregates)

    op = raw.get("op")
    if op not in _ALLOWED_OPS:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            f"неподдерживаемый оператор {op!r}"
        )

    if op == "class":
        class_id = raw.get("class")
        if not isinstance(class_id, str) or not class_id:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                "для оператора class нужно указать class"
            )
        if class_id not in registry.class_ids():
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                f"неизвестный класс {class_id!r}"
            )
        return Predicate(id=predicate_id, op=op, class_id=class_id)

    if op == "links_empty":
        link = raw.get("link")
        if not isinstance(link, str) or not link:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                "для оператора links_empty нужно указать link"
            )
        return Predicate(id=predicate_id, op=op, link=link)

    param = raw.get("param")
    if not isinstance(param, str) or not param:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: не указан param"
        )

    aggregate_name: str | None = None
    if "." in param:
        head, tail = param.split(".", 1)
        if not head or not tail or "." in tail:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                "путь состава поддерживает только один уровень вложенности"
            )
        head_param = registry.param(template_class, head)
        if head_param is None or head_param.type != "composition":
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                f"{head!r} не является параметром-составом класса {template_class!r}"
            )
        tail_param = registry.param(head_param.ref_class or "", tail)
        if tail_param is None:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                f"у класса {head_param.ref_class!r} нет параметра {tail!r}"
            )
        aggregate_name = raw.get("aggregate")
        if not isinstance(aggregate_name, str) or not aggregate_name:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                "для пути состава обязателен aggregate"
            )
        aggregates.get(aggregate_name)
        value_param = tail_param
    else:
        param_def = registry.param(template_class, param)
        if param_def is None:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                f"у класса {template_class!r} нет параметра {param!r}"
            )
        value_param = param_def

    if op == "in_range":
        if value_param.type not in {"integer", "decimal", "composition"}:
            raise ConfigError(
                f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
                "in_range применим к числу или составу"
            )
        return Predicate(id=predicate_id, op=op, param=param, aggregate=aggregate_name)

    if op == "filled":
        return Predicate(id=predicate_id, op=op, param=param, aggregate=aggregate_name)

    if "value" not in raw:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            f"для оператора {op!r} нужно указать value"
        )
    value = raw["value"]
    if op in _NUMERIC_OPS and not _is_number(value):
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            f"для оператора {op!r} value должно быть числом"
        )
    return Predicate(
        id=predicate_id, op=op, param=param, value=value, aggregate=aggregate_name
    )


def _parse_process_predicate(
    template_id: str, raw: Any, predicate_id: str, aggregates: AggregateRegistry
) -> Predicate:
    process_link = raw.get("process")
    if not isinstance(process_link, str) or not process_link:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            "process должен быть непустой строкой"
        )
    field = raw.get("field")
    if field not in _PROCESS_FIELDS:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            f"field должен быть одним из {sorted(_PROCESS_FIELDS)}"
        )
    op = raw.get("op")
    if op not in _PROCESS_OPS:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            f"для предиката по процессу допустимы операторы {sorted(_PROCESS_OPS)}"
        )
    if "value" not in raw:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            "для предиката по процессу нужно указать value"
        )
    value = raw["value"]
    if not isinstance(value, str) or not value:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            "value должно быть непустой строкой"
        )
    aggregate_name = raw.get("aggregate")
    if not isinstance(aggregate_name, str) or not aggregate_name:
        raise ConfigError(
            f"Шаблон {template_id!r}, предикат {predicate_id!r}: "
            "для предиката по процессу обязателен aggregate"
        )
    aggregates.get(aggregate_name)
    return Predicate(
        id=predicate_id, op=op,
        process_link=process_link, field=field, value=value,
        aggregate=aggregate_name,
    )


def _parse_emits(template_id: str, raw: Any) -> tuple[EmitDef, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError(f"Шаблон {template_id!r}: emit должен быть списком")
    emits: list[EmitDef] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError(
                f"Шаблон {template_id!r}: элемент emit должен быть объектом"
            )
        event_name = item.get("event")
        link = item.get("to")
        if not isinstance(event_name, str) or not event_name:
            raise ConfigError(f"Шаблон {template_id!r}: в emit нужно указать event")
        if not isinstance(link, str) or not link:
            raise ConfigError(
                f"Шаблон {template_id!r}: в emit нужно указать to (имя связи)"
            )
        emits.append(EmitDef(event=event_name, link=link))
    return tuple(emits)


def _parse_source(template_id: str, raw: Any) -> tuple[str, ...]:
    """Новое в 3.2: source может быть строкой или списком."""
    if raw is None:
        return ()
    if isinstance(raw, str):
        return (raw,) if raw else ()
    if isinstance(raw, list):
        result: list[str] = []
        for item in raw:
            if not isinstance(item, str) or not item:
                raise ConfigError(
                    f"Шаблон {template_id!r}: source содержит некорректное имя"
                )
            result.append(item)
        return tuple(result)
    raise ConfigError(
        f"Шаблон {template_id!r}: source должен быть строкой или списком"
    )


def _parse_set_values(
    template_id: str, raw: Any, registry: ClassRegistry, template_class: str
) -> tuple[SetValue, ...]:
    """Новое в 3.2: обновление параметров объекта при переходе."""
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise ConfigError(
            f"Шаблон {template_id!r}: set_values должен быть списком"
        )
    result: list[SetValue] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError(
                f"Шаблон {template_id!r}: элемент set_values должен быть объектом"
            )
        param = item.get("param")
        if not isinstance(param, str) or not param:
            raise ConfigError(
                f"Шаблон {template_id!r}: в set_values нужно указать param"
            )
        if registry.param(template_class, param) is None:
            raise ConfigError(
                f"Шаблон {template_id!r}: set_values использует неизвестный "
                f"параметр {param!r} класса {template_class!r}"
            )
        from_meta = item.get("from_meta")
        if from_meta is not None and not isinstance(from_meta, str):
            raise ConfigError(
                f"Шаблон {template_id!r}: from_meta должен быть строкой"
            )
        if from_meta is None and "value" not in item:
            raise ConfigError(
                f"Шаблон {template_id!r}: set_values требует value или from_meta"
            )
        value = item["value"] if "value" in item else UNSET
        result.append(SetValue(param=param, value=value, from_meta=from_meta))
    return tuple(result)


def _parse_transitions(
    template_id: str, raw: Any,
    actions: dict[str, str], states: dict[str, StateDef],
    predicates: dict[str, Predicate],
    registry: ClassRegistry, template_class: str, role_ids: set[str],
) -> list[TransitionDef]:
    if not isinstance(raw, list) or not raw:
        raise ConfigError(
            f"Шаблон {template_id!r}: transitions должен быть непустым списком"
        )

    transitions: list[TransitionDef] = []
    for item in raw:
        if not isinstance(item, dict):
            raise ConfigError(f"Шаблон {template_id!r}: переход должен быть объектом")
        from_state = item.get("from")
        to_state = item.get("to")
        if from_state not in states:
            raise ConfigError(
                f"Шаблон {template_id!r}: переход из неизвестного состояния "
                f"{from_state!r}"
            )
        if to_state not in states:
            raise ConfigError(
                f"Шаблон {template_id!r}: переход в неизвестное состояние {to_state!r}"
            )

        event_name = item.get("on_event")
        action_name = item.get("action")
        if event_name is not None and action_name is not None:
            raise ConfigError(
                f"Шаблон {template_id!r}: переход не может одновременно "
                "задавать action и on_event"
            )
        if event_name is None and action_name is None:
            raise ConfigError(
                f"Шаблон {template_id!r}: переход должен задавать action или on_event"
            )

        emits = _parse_emits(template_id, item.get("emit"))
        condition: Expression = compile_condition(item.get("condition"), predicates)
        set_values = _parse_set_values(
            template_id, item.get("set_values"), registry, template_class
        )
        roles = _parse_roles(
            item.get("roles"), role_ids,
            f"Шаблон {template_id!r}, переход {from_state}→{to_state}",
        )

        if event_name is not None:
            source_links = _parse_source(template_id, item.get("source"))
            if not source_links:
                raise ConfigError(
                    f"Шаблон {template_id!r}: для on_event нужно указать source"
                )
            transitions.append(TransitionDef(
                from_state=from_state, action="", to_state=to_state,
                condition=condition, emits=emits,
                event=event_name, source_links=source_links,
                set_values=set_values, roles=roles,
            ))
        else:
            if action_name not in actions:
                raise ConfigError(
                    f"Шаблон {template_id!r}: переход использует неизвестное действие "
                    f"{action_name!r}"
                )
            transitions.append(TransitionDef(
                from_state=from_state, action=action_name, to_state=to_state,
                condition=condition, emits=emits,
                set_values=set_values, roles=roles,
            ))
    return transitions


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)