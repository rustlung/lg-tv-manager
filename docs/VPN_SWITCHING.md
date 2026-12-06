# M6.3: переключение VPN на Ubuntu

Серверный модуль `lg_tv_manager.vpn_switch` выполняется владельцем `~/services/tv-vpn`. Он принимает только `profile <64-символьный SHA-256 ID>`, `upload <32-символьный hex ID>` или `recover`. Режим `profile` предназначен для будущего контроллера; режим `upload` доступен владельцу через SSH/SCP. Никаких путей, команд и содержимого конфигурации в аргументах нет. Структурированный результат — одна строка JSON с полем `code`; сырой вывод Xray, Docker и curl подавляется.

## Переход на безопасный протокол

Сначала сохраните исходный скрипт на сервере и обновите установленный Python-пакет:

```bash
cd ~/services/tv-vpn
cp update-config.sh update-config.sh.before-m6.3
.profile-venv/bin/python -m pip install -e ~/services/lg-tv-manager
install -m 700 ~/services/lg-tv-manager/deploy/vpn-switch/update-config.sh ./update-config.sh
mkdir -p -m 700 profile-incoming profile-store
chmod 700 profile-incoming profile-store
```

После замены старый вызов без аргументов отклоняется. Это намеренно: старая загрузка в общий `config/candidate.json` происходила до блокировки. Обновите копию PowerShell-скрипта из `tools/windows/Update-TV-VPN.ps1` согласно `VPN_PROFILE_SYNC.md`; он загружает отдельный `profile-incoming/switch-<id>.json` и вызывает `update-config.sh upload <id>`. Не используйте прежнюю копию PowerShell-скрипта после замены серверного файла. Рабочие файлы пользователя этими файлами репозитория не перезаписываются автоматически.

## Блокировка и жизненный цикл

Один файл `~/services/tv-vpn/.update.lock` используется модулем переключения и импортом профилей. Переключение получает неблокирующий межпроцессный lock. При занятости возвращает `busy`; импорт ждёт освобождения lock. Под ним выбирается поколение профилей и сверяется контрольная сумма, затем создаётся общий `candidate.json`, запускается фиксированная команда `docker compose run --rm --no-deps -T xray run -test -config /etc/xray/candidate.json`, сохраняется `previous.json`, атомарно заменяется `config.json`, выполняется `docker compose restart xray` и до трёх проверок через SOCKS5 `127.0.0.1:18088` к `https://api.service-kp.com/` с интервалом 2 с. При отказе прежний файл возвращается и соединение проверяется повторно. Другие контейнеры не перезапускаются.

Повторный выбор идентичной конфигурации возвращает `already_active` без перезапуска и с `connection_verified:false`. Это не подтверждает работоспособность внешнего соединения. Синхронизация может ждать текущую операцию, но не меняет используемый ею снимок.

Коды результата: `switched`, `already_active`, `profile_not_found`, `invalid_input`, `busy`, `validation_failed`, `activation_failed`, `connection_failed`, `restore_failed`, `restored_connection_unavailable`, `internal_error`, `no_recovery_needed`, `connection_failed_rolled_back`. При ошибке после активации поля `rollback.code`, `rollback.file_restored` и `rollback.connection_restored` отдельно показывают состояние файла и соединения. Exit code 0 означает `switched`, `already_active`, `no_recovery_needed` или успешное `connection_failed_rolled_back`; остальные коды сопровождаются exit code 1. Результат не содержит конфигураций и секретов.

## Восстановление

Перед заменой активного файла записывается `config/.switch-state.json` со стадией `prepared`, затем стадии `activated`, `checking`, `rollback`. Файл `previous.json` сохраняется до появления состояния операции. При завершении процесса до или после замены, после перезапуска или во время отката следующее `recover` под той же блокировкой возвращает `previous.json`, перезапускает Xray и проверяет SOCKS5. Незавершённое состояние не считается успехом. Если файл восстановлен, но соединение не работает, состояние сохраняется для повторной диагностики и восстановления; новая активация в этом состоянии не начинается. При запуске будущего VPN Controller необходимо вызвать:

```bash
cd ~/services/tv-vpn
.profile-venv/bin/python -m lg_tv_manager.vpn_switch recover
```

Перед переходом на M6.4 эту же команду следует выполнить вручную после аварийного завершения. Не удаляйте `previous.json` или `.switch-state.json` при неудачном восстановлении. Права чувствительных файлов — 0600, временные файлы записываются атомарно в каталоге `config/`; каталог `profile-incoming` должен быть 0700. Старый скрипт в `update-config.sh.before-m6.3` хранится только как резервная копия и не должен применяться параллельно с новым протоколом.

M6.3 не устанавливает systemd-сервис и не предоставляет API. Будущий контроллер должен вызывать только `switch(root, "profile", profile_id)` и `recover(root)`; режим `upload` не должен быть доступен через управляющий API.
