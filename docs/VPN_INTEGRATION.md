# M6: подготовка развёртывания VPN-интеграции

Эти команды выполняет владелец сервера после резервного копирования. До шага замены `update-config.sh` действующий VPN-шлюз и старый интерактивный скрипт остаются совместимыми. Синхронизация профилей **не** меняет активный VPN. Переключение профиля и ручной тест ниже прервут действующие соединения на время перезапуска Xray. LG TV Manager не получает Docker Socket, SSH-доступ к хосту или файлы конфигураций.

## 1. Подготовка и резервные копии

На Ubuntu под владельцем VPN-шлюза (`rustlung` в файлах этого проекта):

```bash
cd ~/services/tv-vpn
cp -p update-config.sh "update-config.sh.before-m6.$(date -u +%Y%m%dT%H%M%SZ)"
cp -p config/config.json "config/config.json.before-m6.$(date -u +%Y%m%dT%H%M%SZ)"
mkdir -p -m 700 profile-incoming profile-store
chmod 700 profile-incoming profile-store
python3 -m venv .profile-venv
.profile-venv/bin/python -m pip install -e ~/services/lg-tv-manager
```

Проверить путь пользователя и владельца каталога: `id rustlung` и `stat -c '%U %a %n' ~/services/tv-vpn ~/services/tv-vpn/config`. Реальные профили содержат секреты; не копировать их в репозиторий или логи.

На Windows сначала сохранить старый скрипт. Затем скопировать новую версию из репозитория в рабочий каталог. Путь до локальной копии репозитория подставить самостоятельно:

```powershell
Copy-Item "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1" "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1.before-m6"
Copy-Item "C:\path\to\lg-tv-manager\tools\windows\Update-TV-VPN.ps1" "$HOME\Scripts\TV-VPN\Update-TV-VPN.m6-staged.ps1"
& "$HOME\Scripts\TV-VPN\Update-TV-VPN.m6-staged.ps1" -SyncAll
```

`-SyncAll` передаёт только полные профили оригинальной подписки NashVPN с `SubscriptionId` из `tools/windows/Update-TV-VPN.ps1` в отдельном временном файле, импортирует их атомарно под `.update.lock` и не вызывает Xray. Порядок обновления подписки на ПК описан в [VPN_PROFILE_SYNC.md](VPN_PROFILE_SYNC.md). Проверить количество и дату без вывода конфигураций:

```bash
cd ~/services/tv-vpn
.profile-venv/bin/python -c 'from pathlib import Path; from lg_tv_manager.vpn_store import current_manifest; m=current_manifest(Path("profile-store")); print(len(m["profiles"]), m["synced_at"])'
```

## 2. Миграция механизма переключения

Замена серверного скрипта и переход PowerShell на новый протокол должны выполняться вместе. Старый PowerShell записывает общий `candidate.json` до получения блокировки и после замены серверного файла непригоден. Новая версия отправляет уникальный `profile-incoming/switch-<id>.json` и вызывает `update-config.sh upload <id>`. Подготовленный выше `-SyncAll` не зависит от замены скрипта.

```bash
cd ~/services/tv-vpn
install -m 700 ~/services/lg-tv-manager/deploy/vpn-switch/update-config.sh ./update-config.sh
.profile-venv/bin/python -m lg_tv_manager.vpn_switch recover
```

Сразу после этого на Windows активировать подготовленную версию: `Copy-Item "$HOME\Scripts\TV-VPN\Update-TV-VPN.m6-staged.ps1" "$HOME\Scripts\TV-VPN\Update-TV-VPN.ps1"`. До этого шага пользоваться только прежним интерактивным скриптом; после него — только новым. Не запускать переключения во время краткой миграции.

`recover` при отсутствии незавершённой операции ничего не переключает. Если оставшийся журнал требует восстановления, команда может перезапустить Xray и кратковременно прервать соединения. Не удалять `config/.switch-state.json` и `config/previous.json` при ошибке восстановления.

## 3. Контроллер и права

Проверить, что GID 10001 свободен либо уже принадлежит нужной группе. Если группа существует, использовать её имя в `Group=` systemd-сервиса вместо создания новой. Контроллер не входит в группу docker. Его launcher может запускать фиксированный исполнитель от `rustlung`; права `rustlung` на Docker фактически дают этому исполнителю привилегии уровня root. Защита зависит от root-owned launcher и sudoers, недоступности Python-окружения контроллеру для записи и доверия к владельцу VPN-шлюза.

```bash
getent group 10001 || sudo groupadd --gid 10001 lg-tv-socket
sudo useradd --system --gid lg-tv-socket --no-create-home --shell /usr/sbin/nologin lg-tv-controller
sudo mkdir -p /opt/lg-tv-vpn-controller /usr/local/libexec
sudo python3 -m venv /opt/lg-tv-vpn-controller/venv
sudo /opt/lg-tv-vpn-controller/venv/bin/python -m pip install ~/services/lg-tv-manager
sudo install -o root -g root -m 755 ~/services/lg-tv-manager/deploy/vpn-controller/lg-tv-vpn-exec /usr/local/libexec/lg-tv-vpn-exec
sudo install -o root -g root -m 440 ~/services/lg-tv-manager/deploy/vpn-controller/sudoers-lg-tv-vpn-controller /etc/sudoers.d/lg-tv-vpn-controller
sudo visudo -cf /etc/sudoers.d/lg-tv-vpn-controller
sudo install -o root -g root -m 644 ~/services/lg-tv-manager/deploy/vpn-controller/lg-tv-vpn-controller.service /etc/systemd/system/lg-tv-vpn-controller.service
sudo systemctl cat lg-tv-vpn-controller.service
# Если временный override.conf содержит только ReadWritePaths=/run/sudo:
# sudo rm /etc/systemd/system/lg-tv-vpn-controller.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl restart lg-tv-vpn-controller.service
sudo systemctl enable --now lg-tv-vpn-controller.service
sudo systemctl status lg-tv-vpn-controller.service
sudo stat -c '%U %G %a %n' /run/lg-tv-vpn /run/lg-tv-vpn/controller.sock /usr/local/libexec/lg-tv-vpn-exec /etc/sudoers.d/lg-tv-vpn-controller
```

