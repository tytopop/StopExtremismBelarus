import aiohttp
import re
import os
import subprocess
from urllib.parse import urljoin
from bs4 import BeautifulSoup

URL = "https://mininform.gov.by/ru/respublikanskiy-spisok-ekstremistskikh-materialov-ru/"
DOWNLOAD_DIR = "downloads"
os.makedirs(DOWNLOAD_DIR, exist_ok=True)
OUTPUT_FILE = os.path.join(DOWNLOAD_DIR, "resources.txt")

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; StopExtremism/2.0)"}
TIMEOUT = aiohttp.ClientTimeout(total=90)

async def fetch(url):
    """Скачивание файла или страницы."""
    async with aiohttp.ClientSession(timeout=TIMEOUT, headers=HEADERS) as session:
        async with session.get(url) as resp:
            resp.raise_for_status()
            return await resp.read()

def convert_doc_to_docx(doc_path):
    """Конвертация .doc → текст через antiword/catdoc (быстрее и надёжнее libo)."""
    txt_path = os.path.splitext(doc_path)[0] + ".txt"
    if os.path.exists(txt_path):
        print(f"ℹ️  .txt уже существует: {txt_path}")
        return txt_path

    try:
        print(f"🔄 Конвертация {doc_path} через antiword...")
        with open(txt_path, 'wb') as out:
            result = subprocess.run(
                ["antiword", "-m", "UTF-8", doc_path],
                stdout=out, stderr=subprocess.PIPE, timeout=60
            )
            if result.returncode == 0 and os.path.getsize(txt_path) > 0:
                print(f"✅ Конвертирован: {txt_path}")
                return txt_path
            else:
                print(f"⚠️  antiword вернул {result.returncode}, пробую catdoc...")
                os.remove(txt_path)
                with open(txt_path, 'w', encoding='utf-8') as out:
                    subprocess.run(["catdoc", doc_path], stdout=out, timeout=60)
                if os.path.getsize(txt_path) > 0:
                    print(f"✅ Конвертирован (catdoc): {txt_path}")
                    return txt_path
    except subprocess.TimeoutExpired:
        print(f"❌ Таймаут конвертации: {doc_path}")
    except Exception as e:
        print(f"❌ Ошибка конвертации: {e}")
        if os.path.exists(txt_path):
            os.remove(txt_path)
    return None

def parse_txt(txt_path):
    """Чтение .txt файла (антиword/catdoc)."""
    try:
        print(f"📖 Парсинг txt {os.path.basename(txt_path)}...")
        with open(txt_path, 'r', encoding='utf-8', errors='replace') as f:
            text = f.read()
        print(f"✅ Извлечено {len(text)} символов")
        return text
    except Exception as e:
        print(f"❌ Ошибка чтения txt: {e}")
        return ""

def parse_docx_fast(docx_path):
    """БЫСТРЫЙ парсинг через XML с ПОЛНОЙ склейкой."""
    try:
        print(f"📖 Быстрый парсинг {os.path.basename(docx_path)}...")

        temp_xml = os.path.join(DOWNLOAD_DIR, "temp.xml")
        subprocess.run([
            "unzip", "-p", docx_path, "word/document.xml"
        ], stdout=open(temp_xml, 'w'), check=True)

        with open(temp_xml, 'r', encoding='utf-8') as f:
            xml_text = f.read()

        # КЛЮЧЕВОЕ ИСПРАВЛЕНИЕ: удаляем ВСЕ теги между <w:t>текст</w:t>
        xml_text = re.sub(r'</w:t>.*?<w:t[^>]*>', '', xml_text)
        
        # Извлекаем текст
        text_content = re.findall(r'>([^<]+)<', xml_text)
        full_text = " ".join(text_content)

        os.remove(temp_xml)
        print(f"✅ Извлечено {len(full_text)} символов")
        return full_text

    except Exception as e:
        print(f"❌ Ошибка парсинга XML: {e}")
        return ""

# Служебные пути t.me, которые не являются username канала.
_TME_RESERVED = {
    "s", "joinchat", "addstickers", "share", "proxy", "iv", "socks",
    "setlanguage", "login", "confirmphone", "boost", "contact",
}

# t.me/<name>, допускаем отсутствие схемы и одну косую после https:
TME_LINK_RE = re.compile(
    r"(?i)(?:https?:/{0,2})?(?:www\.)?(?:t|telegram)\.me/([A-Za-z0-9_]{3,32})"
)
TME_S_LINK_RE = re.compile(r"(?i)(?:t|telegram)\.me/s/([A-Za-z0-9_]{3,32})")
# @username: начальная буква, 5–32 символа; не часть e-mail или чужой ссылки (tiktok.com/@...)
AT_MENTION_RE = re.compile(
    r"(?<![A-Za-z0-9_@.\-/])@([A-Za-z][A-Za-z0-9_]{4,31})(?![A-Za-z0-9_])"
)
# В реестре встречается форма «tg@username»
TG_AT_RE = re.compile(r"(?i)\btg\s?@([A-Za-z][A-Za-z0-9_]{4,31})(?![A-Za-z0-9_])")

