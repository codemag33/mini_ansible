"""
gui.py — Mini Ansible GUI с ИИ-агентом
"""

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, scrolledtext
import queue
import threading
import os
import time

from runner import Playbook, Step, SSHProfile, SSHClient, PlaybookRunner, load_playbook, save_playbook
from tts import get_tts, TTSWorker
from ai_skill import AISkill
from terminal_widget import TerminalWidget, AgentPanel

THEME = {
    "bg":        "#0d1117",
    "surface":   "#161b22",
    "border":    "#30363d",
    "text":      "#e6edf3",
    "muted":     "#8b949e",
    "green":     "#3fb950",
    "blue":      "#58a6ff",
    "amber":     "#e3b341",
    "red":       "#f85149",
    "pink":      "#f778ba",
    "purple":    "#bc8cff",
    "cyan":      "#39d0d8",
    "font_mono": ("Consolas", 10),
    "font_ui":   ("Segoe UI", 10),
    "font_ui_b": ("Segoe UI", 10, "bold"),
}

TAG_COLORS = {
    "OK":    "#3fb950", "ERR":  "#f85149", "WARN": "#e3b341",
    "RUN":   "#58a6ff", "SAY":  "#f778ba", "OUT":  "#8b949e",
    "INFO":  "#8b949e", "DONE": "#e3b341", "AI":   "#bc8cff",
    "INPUT": "#39d0d8",
}


# ─── SSH диалог ───────────────────────────────────────────────────────────────
class SSHDialog(tk.Toplevel):
    def __init__(self, parent, profile=None):
        super().__init__(parent)
        self.title("Настройки SSH"); self.configure(bg=THEME["bg"])
        self.resizable(False, False); self.result = None
        p = profile or SSHProfile(host="")
        pad = {"padx": 10, "pady": 5}

        def lbl(text, row):
            tk.Label(self, text=text, bg=THEME["bg"], fg=THEME["muted"],
                     font=THEME["font_ui"]).grid(row=row, column=0, sticky="e", **pad)
        def entry(row, show=None):
            e = tk.Entry(self, bg=THEME["surface"], fg=THEME["text"],
                         insertbackground=THEME["text"], relief="flat",
                         font=THEME["font_mono"], width=30, show=show or "")
            e.grid(row=row, column=1, sticky="ew", **pad); return e

        lbl("Хост:", 0);         self.e_host = entry(0)
        lbl("Порт:", 1);         self.e_port = entry(1)
        lbl("Пользователь:", 2); self.e_user = entry(2)
        lbl("Пароль:", 3);       self.e_pass = entry(3, show="•")
        lbl("SSH-ключ:", 4);     self.e_key  = entry(4)
        lbl("Таймаут:", 5);      self.e_to   = entry(5)

        tk.Button(self, text="📂", bg=THEME["surface"], fg=THEME["amber"],
                  relief="flat", command=self._pick_key,
                  font=THEME["font_ui"]).grid(row=4, column=2, padx=(0, 10))

        self.e_host.insert(0, p.host or "")
        self.e_port.insert(0, str(p.port))
        self.e_user.insert(0, p.username or "root")
        self.e_pass.insert(0, p.password or "")
        self.e_key.insert(0,  p.key_path or "")
        self.e_to.insert(0,   str(p.timeout))

        btnf = tk.Frame(self, bg=THEME["bg"])
        btnf.grid(row=7, column=0, columnspan=3, pady=10)
        for text, cmd, fg in [("Подключить", self._ok, THEME["green"]),
                               ("Отмена", self.destroy, THEME["muted"])]:
            tk.Button(btnf, text=text, command=cmd, bg=THEME["surface"], fg=fg,
                      relief="flat", font=THEME["font_ui_b"],
                      padx=14, pady=4).pack(side="left", padx=6)
        self.columnconfigure(1, weight=1)
        self.grab_set(); self.transient(parent); self.wait_window()

    def _pick_key(self):
        path = filedialog.askopenfilename(
            title="SSH-ключ", filetypes=[("Все файлы", "*"), ("PEM", "*.pem")],
            initialdir=os.path.expanduser("~/.ssh"))
        if path: self.e_key.delete(0, "end"); self.e_key.insert(0, path)

    def _ok(self):
        host = self.e_host.get().strip()
        if not host: messagebox.showerror("Ошибка", "Укажите хост", parent=self); return
        try:
            port = int(self.e_port.get().strip() or "22")
            timeout = int(self.e_to.get().strip() or "15")
        except ValueError:
            messagebox.showerror("Ошибка", "Порт и таймаут — числа", parent=self); return
        self.result = SSHProfile(host=host, port=port,
            username=self.e_user.get().strip() or "root",
            password=self.e_pass.get() or None,
            key_path=self.e_key.get().strip() or None, timeout=timeout)
        self.destroy()


