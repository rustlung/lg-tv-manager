# Развёртывание LG TV Manager на Ubuntu 24.04

Сервис предназначен только для личной доверенной сети. Любое устройство разрешённой подсети может управлять приложениями телевизора без авторизации. Не пробрасывайте порт на роутере и не публикуйте сервис в интернет. Команды ниже выполняются на домашнем сервере, кроме явно отмеченных команд PowerShell.

## 1. Проект и ключи

Установите Docker Engine с Compose plugin и Git. Клонируйте приватный репозиторий в заданный каталог:

```bash
mkdir -p ~/services
git clone <URL_ПРИВАТНОГО_РЕПОЗИТОРИЯ> ~/services/lg-tv-manager
cd ~/services/lg-tv-manager
mkdir -m 700 secrets
```

С Windows перенесите **копию ключа без passphrase для мониторинга** и уже проверенный `known_hosts`; оригинальный ключ webOS CLI оставьте на ПК. Например, в PowerShell (подставьте локальные пути, имя SSH-пользователя сервера и порт SSH сервера):

```powershell
scp -P <ПОРТ_SSH_СЕРВЕРА> <ПУТЬ_К_КОПИИ_КЛЮЧА> <ПОЛЬЗОВАТЕЛЬ>@192.168.0.129:~/services/lg-tv-manager/secrets/lg_tv_key
scp -P <ПОРТ_SSH_СЕРВЕРА> <ПУТЬ_К_known_hosts> <ПОЛЬЗОВАТЕЛЬ>@192.168.0.129:~/services/lg-tv-manager/secrets/known_hosts
```

Сверьте отпечаток ключа хоста ТВ с доверенным отпечатком, полученным вне нового соединения. Для порта 9922 запись `known_hosts` должна относиться к `[192.168.0.146]:9922`. Не создавайте `known_hosts` через слепое принятие `ssh-keyscan`. На Ubuntu:

```bash
cd ~/services/lg-tv-manager
sudo chown 10001:10001 secrets/lg_tv_key secrets/known_hosts
sudo chmod 0400 secrets/lg_tv_key secrets/known_hosts
chmod 0700 secrets
```

UID 10001 соответствует непривилегированному пользователю образа. Ключ и `known_hosts` монтируются в контейнер отдельно, только для чтения. Они исключены из Git и Docker build context.

## 2. Конфигурация

```bash
cp .env.example .env
chmod 0600 .env
nano .env
```

Установите или раскомментируйте следующие значения; существующие параметры мониторинга можно оставить как есть:

```dotenv
APP_ENV=production
LAN_BIND_IP=192.168.0.129
LAN_BIND_PORT=18096
ALLOWED_CLIENT_CIDRS=["192.168.0.0/24","127.0.0.0/8"]
ALLOWED_HOSTS=["192.168.0.129:18096","127.0.0.1:18096"]
ALLOWED_ORIGINS=["http://192.168.0.129:18096"]
TV_HOST=192.168.0.146
TV_SSH_PORT=9922
TV_SSH_USER=prisoner
TV_SSH_LEGACY_RSA=true
WEBOS_DEVICE_NAME=lgtv
TV_SSH_KEY_SOURCE=./secrets/lg_tv_key
TV_SSH_KNOWN_HOSTS_SOURCE=./secrets/known_hosts
EVENT_LOG_MAX_RECORDS=100
```

`TV_SSH_KEY_PATH` и `TV_SSH_KNOWN_HOSTS_PATH` внутри контейнера задаются Compose и указывают на `/home/app/.ssh/lg_tv_key` и `/home/app/.ssh/known_hosts`. Уже настроенные Windows-пути в локальном `.env` на ПК менять не требуется. `APP_HOST=0.0.0.0` применяется только внутри контейнера; порт опубликован только на LAN-адресе сервера. `ALLOWED_CLIENT_CIDRS` проверяется приложением по реальному адресу TCP-клиента. Прокси-заголовки `X-Forwarded-*` не используются.

## 3. Сборка и запуск

Ниже приведён базовый запуск без дополнительных Compose-файлов. Для текущего домашнего сервера с VPN Controller и мониторингом Developer Mode при обновлении используйте **все три файла**: `docker-compose.yml`, `docker-compose.vpn.yml`, `docker-compose.devmode.yml`. Команды и откат мониторинга приведены в [инструкции M8](DEVMODE_MONITORING.md).

```bash
cd ~/services/lg-tv-manager
docker compose config --quiet
docker compose build
docker compose up -d
docker compose ps
curl http://192.168.0.129:18096/healthz
docker compose logs --tail=80
```

При запуске контейнер проверяет наличие, чтение и права ключа, затем регистрирует профиль `lgtv` через `ares-setup-device` с готовым ключом из `$HOME/.ssh`. Профиль хранится в отдельном volume и обновляется только при изменении адреса, порта, пользователя или имени ключа. Ключ повторно с ТВ не запрашивается, интерактивный ввод passphrase не требуется. Ошибка ключа или профиля останавливает запуск с безопасным сообщением. Выключенный ТВ **не** останавливает контейнер: страница показывает Offline, `/healthz` остаётся доступным.

