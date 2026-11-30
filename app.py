# app.py
import os
import re
import json
import time
import logging
import random
import shutil
import asyncio
import concurrent.futures
from datetime import datetime
from pathlib import Path
from typing import Dict, Optional
from html import unescape
from urllib.parse import urlencode
from urllib.request import Request, urlopen


def _load_dotenv(path: str = ".env") -> None:
    """Load local .env without adding a dependency. Does not override real env."""
    env_path = Path(path)
    if not env_path.is_file():
        return
    try:
        for raw in env_path.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            key = key.strip()
            if not key or key in os.environ:
                continue
            os.environ[key] = value.strip().strip('"').strip("'")
    except OSError:
        pass


_load_dotenv()

import music_catalog
import jam_ws
from sync_room import store, validate_username, ROOM_IDLE_TTL_SEC

import yt_dlp
from fastapi import FastAPI, WebSocket, Query, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from contextlib import asynccontextmanager

# ----------------------------
# Logging & App setup
# ----------------------------
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("uvicorn.error")

@asynccontextmanager
async def lifespan(app: FastAPI):
    task = asyncio.create_task(cleanup_inactive_sessions())
    yield
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

app = FastAPI(title="JamSync", lifespan=lifespan)
WEB_DIR = Path(__file__).resolve().parent / "web"
app.mount("/assets", StaticFiles(directory=WEB_DIR), name="assets")
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=4)
def load_frontend_html() -> str:
    return (WEB_DIR / "index.html").read_text(encoding="utf-8")

# Browser clients are same-origin with this server. Restrict CORS to that pattern.
_cors_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_cors_origins or ["http://localhost:8000", "http://127.0.0.1:8000", "http://localhost:8020", "http://127.0.0.1:8020"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)

# ----------------------------
# Routes
# ----------------------------
@app.get("/ads.txt")
async def serve_ads():
    return FileResponse("ads.txt", media_type="text/plain")

# ----------------------------
# Config / State
# ----------------------------
APP_VERSION = "4.2.0"
_api_cache: Dict[str, tuple] = {}  # key -> (expires_at, payload)
CACHE_TTL_SEC = 900
PLAYLIST_CACHE_TTL_SEC = 1800
CACHE_MAX_ENTRIES = 320
SEARCH_TIMEOUT_SEC = 10.0
YOUTUBE_DATA_API_KEY = os.getenv("YOUTUBE_DATA_API_KEY", "").strip()
_ytdl_executor = concurrent.futures.ThreadPoolExecutor(max_workers=5, thread_name_prefix="ytdl")

# Improved YouTube DL options for better audio stability
def _node_runtime_path() -> Optional[str]:
    return os.environ.get("NODE_PATH") or shutil.which("node") or "/exec-daemon/node"

def _base_ydl_opts(flat: bool = False) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "noplaylist": True,
        "socket_timeout": 7,
        "extractor_retries": 0,
    }
    node = _node_runtime_path()
    if node:
        opts["js_runtimes"] = {"node": {"path": node}}
    if flat:
        opts.update({
            "extract_flat": "in_playlist",
            "skip_download": True,
            "default_search": "ytsearch",
        })
    return opts

LANGUAGE_DISCOVERY = {
    "te": ("Telugu", ["telugu song lyrics", "telugu lyrical video", "telugu songs with lyrics"]),
    "hi": ("Hindi", ["hindi songs latest", "bollywood songs", "hindi romantic songs"]),
    "ta": ("Tamil", ["tamil songs latest", "tamil hit songs", "kollywood songs"]),
    "kn": ("Kannada", ["kannada songs latest", "kannada hit songs"]),
    "ml": ("Malayalam", ["malayalam songs latest", "malayalam hit songs"]),
    "en": ("English", ["english pop hits", "top english songs", "english music"]),
    "es": ("Spanish", ["canciones populares", "musica latina hits"]),
    "fr": ("French", ["chansons françaises", "french pop hits"]),
    "de": ("German", ["deutsche hits", "german pop songs"]),
    "ja": ("Japanese", ["jpop hits", "japanese songs"]),
    "ko": ("Korean", ["kpop hits", "korean songs"]),
    "ar": ("Arabic", ["arabic songs hits", "arabic music"]),
}

