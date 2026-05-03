# Mini Ansible — образовательный SSH-автоматизатор

## Установка

```bash
pip install -r requirements.txt
```

На Windows для TTS также нужен pywin32:
```bash
pip install pywin32
```

## Запуск

```bash
python gui.py
```

## Файлы

| Файл | Описание |
|------|----------|
| `gui.py` | Главное окно Tkinter |
| `runner.py` | SSH-исполнитель + MockSSH + загрузка YAML |
| `tts.py` | Синтез речи (pyttsx3, потокобезопасный) |
| `example_playbook.yml` | Пример playbook с реальным SSH |
| `requirements.txt` | Зависимости |

## Типы шагов

| Тип | Описание |
|-----|----------|
| `say` | Озвучить текст (TTS) и записать в лог |
| `run` | Выполнить команду от текущего пользователя |
| `sudo` | Выполнить команду через sudo (требует sudo без пароля) |

## Подключение к реальному серверу

1. Нажмите **🔌 SSH-сервер** в тулбаре
2. Введите хост, порт, имя пользователя
3. Укажите пароль **или** путь к SSH-ключу (`~/.ssh/id_rsa`)
4. Снимите галочку **Mock**
5. Нажмите **▶ Запустить**

## Формат YAML

```yaml
name: my_playbook

connection:
  host: 192.168.1.100
  port: 22
  username: ubuntu
  key_path: ~/.ssh/id_rsa   # или password: yourpassword
  timeout: 15

tasks:
  - type: say
    message: "Привет, сервер!"

  - type: run
    command: "uname -a"

  - type: sudo
    command: "apt-get update"
```

## Примечания по sudo

Для команд типа `sudo` сервер должен разрешать выполнение sudo без пароля.
Добавьте в `/etc/sudoers` на сервере:
```
ubuntu ALL=(ALL) NOPASSWD: ALL
```

## TTS на Windows

Включите галочку **TTS** в тулбаре. Используется голос системы Windows.
Можно выбрать голос, изменив `voice_index` в `tts.py`.
