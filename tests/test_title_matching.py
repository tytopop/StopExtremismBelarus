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
