# M8: мониторинг продления Developer Mode

M8 и M8.1 развёрнуты и приняты владельцем на домашнем сервере. Существующий механизм автоматического продления сохранён: исходный `renew-devmode.sh` не менялся, продление выполняется независимо от веб-контейнера ежедневно в 12:00 по времени сервера. Wrapper установлен с правами 700. Прежняя строка cron заменена без дублирующего задания. Перед развёртыванием созданы резервные копии конфигурации и crontab; резервный Docker-образ — `lg-tv-manager:pre-m8` (ID `3eb3d816091e`).

Директория состояния имеет права 755, `state.json` — 644; директория монтируется в контейнер read-only. API успешно читает состояние, токенов и ключей в JSON и API нет. Владелец подтвердил корректное отображение итоговой карточки после M8.1.

### Реальная контрольная проверка 10 декабря 2026 года

- 17:14:10: продление завершилось ошибкой `curl exit 28` (таймаут соединения). Wrapper записал `script_failed`, API вернул `error`.
- 17:20:53: повторное продление через тот же wrapper прошло успешно без изменения кода. JSON обновился, предыдущая ошибка сброшена, время последнего успешного продления записано; владелец подтвердил результат и локальное время в интерфейсе.

Точная причина временного сетевого таймаута не установлена. Оба контрольных запуска выполнены вручную через wrapper. Следующий плановый запуск обновлённого задания cron отдельно не проверялся.

Продление остаётся в `/home/rustlung/scripts/webos/renew-devmode.sh` и выполняется cron независимо от LG TV Manager. Wrapper `tools/renew-devmode-monitor.py` вызывает этот скрипт через `/bin/sh`, передаёт его вывод прежнему `logger` и атомарно заменяет `state.json`. Успех требует одновременно кода завершения 0 и ответа `{"result":"success"}`; ошибка SSH сама по себе не отменяет успех при работе кеша. В JSON нет токена, ключа или полного вывода. `token_source` сохраняется в файле и API для диагностики, но не выводится в карточке. Строка остатка сессии удалена из интерфейса: проверенного источника точного значения для этого ТВ нет; API по-прежнему возвращает `remaining_seconds: null`.

[LG документирует точное значение](https://webostv.developer.lge.com/develop/getting-started/developer-mode-app) в поле `Remain Session` приложения на ТВ. Найденный файл `devSessionTime` не подходит как источник: владелец выполнил read-only `cat` через `prisoner` на LG UJ631V и получил `No such file or directory`. Кроме того, [опубликован пример](https://webos-forums.ru/post132814.html), где содержимое файла на другом ТВ расходилось со значением на экране. Других проверенных источников для этого устройства нет.

## Установка и восстановление на домашнем сервере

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
0 12 * * * WEBOS_DEVMODE_CACHE_MARKER='Unable to read session token over SSH; trying the persistent cache' /usr/bin/python3 /home/rustlung/scripts/webos/renew-devmode-monitor.py /home/rustlung/scripts/webos/renew-devmode.sh /home/rustlung/state/lg-tv-devmode 2>&1 | logger -t webos-devmode
```

Маркер кеша `Unable to read session token over SSH; trying the persistent cache` соответствует сообщению действующего скрипта. Он не содержит токен. `token_source` остаётся диагностическим полем JSON и API; в карточке не показывается. Отображаемое расписание задаётся настройкой, не считывается из crontab.

Добавьте в `.env` при необходимости `DEVMODE_SCHEDULE` (время сервера), `DEVMODE_STALE_HOURS=36`, `DEVMODE_STATE_SOURCE=/home/rustlung/state/lg-tv-devmode`. Для контейнера используйте Compose overlay, который монтирует **директорию** только для чтения:

```sh
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml config
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml up -d --build --no-deps lg-tv-manager
```

Overlay включает мониторинг, но не запускает продление. Контейнеру доступны только `state.json` и эта отдельная директория; системный журнал, crontab, ключи скрипта и кеш токена не монтируются. Директория должна читаться UID 10001 внутри контейнера; wrapper создаёт `state.json` с правами 644. Не помещайте другие файлы в директорию состояния.

После запуска wrapper проверьте:

```sh
cat /home/rustlung/state/lg-tv-devmode/state.json
curl -fsS http://192.168.0.129:18096/api/v1/devmode/renewal
```

В `state.json` должны быть только `version`, `last_attempt_at`, `last_result`, `error_code`, `last_success_at`, `token_source`. Проверьте карточку Developer Mode на главной странице. До первого запуска cron API сообщает об отсутствии данных. Файл старше 36 часов помечается как устаревший; при последующей ошибке время последнего успеха сохраняется. Успешный ответ сервиса не доказывает точный остаток сессии.

Для возврата восстановите **только прежнюю строку** cron из `/home/rustlung/webos-crontab-before-m8.txt` через `crontab -e` и запустите веб-контейнер с `docker-compose.yml` и `docker-compose.vpn.yml`, без `docker-compose.devmode.yml`. Интеграцию VPN Controller сохраняйте при обновлении и откате мониторинга. Не запускайте две строки продления одновременно и не меняйте исходный `renew-devmode.sh`.

```sh
docker compose -f docker-compose.yml -f docker-compose.vpn.yml config
docker compose -f docker-compose.yml -f docker-compose.vpn.yml up -d --no-deps lg-tv-manager
```
