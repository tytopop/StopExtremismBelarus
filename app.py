#!/usr/bin/env python3
"""
Flask веб-сервер для регистрации пользователей через Telethon
"""
import asyncio
import os
import sys
from datetime import timedelta

from flask import Flask
from app.routes import bp
from app.admin_routes import admin_bp
from db.database import init_db
from utils.logger import main_logger
from dotenv import load_dotenv

load_dotenv()

SECRET_KEY = os.getenv('SECRET_KEY', '')
if not SECRET_KEY:
    sys.exit("SECRET_KEY не задан в .env — сгенерируйте: "
             "python -c \"from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())\"")

# ВАЖНО: указываем правильный путь к templates
app = Flask(__name__, template_folder='app/templates', static_folder='app/static')
app.secret_key = SECRET_KEY
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE='Lax',
    SESSION_COOKIE_SECURE=os.getenv('SESSION_COOKIE_SECURE', '1').strip().lower() in {'1', 'true', 'yes', 'on'},
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
    MAX_CONTENT_LENGTH=1024 * 1024,
)
app.register_blueprint(bp)
app.register_blueprint(admin_bp)

if __name__ == '__main__':
    # Инициализация БД при старте
    asyncio.run(init_db())
    main_logger.info("🚀 Flask сервер запущен")

    app.run(
        host=os.getenv('FLASK_HOST', '0.0.0.0'),
        port=int(os.getenv('FLASK_PORT', 5000)),
        debug=False
    )
