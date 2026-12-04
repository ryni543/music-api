import os
import re
import base64
import tempfile
import shutil
from urllib.parse import urlparse, parse_qs
import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask
import yt_dlp

app = FastAPI(title="PulseMusic API", version="1.6")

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


def get_base_ydl_opts(cookies_ready: bool) -> dict:
    opts = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "geo_bypass": True,
    }
    if cookies_ready and os.path.exists(COOKIE_PATH):
        opts["cookiefile"] = COOKIE_PATH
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
        "service": "PulseMusic API v1.6",
        "cookies_loaded": cookies_ready,
        "cobalt_fallback": True,
    }


@app.get("/formats")
def list_formats(url: str | None = Query(default=None), video_id: str | None = Query(default=None)):
    _, target_url = normalize_target(url=url, video_id=video_id)
    cookies_ready = load_cookies()
    ydl_opts = get_base_ydl_opts(cookies_ready)
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_url, download=False)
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
    ydl_opts = get_base_ydl_opts(cookies_ready)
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


def _resolve_stream(url: str | None = None, video_id: str | None = None):
    vid, target_url = normalize_target(url=url, video_id=video_id)
    cookies_ready = load_cookies()
    ydl_opts = get_base_ydl_opts(cookies_ready)
    ydl_opts["format"] = "ba/b"

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_url, download=False)
            stream_url = info.get("url")
            if not stream_url:
                formats = info.get("formats") or []
                audio_formats = [f for f in formats if f.get("acodec") != "none" and f.get("url")]
                if audio_formats:
                    stream_url = audio_formats[-1]["url"]
            if not stream_url:
                raise HTTPException(status_code=404, detail="Stream URL tidak ditemukan")
            return {
                "id": vid,
                "title": info.get("title"),
                "stream_url": stream_url,
                "ext": info.get("ext", "m4a"),
            }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/stream")
def stream_query(url: str | None = Query(default=None), video_id: str | None = Query(default=None)):
    return _resolve_stream(url=url, video_id=video_id)


@app.get("/stream/{video_id}")
def stream_path(video_id: str):
    return _resolve_stream(video_id=video_id)


async def _perform_download(url: str | None = None, video_id: str | None = None):
    vid, target_url = normalize_target(url=url, video_id=video_id)
    cookies_ready = load_cookies()
    temp_dir = tempfile.mkdtemp(prefix="pulsemusic_")
    out_tmpl = os.path.join(temp_dir, "%(title)s.%(ext)s")

    ydl_opts = get_base_ydl_opts(cookies_ready)
    ydl_opts.update({
        "format": "ba/b",
        "outtmpl": out_tmpl,
        "noplaylist": True,
    })

    ytdlp_error = None
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(target_url, download=True)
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
