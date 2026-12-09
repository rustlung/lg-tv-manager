# M7.3.1: восстановление связи с VPN Controller

## Причина и исправление

При остановке `lg-tv-vpn-controller.service` прежний unit удалял `/run/lg-tv-vpn`, созданный через `RuntimeDirectory=`. Docker bind mount веб-контейнера ссылался на прежний экземпляр каталога. После `start` systemd создавал новый каталог по тому же пути, но внутри уже работающего контейнера оставался старый пустой каталог. Состояние `active` у службы и наличие нового сокета на хосте поэтому не восстанавливали API. Пересоздание контейнера привязывало его к новому каталогу.

Unit теперь содержит `RuntimeDirectoryPreserve=yes`. Согласно [systemd.exec](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html), `yes` сохраняет RuntimeDirectory при `stop`, в том числе при раздельном `stop`/`start`; `restart` покрывает лишь перезапуск службы. Каталог остаётся с прежним inode, и read-only bind mount видит новый файл сокета. Сохранение не распространяется на перезагрузку: `/run` является tmpfs.

Исправление развёрнуто и принято владельцем на домашнем сервере для сценария stop/start; фактические результаты приведены ниже. Проверка после полного reboot отложена по решению владельца.

Контроллер при каждом старте сначала выполняет прежний `recover` и читает состояние операции из `/var/lib/lg-tv-vpn-controller/operation.json`, затем удаляет старый pathname `controller.sock`, если он остался, и создаёт новый Unix-сокет с режимом `0660`. Сохранение каталога не сохраняет работающее соединение или состояние операции. `VpnSocketClient` открывает новое соединение на каждый запрос и после ошибки пробует подключиться снова при следующем запросе; публичный API не менялся. Права каталога `0750`, владелец, группа, `ProtectSystem`, `ReadWritePaths`, sudoers и доступ к Docker не менялись.

Если контейнер **уже** привязан к удалённому ранее каталогу, изменение unit само по себе не переключит существующий bind mount на новый inode. Его потребуется один раз пересоздать после сверки inode; при совпадающем inode пересоздание не нужно.

## Порядок обновления для повторной установки

Выполняет владелец после доставки исходников на сервер. Убедиться, что переключение VPN или операция маршрутизации сейчас не выполняется: старт контроллера запускает штатный startup recovery и при незавершённой операции может затронуть Xray.

```bash
cd ~/services/lg-tv-manager
sudo install -o root -g root -m 644 deploy/vpn-controller/lg-tv-vpn-controller.service /etc/systemd/system/lg-tv-vpn-controller.service
sudo systemd-analyze verify /etc/systemd/system/lg-tv-vpn-controller.service
sudo systemctl daemon-reload
systemctl cat lg-tv-vpn-controller.service
systemctl show -p RuntimeDirectoryPreserve -p RuntimeDirectory lg-tv-vpn-controller.service
sudo systemctl restart lg-tv-vpn-controller.service
systemctl status lg-tv-vpn-controller.service
stat -Lc '%d:%i %U:%G %a %n' /run/lg-tv-vpn /run/lg-tv-vpn/controller.sock
```

Проверить, что effective unit действительно содержит `RuntimeDirectoryPreserve=yes`, режимы каталога и сокета остались `0750`/`0660`, startup recovery завершился успешно. Не копировать launcher, sudoers, пакет Python и Docker image только ради этого исправления. Если существующий контейнер уже смотрит в старый каталог, выполнить **однократное** `docker compose -f docker-compose.yml -f docker-compose.vpn.yml up -d --no-build --force-recreate lg-tv-manager` после проверки конфигурации Compose. Это не часть обычного `stop`/`start` контроллера.

## Ручная приёмка stop/start

Выполняется владельцем в подходящее окно. Ниже путь к проекту и адрес API должны соответствовать установленной конфигурации. Не запускать переключение VPN во время проверки.