# ─── ИИ-настройки ────────────────────────────────────────────────────────────
class AISettingsDialog(tk.Toplevel):
    def __init__(self, parent, ai_skill):
        super().__init__(parent)
        self.title("Настройки ИИ"); self.configure(bg=THEME["bg"])
        self.resizable(False, False); self.ai = ai_skill; self.result = None
        from ai_skill import BACKEND_CLAUDE, BACKEND_OLLAMA, BACKEND_OPENROUTER

        self.var_backend = tk.StringVar(value=ai_skill.backend)

        # ── выбор бэкенда ─────────────────────────────────────────────────
        top = tk.Frame(self, bg=THEME["bg"]); top.pack(fill="x", padx=20, pady=(16,8))
        tk.Label(top, text="Бэкенд:", bg=THEME["bg"], fg=THEME["muted"],
                 font=THEME["font_ui"], width=12, anchor="e").pack(side="left")
        for val, lbl, fg in [
            (BACKEND_CLAUDE,     "Claude API",        THEME["purple"]),
            (BACKEND_OLLAMA,     "Ollama (локально)", THEME["green"]),
            (BACKEND_OPENROUTER, "OpenRouter",        THEME["amber"]),
        ]:
            tk.Radiobutton(top, text=lbl, variable=self.var_backend, value=val,
                           bg=THEME["bg"], fg=fg, selectcolor=THEME["surface"],
                           activebackground=THEME["bg"], activeforeground=fg,
                           font=THEME["font_ui"],
                           command=self._on_backend_change).pack(side="left", padx=6)

        # ── три фрейма (показывается один) ────────────────────────────────
        self.f_claude = tk.Frame(self, bg=THEME["surface"],
                                 highlightthickness=1, highlightbackground=THEME["border"])
        self.f_ollama = tk.Frame(self, bg=THEME["surface"],
                                 highlightthickness=1, highlightbackground=THEME["border"])
        self.f_openrouter = tk.Frame(self, bg=THEME["surface"],
                                     highlightthickness=1, highlightbackground=THEME["border"])

        # ── Claude ────────────────────────────────────────────────────────
        self.e_apikey = tk.Entry(self.f_claude, bg=THEME["bg"], fg=THEME["purple"],
                                 insertbackground=THEME["text"], relief="flat",
                                 font=THEME["font_mono"], width=40, show="•")
        self.e_apikey.insert(0, ai_skill._claude.api_key)
        self.var_show_c = tk.BooleanVar(value=False)
        tk.Checkbutton(self.f_claude, text="Показать", variable=self.var_show_c,
                       bg=THEME["surface"], fg=THEME["muted"], selectcolor=THEME["bg"],
                       activebackground=THEME["surface"],
                       command=lambda: self.e_apikey.config(show="" if self.var_show_c.get() else "•"),
                       font=THEME["font_ui"]).grid(row=0, column=2, padx=4)
        self.claude_model_var = tk.StringVar(value=ai_skill._claude.model)
        self.cb_claude_model = ttk.Combobox(self.f_claude, textvariable=self.claude_model_var,
                                            values=ai_skill._claude.list_models(),
                                            width=36, font=THEME["font_mono"])
        def lbl_c(text, row):
            tk.Label(self.f_claude, text=text, bg=THEME["surface"], fg=THEME["muted"],
                     font=THEME["font_ui"], width=12, anchor="e").grid(
                         row=row, column=0, padx=(10,6), pady=6, sticky="e")
        lbl_c("API Key:", 0); self.e_apikey.grid(row=0, column=1, pady=6, sticky="ew")
        lbl_c("Модель:", 1);  self.cb_claude_model.grid(row=1, column=1, pady=6, sticky="ew", padx=(0,4))
        tk.Label(self.f_claude, text="  console.anthropic.com → API Keys",
                 bg=THEME["surface"], fg=THEME["muted"],
                 font=("Segoe UI", 8)).grid(row=2, column=0, columnspan=3, sticky="w", padx=10, pady=(0,8))

        # ── Ollama ────────────────────────────────────────────────────────
        self.e_ollama_host = tk.Entry(self.f_ollama, bg=THEME["bg"], fg=THEME["green"],
                                      insertbackground=THEME["text"], relief="flat",
                                      font=THEME["font_mono"], width=36)
        self.e_ollama_host.insert(0, ai_skill._ollama.host)
        self.ollama_model_var = tk.StringVar(value=ai_skill._ollama.model)
        self.cb_ollama_model = ttk.Combobox(self.f_ollama, textvariable=self.ollama_model_var,
                                            values=[], width=36, font=THEME["font_mono"])
        self.btn_ol_refresh = tk.Button(self.f_ollama, text="↻",
                                        command=self._refresh_ollama,
                                        bg=THEME["surface"], fg=THEME["green"],
                                        relief="flat", font=("Consolas", 9), padx=6)
        def lbl_o(text, row):
            tk.Label(self.f_ollama, text=text, bg=THEME["surface"], fg=THEME["muted"],
                     font=THEME["font_ui"], width=12, anchor="e").grid(
                         row=row, column=0, padx=(10,6), pady=6, sticky="e")
        lbl_o("Хост:", 0);   self.e_ollama_host.grid(row=0, column=1, pady=6, sticky="ew")
        lbl_o("Модель:", 1); self.cb_ollama_model.grid(row=1, column=1, pady=6, sticky="ew", padx=(0,4))
        self.btn_ol_refresh.grid(row=1, column=2, padx=4)
        tk.Label(self.f_ollama, text="  ollama serve  |  ollama pull qwen2.5:7b",
                 bg=THEME["surface"], fg=THEME["muted"],
                 font=("Segoe UI", 8)).grid(row=2, column=0, columnspan=3, sticky="w", padx=10, pady=(0,8))

        # ── OpenRouter ────────────────────────────────────────────────────
        self.e_or_key = tk.Entry(self.f_openrouter, bg=THEME["bg"], fg=THEME["amber"],
                                 insertbackground=THEME["text"], relief="flat",
                                 font=THEME["font_mono"], width=40, show="•")
        self.e_or_key.insert(0, ai_skill._openrouter.api_key)
        self.var_show_or = tk.BooleanVar(value=False)
        tk.Checkbutton(self.f_openrouter, text="Показать", variable=self.var_show_or,
                       bg=THEME["surface"], fg=THEME["muted"], selectcolor=THEME["bg"],
                       activebackground=THEME["surface"],
                       command=lambda: self.e_or_key.config(show="" if self.var_show_or.get() else "•"),
                       font=THEME["font_ui"]).grid(row=0, column=2, padx=4)
        self.or_model_var = tk.StringVar(value=ai_skill._openrouter.model)
        self.cb_or_model = ttk.Combobox(self.f_openrouter, textvariable=self.or_model_var,
                                        values=ai_skill._openrouter.FREE_MODELS +
                                               ai_skill._openrouter.PAID_MODELS,
                                        width=36, font=THEME["font_mono"])
        self.btn_or_refresh = tk.Button(self.f_openrouter, text="↻ Модели",
                                        command=self._refresh_or,
                                        bg=THEME["surface"], fg=THEME["amber"],
                                        relief="flat", font=("Consolas", 9), padx=6)
        def lbl_r(text, row):
            tk.Label(self.f_openrouter, text=text, bg=THEME["surface"], fg=THEME["muted"],
                     font=THEME["font_ui"], width=12, anchor="e").grid(
                         row=row, column=0, padx=(10,6), pady=6, sticky="e")
        lbl_r("API Key:", 0); self.e_or_key.grid(row=0, column=1, pady=6, sticky="ew")
        lbl_r("Модель:", 1);  self.cb_or_model.grid(row=1, column=1, pady=6, sticky="ew", padx=(0,4))
        self.btn_or_refresh.grid(row=1, column=2, padx=4)
        tk.Label(self.f_openrouter,
                 text="  openrouter.ai/keys  |  :free — бесплатные модели",
                 bg=THEME["surface"], fg=THEME["muted"],
                 font=("Segoe UI", 8)).grid(row=2, column=0, columnspan=3, sticky="w", padx=10, pady=(0,8))

        # ── кнопки ────────────────────────────────────────────────────────
        btnf = tk.Frame(self, bg=THEME["bg"]); btnf.pack(pady=12)
        for text, cmd, fg in [("Применить", self._ok, THEME["purple"]),
                               ("Отмена", self.destroy, THEME["muted"])]:
            tk.Button(btnf, text=text, command=cmd, bg=THEME["surface"], fg=fg,
                      relief="flat", font=THEME["font_ui_b"],
                      padx=14, pady=4).pack(side="left", padx=6)

        self._on_backend_change()
        self.grab_set(); self.transient(parent); self.wait_window()

    def _on_backend_change(self):
        from ai_skill import BACKEND_CLAUDE, BACKEND_OLLAMA, BACKEND_OPENROUTER
        for f in [self.f_claude, self.f_ollama, self.f_openrouter]:
            f.pack_forget()
        b = self.var_backend.get()
        if b == BACKEND_CLAUDE:      self.f_claude.pack(fill="x", padx=20, pady=(0,8))
        elif b == BACKEND_OLLAMA:    self.f_ollama.pack(fill="x", padx=20, pady=(0,8)); self._refresh_ollama()
        elif b == BACKEND_OPENROUTER: self.f_openrouter.pack(fill="x", padx=20, pady=(0,8))

    def _refresh_ollama(self):
        self.ai._ollama.host = self.e_ollama_host.get().strip() or "http://localhost:11434"
        self.btn_ol_refresh.config(text="…", state="disabled")
        def fetch():
            models = self.ai._ollama.list_models()
            self.after(0, lambda: [
                self.cb_ollama_model.config(values=models),
                self.btn_ol_refresh.config(text="↻", state="normal"),
            ])
        threading.Thread(target=fetch, daemon=True).start()

    def _refresh_or(self):
        self.ai._openrouter.api_key = self.e_or_key.get().strip()
        self.btn_or_refresh.config(text="…", state="disabled")
        def fetch():
            models = self.ai._openrouter.list_models()
            self.after(0, lambda: [
                self.cb_or_model.config(values=models),
                self.btn_or_refresh.config(text="↻ Модели", state="normal"),
            ])
        threading.Thread(target=fetch, daemon=True).start()

    def _ok(self):
        from ai_skill import BACKEND_CLAUDE, BACKEND_OLLAMA, BACKEND_OPENROUTER
        b = self.var_backend.get()
        if b == BACKEND_CLAUDE:
            self.ai.use_claude(self.e_apikey.get().strip(), self.claude_model_var.get().strip())
        elif b == BACKEND_OLLAMA:
            self.ai.use_ollama(self.e_ollama_host.get().strip() or "http://localhost:11434",
                               self.ollama_model_var.get().strip() or "qwen2.5:7b")
        elif b == BACKEND_OPENROUTER:
            self.ai.use_openrouter(self.e_or_key.get().strip(),
                                   self.or_model_var.get().strip())
        self.result = True; self.destroy()

