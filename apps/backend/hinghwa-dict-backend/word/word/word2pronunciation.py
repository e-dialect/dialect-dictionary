from ..models import Word, Pronunciation


def with_audio(recordings):
    # Match the readers' trim() check before LIMIT, including tabs and padded nulls.
    return recordings.exclude(source__regex=r"^\s*(null)?\s*$")


def recording_match(word: Word):
    """Return the public audio URL and the source word for cross-word references."""
    ipa = word.standard_ipa or ""
    recordings = with_audio(Pronunciation.objects.filter(visibility=True, ipa=ipa)).order_by("pk")
    own = recordings.filter(word=word).values_list("source", flat=True).first()
    if own or not ipa.strip():
        return own, None
    return recordings.filter(word__visibility=True).values_list("source", "word__word").first() or (None, None)


def word2pronunciation(word: Word, null=None):
    return recording_match(word)[0] or null
