"""Read public music catalog metadata. Audio goes straight to the browser."""
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.error import HTTPError
from urllib.parse import parse_qs, quote, urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener, urlopen

AUDIUS = "https://api.audius.co/v1"
JAMENDO = "https://api.jamendo.com/v3.0"
ARCHIVE = "https://archive.org"
APP_NAME = "JamSync"


def jamendo_client_id():
    return os.getenv("JAMENDO_CLIENT_ID", "").strip()


# Back-compat for callers that read the module attribute.
JAMENDO_CLIENT_ID = jamendo_client_id()
USER_AGENT = "JamSync/4.1 (+https://github.com/local/jam-sync)"
SEARCH_LIMIT = 10
PLAYLIST_LIMIT = 50
REQUEST_TIMEOUT_SEC = 6
ARCHIVE_AUDIO_FORMATS = {
    "VBR MP3", "MP3", "Ogg Vorbis", "256Kbps MP3", "64Kbps MP3", "MPEG-4 Audio",
}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def get_json(base, path, params, headers=None):
    merged = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        merged.update(headers)
    suffix = f"?{urlencode(params, doseq=True)}" if params else ""
    endpoint = f"{base.rstrip('/')}/{path.lstrip('/')}" if path else base.rstrip("/")
    request = Request(f"{endpoint}{suffix}", headers=merged)
    with urlopen(request, timeout=REQUEST_TIMEOUT_SEC) as response:
        return json.loads(response.read(2_000_000))


def audius(path, **params):
    key = os.getenv("AUDIUS_API_KEY", "").strip()
    headers = {"x-api-key": key} if key else {}
    return get_json(AUDIUS, path, {"app_name": APP_NAME, **params}, headers)["data"]


def jamendo(path, **params):
    client_id = jamendo_client_id()
    if not client_id:
        raise ValueError("JAMENDO_CLIENT_ID is not configured")
    payload = get_json(JAMENDO, path, {"client_id": client_id, **params})
    if payload.get("headers", {}).get("code") != 0:
        raise ValueError("Jamendo API rejected the request")
    return payload["results"]


def audius_tracks(items):
    for item in items:
        track_id = str(item.get("id", ""))
        if (not re.fullmatch(r"[A-Za-z0-9]+", track_id)
                or item.get("is_streamable") is False
                or item.get("stream_conditions")
                or (item.get("access") or {}).get("stream") is False):
            continue
        yield {
            "id": f"audius_{track_id}", "source": "audius",
            "title": item.get("title") or "Audius track",
            "artist": (item.get("user") or {}).get("name") or "Audius",
            "duration": item.get("duration") or 0,
            "thumbnail": (item.get("artwork") or {}).get("150x150"),
        }


def jamendo_tracks(items):
    for item in items:
        track_id = str(item.get("id", ""))
        audio_url = item.get("audio") or ""
        parsed = urlsplit(audio_url)
        host = parsed.hostname or ""
        if not track_id.isascii() or not track_id.isdecimal():
            continue
        if parsed.scheme not in {"http", "https"} or not host.endswith(".jamendo.com"):
            continue
        yield {
            "id": f"jamendo_{track_id}", "source": "jamendo",
            "title": item.get("name") or "Jamendo track",
            "artist": item.get("artist_name") or "Jamendo",
            "duration": int(item.get("duration") or 0),
            "thumbnail": item.get("image") or item.get("album_image"),
            "audio_url": parsed._replace(scheme="https").geturl(),
        }


def _archive_safe_id(value):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", value)[:80]


