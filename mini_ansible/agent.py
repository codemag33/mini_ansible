"""
agent.py — профессиональный ИИ-агент с потоковым выводом через PTY.

Цикл: Think (ИИ) → Propose (показать команду) → Execute (PTY) → Observe → повтор.
Режимы:
  AUTO   — агент выполняет команды сразу
  REVIEW — каждая команда ждёт подтверждения от пользователя
"""

import json
import re
import threading
import queue
import time
from ai_skill import AISkill

# ── Промпт агента ─────────────────────────────────────────────────────────────

AGENT_SYSTEM = """You are a Linux server automation agent with a real interactive shell.

Your job: complete the given task by running shell commands ONE AT A TIME.

STRICT OUTPUT FORMAT — respond with ONLY a JSON object, no other text:

Run a command:
{"thought": "brief reason in Russian", "action": "run", "command": "shell command"}

Task is complete:
{"thought": "brief reason", "action": "done", "summary": "what was accomplished"}

Cannot complete:
{"thought": "reason", "action": "fail", "reason": "explanation"}

RULES:
- One command per response
- Never use interactive prompts. Use flags:
    apt-get → always -y
    adduser USERNAME → useradd -m -s /bin/bash USERNAME && echo "USERNAME:Pass1234!" | chpasswd
    passwd  → echo "user:newpass" | chpasswd
    visudo  → echo "user ALL=(ALL) NOPASSWD:ALL" >> /etc/sudoers
- To add sudo rights: usermod -aG sudo USERNAME
- Analyze stderr/stdout carefully before next step
- If command failed, try a different approach
- When fully done, use action "done"
- thought must be in Russian"""


def _extract_json(raw: str) -> dict:
    if not raw:
        raise ValueError("Пустой ответ от ИИ")
    s = raw.strip()
    # убрать markdown
    s = re.sub(r'^```(?:json)?\s*', '', s, flags=re.MULTILINE)
    s = re.sub(r'\s*```\s*$', '', s, flags=re.MULTILINE)
    s = s.strip()
    # прямой парсинг
    try:
        return json.loads(s)
    except Exception:
        pass
    # найти первый {...}
    for m in re.finditer(r'\{', s):
        depth, i = 0, m.start()
        for j, ch in enumerate(s[i:], i):
            if ch == '{':   depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(s[i:j+1])
                    except Exception:
                        break
    raise ValueError(f"Не удалось извлечь JSON:\n{s[:300]}")


# ── Сообщения агента → GUI ────────────────────────────────────────────────────
# ('agent_thought', text)       — мысль
# ('agent_propose', cmd)        — предлагает команду (REVIEW mode)
# ('agent_run',     cmd)        — начинает выполнение
# ('agent_done',    summary)    — завершено
# ('agent_fail',    reason)     — не удалось
# ('agent_error',   text)       — внутренняя ошибка
# ('agent_step',    n, total)   — номер шага
# ('agent_waiting',)            — ждёт подтверждения


