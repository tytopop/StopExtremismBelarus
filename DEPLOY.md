# Деплой StopExtremism на Ubuntu-сервер

Один сервер, три процесса: `bot.py` (Telegram-бот), `worker.py` (парсер реестра + проверки), `app.py` (веб-регистрация и админка). Деплой только через git (локально → GitHub → сервер), без `scp`.

## 1. Сервер

Ubuntu 22.04/24.04, Python 3.11+.

```bash
sudo apt update
sudo apt install -y python3-venv git antiword catdoc unzip
sudo adduser --system --group --home /opt/stopextremism stopextr
```

## 2. Код

Репозиторий приватный — на сервере используйте read-only deploy key (Settings → Deploy keys в GitHub):

```bash
sudo -u stopextr -H git clone git@github.com:tytopop/StopExtremismBelarus.git /opt/stopextremism
```

## 3. Конфиг

`.env` в репозиторий не попадает. Возьмите готовый файл и закройте права:

```bash
sudo -u stopextr cp /opt/stopextremism/.env.example /opt/stopextremism/.env
sudo nano /opt/stopextremism/.env
sudo chmod 600 /opt/stopextremism/.env
sudo chown stopextr:stopextr /opt/stopextremism/.env
```

Обязательно:

- `SECRET_KEY` — Fernet-ключ. Менять после регистрации людей **нельзя**: перестанут расшифровываться сессии, api_hash и телефоны.
- `ADMIN_PANEL_PASSWORD` — без него админка не пустит.
- `REGISTRATION_URL` — публичный адрес формы регистрации (`https://stopextremism.13.140.153.27.sslip.io`).
- `SUPER_ADMIN_IDS` / `ADMIN_IDS` — Telegram ID через запятую.
- `TRIGGER_MONITORING_ENABLED` по умолчанию выключен (`0`). Только если осознанно
  включаете (`=1`), worker начнёт читать исходящие сообщения пользователей, включая
  личную переписку, и слать текст админам.

## 4. Зависимости и база

```bash
cd /opt/stopextremism
sudo -u stopextr python3 -m venv venv
sudo -u stopextr venv/bin/pip install -r requirements.txt
sudo -u stopextr venv/bin/python -c "import asyncio; from db.database import init_db; asyncio.run(init_db())"
mkdir -p logs downloads
sudo chown -R stopextr:stopextr logs downloads db
```

## 5. systemd

```bash
sudo cp deploy/stopextremism-*.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now stopextremism-bot stopextremism-worker stopextremism-web
systemctl status stopextremism-web --no-pager
```

## 6. Доступ и TLS

- Форма регистрации отправляет `api_hash` и сессию Telegram, поэтому наружу она отдаётся только по HTTPS.
- Схема: Flask слушает `127.0.0.1:5000`/`0.0.0.0:5000`, порт 5000 закрыт в ufw; nginx проксирует
  `https://stopextremism.13.140.153.27.sslip.io` → `127.0.0.1:5000`, сертификат Let's Encrypt
  выпускается и продлевается certbot (`/etc/nginx/sites-available/stopextremism.sslip`).
- `SESSION_COOKIE_SECURE` включён по умолчанию; для локального http-запуска выставьте `0`.
- `/admin/` доступен только по HTTPS.

## 7. Обновление

```bash
cd /opt/stopextremism
sudo -u stopextr git pull
sudo -u stopextr venv/bin/pip install -r requirements.txt
sudo systemctl restart stopextremism-bot stopextremism-worker stopextremism-web
```

## 8. Проверка

```bash
venv/bin/python -m pytest
journalctl -u stopextremism-worker -n 50 --no-pager
```

## 9. Бэкап

Копируйте `db/users.db` и `downloads/user_violations.json`. В них зашифрованные сессии, api_hash и телефоны — храните бэкап так же строго, как `.env`, и не кладите в публичные места.

## 10. Что осталось за кадром

- `bot.py` при показе списка подписок и ручной проверке открывает отдельное подключение к Telegram. Если worker в этот момент держит ту же сессию, Telegram может отключить одно из соединений. Для одного пользователя это редкий случай, но при жалобах «бот перестал видеть подписки» смотрите `logs/monitor.log`.
- Триггер-мониторинг по умолчанию включён. Он читает исходящие сообщения зарегистрированных пользователей и пересылает их текст админам — это должно быть описано пользователю при регистрации.
