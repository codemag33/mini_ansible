"""
pty_shell.py — настоящий интерактивный PTY через paramiko.invoke_shell()
Байты идут в реальном времени, как в настоящем SSH-клиенте.
"""

import threading
import queue
import time
import re
import socket
from typing import Callable, Optional
import paramiko

ANSI = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])')

# Паттерны которые означают что shell готов к следующей команде
PROMPT_RE = re.compile(r'[\$\#]\s*$')
EXIT_RE   = re.compile(r'exit\s+(\d+)', re.IGNORECASE)


def strip_ansi(s: str) -> str:
    return ANSI.sub('', s)


class PTYShell:
    """
    Обёртка над paramiko channel в режиме invoke_shell (PTY).

    События в out_queue:
      ('data',  text)        — кусок вывода с сервера
      ('ready',)             — shell выдал промпт, готов к команде
      ('exit',  code)        — команда завершена, код выхода
      ('connected',)         — соединение установлено
      ('disconnected', msg)  — соединение закрыто
      ('error',  msg)        — ошибка
    """

    def __init__(self, profile, out_queue: queue.Queue):
        self.profile    = profile
        self.q          = out_queue
        self._client    = None
        self._channel   = None
        self._reader    = None
        self._lock      = threading.Lock()
        self._connected = False
        self._buf       = ""          # накопитель для определения промпта

    # ── Подключение ──────────────────────────────────────────────────────────

    def connect(self) -> bool:
        try:
            c = paramiko.SSHClient()
            c.set_missing_host_key_policy(paramiko.AutoAddPolicy())
            kwargs = dict(
                hostname=self.profile.host,
                port=self.profile.port,
                username=self.profile.username,
                timeout=self.profile.timeout,
                banner_timeout=self.profile.timeout,
            )
            if self.profile.key_path:   kwargs['key_filename'] = self.profile.key_path
            elif self.profile.password: kwargs['password']     = self.profile.password
            c.connect(**kwargs)

            chan = c.invoke_shell(term='xterm-256color', width=220, height=50)
            chan.settimeout(0.0)   # неблокирующий recv

            self._client  = c
            self._channel = chan
            self._connected = True

            # запустить поток чтения
            self._reader = threading.Thread(target=self._read_loop, daemon=True)
            self._reader.start()

            self.q.put(('connected',))
            return True

        except paramiko.AuthenticationException:
            self.q.put(('error', 'Ошибка аутентификации'))
        except socket.timeout:
            self.q.put(('error', f'Таймаут подключения ({self.profile.timeout}с)'))
        except Exception as e:
            self.q.put(('error', str(e)))
        return False

    # ── Чтение потока ────────────────────────────────────────────────────────

    def _read_loop(self):
        """Читает байты с сервера в реальном времени и кладёт в очередь."""
        while self._connected:
            try:
                if self._channel.recv_ready():
                    raw  = self._channel.recv(4096)
                    text = strip_ansi(raw.decode('utf-8', errors='replace'))
                    if text:
                        self.q.put(('data', text))
                        self._buf += text
                        # обрезаем буфер — нас интересует только хвост
                        if len(self._buf) > 2000:
                            self._buf = self._buf[-1000:]
                        # проверяем появился ли промпт
                        tail = self._buf.rstrip()
                        if PROMPT_RE.search(tail):
                            self._buf = ""
                            self.q.put(('ready',))
                elif self._channel.exit_status_ready():
                    code = self._channel.recv_exit_status()
                    self.q.put(('exit', code))
                    break
                else:
                    time.sleep(0.02)
            except Exception:
                break
        self._connected = False
        self.q.put(('disconnected', 'Соединение закрыто'))

    # ── Отправка команд ──────────────────────────────────────────────────────

    def send(self, cmd: str):
        """Отправить команду в shell."""
        if not self._connected or not self._channel:
            return
        self._buf = ""   # сбросить буфер перед новой командой
        line = cmd if cmd.endswith('\n') else cmd + '\n'
        with self._lock:
            self._channel.send(line)

    def send_input(self, text: str):
        """Отправить данные в stdin (пароль, подтверждение)."""
        if not self._connected or not self._channel:
            return
        with self._lock:
            self._channel.send(text if text.endswith('\n') else text + '\n')

    # ── Отключение ───────────────────────────────────────────────────────────

    def disconnect(self):
        self._connected = False
        try:
            if self._channel: self._channel.close()
            if self._client:  self._client.close()
        except Exception:
            pass

    @property
    def connected(self):
        return self._connected


# ── Mock PTY для тестирования без сервера ────────────────────────────────────

MOCK_RESPONSES = {
    'apt-get update':           'Hit:1 http://archive.ubuntu.com focal InRelease\nReading package lists... Done\n',
    'apt-get install -y nginx': 'Reading package lists... Done\nBuilding dependency tree\nThe following NEW packages will be installed:\n  nginx\nSetting up nginx (1.24.0) ...\n',
    'apt-get install -y':       'Reading package lists... Done\n0 upgraded, 1 newly installed.\n',
    'systemctl start':          '',
    'systemctl enable':         'Created symlink /etc/systemd/system/multi-user.target.wants/nginx.service\n',
    'systemctl status nginx':   '● nginx.service - A high performance web server\n   Active: active (running)\n',
    'useradd':                  '',
    'chpasswd':                 '',
    'usermod':                  '',
    'groupadd':                 '',
    'pip3 install':             'Collecting package\nSuccessfully installed package-1.0\n',
    'git':                      'Already up to date.\n',
    'ufw allow':                'Rule added\n',
    'ufw enable':               'Firewall is active and enabled on system startup\n',
    'docker':                   'Docker version 24.0.5\n',
    'ls':                       'bin  etc  home  lib  opt  root  srv  tmp  usr  var\n',
    'whoami':                   'root\n',
    'hostname':                 'mock-server\n',
    'echo':                     '',
    'mkdir':                    '',
    'chmod':                    '',
    'chown':                    '',
    'cp':                       '',
    'mv':                       '',
    'cat':                      '',
}


class MockPTYShell:
    """Имитирует PTYShell без реального SSH — для режима Mock."""

    def __init__(self, out_queue: queue.Queue, hostname: str = 'mock'):
        self.q        = out_queue
        self.hostname = hostname
        self.connected = True
        self._thread  = None

    def connect(self) -> bool:
        self.q.put(('data', f'Mock SSH: подключено к {self.hostname}\r\n'))
        time.sleep(0.15)
        self.q.put(('connected',))
        self.q.put(('ready',))
        return True

    def send(self, cmd: str):
        cmd = cmd.strip()
        if not cmd:
            return
        t = threading.Thread(target=self._fake_exec, args=(cmd,), daemon=True)
        t.start()

    def _fake_exec(self, cmd: str):
        time.sleep(0.08)
        # найти подходящий ответ
        output = None
        for key, resp in MOCK_RESPONSES.items():
            if cmd.lstrip('sudo ').startswith(key):
                output = resp
                break
        if output is None:
            output = f'mock: {cmd.split()[0]} → exit 0\n'

        # потоковый вывод построчно
        for line in output.splitlines(keepends=True):
            self.q.put(('data', line))
            time.sleep(0.03)

        time.sleep(0.1)
        self.q.put(('exit', 0))
        time.sleep(0.05)
        self.q.put(('ready',))

    def send_input(self, text: str):
        self.q.put(('data', '\n'))
        time.sleep(0.05)
        self.q.put(('ready',))

    def disconnect(self):
        self.connected = False
        self.q.put(('disconnected', 'Mock: соединено закрыто'))
