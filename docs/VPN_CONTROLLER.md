# M6.4: VPN Controller

Контроллер работает на Ubuntu-хосте без TCP-порта. Он слушает `/run/lg-tv-vpn/controller.sock` и принимает одну строку JSON до 4096 байт на соединение. Доступ к сокету ограничен группой с GID 10001. Начиная с M6.5 веб-приложение может подключаться к нему через отдельный Compose override.

## Установка

Сначала установите M6.2–M6.3 согласно [синхронизации](VPN_PROFILE_SYNC.md) и [переключению](VPN_SWITCHING.md). Проверьте владельца `~/services/tv-vpn`: ниже предполагается `rustlung`. Если GID 10001 уже занят, используйте существующую группу с этим GID и укажите её имя в `Group=` сервиса.

```bash
sudo groupadd --gid 10001 lg-tv-socket
sudo useradd --system --gid lg-tv-socket --no-create-home --shell /usr/sbin/nologin lg-tv-controller
sudo mkdir -p /opt/lg-tv-vpn-controller /usr/local/libexec
sudo python3 -m venv /opt/lg-tv-vpn-controller/venv
sudo /opt/lg-tv-vpn-controller/venv/bin/python -m pip install ~/services/lg-tv-manager
sudo install -o root -g root -m 755 ~/services/lg-tv-manager/deploy/vpn-controller/lg-tv-vpn-exec /usr/local/libexec/lg-tv-vpn-exec
sudo install -o root -g root -m 440 ~/services/lg-tv-manager/deploy/vpn-controller/sudoers-lg-tv-vpn-controller /etc/sudoers.d/lg-tv-vpn-controller
sudo visudo -cf /etc/sudoers.d/lg-tv-vpn-controller
sudo install -o root -g root -m 644 ~/services/lg-tv-manager/deploy/vpn-controller/lg-tv-vpn-controller.service /etc/systemd/system/lg-tv-vpn-controller.service
sudo systemctl cat lg-tv-vpn-controller.service
# Если временный drop-in содержит только ReadWritePaths=/run/sudo, удалите именно этот файл:
# sudo rm /etc/systemd/system/lg-tv-vpn-controller.service.d/override.conf
sudo systemctl daemon-reload
sudo systemctl restart lg-tv-vpn-controller.service
sudo systemctl enable --now lg-tv-vpn-controller.service
sudo systemctl status lg-tv-vpn-controller.service
sudo ls -ld /run/lg-tv-vpn
sudo ls -l /run/lg-tv-vpn/controller.sock
```

Группа сокета должна иметь GID 10001, каталог права `0750`, сокет `0660`. `RuntimeDirectoryPreserve=yes` сохраняет каталог при остановке и запуске службы, чтобы действующий Docker bind mount продолжал видеть новый файл сокета; после reboot `/run` создаётся заново. Контроллер при старте удаляет оставшийся pathname сокета и создаёт новый. В контейнер монтируется **каталог**, а не файл сокета. Контроллер хранит последний безопасный результат в `/var/lib/lg-tv-vpn-controller/operation.json` с доступом только его пользователю. Исправление stop/start развёрнуто и проверено владельцем; причина, результаты приёмки и отложенный сценарий reboot описаны в [M7.3.1](M7_3_1_CONTROLLER_RECOVERY.md).

## Протокол

Запросы: `{"op":"status"}`, `{"op":"profiles"}`, `{"op":"active"}`, `{"op":"switch","profile_id":"<64 hex>"}`, `{"op":"operation","operation_id":"<32 hex>"}`, `{"op":"last"}`. Дополнительные поля, пути, команды и конфигурации отклоняются. Ответ — одна строка JSON. `switch` быстро возвращает `accepted` и `operation_id`; повторное переключение во время операции возвращает `busy`. `operation` и `last` позволяют восстановить отображение после переподключения. После перезапуска контроллера выполнявшаяся операция отмечается `interrupted`, а затем запускается восстановление M6.3.

`status` отдельно показывает доступность контроллера, состояние процесса Xray (`true`, `false` или `null` при ошибке Docker), результат проверки через SOCKS5, время проверки, состояние активного профиля (`known`, `ambiguous`, `external`, `unknown`), ID совпадающих профилей, время синхронизации и состояние операции. Проверка SOCKS5 выполняется общим кешем не чаще одного раза за 30 секунд. Она подтверждает доступ только к `api.service-kp.com`, а не ко всем внешним сервисам. Если начальное восстановление не удалось, переключения отклоняются с `recovery_required`; повторное восстановление выполняется при перезапуске контроллера администратором.

