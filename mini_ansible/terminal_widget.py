"""
terminal_widget.py — терминал с потоковым выводом PTY + панель агента.
Вывод идёт в реальном времени байт за байтом как в настоящем SSH.
"""

import tkinter as tk
from tkinter import scrolledtext, ttk
import queue
import threading
import re
import time
from typing import Callable

ANSI = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')

TERM = {
    "bg":      "#0c0c0c",
    "fg":      "#cccccc",
    "prompt":  "#4ec9b0",
    "cmd":     "#dcdcaa",
    "thought": "#bc8cff",
    "success": "#4ec9b0",
    "error":   "#f44747",
    "info":    "#569cd6",
    "warning": "#ce9178",
    "agent":   "#c586c0",
    "muted":   "#3a3a3a",
    "edit":    "#ffd700",
    "propose": "#ffd700",
}

UI = {
    "bg":      "#0d1117",
    "surface": "#161b22",
    "border":  "#30363d",
    "purple":  "#bc8cff",
    "green":   "#3fb950",
    "red":     "#f85149",
    "amber":   "#e3b341",
    "muted":   "#8b949e",
    "text":    "#e6edf3",
    "cyan":    "#39d0d8",
    "blue":    "#58a6ff",
}


def strip_ansi(s: str) -> str:
    return ANSI.sub('', s)


# ══════════════════════════════════════════════════════════════════════════════
# Терминал
# ══════════════════════════════════════════════════════════════════════════════

