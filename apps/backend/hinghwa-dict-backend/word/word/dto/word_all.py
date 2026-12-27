# 可用于WD0101 WD0201
import json

from user.dto.user_simple import user_simple
from ..word2pronunciation import recording_match
from ...models import Word


def word_all(word: Word) -> dict:
    related_words = [
        {"id": word.id, "word": word.word} for word in word.related_words.all()
    ]
    related_articles = [
        {"id": article.id, "title": article.title}
        for article in word.related_articles.all()
    ]
    user = word.contributor
    source, reference = recording_match(word)
    # Handle empty or malformed tags field
    try:
        if not word.tags or not word.tags.strip():
            tags_list = []
        else:
            tags_list = json.loads(word.tags.replace("'", '"'))
    except (json.JSONDecodeError, ValueError):
        tags_list = []

    response = {
        "id": word.id,
        "word": word.word,
        "definition": word.definition,
        "contributor": user_simple(user),
        "annotation": word.annotation,
        "standard_ipa": word.standard_ipa,
        "standard_pinyin": word.standard_pinyin,
        "mandarin": eval(word.mandarin) if word.mandarin else [],
        "related_words": related_words,
        "related_articles": related_articles,
        "views": word.views,
        "source": source,
        "tags": tags_list,
    }
    if reference:
        response["sourceWord"] = reference
    return response
