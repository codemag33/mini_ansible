"""
runner.py — ядро Mini Ansible
Поддерживает реальный SSH (paramiko), MockSSH и интерактивные команды.
"""

import paramiko
import yaml
import threading
import queue
import time
import socket
from dataclasses import dataclass, field
from typing import Optional, Callable


# ─── Модели ──────────────────────────────────────────────────────────────────

@dataclass
class SSHProfile:
    host: str
    port: int = 22
    username: str = "root"
    password: Optional[str] = None
    key_path: Optional[str] = None
    timeout: int = 15


@dataclass
class Step:
    type: str          # "say" | "run" | "sudo" | "input"
    text: str = ""
    command: str = ""
    # для шага "input": prompt — вопрос пользователю, var — имя переменной
    prompt: str = ""
    var: str = ""


@dataclass
class Playbook:
    name: str = "unnamed"
    host: Optional[SSHProfile] = None
    steps: list = field(default_factory=list)


# ─── Загрузка / сохранение YAML ──────────────────────────────────────────────

def load_playbook(path: str) -> Playbook:
    with open(path, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    pb = Playbook(name=data.get("name", "unnamed"))
    conn = data.get("connection", {})
    if conn:
        pb.host = SSHProfile(
            host=conn.get("host", "localhost"),
            port=int(conn.get("port", 22)),
            username=conn.get("username", "root"),
            password=conn.get("password"),
            key_path=conn.get("key_path"),
            timeout=int(conn.get("timeout", 15)),
        )
    for raw in data.get("tasks", []):
        t = raw.get("type", "run")
        text = raw.get("message") or raw.get("command") or raw.get("text", "")
        pb.steps.append(Step(
            type=t, text=text, command=text,
            prompt=raw.get("prompt", ""),
            var=raw.get("var", ""),
        ))
    return pb


def save_playbook(path: str, pb: Playbook):
    data = {"name": pb.name, "tasks": []}
    if pb.host:
        data["connection"] = {
            "host": pb.host.host, "port": pb.host.port,
            "username": pb.host.username,
        }
        if pb.host.password:  data["connection"]["password"] = pb.host.password
        if pb.host.key_path:  data["connection"]["key_path"] = pb.host.key_path
    for s in pb.steps:
        if s.type == "say":
            data["tasks"].append({"type": "say", "message": s.text})
        elif s.type == "input":
            data["tasks"].append({"type": "input", "prompt": s.prompt or s.text, "var": s.var})
        else:
            data["tasks"].append({"type": s.type, "command": s.text})
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, default_flow_style=False)


# ─── SSH-клиент ──────────────────────────────────────────────────────────────

