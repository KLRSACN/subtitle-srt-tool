#!/usr/bin/env python3
"""
Minimal web app for uploading media and downloading generated SRT subtitles.

For public production use, put it behind HTTPS and set GOOGLE_API_KEY as a
server-side environment variable.
"""

from __future__ import annotations

import hmac
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import defaultdict, deque
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

from video_to_subtitles import (
    DEFAULT_LANGUAGE,
    DEFAULT_MODEL,
    ConvertOptions,
    SubtitleError,
    convert_video_to_srt,
)


HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "120"))
WORK_DIR = Path(os.environ.get("WORK_DIR", Path(tempfile.gettempdir()) / "subtitle_web_jobs")).resolve()
RATE_LIMIT_REQUESTS = max(1, int(os.environ.get("RATE_LIMIT_REQUESTS", "5")))
RATE_LIMIT_WINDOW_SECONDS = max(1, int(os.environ.get("RATE_LIMIT_WINDOW_SECONDS", "3600")))
ALLOWED_EXTENSIONS = {
    ".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi", ".mpeg", ".mpg",
    ".wmv", ".flv", ".3gp", ".mp3", ".wav", ".m4a", ".flac", ".aac",
    ".ogg", ".opus", ".wma",
}
ALLOWED_CONTENT_TYPES = {
    "application/ogg", "audio/aac", "audio/flac", "audio/mpeg",
    "audio/mp4", "audio/ogg", "audio/opus", "audio/wav", "audio/webm",
    "audio/x-flac", "audio/x-m4a", "audio/x-ms-wma", "audio/x-wav",
    "video/3gpp", "video/avi", "video/mp4", "video/mpeg",
    "video/quicktime", "video/webm", "video/x-flv", "video/x-m4v",
    "video/x-matroska", "video/x-ms-wmv", "video/x-msvideo",
}


