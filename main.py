import os
import re
import base64
import tempfile
import shutil
from urllib.parse import urlparse, parse_qs
import httpx
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse, StreamingResponse
from starlette.background import BackgroundTask
import yt_dlp

app = FastAPI(title="PulseMusic API", version="1.7")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

COOKIE_PATH = "/tmp/yt_cookies.txt"

DEFAULT_COBALT_INSTANCES = [
    "https://api.cobalt.tools",
    "https://cobalt-api.kwiatekmiki.com",
    "https://cobalt-backend.canine.tools",
]

CLIENT_PRESETS = [
    ["tv_embedded", "web_embedded", "mweb"],
    ["android", "ios"],
    ["web", "mweb"],
    None,
]


def get_cobalt_instances() -> list[str]:
    custom = os.environ.get("COBALT_API_URLS", "").strip()
    if custom:
        urls = [u.strip().rstrip("/") for u in custom.split(",") if u.strip()]
        if urls:
            return urls
    return DEFAULT_COBALT_INSTANCES


def load_cookies() -> bool:
    b64_data = os.environ.get("YT_COOKIES_BASE64", "").strip()
    if not b64_data:
        return False
    try:
        decoded = base64.b64decode(b64_data)
        with open(COOKIE_PATH, "wb") as f:
            f.write(decoded)
        return os.path.exists(COOKIE_PATH) and os.path.getsize(COOKIE_PATH) > 0
    except Exception:
        return False


def get_base_ydl_opts(use_cookies: bool, clients: list[str] | None = None) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "geo_bypass": True,
    }
    if use_cookies and os.path.exists(COOKIE_PATH):
        opts["cookiefile"] = COOKIE_PATH
    if clients:
        opts["extractor_args"] = {
            "youtube": {
                "player_client": clients,
            }
        }
    return opts


def normalize_target(url: str | None = None, video_id: str | None = None) -> tuple[str, str]:
    if url and url.strip():
        raw = url.strip()
        if re.fullmatch(r"[A-Za-z0-9_-]{11}", raw):
            return raw, f"https://www.youtube.com/watch?v={raw}"
        parsed = urlparse(raw)
        vid = video_id
        if not vid and "v" in parse_qs(parsed.query):
            vid = parse_qs(parsed.query)["v"][0]
        if not vid and parsed.netloc.endswith("youtu.be"):
            vid = parsed.path.lstrip("/").split("/")[0]
        return vid or "audio", raw

    if video_id and video_id.strip():
        vid = video_id.strip()
        return vid, f"https://www.youtube.com/watch?v={vid}"

    raise HTTPException(status_code=400, detail="Parameter url atau video_id wajib diisi")


def extract_with_fallback_clients(target_url: str, cookies_ready: bool, extra_opts: dict | None = None, download: bool = False):
    attempts = []
    cookie_modes = [True, False] if cookies_ready else [False]
    last_err = None

    for use_cookie in cookie_modes:
        for clients in CLIENT_PRESETS:
            ydl_opts = get_base_ydl_opts(use_cookie, clients)
            if extra_opts:
                ydl_opts.update(extra_opts)
            try:
                with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                    info = ydl.extract_info(target_url, download=download)
                    if info:
                        return info, ydl
            except Exception as e:
                last_err = e
                attempts.append(f"cookie={use_cookie},clients={clients}: {str(e)[:120]}")

    raise RuntimeError(f"{last_err} | attempts={attempts[:4]}")


