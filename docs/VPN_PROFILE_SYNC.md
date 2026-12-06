# M6.2: синхронизация профилей VPN

Импорт **не** меняет `config/config.json`, `config/candidate.json`, `config/previous.json` и не обращается к Docker или Xray. Начиная с M6.3 импорт и переключение используют общую блокировку `.update.lock`.

## Установка на сервере

Выполняйте от того же обычного пользователя Ubuntu, который владеет `~/services/tv-vpn`. Рабочий скрипт `update-config.sh` остаётся прежним.

```bash
cd ~/services/tv-vpn
mkdir -p -m 700 profile-incoming profile-store
chmod 700 profile-incoming profile-store
python3 -m venv .profile-venv
.profile-venv/bin/python -m pip install -e ~/services/lg-tv-manager
```

Не размещайте `profile-incoming` и `profile-store` в Git. Права каталогов `0700`; импорт создаёт файлы конфигураций с `0600`. Доступ к ним получает только владелец хранилища. Контейнер LG TV Manager эти каталоги не монтирует.

Скопируйте [tools/windows/Update-TV-VPN.ps1](../tools/windows/Update-TV-VPN.ps1) в отдельное место на Windows после создания резервной копии рабочего скрипта. Пример PowerShell:

```powershell
Copy-Item "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1" "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1.bak"
Copy-Item .\tools\windows\Update-TV-VPN.ps1 "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1"
& "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1" -SyncAll
```

Без `-SyncAll` остаётся интерактивный выбор; начиная с M6.3 выбранная конфигурация загружается в отдельный входящий файл и передаётся новому `update-config.sh upload <id>`. Порядок миграции описан в [VPN_SWITCHING.md](VPN_SWITCHING.md). Режим `-SyncAll` преобразует каждый совместимый профиль той же функцией, создаёт временный JSON на ПК, загружает его по SCP и запускает фиксированный импорт через SSH. При отсутствии совместимых профилей импорт не вызывается. Временный файл ПК и загруженный серверный файл удаляются после операции, включая ошибочные случаи. Имена профилей не используются в путях или командах.

## Формат и атомарность

Передаваемый файл `profile-incoming/<32-символьный-случайный-hex>.json` содержит `{"format":1,"profiles":[{"source_key":"flutter.config_...","name":"оригинальный remarks","config":{...}}]}`. Файл может содержать секреты и не должен попадать в журналы. Импорт ограничен 16 MiB и 500 профилями. `source_key` превращается в стабильный SHA-256 ID; одинаковые `remarks` допустимы. Контрольная сумма конфигурации — SHA-256 от JSON с отсортированными ключами, без пробелов и с UTF-8. Её вычисляет сервер после нормализации.

Сервер создаёт `profile-store/generations/<upload-id>/configs/<profile-id>.json` и `manifest.json`. Манифест содержит только ID, оригинальное название, сумму, формат и `synced_at` в UTC. После записи и синхронизации файлов атомарно заменяется `profile-store/current.json`, указывающий на поколение. При ошибке до этой замены предыдущий набор остаётся текущим. Старые поколения сохраняются для последующей безопасной очистки; импорт сериализован общей блокировкой `~/services/tv-vpn/.update.lock`. Ни удаление профиля из нового набора, ни ошибка импорта не меняют активную конфигурацию Xray.

Для проверки после синхронизации, без показа конфигураций:

```bash
cd ~/services/tv-vpn
.profile-venv/bin/python -c 'from pathlib import Path; from lg_tv_manager.vpn_store import current_manifest; m=current_manifest(Path("profile-store")); print(len(m["profiles"]), m["synced_at"])'
```

Профили содержат чувствительные адреса и ключи. Не выводите файлы `configs/*.json` в терминал и не добавляйте их в репозиторий. При неудачной синхронизации проверьте только сообщение импорта и права каталогов, затем повторите `-SyncAll`.