def archive_item_tracks(identifier, meta=None, files=None, limit=10):
    """Turn one Internet Archive item into streamable HTML5 tracks."""
    ident = str(identifier or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{1,100}", ident):
        return []
    if meta is None or files is None:
        payload = get_json(ARCHIVE, f"metadata/{ident}", {})
        meta = payload.get("metadata") or {}
        files = payload.get("files") or []
    creator = meta.get("creator")
    if isinstance(creator, list):
        creator = creator[0] if creator else "Internet Archive"
    artist = creator or "Internet Archive"
    album = meta.get("title") or ident
    candidates = []
    for item in files:
        name = str(item.get("name") or "")
        fmt = str(item.get("format") or "")
        low = name.lower()
        if low.endswith((".jpg", ".png", ".gif", ".xml", ".txt", ".pdf", ".sqlite")):
            continue
        if fmt not in ARCHIVE_AUDIO_FORMATS and not low.endswith((".mp3", ".ogg", ".m4a", ".opus", ".flac")):
            continue
        if not name or ".." in name or name.startswith("/"):
            continue
        length = item.get("length")
        try:
            duration = int(float(length)) if length not in (None, "") else 0
        except (TypeError, ValueError):
            duration = 0
        title = name.rsplit("/", 1)[-1]
        for ext in (".mp3", ".ogg", ".m4a", ".opus", ".flac", ".mp4"):
            if title.lower().endswith(ext):
                title = title[: -len(ext)]
                break
        # Prefer mobile-friendly containers (mp3/m4a) over flac/ogg when ranking.
        if low.endswith(".mp3") or "mp3" in fmt.lower():
            rank = 0
        elif low.endswith(".m4a") or "mpeg-4" in fmt.lower():
            rank = 1
        elif low.endswith(".ogg") or "ogg" in fmt.lower():
            rank = 2
        else:
            rank = 3
        audio_url = f"{ARCHIVE}/download/{ident}/{quote(name)}"
        candidates.append((rank, {
            "id": f"archive_{_archive_safe_id(ident)}__{_archive_safe_id(name)}",
            "source": "archive",
            "title": title or album,
            "artist": artist,
            "duration": duration,
            "thumbnail": f"{ARCHIVE}/services/img/{ident}",
            "audio_url": audio_url,
        }))
    candidates.sort(key=lambda row: row[0])
    return [track for _, track in candidates[: max(1, min(int(limit or 10), 20))]]


def archive_search(query, limit=10):
    """Public Internet Archive audio search — no API key, HTML5 streams."""
    cap = max(1, min(int(limit or SEARCH_LIMIT), 20))
    cleaned = " ".join(str(query or "").split())
    if not cleaned:
        return []
    payload = get_json(ARCHIVE, "advancedsearch.php", {
        "q": f"({cleaned}) AND mediatype:(audio)",
        "fl[]": ["identifier", "title", "creator"],
        "rows": min(8, cap),
        "page": 1,
        "output": "json",
    })
    docs = ((payload.get("response") or {}).get("docs")) or []
    collected = []
    seen = set()
    # Prefer exact-ish title hits first when present in docs.
    for doc in docs:
        ident = doc.get("identifier")
        if not ident or ident in seen:
            continue
        seen.add(ident)
        try:
            item_meta = get_json(ARCHIVE, f"metadata/{ident}", {})
        except Exception:
            continue
        for track in archive_item_tracks(
            ident,
            meta=item_meta.get("metadata") or {},
            files=item_meta.get("files") or [],
            limit=max(1, cap - len(collected)),
        ):
            collected.append(track)
            if len(collected) >= cap:
                return collected[:cap]
    return collected[:cap]


def search(source, query, limit=None):
    cap = max(1, min(int(limit or SEARCH_LIMIT), 20))
    if source == "audius":
        return list(audius_tracks(audius("tracks/search", query=query, limit=cap)))[:cap]
    if source == "archive":
        return archive_search(query, cap)
    # This Jamendo app responds to `fulltext` (not `search` / `namesearch`).
    return list(jamendo_tracks(jamendo(
        "tracks/",
        fulltext=query,
        limit=cap,
        imagesize=150,
        audioformat="mp32",
    )))[:cap]


def search_free(query, limit=None):
    """Audius + Archive + Jamendo (if configured) in parallel; title matches rank first."""
    cap = max(1, min(int(limit or SEARCH_LIMIT), 20))
    batches = []
    sources = ["audius", "archive"]
    if jamendo_client_id():
        sources.append("jamendo")
    with ThreadPoolExecutor(max_workers=min(3, len(sources))) as pool:
        futures = {pool.submit(search, source, query, cap): source for source in sources}
        for fut in as_completed(futures):
            try:
                batches.extend(fut.result() or [])
            except Exception:
                continue
    needle = " ".join(str(query or "").lower().split())

    def rank(track):
        title = (track.get("title") or "").lower()
        artist = (track.get("artist") or "").lower()
        hit = bool(needle and (needle in title or needle in artist or title in needle))
        source = track.get("source")
        # Prefer title hits, then Audius/Jamendo streams, then Archive.
        provider = 0 if source in {"audius", "jamendo"} else 1
        return (0 if hit else 1, provider)

    seen = set()
    out = []
    for track in sorted(batches, key=rank):
        tid = track.get("id")
        if not tid or tid in seen:
            continue
        seen.add(tid)
        out.append(track)
        if len(out) >= cap:
            break
    return out


# Home Discover defaults to Telugu / India; still Audius-only (no local music DB).
DISCOVER_REGIONS = {
    "te": (
        "Telugu picks",
        [
            "telugu songs",
            "sid sriram telugu",
            "india telugu",
        ],
    ),
    "hi": (
        "Hindi picks",
        ["bollywood songs", "hindi songs", "arijit singh"],
    ),
    "ta": (
        "Tamil picks",
        ["tamil songs", "kollywood", "anirudh"],
    ),
    "in": (
        "India picks",
        ["indian music", "bollywood", "telugu songs"],
    ),
    "en": (
        "Free to play",
        [],  # empty → global Audius trending
    ),
}


def audius_stream_api_url(track_id):
    if not re.fullmatch(r"[A-Za-z0-9]+", track_id or ""):
        raise ValueError("Invalid Audius track id")
    return f"{AUDIUS}/tracks/{track_id}/stream?{urlencode({'app_name': APP_NAME})}"


def resolve_audius_stream(track_id):
    """Resolve CDN URL so the browser can stream without an extra redirect hop."""
    api_url = audius_stream_api_url(track_id)
    request = Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    opener = build_opener(_NoRedirect)
    try:
        opener.open(request, timeout=REQUEST_TIMEOUT_SEC)
    except HTTPError as exc:
        if exc.code in {301, 302, 303, 307, 308}:
            location = exc.headers.get("Location") or ""
            parsed = urlsplit(location)
            if parsed.scheme == "https" and parsed.hostname and not parsed.username:
                host = parsed.hostname.lower()
                if host.endswith(".audius.co") or host.endswith(".audius.org"):
                    return location
        raise
    return api_url


def trending(limit=12):
    """Public Audius trending — free HTML5 streams, no local DB."""
    limit = max(1, min(int(limit or 12), 30))
    return list(audius_tracks(audius("tracks/trending", limit=limit)))[:limit]


def feeling_lucky(limit=12):
    limit = max(1, min(int(limit or 12), 30))
    return list(audius_tracks(audius("tracks/feeling-lucky", limit=limit)))[:limit]


def discover(region="te", limit=12):
    """Region-focused Audius feed. One fast query first; parallel fill only if thin."""
    limit = max(1, min(int(limit or 12), 30))
    code = (region or "te").lower().strip()
    if code not in DISCOVER_REGIONS:
        code = "te"
    label, queries = DISCOVER_REGIONS[code]
    if not queries:
        return label, trending(limit)

    seen = set()
    collected = []

    def absorb(batch):
        for track in batch:
            track_id = track.get("id")
            if not track_id or track_id in seen:
                continue
            seen.add(track_id)
            collected.append(track)
            if len(collected) >= limit:
                return True
        return False

    # Fast path: first Telugu/India query alone — avoid serial multi-search latency.
    try:
        primary = search("audius", queries[0], limit=limit)
        absorb(primary)
        if primary:
            return label, collected[:limit]
    except Exception:
        pass

    extras = queries[1:3]
    if extras:
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(search, "audius", query, limit) for query in extras]
            for fut in as_completed(futures):
                try:
                    if absorb(fut.result()):
                        break
                except Exception:
                    continue

    if len(collected) < max(4, limit // 2):
        try:
            absorb(trending(limit))
        except Exception:
            pass
    return label, collected[:limit]


def parse_playlist_link(link):
    text = (link or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_-]{10,100}", text) and text.startswith(("PL", "OL", "LL", "UU", "RD", "SD", "FL")):
        return "youtube", text
    parsed = urlsplit(text)
    if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
        raise ValueError("Paste a playlist link from Audius, Jamendo, or YouTube.")
    host = parsed.hostname
    if host in {"audius.co", "www.audius.co"}:
        if not re.fullmatch(r"/[A-Za-z0-9_-]+/playlist/[A-Za-z0-9_-]+/?", parsed.path):
            raise ValueError("Paste a public Audius playlist link.")
        return "audius", f"https://audius.co{parsed.path.rstrip('/')}"
    if host in {"jamendo.com", "www.jamendo.com"}:
        match = re.fullmatch(r"/playlist/([0-9]+)(?:/[^/]+)?/?", parsed.path)
        if not match:
            raise ValueError("Paste a public Jamendo playlist link.")
        return "jamendo", match[1]
    if host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}:
        playlist_id = parse_qs(parsed.query).get("list", [""])[0]
        if re.fullmatch(r"[A-Za-z0-9_-]{2,100}", playlist_id):
            return "youtube", playlist_id
        raise ValueError("Paste a YouTube link that includes a playlist.")
    raise ValueError("Playlist links are supported from Audius, Jamendo, and YouTube.")


