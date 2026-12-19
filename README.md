# Управление заказом на поставку стандартной продукции

Реализация заданий 3-1-1 «Приёмы моделирования бизнес-логики» и 3-1-2 «Приёмы
моделирования взаимодействующих процессов», вариант 3.
Система исполняет бизнес-процессы над заранее описанными объектами предметной
области. Классы, параметры, объекты, пользователи, роли, шаблоны процессов, а
также связи объектов, условия по связанным процессам и правила обработки
событий задаются в YAML; общий исполнитель не содержит названий состояний,
действий и правил конкретного варианта.

## Требования

- Python 3.12+
- PyYAML
- pytest для запуска тестов

Зависимости зафиксированы в `requirements.txt`. Рекомендуется виртуальное
окружение:

Windows (PowerShell):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

Linux/macOS:

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
```

Если активация окружения не нужна, можно вызывать интерпретатор напрямую:
`.\.venv\Scripts\python.exe -m ...` (Windows) или `.venv/bin/python -m ...`
(Linux/macOS).

## Быстрый запуск

Интерактивная консоль:

```bash
python -m app --config config/purchase_order.yaml --journal var/journal.jsonl
```

Сценарий из файла:

```bash
python -m app \
  --config config/purchase_order.yaml \
  --journal var/journal.jsonl \
  --script commands/demo.txt
```

Демонстрация отказов и возвратов:

```bash
python -m app \
  --config config/purchase_order.yaml \
  --journal var/journal.jsonl \
  --script commands/refusals.txt
```

Демонстрация отложенных веток и возврата из решения о выполнении:

```bash
python -m app \
  --config config/purchase_order.yaml \
  --journal var/journal.jsonl \
  --script commands/deferred.txt
```

Демонстрация взаимодействия двух процессов (задание 3-1-2):

```bash
python -m app \
  --config config/purchase_order.yaml \
  --journal var/interaction.jsonl \
  --script commands/interactions.txt
```

Журнал дописывается в конец файла. Для чистого прогона используйте новый путь
или удалите старый журнал.

## Интерактивная консоль

После запуска программа загружает конфигурацию, создаёт объекты и шаблоны, но не
запускает процессы. Доступны команды:

```text
start <пользователь> <объект>
action <пользователь> <объект> <действие>
state <объект>
objects
users
processes
help
quit
```

Пример:

```text
> start ivanov order-main
accepted: — -> registration

> action ivanov order-main submit
accepted: registration -> composition_approval

> action petrov order-main approve
accepted: composition_approval -> price_approval

> action petrov order-main approve
rejected: В состоянии 'price_approval' требуется одна из ролей: pricing_department