INDEX_HTML = """<!doctype html>
<html lang="zh-Hant">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Lidiya 實驗室專用字幕平台</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #050510;
      --panel: rgba(9, 13, 28, 0.92);
      --text: #f5fbff;
      --muted: #9fb2c7;
      --line: rgba(0, 229, 255, 0.34);
      --accent: #00e5ff;
      --accent-2: #ff2bd6;
      --green: #b6ff4d;
      --ad: rgba(0, 229, 255, 0.34);
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100vh;
      font-family: system-ui, -apple-system, "Microsoft JhengHei", "Segoe UI", sans-serif;
      background:
        linear-gradient(rgba(0,229,255,0.055) 1px, transparent 1px),
        linear-gradient(90deg, rgba(255,43,214,0.045) 1px, transparent 1px),
        radial-gradient(circle at 18% 8%, rgba(255,43,214,0.22), transparent 28%),
        radial-gradient(circle at 82% 4%, rgba(0,229,255,0.18), transparent 26%),
        linear-gradient(135deg, #050510 0%, #0b1024 48%, #18071f 100%);
      background-size: 44px 44px, 44px 44px, auto, auto, auto;
      color: var(--text);
    }
    .page {
      width: min(1320px, calc(100% - 28px));
      margin: 24px auto;
      display: grid;
      grid-template-columns: minmax(140px, 1fr) minmax(420px, 760px) minmax(140px, 1fr);
      gap: 18px;
      align-items: start;
    }
    .ad {
      min-height: 620px;
      border: 1px dashed var(--ad);
      border-radius: 8px;
      color: #6eeeff;
      display: grid;
      place-items: center;
      background: rgba(8, 12, 28, 0.44);
      font-size: 14px;
      box-shadow: inset 0 0 22px rgba(0,229,255,0.05), 0 0 18px rgba(255,43,214,0.06);
    }
    main { min-width: 0; }
    h1 {
      margin: 0 0 8px;
      font-size: 32px;
      line-height: 1.25;
      letter-spacing: 0;
      text-shadow: 0 0 18px rgba(0,229,255,0.52), 0 0 32px rgba(255,43,214,0.28);
    }
    p {
      margin: 0 0 18px;
      color: var(--muted);
      line-height: 1.7;
    }
    form {
      background: var(--panel);
      border: 1px solid var(--line);
      border-radius: 8px;
      padding: 22px;
      box-shadow:
        0 0 0 1px rgba(255,43,214,0.12),
        0 18px 52px rgba(0,0,0,0.52),
        0 0 42px rgba(0,229,255,0.12);
      backdrop-filter: blur(10px);
    }
    .grid {
      display: grid;
      grid-template-columns: 150px 1fr;
      gap: 14px 16px;
      align-items: center;
    }
    label {
      font-weight: 700;
      color: #dbe7f3;
    }
    input, select {
      width: 100%;
      border: 1px solid var(--line);
      border-radius: 6px;
      padding: 10px 12px;
      font: inherit;
      background: rgba(6, 10, 24, 0.84);
      color: var(--text);
      outline: none;
    }
    input:focus, select:focus {
      border-color: var(--accent);
      box-shadow: 0 0 0 3px rgba(0,229,255,0.14), 0 0 18px rgba(255,43,214,0.08);
    }
    .hint {
      grid-column: 2;
      margin-top: -8px;
      color: var(--muted);
      font-size: 14px;
      line-height: 1.55;
    }
    .actions {
      display: flex;
      justify-content: flex-end;
      margin-top: 20px;
    }
    button {
      border: 0;
      border-radius: 6px;
      background: linear-gradient(90deg, var(--accent), var(--accent-2));
      color: #071018;
      font: inherit;
      font-weight: 800;
      padding: 12px 18px;
      cursor: pointer;
      box-shadow: 0 0 24px rgba(0,229,255,0.28), 0 0 26px rgba(255,43,214,0.18);
    }
    button:hover { filter: brightness(1.1); }
    .status {
      margin-top: 16px;
      padding: 12px 14px;
      border: 1px solid var(--line);
      border-radius: 6px;
      color: var(--muted);
      background: rgba(8, 12, 28, 0.72);
      line-height: 1.6;
    }
    @media (max-width: 900px) {
      .page { grid-template-columns: 1fr; }
      .ad { min-height: 96px; }
    }
    @media (max-width: 620px) {
      .grid { grid-template-columns: 1fr; }
      .hint { grid-column: 1; }
      .actions { justify-content: stretch; }
      button { width: 100%; }
    }
  </style>
</head>
<body>
  <div class="page">
    <aside class="ad">左側廣告欄位</aside>
    <main>
      <h1>Lidiya 實驗室專用字幕平台</h1>
      <p>上傳影片或音訊，系統會依檔名判斷內容，輸出繁體中文 SRT 字幕。</p>
      <form id="convert-form" method="post" action="/convert" enctype="multipart/form-data">
        <div class="grid">
          <label for="media">影片或音訊</label>
          <input id="media" name="media" type="file" accept="video/*,audio/*" required>

          <label for="access_token">存取密碼</label>
          <input id="access_token" name="access_token" type="password" autocomplete="current-password">
          <div class="hint">公開部署必須設定 WEB_ACCESS_TOKEN，並在此輸入相同密碼；本機使用可留空。</div>

          <label for="mode">模式</label>
          <select id="mode" name="mode">
            <option value="broadcast" selected>廣播講話聲音</option>
            <option value="song">歌曲</option>
          </select>

          <label for="max_chars">每行字數</label>
          <input id="max_chars" name="max_chars" type="number" min="8" max="40" value="22">
          <div class="hint">預設 22 字以內。優先用句點斷句；沒有句點時，用逗點斷句。</div>
        </div>
        <div class="actions">
          <button type="submit">產生並下載 SRT</button>
        </div>
      </form>
      <div class="status" id="status">大型影片可能需要幾分鐘。請保持頁面開啟。</div>
      <progress id="upload-progress" value="0" max="100" style="width:100%;margin-top:12px;display:none"></progress>
      <div id="preview-wrap" style="display:none;margin-top:16px">
        <label for="srt-preview">SRT 預覽（可直接修改後下載）</label>
        <textarea id="srt-preview" rows="14" style="width:100%;margin-top:8px"></textarea>
        <div class="actions"><button type="button" id="download-srt">下載 SRT</button></div>
      </div>
      <script>
      const form=document.getElementById('convert-form'),statusEl=document.getElementById('status'),
      bar=document.getElementById('upload-progress'),wrap=document.getElementById('preview-wrap'),
      preview=document.getElementById('srt-preview');let downloadName='subtitle.srt';
      form.addEventListener('submit',e=>{e.preventDefault();bar.style.display='block';bar.value=0;
        statusEl.textContent='上傳中…';const xhr=new XMLHttpRequest();xhr.open('POST','/convert');
        xhr.responseType='blob';
        xhr.upload.onprogress=ev=>{if(ev.lengthComputable){bar.value=Math.round(ev.loaded/ev.total*100);
          if(bar.value>=100)statusEl.textContent='上傳完成，轉換中，請保持頁面開啟…';}};
        xhr.onload=async()=>{bar.style.display='none';const text=await xhr.response.text();
          if(xhr.status!==200){statusEl.textContent=text;return;}
          const cd=xhr.getResponseHeader('Content-Disposition')||'';
          const m=cd.match(/filename="([^"]+)"/);if(m)downloadName=m[1];
          preview.value=text;wrap.style.display='block';
          statusEl.textContent='轉換完成，可預覽修改後下載。';};
        xhr.onerror=()=>{bar.style.display='none';statusEl.textContent='連線失敗，請稍後再試。';};
        xhr.send(new FormData(form));});
      document.getElementById('download-srt').addEventListener('click',()=>{
        const a=document.createElement('a');
        a.href=URL.createObjectURL(new Blob([preview.value],{type:'application/x-subrip;charset=utf-8'}));
        a.download=downloadName;a.click();URL.revokeObjectURL(a.href);});
      </script>
    </main>
    <aside class="ad">右側廣告欄位</aside>
  </div>
</body>
</html>
"""