TRENDING_QUERIES = {
    "te": ("Telugu Trending", ["telugu song lyrics", "telugu lyrical songs", "telugu love song lyrics"]),
    "hi": ("Hindi Trending", ["hindi trending songs", "bollywood trending", "hindi viral songs"]),
    "ta": ("Tamil Trending", ["tamil trending songs", "tamil viral hits"]),
    "kn": ("Kannada Trending", ["kannada trending songs"]),
    "ml": ("Malayalam Trending", ["malayalam trending songs"]),
    "en": ("Global Trending", ["trending music", "top hits today", "viral songs"]),
    "es": ("Spanish Trending", ["canciones tendencia", "musica viral"]),
    "fr": ("French Trending", ["tendances musique française"]),
    "de": ("German Trending", ["deutsche charts aktuell"]),
    "ja": ("Japan Trending", ["japan trending music"]),
    "ko": ("Korea Trending", ["kpop trending"]),
    "ar": ("Arabic Trending", ["arabic trending songs"]),
}

SKIP_TITLE_KEYWORDS = ("non-stop", "nonstop", "back to back", "hours mix", "hour mix", "8d audio")
EMBED_BLOCK_HINTS = (
    "vevo", "t-series", "aditya music", "lahari music", "sony music", "zee music",
    "tips telugu", "gold telugu", "saregama", "wynk music", "times music", "- topic",
)

def is_embed_friendly(entry: dict) -> bool:
    uploader = (entry.get("uploader") or entry.get("channel") or "").lower()
    title = (entry.get("title") or "").lower()
    blob = f"{uploader} {title}"
    if any(h in blob for h in EMBED_BLOCK_HINTS):
        return False
    if entry.get("is_live"):
        return False
    if "official music video" in title and "lyric" not in title:
        return False
    return True

def cache_get(key: str):
    item = _api_cache.get(key)
    if not item:
        return None
    expires_at, payload = item
    if time.time() > expires_at:
        _api_cache.pop(key, None)
        return None
    return payload

def cache_set(key: str, payload: dict, ttl_sec: Optional[float] = None):
    if key not in _api_cache and len(_api_cache) >= CACHE_MAX_ENTRIES:
        _api_cache.pop(next(iter(_api_cache)))
    ttl = CACHE_TTL_SEC if ttl_sec is None else float(ttl_sec)
    _api_cache[key] = (time.time() + ttl, payload)

YDL_OPTS = _base_ydl_opts(flat=True)

# ----------------------------
# Utilities
# ----------------------------
def extract_video_id(value: str) -> Optional[str]:
    """Extract a YouTube video id from a URL or bare id string."""
    if not value:
        return None
    value = value.strip()
    if len(value) == 11 and all(c.isalnum() or c in "-_" for c in value):
        return value
    try:
        from urllib.parse import parse_qs, urlparse
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower().replace("www.", "")
        if host in ("youtube.com", "m.youtube.com", "music.youtube.com"):
            vid = parse_qs(parsed.query).get("v", [None])[0]
            return vid if vid else None
        if host == "youtu.be" and parsed.path:
            return parsed.path.lstrip("/").split("/")[0] or None
    except Exception:
        return None
    return None

def normalize_language(lang: Optional[str]) -> str:
    code = (lang or "en").strip().lower().split("-")[0]
    return code if code in LANGUAGE_DISCOVERY else "en"

def youtube_thumbnail(video_id: str, small: bool = False) -> str:
    size = "mqdefault" if small else "hqdefault"
    return f"https://i.ytimg.com/vi/{video_id}/{size}.jpg"

def _fallback_song(video_id: str, title: str, artist: str = "YouTube") -> dict:
    return {
        "id": video_id,
        "video_id": video_id,
        "title": title,
        "duration": 0,
        "thumbnail": youtube_thumbnail(video_id, small=True),
        "artist": artist,
        "source": "youtube",
    }

# Last-resort IDs (widely embeddable). Prefer lyric search results when online.
FALLBACK_PLAYLISTS: Dict[str, list] = {
    "en": [
        _fallback_song("9bZkp7q19f0", "Gangnam Style", "PSY"),
        _fallback_song("dQw4w9WgXcQ", "Never Gonna Give You Up", "Rick Astley"),
    ],
}