APIKeyDialog = AISettingsDialog


# ─── Диалог ввода ────────────────────────────────────────────────────────────
class InputDialog(tk.Toplevel):
    def __init__(self, parent, prompt, var, is_password):
        super().__init__(parent)
        self.title("Требуется ввод"); self.configure(bg=THEME["bg"])
        self.resizable(False, False); self.result = None
        header = tk.Frame(self, bg=THEME["bg"]); header.pack(fill="x", padx=20, pady=(16,8))
        tk.Label(header, text="🔑" if is_password else "📝",
                 bg=THEME["bg"], font=("Segoe UI", 20)).pack(side="left", padx=(0,12))
        tk.Label(header, text="Команда ожидает ввода", bg=THEME["bg"],
                 fg=THEME["cyan"], font=THEME["font_ui_b"]).pack(side="left", anchor="w")
        tk.Label(self, text=prompt, bg=THEME["bg"], fg=THEME["text"],
                 font=THEME["font_ui"], wraplength=340,
                 justify="left").pack(padx=20, pady=(0,8), anchor="w")
        self.entry = tk.Entry(self, bg=THEME["surface"], fg=THEME["cyan"],
                              insertbackground=THEME["cyan"], relief="flat",
                              font=THEME["font_mono"], width=40, show="•" if is_password else "")
        self.entry.pack(padx=20, pady=4, fill="x")
        self.entry.focus_set(); self.entry.bind("<Return>", lambda e: self._ok())
        if is_password:
            self.var_show = tk.BooleanVar(value=False)
            tk.Checkbutton(self, text="Показать", variable=self.var_show,
                           bg=THEME["bg"], fg=THEME["muted"], selectcolor=THEME["surface"],
                           activebackground=THEME["bg"],
                           command=lambda: self.entry.config(show="" if self.var_show.get() else "•"),
                           font=THEME["font_ui"]).pack(padx=20, anchor="w")
        btnf = tk.Frame(self, bg=THEME["bg"]); btnf.pack(pady=12)
        for text, cmd, fg in [("Отправить ↵", self._ok, THEME["cyan"]),
                               ("Отмена", self._cancel, THEME["muted"])]:
            tk.Button(btnf, text=text, command=cmd, bg=THEME["surface"], fg=fg,
                      relief="flat", font=THEME["font_ui_b"],
                      padx=14, pady=4).pack(side="left", padx=6)
        self.protocol("WM_DELETE_WINDOW", self._cancel)
        self.grab_set(); self.transient(parent)

    def _ok(self):    self.result = self.entry.get(); self.destroy()
    def _cancel(self): self.result = None; self.destroy()


