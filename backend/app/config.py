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


def _clean_database_url(value: str) -> str:
    """Forgive the usual copy-and-paste slips when the value is typed into a hosting dashboard:
    spaces, quotes around it, or the whole `DATABASE_URL=...` line pasted as the value."""
    value = value.strip()
    if value.upper().startswith("DATABASE_URL="):
        value = value[len("DATABASE_URL="):].strip()
    return value.strip('"').strip("'").strip()


class Settings:
    def __init__(self) -> None:
        self.db_path = os.environ.get("SQUADSYNC_DB") or str(BACKEND_DIR / "data" / "squadsync.db")
        # mysql://user:password@host:3306/database?ssl=true  -> use MySQL. Empty -> the SQLite file above.
        self.database_url = _clean_database_url(os.environ.get("DATABASE_URL", ""))
        # Why DATABASE_URL was ignored, if it was. Shown by /api/health (never the value itself).
        self.database_problem = ""
        if self.database_url and not self.database_url.startswith("mysql://"):
            self.database_problem = "DATABASE_URL is set but does not start with mysql:// , so SQLite is used"
            self.database_url = ""
        elif not self.database_url and any(k.strip().upper() == "DATABASE_URL" and k != "DATABASE_URL"
                                           for k in os.environ):
            self.database_problem = "The variable name must be exactly DATABASE_URL (capitals, no spaces)"
        self.demo_enabled = os.environ.get("SQUADSYNC_DEMO", "1") == "1"
        self.gemini_api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.environ.get("GEMINI_MODEL", "").strip() or "gemini-2.5-flash"
        self.groq_api_key = os.environ.get("GROQ_API_KEY", "").strip()
        self.groq_model = os.environ.get("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"
        # Path to a Firebase service-account JSON. Empty = no remote push (the inbox still works).
        self.firebase_credentials = os.environ.get("FIREBASE_CREDENTIALS", "").strip()

    @property
    def assistant_provider(self) -> str | None:
        """Which live model to use. Groq wins if both keys are set; no key = key-free demo mode."""
        if self.groq_api_key:
            return "groq"
        return "gemini" if self.gemini_api_key else None

    @property
    def assistant_mode(self) -> str:
        return "live" if self.assistant_provider else "demo"


settings = Settings()