def format_youtube_entry(entry: dict, strict: bool = True) -> Optional[dict]:
    if not entry or not entry.get("id"):
        return None
    video_id = entry["id"]
    title = entry.get("title") or "Unknown Title"
    lower_title = title.lower()
    duration = entry.get("duration") or 0
    if strict:
        if any(k in lower_title for k in SKIP_TITLE_KEYWORDS):
            return None
        if not is_embed_friendly(entry):
            return None
        if duration and (duration < 30 or duration > 1800):
            return None
    return {
        "id": video_id,
        "video_id": video_id,
        "title": title,
        "duration": duration,
        "thumbnail": entry.get("thumbnail") or youtube_thumbnail(video_id),
        "artist": entry.get("uploader") or entry.get("channel") or entry.get("artist") or "YouTube",
        "source": "youtube",
    }

def song_from_video_id(video_id: str, title: str = "YouTube Track", artist: str = "YouTube") -> dict:
    return {
        "id": video_id,
        "video_id": video_id,
        "title": title,
        "duration": 0,
        "thumbnail": youtube_thumbnail(video_id),
        "artist": artist,
        "source": "youtube",
    }

def youtube_data_api_response(resource: str, params: dict) -> dict:
    request = Request(
        f"https://www.googleapis.com/youtube/v3/{resource}?{urlencode(params)}",
        headers={"X-Goog-Api-Key": YOUTUBE_DATA_API_KEY},
    )
    with urlopen(request, timeout=8) as response:
        return json.load(response)


def youtube_data_api_items(resource: str, params: dict) -> list:
    return youtube_data_api_response(resource, params).get("items", [])


def search_youtube_data_api(query: str, count: int) -> list:
    items = youtube_data_api_items("search", {
        "part": "snippet", "type": "video", "videoEmbeddable": "true",
        "videoCategoryId": "10", "maxResults": count, "q": query,
    })
    return [
        _fallback_song(item["id"]["videoId"], unescape(item["snippet"]["title"]),
                       unescape(item["snippet"]["channelTitle"]))
        for item in items if item.get("id", {}).get("videoId")
    ]

def search_youtube_entries(query: str, count: int = 15) -> list:
    if YOUTUBE_DATA_API_KEY:
        return search_youtube_data_api(query, count)
    ydl_opts = _base_ydl_opts(flat=True)
    with yt_dlp.YoutubeDL(ydl_opts) as ydl:
        info = ydl.extract_info(f"ytsearch{count}:{query}", download=False)
    entries = []
    for entry in info.get("entries") or []:
        formatted = format_youtube_entry(entry, strict=True)
        if formatted:
            entries.append(formatted)
    if not entries:
        for entry in info.get("entries") or []:
            formatted = format_youtube_entry(entry, strict=False)
            if formatted:
                entries.append(formatted)
    return entries

async def search_youtube_entries_async(query: str, count: int = 15) -> list:
    loop = asyncio.get_running_loop()
    try:
        return await asyncio.wait_for(
            loop.run_in_executor(_ytdl_executor, search_youtube_entries, query, count),
            timeout=SEARCH_TIMEOUT_SEC,
        )
    except asyncio.TimeoutError:
        logger.warning("YouTube search timed out for query=%s", query)
        return []
    except Exception:
        logger.exception("YouTube search failed for query=%s", query)
        return []

def fallback_results(lang: str, limit: int) -> list:
    return list(FALLBACK_PLAYLISTS.get(lang, [])[:limit])

# ----------------------------
# Routes (continued)
# ----------------------------
@app.get("/health")
async def health():
    return JSONResponse({
        "status": "ok",
        "version": APP_VERSION,
        "playback": "youtube-iframe+html5",
        "sync": "authoritative-v1",
        "active_jams": len(store.rooms),
        "service": "JamSync",
    })

@app.get("/version")
async def version():
    return JSONResponse({
        "version": APP_VERSION,
        "playback": "youtube-iframe+html5",
        "sync": "authoritative-v1",
    })

# ----------------------------
# Routes (continued)
# ----------------------------
@app.get("/sw.js", include_in_schema=False)
async def service_worker():
    return FileResponse(WEB_DIR / "sw.js", media_type="text/javascript", headers={"Cache-Control": "no-cache"})


@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

@app.get("/", response_class=HTMLResponse)
async def index():
    return HTMLResponse(
        content=load_frontend_html(),
        status_code=200,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
            "X-JamSync-Version": APP_VERSION,
        },
    )