# ─── Строка шага ─────────────────────────────────────────────────────────────
class StepRow(tk.Frame):
    TYPES = ["say", "run", "sudo", "input"]

    def __init__(self, parent, index, step, on_delete, on_change, **kw):
        super().__init__(parent, bg=THEME["surface"], **kw)
        self.on_delete = on_delete; self.on_change = on_change; self.index = index
        self.lbl_num = tk.Label(self, text=f"{index+1:02d}", bg=THEME["surface"],
                                fg=THEME["muted"], font=THEME["font_mono"], width=3)
        self.lbl_num.pack(side="left", padx=(8,4))
        self.var_type = tk.StringVar(value=step.type)
        self.cb_type = ttk.Combobox(self, textvariable=self.var_type, values=self.TYPES,
                                    width=6, state="readonly", font=THEME["font_mono"])
        self.cb_type.pack(side="left", padx=(0,6))
        self.var_type.trace_add("write", lambda *_: self._sync())
        self.var_text = tk.StringVar(value=step.text)
        self.entry = tk.Entry(self, textvariable=self.var_text, bg=THEME["bg"],
                              fg=THEME["text"], insertbackground=THEME["text"],
                              relief="flat", font=THEME["font_mono"])
        self.entry.pack(side="left", fill="x", expand=True, padx=(0,6))
        self.var_text.trace_add("write", lambda *_: self._sync())
        tk.Button(self, text="✕", bg=THEME["surface"], fg=THEME["border"],
                  activebackground=THEME["surface"], activeforeground=THEME["red"],
                  relief="flat", font=("Segoe UI", 11), width=2,
                  command=lambda: on_delete(self.index)).pack(side="right", padx=6)
        self.pack(fill="x", padx=4, pady=2, ipady=4)

    def _sync(self): self.on_change(self.index, self.var_type.get(), self.var_text.get())
    def set_index(self, i): self.index = i; self.lbl_num.config(text=f"{i+1:02d}")
    def highlight(self, active):
        self.config(highlightbackground=THEME["green"] if active else THEME["border"],
                    highlightthickness=1 if active else 0)
    def get_text(self): return self.var_text.get()
    def get_type(self): return self.var_type.get()