> quit
```

Команды `start` и `action` можно вводить и в JSON-формате:

```json
{"type":"start","user":"ivanov","object":"order-main"}
{"type":"action","user":"petrov","object":"order-main","action":"approve"}
```

Формат ввода выбирается параметром `--format auto|text|json`. По умолчанию
`auto`: строка, начинающаяся с `{`, разбирается как JSON, остальные — как
текстовая команда.

## Предметная модель

Классы:

- `purchase_order` — базовый заказ: `priority` (`string`), `total_amount`
  (`decimal`), `delivery_days` (`integer`), `payment_terms` (`string`);
- `order_item` — позиция заказа: `product_code` (`string`), `quantity`
  (`integer`), `unit_price` (`decimal`);
- `standard_order` — наследует `purchase_order`, переопределяет
  `delivery_days` диапазоном 1–30 и значением по умолчанию 14, добавляет
  состав `items` из объектов `order_item`;
- `customer_company` — компания-заказчик: `name` (`string`).

Поддерживаются типы параметров `integer`, `decimal`, `string` и состав.
Для числовых типов задаются необязательные границы `min`/`max` и `default`;
целочисленные параметры не принимают дробных значений. Полная валидация
произвольной конфигурации не требуется, но типы проверяются при загрузке.

Реализованы оба механизма объектной модели:

- **наследование параметров** — `standard_order` наследует параметры
  `purchase_order`; переопределённое описание `delivery_days` заменяет
  родительское целиком, тип сохраняется;
- **составность** — `standard_order.items` хранит ссылки на заранее
  загруженные объекты `order_item`; количество проверяется предикатом с
  агрегатором `all`.

Незаданный состав и явный `null` для состава нормализуются в пустой список.
Для скалярных параметров явный `null` остаётся незаданным значением и не
заменяется на `default`.

Готовые объекты описаны в `config/purchase_order.yaml`. Например,
`order-main` проходит основной маршрут, `order-empty-items` и
`order-bad-items` дают отказ по условию состава, `order-long-delivery`
проверяет переопределённый диапазон срока поставки, `order-express`
проверяет второй дизъюнкт условия цены.

Для задания 3-1-2 добавлены объекты `company-main` (класс `customer_company`)
и `order-interactive` (класс `standard_order`) с именованными связями
`customer`/`orders`; они описаны в разделе «Взаимодействие процессов».

## Шаблон процесса

Шаблон `purchase_order_process` привязан к классу `standard_order`. Состояния:
`registration`, `composition_approval`, `price_approval`, `delivery_approval`,
`payment_approval`, `deferred_review`, `execution_decision`, `execution`,
`deferred_execution`, `completed`. Начальное состояние — `registration`,
конечное — `completed`. Роли состояний перечислены в
`config/purchase_order.yaml`: продажи, согласование состава, цены, поставки,
оплаты, рассмотрение отложенных заказов и исполнение.

Второй шаблон `customer_company_process` привязан к классу `customer_company`
и описывает проверку компании-заказчика. Состояния `checking` (начальное) и
`verified`; действия `approve` (проверка пройдена) и `revise` (повторная
проверка). Этот процесс рассмотрен в разделе «Взаимодействие процессов».

Диаграмма состояний соответствует рис. 3 задания:

```mermaid
stateDiagram-v2
    [*] --> registration
    registration --> composition_approval : завершено
    composition_approval --> price_approval : согласовано
    composition_approval --> deferred_review : отложить
    price_approval --> delivery_approval : согласовано
    price_approval --> composition_approval : коррекция
    price_approval --> deferred_review : отложить
    delivery_approval --> payment_approval : согласовано
    delivery_approval --> composition_approval : коррекция
    delivery_approval --> deferred_review : отложить
    payment_approval --> execution_decision : согласовано
    payment_approval --> composition_approval : коррекция
    payment_approval --> deferred_review : отложить
    deferred_review --> composition_approval : продолжить рассмотрение
    execution_decision --> execution : выполнять
    execution_decision --> composition_approval : вернуть на согласование
    execution_decision --> deferred_execution : отложить рассмотрение
    deferred_execution --> execution_decision : рассмотреть повторно
    execution --> deferred_execution : отложить выполнение
    execution --> completed : завершено
    completed --> [*]
```

Действия:

- `submit` — регистрация → согласование состава;
- `approve` — согласование текущего этапа;
- `correct` — возврат на согласование состава из согласований цены, поставки
  и оплаты;
- `defer` — отложить рассмотрение из любого этапа согласования либо отложить
  выполнение из решения о выполнении и из самого выполнения;
- `resume` — продолжить рассмотрение: из `deferred_review` обратно в
  `composition_approval`;
- `return` — вернуть на согласование состава из решения о выполнении;
- `execute` — принять заказ к выполнению;
- `reconsider` — рассмотреть повторно: из `deferred_execution` обратно в
  `execution_decision`;
- `complete` — завершить выполнение.

Условия заданы в ДНФ. Например, условие согласования цены:

```text
(amount_ok И prepayment_ok) ИЛИ
(amount_ok И НЕ prepayment_ok И express)
```

Условие состава:

```text
has_items И items_quantity_ok
```

где `items_quantity_ok` проверяет `items.quantity` оператором `in_range` с
агрегатором `all`.

## Обработка команд

Каждая команда проходит один путь:

```text
файл или stdin
  -> CLI
  -> ProcessService.handle
  -> ProcessEngine.start / act
  -> проверки пользователя, объекта, шаблона, процесса, роли и условий
  -> CommandResult
  -> AuditLog (одна запись на команду)
  -> drain_events: очередь событий
  -> AuditLog (отдельная запись на каждую попытку доставки)
  -> консоль
```

Команды `state`, `objects`, `users`, `processes`, `help` и `quit` обслуживают
консоль и в журнал не записываются: он фиксирует только обработку `start` и
`action` и порождённые ими события. Строки, начинающиеся с `#`, считаются
комментариями и пропускаются.

Порядок проверки действия:

1. пользователь существует;
2. объект существует;
3. процесс запущен;
4. для класса объекта есть шаблон;
5. состояние процесса описано в шаблоне;
6. состояние не конечное;
7. существует переход по паре «состояние, действие»;
8. у пользователя есть роль текущего состояния;
9. условие перехода истинно;
10. подходит ровно один переход.

Если подходит несколько переходов, возвращается ошибка неоднозначности, а
состояние не меняется. При отказе или ошибке состояние также не меняется.
Непредвиденное исключение при выполнении команды перехватывается, попадает в
журнал с кодом `internal_error`, состояние процесса остаётся прежним.

Если успешный переход задаёт отправку события (`emit`), после изменения
состояния источника событие ставится в очередь. Получатели определяются по
связи отправителя, а причину неудачной доставки (например,
`process_not_started` или `process_finished`) получает запись журнала;
процесс-источник при этом не откатывается. Подробнее — в разделе
«Взаимодействие процессов».

## Устройство программы

Основные классы:

```mermaid
classDiagram
    class ClassRegistry
    class ParamDef
    class DomainObject
    class ProcessTemplate
    class StateDef
    class TransitionDef
    class ProcessInstance
    class ProcessRepository
    class TemplateCatalog
    class ProcessEngine
    class ProcessService
    class Predicate
    class AggregateRegistry
    class AuditLog
    class PendingEvent
    class EventResult

    ClassRegistry "1" o-- "*" ParamDef
    DomainObject "*" --> "1" ClassRegistry : class_id
    DomainObject "1" o-- "*" DomainObject : links
    ProcessTemplate "1" o-- "*" StateDef
    ProcessTemplate "1" o-- "*" TransitionDef
    TransitionDef "*" --> "*" Predicate : condition
    TemplateCatalog "1" o-- "*" ProcessTemplate
    ProcessRepository "1" o-- "*" ProcessInstance
    ProcessEngine --> ClassRegistry
    ProcessEngine --> TemplateCatalog
    ProcessEngine --> ProcessRepository
    ProcessEngine --> AggregateRegistry
    ProcessEngine "1" o-- "*" PendingEvent : очередь событий
    ProcessEngine "1" o-- "*" EventResult : доставка событий
    ProcessService --> ProcessEngine
    ProcessService --> AuditLog
```

Архитектурные решения:

- **Type Object.** `ClassRegistry` и `ParamDef` описывают классы и параметры
  данными, а `DomainObject` хранит только класс и значения.
- **Табличный автомат.** `ProcessTemplate.by_key` индексирует переходы по паре
  «состояние, действие», а `by_event_key` — переходы по паре
  «состояние, событие»; `ProcessEngine` не содержит имён конкретного
  варианта и одинаково исполняет любой шаблон из конфигурации.
- **Interpreter.** `compile_condition` строит дерево `Or(And(...))` с `Not`;
  строки конфигурации не исполняются как код.
- **Strategy.** `AggregateRegistry` — словарь «имя → функция»; выбранный
  агрегатор (`all` или `any`) подставляется по полю `aggregate`.
- **Наблюдатель событий.** `ProcessEngine` хранит очередь `PendingEvent` и
  разбирает её методом `drain_events`; попытка доставки описывается
  `EventResult`. Успешный переход с полем `emit` ставит событие в очередь, а
  обработка события в шаблоне получателя задаётся переходом
  `on_event`/`source` и не меняет `last_action` получателя.
- **Внедрение зависимости.** `ProcessService` получает `AuditLog` извне:
  в CLI используется JSONL-журнал, в тестах — журнал в памяти.

Раздел 5 задания назван рекомендацией, поэтому вместо буквального набора
классов `Command`, `StateMachine`, `Context`, `InterpreterClient` их роли
выполняют `ProcessService`, `ProcessTemplate`/`ProcessEngine`, `EvalContext` и
`compile_condition`.

## Журнал

Журнал ведётся в JSONL: один JSON-объект на строку. Записываются успех,
отказ и ошибка, включая некорректные команды. Пример записи:

```json
{
  "command": {"type": "action", "user": "petrov", "object": "order-main", "action": "approve"},
  "user": "petrov",
  "object": "order-main",
  "state_before": "composition_approval",
  "state_after": "composition_approval",
  "result": "rejected",
  "reason": "Условие перехода не выполнено",
  "reason_code": "condition_not_met"
}
```

Поля `state_before` и `state_after` при отказе совпадают. Для успешного запуска
`state_before` равен `null`. При вводе из консоли или файла дополнительно
сохраняется поле `raw` с исходной строкой команды. Журнал не используется для
восстановления процессов: после перезапуска объекты загружаются заново, а
запущенных процессов нет.

Попытки доставки событий пишутся отдельными записями с полем `type: "event"`.
Их поля: `event_id`, `caused_by` (команда-источник), `event`, `source`,
`target`, `state_before`, `state_after`, `result` и `reason`. Пример:

```json
{
  "type": "event",
  "event_id": "evt-1a2b3c4d5e",
  "caused_by": "cmd-9f8e7d6c5b",
  "event": "customer_changed",
  "source": "company-main",
  "target": "order-interactive",
  "state_before": "composition_approval",
  "state_after": "registration",
  "result": "accepted",
  "reason": null
}
```

Поле `caused_by` связывает событие с исходной командой, поэтому по журналу
можно проследить всю цепочку «команда → событие → реакция».

## Тесты

После активации виртуального окружения:

```bash
python -m pytest -q
```

В Windows без активации:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Полный прогон даёт 73 успешно пройденных теста.

Тесты проверяют:

- основной маршрут до `completed`;
- возврат `correct` на согласование состава;
- возврат `return` из решения о выполнении;
- отказ по роли при запуске и при действии, неизменность состояния;
- отказ по условию для пустого состава и позиции вне диапазона;
- агрегатор `all` и различие `all`/`any`;
- наследование и переопределение `delivery_days`;
- типы `integer` и `decimal`, отказ при неверном типе значения;
- значения по умолчанию, явный `null` и пустой/отсутствующий состав;
- повторный запуск и действие в конечном состоянии;
- отложенное рассмотрение из каждого этапа согласования и возврат `resume`;
- отложенное выполнение и возврат `reconsider` в решение о выполнении;
- экспресс-заказ с постоплатой и превышение суммы;
- неоднозначный переход и неподдерживаемый агрегатор;
- записи журнала в памяти и в JSONL-файле, включая отказ;
- непредвиденное исключение: запись `internal_error` и неизменность состояния;
- некорректные команды и разбор JSON.

Тесты задания 3-1-2 (`tests/test_interaction.py`) дополнительно проверяют:

- условие по состоянию и последнему действию связанного процесса: отказ, затем
  успех после изменения связанного процесса и повторной команды;
- порождение события успешным переходом и изменение процесса получателя;
- отсутствие событий при отказе исходного действия;
- отказ доставки незапущенному или завершённому получателю без отката
  источника, с причиной в журнале;
- запись события с полем `caused_by` и прослеживаемость цепочки по журналу.

## Структура проекта

```text
app/
  __main__.py        запуск python -m app
  cli.py             интерактивная консоль и режим сценария
  config_loader.py   загрузка YAML и сборка компонентов
  classes.py         реестр классов и наследование
  objects.py         загрузка объектов и составов
  predicates.py      предикаты и агрегаторы
  expressions.py     дерево ДНФ
  templates.py       шаблоны процессов
  engine.py          табличный автомат и экземпляры процессов
  service.py         единая точка обработки команд
  journal.py         JSONL-журнал и журнал в памяти
config/
  purchase_order.yaml
commands/
  demo.txt
  refusals.txt
  deferred.txt
  interactions.txt
  interaction_demo.txt
tests/
  test_config.py       загрузка конфигурации и шаблоны
  test_predicates.py   операторы, состав и агрегаторы
  test_main_route.py   основной маршрут процесса
  test_refusals.py     отказы, возвраты и механизмы объектной модели
  test_journal.py      журнал и разбор команд
  test_cli.py          консоль и режим сценария
  test_interaction.py  взаимодействие процессов (3-1-2)
```

## Ограничения

- нет графического интерфейса (будет добавлен), аутентификации и проверки пароля;
- нет СУБД, очереди и восстановления процессов из журнала;
- рабочие состояния хранятся только в памяти;
- в конфигурации используется два шаблона (по одному на класс `standard_order`
  и `customer_company`); код поддерживает несколько шаблонов — не более одного
  на класс;
- составность поддерживает один уровень вложенности;
- события доставляются «без отката»: неудачная доставка не отменяет переход
  источника, а только фиксируется в журнале;
- оператор `links_empty` не различает отсутствующую и пустую связь — для
  условия `no_customer_link` это несущественно;
- полная валидация произвольной конфигурации не выполняется, но критичные
  ошибки (неизвестный агрегатор, дубли шаблонов, отсутствие начального
  состояния, неизвестные ссылки) обнаруживаются при загрузке.

## Взаимодействие процессов (задание 3-1-2)

Задание 3-1-2 расширяет систему средствами координации нескольких процессов:
условиями по состоянию и последнему успешному действию связанных процессов и
передачей событий между ними. Связи, условия и правила обработки событий
задаются конфигурацией. Функциональность и разделение модели и механизма
исполнения из 3-1-1 сохранены.

Взаимодействуют два процесса:

- `purchase_order_process` над классом `standard_order` (объект
  `order-interactive`);
- `customer_company_process` над классом `customer_company` (объект
  `company-main`).

### Связи объектов

У объекта можно задать именованные направленные связи (`links`):

```yaml
objects:
  - id: order-interactive
    class: standard_order
    values:
      priority: normal
      total_amount: 250000
      delivery_days: 10
      payment_terms: prepayment
      items: [item-1, item-2]
    links:
      customer: [company-main]
  - id: company-main
    class: customer_company
    values:
      name: ООО «Ромашка»
    links:
      orders: [order-interactive]
```

Связь `customer` у заказа указывает на компанию-заказчика, а связь `orders` у
компании — на её заказы. Связи заданы явно и независимо; объявлять их
параметрами классов не нужно.

### Условия по связанным процессам

Предикат с полем `process` проверяет процесс, связанный с текущим объектом.
Поле `field` выбирает проверяемое значение (`state` — текущее состояние,
`last_action` — последнее успешное пользовательское действие), `op` — оператор
(`=` или `!=`), `value` — требуемое значение, `aggregate` — агрегатор (`all`
или `any`). Если связанного процесса нет, `last_action` пуст или связь пуста,
условие ложно.

```yaml
predicates:
  - id: customer_verified
    process: customer
    field: state
    op: "="
    value: verified
    aggregate: all
  - id: customer_approved
    process: customer
    field: last_action
    op: "="
    value: approve
    aggregate: all
```

Проверка того, что связь пуста, задаётся оператором `links_empty`:

```yaml
  - id: no_customer_link
    op: links_empty
    link: customer
```

Эти предикаты входят в ту же ДНФ, что и предикаты по параметрам. Переход из
`execution_decision` в `execution` разрешён либо заказу без связанного
заказчика (как в 3-1-1), либо заказу с заказчиком только после его проверки и
одобрения:

```yaml
condition:
  - [has_items, delivery_in_range, no_customer_link]
  - [has_items, delivery_in_range, customer_verified, customer_approved]
```

### Передача и обработка событий

Успешный переход может порождать событие блоком `emit`. В шаблоне заказчика
действие `revise` возвращает его в `checking` и отправляет событие
`customer_changed` по связи `orders`:

```yaml
- from: verified
  action: revise
  to: checking
  emit:
    - event: customer_changed
      to: orders
```

В шаблоне получателя реакция на событие задаётся переходом с полями
`on_event` и `source`: `on_event` — имя события, `source` — связь адресата, по
которой проверяется отправитель. Такой переход выполняется без команды
пользователя:

```yaml
- from: composition_approval
  on_event: customer_changed
  source: customer
  to: registration
- from: execution_decision
  on_event: customer_changed
  source: customer
  to: registration
```

Событие `customer_changed` автоматически возвращает заказ из
`composition_approval` или `execution_decision` в `registration`. Обработка
события не является пользовательским действием и не меняет `last_action`
получателя.

### Доставка событий и журнал

События обрабатываются после команды единой очередью в порядке создания;
событие, порождённое получателем, добавляется в конец и обрабатывается в том
же проходе. Для каждой попытки доставки в журнал пишется отдельная запись с
полем `type: "event"` (пример — в разделе «Журнал»). Неудачная доставка
(получатель не запущен — `process_not_started`, завершён — `process_finished`,
нет подходящего перехода — `event_not_allowed`) не откатывает
процесс-источник и не мешает другим получателям: причина фиксируется в записи
события. Отклонённый исходный переход события не порождает. Поле `caused_by`
связывает событие с исходной командой, поэтому по журналу прослеживается
цепочка «команда → событие → реакция».

### Сценарии взаимодействия

Сценарии собраны в `commands/interactions.txt` и
`commands/interaction_demo.txt`. Запуск:

```bash
python -m app \
  --config config/purchase_order.yaml \
  --journal var/interaction.jsonl \
  --script commands/interactions.txt
```

Проверяются пять обязательных сценариев:

1. отказ зависимого перехода при невыполненном условии, затем успех после
   изменения связанного процесса и повторной команды;
2. порождение события успешным переходом и изменение процесса получателя;
3. отсутствие событий при отказе исходного действия;
4. отказ доставки незапущенному получателю: источник не откатывается, причина
   есть в журнале;
5. прослеживаемость команды и порождённого ею события по журналу.

Например, пока заказчик в `checking`, команда `execute` заказа отклоняется;
после `approve` заказчика и повторной команды переход выполняется. Действие
`revise` заказчика порождает `customer_changed`, который возвращает заказ в
`registration` без команды менеджера.

### Графический интерфейс

```bash
python -m app --config config/purchase_order.yaml --journal var/journal.jsonl --gui
```

Окно GUI:

- **Сверху** — выпадающий список пользователей и кнопка
  «➕ Зарегистрировать»;
- **Слева** — таблица объектов: ID, класс, текущее состояние процесса;
- **Справа** — карточка выбранного объекта:
  - если процесс не запущен — кнопка «▶ Запустить процесс»
    (появляется, только если у текущего пользователя есть одна
    из ролей `create_roles` шаблона);
  - если процесс идёт — кнопки всех действий шаблона для текущего
    состояния. Кнопки, роль для которых не подходит пользователю,
    не показываются; кнопки, у которых не выполнены условия
    перехода, показаны, но заблокированы;
  - под кнопками — журнал всех операций и обработанных событий;
- **Снизу** — статус-строка.

Регистрация пользователя:

- открывается модальное окно;
- обязательно указать уникальный ID и хотя бы одну роль;
- список ролей формируется из `runtime.roles` (то есть из раздела
  `roles` конфигурационного YAML), поэтому попытка указать
  несуществующую роль физически невозможна;
- созданный пользователь сразу появляется в выпадающем списке.

Зарегистрированные пользователи хранятся **только в памяти** текущей
сессии. Если нужна постоянная регистрация — добавьте запись
в раздел `users` конфигурации.

Команды CLI (в том числе `--script` и интерактивный режим) работают
как раньше; GUI — это лишь дополнительный режим.