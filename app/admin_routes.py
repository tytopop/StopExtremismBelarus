"""Веб-панель управления (триггеры и др.)."""
import asyncio
import hmac
import os
import secrets
from functools import wraps

from flask import (
    Blueprint,
    render_template,
    request,
    redirect,
    url_for,
    session,
    flash,
    abort,
)
from dotenv import load_dotenv

from utils.security import RateLimiter

load_dotenv()

admin_bp = Blueprint('admin', __name__, url_prefix='/admin')

ADMIN_PASSWORD = os.getenv('ADMIN_PANEL_PASSWORD', '')
login_limiter = RateLimiter(limit=5, window_seconds=10 * 60)


def _check_password(password: str) -> bool:
    if not ADMIN_PASSWORD:
        return False
    return hmac.compare_digest(password.encode(), ADMIN_PASSWORD.encode())


def _csrf_token() -> str:
    token = session.get('csrf')
    if not token:
        token = secrets.token_urlsafe(32)
        session['csrf'] = token
    return token


def _csrf_ok() -> bool:
    submitted = request.form.get('csrf', '')
    expected = session.get('csrf', '')
    return bool(submitted) and bool(expected) and hmac.compare_digest(submitted, expected)


def _safe_next(dest: str | None) -> str | None:
    if dest and dest.startswith('/') and not dest.startswith('//'):
        return dest
    return None


@admin_bp.context_processor
def inject_csrf():
    return {'csrf_token': _csrf_token}


def admin_required(f):
    @wraps(f)
    def wrapped(*args, **kwargs):
        if not session.get('admin_logged_in'):
            return redirect(url_for('admin.login', next=request.path))
        return f(*args, **kwargs)
    return wrapped


def _run_async(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()


@admin_bp.route('/login', methods=['GET', 'POST'])
def login():
    if not ADMIN_PASSWORD:
        return render_template(
            'admin/login.html',
            error='Задайте ADMIN_PANEL_PASSWORD в файле .env на сервере',
        )

    if request.method == 'POST':
        if not login_limiter.allow(request.remote_addr or 'unknown'):
            flash('Слишком много попыток. Повторите через 10 минут', 'error')
            return render_template('admin/login.html'), 429
        if not _csrf_ok():
            abort(400)
        if _check_password(request.form.get('password', '')):
            session.clear()
            session['admin_logged_in'] = True
            session['csrf'] = secrets.token_urlsafe(32)
            session.permanent = True
            dest = _safe_next(request.args.get('next')) or url_for('admin.dashboard')
            return redirect(dest)
        flash('Неверный пароль', 'error')

    return render_template('admin/login.html')


@admin_bp.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('admin.login'))


@admin_bp.route('/')
@admin_required
def dashboard():
    from db.database import get_triggers_with_ids, get_all_managers, get_registered_users

    triggers = _run_async(get_triggers_with_ids())
    managers = _run_async(get_all_managers())
    users = _run_async(get_registered_users())

    return render_template(
        'admin/dashboard.html',
        triggers_count=len(triggers),
        managers_count=len(managers),
        users_count=len(users),
    )


@admin_bp.route('/triggers', methods=['GET', 'POST'])
@admin_required
def triggers():
    from db.database import get_triggers_with_ids, add_trigger_word, remove_trigger_word

    if request.method == 'POST':
        if not _csrf_ok():
            abort(400)
        action = request.form.get('action')
        if action == 'add':
            word = (request.form.get('word') or '').strip()
            if _run_async(add_trigger_word(word, added_by=0)):
                flash(f'Триггер «{word.lower()}» добавлен', 'ok')
            else:
                flash('Не удалось добавить (минимум 2 символа или уже есть)', 'error')
        elif action == 'delete':
            try:
                word_id = int(request.form.get('word_id', 0))
                _run_async(remove_trigger_word(word_id))
                flash('Триггер удалён', 'ok')
            except ValueError:
                flash('Ошибка удаления', 'error')
        return redirect(url_for('admin.triggers'))

    trigger_list = _run_async(get_triggers_with_ids())
    return render_template('admin/triggers.html', triggers=trigger_list)