# ─── Главное окно ─────────────────────────────────────────────────────────────
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Mini Ansible"); self.configure(bg=THEME["bg"])
        self.geometry("1400x760"); self.minsize(1000, 580)

        self.playbook = Playbook(name="new_playbook")
        self.playbook.steps = [
            Step(type="say",   text="Начинаем создание пользователя"),
            Step(type="input", text="Имя пользователя", prompt="Имя пользователя", var="username"),
            Step(type="sudo",  text="adduser {{username}}"),
            Step(type="say",   text="Готово"),
        ]
        self.ssh_profile = None
        self.use_mock = tk.BooleanVar(value=True)
        self.use_tts  = tk.BooleanVar(value=False)
        self._runner = None; self._tts = None
        self._msg_q = queue.Queue()
        self._step_rows = []; self._pb_file = None; self._running = False
        self.ai = AISkill(); self._ai_busy = False

        self._build_ui()
        self._render_steps()
        self._poll()

    # ═════════════════════════════════════════════════════════════════════════
    # UI
    # ═════════════════════════════════════════════════════════════════════════
    def _build_ui(self):
        # ── Toolbar ──────────────────────────────────────────────────────────
        tb = tk.Frame(self, bg=THEME["surface"], height=40)
        tb.pack(fill="x"); tb.pack_propagate(False)

        def tbtn(text, cmd, fg=THEME["muted"], **kw):
            font = kw.pop("font", THEME["font_ui"])
            b = tk.Button(tb, text=text, command=cmd, bg=THEME["surface"], fg=fg,
                          activebackground=THEME["border"], activeforeground=fg,
                          relief="flat", font=font, padx=10, pady=6, **kw)
            b.pack(side="left"); return b

        tbtn("📂 Открыть",   self._load_file)
        tbtn("💾 Сохранить", self._save_file)
        tk.Frame(tb, bg=THEME["border"], width=1).pack(side="left", fill="y", pady=6, padx=4)
        tbtn("🔌 SSH", self._open_ssh_dialog, fg=THEME["blue"])
        self.lbl_host = tk.Label(tb, text="[MockSSH]", bg=THEME["surface"],
                                 fg=THEME["muted"], font=THEME["font_mono"])
        self.lbl_host.pack(side="left", padx=6)
        tk.Checkbutton(tb, text="Mock", variable=self.use_mock, bg=THEME["surface"],
                       fg=THEME["amber"], selectcolor=THEME["bg"],
                       activebackground=THEME["surface"],
                       font=THEME["font_ui"]).pack(side="left", padx=4)
        tk.Checkbutton(tb, text="TTS", variable=self.use_tts, bg=THEME["surface"],
                       fg=THEME["pink"], selectcolor=THEME["bg"],
                       activebackground=THEME["surface"],
                       font=THEME["font_ui"]).pack(side="left", padx=4)
        tk.Frame(tb, bg=THEME["border"], width=1).pack(side="left", fill="y", pady=6, padx=4)
        tbtn("🤖 ИИ", self._open_api_dialog, fg=THEME["purple"])
        self.lbl_ai_status = tk.Label(tb, text="ИИ: нет ключа", bg=THEME["surface"],
                                      fg=THEME["muted"], font=THEME["font_mono"])
        self.lbl_ai_status.pack(side="left", padx=4)
        self.btn_run = tbtn("▶  Запустить", self._run_or_stop,
                            fg=THEME["green"], font=THEME["font_ui_b"])
        self.btn_run.pack_configure(side="right", padx=8)

        # ── Три колонки ───────────────────────────────────────────────────────
        paned = tk.PanedWindow(self, orient="horizontal", bg=THEME["bg"],
                               sashwidth=4, sashrelief="flat")
        paned.pack(fill="both", expand=True)

        # ── Левая: шаги ───────────────────────────────────────────────────────
        left = tk.Frame(paned, bg=THEME["bg"])
        paned.add(left, minsize=300, width=380)
        lhdr = tk.Frame(left, bg=THEME["surface"]); lhdr.pack(fill="x")
        tk.Label(lhdr, text="  PLAYBOOK STEPS", bg=THEME["surface"],
                 fg=THEME["muted"], font=("Consolas", 9),
                 anchor="w").pack(side="left", fill="x", expand=True, pady=6)
        for lbl_txt, t, fg in [("+ say","say",THEME["pink"]),("+ run","run",THEME["green"]),
                                ("+ sudo","sudo",THEME["amber"]),("+ input","input",THEME["cyan"])]:
            tk.Button(lhdr, text=lbl_txt, command=lambda x=t: self._add_step(x),
                      bg=THEME["surface"], fg=fg, relief="flat",
                      activebackground=THEME["border"], activeforeground=fg,
                      font=("Consolas", 9), padx=5, pady=4).pack(side="left")

        self.steps_canvas = tk.Canvas(left, bg=THEME["bg"], highlightthickness=0)
        sc_scroll = tk.Scrollbar(left, orient="vertical", command=self.steps_canvas.yview)
        self.steps_canvas.configure(yscrollcommand=sc_scroll.set)
        sc_scroll.pack(side="right", fill="y")
        self.steps_canvas.pack(side="left", fill="both", expand=True)
        self.steps_frame = tk.Frame(self.steps_canvas, bg=THEME["bg"])
        self._steps_win = self.steps_canvas.create_window((0,0), window=self.steps_frame, anchor="nw")
        self.steps_frame.bind("<Configure>", lambda e: self.steps_canvas.configure(
            scrollregion=self.steps_canvas.bbox("all")))
        self.steps_canvas.bind("<Configure>", lambda e: self.steps_canvas.itemconfig(
            self._steps_win, width=e.width))
        self.lbl_status = tk.Label(left, text="Готов", bg=THEME["bg"],
                                   fg=THEME["muted"], font=THEME["font_mono"], anchor="w")
        self.lbl_status.pack(fill="x", padx=8, pady=4)

        # ── Центр: вкладки (Лог + Терминал агента) ───────────────────────────
        center = tk.Frame(paned, bg=THEME["bg"])
        paned.add(center, minsize=300, width=520)

        # вкладки
        self.nb = ttk.Notebook(center)
        self.nb.pack(fill="both", expand=True)

        # стиль вкладок
        style = ttk.Style()
        style.theme_use("default")
        style.configure("TNotebook", background=THEME["bg"], borderwidth=0)
        style.configure("TNotebook.Tab", background=THEME["surface"],
                        foreground=THEME["muted"], padding=[12, 4],
                        font=("Consolas", 9))
        style.map("TNotebook.Tab",
                  background=[("selected", THEME["bg"])],
                  foreground=[("selected", THEME["text"])])

        # вкладка 1: лог выполнения playbook
        log_frame = tk.Frame(self.nb, bg=THEME["bg"])
        self.nb.add(log_frame, text="  📋 Лог  ")
        self._build_log_tab(log_frame)

        # вкладка 2: агент
        agent_frame = tk.Frame(self.nb, bg=THEME["bg"])
        self.nb.add(agent_frame, text="  🤖 Агент  ")
        self._build_agent_tab(agent_frame)

        # ── Правая: ИИ-чат ────────────────────────────────────────────────────
        right = tk.Frame(paned, bg=THEME["bg"])
        paned.add(right, minsize=240, width=300)
        self._build_ai_panel(right)

    def _build_log_tab(self, parent):
        chdr = tk.Frame(parent, bg=THEME["surface"]); chdr.pack(fill="x")
        tk.Label(chdr, text="  EXECUTION LOG", bg=THEME["surface"],
                 fg=THEME["muted"], font=("Consolas", 9),
                 anchor="w").pack(side="left", fill="x", expand=True, pady=6)
        tk.Button(chdr, text="📋 Копировать", command=self._copy_log,
                  bg=THEME["surface"], fg=THEME["muted"], relief="flat",
                  font=("Consolas", 9), padx=8).pack(side="right")
        tk.Button(chdr, text="Очистить", command=self._clear_log,
                  bg=THEME["surface"], fg=THEME["muted"], relief="flat",
                  font=("Consolas", 9), padx=8).pack(side="right")

        # state=normal + cursor=xterm = можно выделять мышкой
        self.log_text = scrolledtext.ScrolledText(
            parent, bg=THEME["bg"], fg=THEME["text"],
            font=THEME["font_mono"], state="normal", cursor="xterm",
            relief="flat", wrap="word", padx=8, pady=6)
        self.log_text.pack(fill="both", expand=True)
        self.log_text.bind("<Key>", lambda e: "break")
        self.log_text.bind("<Control-c>", self._on_log_copy)
        for tag, fg in TAG_COLORS.items():
            self.log_text.tag_config(tag, foreground=fg)
        self.log_text.tag_config("TS", foreground=THEME["border"])

        self.progress = ttk.Progressbar(parent, mode="determinate")
        self.progress.pack(fill="x")

        ypanel = tk.Frame(parent, bg=THEME["surface"]); ypanel.pack(fill="x")
        tk.Label(ypanel, text="  YAML", bg=THEME["surface"],
                 fg=THEME["muted"], font=("Consolas", 9),
                 anchor="w").pack(fill="x", pady=4)
        self.yaml_text = scrolledtext.ScrolledText(
            parent, bg=THEME["surface"], fg=THEME["muted"],
            font=("Consolas", 9), height=5, state="disabled",
            relief="flat", wrap="none", padx=8)
        self.yaml_text.pack(fill="x")

    def _build_agent_tab(self, parent):
        agent_paned = tk.PanedWindow(parent, orient="vertical",
                                     bg=THEME["bg"], sashwidth=4)
        agent_paned.pack(fill="both", expand=True)

        self.terminal = TerminalWidget(agent_paned)
        agent_paned.add(self.terminal, minsize=200, height=360)

        self.agent_panel = AgentPanel(
            agent_paned,
            terminal=self.terminal,
            get_ssh_profile_fn=lambda: self.ssh_profile,
            get_ai_fn=lambda: self.ai,
        )
        agent_paned.add(self.agent_panel, minsize=200, height=260)

        self.terminal.writeln("  Mini Ansible — ИИ-агент с потоковым PTY", "agent")
        self.terminal.writeln("  Вывод идёт в реальном времени как в настоящем SSH", "muted")
        self.terminal.writeln("  Режим Review: агент предлагает команды — вы подтверждаете", "muted")
        self.terminal.writeln("═" * 60, "muted")

    def _build_ai_panel(self, parent):
        ahdr = tk.Frame(parent, bg=THEME["surface"]); ahdr.pack(fill="x")
        tk.Label(ahdr, text="  💬 ИИ-ЧАТ", bg=THEME["surface"],
                 fg=THEME["purple"], font=("Consolas", 9, "bold"),
                 anchor="w").pack(side="left", fill="x", expand=True, pady=6)
        tk.Button(ahdr, text="Очистить", command=self._ai_clear_chat,
                  bg=THEME["surface"], fg=THEME["muted"], relief="flat",
                  font=("Consolas", 9), padx=8).pack(side="right")

        qf = tk.Frame(parent, bg=THEME["bg"]); qf.pack(fill="x", padx=6, pady=6)
        def qbtn(text, cmd, fg=THEME["purple"]):
            tk.Button(qf, text=text, command=cmd, bg=THEME["surface"], fg=fg,
                      activebackground=THEME["border"], activeforeground=fg,
                      relief="flat", font=("Consolas", 9),
                      padx=6, pady=3, wraplength=160, justify="left").pack(fill="x", pady=2)
        qbtn("✨ Объяснить последнюю команду", self._ai_explain_selected)
        qbtn("🔧 Исправить ошибку из лога",    self._ai_fix_last_error, fg=THEME["amber"])
        qbtn("📋 Сгенерировать playbook...",    self._ai_gen_dialog,     fg=THEME["green"])

        tk.Frame(parent, bg=THEME["border"], height=1).pack(fill="x", padx=6, pady=2)

        self.ai_log = scrolledtext.ScrolledText(
            parent, bg=THEME["bg"], fg=THEME["text"],
            font=("Consolas", 9), state="disabled",
            relief="flat", wrap="word", padx=8, pady=6)
        self.ai_log.pack(fill="both", expand=True)
        self.ai_log.tag_config("user", foreground=THEME["blue"])
        self.ai_log.tag_config("ai",   foreground=THEME["purple"])
        self.ai_log.tag_config("sys",  foreground=THEME["muted"])
        self.ai_log.tag_config("err",  foreground=THEME["red"])
        self.ai_log.tag_config("ok",   foreground=THEME["green"])

        self.ai_busy_lbl = tk.Label(parent, text="", bg=THEME["bg"],
                                    fg=THEME["purple"], font=("Consolas", 9))
        self.ai_busy_lbl.pack(fill="x", padx=8)

        inp_frame = tk.Frame(parent, bg=THEME["surface"]); inp_frame.pack(fill="x", pady=(4,0))
        self.ai_entry = tk.Entry(inp_frame, bg=THEME["surface"], fg=THEME["text"],
                                 insertbackground=THEME["text"], relief="flat",
                                 font=("Consolas", 10))
        self.ai_entry.pack(side="left", fill="x", expand=True, padx=(8,4), pady=6)
        self.ai_entry.bind("<Return>", lambda e: self._ai_send())
        tk.Button(inp_frame, text="→", command=self._ai_send, bg=THEME["surface"],
                  fg=THEME["purple"], activebackground=THEME["border"],
                  relief="flat", font=("Consolas", 11), padx=8).pack(side="right", padx=(0,6))

        self._ai_log("sys", "Настройте ИИ через кнопку 🤖 ИИ\nРекомендуем: Ollama + qwen2.5:7b\n\n"
                            "Вкладка «Агент» — автономное выполнение задач")

    # ═════════════════════════════════════════════════════════════════════════
    # Лог
    # ═════════════════════════════════════════════════════════════════════════
    def _on_log_copy(self, event=None):
        try:
            sel = self.log_text.get(tk.SEL_FIRST, tk.SEL_LAST)
            self.clipboard_clear(); self.clipboard_append(sel)
        except tk.TclError: pass
        return "break"

    def _copy_log(self):
        text = self.log_text.get("1.0", "end").strip()
        self.clipboard_clear(); self.clipboard_append(text)
        self.lbl_status.config(text="Скопировано ✓", fg=THEME["cyan"])
        self.after(1500, lambda: self.lbl_status.config(text="Готов", fg=THEME["muted"]))

    def _log(self, tag, text):
        ts = time.strftime("%H:%M:%S")
        self.log_text.insert("end", ts + "  ", "TS")
        self.log_text.insert("end", f"{tag:<6}", tag)
        self.log_text.insert("end", "  " + text + "\n")
        self.log_text.see("end")

    def _clear_log(self):
        self.log_text.delete("1.0", "end"); self.progress["value"] = 0

    def _get_full_log(self):
        return self.log_text.get("1.0", "end").strip()

    # ═════════════════════════════════════════════════════════════════════════
    # ИИ-чат
    # ═════════════════════════════════════════════════════════════════════════
    def _ai_log(self, tag, text):
        self.ai_log.config(state="normal")
        self.ai_log.insert("end", text + "\n", tag)
        self.ai_log.config(state="disabled"); self.ai_log.see("end")

    def _ai_set_busy(self, busy, msg="Думаю…"):
        self._ai_busy = busy
        self.ai_busy_lbl.config(text=msg if busy else "")
        self.ai_entry.config(state="disabled" if busy else "normal")

    def _ai_clear_chat(self):
        self.ai_log.config(state="normal"); self.ai_log.delete("1.0", "end")
        self.ai_log.config(state="disabled"); self.ai.clear_history()

    def _open_api_dialog(self):
        dlg = AISettingsDialog(self, self.ai)
        if dlg.result:
            name = self.ai.active_backend_name
            self.lbl_ai_status.config(text=f"ИИ: {name} ✓", fg=THEME["purple"])
            self._ai_log("ok", f"Бэкенд: {name}. Готов к работе.")

    def _ai_send(self):
        if self._ai_busy: return
        text = self.ai_entry.get().strip()
        if not text: return
        self.ai_entry.delete(0, "end")
        self._ai_log("user", f"▶ {text}"); self._ai_set_busy(True)
        def on_ok(a): self.after(0, lambda: [self._ai_log("ai", f"🤖 {a}"), self._ai_set_busy(False)])
        def on_err(e): self.after(0, lambda: [self._ai_log("err", f"Ошибка: {e}"), self._ai_set_busy(False)])
        self.ai.chat(text, on_ok, on_err)

    def _ai_explain_selected(self):
        if self._ai_busy: return
        cmd = next((r.get_text() for r in reversed(self._step_rows)
                    if r.get_type() in ("run","sudo") and r.get_text().strip()), None)
        if not cmd: self._ai_log("sys", "Нет команд run/sudo."); return
        self._ai_log("user", f"▶ Объясни: {cmd}"); self._ai_set_busy(True, "Анализирую…")
        def on_ok(a): self.after(0, lambda: [self._ai_log("ai", f"🤖 {a}"), self._ai_set_busy(False)])
        def on_err(e): self.after(0, lambda: [self._ai_log("err", f"Ошибка: {e}"), self._ai_set_busy(False)])
        self.ai.explain_command(cmd, on_ok, on_err)

    def _ai_fix_last_error(self):
        if self._ai_busy: return
        full_log = self._get_full_log()
        if not full_log: self._ai_log("sys", "Лог пуст."); return
        self._ai_log("user", "▶ Анализирую ошибку в логе…")
        self._ai_set_busy(True, "Анализирую полный лог…")
        lines = full_log.splitlines()
        last_cmd = ""
        for i, l in enumerate(lines):
            if "ERR" in l:
                for j in range(i-1, max(i-8,-1), -1):
                    if "RUN" in lines[j] and "$" in lines[j]:
                        last_cmd = lines[j].split("$")[-1].strip(); break
        def on_ok(a): self.after(0, lambda: [self._ai_log("ai", f"🤖 {a}"), self._ai_set_busy(False)])
        def on_err(e): self.after(0, lambda: [self._ai_log("err", f"Ошибка: {e}"), self._ai_set_busy(False)])
        self.ai.suggest_fix(last_cmd, full_log, on_ok, on_err)

    def _ai_gen_dialog(self):
        if self._ai_busy: return
        dlg = tk.Toplevel(self); dlg.title("Генерация playbook")
        dlg.configure(bg=THEME["bg"]); dlg.resizable(False, False)
        tk.Label(dlg, text="Опишите задачу:", bg=THEME["bg"], fg=THEME["muted"],
                 font=THEME["font_ui"]).pack(padx=20, pady=(16,4), anchor="w")
        txt = tk.Text(dlg, bg=THEME["surface"], fg=THEME["text"],
                      insertbackground=THEME["text"], relief="flat",
                      font=THEME["font_mono"], width=50, height=5)
        txt.pack(padx=20, pady=4); txt.insert("end", "Установить и настроить nginx")
        def generate():
            desc = txt.get("1.0","end").strip()
            if not desc: return
            dlg.destroy()
            self._ai_log("user", f"▶ Сгенерируй playbook: {desc}")
            self._ai_set_busy(True, "Генерирую…")
            def on_ok(data):
                def apply():
                    try:
                        self.playbook.steps = [Step(type=s.get("type","run"), text=s.get("text",""))
                                               for s in data.get("steps",[])]
                        self.playbook.name = data.get("name","ai_generated")
                        self._render_steps()
                        self._ai_log("ok", f"✓ Playbook «{self.playbook.name}»: {len(self.playbook.steps)} шагов")
                        self._ai_set_busy(False)
                    except Exception as e:
                        self._ai_log("err", f"Ошибка: {e}"); self._ai_set_busy(False)
                self.after(0, apply)
            def on_err(e):
                self.after(0, lambda: [self._ai_log("err", f"Ошибка: {e}"), self._ai_set_busy(False)])
            self.ai.generate_playbook(desc, on_ok, on_err)
        btnf = tk.Frame(dlg, bg=THEME["bg"]); btnf.pack(pady=12)
        for text, cmd, fg in [("✨ Сгенерировать", generate, THEME["green"]),
                               ("Отмена", dlg.destroy, THEME["muted"])]:
            tk.Button(btnf, text=text, command=cmd, bg=THEME["surface"], fg=fg,
                      relief="flat", font=THEME["font_ui_b"], padx=14, pady=4).pack(side="left", padx=6)
        dlg.grab_set(); dlg.transient(self)

    # ═════════════════════════════════════════════════════════════════════════
    # Интерактивный ввод
    # ═════════════════════════════════════════════════════════════════════════
    def _show_input_dialog(self, prompt, var, is_password):
        self.lbl_status.config(text="⌨ Ожидание ввода…", fg=THEME["cyan"])
        dlg = InputDialog(self, prompt, var, is_password)
        self.wait_window(dlg)
        if self._runner: self._runner.provide_input(dlg.result)
        if dlg.result is None:
            self.lbl_status.config(text="Ввод отменён", fg=THEME["red"])

    # ═════════════════════════════════════════════════════════════════════════
    # Шаги
    # ═════════════════════════════════════════════════════════════════════════
    def _render_steps(self):
        for w in self.steps_frame.winfo_children(): w.destroy()
        self._step_rows.clear()
        for i, step in enumerate(self.playbook.steps):
            row = StepRow(self.steps_frame, i, step,
                          on_delete=self._delete_step, on_change=self._change_step)
            self._step_rows.append(row)
        self._update_yaml()

    def _add_step(self, t):
        self.playbook.steps.append(Step(type=t, text=""))
        self._render_steps()
        self.steps_canvas.update_idletasks(); self.steps_canvas.yview_moveto(1.0)

    def _delete_step(self, idx):
        if 0 <= idx < len(self.playbook.steps):
            self.playbook.steps.pop(idx); self._render_steps()

    def _change_step(self, idx, t, text):
        if 0 <= idx < len(self.playbook.steps):
            s = self.playbook.steps[idx]
            s.type = t; s.text = text; s.command = text
            if t == "input": s.prompt = text
            self._update_yaml()

    def _highlight_step(self, idx):
        for i, row in enumerate(self._step_rows): row.highlight(i == idx)

    def _update_yaml(self):
        lines = ["# mini-ansible playbook", "---", f"name: {self.playbook.name}", "tasks:"]
        if self.ssh_profile:
            lines.insert(2,"connection:"); lines.insert(3,f"  host: {self.ssh_profile.host}")
            lines.insert(4,f"  username: {self.ssh_profile.username}")
        for s in self.playbook.steps:
            if s.type == "say":   lines += [f"  - type: say",   f"    message: \"{s.text}\""]
            elif s.type=="input": lines += [f"  - type: input",  f"    prompt: \"{s.text}\"", f"    var: \"{s.var or 'value'}\""]
            else:                 lines += [f"  - type: {s.type}", f"    command: \"{s.text}\""]
        self.yaml_text.config(state="normal"); self.yaml_text.delete("1.0","end")
        self.yaml_text.insert("end", "\n".join(lines)); self.yaml_text.config(state="disabled")

    # ═════════════════════════════════════════════════════════════════════════
    # Файлы / SSH
    # ═════════════════════════════════════════════════════════════════════════
    def _load_file(self):
        path = filedialog.askopenfilename(title="Открыть playbook",
                                         filetypes=[("YAML","*.yml *.yaml"),("Все","*")])
        if not path: return
        try:
            self.playbook = load_playbook(path); self._pb_file = path
            if self.playbook.host: self.ssh_profile = self.playbook.host; self._update_host_label()
            self._render_steps(); self.title(f"Mini Ansible — {os.path.basename(path)}")
            self._log("INFO", f"Загружен: {path}")
        except Exception as e: messagebox.showerror("Ошибка", f"Не удалось загрузить:\n{e}")

    def _save_file(self):
        path = self._pb_file or filedialog.asksaveasfilename(
            title="Сохранить playbook", defaultextension=".yml",
            filetypes=[("YAML","*.yml"),("Все","*")], initialfile=f"{self.playbook.name}.yml")
        if not path: return
        try:
            if self.ssh_profile: self.playbook.host = self.ssh_profile
            save_playbook(path, self.playbook); self._pb_file = path
            self._log("OK", f"Сохранён: {path}")
        except Exception as e: messagebox.showerror("Ошибка", f"Не удалось сохранить:\n{e}")

    def _open_ssh_dialog(self):
        dlg = SSHDialog(self, self.ssh_profile)
        if dlg.result:
            self.ssh_profile = dlg.result; self.use_mock.set(False)
            self._update_host_label(); self._update_yaml()

    def _update_host_label(self):
        if self.ssh_profile and self.ssh_profile.host:
            self.lbl_host.config(
                text=f"{self.ssh_profile.username}@{self.ssh_profile.host}:{self.ssh_profile.port}",
                fg=THEME["green"])
        else:
            self.lbl_host.config(text="[MockSSH]", fg=THEME["muted"])

    # ═════════════════════════════════════════════════════════════════════════
    # Запуск playbook
    # ═════════════════════════════════════════════════════════════════════════
    def _run_or_stop(self):
        if self._running: self._stop_runner()
        else: self._start_runner()

    def _start_runner(self):
        if not self.playbook.steps:
            messagebox.showwarning("Пусто", "Добавьте хотя бы один шаг"); return
        if not self.use_mock.get() and not self.ssh_profile:
            messagebox.showwarning("SSH", "Настройте SSH или включите Mock"); return
        tts_fn = None
        if self.use_tts.get():
            self._tts = get_tts()
            if self._tts.available: tts_fn = self._tts.say
            else: self._log("WARN", f"TTS недоступен: {self._tts.error}")
        self._msg_q = queue.Queue()
        self._runner = PlaybookRunner(
            playbook=self.playbook, msg_queue=self._msg_q,
            ssh_profile=None if self.use_mock.get() else self.ssh_profile,
            mock=self.use_mock.get(), tts_fn=tts_fn)
        self._runner.start(); self._running = True
        self.btn_run.config(text="⏹  Стоп", fg=THEME["red"])
        self.lbl_status.config(text="Выполняется…", fg=THEME["amber"])
        # переключиться на вкладку лога
        self.nb.select(0)

    def _stop_runner(self):
        if self._runner: self._runner.stop()

    def _on_done(self, success):
        self._running = False
        self.btn_run.config(text="▶  Запустить", fg=THEME["green"])
        for row in self._step_rows: row.highlight(False)
        if success:
            self.lbl_status.config(text="Выполнено ✓", fg=THEME["green"])
            self.progress["value"] = 100
        else:
            self.lbl_status.config(text="Завершено с ошибкой", fg=THEME["red"])
            if self.ai.api_key:
                self._ai_log("sys", "Ошибка. Нажмите «Исправить ошибку из лога».")

    # ═════════════════════════════════════════════════════════════════════════
    # Poll
    # ═════════════════════════════════════════════════════════════════════════
    def _poll(self):
        try:
            while True:
                msg = self._msg_q.get_nowait()
                kind = msg[0]
                if kind == "log":
                    self._log(msg[1], msg[2])
                elif kind == "progress":
                    self.progress["maximum"] = msg[2]; self.progress["value"] = msg[1]
                    self._highlight_step(msg[1]-1)
                    self.lbl_status.config(text=f"Шаг {msg[1]}/{msg[2]}", fg=THEME["amber"])
                elif kind == "done":
                    self._on_done(msg[1])
                elif kind == "start":
                    self._clear_log()
                elif kind == "input_request":
                    _, prompt, var, is_password = msg
                    self._show_input_dialog(prompt, var, is_password)
        except queue.Empty:
            pass
        self.after(80, self._poll)


def main():
    try:
        from ctypes import windll
        windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass
    app = App()
    app.mainloop()

if __name__ == "__main__":
    main()
