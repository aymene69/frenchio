import aiohttp
import logging
import re
import xml.etree.ElementTree as ET
from utils import check_season_episode


class PepetorrentService:
    """Client for Pepetorrent's Torznab endpoint (XML)."""

    BASE_URL = "https://portail.pepetorrent.org/torznab"

    def __init__(self, apikey):
        self.apikey = (apikey or "").strip()
        self.base_url = self.BASE_URL

    async def search(self, params):
        if not self.apikey:
            return []

        query = {k: v for k, v in params.items() if v is not None and v != ""}
        query.setdefault("limit", 100)
        logging.info(f"Pepetorrent Search: t={query.get('t')} q={query.get('q', '')} season={query.get('season')} ep={query.get('ep')}")

        headers = {"X-API-KEY": self.apikey}
        async with aiohttp.ClientSession(trust_env=True) as session:
            try:
                async with session.get(
                    self.base_url,
                    params=query,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=20),
                ) as response:
                    if response.status == 200:
                        text = await response.text()
                        results = self._parse_xml(text)
                        logging.info(f"Pepetorrent found {len(results)} results")
                        return results

                    body = await response.text()
                    logging.warning(f"Pepetorrent Error {response.status}: {body[:200]}")
            except Exception as e:
                logging.error(f"Pepetorrent Exception: {e}")
        return []

    @staticmethod
    def _local_name(tag):
        return tag.rsplit("}", 1)[-1]

    @staticmethod
    def _hash_from_text(text):
        if not text:
            return None
        match = re.search(r"btih:([a-fA-F0-9]{40}|[a-zA-Z2-7]{32})", text)
        if match:
            return match.group(1).lower()
        stripped = text.strip()
        if re.fullmatch(r"[a-fA-F0-9]{40}", stripped):
            return stripped.lower()
        return None

    def _parse_xml(self, xml_text):
        try:
            root = ET.fromstring(xml_text)
        except ET.ParseError as e:
            logging.error(f"Pepetorrent XML Parse Error: {e}")
            return []

        results = []
        for item in root.iter():
            if self._local_name(item.tag) != "item":
                continue

            title = ""
            link = ""
            download_link = ""
            enclosure_size = 0
            size = 0
            seeders = 0
            leechers = 0
            info_hash = None
            magnet_link = None
            guid = ""

            for child in item:
                name = self._local_name(child.tag)
                if name == "title":
                    title = (child.text or "").strip()
                elif name == "link":
                    link = (child.text or "").strip()
                elif name == "guid":
                    guid = (child.text or "").strip()
                elif name == "enclosure":
                    download_link = child.get("url", "") or download_link
                    enclosure_size = int(child.get("length") or 0) if str(child.get("length") or "0").isdigit() else 0
                elif name == "attr":
                    attr_name = (child.get("name") or "").lower()
                    value = child.get("value") or ""
                    if attr_name in ("infohash", "info_hash"):
                        info_hash = value.lower() or info_hash
                    elif attr_name in ("magneturl", "magnet"):
                        magnet_link = value or magnet_link
                    elif attr_name == "seeders":
                        seeders = int(value) if value.isdigit() else seeders
                    elif attr_name in ("peers", "leechers"):
                        leechers = int(value) if value.isdigit() else leechers
                    elif attr_name == "size" and value.isdigit():
                        size = int(value)

            if not title:
                continue

            if not info_hash:
                info_hash = self._hash_from_text(magnet_link) or self._hash_from_text(link) or self._hash_from_text(guid)
            if not info_hash:
                continue

            if not size:
                size = enclosure_size
            if not download_link:
                download_link = link or None

            results.append({
                "name": title,
                "size": size,
                "tracker_name": "Pepetorrent",
                "info_hash": info_hash,
                "magnet": magnet_link,
                "link": download_link,
                "source": "pepetorrent",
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
        # Le endpoint Torznab Pepetorrent n'expose que q pour les films
        for t in self._titles(title, original_title):
            results = await self.search({"t": "movie", "q": f"{t} {year}".strip()})
            if not results and year:
                results = await self.search({"t": "movie", "q": t})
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

        for t in self._titles(title, original_title):
            results = await self.search(with_se({"t": "tvsearch", "q": t}))
            if results:
                if season is not None:
                    results = [r for r in results if check_season_episode(r.get("name", ""), season, episode)]
                if results:
                    return results
        return []