Ожидаются каталог сокета `0750`, сокет `0660`, группа с GID 10001. При перезапуске сервиса файл сокета пересоздаётся; монтируется каталог. Если `lg-tv-controller` уже создан, не повторять `useradd`. Проверить владельца `.profile-venv` и отсутствие прав записи у `lg-tv-controller` к `/home/rustlung/services/tv-vpn`.

## 4. Подключение контейнера

В `~/services/lg-tv-manager/.env` установить `VPN_ENABLED=true`, не удаляя существующие параметры LAN и SSH. Если каталог сокета отличается, задать `VPN_SOCKET_DIR`; внутри контейнера `VPN_SOCKET_PATH=/run/lg-tv-vpn/controller.sock`. Пересборка/пересоздание **LG TV Manager** кратко прервёт доступ к его веб-интерфейсу, но не должна перезапускать Xray:

```bash
cd ~/services/lg-tv-manager
docker compose -f docker-compose.yml -f docker-compose.vpn.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.vpn.yml up -d --build
docker compose -f docker-compose.yml -f docker-compose.vpn.yml ps
docker compose -f docker-compose.yml -f docker-compose.vpn.yml logs --tail=80 lg-tv-manager
```

С телефона в той же разрешённой LAN открыть `http://192.168.0.129:18096`, выбрать «VPN», проверить состояние контроллера, активный профиль, число и поиск профилей, дату синхронизации и последней SOCKS5-проверки. Проверка SOCKS5 подтверждает доступ только к проверенному ресурсу. Первый ручной тест переключения делать отдельно, выбрав заведомо рабочий профиль и подтвердив краткий разрыв; затем дождаться результата операции и проверить доступность нужных сервисов вручную. Не считать `already_active` подтверждением соединения.

## Диагностика и откат

Для уже развёрнутого контроллера обновить его Python-код и основной unit без изменения VPN-конфигурации:

```bash
sudo /opt/lg-tv-vpn-controller/venv/bin/python -m pip install --force-reinstall --no-deps ~/services/lg-tv-manager
sudo install -o root -g root -m 644 ~/services/lg-tv-manager/deploy/vpn-controller/lg-tv-vpn-controller.service /etc/systemd/system/lg-tv-vpn-controller.service
sudo systemctl cat lg-tv-vpn-controller.service
# Удалить временный override.conf только после проверки, что он содержит лишь ReadWritePaths=/run/sudo:
# sudo rm /etc/systemd/system/lg-tv-vpn-controller.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl restart lg-tv-vpn-controller.service
sudo journalctl -u lg-tv-vpn-controller -n 50 --no-pager
```

`restart` повторит startup recovery. При незавершённой операции он может перезапустить Xray и кратковременно прервать соединения; при обычном состоянии работающий Xray не переключается.

- «Контроллер недоступен»: `sudo systemctl status lg-tv-vpn-controller.service`, `sudo journalctl -u lg-tv-vpn-controller -n 100`, права каталога и сокета, `VPN_ENABLED`, Compose override и GID 10001.
- `recovery_required`: проверить состояние Xray и журнал; после устранения причины перезапустить контроллер для повторного `recover`. Не удалять журнал переключения вручную.
- Профилей нет: повторить `-SyncAll`, проверить права `profile-incoming` и `profile-store`, дату `synced_at` и владельца `.profile-venv`.
- Ошибка запуска исполнителя: проверить `sudo visudo -cf`, фиксированный путь launcher, владельца/права его файла и путь Python в `.profile-venv`.
- `executor_unavailable` при работающем ручном вызове: проверить, что установленный Python контроллера обновлён и запускает `sudo -n -u rustlung`, а основной unit разрешает `/run/sudo` через `ReadWritePaths`. После установки unit удалить только временный drop-in с тем же разрешением, выполнить `daemon-reload` и `restart`; проверить `systemctl cat` и безопасный код причины в journald. Не выводить сырой stderr Xray.
- Отключение интеграции без изменения Xray: установить `VPN_ENABLED=false`, запускать только базовый `docker-compose.yml` и пересоздать LG TV Manager.
- Возврат PowerShell: восстановить `.before-m6` вместе с исходным серверным `update-config.sh` **только после остановки использования нового протокола**. Старый скрипт имеет гонку записи `candidate.json` и не должен работать параллельно с новым. Перед восстановлением активной конфигурации вручную проверить `config.json`, `previous.json` и состояние Xray; такое восстановление может прервать соединения.

Реальный systemd, sudo и доступ из контейнера на домашнем сервере требуют проверки владельцем при развёртывании. Никаких TCP-портов контроллера и публикации в интернет не требуется.
