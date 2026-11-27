"""Проверка операторов, путей состава и агрегаторов."""

from __future__ import annotations

import copy

from app.expressions import compile_condition
from app.models import DomainObject
from app.predicates import EvalContext, Predicate
from tests.support import act, run, start


def context(runtime, object_id: str) -> EvalContext:
    return EvalContext(
        object=runtime.objects[object_id],
        registry=runtime.registry,
        objects=runtime.objects,
        aggregates=runtime.aggregates,
    )


def process_context(runtime, object_id: str) -> EvalContext:
    return EvalContext(
        object=runtime.objects[object_id],
        registry=runtime.registry,
        objects=runtime.objects,
        aggregates=runtime.aggregates,
        repository=runtime.engine.repository,
    )


def process_predicate(**kwargs) -> Predicate:
    return Predicate(aggregate="all", **kwargs)


def predicate(**kwargs) -> Predicate:
    return Predicate(**kwargs)


def test_filled_distinguishes_missing_and_empty_string(make_runtime):
    runtime = make_runtime()

    assert predicate(id="p", op="filled", param="priority").evaluate(
        context(runtime, "order-main")
    )
    assert not predicate(id="p", op="filled", param="priority").evaluate(
        context(runtime, "order-null-priority")
    )

    empty_string = DomainObject(
        id="tmp",
        class_id="purchase_order",
        values={"priority": ""},
    )
    ctx = EvalContext(
        object=empty_string,
        registry=runtime.registry,
        objects=runtime.objects,
        aggregates=runtime.aggregates,
    )
    assert predicate(id="p", op="filled", param="priority").evaluate(ctx)


def test_comparison_operators(make_runtime):
    runtime = make_runtime()
    ctx = context(runtime, "order-main")

    assert predicate(
        id="p", op="=", param="total_amount", value=250000
    ).evaluate(ctx)
    assert predicate(
        id="p", op="!=", param="total_amount", value=1
    ).evaluate(ctx)
    assert predicate(
        id="p", op=">", param="total_amount", value=100000
    ).evaluate(ctx)
    assert predicate(
        id="p", op=">=", param="total_amount", value=250000
    ).evaluate(ctx)
    assert predicate(
        id="p", op="<", param="total_amount", value=100000
    ).evaluate(ctx) is False
    assert predicate(
        id="p", op="<=", param="total_amount", value=250000
    ).evaluate(ctx)


def test_undefined_value_makes_comparison_false(make_runtime):
    runtime = make_runtime()
    obj = DomainObject(
        id="tmp",
        class_id="purchase_order",
        values={"total_amount": None},
    )
    ctx = EvalContext(
        object=obj,
        registry=runtime.registry,
        objects=runtime.objects,
        aggregates=runtime.aggregates,
    )

    assert not predicate(
        id="p", op="!=", param="total_amount", value=1
    ).evaluate(ctx)
    assert not predicate(
        id="p", op="filled", param="total_amount"
    ).evaluate(ctx)


def test_in_range_scalar_and_composition(make_runtime):
    runtime = make_runtime()

    assert predicate(
        id="p", op="in_range", param="total_amount"
    ).evaluate(context(runtime, "order-main"))
    assert not predicate(
        id="p", op="in_range", param="total_amount"
    ).evaluate(context(runtime, "order-over-limit"))

    assert predicate(
        id="p", op="in_range", param="items"
    ).evaluate(context(runtime, "order-main"))
    assert not predicate(
        id="p", op="in_range", param="items"
    ).evaluate(context(runtime, "order-empty-items"))


def test_path_aggregate_all_and_any(make_runtime):
    runtime = make_runtime()

    all_items = predicate(
        id="p",
        op="in_range",
        param="items.quantity",
        aggregate="all",
    )
    any_items = predicate(
        id="p",
        op="in_range",
        param="items.quantity",
        aggregate="any",
    )

    assert all_items.evaluate(context(runtime, "order-main"))
    assert not all_items.evaluate(context(runtime, "order-bad-items"))
    assert any_items.evaluate(context(runtime, "order-bad-items"))

    assert all_items.evaluate(context(runtime, "order-empty-items"))
    assert not any_items.evaluate(context(runtime, "order-empty-items"))


