"""Standalone synthesis uses only temporary local media and digital silence."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.test import TestCase, override_settings
from pydub import AudioSegment

from user.models import User, UserInfo
from word.models import Pronunciation, Word


class SynthesisTests(TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        config = override_settings(
            SAVED_PINYIN=str(self.root / "audio"),
            MEDIA_ROOT=str(self.root / "media"),
            FILE_STORAGE="local",
            PUBLIC_API_BASE="http://localhost/api",
            SITE_CONFIG={"features": {"pinyin": True}},
        )
        config.enable()
        self.addCleanup(config.disable)
        user = User.objects.create_user("synthetic-reader")
        UserInfo.objects.create(user=user, nickname="合成测试")
        self.word = Word.objects.create(word="合成词", contributor=user, visibility=True)
        for visible in (True, False):
            Pronunciation.objects.create(
                word=self.word, contributor=user, visibility=visible,
                source=f"/api/media/synthetic-{visible}.wav",
            )

    def lookup(self):
        response = self.client.get("/pronunciation", {"word": self.word.pk})
        self.assertEqual(response.status_code, 200)
        data = response.json()
        self.assertEqual(data["total"], 1)
        self.assertEqual(data["pronunciation"][0]["pronunciation"]["source"],
                         "/api/media/synthetic-True.wav")
        return data

    def combine(self):
        return self.client.get("/pronunciation/combine", {"pinyins": "ma1"})

    def test_disabled_with_library_preserves_recordings_and_legacy_response(self):
        folder = self.root / "audio/submit"
        folder.mkdir(parents=True)
        (folder / "ma1.mp3").write_bytes(b"fixture")
        with override_settings(SITE_CONFIG={"features": {"pinyin": False}}):
            self.assertIs(self.lookup()["synthesisAvailable"], False)
            result = self.combine()
            self.assertEqual(result.status_code, 404)
            self.assertEqual(result.json(), {"msg": "本站未开启合成参考。"})
        with override_settings(SITE_CONFIG=None):
            self.assertNotIn("synthesisAvailable", self.lookup())
        self.assertNotIn("synthesisAvailable", self.client.get("/pronunciation").json())

    def test_missing_and_empty_library_do_not_attempt_synthesis(self):
        with patch("word.pronunciation.views.MergeAudio") as merge:
            self.assertIs(self.lookup()["synthesisAvailable"], False)
            result = self.combine()
            self.assertEqual(result.status_code, 503)
            self.assertEqual(result.json(), {"msg": "合成参考暂不可用。"})
            folder = self.root / "audio/submit"
            folder.mkdir(parents=True)
            (folder / "ma1.mp3").touch()
            (folder / "ma2.mp3").mkdir()
            self.assertIs(self.lookup()["synthesisAvailable"], False)
            self.assertEqual(self.combine().status_code, 503)
            merge.assert_not_called()

    def test_each_library_alone_can_generate_and_serve_silence(self):
        for name in ("combine", "submit"):
            with self.subTest(library=name):
                folder = self.root / "audio" / name
                folder.mkdir(parents=True)
                clip = folder / "ma1.mp3"
                AudioSegment.silent(duration=80).export(str(clip), format="mp3").close()
                self.assertIs(self.lookup()["synthesisAvailable"], True)
                result = self.combine()
                self.assertEqual(result.status_code, 200)
                url = result.json()["url"]
                self.assertTrue(url.startswith("http://localhost/api/media/files/audio/public/"))
                response = self.client.get(url.removeprefix("http://localhost/api"))
                self.assertEqual(response.status_code, 200)
                self.assertTrue(b"".join(response.streaming_content))
                clip.unlink()
                folder.rmdir()
                self.assertIs(self.lookup()["synthesisAvailable"], False)

    def test_merge_errors_do_not_expose_paths(self):
        folder = self.root / "audio/submit"
        folder.mkdir(parents=True)
        (folder / "ma1.mp3").write_bytes(b"fixture")
        with patch("word.pronunciation.views.MergeAudio", return_value=str(folder)):
            result = self.combine()
        self.assertEqual(result.status_code, 503)
        self.assertEqual(result.json(), {"msg": "合成参考暂不可用。"})
