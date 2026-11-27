"""Взаимодействие процессов: связи, условия по связанным процессам и события."""

from __future__ import annotations

import copy

from tests.support import act, run, start


ORDER = "order-interactive"
COMPANY = "company-main"


def advance_order_to(runtime, target: str, object_id: str = ORDER) -> None:
    """Продвигает заказ обычными действиями до нужного состояния."""
    paths = {
        "registration": [],
        "composition_approval": [("ivanov", "submit")],
        "price_approval": [
            ("ivanov", "submit"),
            ("petrov", "approve"),
        ],
        "delivery_approval": [
            ("ivanov", "submit"),
            ("petrov", "approve"),
            ("sidorov", "approve"),
        ],
        "payment_approval": [
            ("ivanov", "submit"),
            ("petrov", "approve"),
            ("sidorov", "approve"),
            ("kuznetsov", "approve"),
        ],
        "execution_decision": [
            ("ivanov", "submit"),
            ("petrov", "approve"),
            ("sidorov", "approve"),
            ("kuznetsov", "approve"),
            ("sidorov", "approve"),
        ],
        "execution": [
            ("ivanov", "submit"),
            ("petrov", "approve"),
            ("sidorov", "approve"),
            ("kuznetsov", "approve"),
            ("sidorov", "approve"),
            ("smirnov", "execute"),
        ],
        "completed": [
            ("ivanov", "submit"),
            ("petrov", "approve"),
            ("sidorov", "approve"),
            ("kuznetsov", "approve"),
            ("sidorov", "approve"),
            ("smirnov", "execute"),
            ("smirnov", "complete"),
        ],
    }

    run(runtime, start("ivanov", object_id))
    for user, action in paths[target]:
        result = runtime.service.handle(act(user, object_id, action))
        assert result.accepted, (user, action, result)
    assert runtime.engine.repository.get(object_id).state == target


def event_records(runtime) -> list[dict]:
    return [record for record in runtime.log.records if record.get("type") == "event"]


# --- Обязательный сценарий 1 ------------------------------------------------
def test_condition_refusal_then_success_after_linked_process_change(make_runtime):
    runtime = make_runtime()
    advance_order_to(runtime, "execution_decision")
    run(runtime, start("nikolaev", COMPANY))

    refused = runtime.service.handle(act("smirnov", ORDER, "execute"))

    assert refused.rejected
    assert refused.reason_code == "condition_not_met"
    assert refused.state_before == "execution_decision"
    assert refused.state_after == "execution_decision"
    assert runtime.engine.repository.get(ORDER).state == "execution_decision"

    # Меняем связанный процесс: компания проверена и последнее действие approve.
    approved = runtime.service.handle(act("nikolaev", COMPANY, "approve"))
    assert approved.accepted
    assert runtime.engine.repository.get(COMPANY).state == "verified"
    assert runtime.engine.repository.get(COMPANY).last_action == "approve"

    # Пользователь повторяет команду — теперь условие выполнено.
    accepted = runtime.service.handle(act("smirnov", ORDER, "execute"))

    assert accepted.accepted
    assert accepted.state_before == "execution_decision"
    assert accepted.state_after == "execution"
    assert runtime.engine.repository.get(ORDER).state == "execution"


# --- Обязательный сценарий 2 ------------------------------------------------
def test_event_changes_receiver_state(make_runtime):
    runtime = make_runtime()
    advance_order_to(runtime, "composition_approval")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )

    result = runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    assert result.accepted
    assert result.state_before == "verified"
    assert result.state_after == "checking"
    assert runtime.engine.repository.get(COMPANY).state == "checking"
    # Событие автоматически вернуло заказ из composition_approval в registration.
    assert runtime.engine.repository.get(ORDER).state == "registration"
    # Обработка события не является действием пользователя.
    assert runtime.engine.repository.get(ORDER).last_action == "submit"

    events = event_records(runtime)
    assert len(events) == 1
    assert events[0]["event"] == "customer_changed"
    assert events[0]["source"] == COMPANY
    assert events[0]["target"] == ORDER
    assert events[0]["result"] == "accepted"
    assert events[0]["state_before"] == "composition_approval"
    assert events[0]["state_after"] == "registration"