class AgentRunner(threading.Thread):
    """
    Агент работает с PTYShell: отправляет команду, ждёт 'ready'/'exit' из очереди PTY,
    накапливает вывод, передаёт ИИ как контекст.
    """

    MODE_AUTO   = 'auto'
    MODE_REVIEW = 'review'

    def __init__(self, task: str, ai: AISkill,
                 pty_shell,                # PTYShell или MockPTYShell
                 pty_queue: queue.Queue,   # очередь событий от PTY
                 out_queue: queue.Queue,   # очередь сообщений → GUI
                 max_steps: int = 5,
                 mode: str = 'auto'):
        super().__init__(daemon=True)
        self.task      = task
        self.ai        = ai
        self.pty       = pty_shell
        self.pty_q     = pty_queue
        self.q         = out_queue
        self.max_steps = max_steps
        self.mode      = mode

        self._stop        = threading.Event()
        self._confirm_q   = queue.Queue()   # ответ пользователя в REVIEW
        self._history: list[dict] = []      # {cmd, output, ok}

    def stop(self):
        self._stop.set()
        self._confirm_q.put(None)

    def confirm(self, cmd: str):
        """Вызывается из GUI: пользователь подтвердил/изменил команду."""
        self._confirm_q.put(cmd)

    def _emit(self, *args):
        self.q.put(args)

    # ── ИИ думает ────────────────────────────────────────────────────────────

    def _think(self) -> dict:
        history_txt = ""
        for i, h in enumerate(self._history):
            st = "OK" if h['ok'] else "FAILED"
            history_txt += f"\nStep {i+1} [{st}]:\n$ {h['cmd']}\n{h['output'][:600]}\n"

        prompt = (
            f"TASK: {self.task}\n\n"
            f"HISTORY ({len(self._history)} steps):"
            f"{history_txt or ' none yet'}\n\n"
            f"What is the NEXT single action? Reply with JSON only."
        )
        import ai_skill as _m
        orig = _m.SYSTEM_PROMPT
        try:
            _m.SYSTEM_PROMPT = AGENT_SYSTEM
            raw = self.ai._call(
                [{"role": "user", "content": prompt}],
                max_tokens=256,
                system=AGENT_SYSTEM)
        finally:
            _m.SYSTEM_PROMPT = orig

        if not raw:
            raise ValueError("ИИ вернул пустой ответ")
        return _extract_json(raw)

    # ── Выполнить команду через PTY и дождаться завершения ───────────────────

    def _execute(self, cmd: str) -> tuple[bool, str]:
        """
        Отправить команду в PTY.
        Ждать пока PTY не вернёт 'ready' или 'exit'.
        Весь вывод который пришёл за это время — возвращаем как output.
        Вывод также идёт напрямую в GUI через pty_queue (терминал рендерит сам).
        """
        self.pty.send(cmd)

        output = []
        ok     = True
        deadline = time.time() + 90   # макс 90 секунд на команду

        while not self._stop.is_set() and time.time() < deadline:
            try:
                event = self.pty_q.get(timeout=0.1)
            except queue.Empty:
                continue

            kind = event[0]
            if kind == 'data':
                output.append(event[1])
            elif kind == 'exit':
                ok = (event[1] == 0)
                break
            elif kind == 'ready':
                # shell снова показал промпт — команда завершена
                break
            elif kind in ('disconnected', 'error'):
                ok = False
                break
            # 'connected' игнорируем здесь

        return ok, ''.join(output)

    # ── Основной цикл ────────────────────────────────────────────────────────

    def run(self):
        self._emit('agent_thought', f'Задача: {self.task}')

        for step in range(1, self.max_steps + 1):
            if self._stop.is_set():
                self._emit('agent_fail', 'Остановлено пользователем')
                return

            self._emit('agent_step', step, self.max_steps)

            # ── ИИ решает что делать ─────────────────────────────────────
            try:
                decision = self._think()
            except ValueError as e:
                self._emit('agent_error', str(e))
                time.sleep(0.5)
                continue
            except Exception as e:
                self._emit('agent_error', f'Ошибка ИИ: {e}')
                return

            thought = decision.get('thought', '')
            action  = decision.get('action', '').strip().lower()

            if thought:
                self._emit('agent_thought', thought)

            # ── Действие ─────────────────────────────────────────────────
            if action == 'done':
                self._emit('agent_done', decision.get('summary', 'Задача выполнена'))
                return

            elif action == 'fail':
                self._emit('agent_fail', decision.get('reason', 'Не удалось'))
                return

            elif action == 'run':
                cmd = decision.get('command', '').strip()
                if not cmd:
                    self._emit('agent_error', 'ИИ вернул run без команды')
                    continue

                if self.mode == self.MODE_REVIEW:
                    # предложить команду — ждать подтверждения
                    self._emit('agent_propose', cmd)
                    self._emit('agent_waiting')
                    confirmed = self._confirm_q.get()
                    if confirmed is None:
                        self._emit('agent_fail', 'Отменено пользователем')
                        return
                    cmd = confirmed.strip() or cmd

                self._emit('agent_run', cmd)
                ok, output = self._execute(cmd)

                self._history.append({
                    'cmd': cmd,
                    'output': output,
                    'ok': ok
                })

                if not ok:
                    self._emit('agent_error',
                               f'Команда завершилась с ошибкой — анализирую...')

            else:
                self._emit('agent_error', f"Неизвестный action: '{action}'")
                time.sleep(0.3)

        self._emit('agent_fail',
                   f'Достигнут лимит шагов ({self.max_steps}). Задача не завершена.')