1. Зафиксировать `controller_available: true`, Xray, активный профиль и оба исключения маршрутизации через `GET /api/v1/vpn/status` и `GET /api/v1/vpn/routing`. Зафиксировать `stat -Lc '%d:%i' /run/lg-tv-vpn`, результат `docker compose -f docker-compose.yml -f docker-compose.vpn.yml ps -q lg-tv-manager` и `docker inspect --format '{{.Id}}' <ID_КОНТЕЙНЕРА>`. В контейнере зафиксировать `docker compose -f docker-compose.yml -f docker-compose.vpn.yml exec -T lg-tv-manager python -c "import os; s=os.stat('/run/lg-tv-vpn'); print(s.st_dev, s.st_ino)"`. Host и container должны видеть тот же каталог.
2. `sudo systemctl stop lg-tv-vpn-controller.service`. Проверить, что `/run/lg-tv-vpn` существует и `stat -Lc '%d:%i' /run/lg-tv-vpn` не изменился. `GET /api/v1/vpn/status` должен вернуть `controller_available: false`; `/healthz` и обычные TV-маршруты остаются доступны. Наличие pathname старого сокета само по себе не доказывает работающий listener.
3. `sudo systemctl start lg-tv-vpn-controller.service`. Проверить `systemctl status`, запись startup recovery в `journalctl -u lg-tv-vpn-controller.service -n 50 --no-pager`, неизменный inode каталога, `test -S /run/lg-tv-vpn/controller.sock` и видимость `controller.sock` внутри контейнера. Повторный GET `/api/v1/vpn/status` должен вернуть `controller_available: true` без перезапуска приложения.
4. Сравнить ID контейнера с исходным, состояние Xray, активного профиля и обоих исключений. Повторить запуск активной диагностики M7.3 и проверить результаты источника Server Direct и Server SOCKS.

### Фактические результаты приёмки владельца

- При раздельных stop/start inode каталога `/run/lg-tv-vpn` остался `9157557`; inode сокета изменился с `9157562` на `9162276`. Новый сокет доступен на хосте и внутри веб-контейнера, права каталога `0750` и сокета `0660` сохранились.
- ID веб-контейнера, `StartedAt` и `RestartCount` не изменились. API вернул `controller_available: false` при остановленной службе и `true` после запуска без перезапуска или пересоздания контейнера.
- Активный VPN-профиль и оба исключения маршрутизации сохранились. Повторная активная диагностика M7.3 работает штатно. Исходный дефект раздельных stop/start устранён.

## После полной перезагрузки

`/run` очищается при reboot, поэтому `RuntimeDirectoryPreserve=yes` **не** создаёт каталог заранее. Unit контроллера имеет `After=docker.service`, а контейнер настроен с `restart: unless-stopped`; при старте Docker он может восстанавливаться до создания `/run/lg-tv-vpn`. Если источник bind mount отсутствует, запуск контейнера может завершиться ошибкой; если Docker или Compose создаст каталог сам, необходимо проверить владельца, режим и совпадение inode после старта контроллера. Проверка после полной перезагрузки домашнего сервера отложена по решению владельца; холодный старт не подтверждён.

После перезагрузки проверить `systemctl status lg-tv-vpn-controller.service`, `docker compose -f docker-compose.yml -f docker-compose.vpn.yml ps`, host/container `stat` каталога, видимость сокета и `GET /api/v1/vpn/status`. Если источник отсутствует на момент запуска Docker либо inode расходятся, минимальное отдельное исправление — создать `/run/lg-tv-vpn` до Docker через правило `tmpfiles.d`: `d /run/lg-tv-vpn 0750 lg-tv-controller lg-tv-socket -`, затем проверить порядок `systemd-tmpfiles-setup.service` и `docker.service` на хосте. Это правило не требуется для stop/start и не внедрялось без подтверждения проблемы после reboot. [Docker описывает требование существования источника bind mount](https://docs.docker.com/engine/storage/bind-mounts/); [systemd-tmpfiles](https://www.freedesktop.org/software/systemd/man/latest/systemd-tmpfiles.html) создаёт временные каталоги при загрузке.
