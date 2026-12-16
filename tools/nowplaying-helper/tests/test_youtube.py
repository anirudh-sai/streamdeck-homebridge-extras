"""YouTube covers: the screen picked from iSponsorBlockTV's config, the lounge's event stream,
the title check, and when the cover goes up or comes down. No network: a fake session."""

import asyncio
import json
import tempfile
import types
import unittest
from pathlib import Path

from _load import nph

TITLE = "Toyota Innova Hycross E85 facelift Drive Impressions | Gagan Choudhary"


class _Resp:
    def __init__(self, status, body=b"", ctype="image/jpeg"):
        self.status, self.body, self.content_type = status, body, ctype

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return json.loads(self.body)

    async def read(self):
        return self.body


class FakeSession:
    """oEmbed titles and thumbnails by video id; records every URL asked for."""

    def __init__(self, titles, thumbs):
        self.titles, self.thumbs, self.asked = titles, thumbs, []

    def get(self, url, params=None, **_):
        self.asked.append(url)
        if url.endswith("/oembed"):
            vid = params["url"].rsplit("=", 1)[1]
            t = self.titles.get(vid)
            return _Resp(200, json.dumps({"title": t}).encode()) if t else _Resp(401)
        vid, name = url.split("/vi/")[1].split("/")
        data = self.thumbs.get((vid, name.removesuffix(".jpg")))
        return _Resp(200, data) if data else _Resp(404)


def state_playing(title, app=nph.YOUTUBE_APP):
    st = nph.NowPlaying()
    st.atv = object()
    st.app_id = app
    st.playing = types.SimpleNamespace(title=title)
    return st


class Screen(unittest.TestCase):
    def test_pick(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            self.assertIsNone(nph.youtube_screen(str(path), None))
            path.write_text(json.dumps({"devices": [{"name": "Apple TV", "screen_id": "s1"}]}))
            self.assertEqual(nph.youtube_screen(str(path), None), ("Apple TV", "s1"))
            path.write_text(json.dumps({"devices": [{"name": "Apple TV", "screen_id": "s1"}, {"name": "TV", "screen_id": "s2"}]}))
            self.assertIsNone(nph.youtube_screen(str(path), None))
            self.assertEqual(nph.youtube_screen(str(path), "TV"), ("TV", "s2"))
            self.assertIsNone(nph.youtube_screen(str(path), "Bedroom"))
            path.write_text("{")
            self.assertIsNone(nph.youtube_screen(str(path), "TV"))

    def test_own_remote_id(self):
        yt = nph.YouTubeCovers(nph.NowPlaying(), "Apple TV", "screen-1")
        self.assertNotEqual(yt.device_id, "screen-1")
        self.assertEqual(yt.device_id, nph.YouTubeCovers(nph.NowPlaying(), "Apple TV", "screen-1").device_id)


class Parsing(unittest.TestCase):
    def test_title(self):
        self.assertTrue(nph.same_title(TITLE, TITLE.upper()))
        self.assertTrue(nph.same_title(TITLE, "  " + TITLE.replace(" ", "  ")))
        self.assertTrue(nph.same_title(TITLE, TITLE[:30]))  # cut short by the Apple TV
        self.assertFalse(nph.same_title(TITLE, "Toyota"))
        self.assertFalse(nph.same_title(TITLE, "Some advert"))
        self.assertFalse(nph.same_title(TITLE, None))
        self.assertFalse(nph.same_title("", ""))

    def test_events(self):
        a = json.dumps([[0, ["c", "SID1", "", 8]], [1, ["S", "GS1"]]])
        b = json.dumps([[2, ["nowPlaying", {"videoId": "gtY8mlxX2kg"}]]], indent=1)  # over several lines
        text = f"{len(a) + 1}\n{a}\n{len(b) + 1}\n{b}\n"

        async def collect():
            return [e async for e in nph.lounge_events(nph._as_lines(text))]

        got = asyncio.run(collect())
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0][1], [1, ["S", "GS1"]])
        self.assertEqual(got[1][0][1][1]["videoId"], "gtY8mlxX2kg")


class Covers(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.session = FakeSession({"gtY8mlxX2kg": TITLE, "noembed0000": None},
                                   {("gtY8mlxX2kg", "maxresdefault"): b"B" * 5000, ("other000000", "mqdefault"): b"m" * 2000})
        self.st = state_playing(TITLE)
        self.yt = nph.YouTubeCovers(self.st, "Apple TV", "screen-1")
        self.st.youtube = self.yt

    async def test_cover_from_now_playing(self):
        await self.yt._events(self.session, [[0, ["c", "SID"]], [1, ["S", "GS"]],
                                             [2, ["loungeStatus", {"devices": json.dumps([{"type": "LOUNGE_SCREEN", "name": "TV"}, {"type": "REMOTE_CONTROL", "name": "iSponsorBlockTV"}])}]],
                                             [3, ["nowPlaying", {"videoId": "gtY8mlxX2kg"}]]])
        self.assertEqual((self.yt.sid, self.yt.gsession, self.yt.aid), ("SID", "GS", 3))
        self.assertEqual(self.yt.remotes, ["iSponsorBlockTV"])
        self.assertEqual(self.st.artwork_id, "yt-gtY8mlxX2kg")
        self.assertEqual(self.st.artwork, (b"B" * 5000, "image/jpeg"))
        self.assertTrue(self.st.cover_changed.is_set())
        # Fetched once per video.
        asked = len(self.session.asked)
        await self.yt._video(self.session, "gtY8mlxX2kg")
        self.assertEqual(len(self.session.asked), asked)

    async def test_title_must_match(self):
        self.st.playing.title = "An advert"
        await self.yt._video(self.session, "gtY8mlxX2kg")
        self.assertIsNone(self.st.artwork_id)
        self.st.playing.title = TITLE  # the ad ends
        self.yt.fill()
        self.assertEqual(self.st.artwork_id, "yt-gtY8mlxX2kg")
        self.st.playing.title = "Next video"  # a new video, its id not known yet: no old cover
        self.yt.fill()
        self.assertIsNone(self.st.artwork)
        self.assertIsNone(self.st.artwork_id)

    async def test_apps_own_cover_wins(self):
        self.st.artwork, self.st.artwork_id = (b"own", "image/png"), "abc123"
        await self.yt._video(self.session, "gtY8mlxX2kg")
        self.assertEqual(self.st.artwork_id, "abc123")

    async def test_only_in_youtube(self):
        await self.yt._video(self.session, "gtY8mlxX2kg")
        self.st.app_id = "com.apple.TVMusic"
        self.yt.fill()
        self.assertIsNone(self.st.artwork_id)

    async def test_no_title_or_thumbnail(self):
        await self.yt._video(self.session, "noembed0000")
        await self.yt._video(self.session, "other000000")  # thumbnail but no title
        self.assertIsNone(self.st.artwork_id)
        self.assertIsNone(self.yt.covers["noembed0000"])
        await self.yt._video(self.session, "not an id")
        self.assertEqual(self.yt.video_id, "other000000")

    async def test_fallback_thumbnail(self):
        self.session.titles["other000000"] = "Other"
        self.st.playing.title = "Other video"
        await self.yt._video(self.session, "other000000")
        self.assertIsNone(self.st.artwork_id)  # "Other" is not "Other video"
        self.st.playing.title = "other"
        self.yt.fill()
        self.assertEqual(self.st.artwork, (b"m" * 2000, "image/jpeg"))


if __name__ == "__main__":
    unittest.main()
