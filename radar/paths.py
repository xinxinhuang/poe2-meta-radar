from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SOURCES_FILE = ROOT / "sources.yaml"
DATA_DIR = ROOT / "data"
BUILDS_DIR = ROOT / "builds"
ART_DIR = DATA_DIR / "art"
DB_FILE = DATA_DIR / "radar.db"
CHARACTERS_DIR = DATA_DIR / "characters"
DRAFTS_DIR = DATA_DIR / "drafts"
