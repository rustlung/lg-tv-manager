# LG TV Manager

Локальное приложение для LG UJ631V (webOS 3.5). M2 показывает состояние подключения, RAM, swap и процессы, сохраняет 30 минут истории в памяти сервера. Управление приложениями, авторизация, графики и Docker Compose остаются будущими этапами.

## Архитектура и требования

Python 3.12, официальный `@webos-tools/cli` в `PATH`, настроенный CLI-профиль `lgtv`, SSH-ключ Developer Mode и заранее проверенный ключ хоста. `infrastructure/webos.py` получает сведения об устройстве; `infrastructure/ssh.py` выполняет только фиксированные команды; `services/parsers.py` нормализует вывод; `services/monitor.py` управляет одним циклом опроса, кешем и ограниченной историей; `main.py` предоставляет API и страницу. SSH-подключение должно работать без интерактивного запроса passphrase.

## Локальная установка и запуск

В PowerShell:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
Copy-Item .env.example .env
# Заполните в .env TV_SSH_KEY_PATH и TV_SSH_KNOWN_HOSTS_PATH
.\.venv\Scripts\python.exe -m uvicorn lg_tv_manager.main:app --host 127.0.0.1 --port 18096
```

`.env` и приватные ключи исключены из Git. Ключ хоста в `known_hosts` следует сверить с доверенным отпечатком устройства; `StrictHostKeyChecking=yes` обязателен. Путь к ключу и `known_hosts` нужен для мониторинга. Существующий профиль CLI продолжает использоваться для `/api/v1/tv/status` и `/api/v1/tv/info`.

Настройки из `.env.example`: `TV_HOST`, `TV_SSH_PORT`, `TV_SSH_USER`, `TV_SSH_KEY_PATH`, `TV_SSH_KNOWN_HOSTS_PATH`, `TV_SSH_LEGACY_RSA`, `WEBOS_DEVICE_NAME`, `APP_HOST`, `APP_PORT`, `APP_ENV`, `CONNECT_TIMEOUT_SECONDS`, `COMMAND_TIMEOUT_SECONDS`, `LOG_LEVEL`, `METRICS_INTERVAL_SECONDS`, `METRICS_IDLE_SECONDS`, `METRICS_RETRY_SECONDS`, `HISTORY_RETENTION_SECONDS`, `HISTORY_MAX_RECORDS`, `MAX_PROCESSES`. Значения по умолчанию: обновление 5 с, пауза после 60 с без запросов, повтор после ошибки не чаще 15 с, история 1800 с и до 720 записей, до 25 процессов. Процессы и история ограничены и при настройке.

Старый SSH-сервер LG UJ631V предлагает только `ssh-rsa`. Для этого телевизора установите `TV_SSH_LEGACY_RSA=true` в локальном `.env`: приложение добавит `HostKeyAlgorithms=+ssh-rsa` и `PubkeyAcceptedAlgorithms=+ssh-rsa` только к своим SSH-вызовам. Значение по умолчанию — `false`. `BatchMode=yes`, `StrictHostKeyChecking=yes` и заданный `UserKnownHostsFile` сохраняются при любом значении. Глобальная конфигурация OpenSSH не меняется.

## API и единицы

- `GET /healthz`: здоровье сервиса независимо от ТВ.
- `GET /api/v1/tv/status`, `/api/v1/tv/info`: сведения CLI этапа M1.
- `GET /api/v1/tv/metrics`: состояние, время успешного замера UTC, `is_fresh`, RAM и swap в MiB, доли в процентах, опциональные скорости swap в KiB/с и загрузку CPU/I/O wait в процентах.
- `GET /api/v1/tv/processes`: PID, имя, RSS и VSZ в KiB, RSS как процент от общего RAM.
- `GET /api/v1/tv/metrics/history`: точки по времени за 30 минут. `state: null` отмечает паузу опроса, `offline` — потерю подключения. Списки процессов в историю не входят.

При Offline текущие RAM, swap и процессы не выдаются: `is_fresh=false`, а `collected_at` сохраняет время последнего успешного замера. Недоступные дополнительные показатели равны `null`.

Строка `-/+ buffers/cache` из `free -m` служит источником использованной RAM без cache и оценки доступной RAM. Если её нет, оценка вычисляется из `free + buffers + cached`. Из-за округления чисел MiB сумма может расходиться на 1–2 MiB. Это оценка, а не точный Linux `MemAvailable`. RSS процессов включает общие страницы, поэтому сумму RSS нельзя считать уникально занятой памятью. Имя `WebAppMgr` не определяет приложение.

Мониторинг начинается по запросу клиента. Все клиенты используют один кеш и один цикл опроса; при отсутствии запросов цикл останавливается и возобновляется при следующем обращении. Пропущенные интервалы не заполняются фиктивными данными. История теряется при перезапуске сервера.

## Проверки

```powershell
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -m ruff check .
```

На машине с доступом к ТВ сначала проверьте `ares-device --device lgtv --system-info` и SSH-команду `ssh -p 9922 -i <путь-к-ключу> -o StrictHostKeyChecking=yes -o UserKnownHostsFile=<путь-к-known_hosts> prisoner@192.168.0.146 free -m`. Затем запустите приложение, откройте `http://127.0.0.1:18096/` и запросите `/api/v1/tv/metrics`, `/api/v1/tv/processes`, `/api/v1/tv/metrics/history`. Через два обновления проверьте историю и при наличии поддержки ненулевые или нулевые скорости swap; при отсутствии поддержки поля должны быть `null`. Выключите ТВ и убедитесь, что метрики становятся Offline, а `/healthz` остаётся доступен.

## Ограничения webOS 3.5 и безопасность

`prisoner` не может запускать `luna-send`; интерактивный `top` недоступен. Закрытие официального YouTube ограничено developer-приложениями и не входит в MVP. Нет root-доступа, завершения процессов и изменений системной конфигурации. CPU и активность swap зависят от доступности `/proc/stat`, `/proc/vmstat` и `getconf PAGESIZE`; без этих данных поля остаются `null`. До авторизации сервер должен слушать только `127.0.0.1`; не публикуйте API в интернет.
