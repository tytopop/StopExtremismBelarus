"""
Сопоставление триггер-слов с учётом русских склонений и словоформ (pymorphy3).
"""
import re
from functools import lru_cache

WORD_RE = re.compile(r"[\wА-Яа-яЁё]+", re.UNICODE)
_morph = None


def _get_morph():
    global _morph
    if _morph is None:
        import pymorphy3

        _morph = pymorphy3.MorphAnalyzer()
    return _morph


@lru_cache(maxsize=1024)
def get_inflected_forms(word: str) -> frozenset[str]:
    """Все словоформы триггера: исходное, нормальная форма и склонения."""
    w = word.lower().strip()
    if not w:
        return frozenset()

    forms = {w}
    try:
        morph = _get_morph()
        parses = morph.parse(w)
    except Exception:
        return frozenset(forms)

    if not parses:
        return frozenset(forms)

    for parse in parses[:3]:
        forms.add(parse.normal_form)
        try:
            for lexeme in parse.lexeme:
                forms.add(str(lexeme).lower())
        except (ValueError, AttributeError):
            pass

    return frozenset(f for f in forms if len(f) >= 2)


def _tokenize(text: str) -> list[str]:
    return WORD_RE.findall(text.lower())


def find_matching_triggers(text: str, triggers: list[str]) -> list[str]:
    """
    Находит сработавшие триггеры:
    - точное вхождение подстроки;
    - совпадение по словоформам (мандарин → мандарина, мандарином…).
    """
    if not text or not triggers:
        return []

    text_lower = text.lower()
    tokens = _tokenize(text)
    token_forms: set[str] = set()
    for token in tokens:
        token_forms.update(get_inflected_forms(token))

    matched: list[str] = []
    seen: set[str] = set()

    for word in triggers:
        w = word.lower().strip()
        if not w or w in seen:
            continue

        if w in text_lower:
            matched.append(word)
            seen.add(w)
            continue

        trigger_forms = get_inflected_forms(w)

        if trigger_forms & token_forms:
            matched.append(word)
            seen.add(w)
            continue

        # Словоформа триггера целиком в тексте (напр. «про лукашенку» в длинной фразе)
        if any(form in text_lower for form in trigger_forms if len(form) >= 4):
            matched.append(word)
            seen.add(w)

    return matched