# «Telegram» в реестре часто набран смесью кириллицы и латиницы: Тelegram, Теlegram.
TELEGRAM_WORD_RE = re.compile(r"(?i)(?:[tт][eе][l][eе][g][r][aа][m]|телеграм)")

# Другие площадки: их @имена и ID к Telegram-подпискам не относятся.
OTHER_PLATFORM_RE = re.compile(
    r"(?i)youtube|ютуб|instagram|инстаграм|tik[- ]?tok|тик[- ]?ток|вконтакте"
    r"|\bvk\.|facebook|фейсбук|twitter|твиттер|одноклассник|\bok\.ru"
    r"|интернет-ресурс|интернет-страниц|интернет-сайт|сайт"
)

URL_RE = re.compile(r"(?i)(?:https?:/{0,2})?(?:www\.)?(?:[a-z0-9-]+\.)+[a-z]{2,}\S*")

# ID только из фразы про идентификатор: иначе из «t.me/belsat/111040»
# в базу попадёт номер поста. Граница проверяется по латинице: в реестре
# бывает «цифр1421894647» без пробела, а «minsk028448» — часть username.
TG_ID_RE = re.compile(
    r"(?i)(?:\bидентификатор|\bID)[^\d]{0,60}"
    r"(?<![A-Za-z0-9_])(\d{6,})(?![A-Za-z0-9_])"
)
# Прямая запись вида «ID1470867996».
TG_ID_DIRECT_RE = re.compile(r"(?i)\bID\s*(\d{6,})(?![A-Za-z0-9_])")
# Приватные ссылки t.me/c/<id> (иногда «c» набрана кириллицей).
TME_PRIVATE_ID_RE = re.compile(r"(?i)t\.me/[cс]/(\d{6,})")

# Названия каналов: большинство Telegram-записей в реестре даны только названием.
_TITLE_STOPWORDS = {
    "telegram", "телеграм", "телеграмм", "мессенджер", "мессенджере",
    "мессенджера", "мессенджеры", "канал", "канала", "канале", "каналы",
    "каналов", "чат", "чаты", "чата", "чате", "чатов", "группа", "группы",
    "группе", "групп", "бот", "в", "на", "с", "и", "а", "по", "к", "о", "об",
    "из", "от", "до", "для", "при", "за", "у", "во", "со", "the",
}


