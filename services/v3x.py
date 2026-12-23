import aiohttp
import logging
import xml.etree.ElementTree as ET
from utils import check_season_episode


def _to_int(value, default=0):
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return default


def _local_name(tag):
    return tag.rsplit("}", 1)[-1]


class V3XService:
    """Client for the V3X Torznab API."""

    BASE_URL = "https://api.v3x.club/torznab"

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
        logging.info(
            f"V3X Search: t={query.get('t')} q={log_q} "
            f"season={query.get('season')} ep={query.get('ep')}"
        )

        async with aiohttp.ClientSession(trust_env=True) as session:
            try:
                async with session.get(
                    self.base_url,
                    params=query,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as response:
                    if response.status == 200:
                        text = await response.text()
                        results = self._parse_xml(text)
                        logging.info(f"V3X found {len(results)} results")
                        return results

                    body = await response.text()
                    logging.warning(f"V3X Error {response.status}: {body[:200]}")
            except Exception as e:
                logging.error(f"V3X Exception: {e}")
        return []

    def _parse_xml(self, xml_text):
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            logging.error(f"V3X XML Parse Error: {e}")
            return []

        results = []
        for item in root.iter():
            if _local_name(item.tag) != "item":
                continue

            title = ""
            guid = ""
            link = ""
            enclosure_url = ""
            size = 0
            info_hash = None
            seeders = 0
            leechers = 0
            magnet = None

            for child in item:
                name = _local_name(child.tag)
                if name == "title":
                    title = (child.text or "").strip()
                elif name == "guid":
                    guid = (child.text or "").strip()
                elif name == "link":
                    link = (child.text or "").strip()
                elif name == "enclosure":
                    enclosure_url = child.get("url", "")
                elif name == "attr":
                    attr_name = child.get("name")
                    value = child.get("value")
                    if attr_name == "infohash":
                        info_hash = (value or "").strip().lower() or None
                    elif attr_name == "seeders":
                        seeders = _to_int(value)
                    elif attr_name in ("peers", "leechers"):
                        leechers = _to_int(value)
                    elif attr_name == "size":
                        size = _to_int(value, size)
                    elif attr_name == "magneturl":
                        magnet = value

            if not info_hash and len(guid) == 40:
                try:
                    int(guid, 16)
                    info_hash = guid.lower()
                except ValueError:
                    pass

            if not title or not info_hash:
                continue

            download_link = enclosure_url or link or magnet
            results.append({
                "name": title,
                "size": size,
                "tracker_name": "V3X",
                "info_hash": info_hash,
                "magnet": magnet,
                "link": download_link,
                "source": "v3x",
                "seeders": seeders,
                "leechers": leechers,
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
        # Recherche par TMDB ID via Torznab
        if tmdb_id:
            results = await self.search({"t": "movie", "tmdbid": tmdb_id})
            if results:
                return results

        # Repli par titre (français puis titre original)
        for t in self._titles(title, original_title):
            results = await self.search({"t": "search", "q": f"{t} {year}".strip()})
            if not results and year:
                results = await self.search({"t": "search", "q": t})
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

        def filtered(items):
            if season is not None:
                return [r for r in items if check_season_episode(r.get("name", ""), season, episode)]
            return items

        # Recherche par TMDB ID via Torznab
        if tmdb_id:
            results = filtered(await self.search(with_se({"t": "tvsearch", "tmdbid": tmdb_id})))
            if results:
                return results

        # Repli par titre
        for t in self._titles(title, original_title):
            results = filtered(await self.search(with_se({"t": "tvsearch", "q": t})))
            if results:
                return results
        return []
