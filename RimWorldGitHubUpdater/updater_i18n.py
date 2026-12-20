"""Application language and the English UI message catalog."""
import json
import os
from functools import cache
from pathlib import Path

LANGUAGES = (("ko", "한국어"), ("en", "English"))
PREFERENCE = "language.txt"
LANGUAGE_ENV = "RIMWORLD_UPDATER_LANGUAGE"
_language = "ko"


def get_language():
    return _language


def read_language(settings_folder):
    try:
        with (settings_folder / PREFERENCE).open("r", encoding="utf-8") as file:
            saved = file.read(16).strip()
    except (OSError, UnicodeError):
        return "ko"
    return "en" if saved == "en" else "ko"


def use_language(language):
    global _language
    if language not in ("ko", "en"):
        raise ValueError(language)
    _language = language
    os.environ[LANGUAGE_ENV] = language


@cache
def english_messages():
    file = Path(__file__).with_name("messages_en.json")
    with file.open(encoding="utf-8") as source:
        return json.load(source)


def tr(message, *values):
    text = english_messages().get(message, message) if _language == "en" else message
    return text.format(*values) if values else text


def release_text(label):
    """Localize updater-generated release names without changing saved metadata."""
    if not isinstance(label, str):
        return str(label or "")
    if _language == "ko":
        return label
    for prefix in ("기본 브랜치", "브랜치", "정식 릴리스", "태그"):
        if label.startswith(prefix + " "):
            return tr(prefix) + label[len(prefix):]
    return tr(label) if label in {"저장소 ZIP", "정식 릴리스", "브라우저 다운로드"} else label


def share_text(label):
    if _language == "en" and label.startswith("공유 링크 일부 만료·삭제 (") and label.endswith(")"):
        return tr("공유 링크 일부 만료·삭제 ({0})", label.split("(", 1)[1][:-1])
    return tr(label)


def tx(ko, en, *args):
    text = en if get_language() == "en" else ko
    return text.format(*args) if args else text