CLI записывает служебный ключ эмулятора в `$HOME/.ssh` и данные профиля в `$HOME/.webos/tv`; временные файлы размещаются в `/tmp`. Для `.ssh` выделен tmpfs с владельцем 10001 и правами 0700, для `.webos` — volume, для `/tmp` — отдельный tmpfs. Пользовательский ключ и `known_hosts` отдельно монтируются только для чтения в `/run`, а в `.ssh` создаются ссылки на них. Это избегает вложенных bind mounts внутри tmpfs. При пересоздании контейнера ссылки создаются заново, сохранённый профиль проверяется и при необходимости восстанавливается. Корневая файловая система остаётся доступной только для чтения.

С телефона или ПК в той же подсети откройте `http://192.168.0.129:18096`. Для проверки из контейнера без изменения состояния ТВ:

```bash
docker compose exec lg-tv-manager ares-device --device lgtv --system-info
docker compose exec lg-tv-manager ares-install --device lgtv --list
docker compose exec lg-tv-manager ares-launch --device lgtv --running
docker compose exec lg-tv-manager python -c "import urllib.request; print(urllib.request.urlopen('http://127.0.0.1:18096/api/v1/tv/metrics').read().decode())"
```

В `metrics` проверьте RAM, swap, `extended.uptime_seconds`, `extended.tv_time_utc`, `extended.clock_skew_seconds`; дополнительные поля могут стать доступны после следующего опроса. Для процессов запросите `/api/v1/tv/processes`, для событий — `/api/v1/tv/events`. API использует фиксированные диагностические SSH-команды. Не выполняйте POST-команды в ходе read-only проверки.

M7.3 развёрнут и проверен владельцем на домашнем сервере и ТВ: основной функционал активной диагностики принят. Результаты и оставшаяся ручная проверка недоступного SOCKS описаны в [документе активной диагностики](ACTIVE_DIAGNOSTICS.md). Диагностика запускается POST-запросом и выполняет реальные внешние HTTPS-проверки; приведённая выше read-only проверка контейнера её не запускает.

Исправление M7.3.1 затрагивает только unit host VPN Controller и развёрнуто: владелец подтвердил восстановление связи после stop/start без перезапуска веб-контейнера. [Порядок обновления и результаты приёмки](M7_3_1_CONTROLLER_RECOVERY.md) сохраняются для повторной установки. Проверка после полного reboot отложена по решению владельца. Если при другой установке bind mount уже привязан к удалённому каталогу, может потребоваться однократное пересоздание контейнера после сверки inode.

## 4. Эксплуатация и ограничения

Команды для текущего развёртывания с обеими интеграциями:

```bash
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml logs -f --tail=100 lg-tv-manager
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml restart lg-tv-manager
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml stop lg-tv-manager
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml up -d --no-deps lg-tv-manager
git pull --ff-only
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml config --quiet
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml build lg-tv-manager
docker compose -f docker-compose.yml -f docker-compose.vpn.yml -f docker-compose.devmode.yml up -d --no-deps lg-tv-manager
```

Запускайте команды обновления из каталога проекта. История метрик и журнал событий находятся в памяти одного worker и очищаются при перезапуске; эксплуатационные сообщения контейнера сохраняются Docker с ротацией `5m` × `3`. Healthcheck проверяет только FastAPI и не обращается к ТВ. Контейнер запускается с `init`, UID 10001, read-only root filesystem, без Linux capabilities и Docker Socket, с лимитами 512 MiB/1 CPU/128 PID.

Привязка порта к `192.168.0.129` сама по себе не ограничивает источники. Docker-публикация порта может обходить обычные правила UFW `INPUT`; приложение дополнительно проверяет подсеть, Host и Origin. Если на сервере нужен ещё и сетевой фильтр, настройте правило `DOCKER-USER` вручную в соответствии с существующей политикой firewall, предварительно проверив путь трафика. Проект не меняет firewall автоматически. В случае NAT или прокси, скрывающего адрес клиента, ограничение подсети может отклонить запрос; не расширяйте список доверенных адресов без проверки фактической схемы сети.

Диагностический OpenSSH использует `BatchMode=yes`, `StrictHostKeyChecking=yes` и заданный `UserKnownHostsFile`; legacy RSA включается только для соединения с ТВ. Официальный webOS CLI 3.2.6 использует `ssh2` без `hostVerifier`: встроенная проверка ключа хоста для его соединения отсутствует. `known_hosts` диагностического SSH **не защищает автоматически** вызовы CLI. Это остаётся ограничением при эксплуатации в доверенной сети. Нельзя считать правильное время ТВ доказательством работы внешнего HTTPS. Developer Mode не позволяет штатно завершать официальный YouTube; системные процессы и настройки ТВ не меняются.
