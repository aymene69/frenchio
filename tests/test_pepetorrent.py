import unittest
from aiohttp import web

from services.pepetorrent import PepetorrentService


XML_MOVIE = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0"
     xmlns:torznab="http://torznab.com/schemas/2015/feed"
     xmlns:newznab="http://www.newznab.com/DT/2010/11/attrs">
  <channel>
    <item>
      <title>Film.2020.MULTI.1080p</title>
      <guid isPermaLink="false">guid-1</guid>
      <link>https://pepe.test/details/1</link>
      <enclosure url="https://pepe.test/download/1.torrent" length="1500" type="application/x-bittorrent"/>
      <torznab:attr name="infohash" value="ABCDEF0123456789ABCDEF0123456789ABCDEF01"/>
      <torznab:attr name="seeders" value="42"/>
      <torznab:attr name="peers" value="3"/>
      <torznab:attr name="size" value="1234567"/>
      <newznab:attr name="downloadvolumefactor" value="0"/>
    </item>
    <item>
      <title>Magnet.Only.2020.720p</title>
      <link>magnet:?xt=urn:btih:1111111111111111111111111111111111111111&amp;dn=test</link>
      <guid isPermaLink="false">guid-2</guid>
    </item>
    <item>
      <title>No.Hash.Item</title>
      <link>https://pepe.test/details/3</link>
    </item>
    <item>
      <title>Magnet.Attr.Only</title>
      <torznab:attr name="magneturl" value="magnet:?xt=urn:btih:2222222222222222222222222222222222222222"/>
      <enclosure url="https://pepe.test/download/4.torrent" length="999"/>
      <torznab:attr name="seeders" value="9"/>
    </item>
  </channel>
</rss>
"""

XML_SERIES = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">
  <channel>
    <item>
      <title>Show.S02E03.FRENCH.1080p</title>
      <torznab:attr name="infohash" value="3333333333333333333333333333333333333333"/>
      <enclosure url="https://pepe.test/download/wrong.torrent" length="100"/>
    </item>
    <item>
      <title>Show.S02E04.FRENCH.1080p</title>
      <torznab:attr name="infohash" value="4444444444444444444444444444444444444444"/>
      <enclosure url="https://pepe.test/download/right.torrent" length="200"/>
    </item>
  </channel>
</rss>
"""


class FakePepetorrentServer:
    def __init__(self, responder):
        self.responder = responder
        self.requests = []
        self.headers = []
        self.runner = None
        self.url = None

    async def start(self):
        app = web.Application()
        app.router.add_get("/torznab", self._handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/torznab"

    async def stop(self):
        if self.runner:
            await self.runner.cleanup()

    async def _handle(self, request):
        self.requests.append(dict(request.query))
        self.headers.append(dict(request.headers))
        response = self.responder(request)
        if hasattr(response, "__await__"):
            return await response
        return response


class PepetorrentServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = None

    async def asyncTearDown(self):
        if self.server:
            await self.server.stop()

    async def _make_service(self, responder):
        self.server = FakePepetorrentServer(responder)
        await self.server.start()
        service = PepetorrentService("pt_test_key")
        service.base_url = self.server.url
        return service

    async def test_parse_xml_fields_and_request_auth_header(self):
        async def responder(request):
            return web.Response(text=XML_MOVIE, content_type="application/xml")

        service = await self._make_service(responder)
        results = await service.search({"t": "movie", "q": "Film 2020"})

        self.assertEqual(len(results), 3)
        first = results[0]
        self.assertEqual(first["source"], "pepetorrent")
        self.assertEqual(first["name"], "Film.2020.MULTI.1080p")
        self.assertEqual(first["info_hash"], "abcdef0123456789abcdef0123456789abcdef01")
        self.assertEqual(first["size"], 1234567)  # attribut Torznab prioritaire
        self.assertEqual(first["seeders"], 42)
        self.assertEqual(first["leechers"], 3)
        self.assertEqual(first["link"], "https://pepe.test/download/1.torrent")
        self.assertEqual(first["tracker_name"], "Pepetorrent")

        second = results[1]
        self.assertEqual(second["info_hash"], "1" * 40)
        self.assertIsNone(second["magnet"])
        self.assertEqual(second["link"], "magnet:?xt=urn:btih:" + "1" * 40 + "&dn=test")

        third = results[2]
        self.assertEqual(third["info_hash"], "2" * 40)
        self.assertEqual(third["size"], 999)
        self.assertEqual(third["magnet"], "magnet:?xt=urn:btih:" + "2" * 40)

        self.assertEqual(self.server.headers[0].get("X-API-KEY"), "pt_test_key")
        request = self.server.requests[0]
        self.assertEqual(request["t"], "movie")
        self.assertEqual(request["q"], "Film 2020")
        self.assertEqual(request["limit"], "100")
        self.assertNotIn("apikey", request)

    async def test_movie_title_fallback(self):
        def responder(request):
            if request.query.get("q") == "Original Film 2020":
                return web.Response(text=XML_MOVIE, content_type="application/xml")
            return web.Response(text='<rss><channel></channel></rss>', content_type="application/xml")

        service = await self._make_service(responder)
        results = await service.search_movie("Film FR", "2020", original_title="Original Film")

        self.assertEqual(len(results), 3)
        self.assertEqual(
            [r["q"] for r in self.server.requests],
            ["Film FR 2020", "Film FR", "Original Film 2020"],
        )

    async def test_series_sends_season_ep_and_filters_episode(self):
        def responder(request):
            return web.Response(text=XML_SERIES, content_type="application/xml")

        service = await self._make_service(responder)
        results = await service.search_series("Show", 2, 4)

        self.assertEqual([r["info_hash"] for r in results], ["4" * 40])
        request = self.server.requests[0]
        self.assertEqual(request["t"], "tvsearch")
        self.assertEqual(request["q"], "Show")
        self.assertEqual(request["season"], "2")
        self.assertEqual(request["ep"], "4")
        self.assertEqual(self.server.headers[0].get("X-API-KEY"), "pt_test_key")

    async def test_http_error_invalid_xml_and_missing_key(self):
        def responder_error(request):
            return web.Response(status=500, text="unauthorized")

        service = await self._make_service(responder_error)
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])

        await self.server.stop()
        self.server = None

        def responder_invalid(request):
            return web.Response(text="<rss><channel><item>", content_type="application/xml")

        service = await self._make_service(responder_invalid)
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])

        empty = PepetorrentService("")
        self.assertEqual(await empty.search({"t": "movie", "q": "x"}), [])


if __name__ == "__main__":
    unittest.main()