@app.get("/get-jam-playlist/{jam_id}")
async def get_jam_playlist(jam_id: str):
    room = store.get(jam_id)
    if not room:
        return JSONResponse({"error": "Jam not found"}, status_code=404)
    return JSONResponse({
        "current_song": room.playback.track,
        "playlist": room.queue,
        "is_playing": room.playback.playing,
        "position": room.playback.expected_position(),
        "playback": room.playback.snapshot(),
        "host": {"name": (room.host().name if room.host() else None), "id": room.host_id},
        "participants": room.public_participants(),
        "code": room.code,
        "name": room.name,
    })


@app.get("/create-jam")
async def create_jam(
    name: str = Query("Host", min_length=1, max_length=20),
    room_name: str = Query("", max_length=60),
    private: bool = Query(False),
    control_mode: str = Query("collaborative"),
    queue_mode: str = Query("collaborative"),
):
    if not validate_username(name):
        return JSONResponse({"error": "Invalid username"}, status_code=400)
    room = store.create(
        host_name=name,
        room_name=room_name,
        private=private,
        control_mode=control_mode,
        queue_mode=queue_mode,
    )
    # Host seat reserved until WebSocket connects
    host = room.host()
    if host:
        host.connected = False
    return {
        "jam_id": room.room_id,
        "code": room.code,
        "host_name": name,
        "host_id": room.host_id,
        "invite_token": room.invite_token,
        "invite_path": f"/?jam={room.room_id}&t={room.invite_token}",
        "name": room.name,
        "private": room.private,
        "control_mode": room.control_mode,
        "queue_mode": room.queue_mode,
        "created_at": datetime.fromtimestamp(room.created_at_ms / 1000.0).strftime("%Y-%m-%d %H:%M:%S"),
    }


@app.get("/join-jam")
async def join_jam_info(code: str = Query(..., min_length=4, max_length=12)):
    room = store.get_by_code(code.strip().upper())
    if not room:
        raise HTTPException(404, "Room not found")
    return {
        "jam_id": room.room_id,
        "code": room.code,
        "name": room.name,
        "private": room.private,
        "participant_count": room.participant_count(),
        "max_participants": 8,
        "invite_required": room.private,
    }


def youtube_playlist_title(playlist_id: str) -> str:
    if not YOUTUBE_DATA_API_KEY:
        return "YouTube playlist"
    try:
        items = youtube_data_api_items("playlists", {
            "part": "snippet",
            "id": playlist_id,
            "maxResults": 1,
        })
        title = (items[0].get("snippet") or {}).get("title") if items else None
        return unescape(title) if title else "YouTube playlist"
    except Exception:
        return "YouTube playlist"


def youtube_playlist(playlist_id: str) -> list:
    if YOUTUBE_DATA_API_KEY:
        results = []
        page_token = None
        while len(results) < music_catalog.PLAYLIST_LIMIT:
            params = {
                "part": "snippet,contentDetails",
                "playlistId": playlist_id,
                "maxResults": min(50, music_catalog.PLAYLIST_LIMIT - len(results)),
            }
            if page_token:
                params["pageToken"] = page_token
            try:
                payload = youtube_data_api_response("playlistItems", params)
            except Exception:
                break
            items = payload.get("items") or []
            if not items:
                break
            for item in items:
                snippet = item.get("snippet", {})
                video_id = item.get("contentDetails", {}).get("videoId")
                title = snippet.get("title", "")
                if video_id and title and title not in {"Private video", "Deleted video"}:
                    results.append(song_from_video_id(
                        video_id,
                        unescape(title),
                        unescape(snippet.get("videoOwnerChannelTitle", "YouTube")),
                    ))
                if len(results) >= music_catalog.PLAYLIST_LIMIT:
                    break
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        return results
    options = {
        **YDL_OPTS,
        "noplaylist": False,
        "playlistend": music_catalog.PLAYLIST_LIMIT,
        "extract_flat": "in_playlist",
        "skip_download": True,
    }
    with yt_dlp.YoutubeDL(options) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/playlist?list={playlist_id}", download=False)
    if not info:
        raise ValueError("YouTube playlist unavailable")
    return [song for item in info.get("entries", []) if item
            if (song := format_youtube_entry(item, strict=False))]


