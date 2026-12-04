import base64
import json
import os
import tempfile
import urllib.parse
import urllib.request
from urllib.parse import quote
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import yt_dlp

app = FastAPI(title="PulseMusic API", version="1.2.0")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

DOWNLOAD_DIR = os.getenv("DOWNLOAD_DIR", "/tmp/pulsemusic_downloads")
os.makedirs(DOWNLOAD_DIR, exist_ok=True)

COOKIES_PATH = os.path.join(tempfile.gettempdir(), "yt_cookies.txt")


def get_cookiefile():
    if os.path.exists("cookies.txt") and os.path.getsize("cookies.txt") > 0:
        return "cookies.txt"
    b64 = os.getenv("YT_COOKIES_BASE64", "").strip()
    if b64:
        try:
            with open(COOKIES_PATH, "wb") as f:
                f.write(base64.b64decode(b64))
            return COOKIES_PATH
        except Exception:
            pass
    raw_txt = os.getenv("YT_COOKIES_TXT", "").strip()
    if raw_txt:
        with open(COOKIES_PATH, "w", encoding="utf-8") as f:
            f.write(raw_txt)
        return COOKIES_PATH
    return None


def build_ydl_opts(client_mode: str = "tv_embedded"):
    opts = {
        "quiet": True,
        "no_warnings": True,
        "nocheckcertificate": True,
        "extractor_args": {
            "youtube": {
                "player_client": [client_mode],
            }
        },
        "http_headers": {
            "User-Agent": (
                "Mozilla/5.0 (SMART-TV; LINUX; Tizen 7.0) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "SamsungBrowser/6.0 TV Safari/537.36"
            ),
            "Accept-Language": "en-US,en;q=0.9",
        },
    }
    cookiefile = get_cookiefile()
    if cookiefile:
        opts["cookiefile"] = cookiefile
    return opts


def extract_video_id(url: str) -> str:
    try:
        parsed = urllib.parse.urlparse(url)
        qs = urllib.parse.parse_qs(parsed.query)
        if "v" in qs and qs["v"]:
            return qs["v"][0]
        if parsed.netloc.endswith("youtu.be"):
            return parsed.path.lstrip("/")
    except Exception:
        pass
    return ""


def fetch_via_piped_or_invidious(url: str):
    """Fallback resolver via public Piped / Invidious audio stream APIs when YouTube blocks datacenter IP."""
    vid = extract_video_id(url)
    if not vid:
        return None
    piped_instances = [
        "https://pipedapi.kavin.rocks",
        "https://pipedapi.adminforge.de",
        "https://pipedapi-libre.kavin.rocks",
    ]
    for base in piped_instances:
        try:
            req = urllib.request.Request(
                f"{base}/streams/{vid}",
                headers={"User-Agent": "PulseMusicAPI/1.2"},
            )
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                audio_streams = data.get("audioStreams") or []
                audio_streams = [
                    s for s in audio_streams
                    if s.get("url") and not s.get("url", "").endswith(".m3u8")
                ]
                if audio_streams:
                    audio_streams.sort(key=lambda s: int(s.get("bitrate") or 0), reverse=True)
                    chosen = audio_streams[0]
                    ext = ".m4a" if "mp4" in str(chosen.get("mimeType", "")).lower() else ".webm"
                    return {
                        "url": chosen["url"],
                        "title": data.get("title") or vid,
                        "ext": ext,
                    }
        except Exception:
            continue
    return None


@app.get("/")
def health():
    return {
        "status": "ok",
        "service": "PulseMusic API v1.2",
        "cookies_loaded": bool(get_cookiefile()),
    }