async def download_via_cobalt(target_url: str, temp_dir: str, fallback_name: str) -> str:
    headers = {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/131.0.0.0 Mobile Safari/537.36",
    }
    payload = {
        "url": target_url,
        "downloadMode": "audio",
        "audioFormat": "mp3",
        "audioBitrate": "320",
    }

    last_err = "Semua instance Cobalt gagal merespons"
    async with httpx.AsyncClient(timeout=45.0, follow_redirects=True) as client:
        for base_url in get_cobalt_instances():
            try:
                resp = await client.post(f"{base_url}/", json=payload, headers=headers)
                if resp.status_code not in (200, 201):
                    last_err = f"{base_url} HTTP {resp.status_code}: {resp.text[:160]}"
                    continue

                data = resp.json()
                status = data.get("status")
                media_url = data.get("url")
                filename = data.get("filename") or f"{fallback_name}.mp3"

                if status in ("tunnel", "redirect", "stream") and media_url:
                    audio_resp = await client.get(media_url, headers={"User-Agent": headers["User-Agent"]})
                    if audio_resp.status_code in (200, 206) and len(audio_resp.content) > 1024:
                        safe_name = re.sub(r'[\\/:*?"<>|]', "_", filename)
                        if not safe_name.lower().endswith((".mp3", ".m4a", ".ogg", ".opus", ".webm")):
                            safe_name += ".mp3"
                        out_path = os.path.join(temp_dir, safe_name)
                        with open(out_path, "wb") as f:
                            f.write(audio_resp.content)
                        return out_path
                    last_err = f"{base_url} gagal mengunduh stream media (HTTP {audio_resp.status_code})"
                else:
                    last_err = f"{base_url} status={status}: {data.get('error') or data}"
            except Exception as e:
                last_err = f"{base_url} error: {str(e)}"

    raise RuntimeError(last_err)


@app.get("/")
def root():
    cookies_ready = load_cookies()
    return {
        "status": "ok",
        "service": "PulseMusic API v1.7",
        "cookies_loaded": cookies_ready,
        "multi_client_fallback": True,
    }


@app.get("/formats")
def list_formats(
    url: str | None = Query(default=None),
    video_id: str | None = Query(default=None),
    no_cookie: int = Query(default=0),
):
    _, target_url = normalize_target(url=url, video_id=video_id)
    cookies_ready = False if no_cookie == 1 else load_cookies()
    try:
        info, _ = extract_with_fallback_clients(target_url, cookies_ready, download=False)
        fmts = []
        for f in info.get("formats") or []:
            fmts.append({
                "format_id": f.get("format_id"),
                "ext": f.get("ext"),
                "acodec": f.get("acodec"),
                "vcodec": f.get("vcodec"),
                "abr": f.get("abr"),
                "format_note": f.get("format_note"),
            })
        return {"title": info.get("title"), "formats": fmts}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(15, ge=1, le=30)):
    cookies_ready = load_cookies()
    ydl_opts = get_base_ydl_opts(cookies_ready, ["web", "mweb"])
    ydl_opts["extract_flat"] = True

    query = f"ytsearch{limit}:{q}"
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(query, download=False)
            entries = info.get("entries", []) if info else []
            results = []
            for item in entries:
                if not item:
                    continue
                vid = item.get("id")
                if not vid:
                    continue
                thumbnails = item.get("thumbnails") or []
                thumb_url = thumbnails[-1]["url"] if thumbnails else f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
                results.append({
                    "id": vid,
                    "title": item.get("title", "Unknown Title"),
                    "artist": item.get("uploader") or item.get("channel") or "Unknown Artist",
                    "duration": item.get("duration") or 0,
                    "thumbnail": thumb_url,
                    "url": f"https://www.youtube.com/watch?v={vid}",
                })
            return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


def _pick_audio_stream_url(info: dict) -> tuple[str | None, str]:
    formats = info.get("formats") or []
    audio_only = [
        f for f in formats
        if f.get("acodec") not in (None, "none")
        and f.get("vcodec") in (None, "none")
        and f.get("url")
    ]
    if audio_only:
        audio_only.sort(key=lambda x: (x.get("ext") == "m4a", x.get("abr") or 0))
        chosen = audio_only[-1]
        return chosen["url"], chosen.get("ext") or "m4a"

    any_audio = [
        f for f in formats
        if f.get("acodec") not in (None, "none") and f.get("url")
    ]
    if any_audio:
        any_audio.sort(key=lambda x: x.get("abr") or 0)
        chosen = any_audio[-1]
        return chosen["url"], chosen.get("ext") or "mp4"

    direct = info.get("url")
    if direct:
        return direct, info.get("ext") or "m4a"
    return None, "m4a"


