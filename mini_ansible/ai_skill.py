"""
ai_skill.py — ИИ-ассистент для Mini Ansible
Бэкенды: Claude API, Ollama, OpenRouter
"""

import json
import urllib.request
import urllib.error
import threading
from typing import Callable

SYSTEM_PROMPT = """Ты — встроенный ИИ-ассистент инструмента Mini Ansible.
Mini Ansible — образовательный инструмент автоматизации Linux-серверов.

Playbook состоит из шагов трёх типов:
  say  — озвучить/залогировать сообщение (поле message)
  run  — выполнить команду от текущего пользователя (поле command)
  sudo — выполнить команду через sudo (поле command)

Когда генерируешь playbook, отвечай СТРОГО в формате JSON:
{
  "name": "имя_плейбука_без_пробелов",
  "steps": [
    {"type": "say",  "text": "Сообщение пользователю"},
    {"type": "run",  "text": "команда"},
    {"type": "sudo", "text": "команда требующая root"}
  ]
}

Когда объясняешь команды или отвечаешь на вопросы — пиши кратко и по-русски.
Используй только реальные команды Ubuntu/Debian."""


def _async(fn: Callable, callback: Callable, error_cb: Callable):
    def worker():
        try: callback(fn())
        except Exception as e: error_cb(str(e))
    threading.Thread(target=worker, daemon=True).start()


def _strip_json(raw: str) -> str:
    raw = raw.strip()
    if raw.startswith("```"):
        raw = raw.split("\n", 1)[-1]
    if raw.endswith("```"):
        raw = raw.rsplit("```", 1)[0]
    return raw.strip()