## Привилегии и диагностика

Сервис работает как `lg-tv-controller`, без членства в группе `docker` и без доступа к файлам VPN. Только root-owned `/usr/local/libexec/lg-tv-vpn-exec` запускается через узкое правило sudo от имени владельца VPN-шлюза. Исполнитель принимает фиксированные действия `status`, `profiles`, `recover`, `switch <64 hex>` и вызывает существующий механизм M6.3. Режим `upload` недоступен через сокет и исполнитель. Пользователь `rustlung` имеет доступ к конфигурациям и Docker Compose; если он состоит в группе `docker`, это фактически привилегии уровня root. Компрометация исполнителя или изменяемого им Python-окружения может затронуть хост. Контроллеру не передаются Docker Socket, SSH-ключ хоста или конфигурации.

Контроллер вызывает launcher как `sudo -n -u rustlung /usr/local/libexec/lg-tv-vpn-exec <action>`. Unit с `ProtectSystem=strict` разрешает запись в `/run/sudo` для служебных timestamp-файлов sudo. Диагностика исполнителя журналирует только действие, категорию ошибки и код завершения; stderr sudo и Xray не записываются. После установки обновлённого unit удалите временный drop-in `ReadWritePaths=/run/sudo`, если он не содержит других нужных параметров, чтобы не хранить два источника настройки.

Журнал контроллера доступен через `sudo journalctl -u lg-tv-vpn-controller -n 100`. В нём сохраняются только коды операций. При `recovery_required` проверьте состояние Xray и журнал, затем выполните `sudo systemctl restart lg-tv-vpn-controller.service` для повторного восстановления. Владелец шлюза также может запустить `lg_tv_manager.vpn_switch recover` вручную. Восстановление может перезапустить Xray и кратковременно прервать соединения. Не удаляйте `.switch-state.json` и `previous.json` до выяснения причины. Через socket операция `recover` недоступна.

Проверки, требующие POSIX и не выполняемые в Windows, запускаются в отдельном тестовом окружении Ubuntu без реального переключения: `python3 -m venv .test-venv`, `.test-venv/bin/pip install -e '.[dev]'`, `.test-venv/bin/pytest -q tests/test_vpn_switch.py tests/test_vpn_controller.py tests/test_m5.py`. Перед установкой проверьте `sudo visudo -cf /etc/sudoers.d/lg-tv-vpn-controller`, после запуска — владельца и режим сокета и `systemctl status`. Проверка работающего сокета и sudo-исполнителя на целевом сервере остаётся ручной проверкой развёртывания.

## Подключение LG TV Manager (M6.5)

После установки контроллера задайте в `.env` `VPN_ENABLED=true` и используйте `docker compose -f docker-compose.yml -f docker-compose.vpn.yml up -d --build`. Override монтирует **каталог** `/run/lg-tv-vpn` только для чтения. При сохранении inode каталога пересоздание файла сокета не требует пересоздания контейнера; если каталог уже был удалён и создан заново, требуется однократное переподключение bind mount через пересоздание контейнера. При другом расположении каталога задайте `VPN_SOCKET_DIR`; путь сокета внутри контейнера задаётся `VPN_SOCKET_PATH`. Контейнер 10001:10001 должен иметь право прохода по каталогу и подключения к сокету; рекомендуемые режимы 0750 и 0660 с GID 10001 описаны выше. Базовый Compose без override и с `VPN_ENABLED=false` не требует сокета. При недоступном контроллере телевизионные функции и `/healthz` продолжают работать.

API: `GET /api/v1/vpn/status`, `GET /api/v1/vpn/profiles`, `POST /api/v1/vpn/switch` с телом `{"profile_id":"<64 hex>"}`, `GET /api/v1/vpn/operations/last`, `GET /api/v1/vpn/operations/<32 hex>`. POST требует действующих проверок LAN, Host, Origin и `X-LG-TV-Action: 1`. Ответ `202` содержит `operation_id`; выполнение и откат отслеживаются по состоянию контроллера. Конфигурации Xray через HTTP не принимаются и не возвращаются. Интеграционные проверки и окончательная последовательность развёртывания относятся к M6.6.