def normalize_title(value: str) -> str:
    """Нормализует название канала для точного сравнения."""
    value = value.lower().replace("ё", "е")
    value = re.sub(r"[^\w\s]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def _extract_titles(clause: str) -> set:
    """Названия каналов в кавычках из фрагмента текста про Telegram."""
    titles = set()
    for raw in re.findall(r'["«“]([^"»”]{4,90})["»”]', clause):
        norm = normalize_title(raw)
        if not (6 <= len(norm) <= 90) or not re.search(r"[а-яa-z]", norm):
            continue
        if all(word in _TITLE_STOPWORDS for word in norm.split()):
            continue
        titles.add(f"title:{norm}")
    return titles


# Колонки таблицы antiword: |краткий вид|описание ресурса|решение суда|.
_COL1 = slice(1, 25)
_COL2 = slice(26, -30)


def _table_cells(text: str) -> list[str] | None:
    """Ячейки описания ресурса из табличного вывода antiword.

    antiword печатает строку таблицы как |колонка1|колонка2|колонка3| и переносит
    текст ячеек на следующие строки. Названия каналов почти всегда длиннее
    колонки, поэтому без склейки кавычка закрывается где-то в другой строке и
    ресурс теряется.
    """
    table_lines = [line for line in text.split("\n") if line.startswith("|")]
    if len(table_lines) < 10 or any(len(line) < 56 for line in table_lines):
        return None

    cells: list[str] = []
    current: list[str] | None = None
    for line in table_lines:
        kind = line[_COL1].strip()
        description = line[_COL2].strip()
        if kind:
            if current:
                cells.append(" ".join(current))
            current = [description] if description else []
        elif current is not None and description:
            current.append(description)
    if current:
        cells.append(" ".join(current))
    return cells


def extract_telegram_resources(text: str) -> set:
    """Извлекает Telegram-ресурсы: username из ссылок и @, числовые ID, названия."""
    print("🔍 Поиск Telegram-ресурсов...")
    resources = set()

    cells = _table_cells(text)
    if cells is None:
        cells = text.split("\n")

    for cell in cells:
        for link in set(TME_S_LINK_RE.findall(cell)) | set(TME_LINK_RE.findall(cell)):
            if link.lower() not in _TME_RESERVED:
                resources.add(link.lower())
        resources.update(f"id_{i}" for i in TME_PRIVATE_ID_RE.findall(cell))

        # Ячейка перечисляет аккаунты разных площадок через «;». Telegram-режим
        # включается упоминанием мессенджера или ссылкой t.me и выключается,
        # когда начинается другая площадка (Instagram, YouTube, сайт и т.п.).
        telegram_context = False
        for clause in cell.split(";"):
            if TELEGRAM_WORD_RE.search(clause) or TME_LINK_RE.search(clause):
                telegram_context = True
            elif OTHER_PLATFORM_RE.search(clause):
                telegram_context = False
            if not telegram_context:
                continue

            mentions = AT_MENTION_RE.findall(clause) + TG_AT_RE.findall(clause)
            resources.update(u.lower() for u in mentions)
            clean = URL_RE.sub(" ", clause)
            resources.update(f"id_{i}" for i in TG_ID_RE.findall(clean))
            resources.update(f"id_{i}" for i in TG_ID_DIRECT_RE.findall(clean))
            resources.update(_extract_titles(clause))

    # Финальная фильтрация
    resources = {
        r.lower().strip() 
        for r in resources 
        if r and len(r) >= 3 
        and not re.match(r'^\d+$', r)
        and not r.endswith(('_mp_3', '_mp_4', '_flv', '_wmv'))
    }

    usernames = {r for r in resources if not r.startswith(("id_", "title:"))}
    ids = {r for r in resources if r.startswith("id_")}
    titles = {r for r in resources if r.startswith("title:")}
    print(f"   👤 Usernames: {len(usernames)}")
    print(f"   🆔 ID: {len(ids)}")
    print(f"   📝 Названий каналов: {len(titles)}")
    print(f"✅ Найдено уникальных ресурсов: {len(resources)}")
    return resources

async def download_and_parse():
    """Основной процесс."""
    print("🌐 Загрузка страницы...")
    html = await fetch(URL)
    soup = BeautifulSoup(html, 'html.parser')

    doc_link = None
    for a in soup.find_all('a', href=True):
        if a['href'].endswith('.doc'):
            doc_link = urljoin(URL, a['href'])
            break

    if not doc_link:
        print("❌ Не найдена ссылка на .doc")
        return

    print(f"⬇️  Скачивание {doc_link}...")
    doc_data = await fetch(doc_link)
    
    doc_filename = os.path.basename(doc_link)
    doc_path = os.path.join(DOWNLOAD_DIR, doc_filename)
    
    with open(doc_path, 'wb') as f:
        f.write(doc_data)
    
    print(f"✅ Сохранён: {doc_path}")

    # Конвертация + парсинг
    converted_path = convert_doc_to_docx(doc_path)
    if not converted_path:
        return

    # Определяем формат и парсим соответственно
    text = ""
    if converted_path.endswith('.txt'):
        text = parse_txt(converted_path)
    else:
        text = parse_docx_fast(converted_path)
    
    if not text:
        print("❌ Не удалось извлечь текст")
        return

    resources = extract_telegram_resources(text)

    with open(OUTPUT_FILE, 'w', encoding='utf-8') as f:
        f.write('\n'.join(sorted(resources)))

    print(f"💾 Сохранено в {OUTPUT_FILE}")
    print(f"📊 Всего ресурсов: {len(resources)}")


async def get_banned_resources():
    """Скачивает и парсит все запрещённые ресурсы с сайта."""
    resources = set()
    print(f"🔍 Обновляем список запрещённых ресурсов...")
    
    try:
        html = await fetch(URL)
        soup = BeautifulSoup(html, 'html.parser')
        
        links = [
            urljoin(URL, a['href']) for a in soup.find_all('a', href=True)
            if any(a['href'].endswith(ext) for ext in ('.doc', '.docx', '.pdf'))
        ]
        
        print(f"📄 Документов: {len(links)}")
        
        for link in links:
            filename = os.path.join(DOWNLOAD_DIR, os.path.basename(link))
            
            # Скачивание
            if not os.path.exists(filename):
                content = await fetch(link)
                with open(filename, "wb") as f:
                    f.write(content)
                print(f"📄 Скачано: {filename}")
            
            # Парсинг
            if link.endswith(".doc"):
                converted = convert_doc_to_docx(filename)
                if converted:
                    if converted.endswith('.txt'):
                        text = parse_txt(converted)
                    else:
                        text = parse_docx_fast(converted)
                    if text:
                        extracted = extract_telegram_resources(text)
                        resources.update(extracted)
            elif link.endswith(".docx"):
                text = parse_docx_fast(filename)
                if text:
                    extracted = extract_telegram_resources(text)
                    resources.update(extracted)
            elif link.endswith(".txt"):
                text = parse_txt(filename)
                if text:
                    extracted = extract_telegram_resources(text)
                    resources.update(extracted)
        
        resources = {r.lower().strip() for r in resources if r}
        print(f"\n✅ Всего уникальных ресурсов: {len(resources)}")
        
        if resources:
            with open(OUTPUT_FILE, "w", encoding="utf-8") as f:
                for r in sorted(resources):
                    f.write(r + "\n")
            print(f"💾 Сохранено в: {OUTPUT_FILE}")
        
        return resources
        
    except Exception as e:
        print(f"❌ Ошибка: {e}")
        import traceback
        traceback.print_exc()
        return set()