def safe_filename(name: str, fallback: str) -> str:
    basename = name.replace("\\", "/").rsplit("/", 1)[-1]
    cleaned = "".join(ch if ch.isalnum() or ch in "._- " else "_" for ch in basename).strip(" .")
    if not cleaned or cleaned in {".", ".."}:
        return fallback
    return cleaned[:180]


def validate_upload(filename: str, content_type: str | None) -> str:
    safe_name = safe_filename(filename, "")
    extension = Path(safe_name).suffix.lower()
    if extension not in ALLOWED_EXTENSIONS:
        raise SubtitleError("不支援的檔案類型，請上傳影片或音訊檔。")
    normalized_type = (content_type or "").split(";", 1)[0].strip().lower()
    if normalized_type and normalized_type not in ALLOWED_CONTENT_TYPES:
        raise SubtitleError("檔案內容類型不在允許清單中。")
    return safe_name


def configured_access_token() -> str:
    return os.environ.get("WEB_ACCESS_TOKEN", "")


def is_loopback_host(host: str) -> bool:
    return host in {"127.0.0.1", "::1", "localhost"}


def token_is_valid(supplied: str | None) -> bool:
    expected = configured_access_token()
    if not expected:
        # Local-only use may omit a token; public binds fail closed.
        return is_loopback_host(HOST)
    return bool(supplied) and hmac.compare_digest(supplied, expected)


class RateLimiter:
    def __init__(self, limit: int, window_seconds: int) -> None:
        self.limit = limit
        self.window_seconds = window_seconds
        self._events: dict[str, deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, now: float | None = None) -> bool:
        current = time.monotonic() if now is None else now
        with self._lock:
            events = self._events[key]
            while events and events[0] <= current - self.window_seconds:
                events.popleft()
            if len(events) >= self.limit:
                return False
            events.append(current)
            return True


def _parse_content_disposition(value: str) -> dict[str, str]:
    parts = [part.strip() for part in value.split(";")]
    params: dict[str, str] = {}
    for part in parts[1:]:
        if "=" in part:
            key, raw = part.split("=", 1)
            params[key.strip().lower()] = raw.strip().strip('"')
    return params