def test_inheritance_override_is_used_by_in_range(make_runtime):
    runtime = make_runtime()

    assert not predicate(
        id="p", op="in_range", param="delivery_days"
    ).evaluate(context(runtime, "order-long-delivery"))
    assert predicate(
        id="p", op="in_range", param="delivery_days"
    ).evaluate(context(runtime, "order-main"))


def test_class_predicate(make_runtime):
    runtime = make_runtime()
    pred = predicate(id="p", op="class", class_id="purchase_order")

    assert pred.evaluate(context(runtime, "order-main"))
    assert not pred.evaluate(context(runtime, "item-1"))


def test_composition_comparisons_use_length(make_runtime):
    runtime = make_runtime()
    ctx = context(runtime, "order-main")
    empty = context(runtime, "order-empty-items")

    assert predicate(id="p", op="=", param="items", value=2).evaluate(ctx)
    assert predicate(id="p", op=">", param="items", value=1).evaluate(ctx)
    assert not predicate(id="p", op="<", param="items", value=2).evaluate(ctx)
    assert predicate(id="p", op="=", param="items", value=0).evaluate(empty)
    assert not predicate(id="p", op=">", param="items", value=0).evaluate(empty)


def test_missing_range_boundary_is_not_checked(make_runtime):
    runtime = make_runtime()

    # unit_price: min задан, max отсутствует; верхняя граница не проверяется.
    assert predicate(id="p", op="in_range", param="unit_price").evaluate(
        context(runtime, "item-1")
    )


def test_empty_and_null_composition_are_not_filled(make_runtime):
    runtime = make_runtime()

    for object_id in (
        "order-empty-items",
        "order-missing-items",
        "order-null-items",
    ):
        ctx = context(runtime, object_id)
        assert not predicate(id="p", op="filled", param="items").evaluate(ctx)
        assert predicate(id="p", op="=", param="items", value=0).evaluate(ctx)


def test_path_in_range_uses_subclass_range(make_runtime, base_config):
    config = copy.deepcopy(base_config)
    config["classes"].append(
        {
            "id": "special_item",
            "title": "Специальная позиция",
            "parent": "order_item",
            "params": [
                {
                    "id": "quantity",
                    "title": "Количество",
                    "type": "integer",
                    "min": 1,
                    "max": 5,
                }
            ],
        }
    )
    config["objects"].extend(
        [
            {
                "id": "special-ok",
                "class": "special_item",
                "values": {
                    "product_code": "S-1",
                    "quantity": 5,
                    "unit_price": 10,
                },
            },
            {
                "id": "special-bad",
                "class": "special_item",
                "values": {
                    "product_code": "S-2",
                    "quantity": 6,
                    "unit_price": 10,
                },
            },
            {
                "id": "order-special-ok",
                "class": "standard_order",
                "values": {"total_amount": 100000, "items": ["special-ok"]},
            },
            {
                "id": "order-special-bad",
                "class": "standard_order",
                "values": {"total_amount": 100000, "items": ["special-bad"]},
            },
        ]
    )
    runtime = make_runtime(config)
    pred = predicate(
        id="p",
        op="in_range",
        param="items.quantity",
        aggregate="all",
    )

    assert pred.evaluate(context(runtime, "order-special-ok"))
    assert not pred.evaluate(context(runtime, "order-special-bad"))


def test_process_predicate_checks_state_and_last_action(make_runtime):
    runtime = make_runtime()
    run(runtime, start("ivanov", "order-interactive"), start("nikolaev", "company-main"))

    ctx = process_context(runtime, "order-interactive")
    state_check = process_predicate(
        id="p", op="=", process_link="customer", field="state", value="checking"
    )
    action_check = process_predicate(
        id="p", op="=", process_link="customer", field="last_action", value="approve"
    )

    assert state_check.evaluate(ctx)
    assert not action_check.evaluate(ctx)

    run(runtime, act("nikolaev", "company-main", "approve"))

    assert not state_check.evaluate(ctx)
    assert process_predicate(
        id="p", op="=", process_link="customer", field="state", value="verified"
    ).evaluate(ctx)
    assert action_check.evaluate(ctx)