# --- Обязательный сценарий 3 ------------------------------------------------
def test_no_event_when_source_action_is_refused(make_runtime):
    runtime = make_runtime()
    advance_order_to(runtime, "composition_approval")
    run(runtime, start("nikolaev", COMPANY))

    # В состоянии checking действие revise недоступно.
    result = runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    assert result.rejected
    assert result.reason_code == "action_not_allowed"
    assert runtime.engine.repository.get(COMPANY).state == "checking"
    assert runtime.engine.repository.get(ORDER).state == "composition_approval"
    assert event_records(runtime) == []


# --- Обязательный сценарий 4 ------------------------------------------------
def test_event_delivery_to_not_started_receiver_keeps_source(make_runtime):
    runtime = make_runtime()
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )

    result = runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    # Источник перешёл, несмотря на отказ доставки получателю.
    assert result.accepted
    assert result.state_before == "verified"
    assert result.state_after == "checking"
    assert runtime.engine.repository.get(COMPANY).state == "checking"
    assert runtime.engine.repository.get(ORDER) is None

    events = event_records(runtime)
    assert len(events) == 1
    assert events[0]["event"] == "customer_changed"
    assert events[0]["source"] == COMPANY
    assert events[0]["target"] == ORDER
    assert events[0]["result"] == "rejected"
    assert events[0]["reason_code"] == "process_not_started"
    assert events[0]["reason"]


# --- Обязательный сценарий 5 ------------------------------------------------
def test_log_traces_command_and_generated_event(make_runtime):
    runtime = make_runtime()
    advance_order_to(runtime, "composition_approval")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )

    command = act("nikolaev", COMPANY, "revise")
    runtime.service.handle(command)

    command_record = next(
        record
        for record in runtime.log.records
        if record.get("type") != "event" and record.get("command") == command
    )
    event = next(
        record for record in event_records(runtime) if record["event"] == "customer_changed"
    )

    assert command_record["result"] == "accepted"
    assert command_record["command_id"]
    assert event["caused_by"] == command_record["command_id"]
    assert event["event_id"]
    assert event["result"] == "accepted"


# --- Дополнительные проверки событий ---------------------------------------
def test_event_rejected_when_receiver_has_no_handler_in_state(make_runtime):
    runtime = make_runtime()
    run(runtime, start("ivanov", ORDER), start("nikolaev", COMPANY))
    run(runtime, act("nikolaev", COMPANY, "approve"))

    runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    # В registration нет обработчика customer_changed.
    assert runtime.engine.repository.get(ORDER).state == "registration"
    event = event_records(runtime)[0]
    assert event["result"] == "rejected"
    assert event["reason_code"] == "event_not_allowed"
    assert event["state_before"] == "registration"
    assert event["state_after"] == "registration"


def test_event_rejected_when_source_not_in_receiver_link(make_runtime, base_config):
    config = copy.deepcopy(base_config)
    config["objects"].append(
        {
            "id": "company-other",
            "class": "customer_company",
            "values": {"name": "ООО «Другой заказчик»"},
        }
    )
    order = next(item for item in config["objects"] if item["id"] == ORDER)
    order["links"]["customer"] = ["company-other"]
    runtime = make_runtime(config)
    advance_order_to(runtime, "composition_approval")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )

    runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    # У получателя в связи customer указан другой объект.
    assert runtime.engine.repository.get(ORDER).state == "composition_approval"
    event = event_records(runtime)[0]
    assert event["result"] == "rejected"
    assert event["reason_code"] == "source_not_allowed"
    assert event["source"] == COMPANY


def test_event_rejected_for_finished_receiver(make_runtime):
    runtime = make_runtime()
    # Заказ с заказчиком принимается к выполнению только после проверки.
    advance_order_to(runtime, "execution_decision")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )
    run(
        runtime,
        act("smirnov", ORDER, "execute"),
        act("smirnov", ORDER, "complete"),
    )
    assert runtime.engine.repository.get(ORDER).state == "completed"

    runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    assert runtime.engine.repository.get(ORDER).state == "completed"
    event = event_records(runtime)[0]
    assert event["result"] == "rejected"
    assert event["reason_code"] == "process_finished"
    assert event["state_before"] == "completed"
    assert event["state_after"] == "completed"