@app.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(12, ge=1, le=25)):
    ydl_opts = {
        "quiet": True,
        "no_warnings": True,
        "extract_flat": True,
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(f"ytsearch{limit}:{q}", download=False)
            entries = (info or {}).get("entries") or []
            results = []
            for idx, entry in enumerate(entries):
                if not entry:
                    continue
                vid_id = str(entry.get("id") or f"yt_{idx}")
                title = str(entry.get("title") or "Unknown Title")
                artist = str(entry.get("uploader") or entry.get("channel") or "Unknown Artist")
                duration = int(entry.get("duration") or 0)
                webpage_url = str(entry.get("url") or f"https://www.youtube.com/watch?v={vid_id}")
                if not webpage_url.startswith("http"):
                    webpage_url = f"https://www.youtube.com/watch?v={vid_id}"
                results.append({
                    "id": vid_id,
                    "title": title,
                    "artist": artist,
                    "duration": duration,
                    "url": webpage_url,
                })
            return {"results": results}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Search error: {e}")


@app.get("/stream")
def stream(url: str = Query(..., min_length=5)):
    last_err = None
    for client_mode in ["tv_embedded", "ios", "android_vr", "mweb"]:
        try:
            ydl_opts = {
                **build_ydl_opts(client_mode),
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "noplaylist": True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=False)
                direct_url = (info or {}).get("url")
                if not direct_url and (info or {}).get("formats"):
                    audio_fmts = [f for f in info["formats"] if f.get("acodec") != "none" and f.get("url")]
                    if audio_fmts:
                        direct_url = audio_fmts[-1]["url"]
                if direct_url:
                    return JSONResponse({"stream_url": direct_url, "url": direct_url})
        except Exception as e:
            last_err = e

    fb = fetch_via_piped_or_invidious(url)
    if fb and fb.get("url"):
        return JSONResponse({"stream_url": fb["url"], "url": fb["url"], "source": "fallback"})

    raise HTTPException(status_code=500, detail=f"Stream resolve error: {last_err}")


@app.get("/download")
def download(url: str = Query(..., min_length=5)):
    last_err = None
    for client_mode in ["tv_embedded", "ios", "android_vr", "mweb"]:
        out_template = os.path.join(DOWNLOAD_DIR, f"%(id)s_{client_mode}.%(ext)s")
        try:
            ydl_opts = {
                **build_ydl_opts(client_mode),
                "format": "bestaudio[ext=m4a]/bestaudio/best",
                "outtmpl": out_template,
                "noplaylist": True,
            }
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info = ydl.extract_info(url, download=True)
                prepared = ydl.prepare_filename(info)
                file_path = prepared if os.path.exists(prepared) else None
                if not file_path:
                    vid_id = str((info or {}).get("id") or "")
                    for fn in os.listdir(DOWNLOAD_DIR):
                        if vid_id and fn.startswith(vid_id):
                            file_path = os.path.join(DOWNLOAD_DIR, fn)
                            break
                if file_path and os.path.exists(file_path) and os.path.getsize(file_path) > 0:
                    title = str((info or {}).get("title") or "audio").replace('"', "").replace("/", "_")
                    ext = os.path.splitext(file_path)[1] or ".m4a"
                    safe_name = f"{title[:70]}{ext}"
                    media_type = "audio/mp4" if ext == ".m4a" else "application/octet-stream"
                    return FileResponse(
                        path=file_path,
                        media_type=media_type,
                        filename=safe_name,
                        headers={"Content-Disposition": f'attachment; filename="{quote(safe_name)}"'},
                    )
        except Exception as e:
            last_err = e

    # Fallback: download directly from resolved Piped audio stream
    fb = fetch_via_piped_or_invidious(url)
    if fb and fb.get("url"):
        try:
            vid = extract_video_id(url) or "track"
            ext = fb.get("ext") or ".m4a"
            out_path = os.path.join(DOWNLOAD_DIR, f"{vid}_fb{ext}")
            req = urllib.request.Request(fb["url"], headers={"User-Agent": "PulseMusicAPI/1.2"})
            with urllib.request.urlopen(req, timeout=60) as resp, open(out_path, "wb") as out_f:
                out_f.write(resp.read())
            if os.path.exists(out_path) and os.path.getsize(out_path) > 0:
                safe_name = f"{str(fb.get('title') or vid)[:70]}{ext}"
                media_type = "audio/mp4" if ext == ".m4a" else "audio/webm"
                return FileResponse(
                    path=out_path,
                    media_type=media_type,
                    filename=safe_name,
                    headers={"Content-Disposition": f'attachment; filename="{quote(safe_name)}"'},
                )
        except Exception as fb_err:
            last_err = fb_err

    raise HTTPException(status_code=500, detail=f"Download error: {last_err}")