class SSHClient:
    def __init__(self, profile: SSHProfile, log_fn: Callable):
        self.profile = profile
        self.log = log_fn
        self._client: Optional[paramiko.SSHClient] = None

    def connect(self) -> bool:
        self.log("INFO", f"Подключение к {self.profile.username}@{self.profile.host}:{self.profile.port} …")
        c = paramiko.SSHClient()
        c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        try:
            kwargs = dict(
                hostname=self.profile.host, port=self.profile.port,
                username=self.profile.username, timeout=self.profile.timeout,
                banner_timeout=self.profile.timeout,
            )
            if self.profile.key_path:   kwargs["key_filename"] = self.profile.key_path
            elif self.profile.password: kwargs["password"] = self.profile.password
            c.connect(**kwargs)
            self._client = c
            self.log("OK", f"SSH соединение установлено ({self.profile.host})")
            return True
        except paramiko.AuthenticationException:
            self.log("ERR", "Ошибка аутентификации: неверный пароль или ключ")
        except socket.timeout:
            self.log("ERR", f"Таймаут подключения ({self.profile.timeout}с)")
        except socket.gaierror as e:
            self.log("ERR", f"Не удалось разрешить хост: {e}")
        except Exception as e:
            self.log("ERR", f"Ошибка SSH: {e}")
        return False

    def run(self, command: str, sudo: bool = False,
            input_text: str = "") -> tuple[int, str, str]:
        """
        Выполнить команду.
        input_text — данные для stdin (пароли, подтверждения и т.д.)
        """
        if not self._client:
            return -1, "", "Нет подключения"
        cmd = command
        if sudo and not command.strip().startswith("sudo"):
            cmd = f"sudo {command}"
        try:
            stdin, stdout, stderr = self._client.exec_command(
                cmd, timeout=60, get_pty=True)
            if input_text:
                # небольшая пауза чтобы команда успела запросить ввод
                time.sleep(0.3)
                stdin.write(input_text if input_text.endswith("\n") else input_text + "\n")
                stdin.flush()
            out = stdout.read().decode(errors="replace")
            err = stderr.read().decode(errors="replace")
            code = stdout.channel.recv_exit_status()
            return code, out, err
        except Exception as e:
            return -1, "", str(e)

    def run_interactive(self, command: str,
                        interactions: list[tuple[str, str]],
                        sudo: bool = False) -> tuple[int, str, str]:
        """
        Выполнить команду с последовательным интерактивным вводом.
        interactions = [(ожидаемая_подстрока, ответ), ...]
        Например: [("password", "secret"), ("confirm", "secret")]
        """
        if not self._client:
            return -1, "", "Нет подключения"
        cmd = f"sudo {command}" if sudo and not command.startswith("sudo") else command
        try:
            chan = self._client.invoke_shell()
            chan.settimeout(30)
            time.sleep(0.2)
            # очистить приветствие
            if chan.recv_ready():
                chan.recv(4096)

            chan.send(cmd + "\n")
            output = ""
            deadline = time.time() + 60

            pending = list(interactions)
            while time.time() < deadline:
                if chan.recv_ready():
                    chunk = chan.recv(4096).decode(errors="replace")
                    output += chunk
                    if pending:
                        trigger, response = pending[0]
                        if trigger.lower() in output.lower():
                            time.sleep(0.15)
                            chan.send(response + "\n")
                            pending.pop(0)
                            output = ""  # сбросить буфер для следующего триггера
                elif not pending and chan.exit_status_ready():
                    break
                else:
                    time.sleep(0.05)

            code = chan.recv_exit_status() if chan.exit_status_ready() else 0
            chan.close()
            return code, output, ""
        except Exception as e:
            return -1, "", str(e)

    def disconnect(self):
        if self._client:
            self._client.close()
            self._client = None
            self.log("INFO", "SSH соединение закрыто")


# ─── MockSSH ─────────────────────────────────────────────────────────────────

MOCK_DB = {
    "apt": ["Reading package lists... Done", "Building dependency tree... Done",
            "0 upgraded, 12 newly installed, 0 to remove"],
    "apt-get": ["Reading package lists... Done", "Building dependency tree",
                "The following NEW packages will be installed:",
                "  nginx python3 git", "0 upgraded, 3 newly installed",
                "Setting up nginx (1.24.0-0ubuntu1) ..."],
    "useradd": [""],
    "adduser": ["Adding user...", "Adding new group...", "Adding new user...",
                "New password: ", "Retype new password: ",
                "passwd: password updated successfully"],
    "passwd": ["New password: ", "Retype new password: ",
               "passwd: password updated successfully"],
    "usermod": [""],
    "groupadd": [""],
    "systemctl enable": ["Created symlink /etc/systemd/system/multi-user.target.wants/"],
    "systemctl start":   [""],
    "systemctl restart": [""],
    "systemctl status":  ["● nginx.service - A high performance web server",
                          "   Active: active (running)"],
    "pip3 install": ["Collecting package", "Successfully installed package-1.0"],
    "git": ["Already up to date."],
    "echo": [""],
    "ls": ["bin  etc  home  lib  opt  root  srv  tmp  usr  var"],
    "whoami": ["root"],
    "hostname": ["server-01"],
    "uptime": [" 12:00:01 up 5 days,  3:42,  load average: 0.08"],
    "df": ["Filesystem      Size  Used Avail Use%\n/dev/sda1        50G   12G   36G  25%"],
    "free": ["       total   used   free\nMem:  8192000 2048000 6144000"],
    "uname": ["Linux server-01 5.15.0-88-generic x86_64 GNU/Linux"],
    "python3": ["Python 3.10.12"],
    "nginx":   ["nginx version: nginx/1.24.0"],
    "chmod": [""],
    "chown": [""],
    "mkdir": [""],
    "cp": [""],
    "mv": [""],
    "rm": [""],
}


