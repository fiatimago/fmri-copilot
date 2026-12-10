"""La página (docs/) servida por el motor en modo servidor: solo lo que está dentro de esa carpeta."""
from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote

from .web import FileResponse, HTTPError

# Los tipos van aquí y no en mimetypes, que depende de lo que tenga instalado cada sistema.
TYPES = {
    ".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".json": "application/json",
    ".md": "text/markdown", ".txt": "text/plain", ".fsf": "text/plain", ".svg": "image/svg+xml",
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".ico": "image/x-icon", ".mp4": "video/mp4", ".webm": "video/webm", ".mp3": "audio/mpeg", ".wav": "audio/wav",
    ".woff2": "font/woff2", ".pdf": "application/pdf",
}


class Static:
    def __init__(self, root: Path):
        self.root = root.resolve()

    def get(self, raw: str) -> FileResponse:
        rel = unquote(raw).lstrip("/") or "index.html"
        parts = re.split(r"[/\\]", rel)
        if "\0" in rel or any(p.startswith(".") for p in parts):  # "..", ocultos
            raise HTTPError(404, "No encontrado")
        target = (self.root / rel).resolve()
        if self.root not in target.parents or not target.is_file():
            raise HTTPError(404, "No encontrado")
        return FileResponse(target, TYPES.get(target.suffix.lower(), "application/octet-stream"), static=True)