def fetch_playlist_bundle(source: str, identifier: str) -> dict:
    if source == "youtube":
        results = youtube_playlist(identifier)
        title = youtube_playlist_title(identifier)
        return {
            "source": source,
            "id": identifier,
            "title": title,
            "results": results,
            "count": len(results),
        }
    results = music_catalog.import_playlist(source, identifier)
    return {
        "source": source,
        "id": identifier,
        "title": f"{source.title()} playlist",
        "results": results,
        "count": len(results),
    }


async def catalog_results(key, operation, *args):
    cached = cache_get(key)
    if cached is not None:
        return cached
    try:
        loop = asyncio.get_running_loop()
        results = await asyncio.wait_for(loop.run_in_executor(_ytdl_executor, operation, *args), timeout=14)
    except Exception as exc:
        logger.warning("Music provider request failed (%s)", type(exc).__name__)
        raise HTTPException(502, "Could not read the music provider. Try again shortly.") from exc
    payload = {"results": results}
    cache_set(key, payload)
    return payload


def require_jamendo_key(source):
    if source == "jamendo" and not music_catalog.jamendo_client_id():
        raise HTTPException(503, "Set JAMENDO_CLIENT_ID on the server to enable Jamendo.")


@app.get("/music/search")
async def music_search(
    source: str = Query("free"),
    query: str = Query(..., min_length=1, max_length=240),
    limit: int = Query(10, ge=4, le=20),
):
    if source not in {"free", "audius", "archive", "jamendo"}:
        raise HTTPException(400, "Choose free, Audius, Archive, or Jamendo.")
    require_jamendo_key(source)
    query = " ".join(query.split())
    if not query:
        return {"results": []}
    if source == "free":
        return await catalog_results(
            f"music:free:{query}:{limit}", music_catalog.search_free, query, limit
        )
    return await catalog_results(
        f"music:{source}:{query}:{limit}", music_catalog.search, source, query, limit
    )


@app.get("/music/stream-url")
async def music_stream_url(id: str = Query(..., min_length=8, max_length=40)):
    """Resolve Audius CDN stream URL for low-latency HTML5 playback."""
    match = re.fullmatch(r"audius_([A-Za-z0-9]+)", id.strip())
    if not match:
        raise HTTPException(400, "Only Audius stream ids are supported.")
    track_id = match.group(1)
    cache_key = f"stream:{track_id}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached
    try:
        loop = asyncio.get_running_loop()
        url = await asyncio.wait_for(
            loop.run_in_executor(_ytdl_executor, music_catalog.resolve_audius_stream, track_id),
            timeout=5,
        )
    except Exception as exc:
        logger.warning("Stream resolve failed (%s)", type(exc).__name__)
        # Browser can still follow the API redirect itself.
        url = music_catalog.audius_stream_api_url(track_id)
    payload = {"id": id, "url": url, "source": "audius"}
    cache_set(cache_key, payload)
    return payload


@app.get("/music/trending")
async def music_trending(
    source: str = Query("audius"),
    lang: str = Query("te", min_length=2, max_length=5),
    limit: int = Query(12, ge=4, le=24),
):
    """Free streamable discover feed (no local music DB). Default: Telugu / India."""
    if source != "audius":
        raise HTTPException(400, "Only Audius trending is available without a local catalog.")
    region = (lang or "te").strip().lower().split("-")[0] or "te"
    if region not in music_catalog.DISCOVER_REGIONS:
        region = "te"
    cache_key = f"music:discover:{source}:{region}:{limit}"
    cached = cache_get(cache_key)
    if cached is not None:
        return cached

    label, results = "Telugu picks", []
    try:
        loop = asyncio.get_running_loop()
        label, results = await asyncio.wait_for(
            loop.run_in_executor(_ytdl_executor, music_catalog.discover, region, limit),
            timeout=12,
        )
    except Exception as exc:
        logger.warning("Audius discover failed (%s)", type(exc).__name__)

    if not results:
        try:
            fallback = await catalog_results(
                f"music:trending:{source}:{limit}", music_catalog.trending, limit
            )
            results = fallback.get("results") or []
            if results:
                label = "Free to play"
        except HTTPException:
            results = []

    if not results:
        raise HTTPException(502, "Could not read the music provider. Try again shortly.")

    payload = {
        "source": source,
        "language": region,
        "language_label": label or "Telugu picks",
        "results": results,
        "playback": "html5",
        "note": "Audius public catalog focused on Telugu/India — no JamSync music database.",
    }
    cache_set(cache_key, payload)
    return payload


