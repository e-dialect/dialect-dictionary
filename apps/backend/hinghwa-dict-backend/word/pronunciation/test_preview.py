"""Synthetic regression fixtures for public word recording previews."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, override_settings

from user.models import User, UserInfo
from utils.token import generate_token
from word.models import Pronunciation, Word


@override_settings(SITE_CONFIG={"features": {"pinyin": False}})
class RecordingPreviewTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.author = User.objects.create_user("synthetic-preview")
        UserInfo.objects.create(user=cls.author, nickname="合成测试")
        cls.word = Word.objects.create(
            word="合成词", contributor=cls.author, visibility=True
        )

    def record(self, source, visible=True):
        return Pronunciation.objects.create(
            word=self.word, contributor=self.author, source=source, visibility=visible
        )

    def lookup(self, **params):
        response = self.client.get("/pronunciation", {"word": self.word.pk, **params})
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_preview_requires_word(self):
        self.assertEqual(self.client.get("/pronunciation", {"preview": 1}).status_code, 400)

    def test_order_and_nested_result_match_the_unmodified_list_and_pages(self):
        self.record("/api/media/hidden.wav", visible=False)
        rows = [self.record(source) for source in (
            "", " \t\n", "null", " null ", "/api/media/first.wav",
            "/api/media/last.wav", "  ",
        )]
        listing = self.lookup()
        items = listing["pronunciation"]
        self.assertEqual(listing["total"], len(rows))
        self.assertEqual([item["pronunciation"]["id"] for item in items],
                         [row.pk for row in rows])
        self.assertEqual(items[4]["contributor"]["nickname"], "合成测试")
        self.assertEqual(self.lookup(preview=0), listing)
        page = self.lookup(order=1, page=2, pageSize=2)
        self.assertEqual(page["total"], len(rows))
        self.assertEqual(page["pronunciation"], items[::-1][2:4])
        for order, expected in ((0, items[4]), (1, items[5])):
            with self.subTest(order=order):
                result = self.lookup(preview=1, order=order)
                self.assertEqual(result["pronunciation"], [expected])
                self.assertEqual(result["total"], len(rows))
                self.assertIs(result["synthesisAvailable"], False)

    @patch("word.pronunciation.views.token_check", return_value=True)
    def test_preview_is_public_even_with_moderator_access(self, token_check):
        self.record("/api/media/private.wav", visible=False)
        public = self.record("/api/media/public.wav")
        self.client.defaults["HTTP_TOKEN"] = "synthetic"
        self.assertEqual(self.lookup()["total"], 2)
        token_check.assert_called()
        preview = self.lookup(preview=1)
        self.assertEqual(preview["total"], 1)
        self.assertEqual([item["pronunciation"]["id"] for item in preview["pronunciation"]],
                         [public.pk])
        Word.objects.filter(pk=self.word.pk).update(visibility=False)
        hidden = self.lookup(preview=1)
        self.assertEqual(hidden["total"], 0)
        self.assertEqual(hidden["pronunciation"], [])

    def test_withdrawn_word_hides_recording_metadata_until_republished(self):
        recording = self.record("/api/media/withdrawn.wav")
        detail = f"/pronunciation/{recording.pk}"
        Word.objects.filter(pk=self.word.pk).update(visibility=False)
        for params in ({}, {"page": 1, "pageSize": 10}, {"preview": 1}):
            with self.subTest(params=params):
                result = self.lookup(**params)
                self.assertEqual(result["total"], 0)
                self.assertEqual(result["pronunciation"], [])
        self.assertEqual(self.client.get(detail).status_code, 403)
        recording.refresh_from_db()
        self.assertEqual(recording.views, 0)

        moderator = User.objects.create_superuser("synthetic-moderator", password=None)
        token = generate_token(moderator)
        self.assertEqual(self.client.get(detail, HTTP_TOKEN=token).status_code, 200)
        Word.objects.filter(pk=self.word.pk).update(visibility=True)
        self.assertEqual(self.lookup()["total"], 1)
        self.assertEqual(self.client.get(detail).status_code, 200)

    def test_recording_and_word_permissions_are_checked_independently(self):
        speaker = User.objects.create_user("synthetic-speaker")
        UserInfo.objects.create(user=speaker, nickname="合成录音者")
        recording = Pronunciation.objects.create(
            word=self.word, contributor=speaker, source="/api/media/clip.wav", visibility=False
        )
        detail = f"/pronunciation/{recording.pk}"
        speaker_token = generate_token(speaker)
        author_token = generate_token(self.author)
        self.assertEqual(self.client.get(detail, HTTP_TOKEN=speaker_token).status_code, 200)
        self.assertEqual(self.client.get(detail, HTTP_TOKEN=author_token).status_code, 403)
        Word.objects.filter(pk=self.word.pk).update(visibility=False)
        Pronunciation.objects.filter(pk=recording.pk).update(visibility=True)
        self.assertEqual(self.client.get(detail, HTTP_TOKEN=speaker_token).status_code, 403)
        self.assertEqual(self.client.get(detail, HTTP_TOKEN=author_token).status_code, 200)

    def test_empty_and_unplayable_sources_keep_synthesis_capability(self):
        with TemporaryDirectory() as directory, override_settings(
            SITE_CONFIG={"features": {"pinyin": True}}, SAVED_PINYIN=directory
        ):
            library = Path(directory) / "submit"
            library.mkdir()
            (library / "ma1.mp3").write_bytes(b"synthetic capability marker")
            for count, source in enumerate((None, "", "null", "   ")):
                if source is not None:
                    self.record(source)
                result = self.lookup(preview=1)
                self.assertEqual(result["pronunciation"], [])
                self.assertEqual(result["total"], count)
                self.assertIs(result["synthesisAvailable"], True)

    def test_dense_word_uses_the_same_query_count_as_one_recording(self):
        self.record("/api/media/first.wav")
        def query_count():
            statements = []
            def collect(execute, sql, params, many, context):
                statements.append(sql)
                return execute(sql, params, many, context)
            with connection.execute_wrapper(collect):
                result = self.lookup(preview=1)
            self.assertTrue(any("LIMIT 1" in sql.upper() for sql in statements))
            return result, len(statements)

        expected, count = query_count()
        self.assertEqual(len(expected["pronunciation"]), 1)
        Pronunciation.objects.bulk_create([
            Pronunciation(word=self.word, contributor=self.author, visibility=True,
                          source=f"/api/media/synthetic-{index}.wav")
            for index in range(256)
        ])
        result, dense_count = query_count()
        self.assertEqual(dense_count, count)
        self.assertEqual(result["total"], 257)
        self.assertEqual(result["pronunciation"], expected["pronunciation"])

    def test_late_clip_after_blank_pages_and_a_private_recording(self):
        sources = ["", " ", "null", " \t ", " null "] * 12
        sources += ["private.wav", "/api/media/voice.wav"] + ["/api/media/other.wav"] * 179
        Pronunciation.objects.bulk_create([
            Pronunciation(word=self.word, contributor=self.author, source=source,
                          ipa="na1", pinyin="na1", visibility=source != "private.wav")
            for source in sources
        ])
        listing = self.lookup()
        preview = self.lookup(preview=1)
        self.assertEqual(preview["total"], 240)
        self.assertEqual(preview["pronunciation"], listing["pronunciation"][60:61])
        self.assertEqual(preview["pronunciation"][0]["pronunciation"]["source"],
                         "/api/media/voice.wav")
        self.assertEqual(self.lookup(page=7, pageSize=10)["pronunciation"],
                         listing["pronunciation"][60:70])
        self.assertNotIn("private.wav", str(listing))
        self.assertNotIn("private.wav", str(preview))
