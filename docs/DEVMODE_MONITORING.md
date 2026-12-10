# M8: мониторинг продления Developer Mode

Мониторинг развёрнут по сообщению владельца. Файл состояния имеет права 644, API его читает, карточка показывает успешное продление и локальное время. 10 декабря 2026 года после ошибки curl exit 28 в 17:14:10 следующий запуск успешно продлил сессию в 17:20:53 без изменения кода.

Продление остаётся в `/home/rustlung/scripts/webos/renew-devmode.sh` и выполняется cron независимо от LG TV Manager. Wrapper `tools/renew-devmode-monitor.py` вызывает этот скрипт через `/bin/sh`, передаёт его вывод прежнему `logger` и атомарно заменяет `state.json`. Успех требует одновременно кода завершения 0 и ответа `{"result":"success"}`; ошибка SSH сама по себе не отменяет успех при работе кеша. В JSON нет токена, ключа или полного вывода. `token_source` сохраняется в файле и API для диагностики, но не выводится в карточке. Строка остатка сессии удалена из интерфейса: проверенного источника точного значения для этого ТВ нет; API по-прежнему возвращает `remaining_seconds: null`.

[LG документирует точное значение](https://webostv.developer.lge.com/develop/getting-started/developer-mode-app) в поле `Remain Session` приложения на ТВ. Найденный файл `devSessionTime` не подходит как источник: владелец выполнил read-only `cat` через `prisoner` на LG UJ631V и получил `No such file or directory`. Кроме того, [опубликован пример](https://webos-forums.ru/post132814.html), где содержимое файла на другом ТВ расходилось со значением на экране. Других проверенных источников для этого устройства нет.

## Установка владельцем на домашнем сервере

После получения обновлённого репозитория выполните от `rustlung` из каталога LG TV Manager:

```sh
mkdir -p /home/rustlung/state/lg-tv-devmode /home/rustlung/scripts/webos
chmod 755 /home/rustlung/state/lg-tv-devmode
install -m 700 tools/renew-devmode-monitor.py /home/rustlung/scripts/webos/renew-devmode-monitor.py
crontab -l > /home/rustlung/webos-crontab-before-m8.txt
crontab -e
```

В `crontab -e` **замените** прежнюю строку, не создавая вторую задачу:

```cron
0 12 * * * /usr/bin/python3 /home/rustlung/scripts/webos/renew-devmode-monitor.py /home/rustlung/scripts/webos/renew-devmode.sh /home/rustlung/state/lg-tv-devmode 2>&1 | logger -t webos-devmode
```

Если журнал исходного скрипта содержит однозначные строки для источника токена, задайте их в cron перед `/usr/bin/python3` через переменные `WEBOS_DEVMODE_CACHE_MARKER` и `WEBOS_DEVMODE_SSH_MARKER`. Не включайте в маркеры токен или адрес. Пока формулировки не проверены, оставьте маркеры пустыми: интерфейс честно покажет «Неизвестно». Упоминание ошибки SSH само по себе не доказывает использование кеша. Отображаемое расписание задаётся настройкой, не считывается из crontab.

Добавьте в `.env` при необходимости `DEVMODE_SCHEDULE` (время сервера), `DEVMODE_STALE_HOURS=36`, `DEVMODE_STATE_SOURCE=/home/rustlung/state/lg-tv-devmode`. Для контейнера используйте Compose overlay, который монтирует **директорию** только для чтения:

```sh
docker compose -f docker-compose.yml -f docker-compose.devmode.yml config
docker compose -f docker-compose.yml -f docker-compose.devmode.yml up -d --build --no-deps lg-tv-manager
```

Overlay включает мониторинг, но не запускает продление. Контейнеру доступны только `state.json` и эта отдельная директория; системный журнал, crontab, ключи скрипта и кеш токена не монтируются. Директория должна читаться UID 10001 внутри контейнера; wrapper создаёт `state.json` с правами 644. Не помещайте другие файлы в директорию состояния.

После **следующего планового** запуска cron проверьте:

```sh
cat /home/rustlung/state/lg-tv-devmode/state.json
curl -fsS http://127.0.0.1:18096/api/v1/devmode/renewal
```

В `state.json` должны быть только `version`, `last_attempt_at`, `last_result`, `error_code`, `last_success_at`, `token_source`. Проверьте карточку Developer Mode на главной странице. До первого запуска cron API сообщает об отсутствии данных. Файл старше 36 часов помечается как устаревший; при последующей ошибке время последнего успеха сохраняется. Успешный ответ сервиса не доказывает точный остаток сессии.

Для возврата восстановите **только прежнюю строку** cron из `/home/rustlung/webos-crontab-before-m8.txt` через `crontab -e` и запустите веб-контейнер без `docker-compose.devmode.yml`. Не запускайте две строки продления одновременно и не меняйте исходный `renew-devmode.sh`.
