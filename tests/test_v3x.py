import asyncio
import unittest
from aiohttp import web

from services.v3x import V3XService


def _hash(char):
    return (char * 40)[:40]


class FakeV3XServer:
    """Minimal HTTP server mimicking the V3X search endpoint."""

    def __init__(self, responder):
        self.responder = responder
        self.requests = []
        self.runner = None
        self.url = None

    async def start(self):
        app = web.Application()
        app.router.add_get("/search", self._handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        site = web.TCPSite(self.runner, "127.0.0.1", 0)
        await site.start()
        port = site._server.sockets[0].getsockname()[1]
        self.url = f"http://127.0.0.1:{port}/search"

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
            if params["q"] == "The Intouchables 2011":
                return web.json_response({"results": [{
                    "title": "Intouchables.2011.MULTI.1080p",
                    "infohash": "ABCDEF" * 6 + "ABCD",
                    "size": "1234567890",
                    "seeders": "42",
                    "leechers": "7",
                    "download": "https://v3x.test/torrent/1",
                }]})
            return web.json_response({"results": []})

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

        # TMDB ID d'abord, puis le titre FR (avec et sans année) et le titre original.
        self.assertEqual(
            [r["q"] if "q" in r else f"tmdbid={r['tmdbid']}" for r in self.server.requests],
            ["tmdbid=123", "Intouchables 2011", "Intouchables", "The Intouchables 2011"],
        )
        for request in self.server.requests:
            self.assertEqual(request["apikey"], "v3x_test_key")
            self.assertEqual(request["limit"], "100")

    async def test_series_uses_tmdbid_season_ep_and_filters_episode(self):
        def responder(params):
            return web.json_response({"results": [
                {"title": "Ma.Serie.S02E03.FRENCH.1080p", "infohash": "1" * 40, "size": 10, "seeders": 1, "leechers": 0, "download": "https://v3x.test/wrong"},
                {"title": "Ma.Serie.S02E04.FRENCH.1080p", "infohash": "2" * 40, "size": 20, "seeders": 5, "leechers": 2, "download": "https://v3x.test/right"},
            ]})

        service = await self._make_service(responder)
        results = await service.search_series("Ma Serie", 2, 4, tmdb_id="777", original_title="My Show")

        self.assertEqual([r["info_hash"] for r in results], ["2" * 40])
        self.assertEqual(len(self.server.requests), 1)
        request = self.server.requests[0]
        self.assertEqual(request["tmdbid"], "777")
        self.assertEqual(request["season"], "2")
        self.assertEqual(request["ep"], "4")
        self.assertEqual(request["apikey"], "v3x_test_key")

    async def test_series_falls_back_to_title_when_tmdbid_empty(self):
        def responder(params):
            if params.get("tmdbid"):
                return web.json_response({"results": []})
            return web.json_response({"results": [
                {"title": "Ma.Serie.S01E01.FRENCH.1080p", "infohash": "3" * 40, "size": 30, "seeders": 3, "leechers": 1, "download": "https://v3x.test/1"},
            ]})

        service = await self._make_service(responder)
        results = await service.search_series("Ma Serie", 1, 1, tmdb_id="888")

        self.assertEqual(len(results), 1)
        self.assertEqual(self.server.requests[0]["tmdbid"], "888")
        self.assertEqual(self.server.requests[1]["q"], "Ma Serie")
        self.assertEqual(self.server.requests[1]["season"], "1")
        self.assertEqual(self.server.requests[1]["ep"], "1")

    async def test_http_error_and_invalid_json_return_empty(self):
        async def responder_error(params):
            return web.Response(status=500, text="boom")

        service = await self._make_service(responder_error)
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])

        await self.server.stop()
        self.server = None

        async def responder_invalid(params):
            return web.Response(status=200, text="not json", content_type="application/json")

        service = await self._make_service(responder_invalid)
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])

    async def test_missing_apikey_makes_no_request(self):
        service = V3XService("")
        self.assertEqual(await service.search({"t": "movie", "q": "x"}), [])
        self.assertEqual(await service.search_movie("x", "2020"), [])


if __name__ == "__main__":
    unittest.main()
