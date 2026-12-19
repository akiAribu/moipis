"""Графический интерфейс на Tkinter для системы исполнения процессов.

Запускается так:
    python -m app --config config/purchase_order.yaml --gui

Возможности:
- выбрать текущего пользователя или зарегистрировать нового
  (роли валидируются по конфигу);
- слева — список объектов с их классами и текущими состояниями;
- справа — карточка выбранного объекта: состояние, кнопки доступных
  действий (с учётом роли и условий), история операций и событий.

Все действия проходят через ProcessService.handle(), поэтому журнал,
проверки ролей, условий и событийная очередь работают точно так же,
как в CLI.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk, messagebox
from typing import Any

from .predicates import EvalContext
from .config_loader import Runtime, persist_users
from .models import (
    CommandResult,
    DomainObject,
    ProcessInstance,
    ProcessTemplate,
    User,
)
from pathlib import Path

class GUIApp:
    """Главное окно приложения."""

    def __init__(self, runtime: Runtime, root: tk.Tk) -> None:
        self.runtime = runtime
        self.root = root
        self.current_user_id: str | None = None
        self.current_object_id: str | None = None

        root.title("Бизнес-процессы: графический интерфейс")
        root.geometry("1280x800")
        root.minsize(1000, 640)

        self._build_ui()
        self._refresh_users()
        self._refresh_objects()

    # ------------------------------------------------------------ построение
    def _build_ui(self) -> None:
        menubar = tk.Menu(self.root)
        self.root.configure(menu=menubar)

        file_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Файл", menu=file_menu)
        file_menu.add_command(label="Обновить (F5)", command=self._refresh_all)
        file_menu.add_separator()
        file_menu.add_command(label="Выход", command=self.root.destroy)

        help_menu = tk.Menu(menubar, tearoff=0)
        menubar.add_cascade(label="Справка", menu=help_menu)
        help_menu.add_command(label="О программе", command=self._show_about)

        self.root.bind("<F5>", lambda _e: self._refresh_all())

        # ---- панель инструментов ----
        toolbar = ttk.Frame(self.root, padding=8)
        toolbar.pack(fill=tk.X)

        ttk.Label(
            toolbar,
            text="Пользователь:",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(side=tk.LEFT)

        self.user_var = tk.StringVar()
        self.user_combo = ttk.Combobox(
            toolbar, textvariable=self.user_var, state="readonly", width=50
        )
        self.user_combo.pack(side=tk.LEFT, padx=8)
        self.user_combo.bind("<<ComboboxSelected>>", self._on_user_change)

        ttk.Button(
            toolbar,
            text="➕ Зарегистрировать",
            command=self._open_register,
        ).pack(side=tk.LEFT, padx=4)

        # ---- основная область ----
        paned = ttk.PanedWindow(self.root, orient=tk.HORIZONTAL)
        paned.pack(fill=tk.BOTH, expand=True, padx=8, pady=(0, 8))

        left = ttk.LabelFrame(paned, text="Объекты предметной области", padding=4)
        paned.add(left, weight=1)

        cols = ("class", "state")
        self.objects_tree = ttk.Treeview(
            left, columns=cols, show="tree headings", selectmode="browse"
        )
        self.objects_tree.heading("#0", text="ID")
        self.objects_tree.heading("class", text="Класс")
        self.objects_tree.heading("state", text="Состояние")
        self.objects_tree.column("#0", width=170)
        self.objects_tree.column("class", width=150)
        self.objects_tree.column("state", width=170)

        tree_scroll = ttk.Scrollbar(
            left, orient="vertical", command=self.objects_tree.yview
        )
        self.objects_tree.configure(yscrollcommand=tree_scroll.set)
        self.objects_tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        tree_scroll.pack(side=tk.RIGHT, fill=tk.Y)
        self.objects_tree.bind("<<TreeviewSelect>>", self._on_object_select)

        right = ttk.Frame(paned)
        paned.add(right, weight=2)

        header = ttk.Frame(right)
        header.pack(fill=tk.X)
        self.obj_title = ttk.Label(
            header,
            text="Объект не выбран",
            font=("TkDefaultFont", 13, "bold"),
        )
        self.obj_title.pack(anchor=tk.W)
        self.obj_subtitle = ttk.Label(header, text="", foreground="gray")
        self.obj_subtitle.pack(anchor=tk.W)

        state_frame = ttk.LabelFrame(right, text="Текущее состояние", padding=8)
        state_frame.pack(fill=tk.X, pady=8)
        self.state_label = ttk.Label(
            state_frame, text="—", font=("TkDefaultFont", 12)
        )
        self.state_label.pack(anchor=tk.W)
        self.state_detail = ttk.Label(state_frame, text="", foreground="gray")
        self.state_detail.pack(anchor=tk.W)

        self.actions_frame = ttk.LabelFrame(
            right, text="Доступные действия", padding=8
        )
        self.actions_frame.pack(fill=tk.X, pady=(0, 8))
        self.actions_inner = ttk.Frame(self.actions_frame)
        self.actions_inner.pack(fill=tk.X)

        hist_frame = ttk.LabelFrame(right, text="История операций", padding=4)
        hist_frame.pack(fill=tk.BOTH, expand=True)
        self.history = tk.Text(
            hist_frame, height=10, wrap=tk.WORD, state=tk.DISABLED
        )
        self.history.tag_configure("ok", foreground="#006400")
        self.history.tag_configure("err", foreground="#b00020")
        self.history.tag_configure("event", foreground="#1a4f9c")
        self.history.tag_configure("event-err", foreground="#b36b00")
        hist_scroll = ttk.Scrollbar(
            hist_frame, orient="vertical", command=self.history.yview
        )
        self.history.configure(yscrollcommand=hist_scroll.set)
        self.history.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        hist_scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.status_var = tk.StringVar(value="Готово")
        ttk.Label(
            self.root,
            textvariable=self.status_var,
            relief=tk.SUNKEN,
            anchor=tk.W,
        ).pack(fill=tk.X, side=tk.BOTTOM)

    # --------------------------------------------------------- обновление
    def _refresh_all(self) -> None:
        self._refresh_users()
        self._refresh_objects()
        self._refresh_object_panel()

    def _refresh_users(self) -> None:
        values: list[str] = []
        for uid, user in self.runtime.users.items():
            roles = ", ".join(user.roles) if user.roles else "—"
            values.append(f"{uid}  —  {user.name}   [{roles}]")
        self.user_combo["values"] = values
        if self.current_user_id and self.current_user_id in self.runtime.users:
            idx = list(self.runtime.users).index(self.current_user_id)
            self.user_combo.current(idx)

    def _refresh_objects(self) -> None:
        selected_id = self.current_object_id
        self.objects_tree.delete(*self.objects_tree.get_children())
        for oid, obj in self.runtime.objects.items():
            instance = self.runtime.engine.repository.get(oid)
            state = instance.state if instance else "—"
            self.objects_tree.insert(
                "", tk.END, iid=oid, text=oid,
                values=(obj.class_id, state),
            )
        if selected_id and selected_id in self.runtime.objects:
            self.objects_tree.selection_set(selected_id)
            self.objects_tree.focus(selected_id)

    def _refresh_object_panel(self) -> None:
        for w in self.actions_inner.winfo_children():
            w.destroy()

        if self.current_object_id is None:
            self.obj_title.config(text="Объект не выбран")
            self.obj_subtitle.config(text="")
            self.state_label.config(text="—")
            self.state_detail.config(text="")
            return

        obj = self.runtime.objects[self.current_object_id]
        template = self.runtime.templates.for_class(obj.class_id)
        instance = self.runtime.engine.repository.get(self.current_object_id)

        self.obj_title.config(text=obj.id)
        self.obj_subtitle.config(text=f"Класс: {obj.class_id}")

        if instance is not None:
            state_def = template.states.get(instance.state) if template else None
            state_title = state_def.title if state_def else "?"
            self.state_label.config(text=f"{instance.state}  ({state_title})")
            if state_def and state_def.final:
                self.state_detail.config(text="Процесс завершён")
            elif instance.last_action:
                self.state_detail.config(
                    text=f"Последнее действие: {instance.last_action}"
                )
            else:
                self.state_detail.config(text="")
        else:
            self.state_label.config(text="Процесс не запущен")
            self.state_detail.config(text="")

        if template is None:
            self._add_info("Для класса нет шаблона процесса")
            return

        if self.current_user_id is None:
            self._add_info("Выберите пользователя сверху")
            return

        user = self.runtime.users[self.current_user_id]

        if instance is None:
            self._build_start_controls(user, template)
        else:
            self._build_action_controls(user, obj, template, instance)

    def _build_start_controls(
        self, user: User, template: ProcessTemplate
    ) -> None:
        if not (set(user.roles) & set(template.create_roles)):
            self._add_info(
                "Нет прав на запуск. Требуется роль: "
                + (", ".join(template.create_roles) or "—")
            )
            return
        ttk.Button(
            self.actions_inner,
            text="▶  Запустить процесс",
            command=self._do_start,
        ).pack(anchor=tk.W, pady=2)

    def _build_action_controls(
        self,
        user: User,
        obj: DomainObject,
        template: ProcessTemplate,
        instance: ProcessInstance,
    ) -> None:
        state_def = template.states.get(instance.state)
        if state_def is None:
            self._add_info(
                f"Состояние {instance.state!r} не описано в шаблоне"
            )
            return
        if state_def.final:
            self._add_info("Процесс завершён — действий нет")
            return
        if not (set(user.roles) & set(state_def.roles)):
            self._add_info(
                "В этом состоянии нужна роль: "
                + (", ".join(state_def.roles) or "—")
            )
            return

        candidates: dict[str, list[Any]] = {}
        for (st, action_id), transitions in template.by_key.items():
            if st == instance.state:
                candidates.setdefault(action_id, []).extend(transitions)

        if not candidates:
            self._add_info(
                "В этом состоянии нет действий, доступных пользователю"
            )
            return

        context = self._make_context(obj)
        any_enabled = False
        for action_id in sorted(candidates):
            transitions = candidates[action_id]
            title = template.actions.get(action_id, action_id)
            enabled = any(t.condition.evaluate(context) for t in transitions)
            btn = ttk.Button(
                self.actions_inner,
                text=title,
                command=lambda a=action_id: self._do_action(a),
            )
            if not enabled:
                btn.state(["disabled"])
            else:
                any_enabled = True
            btn.pack(anchor=tk.W, pady=2)

        if not any_enabled:
            self._add_info(
                "Все действия в этом состоянии сейчас недоступны по условиям"
            )

    def _add_info(self, text: str) -> None:
        ttk.Label(
            self.actions_inner, text=text, foreground="gray"
        ).pack(anchor=tk.W)

    def _make_context(self, obj: DomainObject) -> EvalContext:
        return EvalContext(
            object=obj,
            registry=self.runtime.registry,
            objects=self.runtime.objects,
            aggregates=self.runtime.aggregates,
            repository=self.runtime.engine.repository,
        )

    # ---------------------------------------------------------- обработчики
    def _on_user_change(self, _event: Any = None) -> None:
        idx = self.user_combo.current()
        if idx < 0:
            return
        self.current_user_id = list(self.runtime.users)[idx]
        self._refresh_object_panel()

    def _on_object_select(self, _event: Any = None) -> None:
        sel = self.objects_tree.selection()
        if not sel:
            return
        self.current_object_id = sel[0]
        self._refresh_object_panel()

    def _do_start(self) -> None:
        if not (self.current_user_id and self.current_object_id):
            return
        command = {
            "type": "start",
            "user": self.current_user_id,
            "object": self.current_object_id,
        }
        result = self.runtime.service.handle(command)
        self._show_result(command, result)
        self._refresh_objects()
        self._refresh_object_panel()

    def _do_action(self, action_id: str) -> None:
        if not (self.current_user_id and self.current_object_id):
            return
        command = {
            "type": "action",
            "user": self.current_user_id,
            "object": self.current_object_id,
            "action": action_id,
        }
        result = self.runtime.service.handle(command)
        self._show_result(command, result)
        self._refresh_objects()
        self._refresh_object_panel()

    def _show_result(
            self,
            command: dict,
            result: CommandResult,
    ) -> None:
        user = command.get("user") or "?"
        object_id = command.get("object") or "?"
        action = command.get("action")
        head = f"[{self._obj_label(object_id)}] {user}:"
        if action:
            head += f" {action}"
        else:
            head += " start"

        self.history.configure(state=tk.NORMAL)

        if result.accepted:
            before = (
                result.state_before
                if result.state_before is not None
                else "—"
            )
            self.history.insert(
                tk.END,
                f"✓ {head}  {before} → {result.state_after}\n",
                "ok",
            )
            self.status_var.set(
                f"{user}@{object_id}: {before} → {result.state_after}"
            )
        else:
            self.history.insert(
                tk.END,
                f"✗ {head}  [{result.result}] {result.reason}\n",
                "err",
            )
            self.status_var.set(
                f"{result.result} ({user}@{object_id}): {result.reason}"
            )

        for event in getattr(self.runtime.service, "last_events", []):
            source_label = self._obj_label(event.source)
            target_label = self._obj_label(event.target)
            trigger = f"{user} via {source_label}"
            if event.result == "accepted":
                self.history.insert(
                    tk.END,
                    f"   ⚡ [{target_label}] {event.event} "
                    f"({trigger}): "
                    f"{event.state_before} → {event.state_after}\n",
                    "event",
                )
            else:
                self.history.insert(
                    tk.END,
                    f"   ⚡ [{target_label}] {event.event} "
                    f"({trigger}): "
                    f"[{event.result}] {event.reason}\n",
                    "event-err",
                )

        self.history.see(tk.END)
        self.history.configure(state=tk.DISABLED)

    def _obj_label(self, object_id: str) -> str:
        """'order-main | purchase_order_process' — для журнала."""
        obj = self.runtime.objects.get(object_id)
        if obj is None:
            return object_id
        template = self.runtime.templates.for_class(obj.class_id)
        if template is None:
            return object_id
        return f"{object_id} | {template.id}"

    def _open_register(self) -> None:
        dlg = RegisterDialog(self.root, self.runtime)
        self.root.wait_window(dlg.top)
        if dlg.result is None:
            return
        uid, name, roles = dlg.result

        self.runtime.users[uid] = User(id=uid, name=name, roles=tuple(roles))
        self.current_user_id = uid

        try:
            persist_users(self.runtime.config_path, self.runtime.users)
            suffix = " (сохранён в конфигурации)"
        except Exception as exc:  # noqa: BLE001 — хотим любой сбой показать
            messagebox.showwarning(
                "Не удалось сохранить пользователя",
                "Пользователь добавлен только в текущую сессию.\n\n"
                f"Причина: {exc}",
                parent=self.root,
            )
            suffix = " (только в сессии)"

        self._refresh_users()
        self._refresh_object_panel()
        self.status_var.set(f"Зарегистрирован пользователь {uid!r}{suffix}")

    def _show_about(self) -> None:
        messagebox.showinfo(
            "О программе",
            "Система исполнения бизнес-процессов.\n"
            "Графический интерфейс (Tkinter) поверх конфигурируемого ядра.",
        )


class RegisterDialog:
    """Диалог регистрации нового пользователя.

    Список ролей берётся из runtime.roles, поэтому любая отмеченная
    роль гарантированно есть в конфиге — это и есть валидация.
    """

    def __init__(self, parent: tk.Tk, runtime: Runtime) -> None:
        self.runtime = runtime
        self.result: tuple[str, str, list[str]] | None = None

        self.top = tk.Toplevel(parent)
        self.top.title("Регистрация пользователя")
        self.top.geometry("520x620")
        self.top.transient(parent)
        self.top.grab_set()

        frame = ttk.Frame(self.top, padding=12)
        frame.pack(fill=tk.BOTH, expand=True)

        ttk.Label(
            frame,
            text="ID пользователя:",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor=tk.W)
        self.id_entry = ttk.Entry(frame)
        self.id_entry.pack(fill=tk.X, pady=(2, 8))
        self.id_entry.focus_set()

        ttk.Label(
            frame,
            text="Имя (необязательно):",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor=tk.W)
        self.name_entry = ttk.Entry(frame)
        self.name_entry.pack(fill=tk.X, pady=(2, 8))

        ttk.Label(
            frame,
            text="Роли (минимум одна, значения — из конфигурации):",
            font=("TkDefaultFont", 10, "bold"),
        ).pack(anchor=tk.W)

        roles_wrap = ttk.Frame(frame)
        roles_wrap.pack(fill=tk.BOTH, expand=True, pady=4)

        canvas = tk.Canvas(roles_wrap, highlightthickness=0)
        scroll = ttk.Scrollbar(
            roles_wrap, orient="vertical", command=canvas.yview
        )
        inner = ttk.Frame(canvas)
        inner.bind(
            "<Configure>",
            lambda _e: canvas.configure(scrollregion=canvas.bbox("all")),
        )
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=scroll.set)
        canvas.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

        self.role_vars: dict[str, tk.BooleanVar] = {}
        for role_id, role_title in self.runtime.roles.items():
            var = tk.BooleanVar(value=False)
            self.role_vars[role_id] = var
            ttk.Checkbutton(
                inner,
                text=f"{role_id}  —  {role_title}",
                variable=var,
            ).pack(anchor=tk.W, pady=1)

        btns = ttk.Frame(frame)
        btns.pack(fill=tk.X, pady=(12, 0))
        ttk.Button(btns, text="Отмена", command=self.top.destroy).pack(
            side=tk.RIGHT
        )
        ttk.Button(btns, text="Создать", command=self._on_create).pack(
            side=tk.RIGHT, padx=6
        )

    def _on_create(self) -> None:
        uid = self.id_entry.get().strip()
        name = self.name_entry.get().strip() or uid
        roles = [rid for rid, var in self.role_vars.items() if var.get()]

        if not uid:
            messagebox.showerror(
                "Ошибка", "Введите ID пользователя", parent=self.top
            )
            return
        if uid in self.runtime.users:
            messagebox.showerror(
                "Ошибка",
                f"Пользователь {uid!r} уже существует",
                parent=self.top,
            )
            return
        if not roles:
            messagebox.showerror(
                "Ошибка", "Выберите хотя бы одну роль", parent=self.top
            )
            return

        self.result = (uid, name, roles)
        self.top.destroy()


def start_gui(runtime: Runtime, config_path: Path | None = None) -> int:
    if runtime.config_path is None and config_path is not None:
        runtime.config_path = config_path

    root = tk.Tk()
    GUIApp(runtime, root)
    root.mainloop()
    return 0