def extract_playlist_links(text, limit=8):
    """Pull up to `limit` playlist URLs/IDs from multi-line paste."""
    raw = (text or "").replace(",", "\n").replace(";", "\n")
    found = []
    seen = set()
    for line in raw.splitlines():
        candidate = line.strip()
        if not candidate:
            continue
        # Prefer explicit URLs inside noisy pasted text.
        url_match = re.search(r"https?://[^\s<>\"']+", candidate)
        token = url_match.group(0) if url_match else candidate
        try:
            source, identifier = parse_playlist_link(token)
        except ValueError:
            continue
        key = f"{source}:{identifier}"
        if key in seen:
            continue
        seen.add(key)
        found.append({"source": source, "identifier": identifier, "link": token})
        if len(found) >= limit:
            break
    return found


def import_playlist(source, identifier):
    if source == "audius":
        playlist = audius("resolve", url=identifier)
        if isinstance(playlist, list):
            playlist = playlist[0] if playlist else {}
        playlist_id = str((playlist or {}).get("id", ""))
        if not re.fullmatch(r"[A-Za-z0-9]+", playlist_id):
            return []
        items = audius(f"playlists/{playlist_id}/tracks", limit=PLAYLIST_LIMIT)
        return list(audius_tracks(items[:PLAYLIST_LIMIT]))
    playlists = jamendo("playlists/tracks/", id=identifier, limit=1,
                        track_type="single albumtrack", imagesize=150, order="track_position_asc",
                        positionbetween=f"1_{PLAYLIST_LIMIT}")
    return list(jamendo_tracks(playlists[0].get("tracks", [])[:PLAYLIST_LIMIT])) if playlists else []
