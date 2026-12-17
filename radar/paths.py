from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "sources.yaml"
ANNOUNCED_FILE = ROOT / "announced.yaml"
DATA_DIR = ROOT / "data"
BUILDS_DIR = ROOT / "builds"
ART_DIR = DATA_DIR / "art"
DB_FILE = DATA_DIR / "radar.db"
CHARACTERS_DIR = DATA_DIR / "characters"
DRAFTS_DIR = DATA_DIR / "drafts"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
PROFILES_FILE = DATA_DIR / "profiles.json"
USERS_DIR = DATA_DIR / "users"
EXTENSION_DIR = ROOT / "chrome-extension"