async def _proxy_or_redirect_stream(url: str | None = None, video_id: str | None = None, mode: str = "proxy"):
    vid, target_url = normalize_target(url=url, video_id=video_id)
    cookies_ready = load_cookies()

    try:
        info, _ = extract_with_fallback_clients(
            target_url,
            cookies_ready,
            extra_opts={"format": "ba/b"},
            download=False,
        )
        stream_url, ext = _pick_audio_stream_url(info)
        if not stream_url:
            raise HTTPException(status_code=404, detail="Stream URL tidak ditemukan")

        if mode == "json":
            return {
                "id": vid,
                "title": info.get("title"),
                "stream_url": stream_url,
                "ext": ext,
            }
        if mode == "redirect":
            return RedirectResponse(url=stream_url, status_code=302)

        # Default: proxy audio bytes directly so ExoPlayer doesn't fail on IP-locked googlevideo URLs
        http_headers = info.get("http_headers") or {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"
        }
        mime_map = {
            "m4a": "audio/mp4",
            "mp4": "audio/mp4",
            "webm": "audio/webm",
            "opus": "audio/ogg",
            "ogg": "audio/ogg",
            "mp3": "audio/mpeg",
        }
        media_type = mime_map.get(ext.lower(), "audio/mp4")

        async def iter_audio():
            async with httpx.AsyncClient(timeout=None, follow_redirects=True) as client:
                async with client.stream("GET", stream_url, headers=http_headers) as resp:
                    resp.raise_for_status()
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        yield chunk

        return StreamingResponse(iter_audio(), media_type=media_type)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/stream")
async def stream_query(
    url: str | None = Query(default=None),
    video_id: str | None = Query(default=None),
    mode: str = Query(default="proxy"),
):
    return await _proxy_or_redirect_stream(url=url, video_id=video_id, mode=mode)


@app.get("/stream/{video_id}")
async def stream_path(video_id: str, mode: str = Query(default="proxy")):
    return await _proxy_or_redirect_stream(video_id=video_id, mode=mode)


async def _perform_download(url: str | None = None, video_id: str | None = None):
    vid, target_url = normalize_target(url=url, video_id=video_id)
    cookies_ready = load_cookies()
    temp_dir = tempfile.mkdtemp(prefix="pulsemusic_")
    out_tmpl = os.path.join(temp_dir, "%(title)s.%(ext)s")

    ytdlp_error = None
    try:
        info, ydl = extract_with_fallback_clients(
            target_url,
            cookies_ready,
            extra_opts={
                "format": "ba/b",
                "outtmpl": out_tmpl,
                "noplaylist": True,
            },
            download=True,
        )
        downloaded_file = ydl.prepare_filename(info)
        if not os.path.exists(downloaded_file):
            files = os.listdir(temp_dir)
            if files:
                downloaded_file = os.path.join(temp_dir, files[0])

        if os.path.exists(downloaded_file) and os.path.getsize(downloaded_file) > 0:
            filename = os.path.basename(downloaded_file)
            return FileResponse(
                path=downloaded_file,
                filename=filename,
                media_type="application/octet-stream",
                background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
            )
        ytdlp_error = "File yt-dlp kosong"
    except Exception as e:
        ytdlp_error = str(e)

    try:
        cobalt_file = await download_via_cobalt(target_url, temp_dir, vid)
        filename = os.path.basename(cobalt_file)
        return FileResponse(
            path=cobalt_file,
            filename=filename,
            media_type="audio/mpeg",
            background=BackgroundTask(shutil.rmtree, temp_dir, ignore_errors=True),
        )
    except Exception as cobalt_err:
        shutil.rmtree(temp_dir, ignore_errors=True)
        raise HTTPException(
            status_code=500,
            detail=f"yt-dlp gagal ({ytdlp_error}) | Cobalt MP3 fallback gagal ({cobalt_err})",
        )


@app.get("/download")
async def download_query(url: str | None = Query(default=None), video_id: str | None = Query(default=None)):
    return await _perform_download(url=url, video_id=video_id)


@app.get("/download/{video_id}")
async def download_path(video_id: str):
    return await _perform_download(video_id=video_id)
