import aiohttp
import logging
import urllib.parse
from utils import check_season_episode

class C411Service:
    def __init__(self, apikey):
        self.apikey = apikey
        self.base_url = "https://c411.org/api"

    async def search(self, params):
        if not self.apikey:
            return []

        params['apikey'] = self.apikey
        params['o'] = 'json'
        
        # Log request (masking apikey)
        log_params = params.copy()
        log_params['apikey'] = '***APIKEY***'
        logging.info(f"C411 Search: {self.base_url}?{urllib.parse.urlencode(log_params)}")

        async with aiohttp.ClientSession(trust_env=True) as session:
            try:
                async with session.get(self.base_url, params=params, timeout=20) as response:
                    if response.status == 200:
                        data = await response.json()
                        channel = data.get('channel', {})
                        items = channel.get('item', [])
                        
                        # Handle single item case (JSON conversion of XML sometimes makes single item an object instead of list)
                        if isinstance(items, dict):
                            items = [items]
                        
                        logging.info(f"C411 found {len(items)} results")
                        
                        normalized = []
                        for res in items:
                            # Extract torznab attributes
                            attrs = res.get('torznab:attr', [])
                            if isinstance(attrs, dict):
                                attrs = [attrs]
                            
                            info_hash = None
                            seeders = 0
                            leechers = 0
                            
                            for attr in attrs:
                                attr_data = attr.get('@attributes', {})
                                name = attr_data.get('name')
                                value = attr_data.get('value')
                                
                                if name == 'infohash':
                                    info_hash = value
                                elif name == 'seeders':
                                    seeders = int(value) if value else 0
                                elif name == 'peers': # Some torznab use peers/leechers
                                    leechers = int(value) if value else 0
                            
                            # Fallback hash to guid if infohash not found (guid is often hash in torznab)
                            if not info_hash:
                                info_hash = res.get('guid')

                            enclosure = res.get('enclosure', {}).get('@attributes', {})
                            download_link = enclosure.get('url')

                            item = {
                                "name": res.get("title"),
                                "size": int(res.get("size", 0)),
                                "tracker_name": "C411",
                                "info_hash": info_hash,
                                "magnet": None,
                                "link": download_link,
                                "source": "c411",
                                "seeders": seeders,
                                "leechers": leechers
                            }
                            normalized.append(item)
                        return normalized
                    else:
                        logging.warning(f"C411 Error {response.status}")
                        text = await response.text()
                        logging.warning(f"C411 Body: {text[:200]}")
            except Exception as e:
                logging.error(f"C411 Exception: {e}")
        return []

    @staticmethod
    def _norm_imdb(imdb_id):
        imdb_id = str(imdb_id)
        return imdb_id if imdb_id.startswith('tt') else f"tt{imdb_id}"

    @staticmethod
    def _titles(title, original_title):
        titles = []
        for t in (title, original_title):
            t = (t or "").strip()
            if t and t.lower() not in [x.lower() for x in titles]:
                titles.append(t)
        return titles

    async def search_movie(self, title, year, imdb_id=None, tmdb_id=None, original_title=None):
        # 1. Recherche par identifiant (la plus précise)
        if imdb_id:
            results = await self.search({"t": "movie", "imdbid": self._norm_imdb(imdb_id)})
            if results:
                return results
        if tmdb_id:
            results = await self.search({"t": "movie", "tmdbid": tmdb_id})
            if results:
                return results

        # 2. Repli par titre : les torrents C411 sans ID (ou avec un ID différent)
        #    ne remontent pas par imdbid. Le filtrage titre/année de main.py
        #    écarte ensuite les faux positifs.
        for t in self._titles(title, original_title):
            logging.info(f"C411: aucun résultat par ID, repli sur le titre '{t}'")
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
                params["episode"] = episode
            return params

        # 1. Recherche par identifiant
        if imdb_id:
            results = await self.search(with_se({"t": "tvsearch", "imdbid": self._norm_imdb(imdb_id)}))
            if results:
                return results
        if tmdb_id:
            results = await self.search(with_se({"t": "tvsearch", "tmdbid": tmdb_id}))
            if results:
                return results

        # 2. Repli par titre (épisode, puis pack saison)
        queries = []
        for t in self._titles(title, original_title):
            if season is not None and episode is not None:
                queries.append(f"{t} S{int(season):02d}E{int(episode):02d}")
            if season is not None:
                queries.append(f"{t} S{int(season):02d}")
            else:
                queries.append(t)
        for q in queries:
            logging.info(f"C411: aucun résultat par ID, repli sur '{q}'")
            results = await self.search({"t": "search", "q": q})
            if season is not None:
                results = [r for r in results if check_season_episode(r.get('name', ''), season, episode)]
            if results:
                return results
        return []
