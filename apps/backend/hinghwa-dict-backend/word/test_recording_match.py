from django.contrib.auth.models import User
from django.test import TestCase

from user.models import UserInfo
from word.models import Pronunciation, Word
from word.word.word2pronunciation import word2pronunciation


class RecordingMatchTests(TestCase):
    def test_only_nonempty_ipa_can_match_another_public_word(self):
        author = User.objects.create_user(username="recording-fixture")
        first, second = [Word.objects.create(word=text, contributor=author, visibility=True)
                         for text in ("合成甲", "合成乙")]
        recording = Pronunciation.objects.create(word=first, contributor=author, visibility=True,
                                                 source="https://example.invalid/one.wav", ipa="")
        self.assertEqual(word2pronunciation(first), recording.source)
        self.assertIsNone(word2pronunciation(second))
        second.standard_ipa = recording.ipa = "ka"
        recording.save()
        self.assertEqual(word2pronunciation(second), recording.source)
        second.standard_ipa = 'KA'
        self.assertIsNone(word2pronunciation(second))
        second.standard_ipa = 'ka'
        recording.visibility = False
        recording.save()
        self.assertEqual(word2pronunciation(second, "null"), "null")

    def test_cross_word_source_is_named_in_search_and_detail(self):
        author = User.objects.create_user(username="reference-fixture")
        UserInfo.objects.create(user=author, nickname="测试")
        first, second = [Word.objects.create(word=text, standard_ipa="ka",
                         contributor=author, visibility=True) for text in ("合成甲", "合成乙")]
        Pronunciation.objects.create(word=second, contributor=author, visibility=True,
                                     source=" null ", ipa="ka")
        clip = Pronunciation.objects.create(word=first, contributor=author, visibility=True,
                                            source="/api/media/reference.wav", ipa="ka")
        detail = self.client.get(f"/words/{second.pk}").json()["word"]
        self.assertEqual(detail["source"], clip.source)
        self.assertEqual(detail["sourceWord"], first.word)
        batch = self.client.put("/words", {"words": [first.pk, second.pk]},
                                content_type="application/json").json()["words"]
        self.assertNotIn("sourceWord", batch[0]["pronunciation"])
        self.assertEqual(batch[1]["pronunciation"]["sourceWord"], first.word)
        first.visibility = False
        first.save()
        detail = self.client.get(f"/words/{second.pk}").json()["word"]
        self.assertIsNone(detail["source"])
        self.assertNotIn("sourceWord", detail)
