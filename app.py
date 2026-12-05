from __future__ import annotations

import ctypes
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import uuid
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file
import yt_dlp

BASE_DIR = Path(__file__).resolve().parent

if sys.stdout is None or sys.stderr is None:
    log_path = BASE_DIR / "app.log"
    log_file = open(log_path, "a", encoding="utf-8", buffering=1)
    if sys.stdout is None:
        sys.stdout = log_file
    if sys.stderr is None:
        sys.stderr = log_file


def get_windows_videos_dir() -> Path | None:
    """Return the current user's Windows Videos folder via SHGetKnownFolderPath."""
    if os.name != "nt":
        return None
    try:
        guid_bytes = uuid.UUID("{18989B1D-99B5-455B-841C-AB7C74E4DDFC}").bytes_le
        guid_buf = ctypes.create_string_buffer(guid_bytes)
        path_ptr = ctypes.c_wchar_p()
        hr = ctypes.windll.shell32.SHGetKnownFolderPath(
            guid_buf, 0, None, ctypes.byref(path_ptr)
        )
        if hr == 0 and path_ptr.value:
            resolved = Path(path_ptr.value)
            ctypes.windll.ole32.CoTaskMemFree(path_ptr)
            return resolved
    except Exception:
        pass
    fallback = Path.home() / "Videos"
    return fallback


def get_default_downloads_dir() -> Path:
    if os.name == "nt":
        videos_dir = get_windows_videos_dir()
        if videos_dir:
            videos_dir.mkdir(parents=True, exist_ok=True)
            return videos_dir
    fallback = BASE_DIR / "downloads"
    fallback.mkdir(parents=True, exist_ok=True)
    return fallback


DEFAULT_DOWNLOADS_DIR = get_default_downloads_dir()

app = Flask(__name__)

STANDARD_RESOLUTIONS = [2160, 1440, 1080, 720, 480, 360, 240, 144]
RESOLUTION_LABELS = {
    2160: "2160p (4K)",
    1440: "1440p (2K)",
    1080: "1080p (Full HD)",
    720: "720p (HD)",
    480: "480p (SD)",
    360: "360p",
    240: "240p",
    144: "144p",
}
LANGUAGE_NAMES = {
    "pt": "Português",
    "pt-br": "Português (Brasil)",
    "pt-pt": "Português (Portugal)",
    "en": "Inglês",
    "en-us": "Inglês (EUA)",
    "en-gb": "Inglês (Reino Unido)",
    "es": "Espanhol",
    "es-419": "Espanhol (América Latina)",
    "fr": "Francês",
    "de": "Alemão",
    "it": "Italiano",
    "ja": "Japonês",
    "ko": "Coreano",
    "zh": "Chinês",
    "zh-hans": "Chinês (Simplificado)",
    "zh-hant": "Chinês (Tradicional)",
    "ru": "Russo",
}
PRIORITY_AUTO_SUBS = ["pt", "pt-BR", "pt-PT", "en", "es", "fr", "de", "it", "ja", "ko"]
LANG_CODE_RE = re.compile(r"^[a-zA-Z0-9_-]{1,20}$")


@dataclass
class DownloadJob:
    job_id: str
    url: str
    resolution: str
    output_dir: str
    audio_lang: str = "default"
    subtitle_lang: str = "none"
    status: str = "queued"
    percent: float = 0.0
    speed: str = ""
    eta: str = ""
    title: str = ""
    filepath: str | None = None
    filename: str | None = None
    error: str | None = None
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def to_dict(self) -> dict[str, Any]:
        with self._lock:
            return {
                "job_id": self.job_id,
                "url": self.url,
                "resolution": self.resolution,
                "audio_lang": self.audio_lang,
                "subtitle_lang": self.subtitle_lang,
                "output_dir": self.output_dir,
                "status": self.status,
                "percent": round(self.percent, 1),
                "speed": self.speed,
                "eta": self.eta,
                "title": self.title,
                "filename": self.filename,
                "filepath": self.filepath,
                "download_url": f"/api/file/{self.job_id}" if self.status == "completed" and self.filepath else None,
                "error": self.error,
            }


JOBS: dict[str, DownloadJob] = {}
JOBS_LOCK = threading.Lock()


