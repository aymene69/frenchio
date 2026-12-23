import aiohttp
import logging
from utils import check_season_episode


def _to_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


class V3XService:
    """Client for the V3X indexer API (JSON)."""

    BASE_URL = "https://api.v3x.club/indexer/search"

    def __init__(self, apikey):
        self.apikey = (apikey or "").strip()
        self.base_url = self.BASE_URL

    async def search(self, params):
        if not self.apikey:
            return []

        query = {k: v for k, v in params.items() if v is not None and v != ""}
        query["apikey"] = self.apikey
        query.setdefault("limit", 100)

        log_q = query.get("tmdbid") or query.get("q", "")
        logging.info(f"V3X Search: t={query.get('q', '')} id={log_q} season={query.get('season')} ep={query.get('ep')}")

        async with aiohttp.ClientSession(trust_env=True) as session:
            try:
                async with session.get(
                    self.base_url,
                    params=query,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as response:
                    if response.status == 200:
                        data = await response.json(content_type=None)
                        results = self._parse_results(data)
                        logging.info(f"V3X found {len(results)} results")
                        return results

                    body = await response.text()
                    logging.warning(f"V3X Error {response.status}: {body[:200]}")
            except Exception as e:
                logging.error(f"V3X Exception: {e}")
        return []

    def _parse_results(self, data):
        items = []
        if isinstance(data, list):
            items = data
        elif isinstance(data, dict):
            items = data.get("results")
            if items is None:
                for key in ("torrents", "items", "data"):
                    candidate = data.get(key)
                    if isinstance(candidate, (list, dict)):
                        items = candidate.get("results") if isinstance(candidate, dict) else candidate
                        break
            if isinstance(items, dict):
                items = [items]
        if not isinstance(items, list):
            return []

        results = []
        for item in items:
            if not isinstance(item, dict):
                continue
            title = item.get("title") or item.get("name") or ""
            info_hash = item.get("infohash") or item.get("info_hash")
            if not title or not info_hash:
                continue

            download_link = item.get("download") or item.get("link") or item.get("download_link")
            results.append({
                "name": title,
                "size": _to_int(item.get("size")),
                "tracker_name": "V3X",
                "info_hash": str(info_hash).strip().lower(),
                "magnet": None,
                "link": download_link,
                "source": "v3x",
                "seeders": _to_int(item.get("seeders")),
                "leechers": _to_int(item.get("leechers")),
            })
        return results

    @staticmethod
    def _titles(title, original_title):
        titles = []
        for t in (title, original_title):
            t = (t or "").strip()
            if t and t.lower() not in [x.lower() for x in titles]:
                titles.append(t)
        return titles

    async def search_movie(self, title, year, imdb_id=None, tmdb_id=None, original_title=None):
        # Recherche par TMDB ID (supportée par l'API V3X)
        if tmdb_id:
            results = await self.search({"tmdbid": tmdb_id})
            if results:
                return results

        # Repli par titre (français puis titre original)
        for t in self._titles(title, original_title):
            results = await self.search({"q": f"{t} {year}".strip()})
            if not results and year:
                results = await self.search({"q": t})
            if results:
                return results
        return []

    async def search_series(self, title, season, episode, imdb_id=None, tmdb_id=None, original_title=None):
        def with_se(params):
            if season is not None:
                params["season"] = season
            if episode is not None:
                params["ep"] = episode
            return params

        # Recherche par TMDB ID
        if tmdb_id:
            results = await self.search(with_se({"tmdbid": tmdb_id}))
            if results:
                if season is not None:
                    results = [r for r in results if check_season_episode(r.get("name", ""), season, episode)]
                if results:
                    return results

        # Repli par titre
        for t in self._titles(title, original_title):
            results = await self.search(with_se({"q": t}))
            if results:
                if season is not None:
                    results = [r for r in results if check_season_episode(r.get("name", ""), season, episode)]
                if results:
                    return results
        return []
