import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.parser import extract_telegram_resources


def test_tme_link_variants():
    text = """
    https://t.me/alpha_channel
    t.me/beta_channel;
    https:/t.me/gamma_channel,
    https://t.me/s/delta_channel
    https://t.me/epsilon_channel/123
    https://telegram.me/zeta_channel
    """
    res = extract_telegram_resources(text)
    expected = {
        "alpha_channel", "beta_channel", "gamma_channel",
        "delta_channel", "epsilon_channel", "zeta_channel",
    }
    assert expected <= res


def test_tme_service_paths_ignored():
    res = extract_telegram_resources(
        "https://t.me/joinchat/AAAAAEabc https://t.me/+AbCdEf https://t.me/share/url"
    )
    assert not res & {"joinchat", "s", "share"}


def test_at_usernames_anywhere_and_tg_prefix():
    text = (
        "Telegram-канал t.me/revbelorg, @revolutiontalk, @FEG2019;"
        " Чат-бот (@strana_official_bot); tg@free_vtb и идентификатор (ID) 1234567890"
    )
    res = extract_telegram_resources(text)
    assert {"revolutiontalk", "feg2019", "strana_official_bot", "free_vtb"} <= res
    assert "id_1234567890" in res


def test_no_email_or_foreign_link_mentions():
    text = "почта user@mail.ru, https://www.tiktok.com/@free_vtb, https://youtube.com/@belarusexpertise"
    res = extract_telegram_resources(text)
    assert not res & {"mail", "free_vtb", "belarusexpertise"}


def test_quoted_titles_not_treated_as_usernames():
    res = extract_telegram_resources('Telegram-канал "Народный канал" признан экстремистским')
    assert "народный_канал" not in res


def test_channel_titles_collected_next_to_telegram():
    text = (
        'Telegram-канал с названием "Кусь за Беларусь"\n'
        'Кавычки "Совсем другой текст" без мессенджера'
    )
    res = extract_telegram_resources(text)
    assert "title:кусь за беларусь" in res
    assert "title:совсем другой текст" not in res


def test_title_stopwords_skipped():
    res = extract_telegram_resources('Telegram-канал "в мессенджере" и "Telegram"')
    assert not any(r.startswith("title:") for r in res)


def test_other_platform_handles_not_added():
    text = (
        'Telegram-канал "Кусь за Беларусь"; '
        'Аккаунт социальной сети "Instagram" @insta_handle'
    )
    res = extract_telegram_resources(text)
    assert "insta_handle" not in res


def test_post_number_is_not_channel_id():
    text = 'пост из Telegram-канала "Белсат", идентификатор https://t.me/belsat/111040'
    res = extract_telegram_resources(text)
    assert "id_111040" not in res


def _row(first, second, third=""):
    return "|" + first.ljust(24) + "|" + second.ljust(60) + "|" + third.ljust(28) + "|"


def test_table_cells_are_rebuilt_from_wrapped_rows():
    lines = [
        _row("Информационная продукция", 'Telegram-канал с названием "Кусь за', "Решение суда"),
        _row("", 'Беларусь", имеющий идентификатор', "от 1 января 2021"),
        _row("", "https://t.me/kus_za_belarus и идентификатор (ID)", "года."),
        _row("", "1001437388631.", "Подлежит"),
    ] + [_row("", "", "исполнению") for _ in range(8)]
    res = extract_telegram_resources("\n".join(lines))
    assert "kus_za_belarus" in res
    assert "id_1001437388631" in res
    assert "title:кусь за беларусь" in res


def test_cyrillic_lookalike_telegram_word():
    text = 'Тelegram-чат с названием "Ольшанка", имеющий идентификатор @olshanka_chat'
    res = extract_telegram_resources(text)
    assert "olshanka_chat" in res
    assert "title:ольшанка" in res