def test_process_predicate_unset_last_action_is_false_even_for_not_equal(make_runtime):
    runtime = make_runtime()
    run(runtime, start("nikolaev", "company-main"))

    ctx = process_context(runtime, "order-interactive")
    not_equal = process_predicate(
        id="p", op="!=", process_link="customer", field="last_action", value="approve"
    )

    # Процесс запущен, но пользовательских действий ещё не было.
    assert not not_equal.evaluate(ctx)


def test_process_predicate_false_when_link_missing_or_empty(make_runtime):
    runtime = make_runtime()

    # У order-main нет связи customer.
    assert not process_predicate(
        id="p", op="=", process_link="customer", field="state", value="checking"
    ).evaluate(process_context(runtime, "order-main"))

    empty_link = DomainObject(
        id="tmp",
        class_id="standard_order",
        values={"items": []},
        links={"customer": ()},
    )
    ctx = EvalContext(
        object=empty_link,
        registry=runtime.registry,
        objects=runtime.objects,
        aggregates=runtime.aggregates,
        repository=runtime.engine.repository,
    )
    # Пустая связь ложна даже при aggregate=all.
    assert not process_predicate(
        id="p", op="=", process_link="customer", field="state", value="checking"
    ).evaluate(ctx)


def test_process_predicate_false_when_linked_process_not_started(make_runtime):
    runtime = make_runtime()

    # Связь есть, но процесс компании ещё не запущен.
    assert not process_predicate(
        id="p", op="=", process_link="customer", field="state", value="checking"
    ).evaluate(process_context(runtime, "order-interactive"))


def test_process_predicate_aggregates_all_and_any(make_runtime, base_config):
    config = copy.deepcopy(base_config)
    config["objects"].append(
        {
            "id": "company-other",
            "class": "customer_company",
            "values": {"name": "ООО «Другой заказчик»"},
        }
    )
    order = next(
        item for item in config["objects"] if item["id"] == "order-interactive"
    )
    order["links"]["customer"] = ["company-main", "company-other"]
    runtime = make_runtime(config)
    run(
        runtime,
        start("ivanov", "order-interactive"),
        start("nikolaev", "company-main"),
        act("nikolaev", "company-main", "approve"),
    )

    ctx = process_context(runtime, "order-interactive")
    all_pred = Predicate(
        id="p",
        op="=",
        process_link="customer",
        field="state",
        value="verified",
        aggregate="all",
    )
    any_pred = Predicate(
        id="p",
        op="=",
        process_link="customer",
        field="state",
        value="verified",
        aggregate="any",
    )

    # company-main проверена, company-other не запущена.
    assert not all_pred.evaluate(ctx)
    assert any_pred.evaluate(ctx)


def test_process_predicate_negation_applies_to_final_result(make_runtime):
    runtime = make_runtime()
    verified = Predicate(
        id="customer_verified",
        op="=",
        process_link="customer",
        field="state",
        value="verified",
        aggregate="all",
    )

    negated = compile_condition(
        [["not customer_verified"]], {"customer_verified": verified}
    )
    ctx = process_context(runtime, "order-interactive")

    # Связанный процесс не запущен → customer_verified ложно → not истинно.
    assert negated.evaluate(ctx)

    run(runtime, start("nikolaev", "company-main"))
    run(runtime, act("nikolaev", "company-main", "approve"))

    # Процесс в verified → customer_verified истинно → not ложно.
    assert not negated.evaluate(ctx)


def test_links_empty_predicate(make_runtime):
    runtime = make_runtime()
    empty = predicate(id="p", op="links_empty", link="customer")

    # У order-main связи customer нет.
    assert empty.evaluate(context(runtime, "order-main"))
    # У order-interactive есть связанный заказчик.
    assert not empty.evaluate(context(runtime, "order-interactive"))