def test_execute_for_order_with_customer_requires_approval(make_runtime):
    runtime = make_runtime()
    advance_order_to(runtime, "execution_decision")

    # У order-interactive есть связь customer, поэтому execute без проверки отклоняется.
    refused = runtime.service.handle(act("smirnov", ORDER, "execute"))
    assert refused.rejected
    assert refused.reason_code == "condition_not_met"
    assert refused.state_before == "execution_decision"
    assert refused.state_after == "execution_decision"

    # После проверки заказчика та же команда execute проходит.
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )
    accepted = runtime.service.handle(act("smirnov", ORDER, "execute"))
    assert accepted.accepted
    assert accepted.state_after == "execution"


def test_emit_with_missing_source_link_rejects_transition(make_runtime, base_config):
    config = copy.deepcopy(base_config)
    config["objects"].append(
        {
            "id": "company-no-orders",
            "class": "customer_company",
            "values": {"name": "ООО «Без заказов»"},
        }
    )
    runtime = make_runtime(config)
    run(
        runtime,
        start("nikolaev", "company-no-orders"),
        act("nikolaev", "company-no-orders", "approve"),
    )

    result = runtime.service.handle(
        act("nikolaev", "company-no-orders", "revise")
    )

    # Связь orders отсутствует → исходный переход отклонён, событий нет.
    assert result.rejected
    assert result.reason_code == "emit_link_missing"
    assert result.state_before == "verified"
    assert result.state_after == "verified"
    assert runtime.engine.repository.get("company-no-orders").state == "verified"
    assert event_records(runtime) == []


def test_ambiguous_event_transition_is_error(make_runtime, base_config):
    config = copy.deepcopy(base_config)
    config["processes"][0]["transitions"].append(
        {
            "from": "composition_approval",
            "on_event": "customer_changed",
            "source": "customer",
            "to": "registration",
        }
    )
    runtime = make_runtime(config)
    advance_order_to(runtime, "composition_approval")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )

    runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    # Два подходящих перехода — ошибка, получатель не меняется.
    assert runtime.engine.repository.get(ORDER).state == "composition_approval"
    event = event_records(runtime)[0]
    assert event["result"] == "error"
    assert event["reason_code"] == "ambiguous_transition"
    assert event["state_before"] == "composition_approval"
    assert event["state_after"] == "composition_approval"


def test_event_is_delivered_to_each_recipient(make_runtime, base_config):
    config = copy.deepcopy(base_config)
    config["objects"].append(
        {
            "id": "order-interactive-2",
            "class": "standard_order",
            "values": {
                "priority": "normal",
                "total_amount": 100000,
                "delivery_days": 10,
                "payment_terms": "prepayment",
                "items": ["item-1"],
            },
            "links": {"customer": [COMPANY]},
        }
    )
    company = next(item for item in config["objects"] if item["id"] == COMPANY)
    company["links"]["orders"] = [ORDER, "order-interactive-2"]
    runtime = make_runtime(config)

    advance_order_to(runtime, "composition_approval")
    advance_order_to(runtime, "composition_approval", "order-interactive-2")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )

    runtime.service.handle(act("nikolaev", COMPANY, "revise"))

    assert runtime.engine.repository.get(ORDER).state == "registration"
    assert runtime.engine.repository.get("order-interactive-2").state == "registration"
    events = event_records(runtime)
    assert [event["target"] for event in events] == [ORDER, "order-interactive-2"]
    assert all(event["result"] == "accepted" for event in events)


def test_event_and_command_records_are_distinct(make_runtime, tmp_path):
    from app.journal import JsonLinesLog
    import json

    path = tmp_path / "interaction.jsonl"
    log = JsonLinesLog(path)
    runtime = make_runtime(log=log)
    advance_order_to(runtime, "composition_approval")
    run(
        runtime,
        start("nikolaev", COMPANY),
        act("nikolaev", COMPANY, "approve"),
    )
    runtime.service.handle(act("nikolaev", COMPANY, "revise"))
    log.close()

    records = [
        json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()
    ]
    event = next(record for record in records if record.get("type") == "event")
    command = next(
        record
        for record in records
        if record.get("type") != "event" and record.get("command", {}).get("action") == "revise"
    )

    assert event["event"] == "customer_changed"
    assert event["caused_by"] == command["command_id"]
    assert "state_before" in event and "state_after" in event
    assert event["source"] == COMPANY and event["target"] == ORDER