def parse_multipart(stream, content_type: str, content_length: int, spool_dir: Path):
    """Stream-parse multipart/form-data without the removed stdlib cgi module.

    Small text fields are returned in memory; the media file is spooled to
    spool_dir so large uploads do not sit in RAM.
    Returns (fields, media) where media is {filename, content_type, path} or None.
    """
    boundary = None
    for part in content_type.split(";"):
        part = part.strip()
        if part.startswith("boundary="):
            boundary = part[len("boundary="):].strip().strip('"')
    if not boundary:
        raise SubtitleError("Missing multipart boundary.")
    delimiter = b"--" + boundary.encode()
    remaining = content_length
    buffer = b""

    def fill(minimum: int = 1) -> bool:
        nonlocal buffer, remaining
        while len(buffer) < minimum and remaining > 0:
            chunk = stream.read(min(65536, remaining))
            if not chunk:
                break
            remaining -= len(chunk)
            buffer += chunk
        return bool(buffer)

    def read_until(marker: bytes, sink=None) -> bytes:
        """Consume up to marker; write preceding bytes to sink or return them."""
        nonlocal buffer
        collected = bytearray()
        keep = len(marker) + 2
        while True:
            index = buffer.find(marker)
            if index >= 0:
                head, buffer = buffer[:index], buffer[index + len(marker):]
                if sink is not None:
                    sink.write(head)
                    return b""
                collected += head
                return bytes(collected)
            if len(buffer) > keep:
                head, buffer = buffer[:-keep], buffer[-keep:]
                if sink is not None:
                    sink.write(head)
                else:
                    collected += head
            if not fill(len(buffer) + 1):
                raise SubtitleError("Truncated multipart upload.")

    fill()
    read_until(delimiter)  # preamble
    fields: dict[str, str] = {}
    media = None
    while True:
        fill(2)
        if buffer.startswith(b"--"):
            break
        if buffer.startswith(b"\r\n"):
            buffer = buffer[2:]
        header_blob = read_until(b"\r\n\r\n").decode("utf-8", errors="replace")
        headers = {}
        for line in header_blob.split("\r\n"):
            if ":" in line:
                key, value = line.split(":", 1)
                headers[key.strip().lower()] = value.strip()
        params = _parse_content_disposition(headers.get("content-disposition", ""))
        name = params.get("name", "")
        filename = params.get("filename")
        end_marker = b"\r\n" + delimiter
        if filename:
            spool_dir.mkdir(parents=True, exist_ok=True)
            spool_path = spool_dir / ("upload" + Path(filename).suffix.lower())
            with spool_path.open("wb") as sink:
                read_until(end_marker, sink=sink)
            media = {"filename": filename, "content_type": headers.get("content-type"), "path": spool_path}
        else:
            value = read_until(end_marker)
            if name:
                fields[name] = value.decode("utf-8", errors="replace")
    return fields, media


RATE_LIMITER = RateLimiter(RATE_LIMIT_REQUESTS, RATE_LIMIT_WINDOW_SECONDS)


def render_index() -> bytes:
    return INDEX_HTML.encode("utf-8")