class TerminalWidget(tk.Frame):
    """
    Настоящий потоковый терминал.
    - write(text) — добавляет текст немедленно (вызывать из любого потока через after)
    - Строка ввода всегда активна
    - История команд ↑↓
    - Ctrl+C копирует выделение
    """

    def __init__(self, parent, hostname: str = "server", **kw):
        super().__init__(parent, bg=TERM["bg"], **kw)
        self.hostname = hostname
        self._cmd_history: list[str] = []
        self._hist_idx = 0
        self._manual_send_fn: Callable = None   # fn(cmd) для ручного ввода
        self._build()

    def _build(self):
        # ── вывод ────────────────────────────────────────────────────────────
        self.output = scrolledtext.ScrolledText(
            self,
            bg=TERM["bg"], fg=TERM["fg"],
            font=("Consolas", 10),
            state="normal",
            cursor="xterm",
            relief="flat",
            wrap="char",
            padx=8, pady=6,
            insertbackground=TERM["fg"],
            selectbackground="#264f78",
            selectforeground="#ffffff")
        self.output.pack(fill="both", expand=True)

        self.output.bind("<Key>",       lambda e: "break")
        self.output.bind("<Control-c>", self._copy)
        self.output.bind("<Control-C>", self._copy)

        # теги
        self.output.tag_config("thought",  foreground=TERM["thought"],
                               font=("Consolas", 10, "italic"))
        self.output.tag_config("success",  foreground=TERM["success"])
        self.output.tag_config("error",    foreground=TERM["error"])
        self.output.tag_config("warning",  foreground=TERM["warning"])
        self.output.tag_config("info",     foreground=TERM["info"])
        self.output.tag_config("agent",    foreground=TERM["agent"])
        self.output.tag_config("muted",    foreground=TERM["muted"])
        self.output.tag_config("propose",  foreground=TERM["propose"],
                               font=("Consolas", 10, "bold"))
        self.output.tag_config("prompt",   foreground=TERM["prompt"])
        self.output.tag_config("cmd_echo", foreground=TERM["cmd"])
        self.output.tag_config("bold",     font=("Consolas", 10, "bold"))

        # ── строка ввода всегда активна ──────────────────────────────────────
        inp_row = tk.Frame(self, bg=TERM["bg"])
        inp_row.pack(fill="x", side="bottom")

        self._lbl_prompt = tk.Label(
            inp_row, text=f"{self.hostname}:~$ ",
            bg=TERM["bg"], fg=TERM["prompt"],
            font=("Consolas", 10))
        self._lbl_prompt.pack(side="left", padx=(8, 0))

        self.inp = tk.Entry(
            inp_row, bg=TERM["bg"], fg=TERM["cmd"],
            insertbackground=TERM["fg"],
            relief="flat", font=("Consolas", 10),
            highlightthickness=0)
        self.inp.pack(side="left", fill="x", expand=True, padx=4, pady=5)
        self.inp.bind("<Return>",  self._on_enter)
        self.inp.bind("<Up>",      self._hist_up)
        self.inp.bind("<Down>",    self._hist_down)
        self.inp.bind("<Tab>",     lambda e: "break")
        self.inp.focus_set()

        tk.Button(
            inp_row, text="↵",
            bg=TERM["bg"], fg=TERM["prompt"],
            activebackground="#1a1a1a",
            relief="flat", font=("Consolas", 11),
            padx=8, command=lambda: self._on_enter(None)
        ).pack(side="right", padx=(0, 6))

    # ── Публичный API ─────────────────────────────────────────────────────────

    def write(self, text: str, tag: str = ""):
        """Добавить текст. Безопасно из любого потока через after()."""
        text = strip_ansi(text)
        if not text:
            return
        self.output.insert("end", text, tag)
        self.output.see("end")

    def writeln(self, text: str = "", tag: str = ""):
        self.write(text + "\n", tag)

    def clear(self):
        self.output.delete("1.0", "end")

    def set_hostname(self, name: str):
        self.hostname = name
        self._lbl_prompt.config(text=f"{name}:~$ ")

    def set_prompt_color(self, color: str):
        self._lbl_prompt.config(fg=color)

    def propose_command(self, cmd: str):
        """Агент предлагает команду — вставить в строку ввода золотым цветом."""
        self.inp.delete(0, "end")
        self.inp.insert(0, cmd)
        self.inp.config(fg=TERM["edit"])
        self.inp.focus_set()
        # сбросить цвет при первом нажатии клавиши
        def reset_color(e):
            self.inp.config(fg=TERM["cmd"])
            self.inp.unbind("<Key>")
        self.inp.bind("<Key>", reset_color)

    def set_manual_handler(self, fn: Callable):
        """Установить функцию для ручного ввода команд."""
        self._manual_send_fn = fn

    # ── Ввод ─────────────────────────────────────────────────────────────────

    def _on_enter(self, event):
        cmd = self.inp.get().strip()
        if not cmd:
            return
        self.inp.delete(0, "end")
        self.inp.config(fg=TERM["cmd"])

        self._cmd_history.append(cmd)
        self._hist_idx = len(self._cmd_history)

        if self._manual_send_fn:
            self._manual_send_fn(cmd)

    def _hist_up(self, event):
        if self._cmd_history and self._hist_idx > 0:
            self._hist_idx -= 1
            self.inp.delete(0, "end")
            self.inp.insert(0, self._cmd_history[self._hist_idx])
            self.inp.config(fg=TERM["cmd"])

    def _hist_down(self, event):
        if self._hist_idx < len(self._cmd_history) - 1:
            self._hist_idx += 1
            self.inp.delete(0, "end")
            self.inp.insert(0, self._cmd_history[self._hist_idx])
            self.inp.config(fg=TERM["cmd"])
        else:
            self._hist_idx = len(self._cmd_history)
            self.inp.delete(0, "end")
            self.inp.config(fg=TERM["cmd"])

    def _copy(self, event=None):
        try:
            sel = self.output.get(tk.SEL_FIRST, tk.SEL_LAST)
            self.clipboard_clear()
            self.clipboard_append(sel)
        except tk.TclError:
            pass
        return "break"


# ══════════════════════════════════════════════════════════════════════════════
# Панель агента
# ══════════════════════════════════════════════════════════════════════════════

