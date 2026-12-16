import asyncio
from types import SimpleNamespace

import bot


def test_fetch_couple_profile_photo_returns_largest_photo_bytes():
    calls = []

    class FakeFile:
        async def download_as_bytearray(self):
            return bytearray(b"profile-image")

    class FakeBot:
        async def get_user_profile_photos(self, user_id, limit):
            calls.append((user_id, limit))
            return SimpleNamespace(
                total_count=1,
                photos=[[SimpleNamespace(file_id="small"), SimpleNamespace(file_id="large")]],
            )

        async def get_file(self, file_id):
            assert file_id == "large"
            return FakeFile()

    result = asyncio.run(bot.fetch_couple_profile_photo(FakeBot(), 123))

    assert result == b"profile-image"
    assert calls == [(123, 1)]


def test_fetch_couple_profile_photo_returns_none_when_user_has_no_photo():
    class FakeBot:
        async def get_user_profile_photos(self, user_id, limit):
            return SimpleNamespace(total_count=0, photos=[])

    assert asyncio.run(bot.fetch_couple_profile_photo(FakeBot(), 123)) is None


def test_fetch_couple_profile_photo_isolates_telegram_fetch_errors():
    class FakeBot:
        async def get_user_profile_photos(self, user_id, limit):
            raise RuntimeError("Telegram profile photos unavailable")

    assert asyncio.run(bot.fetch_couple_profile_photo(FakeBot(), 123)) is None
