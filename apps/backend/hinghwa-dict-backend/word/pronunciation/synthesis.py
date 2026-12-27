import os

from django.conf import settings


def _syllables(folder):
    """Stop at the first usable filename on a capability lookup, without decoding audio."""
    try:
        with os.scandir(os.path.join(settings.SAVED_PINYIN, folder)) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.endswith(".mp3"):
                    continue
                try:
                    if entry.is_file(follow_symlinks=False) and entry.stat().st_size:
                        yield entry.name[:-4]
                except OSError:
                    continue
    except OSError:
        return


def synthesis_available():
    # Upstream deployments have no standalone feature policy or capability field.
    site = getattr(settings, "SITE_CONFIG", None)
    if site is None:
        return None
    return site.get("features", {}).get("pinyin") is True and (
        any(_syllables("submit")) or any(_syllables("combine"))
    )
