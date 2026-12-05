# LG TV Manager

Локальный веб-сервис для проверки соединения с LG TV через официальный webOS CLI. M1 показывает Online/Offline и системную информацию. Мониторинг ресурсов, управление приложениями, авторизация и Docker Compose относятся к следующим этапам.

## Устройство и архитектура

Цель: LG UJ631V с webOS 3.5. `config.py` читает окружение, `models.py` задаёт типизированное состояние, `infrastructure/webos.py` вызывает `ares-device`, `infrastructure/ssh.py` содержит только фиксированные диагностические команды, `services/tv.py` преобразует ошибки подключения в Offline, `main.py` предоставляет API и начальную страницу. SSH пока не вызывается HTTP-маршрутами.

## Установка

Требуются Python 3.12 и официальный `@webos-tools/cli` в `PATH`. CLI-профиль `lgtv` должен быть создан заранее, а ключ получен штатным способом. Приложение использует существующий профиль CLI и не копирует ключ в проект.

В PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn lg_tv_manager.main:app --host 127.0.0.1 --port 18096
```

Настройки задаются через `.env` или переменные окружения: `TV_HOST`, `TV_SSH_PORT`, `TV_SSH_USER`, `TV_SSH_KEY_PATH`, `TV_SSH_KNOWN_HOSTS_PATH`, `WEBOS_DEVICE_NAME`, `APP_HOST`, `APP_PORT`, `APP_ENV`, `CONNECT_TIMEOUT_SECONDS`, `COMMAND_TIMEOUT_SECONDS`, `LOG_LEVEL`. Для M1 нужен только профиль CLI; пути SSH потребуются будущему мониторингу. Для SSH необходимо заранее сохранить проверенный ключ хоста в отдельном `known_hosts`; проверка хоста строго обязательна. `.env` и ключи исключены из Git. По умолчанию слушается только `127.0.0.1`; не публикуйте API наружу до авторизации.

Страница: <http://127.0.0.1:18096/>. API: `/healthz`, `/api/v1/tv/status`, `/api/v1/tv/info`. `healthz` относится к сервису, даже если телевизор выключен. `status` и `info` возвращают одну модель состояния: `state`, `info`, `error`. При Offline `info` равен `null`.

## Проверки

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

Для ручной проверки на машине с доступом к ТВ выполните `ares-device --device lgtv --system-info`, затем запустите сервис и откройте `/api/v1/tv/status`. Выключите телевизор и убедитесь, что ответ содержит `offline`, а `/healthz` продолжает возвращать `ok`. Это отдельная проверка физического подключения; автоматические тесты не требуют домашней сети.

## Известные ограничения

У webOS 3.5 пользователь `prisoner` не может запускать `luna-send`; интерактивный `top` недоступен. Команда закрытия официального YouTube ограничена developer-приложениями, поэтому YouTube не входит в MVP. Root-доступ и изменения системных файлов не предусматриваются. Страница M1 не содержит защиты паролем и предназначена только для loopback. Docker Compose и мониторинг RAM/Swap будут добавлены позже.
