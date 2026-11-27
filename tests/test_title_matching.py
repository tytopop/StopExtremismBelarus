import os
import sys
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.parser import normalize_title
from core.subscription_monitor import _match_entity_against_banned


def _entity(title, username=None, entity_id=123):
    return SimpleNamespace(title=title, username=username, id=entity_id)


def test_specific_title_matches():
    banned = {f"title:{normalize_title('Кусь за Беларусь')}"}
    match = _match_entity_against_banned(_entity("Кусь за Беларусь"), banned)
    assert match is not None
    assert match["type"] == "title"


def test_short_generic_title_ignored():
    banned = {"title:партизаны"}
    assert _match_entity_against_banned(_entity("Партизаны"), banned) is None


def test_username_match_has_priority_over_title():
    banned = {"some_channel", "title:кусь за беларусь"}
    match = _match_entity_against_banned(
        _entity("Кусь за Беларусь", username="Some_Channel"), banned
    )
    assert match["type"] == "username"


def test_channel_id_with_bot_api_prefix_matches():
    entity = SimpleNamespace(title="X", username=None, id=1437388631, broadcast=True)
    match = _match_entity_against_banned(entity, {"id_1001437388631"})
    assert match is not None
    assert match["type"] == "id"


def test_group_id_is_not_mistaken_for_channel_id():
    chat = SimpleNamespace(title="X", username=None, id=1437388631)
    assert _match_entity_against_banned(chat, {"id_1001437388631"}) is None
