import json
from unittest.mock import patch

from django.contrib.auth.models import User
from django.test import RequestFactory, TestCase

from word.character.views import searchCharactersPinyin, searchCharactersPinYinV2, searchEachV2
from word.models import Character, Pronunciation, Word


class CharacterRecordingTests(TestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.author = User.objects.create_user(username="character-fixture")
        Character.objects.create(character="甲", pinyin="ka1")
        hidden = Word.objects.create(word="甲", standard_pinyin="ka1", contributor=self.author)
        self.other = Word.objects.create(
            word="乙", standard_pinyin="ka1", contributor=self.author, visibility=True
        )
        self.record(hidden, True, "hidden-word")
        self.record(self.other, False, "hidden-recording")

    def record(self, word, visible, name):
        return Pronunciation.objects.create(
            word=word, contributor=self.author, pinyin="ka1", visibility=visible,
            source=f"https://example.invalid/{name}.wav",
        )

    def query(self, view, term):
        response = view(self.factory.get("/", {"search": term}))
        self.assertEqual(response.status_code, 200, response.content)
        return json.loads(response.content)

    def check_results(self, word_id, source):
        result = self.query(searchEachV2, "甲")["characters"][0]["characters"][0]["characters"][0]
        self.assertEqual(result["word"], word_id)
        self.assertEqual(result["source"], source)
        self.assertEqual(result.get("sourceWord"), self.other.word if source else None)
        simple = self.query(searchCharactersPinYinV2, "ka1")["characters"][0]["characters"][0]["characters"]
        self.assertEqual(simple["word"], {"id": word_id} if word_id else None)
        self.assertEqual(simple["source"], {"source": source} if source else None)
        group = self.query(searchCharactersPinyin, "")["result"][0]
        self.assertEqual(group["characters"][0]["word"], word_id)
        self.assertEqual(group["source"], source)

    def test_only_public_words_and_recordings_but_allow_matching_pinyin(self):
        self.check_results(None, None)
        public = Word.objects.create(
            word="甲", standard_pinyin="ka1", contributor=self.author, visibility=True
        )
        recording = self.record(self.other, True, "homophone")
        self.check_results(public.id, recording.source)

    @patch("word.character.views.synthesis_available")
    def test_optional_synthesis_capability(self, capability):
        for value in (None, False, True):
            capability.return_value = value
            result = self.query(searchEachV2, "甲")
            if value is None:
                self.assertNotIn("synthesisAvailable", result)
            else:
                self.assertIs(result["synthesisAvailable"], value)
