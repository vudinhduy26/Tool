"""Names derived from the installed client for the Weapon tab."""

import json
from functools import lru_cache
from pathlib import Path


CATALOG_PATH = Path(__file__).resolve().with_name("weapon_skills.json")


@lru_cache(maxsize=1)
def weapon_skill_catalog() -> dict[str, tuple[str, ...]]:
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))["schools"]
        return {school: tuple(entry["skills"]) for school, entry in raw.items()}
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return {}
