import unittest
from aiohttp import web

from services.v3x import V3XService


def _hash(char):
    return (char * 40)[:40]


def _feed(items):
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<rss version="2.0" xmlns:torznab="http://torznab.com/schemas/2015/feed">'
        "<channel><title>V3X</title>"
        + "".join(items)
        + "</channel></rss>"
    )


def _item(title, infohash, size=0, seeders=0, peers=0, link="https://v3x.test/download/1"):
    return (
        "<item>"
        f"<title>{title}</title>"
        f"<guid>{infohash}</guid>"
        f"<link>{link}</link>"
        f'<enclosure url="{link}" length="{size}" type="application/x-bittorrent"/>'
        f'<torznab:attr name="infohash" value="{infohash}"/>'
        f'<torznab:attr name="seeders" value="{seeders}"/>'
        f'<torznab:attr name="peers" value="{peers}"/>'
        f'<torznab:attr name="size" value="{size}"/>'
        "</item>"
    )


class FakeV3XServer:
    """Minimal HTTP server mimicking the V3X Torznab endpoint."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []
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
        params = dict(request.query)
        self.requests.append(params)
        response = self.responder(params)
        if hasattr(response, "__await__"):
            return await response
        return response


class V3XServiceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = None

    async def asyncTearDown(self):
        if self.server:
            await self.server.stop()

    async def _make_service(self, responder):
        self.server = FakeV3XServer(responder)
        await self.server.start()
        service = V3XService("v3x_test_key")
        service.base_url = self.server.url
        return service

    async def test_movie_tmdbid_then_title_fallback_and_mapping(self):
        def responder(params):
            if params.get("q") == "The Intouchables 2011":
                return web.Response(
                    content_type="application/xml",
                    text=_feed([
                        _item(
                            "Intouchables.2011.MULTI.1080p",
                            ("ABCDEF" * 6 + "ABCD").lower(),
                            size=1234567890,
                            seeders=42,
                            peers=7,
                            link="https://v3x.test/torrent/1",
                        )
                    ]),
                )
            return web.Response(content_type="application/xml", text=_feed([]))

        service = await self._make_service(responder)
        results = await service.search_movie(
            "Intouchables", "2011", tmdb_id="123", original_title="The Intouchables"
        )

        self.assertEqual(len(results), 1)
        result = results[0]
        self.assertEqual(result["source"], "v3x")
        self.assertEqual(result["name"], "Intouchables.2011.MULTI.1080p")
        self.assertEqual(result["info_hash"], ("abcdef" * 6 + "abcd"))
        self.assertEqual(result["size"], 1234567890)
        self.assertEqual(result["seeders"], 42)
        self.assertEqual(result["leechers"], 7)
        self.assertEqual(result["link"], "https://v3x.test/torrent/1")
        self.assertEqual(result["tracker_name"], "V3X")

        # TMDB ID d'abord, puis titres FR (avec et sans année) et original.
        self.assertEqual(
            [r.get("tmdbid") or r.get("q") for r in self.server.requests],
            ["123", "Intouchables 2011", "Intouchables", "The Intouchables 2011"],
        )
        self.assertEqual(self.server.requests[0]["t"], "movie")
        for request in self.server.requests:
            self.assertEqual(request["apikey"], "v3x_test_key")
            self.assertEqual(request["limit"], "100")

    async def test_series_uses_tmdbid_season_ep_and_filters_episode(self):
        def responder(params):
            return web.Response(
                content_type="application/xml",
                text=_feed([
                    _item("Ma.Serie.S02E03.FRENCH.1080p", "1" * 40, seeders=1, link="https://v3x.test/wrong"),
                    _item("Ma.Serie.S02E04.FRENCH.1080p", "2" * 40, seeders=5, peers=2, link="https://v3x.test/right"),
                ]),
            )

        service = await self._make_service(responder)
        results = await service.search_series("Ma Serie", 2, 4, tmdb_id="777", original_title="My Show")

        self.assertEqual([r["info_hash"] for r in results], ["2" * 40])
        self.assertEqual(len(self.server.requests), 1)
        request = self.server.requests[0]
        self.assertEqual(request["t"], "tvsearch")
        self.assertEqual(request["tmdbid"], "777")
        self.assertEqual(request["season"], "2")
        self.assertEqual(request["ep"], "4")
        self.assertEqual(request["apikey"], "v3x_test_key")

    async def test_series_falls_back_to_title_when_tmdbid_empty(self):
        def responder(params):
            if params.get("tmdbid"):
                return web.Response(content_type="application/xml", text=_feed([]))
            return web.Response(
                content_type="application/xml",
                text=_feed([
                    _item("Ma.Serie.S01E01.FRENCH.1080p", "3" * 40, size=30, seeders=3, peers=1),
                ]),
            )

        service = await self._make_service(responder)
        results = await service.search_series("Ma Serie", 1, 1, tmdb_id="888")

        self.assertEqual(len(results), 1)
        self.assertEqual(self.server.requests[0]["tmdbid"], "888")
        self.assertEqual(self.server.requests[1]["q"], "Ma Serie")
        self.assertEqual(self.server.requests[1]["season"], "1")
        self.assertEqual(self.server.requests[1]["ep"], "1")
        self.assertEqual(self.server.requests[1]["t"], "tvsearch")

    async def test_http_error_and_invalid_xml_return_empty(self):
        async def responder_error(params):
            return web.Response(status=500, text="boom")

        service = await self._make_service(responder_error)
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])

        await self.server.stop()
        self.server = None

        async def responder_invalid(params):
            return web.Response(status=200, text="not xml", content_type="application/xml")

        service = await self._make_service(responder_invalid)
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])

    async def test_missing_apikey_makes_no_request(self):
        service = V3XService("")
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])
        self.assertEqual(await service.search_movie("x", "2020"), [])
        self.assertEqual(await service.search_series("x", 1, 1), [])

    async def test_guid_fallback_and_magneturl(self):
        xml = _feed([
            "<item><title>Fallback.Release</title>"
            f"<guid>{_hash('A')}</guid>"
            '<torznab:attr name="magneturl" value="magnet:?xt=urn:btih:' + _hash("a") + '"/>'
            "</item>"
        ])

        def responder(params):
            return web.Response(content_type="application/xml", text=xml)

        service = await self._make_service(responder)
        results = await service.search({"t": "search", "q": "fallback"})

        self.assertEqual(len(results), 1)
        self.assertEqual(results[0]["info_hash"], _hash("a"))
        self.assertEqual(results[0]["link"], "magnet:?xt=urn:btih:" + _hash("a"))
        self.assertEqual(results[0]["magnet"], "magnet:?xt=urn:btih:" + _hash("a"))


if __name__ == "__main__":
    unittest.main()
