"""Задание 3-2: восстановление и исполнение процессов ТОР по образцу журнала.

Тесты проверяют:
- модель из config/ventilators_tor.yaml (классы, объекты, шаблоны);
- сквозной сценарий журнала commands/tor_scenario.jsonl;
- доработки ядра поверх 3.1.2: meta и set_values (обновление замеров),
  строгую композицию, роли переходов, общий шаблон для подвидов,
  множественные источники событий и связь «состав ↔ процесс».
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

from app.config_loader import Runtime, build_runtime
from app.errors import ConfigError
from app.journal import MemoryLog
from tests.support import act, run, start

ROOT = Path(__file__).resolve().parents[1]
TOR_CONFIG_PATH = ROOT / "config" / "ventilators_tor.yaml"
TOR_SCENARIO_PATH = ROOT / "commands" / "tor_scenario.jsonl"

VENT = "vent-01"
SENSOR_101 = "sensor-101"
SENSOR_102 = "sensor-102"
VALVE = "valve-501"

ENGINEER = "ivanov"
METROLOGIST = "kozlov"
INSPECTOR = "petrov"
MANAGER = "sidorov"


def tor_config_data() -> dict[str, Any]:
    data = yaml.safe_load(TOR_CONFIG_PATH.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    return data


@pytest.fixture
def make_tor() -> Callable[..., Runtime]:
    def _make(
        config: dict[str, Any] | None = None,
        log: MemoryLog | None = None,
    ) -> Runtime:
        data = copy.deepcopy(config if config is not None else tor_config_data())
        journal = log if log is not None else MemoryLog()
        return build_runtime(data, journal)

    return _make


def actm(user: str, object_id: str, action: str, meta: dict) -> dict[str, Any]:
    """Команда action с метаданными (новое в 3.2)."""
    return {
        "type": "action",
        "user": user,
        "object": object_id,
        "action": action,
        "meta": meta,
    }


def state(runtime: Runtime, object_id: str) -> str | None:
    instance = runtime.engine.repository.get(object_id)
    return instance.state if instance is not None else None


def event_records(runtime: Runtime) -> list[dict]:
    return [
        record for record in runtime.log.records if record.get("type") == "event"
    ]


def run_scenario(runtime: Runtime) -> list:
    """Прогоняет commands/tor_scenario.jsonl так же, как CLI с --format auto."""
    results = []
    for line in TOR_SCENARIO_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        result = runtime.service.handle_line(line, format="auto")
        assert result is not None
        results.append(result)
    return results


def start_vent_cycle(runtime: Runtime, vent: str = VENT) -> None:
    """Запускает процессы аппарата и всех его узлов и доводит аппарат
    до состояния inspection с исправными узлами."""
    run(
        runtime,
        start(ENGINEER, vent),
        start(METROLOGIST, "sensor-101"),
        start(METROLOGIST, "sensor-102"),
        start(METROLOGIST, VALVE),
    )
    runtime.service.handle(act(ENGINEER, vent, "begin_maintenance"))
    runtime.service.handle(actm(METROLOGIST, "sensor-101", "confirm_calibration", {"o2_reading": 95}))
    runtime.service.handle(actm(METROLOGIST, "sensor-102", "confirm_calibration", {"o2_reading": 93}))
    runtime.service.handle(actm(METROLOGIST, VALVE, "bench_test", {"opening_pressure": 40}))
    runtime.service.handle(actm(ENGINEER, vent, "sign_work", {"tidal_volume_check": 550, "circuit_pressure": 25}))


# --- Модель из журнала: классы, объекты, шаблоны -------------------------
def test_tor_model_loads(make_tor):
    runtime = make_tor()
    assert set(runtime.registry.class_ids()) == {
        "ventilator", "ventilator_stationary", "ventilator_portable",
        "o2_sensor", "safety_valve",
    }
    assert set(runtime.objects) == {
        "vent-01", "vent-02", "vent-03",
        "sensor-101", "sensor-102", "sensor-201", "sensor-202", "sensor-301",
        "valve-501", "valve-502", "valve-503",
    }
    assert set(runtime.users) == {"ivanov", "kozlov", "petrov", "sidorov"}
    assert len(runtime.templates.all()) == 3
    assert runtime.registry.param("ventilator_portable", "tidal_volume_check").max == 700
    assert runtime.registry.param("ventilator_stationary", "tidal_volume_check").max == 800


def test_common_template_for_subclasses(make_tor):
    runtime = make_tor()
    template = runtime.templates.for_class("ventilator")
    assert template is not None and template.id == "ventilator_maintenance"
    assert runtime.templates.for_class("ventilator_stationary") is template
    assert runtime.templates.for_class("ventilator_portable") is template


def test_strict_composition_parameters_defined(make_tor):
    runtime = make_tor()
    sensors = runtime.registry.param("ventilator", "o2_sensors")
    valves = runtime.registry.param("ventilator", "safety_valves")
    assert sensors is not None and sensors.strict
    assert sensors.quantity_min == 1 and sensors.quantity_max == 2
    assert valves is not None and valves.strict
    assert valves.quantity_max == 1
    # составные параметры наследуются подвидами
    inherited = runtime.registry.param("ventilator_stationary", "o2_sensors")
    assert inherited is not None and inherited.strict


def test_strict_composition_rejects_shared_node(make_tor):
    data = tor_config_data()
    for obj in data["objects"]:
        if obj["id"] == "vent-02":
            obj["values"]["o2_sensors"].append("sensor-101")
    with pytest.raises(ConfigError):
        make_tor(config=data)


def test_strict_composition_rejects_cycle(make_tor):
    data = tor_config_data()
    for cls in data["classes"]:
        if cls["id"] == "o2_sensor":
            cls["params"].append(
                {"id": "owner", "type": "composition", "class": "ventilator", "strict": True}
            )
    for obj in data["objects"]:
        if obj["id"] == "sensor-101":
            obj["values"]["owner"] = ["vent-01"]
    with pytest.raises(ConfigError):
        make_tor(config=data)


# --- Доработка: meta и set_values (обновление технических замеров) ------
def test_meta_updates_measurement_on_transition(make_tor):
    runtime = make_tor()
    run(runtime, start(METROLOGIST, SENSOR_101))
    runtime.service.handle(act(METROLOGIST, SENSOR_101, "report_fault"))
    runtime.service.handle(act(METROLOGIST, SENSOR_101, "take_for_calibration"))
    result = runtime.service.handle(
        actm(METROLOGIST, SENSOR_101, "confirm_calibration", {"o2_reading": 99})
    )
    assert result.accepted
    assert result.state_before == "calibration" and result.state_after == "serviceable"
    assert runtime.objects[SENSOR_101].values["o2_reading"] == 99
    record = runtime.log.records[-1]
    assert record["meta"] == {"o2_reading": 99}
    # событие node_fault ушло незапущенному аппарату и не откатило источник
    events = event_records(runtime)
    assert any(
        r["event"] == "node_fault" and r["target"] == VENT
        and r["reason_code"] == "process_not_started"
        for r in events
    )
    assert state(runtime, SENSOR_101) == "serviceable"


def test_meta_condition_override_rejects_out_of_range(make_tor):
    runtime = make_tor()
    run(runtime, start(METROLOGIST, SENSOR_101))
    runtime.service.handle(act(METROLOGIST, SENSOR_101, "report_fault"))
    runtime.service.handle(act(METROLOGIST, SENSOR_101, "take_for_calibration"))

    refused = runtime.service.handle(
        actm(METROLOGIST, SENSOR_101, "confirm_calibration", {"o2_reading": 15})
    )
    assert refused.rejected
    assert refused.reason_code == "condition_not_met"
    assert state(runtime, SENSOR_101) == "calibration"

    accepted = runtime.service.handle(
        actm(METROLOGIST, SENSOR_101, "confirm_calibration", {"o2_reading": 98})
    )
    assert accepted.accepted
    assert runtime.objects[SENSOR_101].values["o2_reading"] == 98


def test_meta_value_missing_rejects_without_state_change(make_tor):
    runtime = make_tor()
    run(runtime, start(ENGINEER, VENT))
    runtime.service.handle(act(ENGINEER, VENT, "begin_maintenance"))
    refused = runtime.service.handle(act(ENGINEER, VENT, "sign_work"))
    assert refused.rejected
    assert refused.reason_code == "meta_value_missing"
    assert state(runtime, VENT) == "maintenance"


def test_meta_must_be_object(make_tor):
    runtime = make_tor()
    result = runtime.service.handle({
        "type": "action", "user": ENGINEER, "object": VENT,
        "action": "begin_maintenance", "meta": "not-a-dict",
    })
    assert result.error
    assert result.reason_code == "invalid_command"


def test_set_values_literal_value_applies(make_tor):
    data = tor_config_data()
    for tpl in data["processes"]:
        if tpl["id"] == "safety_valve_service":
            for tr in tpl["transitions"]:
                if tr.get("action") == "bench_test":
                    tr["set_values"] = [{"param": "opening_pressure", "value": 45}]
    runtime = make_tor(config=data)
    run(runtime, start(METROLOGIST, VALVE))
    runtime.service.handle(act(METROLOGIST, VALVE, "report_fault"))
    runtime.service.handle(act(METROLOGIST, VALVE, "take_for_bench_test"))
    result = runtime.service.handle(act(METROLOGIST, VALVE, "bench_test"))
    assert result.accepted
    assert runtime.objects[VALVE].values["opening_pressure"] == 45


# --- Доработка: разграничение прав по переходам --------------------------
def test_different_roles_in_same_state(make_tor):
    runtime = make_tor()
    run(runtime, start(ENGINEER, VENT))
    # в состоянии operating плановый ТОиР запускает только слесарь
    refused = runtime.service.handle(act(MANAGER, VENT, "begin_maintenance"))
    assert refused.rejected and refused.reason_code == "role_not_allowed"
    # вывести из эксплуатации может только руководитель
    denied = runtime.service.handle(act(ENGINEER, VENT, "decommission"))
    assert denied.rejected and denied.reason_code == "role_not_allowed"
    accepted = runtime.service.handle(act(MANAGER, VENT, "decommission"))
    assert accepted.accepted
    assert state(runtime, VENT) == "decommissioned"
    # действие в конечном состоянии отклоняется
    finished = runtime.service.handle(act(MANAGER, VENT, "decommission"))
    assert finished.rejected and finished.reason_code == "process_finished"


# --- Доработка: события и связи «состав ↔ процесс» -----------------------
def test_begin_maintenance_sends_events_to_all_nodes(make_tor):
    runtime = make_tor()
    run(runtime, start(ENGINEER, VENT),
        start(METROLOGIST, SENSOR_101), start(METROLOGIST, SENSOR_102),
        start(METROLOGIST, VALVE))
    result = runtime.service.handle(act(ENGINEER, VENT, "begin_maintenance"))
    assert result.accepted and state(runtime, VENT) == "maintenance"

    events = event_records(runtime)
    assert len(events) == 3
    by_target = {r["target"]: r for r in events}
    assert all(r["result"] == "accepted" for r in events)
    assert by_target[SENSOR_101]["event"] == "begin_maintenance"
    assert by_target[SENSOR_101]["state_after"] == "calibration"
    assert by_target[SENSOR_102]["state_after"] == "calibration"
    assert by_target[VALVE]["event"] == "begin_maintenance"
    assert by_target[VALVE]["state_after"] == "bench_test"
    command = next(
        r for r in runtime.log.records
        if r.get("command", {}).get("action") == "begin_maintenance"
    )
    assert all(r["caused_by"] == command["command_id"] for r in events)


def test_fault_event_automatically_moves_ventilator_to_maintenance(make_tor):
    runtime = make_tor()
    start_vent_cycle(runtime)
    runtime.service.handle(act(INSPECTOR, VENT, "sign_by_inspector"))
    runtime.service.handle(actm(MANAGER, VENT, "approve_launch", {"launch_date": "2024-03-15"}))
    assert state(runtime, VENT) == "operating"

    result = runtime.service.handle(
        actm(METROLOGIST, SENSOR_102, "report_fault", {"remark": "Показания кислорода 15%"})
    )
    assert result.accepted
    fault = next(r for r in event_records(runtime) if r["event"] == "node_fault")
    assert fault["source"] == SENSOR_102 and fault["target"] == VENT
    assert fault["state_before"] == "operating"
    assert fault["state_after"] == "maintenance"
    assert fault["result"] == "accepted"
    assert state(runtime, VENT) == "maintenance"


def test_inspector_requires_bench_test_not_visual_inspection(make_tor):
    runtime = make_tor()
    start_vent_cycle(runtime)
    # клапан забирают в ревизию и возвращают в исправные внешним осмотром,
    # а не стендовым испытанием: last_action остаётся visual_inspection
    runtime.service.handle(act(METROLOGIST, VALVE, "report_fault"))
    runtime.service.handle(act(METROLOGIST, VALVE, "take_for_bench_test"))
    runtime.service.handle(act(METROLOGIST, VALVE, "visual_inspection"))
    assert state(runtime, VALVE) == "serviceable"
    assert runtime.engine.repository.get(VALVE).last_action == "visual_inspection"
    # событие node_fault вернуло аппарат в ТОиР; подписываем работы повторно
    assert state(runtime, VENT) == "maintenance"
    runtime.service.handle(
        actm(ENGINEER, VENT, "sign_work", {"tidal_volume_check": 550, "circuit_pressure": 25})
    )

    refused = runtime.service.handle(act(INSPECTOR, VENT, "sign_by_inspector"))
    assert refused.rejected and refused.reason_code == "condition_not_met"
    assert state(runtime, VENT) == "inspection"

    # проверяющий возвращает аппарат на доработку: клапаны уходят в ревизию событием
    rework = runtime.service.handle(act(INSPECTOR, VENT, "return_for_rework"))
    assert rework.accepted and state(runtime, VENT) == "maintenance"
    revision = next(
        r for r in event_records(runtime) if r["event"] == "return_for_revision"
    )
    assert revision["target"] == VALVE and revision["result"] == "accepted"
    assert state(runtime, VALVE) == "bench_test"

    # после стендового испытания приёмка проходит
    runtime.service.handle(actm(METROLOGIST, VALVE, "bench_test", {"opening_pressure": 40}))
    runtime.service.handle(actm(ENGINEER, VENT, "sign_work", {"tidal_volume_check": 550, "circuit_pressure": 25}))
    accepted = runtime.service.handle(act(INSPECTOR, VENT, "sign_by_inspector"))
    assert accepted.accepted
    assert state(runtime, VENT) == "awaiting_launch"


def test_event_source_not_allowed(make_tor):
    data = tor_config_data()
    for tpl in data["processes"]:
        if tpl["id"] == "o2_sensor_service":
            for tr in tpl["transitions"]:
                if tr.get("on_event") == "begin_maintenance":
                    tr["source"] = "safety_valves"  # у датчика такой связи нет
    runtime = make_tor(config=data)
    run(runtime, start(ENGINEER, VENT), start(METROLOGIST, SENSOR_101))
    result = runtime.service.handle(act(ENGINEER, VENT, "begin_maintenance"))
    assert result.accepted
    failed = next(
        r for r in event_records(runtime) if r["target"] == SENSOR_101
    )
    assert failed["result"] == "rejected"
    assert failed["reason_code"] == "source_not_allowed"
    assert state(runtime, SENSOR_101) == "serviceable"
    assert state(runtime, VENT) == "maintenance"  # источник не откатывается


def test_event_set_values_from_meta_is_error(make_tor):
    data = tor_config_data()
    for tpl in data["processes"]:
        if tpl["id"] == "o2_sensor_service":
            for tr in tpl["transitions"]:
                if tr.get("on_event") == "begin_maintenance":
                    tr["set_values"] = [{"param": "o2_reading", "from_meta": "o2_reading"}]
    runtime = make_tor(config=data)
    run(runtime, start(ENGINEER, VENT), start(METROLOGIST, SENSOR_101))
    result = runtime.service.handle(act(ENGINEER, VENT, "begin_maintenance"))
    assert result.accepted
    failed = next(
        r for r in event_records(runtime) if r["target"] == SENSOR_101
    )
    assert failed["result"] == "error"
    assert failed["reason_code"] == "meta_not_supported"


# --- Сквозной сценарий журнала -------------------------------------------
def test_full_journal_scenario_reproduces(make_tor):
    runtime = make_tor()
    results = run_scenario(runtime)

    assert len(results) == 45
    assert sum(r.accepted for r in results) == 44
    assert sum(r.rejected for r in results) == 1
    assert sum(r.error for r in results) == 0

    records = runtime.log.records
    command_records = [r for r in records if r.get("type") is None]
    assert len(command_records) == 45
    refused = next(r for r in command_records if r["result"] == "rejected")
    assert refused["command"]["object"] == SENSOR_102
    assert refused["reason_code"] == "condition_not_met"
    assert refused["meta"]["o2_reading"] == 15

    events = event_records(runtime)
    assert len(events) == 12
    assert all(r["result"] == "accepted" for r in events)

    # повторный цикл над одной единицей: плановая запись марта и повторная в декабре
    vent_cycles = [
        r for r in command_records
        if r.get("command", {}).get("action") == "begin_maintenance"
        and r["command"]["object"] == VENT
    ]
    assert len(vent_cycles) == 2

    # финальные состояния: все аппараты в эксплуатации, узлы исправны
    assert state(runtime, "vent-01") == "operating"
    assert state(runtime, "vent-02") == "operating"
    assert state(runtime, "vent-03") == "operating"
    for object_id in ("sensor-101", "sensor-102", "sensor-201", "sensor-202", "sensor-301"):
        assert state(runtime, object_id) == "serviceable"
    for object_id in ("valve-501", "valve-502", "valve-503"):
        assert state(runtime, object_id) == "serviceable"

    # замеры обновлены по ходу процесса
    assert runtime.objects["vent-01"].values["tidal_volume_check"] == 580
    assert runtime.objects["vent-01"].values["circuit_pressure"] == 24
    assert runtime.objects[SENSOR_102].values["o2_reading"] == 96
    assert runtime.objects[VALVE].values["opening_pressure"] == 41

    assert not any(r.get("reason_code") == "internal_error" for r in records)


def test_scenario_log_traces_meta_and_events(make_tor):
    runtime = make_tor()
    run_scenario(runtime)
    records = runtime.log.records

    # журнальные метаданные: дата по графику, вид работ, дата пуска, замечание
    begin = next(
        r for r in records
        if r.get("command", {}).get("action") == "begin_maintenance"
        and r["command"]["object"] == VENT
    )
    assert begin["meta"]["planned_date"] == "2024-03-15"
    assert begin["meta"]["work_type"] == "плановый ТОиР"

    launch = next(
        r for r in records
        if r.get("command", {}).get("action") == "approve_launch"
        and r["command"]["object"] == VENT
        and r["meta"]["launch_date"] == "2024-12-10"
    )
    assert launch["result"] == "accepted"

    rework = next(
        r for r in records if "remark" in r.get("meta", {})
    )
    assert rework["meta"]["remark"] == "Датчик ДК-102 отрегулирован, показания 15% -> 96%"

    # обновление замера датчика: было 93, стало 96 (видно по meta в логе)
    calibration = next(
        r for r in records
        if r.get("command", {}).get("action") == "confirm_calibration"
        and r["command"]["object"] == SENSOR_102
        and r["meta"]["o2_reading"] == 96
    )
    assert calibration["result"] == "accepted"

    # событие node_fault прослеживается до команды report_fault через caused_by
    fault_command = next(
        r for r in records if r.get("command", {}).get("action") == "report_fault"
    )
    fault_event = next(r for r in event_records(runtime) if r["event"] == "node_fault")
    assert fault_event["caused_by"] == fault_command["command_id"]
    assert fault_event["source"] == SENSOR_102
    assert fault_event["target"] == VENT
    assert fault_event["result"] == "accepted"


def test_scenario_json_commands_are_valid_json():
    for line in TOR_SCENARIO_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        command = json.loads(line)
        assert isinstance(command, dict)
        assert command["type"] in {"start", "action"}