class AgentPanel(tk.Frame):
    """
    Управление агентом + обработка всех очередей:
      - PTY queue  (потоковый вывод с сервера → терминал)
      - Agent queue (мысли, действия, статус)
    """

    def __init__(self, parent,
                 terminal: TerminalWidget,
                 get_ssh_profile_fn: Callable,
                 get_ai_fn: Callable,
                 **kw):
        super().__init__(parent, bg=UI["bg"], **kw)
        self.terminal       = terminal
        self.get_ssh_profile = get_ssh_profile_fn
        self.get_ai         = get_ai_fn

        self._pty           = None
        self._pty_q         = queue.Queue()
        self._agent_q       = queue.Queue()
        self._runner        = None
        self._running       = False
        self._mock          = True
        self._waiting_confirm = False

        self._build()
        self._poll_pty()
        self._poll_agent()

        # ручной ввод в терминал идёт через PTY
        self.terminal.set_manual_handler(self._manual_send)

    # ── Построение UI ────────────────────────────────────────────────────────

    def _build(self):
        # заголовок
        hdr = tk.Frame(self, bg=UI["surface"])
        hdr.pack(fill="x")
        tk.Label(hdr, text="  🤖 ИИ-АГЕНТ", bg=UI["surface"],
                 fg=UI["purple"], font=("Consolas", 9, "bold"),
                 anchor="w").pack(side="left", pady=6, padx=4)
        self.lbl_status = tk.Label(hdr, text="Готов",
                                   bg=UI["surface"], fg=UI["muted"],
                                   font=("Consolas", 9))
        self.lbl_status.pack(side="left", padx=8)
        tk.Button(hdr, text="Очистить", command=self.terminal.clear,
                  bg=UI["surface"], fg=UI["muted"], relief="flat",
                  font=("Consolas", 9), padx=8).pack(side="right")

        body = tk.Frame(self, bg=UI["bg"])
        body.pack(fill="x", padx=6, pady=6)

        # задача
        tk.Label(body, text="Задача:", bg=UI["bg"], fg=UI["muted"],
                 font=("Segoe UI", 9)).pack(anchor="w", pady=(0, 3))
        self.task_text = tk.Text(
            body, bg=UI["surface"], fg=UI["text"],
            insertbackground=UI["text"], relief="flat",
            font=("Consolas", 10), height=3, wrap="word")
        self.task_text.pack(fill="x")
        self.task_text.insert("end", "Установить nginx и запустить его")

        # шаблоны
        pf = tk.Frame(body, bg=UI["bg"])
        pf.pack(fill="x", pady=(4, 0))
        tk.Label(pf, text="Шаблоны:", bg=UI["bg"], fg=UI["muted"],
                 font=("Segoe UI", 8)).pack(side="left", padx=(0, 4))
        for label, task in [
            ("nginx",   "Установить и запустить nginx"),
            ("useradd", "Создать пользователя devuser с sudo-правами"),
            ("docker",  "Установить Docker и проверить"),
            ("ufw",     "Настроить ufw: открыть 22, 80, 443"),
            ("python",  "Установить python3, pip, virtualenv"),
        ]:
            tk.Button(pf, text=label,
                      command=lambda t=task: self._set_task(t),
                      bg=UI["surface"], fg=UI["cyan"],
                      activebackground=UI["border"],
                      relief="flat", font=("Consolas", 8),
                      padx=5, pady=2).pack(side="left", padx=2)

        # настройки
        cfg = tk.Frame(body, bg=UI["bg"])
        cfg.pack(fill="x", pady=(8, 0))

        tk.Label(cfg, text="Шагов:", bg=UI["bg"], fg=UI["muted"],
                 font=("Segoe UI", 9)).pack(side="left")
        self.var_steps = tk.StringVar(value="5")
        ttk.Combobox(cfg, textvariable=self.var_steps,
                     values=["3", "5", "10", "15", "20"],
                     width=4, state="readonly",
                     font=("Consolas", 9)).pack(side="left", padx=6)

        self.var_mock = tk.BooleanVar(value=True)
        tk.Checkbutton(cfg, text="Mock", variable=self.var_mock,
                       bg=UI["bg"], fg=UI["amber"],
                       selectcolor=UI["surface"],
                       activebackground=UI["bg"],
                       font=("Segoe UI", 9)).pack(side="left", padx=4)

        self.var_review = tk.BooleanVar(value=False)
        tk.Checkbutton(cfg, text="Review mode",
                       variable=self.var_review,
                       bg=UI["bg"], fg=UI["blue"],
                       selectcolor=UI["surface"],
                       activebackground=UI["bg"],
                       font=("Segoe UI", 9)).pack(side="left", padx=4)

        # кнопки
        btnf = tk.Frame(body, bg=UI["bg"])
        btnf.pack(fill="x", pady=(8, 0))

        self.btn_start = tk.Button(
            btnf, text="▶  Запустить агента",
            command=self._start,
            bg=UI["surface"], fg=UI["green"],
            activebackground=UI["border"],
            relief="flat", font=("Segoe UI", 10, "bold"),
            padx=16, pady=5)
        self.btn_start.pack(side="left", padx=(0, 6))

        self.btn_stop = tk.Button(
            btnf, text="⏹ Стоп",
            command=self._stop,
            bg=UI["surface"], fg=UI["muted"],
            activebackground=UI["border"],
            relief="flat", font=("Segoe UI", 10),
            padx=12, pady=5, state="disabled")
        self.btn_stop.pack(side="left", padx=(0, 6))

        # кнопка подтверждения (Review mode)
        self.btn_confirm = tk.Button(
            btnf, text="✓ Выполнить",
            command=self._confirm,
            bg=UI["surface"], fg=UI["amber"],
            activebackground=UI["border"],
            relief="flat", font=("Segoe UI", 10, "bold"),
            padx=12, pady=5, state="disabled")
        self.btn_confirm.pack(side="left")

        # прогресс
        self.step_bar = ttk.Progressbar(body, mode="determinate")
        self.step_bar.pack(fill="x", pady=(6, 0))

    def _set_task(self, task: str):
        self.task_text.delete("1.0", "end")
        self.task_text.insert("end", task)

    # ── Запуск ───────────────────────────────────────────────────────────────

    def _start(self):
        task = self.task_text.get("1.0", "end").strip()
        if not task:
            return

        ai = self.get_ai()
        from ai_skill import BACKEND_CLAUDE, BACKEND_OPENROUTER
        if ai.backend == BACKEND_CLAUDE and not ai._claude.api_key:
            self._status("Нет Claude API-ключа", UI["red"]); return
        if ai.backend == BACKEND_OPENROUTER and not ai._openrouter.api_key:
            self._status("Нет OpenRouter ключа", UI["red"]); return

        # сбросить PTY очередь
        while not self._pty_q.empty():
            try: self._pty_q.get_nowait()
            except: pass

        # создать PTY
        self._mock = self.var_mock.get()
        if self._mock:
            from pty_shell import MockPTYShell
            self._pty = MockPTYShell(self._pty_q, hostname="mock")
            self.terminal.set_hostname("mock")
        else:
            profile = self.get_ssh_profile()
            if not profile:
                self._status("Нет SSH-профиля", UI["red"]); return
            from pty_shell import PTYShell
            self._pty = PTYShell(profile, self._pty_q)
            self.terminal.set_hostname(
                f"{profile.username}@{profile.host}")

        if not self._pty.connect():
            self._status("Ошибка подключения", UI["red"]); return

        # очистить агент очередь
        while not self._agent_q.empty():
            try: self._agent_q.get_nowait()
            except: pass

        from agent import AgentRunner
        mode = AgentRunner.MODE_REVIEW if self.var_review.get() else AgentRunner.MODE_AUTO
        max_steps = int(self.var_steps.get())

        self._runner = AgentRunner(
            task=task, ai=ai,
            pty_shell=self._pty,
            pty_queue=self._pty_q,
            out_queue=self._agent_q,
            max_steps=max_steps,
            mode=mode)

        self.terminal.clear()
        self.terminal.writeln(f"  Задача: {task}", "agent")
        self.terminal.writeln("═" * 60, "muted")

        self._runner.start()
        self._set_running(True)
        self.step_bar["maximum"] = max_steps
        self.step_bar["value"]   = 0
        self._status("Агент работает…", UI["purple"])
        self.terminal.set_prompt_color(UI["purple"])

    def _stop(self):
        if self._runner:
            self._runner.stop()
        if self._pty:
            self._pty.disconnect()
        self._set_running(False)
        self._status("Остановлен", UI["amber"])
        self.terminal.set_prompt_color(TERM["prompt"])

    def _confirm(self):
        """Пользователь нажал «Выполнить» в review mode."""
        if self._runner and self._waiting_confirm:
            cmd = self.terminal.inp.get().strip()
            self.terminal.inp.delete(0, "end")
            self.terminal.inp.config(fg=TERM["cmd"])
            self._waiting_confirm = False
            self.btn_confirm.config(state="disabled")
            self._runner.confirm(cmd)

    def _set_running(self, running: bool):
        self._running = running
        self.btn_start.config(state="disabled" if running else "normal")
        self.btn_stop.config(
            state="normal" if running else "disabled",
            fg=UI["red"] if running else UI["muted"])

    def _status(self, text: str, fg: str = UI["muted"]):
        self.lbl_status.config(text=text, fg=fg)

    # ── Ручной ввод ──────────────────────────────────────────────────────────

    def _manual_send(self, cmd: str):
        """Пользователь набрал команду в строке ввода и нажал Enter."""
        if self._waiting_confirm and self._runner:
            # это подтверждение команды агента
            self.terminal.writeln(f"  [ввод] {cmd}", "info")
            self._waiting_confirm = False
            self.btn_confirm.config(state="disabled")
            self._runner.confirm(cmd)
        elif self._pty and self._pty.connected:
            # обычная ручная команда через PTY
            self.terminal.write(f"\n{self.terminal.hostname}:~$ ", "prompt")
            self.terminal.writeln(cmd, "cmd_echo")
            self._pty.send(cmd)
        else:
            self.terminal.writeln("[нет подключения — запустите агента или подключитесь]",
                                  "warning")

    # ── PTY poll (50ms) — поток с сервера → терминал ─────────────────────────

    def _poll_pty(self):
        try:
            while True:
                event = self._pty_q.get_nowait()
                kind  = event[0]
                if kind == 'data':
                    self.terminal.write(event[1])
                elif kind == 'connected':
                    self.terminal.writeln(
                        f"  [SSH] подключено к {self.terminal.hostname}", "success")
                elif kind == 'disconnected':
                    self.terminal.writeln(f"\n  [SSH] {event[1]}", "warning")
                elif kind == 'error':
                    self.terminal.writeln(f"  [SSH ошибка] {event[1]}", "error")
                # 'exit', 'ready' — агент обрабатывает сам через свою копию очереди
        except Exception:
            pass
        self.after(50, self._poll_pty)

    # ── Agent poll (80ms) — события агента → UI ──────────────────────────────

    def _poll_agent(self):
        try:
            while True:
                msg  = self._agent_q.get_nowait()
                kind = msg[0]

                if kind == 'agent_thought':
                    self.terminal.writeln(f"\n  💭 {msg[1]}", "thought")

                elif kind == 'agent_propose':
                    # REVIEW mode: показать предложение
                    self.terminal.writeln(
                        f"\n  ⚡ Предлагаю команду:", "propose")
                    self.terminal.writeln(f"  $ {msg[1]}", "propose")
                    self.terminal.writeln(
                        "  Отредактируй в строке ввода и нажми Enter или кнопку ✓",
                        "info")
                    self.terminal.propose_command(msg[1])

                elif kind == 'agent_waiting':
                    self._waiting_confirm = True
                    self.btn_confirm.config(state="normal")
                    self._status("Ожидание подтверждения…", UI["amber"])

                elif kind == 'agent_run':
                    self.terminal.writeln(
                        f"\n{self.terminal.hostname}:~$ ", "prompt")
                    self.terminal.write(msg[1], "cmd_echo")
                    self.terminal.writeln()

                elif kind == 'agent_done':
                    self.terminal.writeln()
                    self.terminal.writeln("═" * 60, "muted")
                    self.terminal.writeln(f"✓  {msg[1]}", "success")
                    self.terminal.writeln("═" * 60, "muted")
                    self._set_running(False)
                    self.step_bar["value"] = self.step_bar["maximum"]
                    self._status("✓ Выполнено", UI["green"])
                    self.terminal.set_prompt_color(TERM["prompt"])

                elif kind == 'agent_fail':
                    self.terminal.writeln()
                    self.terminal.writeln("═" * 60, "muted")
                    self.terminal.writeln(f"✗  {msg[1]}", "error")
                    self.terminal.writeln("═" * 60, "muted")
                    self._set_running(False)
                    self._status("✗ Не удалось", UI["red"])
                    self.terminal.set_prompt_color(TERM["prompt"])

                elif kind == 'agent_error':
                    self.terminal.writeln(f"  [!] {msg[1]}", "warning")

                elif kind == 'agent_step':
                    step, total = msg[1], msg[2]
                    self.step_bar["value"] = step
                    self._status(f"Шаг {step}/{total}…", UI["purple"])

        except Exception:
            pass
        self.after(80, self._poll_agent)
