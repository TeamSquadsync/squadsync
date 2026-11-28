"""Settings read from environment variables (and a git-ignored .env at the repo root)."""
import os
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_DIR = BACKEND_DIR.parent
WEB_DIR = REPO_DIR / "web"


def _load_dotenv(path: Path) -> None:
    """Tiny .env reader so we need no extra dependency. Real env vars win."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():   # -sig: tolerate a BOM from Windows editors
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(REPO_DIR / ".env")


class Settings:
    def __init__(self) -> None:
        self.db_path = os.environ.get("SQUADSYNC_DB") or str(BACKEND_DIR / "data" / "squadsync.db")
        self.demo_enabled = os.environ.get("SQUADSYNC_DEMO", "1") == "1"
        self.gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
        # Path to a Firebase service-account JSON. Empty = no remote push (the inbox still works).
        self.firebase_credentials = os.environ.get("FIREBASE_CREDENTIALS", "").strip()

    @property
    def assistant_mode(self) -> str:
        return "live" if self.gemini_api_key else "demo"


settings = Settings()
