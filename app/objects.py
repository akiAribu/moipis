"""Загрузка готовых объектов предметной области."""

from __future__ import annotations

from typing import Any

from .classes import ClassRegistry
from .errors import ConfigError
from .models import UNSET, DomainObject


def load_objects(
    raw_objects: list[dict[str, Any]] | None,
    registry: ClassRegistry,
) -> dict[str, DomainObject]:
    if raw_objects is None:
        raw_objects = []
    if not isinstance(raw_objects, list):
        raise ConfigError("Раздел objects должен быть списком")

    raw_by_id: dict[str, dict[str, Any]] = {}
    for raw in raw_objects:
        if not isinstance(raw, dict):
            raise ConfigError("Описание объекта должно быть объектом")
        object_id = raw.get("id")
        if not isinstance(object_id, str) or not object_id:
            raise ConfigError("У объекта отсутствует id")
        if object_id in raw_by_id:
            raise ConfigError(f"Объект {object_id!r} описан более одного раза")
        raw_by_id[object_id] = raw

    objects: dict[str, DomainObject] = {}
    for object_id, raw in raw_by_id.items():
        class_id = raw.get("class")
        if not isinstance(class_id, str) or not class_id:
            raise ConfigError(f"Объект {object_id!r}: не указан класс")
        params = registry.effective_params(class_id)

        raw_values = raw.get("values") or {}
        if not isinstance(raw_values, dict):
            raise ConfigError(f"Объект {object_id!r}: values должен быть объектом")

        unknown = set(raw_values) - set(params)
        if unknown:
            raise ConfigError(
                f"Объект {object_id!r}: неизвестные параметры {sorted(unknown)}"
            )

        values: dict[str, Any] = {}
        for param_id, param in params.items():
            if param_id in raw_values:
                value = raw_values[param_id]
                if param.type == "composition":
                    if value is None:
                        values[param_id] = []
                    elif not isinstance(value, list):
                        raise ConfigError(
                            f"Объект {object_id!r}: состав {param_id!r} "
                            "должен быть списком ID"
                        )
                    else:
                        values[param_id] = list(value)
                elif value is None:
                    values[param_id] = None
                else:
                    _validate_scalar(object_id, param_id, param.type, value)
                    values[param_id] = value
            elif param.type == "composition":
                values[param_id] = []
            elif param.default is not UNSET:
                values[param_id] = param.default
            else:
                values[param_id] = None

        links = _parse_links(object_id, raw.get("links"))

        objects[object_id] = DomainObject(
            id=object_id, class_id=class_id, values=values, links=links
        )

    _validate_composition_refs(objects, registry)
    _validate_strict_composition(objects, registry)  # новое в 3.2
    _validate_links(objects)
    return objects


def _validate_scalar(
    object_id: str, param_id: str, param_type: str, value: Any
) -> None:
    if param_type == "string":
        valid = isinstance(value, str)
        expected = "строкой"
    elif param_type == "integer":
        valid = isinstance(value, int) and not isinstance(value, bool)
        expected = "целым числом"
    elif param_type == "decimal":
        valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        expected = "числом"
    else:
        return
    if not valid:
        raise ConfigError(
            f"Объект {object_id!r}: значение {param_id!r} должно быть {expected}"
        )


def _parse_links(object_id: str, raw: Any) -> dict[str, tuple[str, ...]]:
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"Объект {object_id!r}: links должен быть объектом")

    links: dict[str, tuple[str, ...]] = {}
    for link_name, targets in raw.items():
        if not isinstance(link_name, str) or not link_name:
            raise ConfigError(f"Объект {object_id!r}: некорректное имя связи")
        if not isinstance(targets, list):
            raise ConfigError(
                f"Объект {object_id!r}: связь {link_name!r} должна быть списком"
            )
        for target_id in targets:
            if not isinstance(target_id, str) or not target_id:
                raise ConfigError(
                    f"Объект {object_id!r}: связь {link_name!r} содержит "
                    "некорректный идентификатор"
                )
        links[link_name] = tuple(targets)
    return links


def _validate_links(objects: dict[str, DomainObject]) -> None:
    for obj in objects.values():
        for link_name, targets in obj.links.items():
            for target_id in targets:
                if target_id not in objects:
                    raise ConfigError(
                        f"Объект {obj.id!r}: связь {link_name!r} ссылается "
                        f"на неизвестный объект {target_id!r}"
                    )


def _validate_composition_refs(
    objects: dict[str, DomainObject], registry: ClassRegistry
) -> None:
    for obj in objects.values():
        params = registry.effective_params(obj.class_id)
        for param_id, param in params.items():
            if param.type != "composition":
                continue
            refs = obj.values.get(param_id)
            if refs is None:
                continue
            for ref_id in refs:
                if not isinstance(ref_id, str) or ref_id not in objects:
                    raise ConfigError(
                        f"Объект {obj.id!r}: состав {param_id!r} ссылается "
                        f"на неизвестный объект {ref_id!r}"
                    )
                ref_obj = objects[ref_id]
                if not registry.is_subclass(ref_obj.class_id, param.ref_class or ""):
                    raise ConfigError(
                        f"Объект {obj.id!r}: позиция {ref_id!r} класса "
                        f"{ref_obj.class_id!r} не подходит для состава "
                        f"{param_id!r} (ожидается {param.ref_class!r})"
                    )


def _validate_strict_composition(
    objects: dict[str, DomainObject], registry: ClassRegistry
) -> None:
    """Строгая композиция (только для composition-параметров с strict=true).

    - один узел не может быть в составе двух родителей;
    - в графе композиции нет циклов.
    """
    edges: dict[str, set[str]] = {}
    child_parents: dict[str, set[str]] = {}

    for obj in objects.values():
        params = registry.effective_params(obj.class_id)
        for param_id, param in params.items():
            if param.type != "composition" or not getattr(param, "strict", False):
                continue
            for ref_id in obj.values.get(param_id) or []:
                edges.setdefault(obj.id, set()).add(ref_id)
                child_parents.setdefault(ref_id, set()).add(obj.id)

    for child_id, parents in child_parents.items():
        if len(parents) > 1:
            raise ConfigError(
                f"Объект {child_id!r} входит в состав нескольких родителей "
                f"(строгая композиция): {sorted(parents)}"
            )

    color: dict[str, int] = {}

    def dfs(node: str) -> bool:
        color[node] = 1
        for child in edges.get(node, ()):
            c = color.get(child, 0)
            if c == 1:
                return True
            if c == 0 and dfs(child):
                return True
        color[node] = 2
        return False

    for obj_id in objects:
        if color.get(obj_id, 0) == 0 and dfs(obj_id):
            raise ConfigError("Обнаружен цикл в композиции объектов")