@app.get("/music/playlist")
async def music_playlist(link: str = Query(..., min_length=1, max_length=1000)):
    try:
        source, identifier = music_catalog.parse_playlist_link(link)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    require_jamendo_key(source)
    key = f"playlist:bundle:{source}:{identifier}"
    cached = cache_get(key)
    if cached is not None:
        return cached
    try:
        loop = asyncio.get_running_loop()
        bundle = await asyncio.wait_for(
            loop.run_in_executor(_ytdl_executor, fetch_playlist_bundle, source, identifier),
            timeout=16,
        )
    except Exception as exc:
        logger.warning("Playlist fetch failed (%s)", type(exc).__name__)
        raise HTTPException(502, "Could not read that playlist. Try again shortly.") from exc
    cache_set(key, bundle, ttl_sec=PLAYLIST_CACHE_TTL_SEC)
    return bundle


@app.post("/music/playlists/import")
async def music_playlists_import(payload: dict):
    """Import one or many playlist links in parallel (YouTube / Audius / Jamendo)."""
    raw = payload.get("text") or payload.get("links") or ""
    if isinstance(raw, list):
        text = "\n".join(str(item) for item in raw)
    else:
        text = str(raw)
    if len(text) > 8000:
        raise HTTPException(400, "Paste fewer playlist links.")
    refs = music_catalog.extract_playlist_links(text, limit=8)
    if not refs:
        raise HTTPException(400, "Paste YouTube, Audius, or Jamendo playlist links (one per line).")

    async def one(ref: dict) -> dict:
        source, identifier, link = ref["source"], ref["identifier"], ref["link"]
        if source == "jamendo":
            try:
                require_jamendo_key(source)
            except HTTPException as exc:
                return {"link": link, "source": source, "id": identifier, "error": exc.detail, "results": [], "count": 0}
        key = f"playlist:bundle:{source}:{identifier}"
        cached = cache_get(key)
        if cached is not None:
            return {**cached, "link": link, "error": None}
        try:
            loop = asyncio.get_running_loop()
            bundle = await asyncio.wait_for(
                loop.run_in_executor(_ytdl_executor, fetch_playlist_bundle, source, identifier),
                timeout=16,
            )
            cache_set(key, bundle, ttl_sec=PLAYLIST_CACHE_TTL_SEC)
            return {**bundle, "link": link, "error": None}
        except Exception as exc:
            logger.warning("Playlist import failed for %s (%s)", source, type(exc).__name__)
            return {
                "link": link,
                "source": source,
                "id": identifier,
                "title": None,
                "results": [],
                "count": 0,
                "error": "Could not fetch this playlist",
            }

    playlists = await asyncio.gather(*(one(ref) for ref in refs))
    ok = sum(1 for item in playlists if item.get("count"))
    return {
        "playlists": playlists,
        "imported": ok,
        "requested": len(refs),
    }

@app.get("/youtube/search")
async def youtube_search(query: str = Query(..., min_length=1, max_length=240)):
    """Search YouTube for individual songs (metadata only)."""
    try:
        query = " ".join(query.split())
        if not query:
            return JSONResponse({"results": []})
        cache_key = f"search:{query}"
        cached = cache_get(cache_key)
        if cached is not None:
            return JSONResponse(cached)
        results = await search_youtube_entries_async(query, count=10)
        payload = {"results": results}
        if results:
            cache_set(cache_key, payload)
        return JSONResponse(payload)
    except Exception:
        logger.exception("YouTube search error")
        return JSONResponse({"error": "Search failed", "results": []}, status_code=200)

async def collect_language_results(lang_map: dict, code: str, limit: int) -> tuple:
    if code not in lang_map:
        code = "en"
    label, queries = lang_map[code]
    entries = await search_youtube_entries_async(random.choice(queries), count=limit)
    if not entries:
        return f"{label} (quick play)", fallback_results(code, limit)
    collected = list({entry["id"]: entry for entry in entries}.values())
    random.shuffle(collected)
    return label, collected[:limit]