class SubtitleWebHandler(BaseHTTPRequestHandler):
    server_version = "SubtitleWeb/0.2"

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(render_index())
            return
        self.send_error(HTTPStatus.NOT_FOUND, "Not found")

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path != "/convert":
            self.send_error(HTTPStatus.NOT_FOUND, "Not found")
            return
        try:
            self.handle_convert()
        except SubtitleError as exc:
            self.send_text_error(HTTPStatus.BAD_REQUEST, str(exc))
        except Exception as exc:
            self.send_text_error(HTTPStatus.INTERNAL_SERVER_ERROR, f"Unexpected error: {exc}")

    def client_key(self) -> str:
        if os.environ.get("TRUST_PROXY_HEADERS") == "1":
            forwarded = self.headers.get("X-Forwarded-For", "").split(",", 1)[0].strip()
            if forwarded:
                return forwarded
        return self.client_address[0]

    def header_token(self) -> str:
        authorization = self.headers.get("Authorization", "")
        if authorization.lower().startswith("bearer "):
            return authorization[7:].strip()
        return self.headers.get("X-Access-Token", "").strip()

    def handle_convert(self) -> None:
        if not RATE_LIMITER.allow(self.client_key()):
            self.send_text_error(HTTPStatus.TOO_MANY_REQUESTS, "請求太頻繁，請稍後再試。")
            return

        api_key = os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY") or ""
        if not api_key:
            raise SubtitleError("Server is missing GOOGLE_API_KEY or GEMINI_API_KEY.")
        if not configured_access_token() and not is_loopback_host(HOST):
            self.send_text_error(
                HTTPStatus.SERVICE_UNAVAILABLE,
                "公開部署尚未設定 WEB_ACCESS_TOKEN，已拒絕轉換請求。",
            )
            return

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise SubtitleError("Invalid Content-Length header.")
        if content_length <= 0:
            raise SubtitleError("Missing upload body.")
        if content_length > MAX_UPLOAD_MB * 1024 * 1024:
            raise SubtitleError(
                f"影片太大，目前上傳限制是 {MAX_UPLOAD_MB} MB。Render 免費方案記憶體較小，"
                "建議先用較短影片或壓縮後再上傳。"
            )

        job_dir = WORK_DIR / uuid.uuid4().hex
        job_dir.mkdir(parents=True, exist_ok=True)
        try:
            fields, media = parse_multipart(
                self.rfile, self.headers.get("Content-Type", ""), content_length, job_dir
            )
            if media is None or not media["filename"]:
                raise SubtitleError("Please upload a video or audio file.")
            supplied_token = self.header_token() or fields.get("access_token", "")
            if not token_is_valid(supplied_token):
                self.send_text_error(HTTPStatus.UNAUTHORIZED, "存取密碼不正確。")
                return
            original_name = validate_upload(media["filename"], media["content_type"])
            input_path = job_dir / original_name
            media["path"].replace(input_path)
            output_path = job_dir / f"{input_path.stem}.srt"
            mode = fields.get("mode") or "broadcast"
            if mode not in {"broadcast", "song"}:
                mode = "broadcast"
            try:
                max_chars = max(8, min(40, int(fields.get("max_chars") or "22")))
            except ValueError:
                max_chars = 22
            options = ConvertOptions(
                video_path=input_path,
                output_path=output_path,
                api_key=api_key,
                topic=f"Title: {input_path.stem}",
                language=DEFAULT_LANGUAGE,
                glossary_path=None,
                mode=mode,
                model=os.environ.get("GEMINI_MODEL", DEFAULT_MODEL),
                max_chars=max_chars,
            )
            convert_video_to_srt(options)
            self.send_file(output_path, download_name=output_path.name)
        finally:
            shutil.rmtree(job_dir, ignore_errors=True)

    def send_file(self, path: Path, download_name: str) -> None:
        data = path.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "application/x-subrip; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Content-Disposition", f'attachment; filename="{download_name}"')
        self.end_headers()
        self.wfile.write(data)

    def send_text_error(self, status: HTTPStatus, message: str) -> None:
        if "RESOURCE_EXHAUSTED" in message or "quota" in message.lower() or "HTTP 429" in message:
            message = (
                "Gemini API 配額不足或暫時超過限制。請稍後再試，或到 Google AI Studio / Google Cloud "
                "確認 API key 的免費額度、速率限制與計費狀態。\n\n"
                f"原始錯誤：\n{message}"
            )
        if "502" in message or "timed out" in message.lower():
            message = (
                "服務處理影片時中斷或逾時。Render 免費方案較容易在大型影片上發生，"
                "建議先用較短影片測試，或改用付費/更高記憶體主機。\n\n"
                f"原始錯誤：\n{message}"
            )
        body = f"{status.value} {status.phrase}\n\n{message}\n".encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def main() -> None:
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    server = ThreadingHTTPServer((HOST, PORT), SubtitleWebHandler)
    print(f"Subtitle web app running at http://{HOST}:{PORT}")
    server.serve_forever()


if __name__ == "__main__":
    main()