class MockSSHClient:
    def __init__(self, log_fn: Callable):
        self.log = log_fn

    def connect(self) -> bool:
        self.log("INFO", "MockSSH: имитация подключения …")
        time.sleep(0.3)
        self.log("OK", "MockSSH: соединение установлено (виртуальный сервер)")
        return True

    def run(self, command: str, sudo: bool = False,
            input_text: str = "") -> tuple[int, str, str]:
        base = command.strip().split("&&")[0].strip()
        for key, lines in MOCK_DB.items():
            if base.startswith(key):
                return 0, "\n".join(lines), ""
        return 0, f"mock: {base.split()[0]} → exit 0", ""

    def run_interactive(self, command: str, interactions, sudo=False):
        return self.run(command)

    def disconnect(self):
        self.log("INFO", "MockSSH: соединение закрыто")


# ─── Исполнитель плейбука ─────────────────────────────────────────────────────

class PlaybookRunner(threading.Thread):
    """
    Запускается в отдельном потоке.
    Поддерживает интерактивный ввод через msg_queue:
      GUI → runner: ("input_response", value)
      runner → GUI: ("input_request", prompt, var, is_password)
    """

    def __init__(self, playbook: Playbook, msg_queue: queue.Queue,
                 ssh_profile: Optional[SSHProfile] = None,
                 mock: bool = False,
                 tts_fn: Optional[Callable] = None):
        super().__init__(daemon=True)
        self.playbook = playbook
        self.q = msg_queue
        self.ssh_profile = ssh_profile or playbook.host
        self.mock = mock
        self.tts_fn = tts_fn
        self._stop_event = threading.Event()
        self._input_q: queue.Queue = queue.Queue()  # ответы от GUI

    def stop(self):
        self._stop_event.set()
        # разблокировать ожидание ввода если есть
        self._input_q.put(None)

    def log(self, tag: str, text: str):
        self.q.put(("log", tag, text))

    def _ask_input(self, prompt: str, var: str, is_password: bool = False) -> Optional[str]:
        """Запросить ввод у пользователя через GUI. Блокирует поток."""
        self.q.put(("input_request", prompt, var, is_password))
        value = self._input_q.get()  # ждём ответа из GUI
        return value  # None если отменено

    def provide_input(self, value: str):
        """Вызывается из GUI когда пользователь ввёл данные."""
        self._input_q.put(value)

    # ── Определение интерактивных команд ────────────────────────────────────

    INTERACTIVE_PATTERNS = {
        # паттерн: [(триггер, переменная, is_password), ...]
        "adduser":  [("password:", "Пароль нового пользователя", True),
                     ("Retype",    "Повторите пароль",           True),
                     ("Full Name", "Полное имя (Enter чтобы пропустить)", False),
                     ("Room",      "Номер комнаты (Enter)",      False),
                     ("Work",      "Рабочий телефон (Enter)",    False),
                     ("Home",      "Домашний телефон (Enter)",   False),
                     ("Other",     "Другое (Enter)",             False),
                     ("correct",   "Данные верны? (Y/n)",        False)],
        "passwd":   [("password:", "Новый пароль",     True),
                     ("Retype",    "Повторите пароль", True)],
        "mysql_secure_installation": [
                    ("password",  "Пароль root MySQL", True),
                    ("again",     "Повторите пароль",  True),
                    ("Y/n",       "Ответ (Y/n)",       False)],
        "apt-get install": [],   # не интерактивная с -y
    }

    def _is_interactive(self, command: str) -> list:
        """Вернуть список интерактивных шагов если команда интерактивная."""
        cmd = command.strip().lstrip("sudo").strip()
        for pattern, steps in self.INTERACTIVE_PATTERNS.items():
            if cmd.startswith(pattern) and steps:
                return steps
        return []

    # ── Основной цикл ────────────────────────────────────────────────────────

    def run(self):
        self.q.put(("start",))
        steps = self.playbook.steps
        total = len(steps)
        variables: dict[str, str] = {}  # переменные из шагов type=input

        if total == 0:
            self.log("ERR", "Playbook пуст — нечего выполнять")
            self.q.put(("done", False))
            return

        client = MockSSHClient(self.log) if (self.mock or not self.ssh_profile) \
                 else SSHClient(self.ssh_profile, self.log)

        if not client.connect():
            self.q.put(("done", False))
            return

        success = True
        for i, step in enumerate(steps):
            if self._stop_event.is_set():
                self.log("WARN", "Выполнение прервано пользователем")
                success = False
                break

            label = f"[{i+1:02d}/{total:02d}]"
            self.q.put(("progress", i + 1, total))

            # ── say ──────────────────────────────────────────────────────────
            if step.type == "say":
                msg = self._interpolate(step.text, variables)
                self.log("SAY", f"{label} {msg}")
                if self.tts_fn:
                    try: self.tts_fn(msg)
                    except Exception as e: self.log("WARN", f"TTS: {e}")

            # ── input — запрос ввода у пользователя ─────────────────────────
            elif step.type == "input":
                prompt = step.prompt or step.text or "Введите значение"
                var = step.var or "value"
                is_pass = any(w in prompt.lower() for w in ("пароль", "password", "secret"))
                self.log("INPUT", f"{label} Ожидание ввода: {prompt}")
                value = self._ask_input(prompt, var, is_pass)
                if value is None:
                    self.log("WARN", "Ввод отменён — выполнение остановлено")
                    success = False
                    break
                variables[var] = value
                display = "***" if is_pass else value
                self.log("OK", f"Переменная {var} = {display}")

            # ── run / sudo ───────────────────────────────────────────────────
            elif step.type in ("run", "sudo"):
                sudo = step.type == "sudo"
                command = self._interpolate(step.text, variables)
                self.log("RUN", f"{label} $ {command}")

                # проверить нужен ли интерактивный ввод
                interactive_steps = self._is_interactive(command)

                if interactive_steps and not self.mock:
                    # собрать ответы от пользователя заранее
                    interactions = []
                    for trigger, prompt, is_pass in interactive_steps:
                        val = self._ask_input(prompt, prompt, is_pass)
                        if val is None:
                            self.log("WARN", "Ввод отменён")
                            success = False
                            break
                        display = "***" if is_pass else val
                        self.log("OK", f"  ↳ {prompt}: {display}")
                        interactions.append((trigger, val))
                    if not success:
                        break
                    code, out, err = client.run_interactive(command, interactions, sudo)
                else:
                    # обычный запуск, stdin из переменных если есть
                    stdin_data = variables.get("__stdin__", "")
                    code, out, err = client.run(command, sudo=sudo, input_text=stdin_data)

                # вывод
                if out.strip():
                    for line in out.strip().splitlines():
                        if line.strip():
                            self.log("OUT", line)
                if err.strip():
                    for line in err.strip().splitlines():
                        if line.strip():
                            self.log("WARN", line)

                if code != 0:
                    self.log("ERR", f"exit {code}")
                    success = False
                    break
                else:
                    self.log("OK", "exit 0")

            time.sleep(0.05)

        client.disconnect()
        self.q.put(("done", success))

    def _interpolate(self, text: str, variables: dict) -> str:
        """Подставить переменные {{var}} в текст."""
        for k, v in variables.items():
            text = text.replace(f"{{{{{k}}}}}", v)
        return text