def is_valid_youtube_url(url: str) -> bool:
    """Validate that the URL points to YouTube."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"}:
        return False
    host = (parsed.hostname or "").lower()
    allowed_hosts = {
        "youtube.com",
        "www.youtube.com",
        "m.youtube.com",
        "music.youtube.com",
        "youtu.be",
        "www.youtu.be",
    }
    return host in allowed_hosts


def format_duration(seconds: int | float | None) -> str:
    if not seconds:
        return "--:--"
    total = int(seconds)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_speed(speed_bytes: float | None) -> str:
    if not speed_bytes or speed_bytes <= 0:
        return ""
    if speed_bytes >= 1024 * 1024:
        return f"{speed_bytes / (1024 * 1024):.1f} MB/s"
    return f"{speed_bytes / 1024:.0f} KB/s"


def format_eta(eta_seconds: int | float | None) -> str:
    if eta_seconds is None or eta_seconds < 0:
        return ""
    total = int(eta_seconds)
    mins, secs = divmod(total, 60)
    if mins > 0:
        return f"{mins}m {secs:02d}s"
    return f"{secs}s"


def sanitize_resolution(resolution: str) -> str:
    res = (resolution or "best").strip().lower()
    if res == "best":
        return "best"
    if res.isdigit() and int(res) in STANDARD_RESOLUTIONS:
        return res
    raise ValueError("Resolução inválida. Escolha entre as resoluções suportadas.")


def extract_available_resolutions(info: dict[str, Any]) -> list[dict[str, Any]]:
    formats = info.get("formats") or []
    heights = set()
    for fmt in formats:
        vcodec = fmt.get("vcodec")
        height = fmt.get("height")
        if vcodec and vcodec != "none" and isinstance(height, int) and height > 0:
            heights.add(height)

    options: list[dict[str, Any]] = [
        {"value": "best", "label": "Melhor qualidade disponível (MP4)"}
    ]
    matched_heights = [h for h in STANDARD_RESOLUTIONS if h in heights]
    if not matched_heights and heights:
        max_h = max(heights)
        matched_heights = [h for h in STANDARD_RESOLUTIONS if h <= max_h]

    for h in matched_heights:
        options.append({
            "value": str(h),
            "label": RESOLUTION_LABELS.get(h, f"{h}p"),
        })
    return options


def format_lang_label(code: str, suffix: str = "") -> str:
    base = LANGUAGE_NAMES.get(code.lower(), code.upper())
    extra = f" {suffix}" if suffix else ""
    return f"{base}{extra} ({code})"


def sanitize_lang_code(value: str | None, default: str) -> str:
    code = (value or default).strip()
    if code in {"default", "none"}:
        return code
    if not LANG_CODE_RE.match(code):
        raise ValueError("Código de idioma inválido.")
    return code


def extract_available_audio_languages(info: dict[str, Any]) -> list[dict[str, str]]:
    formats = info.get("formats") or []
    seen: dict[str, str] = {}
    for fmt in formats:
        acodec = fmt.get("acodec")
        lang = fmt.get("language")
        if acodec and acodec != "none" and isinstance(lang, str) and lang.strip():
            code = lang.strip()
            if code not in seen and LANG_CODE_RE.match(code):
                note = str(fmt.get("format_note") or "").strip()
                suffix = "- dublado" if "dub" in note.lower() else ""
                seen[code] = format_lang_label(code, suffix)

    options = [{"value": "default", "label": "Padrão / Original"}]
    for code in sorted(seen.keys(), key=lambda c: (c != "pt", c != "en", seen[c])):
        options.append({"value": code, "label": seen[code]})
    return options


def extract_available_subtitles(info: dict[str, Any]) -> list[dict[str, str]]:
    manual = info.get("subtitles") or {}
    auto = info.get("automatic_captions") or {}
    options = [{"value": "none", "label": "Sem legendas"}]
    added: set[str] = set()

    for code in sorted(manual.keys()):
        if code != "live_chat" and LANG_CODE_RE.match(code):
            options.append({"value": code, "label": format_lang_label(code)})
            added.add(code)

    for code in PRIORITY_AUTO_SUBS:
        if code in auto and code not in added and LANG_CODE_RE.match(code):
            options.append({"value": code, "label": format_lang_label(code, "- automática")})
            added.add(code)

    return options


def build_format_selector(resolution: str, audio_lang: str = "default") -> tuple[str, list[str]]:
    if audio_lang and audio_lang != "default":
        audio_sel = f"bestaudio[language={audio_lang}][ext=m4a]/bestaudio[language={audio_lang}]/bestaudio[ext=m4a]/bestaudio"
    else:
        audio_sel = "bestaudio[ext=m4a]/bestaudio"

    if resolution == "best":
        fmt = f"bestvideo[ext=mp4]+{audio_sel}/bestvideo+{audio_sel}/best[ext=mp4]/best"
        fmt_sort = ["ext:mp4:m4a", "vcodec:h264"]
        return fmt, fmt_sort

    height = int(resolution)
    fmt = (
        f"bestvideo[height<={height}][ext=mp4]+{audio_sel}/"
        f"bestvideo[height<={height}]+{audio_sel}/"
        f"best[height<={height}][ext=mp4]/best[height<={height}]"
    )
    fmt_sort = [f"res:{height}", "ext:mp4:m4a", "vcodec:h264"]
    return fmt, fmt_sort


def resolve_output_dir(raw_path: str | None) -> Path:
    text = (raw_path or "").strip()
    target = Path(text).expanduser() if text else DEFAULT_DOWNLOADS_DIR
    if target.exists() and not target.is_dir():
        raise ValueError("O caminho informado aponta para um arquivo, não uma pasta.")
    try:
        target.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise ValueError(f"Não foi possível acessar ou criar a pasta de destino: {exc}") from exc
    return target.resolve()


def build_base_ydl_opts() -> dict[str, Any]:
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
    }
    if shutil.which("node"):
        opts["js_runtimes"] = {"node": {}}
        opts["remote_components"] = ["ejs:github"]
    return opts


def run_download_job(job: DownloadJob) -> None:
    fmt, fmt_sort = build_format_selector(job.resolution, job.audio_lang)
    job_dir = Path(job.output_dir)
    job_dir.mkdir(parents=True, exist_ok=True)
    outtmpl = str(job_dir / "%(title).120B [%(resolution)s].%(ext)s")

    def progress_hook(data: dict[str, Any]) -> None:
        status = data.get("status")
        with job._lock:
            if status == "downloading":
                job.status = "downloading"
                total = data.get("total_bytes") or data.get("total_bytes_estimate") or 0
                downloaded = data.get("downloaded_bytes") or 0
                if total > 0:
                    job.percent = min(99.0, (downloaded / total) * 100.0)
                else:
                    pct_str = re.sub(r"[^0-9.]", "", str(data.get("_percent_str") or ""))
                    if pct_str:
                        job.percent = min(99.0, float(pct_str))
                job.speed = format_speed(data.get("speed"))
                job.eta = format_eta(data.get("eta"))
            elif status == "finished":
                job.status = "processing"
                job.percent = 99.0
                job.speed = ""
                job.eta = ""

    def postprocessor_hook(data: dict[str, Any]) -> None:
        if data.get("status") == "finished":
            filepath = data.get("info_dict", {}).get("filepath")
            if filepath and Path(filepath).exists():
                with job._lock:
                    job.filepath = filepath
                    job.filename = Path(filepath).name

    ydl_opts: dict[str, Any] = {
        **build_base_ydl_opts(),
        "format": fmt,
        "format_sort": fmt_sort,
        "merge_output_format": "mp4",
        "outtmpl": outtmpl,
        "progress_hooks": [progress_hook],
        "postprocessor_hooks": [postprocessor_hook],
    }

    if job.subtitle_lang and job.subtitle_lang != "none":
        ydl_opts["writesubtitles"] = True
        ydl_opts["writeautomaticsub"] = True
        ydl_opts["subtitleslangs"] = [job.subtitle_lang]
        ydl_opts["subtitlesformat"] = "srt/vtt/best"
        ydl_opts["postprocessors"] = [{"key": "FFmpegEmbedSubtitle"}]

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(job.url, download=True)
            with job._lock:
                job.title = info.get("title") or "Vídeo do YouTube"

            final_path: Path | None = None
            if job.filepath and Path(job.filepath).exists():
                final_path = Path(job.filepath)
            else:
                prepared = Path(ydl.prepare_filename(info))
                mp4_candidate = prepared.with_suffix(".mp4")
                if mp4_candidate.exists():
                    final_path = mp4_candidate
                elif prepared.exists():
                    final_path = prepared
                else:
                    mp4_files = list(job_dir.glob("*.mp4"))
                    if mp4_files:
                        final_path = mp4_files[0]

            if not final_path or not final_path.exists():
                raise RuntimeError("Não foi possível localizar o arquivo MP4 gerado.")

            with job._lock:
                job.filepath = str(final_path)
                job.filename = final_path.name
                job.percent = 100.0
                job.status = "completed"
                job.speed = ""
                job.eta = ""
    except Exception as exc:
        with job._lock:
            job.status = "error"
            job.error = str(exc) or "Erro inesperado ao baixar o vídeo."


@app.get("/")
def index() -> str:
    return render_template("index.html")


@app.get("/api/health")
def health() -> Any:
    return jsonify({
        "ok": True,
        "ffmpeg": bool(shutil.which("ffmpeg")),
        "downloads_dir": str(DEFAULT_DOWNLOADS_DIR),
    })


@app.post("/api/select-folder")
def select_folder() -> Any:
    payload = request.get_json(silent=True) or {}
    initial_dir = str(payload.get("initial_dir") or DEFAULT_DOWNLOADS_DIR).strip()
    if not Path(initial_dir).is_dir():
        initial_dir = str(DEFAULT_DOWNLOADS_DIR)

    script = (
        "import sys, tkinter as tk, tkinter.filedialog as fd; "
        "root = tk.Tk(); root.withdraw(); root.attributes('-topmost', True); "
        "selected = fd.askdirectory(initialdir=sys.argv[1], title='Escolher pasta de destino'); "
        "print(selected or '')"
    )
    try:
        proc = subprocess.run(
            [sys.executable, "-c", script, initial_dir],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode != 0:
            return jsonify({"error": "Não foi possível abrir o seletor de pastas."}), 500
        selected = proc.stdout.strip()
        return jsonify({"path": selected or None})
    except subprocess.TimeoutExpired:
        return jsonify({"error": "Tempo esgotado ao selecionar pasta."}), 408
    except Exception as exc:
        return jsonify({"error": f"Erro ao abrir seletor de pastas: {exc}"}), 500


@app.post("/api/info")
def video_info() -> Any:
    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url") or "").strip()

    if not is_valid_youtube_url(url):
        return jsonify({"error": "Informe uma URL válida do YouTube (youtube.com ou youtu.be)."}), 400

    ydl_opts = {
        **build_base_ydl_opts(),
        "skip_download": True,
    }
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except Exception as exc:
        return jsonify({"error": f"Não foi possível obter informações do vídeo: {exc}"}), 422

    return jsonify({
        "title": info.get("title") or "Vídeo sem título",
        "uploader": info.get("uploader") or info.get("channel") or "Canal desconhecido",
        "duration": format_duration(info.get("duration")),
        "thumbnail": info.get("thumbnail") or "",
        "resolutions": extract_available_resolutions(info),
        "audio_languages": extract_available_audio_languages(info),
        "subtitles": extract_available_subtitles(info),
    })


@app.post("/api/download")
def start_download() -> Any:
    payload = request.get_json(silent=True) or {}
    url = str(payload.get("url") or "").strip()
    resolution_raw = str(payload.get("resolution") or "best")
    audio_lang_raw = payload.get("audio_lang")
    subtitle_lang_raw = payload.get("subtitle_lang")
    output_dir_raw = payload.get("output_dir")

    if not is_valid_youtube_url(url):
        return jsonify({"error": "Informe uma URL válida do YouTube (youtube.com ou youtu.be)."}), 400

    try:
        resolution = sanitize_resolution(resolution_raw)
        audio_lang = sanitize_lang_code(str(audio_lang_raw) if audio_lang_raw is not None else None, "default")
        subtitle_lang = sanitize_lang_code(str(subtitle_lang_raw) if subtitle_lang_raw is not None else None, "none")
        output_dir = resolve_output_dir(str(output_dir_raw) if output_dir_raw is not None else None)
    except ValueError as exc:
        return jsonify({"error": str(exc)}), 400

    job_id = uuid.uuid4().hex[:12]
    job = DownloadJob(
        job_id=job_id,
        url=url,
        resolution=resolution,
        output_dir=str(output_dir),
        audio_lang=audio_lang,
        subtitle_lang=subtitle_lang,
    )
    with JOBS_LOCK:
        JOBS[job_id] = job

    worker = threading.Thread(target=run_download_job, args=(job,), daemon=True)
    worker.start()

    return jsonify({"job_id": job_id, "status": job.status}), 202


@app.get("/api/progress/<job_id>")
def download_progress(job_id: str) -> Any:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job:
        return jsonify({"error": "Download não encontrado."}), 404
    return jsonify(job.to_dict())


@app.get("/api/file/<job_id>")
def download_file(job_id: str) -> Any:
    with JOBS_LOCK:
        job = JOBS.get(job_id)
    if not job or job.status != "completed" or not job.filepath:
        return jsonify({"error": "Arquivo ainda não está disponível."}), 404

    filepath = Path(job.filepath)
    if not filepath.exists():
        return jsonify({"error": "Arquivo não encontrado no disco."}), 404

    return send_file(
        filepath,
        as_attachment=True,
        download_name=filepath.name,
        mimetype="video/mp4",
    )


@app.post("/api/shutdown")
def shutdown_server() -> Any:
    threading.Timer(0.25, lambda: os._exit(0)).start()
    return jsonify({"ok": True, "message": "Servidor encerrado."})


def is_port_in_use(host: str, port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.3)
        return sock.connect_ex((host, port)) == 0


if __name__ == "__main__":
    host = "127.0.0.1"
    port = int(os.environ.get("PORT", "5055"))
    url = f"http://{host}:{port}"

    if is_port_in_use(host, port):
        webbrowser.open(url)
    else:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
        app.run(host=host, port=port, debug=False)