@app.get("/youtube/trending")
async def youtube_trending(
    lang: str = Query("en", min_length=2, max_length=5),
    limit: int = Query(12, ge=4, le=20),
):
    """Trending songs by language — shown on app startup."""
    code = normalize_language(lang)
    cache_key = f"trending:{code}:{limit}"
    cached = cache_get(cache_key)
    if cached:
        return JSONResponse(cached)
    try:
        if code not in TRENDING_QUERIES:
            code = "en"
        label, results = await collect_language_results(TRENDING_QUERIES, code, limit)
        if not results:
            results = fallback_results(code, limit)
            label = "Telugu Quick Play" if code == "te" else label
        payload = {"language": code, "language_label": label, "results": results, "cached": False}
        if results:
            cache_set(cache_key, payload)
        return JSONResponse(payload)
    except Exception:
        logger.exception("YouTube trending error")
        if cached:
            return JSONResponse(cached)
        fb = fallback_results(code, limit)
        return JSONResponse({
            "language": code,
            "language_label": "Quick Play (low connection)",
            "results": fb,
            "cached": False,
        })

@app.get("/youtube/discover")
async def youtube_discover(
    lang: str = Query("en", min_length=2, max_length=5),
    limit: int = Query(10, ge=3, le=20),
):
    """Discover songs for a language — used by Random Play."""
    try:
        code = normalize_language(lang)
        label, results = await collect_language_results(LANGUAGE_DISCOVERY, code, limit)
        if not results:
            results = fallback_results(code, limit)
        return JSONResponse({
            "language": code,
            "language_label": label,
            "results": results,
        })
    except Exception:
        logger.exception("YouTube discover error")
        code = normalize_language(lang)
        return JSONResponse({
            "language": code,
            "language_label": "Quick Play",
            "results": fallback_results(code, limit),
        })

def lookup_youtube_metadata(video_id: str) -> Optional[dict]:
    if YOUTUBE_DATA_API_KEY:
        items = youtube_data_api_items("videos", {"part": "snippet", "id": video_id})
        if not items:
            return None
        snippet = items[0]["snippet"]
        return _fallback_song(video_id, unescape(snippet["title"]), unescape(snippet["channelTitle"]))
    with yt_dlp.YoutubeDL(_base_ydl_opts(flat=True)) as ydl:
        info = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    return format_youtube_entry(info, strict=False) if info else None


@app.get("/youtube/meta/{video_id}")
async def youtube_meta(video_id: str):
    """Return display metadata while playback stays in the embedded player."""
    vid = extract_video_id(video_id)
    if not vid:
        raise HTTPException(status_code=400, detail="Invalid video id")
    cache_key = f"meta:{vid}"
    cached = cache_get(cache_key)
    if cached is not None:
        return JSONResponse(cached)
    try:
        loop = asyncio.get_running_loop()
        metadata = await asyncio.wait_for(
            loop.run_in_executor(_ytdl_executor, lookup_youtube_metadata, vid),
            timeout=SEARCH_TIMEOUT_SEC,
        )
        if metadata:
            cache_set(cache_key, metadata)
            return JSONResponse(metadata)
    except Exception:
        logger.warning("YouTube metadata unavailable for %s", vid, exc_info=True)
    return JSONResponse(_fallback_song(vid, "YouTube video"))


@app.websocket("/ws/simple-test")
async def simple_test(websocket: WebSocket):
    await websocket.accept()
    await websocket.send_json({"status": "connected"})
    await websocket.close()


@app.websocket("/ws/jam/{jam_id}")
async def websocket_jam_endpoint(websocket: WebSocket, jam_id: str):
    await jam_ws.jam_websocket(websocket, jam_id)


async def cleanup_inactive_sessions():
    while True:
        await asyncio.sleep(60)
        # Snapshot rooms that will expire, notify, then delete
        now_mono = time.monotonic() * 1000.0
        now_wall = time.time() * 1000.0
        doomed = []
        for room_id, room in list(store.rooms.items()):
            idle = (now_mono - room.last_activity_ms) / 1000.0
            age = (now_wall - room.created_at_ms) / 1000.0
            if idle > ROOM_IDLE_TTL_SEC or age > 6 * 3600 or room.participant_count() == 0:
                doomed.append(room)
        for room in doomed:
            logger.info("Cleaning inactive jam %s", room.room_id)
            await jam_ws.broadcast(room, {"type": "jam_ended", "reason": "Session timed out due to inactivity"})
            for ws in list(room.connections):
                try:
                    await ws.close(code=1000, reason="Session timeout")
                except Exception:
                    pass
            store.delete(room.room_id)


if __name__ == "__main__":
    import uvicorn
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app:app", port=port, reload=True)