def _http_post(url: str, payload: bytes, headers: dict, timeout: int = 60) -> dict:
    req = urllib.request.Request(url, data=payload, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        body = e.read().decode(errors="replace")
        try:   msg = json.loads(body)["error"]["message"]
        except Exception: msg = body[:300]
        raise RuntimeError(f"HTTP {e.code}: {msg}")
    except urllib.error.URLError as e:
        raise RuntimeError(f"Сеть: {e.reason}")


# ══════════════════════════════════════════════════════════════════════════════
# Бэкенды
# ══════════════════════════════════════════════════════════════════════════════

class ClaudeBackend:
    NAME = "Claude API"
    API_URL = "https://api.anthropic.com/v1/messages"
    DEFAULT_MODEL = "claude-sonnet-4-20250514"

    def __init__(self, api_key: str = "", model: str = ""):
        self.api_key = api_key
        self.model = model or self.DEFAULT_MODEL

    def call(self, messages: list, system: str = None, max_tokens: int = 1024) -> str:
        if not self.api_key:
            raise RuntimeError("Claude API: ключ не задан")
        payload = json.dumps({
            "model": self.model,
            "max_tokens": max_tokens,
            "system": system or SYSTEM_PROMPT,
            "messages": messages,
        }).encode()
        data = _http_post(self.API_URL, payload, {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        })
        text = data.get("content", [{}])[0].get("text") or ""
        return text.strip()

    def list_models(self) -> list[str]:
        return [self.DEFAULT_MODEL, "claude-opus-4-20250514", "claude-haiku-4-5-20251001"]


class OllamaBackend:
    NAME = "Ollama"

    def __init__(self, host: str = "http://localhost:11434", model: str = "qwen2.5:7b"):
        self.host = host.rstrip("/")
        self.model = model

    def call(self, messages: list, system: str = None, max_tokens: int = 1024) -> str:
        full = [{"role": "system", "content": system or SYSTEM_PROMPT}] + messages
        payload = json.dumps({
            "model": self.model,
            "messages": full,
            "stream": False,
            "options": {"num_predict": max_tokens},
        }).encode()
        data = _http_post(f"{self.host}/api/chat", payload,
                          {"Content-Type": "application/json"}, timeout=120)
        text = (data.get("message") or {}).get("content") or ""
        return text.strip()

    def list_models(self) -> list[str]:
        try:
            req = urllib.request.Request(f"{self.host}/api/tags", method="GET")
            with urllib.request.urlopen(req, timeout=5) as r:
                return [m["name"] for m in json.loads(r.read()).get("models", [])] or ["qwen2.5:7b"]
        except Exception:
            return ["qwen2.5:7b", "qwen2.5:3b", "llama3.2", "mistral", "gemma3"]


class OpenRouterBackend:
    """
    OpenRouter.ai — доступ к сотням моделей через один API.
    Совместим с OpenAI-форматом.
    Ключ: openrouter.ai/keys
    """
    NAME = "OpenRouter"
    API_URL = "https://openrouter.ai/api/v1/chat/completions"

    # популярные бесплатные и дешёвые модели
    FREE_MODELS = [
        "google/gemma-3-27b-it:free",
        "meta-llama/llama-3.3-70b-instruct:free",
        "deepseek/deepseek-chat-v3-0324:free",
        "mistralai/mistral-7b-instruct:free",
        "qwen/qwen3-235b-a22b:free",
        "microsoft/phi-4-reasoning:free",
    ]
    PAID_MODELS = [
        "openai/gpt-4o-mini",
        "openai/gpt-4o",
        "anthropic/claude-3.5-sonnet",
        "google/gemini-2.0-flash-001",
        "deepseek/deepseek-r1",
        "mistralai/mistral-large",
    ]

    def __init__(self, api_key: str = "",
                 model: str = "meta-llama/llama-3.3-70b-instruct:free"):
        self.api_key = api_key
        self.model = model

    def call(self, messages: list, system: str = None, max_tokens: int = 1024) -> str:
        if not self.api_key:
            raise RuntimeError("OpenRouter: ключ не задан. openrouter.ai/keys")
        full = [{"role": "system", "content": system or SYSTEM_PROMPT}] + messages
        payload = json.dumps({
            "model": self.model,
            "messages": full,
            "max_tokens": max_tokens,
        }).encode()
        data = _http_post(self.API_URL, payload, {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "https://mini-ansible",
            "X-Title": "Mini Ansible",
        })
        choices = data.get("choices") or []
        text = (choices[0].get("message") or {}).get("content") or "" if choices else ""
        if not text:
            # иногда OpenRouter возвращает error вместо choices
            err = data.get("error", {})
            raise RuntimeError(f"OpenRouter: {err.get('message', data)}")
        return text.strip()

    def list_models(self) -> list[str]:
        """Получить список доступных моделей с OpenRouter."""
        try:
            req = urllib.request.Request(
                "https://openrouter.ai/api/v1/models",
                headers={"Authorization": f"Bearer {self.api_key}"},
                method="GET")
            with urllib.request.urlopen(req, timeout=8) as r:
                data = json.loads(r.read())
                models = [m["id"] for m in data.get("data", [])]
                return models[:60] if models else self.FREE_MODELS + self.PAID_MODELS
        except Exception:
            return self.FREE_MODELS + self.PAID_MODELS


# ══════════════════════════════════════════════════════════════════════════════
# Константы бэкендов
# ══════════════════════════════════════════════════════════════════════════════

BACKEND_CLAUDE     = "claude"
BACKEND_OLLAMA     = "ollama"
BACKEND_OPENROUTER = "openrouter"


class AISkill:
    def __init__(self):
        self._claude      = ClaudeBackend()
        self._ollama      = OllamaBackend()
        self._openrouter  = OpenRouterBackend()
        self.backend      = BACKEND_CLAUDE
        self._history: list = []

    # ── Переключение бэкенда ─────────────────────────────────────────────────

    def use_claude(self, api_key: str, model: str = ""):
        self._claude.api_key = api_key.strip()
        if model: self._claude.model = model
        self.backend = BACKEND_CLAUDE

    def use_ollama(self, host: str = "http://localhost:11434", model: str = "qwen2.5:7b"):
        self._ollama.host = host.rstrip("/")
        self._ollama.model = model
        self.backend = BACKEND_OLLAMA

    def use_openrouter(self, api_key: str,
                       model: str = "meta-llama/llama-3.3-70b-instruct:free"):
        self._openrouter.api_key = api_key.strip()
        self._openrouter.model = model
        self.backend = BACKEND_OPENROUTER

    # обратная совместимость
    def set_api_key(self, key: str):
        self._claude.api_key = key.strip()
        if key: self.backend = BACKEND_CLAUDE

    @property
    def api_key(self) -> str:
        return self._claude.api_key

    @property
    def active_backend_name(self) -> str:
        if self.backend == BACKEND_OLLAMA:
            return f"Ollama ({self._ollama.model})"
        if self.backend == BACKEND_OPENROUTER:
            m = self._openrouter.model.split("/")[-1]
            return f"OpenRouter ({m})"
        return f"Claude ({self._claude.model.split('-')[1]})"

    def get_models(self) -> list[str]:
        if self.backend == BACKEND_OLLAMA:      return self._ollama.list_models()
        if self.backend == BACKEND_OPENROUTER:  return self._openrouter.list_models()
        return self._claude.list_models()

    # ── Вызов активного бэкенда ──────────────────────────────────────────────

    def _call(self, messages: list, max_tokens: int = 1024,
              system: str = None) -> str:
        if self.backend == BACKEND_OLLAMA:
            return self._ollama.call(messages, system=system, max_tokens=max_tokens)
        if self.backend == BACKEND_OPENROUTER:
            return self._openrouter.call(messages, system=system, max_tokens=max_tokens)
        return self._claude.call(messages, system=system, max_tokens=max_tokens)

    def _check(self):
        if self.backend == BACKEND_CLAUDE and not self._claude.api_key:
            raise RuntimeError("Claude API: ключ не задан.")
        if self.backend == BACKEND_OPENROUTER and not self._openrouter.api_key:
            raise RuntimeError("OpenRouter: ключ не задан. openrouter.ai/keys")

    # ── Публичные методы ─────────────────────────────────────────────────────

    def generate_playbook(self, description: str, callback: Callable, error_cb: Callable):
        self._check()
        prompt = (f"Сгенерируй playbook для Mini Ansible.\n"
                  f"Задача: {description}\n\nОтвечай ТОЛЬКО JSON.")
        def fn():
            raw = self._call([{"role": "user", "content": prompt}])
            data = json.loads(_strip_json(raw))
            if "steps" not in data:
                raise RuntimeError("ИИ вернул неверный формат")
            return data
        _async(fn, callback, error_cb)

    def explain_command(self, command: str, callback: Callable, error_cb: Callable):
        self._check()
        prompt = (f"Объясни что делает команда Linux:\n  $ {command}\n"
                  f"Максимум 4 предложения. По-русски.")
        _async(lambda: self._call([{"role": "user", "content": prompt}], 300),
               callback, error_cb)

    def suggest_fix(self, command: str, error_output: str,
                    callback: Callable, error_cb: Callable):
        self._check()
        prompt = (f"Команда завершилась с ошибкой.\n"
                  f"Команда: {command}\nОшибка:\n{error_output}\n\n"
                  f"Предложи исправление. По-русски.")
        _async(lambda: self._call([{"role": "user", "content": prompt}], 400),
               callback, error_cb)

    def chat(self, question: str, callback: Callable, error_cb: Callable):
        self._check()
        self._history.append({"role": "user", "content": question})
        history_copy = list(self._history)
        def fn():
            answer = self._call(history_copy, 600)
            self._history.append({"role": "assistant", "content": answer})
            return answer
        _async(fn, callback, error_cb)

    def clear_history(self):
        self._history.clear()
