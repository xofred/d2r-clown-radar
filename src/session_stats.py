"""Session & per-run loot appraisal tracker, SQLite persistence (`stats.db`), and tri-language report formatter.

Designed for dual-mode operation:
1. Battle.net / Pure-Screenshot Safe Mode (`memory_probe_enabled=False`): Zero `OpenProcess` calls; tracks
   session duration, total appraisal triggers, deduplicated unique items, 4-tier verdict distribution
   (`UPGRADE` / `KEEP` / `STASH` / `CLOWN`), skipped/error isolation, and highest-scored Best Drop.
2. Offline Single-Player Memory Mode (`memory_probe_enabled=True`): Piggybacks on existing 500ms
   `BowAmmoSnapshot` (`in_game`, `character_name`) with ZERO extra `ReadProcessMemory` syscalls to track
   run count, active run timer, total in-game time, average run duration, and per-character attribution.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
import html
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from src.d2r_monster_dict import (
    LEVEL_NAMES_I18N,
    PLAYER_LEVEL_EXP_THRESHOLD,
    TOWN_LEVEL_IDS,
    canonicalize_level_id,
    get_level_name_i18n,
    is_town_level_id,
)

logger = logging.getLogger(__name__)

MIN_VALID_RUN_SECONDS = 2.0
MIN_HOURLY_RATE_SAMPLE_SECONDS = 300.0
FALLBACK_DEDUP_WINDOW_SECONDS = 120.0
FUZZY_FINGERPRINT_WINDOW_SECONDS = 600.0

VERDICT_TIER_RANK: dict[str, int] = {
    "UPGRADE": 3,
    "KEEP": 2,
    "STASH": 1,
    "CLOWN": 0,
}

DEFAULT_VERDICT_SCORES: dict[str, int] = {
    "UPGRADE": 92,
    "KEEP": 80,
    "STASH": 58,
    "CLOWN": 15,
}

# Known non-item / empty-tooltip phrases across `zh-CN`, `zh-TW`, and `en`
_NO_ITEM_KEYWORDS: tuple[str, ...] = (
    "未检测到装备",
    "未偵測到裝備",
    "未识别到装备",
    "未辨識到裝備",
    "无装备面板",
    "無裝備面板",
    "no item tooltip",
    "no tooltip detected",
    "no item detected",
    "unidentified mystery item",
    "未知神秘装备",
    "未知神秘裝備",
)

TOWN_AREA_NAMES: frozenset[str] = frozenset(
    {
        "rogue encampment",
        "lut gholein",
        "kurast docks",
        "kurast docktown",
        "the pandemonium fortress",
        "pandemonium fortress",
        "harrogath",
        "流亡者营地",
        "俠盜營地",
        "罗格营地",
        "羅格營地",
        "鲁·高因",
        "魯高因",
        "库拉斯特海港",
        "庫拉斯特港口",
        "庫拉斯特海港",
        "混沌要塞",
        "混沌界要塞",
        "群魔堡垒",
        "群魔堡壘",
        "哈洛加斯",
    }
    | {
        nm.lower()
        for tid in TOWN_LEVEL_IDS
        for nm in LEVEL_NAMES_I18N.get(tid, ())
    }
)


def is_town_location(*, level_id: int = 0, area_name: str = "") -> bool:
    """Return True if `(level_id, area_name)` denotes one of the 5 non-combat Act Towns."""
    if level_id > 0:
        return is_town_level_id(level_id)
    if area_name:
        return area_name.strip().lower() in TOWN_AREA_NAMES
    return False


def _build_area_name_reverse_map() -> dict[str, int]:
    rev: dict[str, int] = {}
    for lid, names in LEVEL_NAMES_I18N.items():
        for nm in names:
            clean = nm.strip().lower()
            if clean:
                rev.setdefault(clean, lid)
                if clean.startswith("the ") and len(clean) >= 8:
                    rev.setdefault(clean[4:], lid)
    return rev


_AREA_NAME_LOWER_TO_LEVEL_ID: dict[str, int] = _build_area_name_reverse_map()


def resolve_canonical_combat_area(level_id: int, area_name: str) -> tuple[int, str, bool]:
    """Normalize `(level_id, area_name)` into `(canonical_level_id, fallback_name, is_combat_zone)`.

    Maps localized names across `zh-CN` / `zh-TW` / `en` back to their official `LevelId` when possible,
    and returns `is_combat_zone=False` for Act Towns or empty locations.
    """
    clean_area = (area_name or "").strip()
    lid = int(level_id) if level_id and int(level_id) > 0 else 0
    if lid == 0 and clean_area:
        lid = _AREA_NAME_LOWER_TO_LEVEL_ID.get(clean_area.lower(), 0)
    if lid == 0 and not clean_area:
        return 0, "", False
    if is_town_location(level_id=lid, area_name=clean_area):
        return lid, clean_area, False
    if lid > 0:
        return canonicalize_level_id(lid), "", True
    return 0, clean_area, True


def is_no_item_placeholder(item_name: str, one_liner: str = "") -> bool:
    """Return True if Gemini indicated no item tooltip was visible on screen."""
    combined = f"{item_name} {one_liner}".strip().lower()
    if not item_name.strip():
        return True
    return any(kw in combined for kw in _NO_ITEM_KEYWORDS)


def default_score_for_verdict(verdict: str) -> int:
    return DEFAULT_VERDICT_SCORES.get(verdict.upper(), 15)


def clamp_loot_score(raw_score: object, verdict: str) -> int:
    """Normalize `loot_score` into `0..100` with sensible tier-consistent fallback."""
    fallback = default_score_for_verdict(verdict)
    if raw_score is None or isinstance(raw_score, bool):
        return fallback
    try:
        val = int(round(float(str(raw_score).strip())))
    except (TypeError, ValueError):
        return fallback
    if val < 0 or val > 100:
        return max(0, min(100, val))
    if val == 0 and verdict.upper() in {"UPGRADE", "KEEP", "STASH"}:
        return fallback
    return val


def canonicalize_fingerprint(raw_fp: str) -> str:
    """Normalize an AI-extracted `tooltip_fingerprint` into a language/whitespace-agnostic key."""
    cleaned = (raw_fp or "").strip().lower()
    if not cleaned or cleaned in {"none", "null", "n/a", "unknown"}:
        return ""
    # Collapse whitespace and standardize separators
    cleaned = re.sub(r"\s+", "", cleaned)
    cleaned = cleaned.replace("；", "|").replace(";", "|").replace(",", "|")

    norm_tokens: list[str] = []
    for raw_tok in cleaned.split("|"):
        tok = raw_tok.strip("_ ")
        if not tok:
            continue
        # Collapse `28/28` identical current/max durability into `28`
        m_same_frac = re.fullmatch(r"(\d+)/\1", tok)
        if m_same_frac:
            norm_tokens.append(m_same_frac.group(1))
            continue
        # Split unsigned `60-171` damage ranges into `60`, `171` (preserving negative rolls like `-20`)
        m_range = re.fullmatch(r"(\d+)-(\d+)", tok)
        if m_range:
            norm_tokens.append(m_range.group(1))
            norm_tokens.append(m_range.group(2))
            continue
        if tok == "ethereal":
            norm_tokens.append("eth")
            continue
        if tok == "sup":
            norm_tokens.append("superior")
            continue
        if tok in {"0os", "0s", "0sock", "0socket", "0sockets", "unsocketed", "nosockets"}:
            continue
        m_sock = re.fullmatch(r"([1-6])(?:os|s|sock|socket|sockets)", tok)
        if m_sock:
            norm_tokens.append(m_sock.group(1))
            continue
        norm_tokens.append(tok)

    rejoined = "|".join(norm_tokens)
    # Must carry at least 3 meaningful chars to avoid trivial collisions like `"|"`
    alnum = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", rejoined)
    if len(alnum) < 3:
        return ""
    return rejoined[:180]


def extract_socket_signature(item_name: str) -> str:
    """Extract explicit socket count tag (`'0os'`..`'6os'` or `''`) from `item_name`."""
    low = (item_name or "").strip().lower()
    if not low:
        return ""
    if any(tag in low for tag in ("0孔", "无孔", "無孔", "unsocketed")) or re.search(
        r"\b0\s*(?:os|sock|socket|sockets)\b", low
    ):
        return "0os"
    m_cjk = re.search(r"([1-6])\s*孔", low)
    if m_cjk:
        return f"{m_cjk.group(1)}os"
    m_en = re.search(r"\b([1-6])\s*(?:os|sock|socket|sockets)\b", low)
    if m_en:
        return f"{m_en.group(1)}os"
    return ""


def extract_title_roll_tags(item_name: str) -> frozenset[str]:
    """Extract explicit roll qualifiers (`'27%'`, `'+3'`, `'7/7'`) printed in `item_name`."""
    low = (item_name or "").strip().lower()
    if not low:
        return frozenset()
    tags: set[str] = set()
    for m in re.finditer(r"[+\-]\d+%?|\d+%|\b\d+/\d+\b", low):
        tags.add(m.group(0))
    return frozenset(tags)


def split_fingerprint_head_and_tokens(canon_fp: str) -> tuple[str, Counter[str]]:
    """Split canonical fingerprint into `(head_item_key, attribute_token_multiset)`."""
    parts = [p for p in canon_fp.split("|") if p]
    if not parts:
        return "", Counter()
    head = parts[0]
    if re.fullmatch(r"[+\-]?\d+", head):
        return "", Counter(parts)
    return head, Counter(parts[1:])


def canonicalize_item_name(item_name: str) -> str:
    """Normalize `item_name` for fallback short-window deduplication."""
    low = (item_name or "").strip().lower()
    # Keep letters, CJK characters, digits, and +/-/% signs so distinct rolls in titles stay distinct
    return re.sub(r"[^0-9a-z\u4e00-\u9fff+\-%]+", "", low)[:120]


@dataclass(frozen=True, slots=True)
class BestDropRecord:
    """Highest-value non-Clown item appraised during the current session."""

    verdict: str
    item_name: str
    one_liner: str
    loot_score: int
    run_number: int = 0
    character_name: str = ""
    area_name: str = ""
    level_id: int = 0


@dataclass(frozen=True, slots=True)
class SessionStatsSnapshot:
    """Immutable point-in-time view of current session & run metrics ready for UI formatting."""

    session_uuid: str
    session_elapsed_sec: float
    memory_tracking_active: bool
    character_name: str
    last_combat_area: str

    in_current_run: bool
    current_run_sec: float
    completed_runs: int
    run_number: int
    in_game_total_sec: float
    avg_run_sec: float

    total_calls: int
    unique_items: int
    duplicate_calls: int
    skipped_or_errors: int

    upgrade_count: int
    keep_count: int
    stash_count: int
    clown_count: int

    upgrade_pct: float
    keep_pct: float
    stash_pct: float
    clown_pct: float
    core_hit_rate_pct: float      # (UPGRADE + KEEP) / unique_items
    keepable_rate_pct: float      # (UPGRADE + KEEP + STASH) / unique_items
    items_per_keepable: float     # unique_items / (UPGRADE + KEEP + STASH), 0.0 if none

    best_drop: BestDropRecord | None = None
    characters_seen: tuple[str, ...] = ()

    # Phase 1B Offline Live Combat Efficiency Telemetry
    combat_telemetry_active: bool = False
    character_level: int = 0
    level_progress_pct: float = 0.0
    magic_find_pct: int = 0
    total_kills: int = 0
    elite_kills: int = 0
    boss_kills: int = 0
    current_run_kills: int = 0
    kills_per_min: float = 0.0
    char_net_exp: int = 0
    session_net_exp: int = 0
    exp_per_hour: float = 0.0
    eta_next_level_sec: float = 0.0
    merc_deaths: int = 0
    current_run_merc_deaths: int = 0

    # Phase 2A Town-Excluded Pure Field Combat Timers & Live Area Attribution
    area_tracking_active: bool = False
    current_level_id: int = 0
    current_area_name: str = ""
    currently_in_town: bool = False
    last_combat_level_id: int = 0
    combat_field_total_sec: float = 0.0
    town_total_sec: float = 0.0
    current_run_combat_sec: float = 0.0
    current_run_town_sec: float = 0.0
    combat_runs_completed: int = 0
    avg_combat_run_sec: float = 0.0


@dataclass(frozen=True, slots=True)
class SessionReportView:
    """Rendered tri-language dark-gold HTML report card ready for `ClownRadarOverlay`."""

    title: str
    one_liner: str
    html_body: str
    has_jackpot: bool = False


@dataclass(frozen=True, slots=True)
class CareerHeroRow:
    """Cross-session productivity & loot ROI summary for a single character."""

    character_name: str
    runs_count: int
    combat_runs_count: int
    combat_sec: float
    town_sec: float
    kills_total: int
    kills_elite: int
    kills_boss: int
    exp_gained: int
    merc_deaths: int
    unique_items: int
    upgrade_count: int
    keep_count: int
    stash_count: int
    clown_count: int
    kills_per_min: float
    core_rate_pct: float
    keepable_rate_pct: float
    core_per_hour: float | None
    keepable_per_hour: float | None


@dataclass(frozen=True, slots=True)
class CareerAreaRow:
    """Cross-session pure-field farming time & loot ROI summary for a combat zone."""

    level_id: int
    area_name: str
    visits_count: int
    combat_sec: float
    unique_items: int
    upgrade_count: int
    keep_count: int
    stash_count: int
    clown_count: int
    core_rate_pct: float
    keepable_rate_pct: float
    keepable_per_hour: float | None


@dataclass(frozen=True, slots=True)
class CareerHallOfFameItem:
    """Top-ranked historical non-Clown trophy drop in `stats.db`."""

    verdict: str
    item_name: str
    one_liner: str
    loot_score: int
    character_name: str
    area_name: str
    level_id: int
    created_at: float = 0.0


@dataclass(frozen=True, slots=True)
class CareerStatsSnapshot:
    """Cross-session Sanctuary due-diligence snapshot (historical `stats.db` + live active run)."""

    sessions_count: int
    total_runs: int
    combat_runs: int
    has_live_run: bool
    has_memory_telemetry: bool

    in_game_total_sec: float
    combat_field_total_sec: float
    town_total_sec: float
    avg_combat_run_sec: float

    total_kills: int
    elite_kills: int
    boss_kills: int
    kills_per_min: float
    merc_deaths: int
    total_exp_gained: int

    total_calls: int
    unique_items: int
    duplicate_calls: int
    skipped_or_errors: int
    upgrade_count: int
    keep_count: int
    stash_count: int
    clown_count: int
    core_hit_rate_pct: float
    keepable_rate_pct: float
    items_per_keepable: float
    core_per_hour: float | None
    keepable_per_hour: float | None

    hero_rows: tuple[CareerHeroRow, ...] = ()
    area_rows: tuple[CareerAreaRow, ...] = ()
    hall_of_fame: tuple[CareerHallOfFameItem, ...] = ()


@dataclass(slots=True)
class _ActiveRunState:
    db_run_id: int | None
    run_index: int
    started_mono: float
    started_epoch: float
    character_name: str
    area_name: str
    last_tick_mono: float = 0.0
    current_level_id: int = 0
    current_area_name: str = ""
    currently_in_town: bool = False
    area_known: bool = False
    combat_sec: float = 0.0
    town_sec: float = 0.0
    primary_combat_level_id: int = 0
    level_combat_sec: dict[int, float] = field(default_factory=dict)
    area_name_combat_sec: dict[str, float] = field(default_factory=dict)
    session_token: int = 0
    kills_total: int = 0
    kills_elite: int = 0
    kills_boss: int = 0
    merc_deaths: int = 0
    start_exp_u32: int | None = None
    latest_exp_u32: int | None = None


@dataclass(frozen=True, slots=True)
class _SeenFingerprintEntry:
    canon_fp: str
    head_key: str
    attr_tokens: Counter[str]
    socket_sig: str
    title_rolls: frozenset[str]
    run_seq_id: int
    seen_mono: float


@dataclass(slots=True)
class _CharCombatState:
    character_name: str
    level: int = 0
    magic_find_pct: int = 0
    baseline_exp_u32: int | None = None
    latest_exp_u32: int | None = None
    completed_in_game_sec: float = 0.0
    completed_combat_sec: float = 0.0


def compute_level_progress_and_remaining(level: int, exp_u32: int | None) -> tuple[float, int]:
    """Return `(level_progress_pct 0..100, remaining_exp_to_next_level)` from `experience.txt` thresholds."""
    if level >= 99:
        return 100.0, 0
    if level < 1 or exp_u32 is None:
        return 0.0, 0
    floor_xp = PLAYER_LEVEL_EXP_THRESHOLD.get(level, 0)
    next_xp = PLAYER_LEVEL_EXP_THRESHOLD.get(level + 1, floor_xp + 1)
    span = max(1, next_xp - floor_xp)
    pct = max(0.0, min(100.0, (exp_u32 - floor_xp) * 100.0 / span))
    rem = max(0, next_xp - exp_u32)
    return pct, rem


class StatsSqliteStore:
    """Fail-safe local SQLite persistence (`stats.db`) for runs and appraisals."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self._lock = threading.Lock()
        self._conn: sqlite3.Connection | None = None
        self._init_db()

    def _init_db(self) -> None:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=3.0)
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA synchronous=NORMAL;")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sessions (
                    session_uuid TEXT PRIMARY KEY,
                    started_at REAL NOT NULL,
                    ended_at REAL,
                    completed_runs INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_uuid TEXT NOT NULL,
                    run_index INTEGER NOT NULL,
                    character_name TEXT NOT NULL DEFAULT '',
                    area_name TEXT NOT NULL DEFAULT '',
                    primary_level_id INTEGER NOT NULL DEFAULT 0,
                    started_at REAL NOT NULL,
                    ended_at REAL,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
                    combat_sec REAL NOT NULL DEFAULT 0.0,
                    town_sec REAL NOT NULL DEFAULT 0.0,
                    kills_total INTEGER NOT NULL DEFAULT 0,
                    kills_elite INTEGER NOT NULL DEFAULT 0,
                    kills_boss INTEGER NOT NULL DEFAULT 0,
                    exp_gained INTEGER NOT NULL DEFAULT 0,
                    merc_deaths INTEGER NOT NULL DEFAULT 0
                );

                CREATE TABLE IF NOT EXISTS appraisals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    session_uuid TEXT NOT NULL,
                    run_index INTEGER NOT NULL DEFAULT 0,
                    created_at REAL NOT NULL,
                    character_name TEXT NOT NULL DEFAULT '',
                    area_name TEXT NOT NULL DEFAULT '',
                    level_id INTEGER NOT NULL DEFAULT 0,
                    item_name TEXT NOT NULL,
                    fingerprint TEXT NOT NULL DEFAULT '',
                    is_duplicate INTEGER NOT NULL DEFAULT 0,
                    verdict TEXT NOT NULL,
                    loot_score INTEGER NOT NULL DEFAULT 0,
                    one_liner TEXT NOT NULL DEFAULT '',
                    web_searched INTEGER NOT NULL DEFAULT 0
                );

                CREATE INDEX IF NOT EXISTS idx_appraisals_session ON appraisals(session_uuid);
                CREATE INDEX IF NOT EXISTS idx_runs_session ON runs(session_uuid);

                CREATE TABLE IF NOT EXISTS run_areas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER,
                    session_uuid TEXT NOT NULL,
                    run_index INTEGER NOT NULL,
                    character_name TEXT NOT NULL DEFAULT '',
                    level_id INTEGER NOT NULL DEFAULT 0,
                    area_name TEXT NOT NULL DEFAULT '',
                    combat_sec REAL NOT NULL DEFAULT 0.0
                );
                CREATE INDEX IF NOT EXISTS idx_run_areas_run_id ON run_areas(run_id);
                """
            )
            # Seamless in-place migration for existing Phase 1A / 1B `stats.db` databases
            existing_run_cols = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            for col_name, col_ddl in (
                ("kills_total", "INTEGER NOT NULL DEFAULT 0"),
                ("kills_elite", "INTEGER NOT NULL DEFAULT 0"),
                ("kills_boss", "INTEGER NOT NULL DEFAULT 0"),
                ("exp_gained", "INTEGER NOT NULL DEFAULT 0"),
                ("merc_deaths", "INTEGER NOT NULL DEFAULT 0"),
                ("primary_level_id", "INTEGER NOT NULL DEFAULT 0"),
                ("combat_sec", "REAL NOT NULL DEFAULT 0.0"),
                ("town_sec", "REAL NOT NULL DEFAULT 0.0"),
            ):
                if col_name not in existing_run_cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col_name} {col_ddl}")

            existing_app_cols = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(appraisals)").fetchall()
            }
            if "level_id" not in existing_app_cols:
                conn.execute("ALTER TABLE appraisals ADD COLUMN level_id INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except Exception:
                pass
            self._conn = conn
        except Exception as exc:
            logger.warning("SQLite stats store disabled (could not open %s): %s", self.db_path, exc)
            self._conn = None

    def _commit_and_checkpoint_locked(self) -> None:
        """Commit transaction and immediately flush WAL frames into `stats.db` (`stats.db-wal` -> 0 bytes).

        Guarantees `stats.db` is always 100% self-contained on disk (with live updated file mtime)
        even while the tray app is running or if Windows shuts down without an explicit Tray -> Quit.
        """
        if self._conn is None:
            return
        self._conn.commit()
        try:
            self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
        except Exception:
            pass

    def record_session_start(self, session_uuid: str, started_at: float) -> None:
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO sessions(session_uuid, started_at, completed_runs) VALUES (?, ?, 0)",
                    (session_uuid, started_at),
                )
                self._commit_and_checkpoint_locked()
            except Exception as exc:
                logger.debug("SQLite record_session_start skipped: %s", exc)

    def record_session_progress(self, session_uuid: str, ended_at: float, completed_runs: int) -> None:
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    "UPDATE sessions SET ended_at = ?, completed_runs = ? WHERE session_uuid = ?",
                    (ended_at, completed_runs, session_uuid),
                )
                self._commit_and_checkpoint_locked()
            except Exception as exc:
                logger.debug("SQLite record_session_progress skipped: %s", exc)

    def insert_completed_run(
        self,
        *,
        session_uuid: str,
        run_index: int,
        character_name: str,
        area_name: str,
        primary_level_id: int = 0,
        started_at: float,
        ended_at: float,
        duration_sec: float,
        combat_sec: float = 0.0,
        town_sec: float = 0.0,
        kills_total: int = 0,
        kills_elite: int = 0,
        kills_boss: int = 0,
        exp_gained: int = 0,
        merc_deaths: int = 0,
        area_breakdown: list[tuple[int, str, float]] | None = None,
    ) -> int | None:
        with self._lock:
            if self._conn is None:
                return None
            try:
                cur = self._conn.execute(
                    """
                    INSERT INTO runs(
                        session_uuid, run_index, character_name, area_name, primary_level_id,
                        started_at, ended_at, duration_sec, combat_sec, town_sec,
                        kills_total, kills_elite, kills_boss, exp_gained, merc_deaths
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_uuid,
                        run_index,
                        character_name,
                        area_name,
                        primary_level_id,
                        started_at,
                        ended_at,
                        duration_sec,
                        combat_sec,
                        town_sec,
                        kills_total,
                        kills_elite,
                        kills_boss,
                        exp_gained,
                        merc_deaths,
                    ),
                )
                run_row_id = int(cur.lastrowid) if cur.lastrowid is not None else None
                if run_row_id is not None and area_breakdown:
                    self._conn.executemany(
                        """
                        INSERT INTO run_areas(
                            run_id, session_uuid, run_index, character_name, level_id, area_name, combat_sec
                        )
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        [
                            (run_row_id, session_uuid, run_index, character_name, int(lid), str(anm), float(csec))
                            for lid, anm, csec in area_breakdown
                            if csec > 0.0
                        ],
                    )
                self._conn.execute(
                    "UPDATE sessions SET ended_at = ?, completed_runs = ? WHERE session_uuid = ?",
                    (ended_at, run_index, session_uuid),
                )
                self._commit_and_checkpoint_locked()
                return run_row_id
            except Exception as exc:
                logger.debug("SQLite insert_completed_run skipped: %s", exc)
                return None

    def insert_appraisal(
        self,
        *,
        session_uuid: str,
        run_index: int,
        created_at: float,
        character_name: str,
        area_name: str,
        level_id: int = 0,
        item_name: str,
        fingerprint: str,
        is_duplicate: bool,
        verdict: str,
        loot_score: int,
        one_liner: str,
        web_searched: bool,
    ) -> None:
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    """
                    INSERT INTO appraisals(
                        session_uuid, run_index, created_at, character_name, area_name, level_id,
                        item_name, fingerprint, is_duplicate, verdict, loot_score, one_liner, web_searched
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_uuid,
                        run_index,
                        created_at,
                        character_name,
                        area_name,
                        level_id,
                        item_name,
                        fingerprint,
                        1 if is_duplicate else 0,
                        verdict,
                        loot_score,
                        one_liner,
                        1 if web_searched else 0,
                    ),
                )
                self._commit_and_checkpoint_locked()
            except Exception as exc:
                logger.debug("SQLite insert_appraisal skipped: %s", exc)

    def fetch_career_raw_data(
        self,
    ) -> tuple[list[tuple[object, ...]], list[tuple[object, ...]], list[tuple[object, ...]]] | None:
        """Load all persisted `(runs_rows, run_areas_rows, appraisals_rows)` for Career Ledger aggregation."""
        with self._lock:
            if self._conn is None:
                return None
            try:
                runs_rows = self._conn.execute(
                    """
                    SELECT id, session_uuid, run_index, character_name, area_name, primary_level_id,
                           duration_sec, combat_sec, town_sec,
                           kills_total, kills_elite, kills_boss, exp_gained, merc_deaths
                    FROM runs
                    ORDER BY id ASC
                    """
                ).fetchall()
                run_areas_rows = self._conn.execute(
                    """
                    SELECT run_id, level_id, area_name, combat_sec
                    FROM run_areas
                    WHERE combat_sec > 0.0
                    ORDER BY id ASC
                    """
                ).fetchall()
                appraisals_rows = self._conn.execute(
                    """
                    SELECT id, session_uuid, run_index, created_at, character_name,
                           area_name, level_id, item_name, fingerprint, is_duplicate,
                           verdict, loot_score, one_liner
                    FROM appraisals
                    ORDER BY id ASC
                    """
                ).fetchall()
                return runs_rows, run_areas_rows, appraisals_rows
            except Exception as exc:
                logger.warning("SQLite fetch_career_raw_data failed: %s", exc)
                return None

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
                except Exception:
                    pass
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None


class SessionStatsTracker:
    """Thread-safe tracker for tonight's session, individual game runs, and deduplicated loot stats."""

    def __init__(
        self,
        db_path: Path | None = None,
        *,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._store = StatsSqliteStore(db_path) if db_path is not None else None
        self._session_uuid: str = ""
        self._started_mono: float = 0.0
        self._started_epoch: float = 0.0

        self._memory_tracking_active: bool = False
        self._area_tracking_active: bool = False
        self._character_name: str = ""
        self._characters_seen: list[str] = []
        self._last_combat_area: str = ""
        self._last_combat_level_id: int = 0
        self._last_combat_char: str = ""

        self._active_run: _ActiveRunState | None = None
        self._completed_runs: int = 0
        self._completed_runs_sec: float = 0.0
        self._completed_combat_sec: float = 0.0
        self._completed_town_sec: float = 0.0
        self._combat_runs_completed: int = 0
        self._run_sequence_id: int = 0

        self._total_calls: int = 0
        self._unique_items: int = 0
        self._duplicate_calls: int = 0
        self._skipped_or_errors: int = 0

        self._verdict_counts: dict[str, int] = {
            "UPGRADE": 0,
            "KEEP": 0,
            "STASH": 0,
            "CLOWN": 0,
        }
        self._seen_fingerprints: set[str] = set()
        self._seen_fp_entries: list[_SeenFingerprintEntry] = []
        # (run_sequence_id, canonical_name) -> last_seen_mono
        self._recent_name_seen_at: dict[tuple[int, str], float] = {}
        self._best_drop: BestDropRecord | None = None
        self._best_rank_tuple: tuple[int, int, int] = (-1, -1, -1)
        self._item_seq: int = 0

        self._combat_telemetry_active: bool = False
        self._total_kills: int = 0
        self._elite_kills: int = 0
        self._boss_kills: int = 0
        self._merc_deaths: int = 0
        self._char_combat_states: dict[str, _CharCombatState] = {}

        # In-memory career fallback archive used ONLY when `db_path is None` (or SQLite open failed)
        self._mem_runs_archive: list[tuple[object, ...]] = []
        self._mem_run_areas_archive: list[tuple[object, ...]] = []
        self._mem_appraisals_archive: list[tuple[object, ...]] = []
        self._mem_next_run_id: int = 1
        self._mem_next_app_id: int = 1

        self.reset_session(now_mono=now_mono, now_epoch=now_epoch)

    def reset_session(
        self,
        *,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> None:
        """Start a fresh in-memory session counter while preserving historical rows in `stats.db`."""
        mono = time.monotonic() if now_mono is None else now_mono
        epoch = time.time() if now_epoch is None else now_epoch

        with self._lock:
            was_in_game = self._active_run is not None
            prev_token = self._active_run.session_token if self._active_run is not None else 0
            prev_cur_lvl_id = self._active_run.current_level_id if self._active_run is not None else 0
            prev_cur_area = self._active_run.current_area_name if self._active_run is not None else ""
            prev_in_town = self._active_run.currently_in_town if self._active_run is not None else False
            prev_area_known = self._active_run.area_known if self._active_run is not None else False
            prev_char = self._character_name
            prev_area = self._last_combat_area
            prev_combat_lvl_id = self._last_combat_level_id
            prev_combat_char = self._last_combat_char
            prev_mem_active = self._memory_tracking_active
            prev_area_tracking = self._area_tracking_active
            prev_combat_active = self._combat_telemetry_active
            prev_cs = self._char_combat_states.get(prev_char) if prev_char else None
            carry_level = prev_cs.level if prev_cs is not None else 0
            carry_mf = prev_cs.magic_find_pct if prev_cs is not None else 0
            carry_exp = prev_cs.latest_exp_u32 if prev_cs is not None else None

            if self._session_uuid and self._store is not None:
                self._finalize_active_run_locked(mono, epoch)
                self._store.record_session_progress(self._session_uuid, epoch, self._completed_runs)

            self._session_uuid = uuid.uuid4().hex[:16]
            self._started_mono = mono
            self._started_epoch = epoch

            self._memory_tracking_active = prev_mem_active
            self._area_tracking_active = prev_area_tracking and was_in_game
            self._character_name = prev_char
            self._characters_seen = [prev_char] if prev_char else []
            self._last_combat_area = prev_area if (was_in_game and not prev_in_town) else ""
            self._last_combat_level_id = prev_combat_lvl_id if (was_in_game and not prev_in_town) else 0
            self._last_combat_char = prev_combat_char if (was_in_game and not prev_in_town) else ""

            self._completed_runs = 0
            self._completed_runs_sec = 0.0
            self._completed_combat_sec = 0.0
            self._completed_town_sec = 0.0
            self._combat_runs_completed = 0
            self._run_sequence_id = 1 if was_in_game else 0
            self._active_run = (
                _ActiveRunState(
                    db_run_id=None,
                    run_index=1,
                    started_mono=mono,
                    started_epoch=epoch,
                    last_tick_mono=mono,
                    character_name=prev_char,
                    area_name="" if prev_in_town else prev_cur_area,
                    current_level_id=prev_cur_lvl_id,
                    current_area_name=prev_cur_area,
                    currently_in_town=prev_in_town,
                    area_known=prev_area_known,
                    primary_combat_level_id=0 if prev_in_town else prev_cur_lvl_id,
                    session_token=prev_token,
                    start_exp_u32=carry_exp,
                    latest_exp_u32=carry_exp,
                )
                if was_in_game
                else None
            )

            self._total_calls = 0
            self._unique_items = 0
            self._duplicate_calls = 0
            self._skipped_or_errors = 0
            for k in self._verdict_counts:
                self._verdict_counts[k] = 0
            self._seen_fingerprints.clear()
            self._seen_fp_entries.clear()
            self._recent_name_seen_at.clear()
            self._best_drop = None
            self._best_rank_tuple = (-1, -1, -1)
            self._item_seq = 0

            self._combat_telemetry_active = prev_combat_active and was_in_game
            self._total_kills = 0
            self._elite_kills = 0
            self._boss_kills = 0
            self._merc_deaths = 0
            self._char_combat_states.clear()
            if was_in_game and prev_char and (carry_level > 0 or carry_exp is not None):
                self._char_combat_states[prev_char] = _CharCombatState(
                    character_name=prev_char,
                    level=carry_level,
                    magic_find_pct=carry_mf,
                    baseline_exp_u32=carry_exp,
                    latest_exp_u32=carry_exp,
                    completed_in_game_sec=0.0,
                    completed_combat_sec=0.0,
                )

            if self._store is not None:
                self._store.record_session_start(self._session_uuid, epoch)

    def _advance_run_clock_locked(self, run: _ActiveRunState, mono: float) -> None:
        """Accrue elapsed seconds since `run.last_tick_mono` into `town_sec` or `combat_sec`."""
        dt = max(0.0, mono - run.last_tick_mono)
        run.last_tick_mono = mono
        if dt <= 0.0:
            return
        if run.area_known and run.currently_in_town:
            run.town_sec += dt
        else:
            run.combat_sec += dt
            if run.current_level_id > 0 and not is_town_level_id(run.current_level_id):
                run.level_combat_sec[run.current_level_id] = (
                    run.level_combat_sec.get(run.current_level_id, 0.0) + dt
                )
            elif run.current_area_name and not is_town_location(area_name=run.current_area_name):
                run.area_name_combat_sec[run.current_area_name] = (
                    run.area_name_combat_sec.get(run.current_area_name, 0.0) + dt
                )

    def _update_run_location_locked(
        self,
        run: _ActiveRunState,
        mono: float,
        *,
        level_id: int = 0,
        area_name: str = "",
    ) -> None:
        """Advance run clock up to `mono`, then apply any new `(level_id, area_name)` transition."""
        has_loc = level_id > 0 or bool(area_name)
        if not has_loc:
            self._advance_run_clock_locked(run, mono)
            return

        self._area_tracking_active = True
        new_in_town = is_town_location(level_id=level_id, area_name=area_name)
        resolved_name = (
            get_level_name_i18n(level_id, "zh-CN")
            if level_id > 0
            else area_name.strip()
        )

        # First location fix right after opening a run (`<= 3.0s` startup gap between 500ms ammo & 1s telemetry):
        # retro-classify that initial sub-second bootstrap window into the actual spawn location (`Town` vs `Field`)!
        if not run.area_known and (mono - run.started_mono) <= 3.0 and run.town_sec == 0.0:
            total_so_far = max(0.0, mono - run.started_mono)
            run.last_tick_mono = mono
            run.area_known = True
            run.currently_in_town = new_in_town
            run.current_level_id = level_id
            run.current_area_name = resolved_name
            if new_in_town:
                run.combat_sec = 0.0
                run.town_sec = total_so_far
            else:
                run.combat_sec = total_so_far
                run.town_sec = 0.0
                if level_id > 0:
                    run.level_combat_sec[level_id] = total_so_far
                elif resolved_name:
                    run.area_name_combat_sec[resolved_name] = total_so_far
        else:
            self._advance_run_clock_locked(run, mono)
            run.area_known = True
            run.currently_in_town = new_in_town
            if level_id > 0:
                run.current_level_id = level_id
            if resolved_name:
                run.current_area_name = resolved_name

        if not new_in_town:
            c_owner = run.character_name or self._character_name
            if c_owner:
                self._last_combat_char = c_owner
            if level_id > 0:
                self._last_combat_level_id = level_id
                run.primary_combat_level_id = level_id
            if resolved_name:
                self._last_combat_area = resolved_name
                run.area_name = resolved_name

    @staticmethod
    def _resolve_primary_run_area(run: _ActiveRunState, fallback_area: str) -> tuple[int, str]:
        """Pick the combat zone where the player spent the most field time during `run`."""
        if run.level_combat_sec:
            grouped: dict[int, float] = {}
            for lid, csec in run.level_combat_sec.items():
                clid = canonicalize_level_id(lid)
                grouped[clid] = grouped.get(clid, 0.0) + csec
            best_lid = max(grouped, key=lambda k: grouped[k])
            return best_lid, get_level_name_i18n(best_lid, "zh-CN")
        if run.primary_combat_level_id > 0:
            clid = canonicalize_level_id(run.primary_combat_level_id)
            return clid, get_level_name_i18n(clid, "zh-CN")
        if run.area_name_combat_sec:
            best_nm = max(run.area_name_combat_sec, key=lambda k: run.area_name_combat_sec[k])
            return 0, best_nm
        if run.area_known and run.combat_sec <= 0.0:
            return 0, ""
        return 0, (run.area_name or fallback_area)

    def _finalize_active_run_locked(self, mono: float, epoch: float) -> None:
        run = self._active_run
        if run is None:
            return
        self._advance_run_clock_locked(run, mono)
        self._active_run = None
        dur = max(0.0, mono - run.started_mono)
        if dur < MIN_VALID_RUN_SECONDS:
            return
        combat_dur = max(0.0, run.combat_sec)
        town_dur = max(0.0, run.town_sec)
        self._completed_runs += 1
        self._completed_runs_sec += dur
        self._completed_combat_sec += combat_dur
        self._completed_town_sec += town_dur
        if combat_dur >= MIN_VALID_RUN_SECONDS:
            self._combat_runs_completed += 1
        c_name = run.character_name or self._character_name
        if c_name:
            cs = self._char_combat_states.setdefault(c_name, _CharCombatState(character_name=c_name))
            cs.completed_in_game_sec += dur
            cs.completed_combat_sec += combat_dur
        run_exp_gained = (
            (run.latest_exp_u32 - run.start_exp_u32)
            if (run.start_exp_u32 is not None and run.latest_exp_u32 is not None)
            else 0
        )
        prim_lid, prim_area = self._resolve_primary_run_area(run, self._last_combat_area)
        area_breakdown: list[tuple[int, str, float]] = []
        for lid, csec in sorted(run.level_combat_sec.items()):
            if lid > 0 and csec > 0.0 and not is_town_level_id(lid):
                area_breakdown.append((lid, get_level_name_i18n(lid, "zh-CN"), csec))
        for anm, csec in sorted(run.area_name_combat_sec.items()):
            if anm and csec > 0.0 and not is_town_location(area_name=anm):
                area_breakdown.append((0, anm, csec))

        if self._store is not None:
            self._store.insert_completed_run(
                session_uuid=self._session_uuid,
                run_index=self._completed_runs,
                character_name=c_name,
                area_name=prim_area,
                primary_level_id=prim_lid,
                started_at=run.started_epoch,
                ended_at=epoch,
                duration_sec=dur,
                combat_sec=combat_dur,
                town_sec=town_dur,
                kills_total=run.kills_total,
                kills_elite=run.kills_elite,
                kills_boss=run.kills_boss,
                exp_gained=run_exp_gained,
                merc_deaths=run.merc_deaths,
                area_breakdown=area_breakdown,
            )
        else:
            rid = self._mem_next_run_id
            self._mem_next_run_id += 1
            self._mem_runs_archive.append(
                (
                    rid,
                    self._session_uuid,
                    self._completed_runs,
                    c_name,
                    prim_area,
                    prim_lid,
                    dur,
                    combat_dur,
                    town_dur,
                    run.kills_total,
                    run.kills_elite,
                    run.kills_boss,
                    run_exp_gained,
                    run.merc_deaths,
                )
            )
            for lid, anm, csec in area_breakdown:
                self._mem_run_areas_archive.append((rid, lid, anm, csec))

    def observe_game_state(
        self,
        *,
        in_game: bool,
        character_name: str = "",
        area_name: str = "",
        level_id: int = 0,
        session_token: int = 0,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> None:
        """Update run boundaries and active character/combat-area context from zero-cost memory snapshots."""
        mono = time.monotonic() if now_mono is None else now_mono
        epoch = time.time() if now_epoch is None else now_epoch
        clean_char = (character_name or "").strip()
        clean_area = (area_name or "").strip()

        with self._lock:
            self._memory_tracking_active = True
            if clean_char:
                self._character_name = clean_char
                if clean_char not in self._characters_seen:
                    self._characters_seen.append(clean_char)

            if in_game:
                # Double-insurance run split: if `pGame` address (`session_token`) or `character_name`
                # changed between two polls (even if reload completed in <500ms without observing `in_game=False`),
                # finalize the old run immediately and open a brand-new run!
                if self._active_run is not None:
                    token_changed = (
                        session_token != 0
                        and self._active_run.session_token != 0
                        and session_token != self._active_run.session_token
                    )
                    char_changed = (
                        bool(clean_char)
                        and bool(self._active_run.character_name)
                        and clean_char != self._active_run.character_name
                    )
                    if token_changed or char_changed:
                        self._finalize_active_run_locked(mono, epoch)

                if self._active_run is None:
                    self._run_sequence_id += 1
                    self._active_run = _ActiveRunState(
                        db_run_id=None,
                        run_index=self._completed_runs + 1,
                        started_mono=mono,
                        started_epoch=epoch,
                        last_tick_mono=mono,
                        character_name=self._character_name,
                        area_name="",
                        session_token=session_token,
                    )
                else:
                    if clean_char:
                        self._active_run.character_name = clean_char
                    if session_token != 0 and self._active_run.session_token == 0:
                        self._active_run.session_token = session_token

                self._update_run_location_locked(
                    self._active_run,
                    mono,
                    level_id=level_id,
                    area_name=clean_area,
                )
            else:
                if self._active_run is not None:
                    self._finalize_active_run_locked(mono, epoch)

    def observe_combat_telemetry(
        self,
        *,
        in_game: bool = True,
        character_name: str = "",
        session_token: int = 0,
        character_level: int = 0,
        experience_u32: int | None = None,
        magic_find_pct: int = 0,
        level_id: int = 0,
        area_name: str = "",
        new_total_kills: int = 0,
        new_elite_kills: int = 0,
        new_boss_kills: int = 0,
        new_merc_deaths: int = 0,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> None:
        """Ingest incremental 1.0s offline single-player combat, LevelId (town vs field) & player XP/MF telemetry."""
        mono = time.monotonic() if now_mono is None else now_mono
        epoch = time.time() if now_epoch is None else now_epoch
        clean_char = (character_name or "").strip()
        clean_area = (area_name or "").strip()

        with self._lock:
            self._memory_tracking_active = True
            if not in_game:
                if self._active_run is not None:
                    self._finalize_active_run_locked(mono, epoch)
                return

            self._combat_telemetry_active = True
            if clean_char:
                self._character_name = clean_char
                if clean_char not in self._characters_seen:
                    self._characters_seen.append(clean_char)

            if self._active_run is not None:
                token_changed = (
                    session_token != 0
                    and self._active_run.session_token != 0
                    and session_token != self._active_run.session_token
                )
                char_changed = (
                    bool(clean_char)
                    and bool(self._active_run.character_name)
                    and clean_char != self._active_run.character_name
                )
                if token_changed or char_changed:
                    self._finalize_active_run_locked(mono, epoch)

            if self._active_run is None:
                self._run_sequence_id += 1
                self._active_run = _ActiveRunState(
                    db_run_id=None,
                    run_index=self._completed_runs + 1,
                    started_mono=mono,
                    started_epoch=epoch,
                    last_tick_mono=mono,
                    character_name=self._character_name,
                    area_name="",
                    session_token=session_token,
                )
            else:
                if clean_char:
                    self._active_run.character_name = clean_char
                if session_token != 0 and self._active_run.session_token == 0:
                    self._active_run.session_token = session_token

            self._update_run_location_locked(
                self._active_run,
                mono,
                level_id=level_id,
                area_name=clean_area,
            )

            char_key = self._character_name or "__default__"
            cs = self._char_combat_states.setdefault(
                char_key, _CharCombatState(character_name=char_key)
            )
            if character_level > 0:
                cs.level = int(character_level)
            cs.magic_find_pct = int(magic_find_pct)

            if experience_u32 is not None:
                exp_val = int(experience_u32) & 0xFFFFFFFF
                if cs.baseline_exp_u32 is None:
                    cs.baseline_exp_u32 = exp_val
                cs.latest_exp_u32 = exp_val
                if self._active_run.start_exp_u32 is None:
                    self._active_run.start_exp_u32 = exp_val
                self._active_run.latest_exp_u32 = exp_val

            dk = max(0, int(new_total_kills))
            de = max(0, int(new_elite_kills))
            db = max(0, int(new_boss_kills))
            dm = max(0, int(new_merc_deaths))

            self._total_kills += dk
            self._elite_kills += de
            self._boss_kills += db
            self._merc_deaths += dm

            self._active_run.kills_total += dk
            self._active_run.kills_elite += de
            self._active_run.kills_boss += db
            self._active_run.merc_deaths += dm

    def _is_near_duplicate_fingerprint_locked(
        self,
        *,
        head_key: str,
        attr_tokens: Counter[str],
        socket_sig: str,
        title_rolls: frozenset[str],
        mono: float,
    ) -> bool:
        """Detect AI fingerprint drift on the same item (e.g. omitted durability `28` on re-appraisal)
        without ever merging distinct-roll items (`18%` vs `30%` Nagelring, `27%` vs `39%` Chance Guards,
        or `0os` pre-cube vs `4os` post-cube bases).
        """
        if not head_key:
            return False
        len_a = sum(attr_tokens.values())
        if len_a < 4:
            return False

        for prev in reversed(self._seen_fp_entries):
            if prev.head_key != head_key:
                continue
            same_run = prev.run_seq_id == self._run_sequence_id
            if not same_run and abs(mono - prev.seen_mono) > FUZZY_FINGERPRINT_WINDOW_SECONDS:
                continue
            if socket_sig and prev.socket_sig and socket_sig != prev.socket_sig:
                continue
            if title_rolls and prev.title_rolls and title_rolls != prev.title_rolls:
                continue

            len_b = sum(prev.attr_tokens.values())
            if len_b < 4:
                continue
            min_len = min(len_a, len_b)
            max_len = max(len_a, len_b)
            inter_len = sum((attr_tokens & prev.attr_tokens).values())

            # Case 1: 100% multiset subset with <=2 extra boilerplate tokens (durability / ilvl)
            if inter_len == min_len and (max_len - min_len) <= 2:
                return True
            # Case 2: >=6 tokens where at most 1 boilerplate token was swapped (e.g. durability vs ilvl)
            if (
                min_len >= 6
                and inter_len >= (min_len - 1)
                and (max_len - min_len) <= 1
                and (inter_len / max_len) >= 0.75
            ):
                return True
        return False

    def record_appraisal(
        self,
        *,
        verdict: str,
        item_name: str,
        one_liner: str,
        loot_score: int | None = None,
        tooltip_fingerprint: str = "",
        is_error: bool = False,
        is_no_item: bool = False,
        web_searched: bool = False,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> bool:
        """Record an appraisal event. Returns `True` if counted as a NEW unique item, `False` if duplicate/skipped."""
        mono = time.monotonic() if now_mono is None else now_mono
        epoch = time.time() if now_epoch is None else now_epoch

        norm_verdict = (verdict or "CLOWN").strip().upper()
        if norm_verdict not in VERDICT_TIER_RANK:
            norm_verdict = "CLOWN"
        clean_name = (item_name or "").strip()
        clean_oneliner = (one_liner or "").strip()

        if not is_error and not is_no_item and is_no_item_placeholder(clean_name, clean_oneliner):
            is_no_item = True

        with self._lock:
            self._total_calls += 1
            if is_error or is_no_item:
                self._skipped_or_errors += 1
                return False

            score = clamp_loot_score(loot_score, norm_verdict)
            canon_fp = canonicalize_fingerprint(tooltip_fingerprint)
            canon_name = canonicalize_item_name(clean_name)
            socket_sig = extract_socket_signature(clean_name)
            title_rolls = extract_title_roll_tags(clean_name)
            cur_run_num = self._completed_runs + (1 if self._active_run is not None else 0)
            name_bucket = (self._run_sequence_id, canon_name)

            is_dup = False
            if canon_fp:
                head_key, attr_tokens = split_fingerprint_head_and_tokens(canon_fp)
                if canon_fp in self._seen_fingerprints or self._is_near_duplicate_fingerprint_locked(
                    head_key=head_key,
                    attr_tokens=attr_tokens,
                    socket_sig=socket_sig,
                    title_rolls=title_rolls,
                    mono=mono,
                ):
                    is_dup = True
                else:
                    self._seen_fingerprints.add(canon_fp)
                    self._seen_fp_entries.append(
                        _SeenFingerprintEntry(
                            canon_fp=canon_fp,
                            head_key=head_key,
                            attr_tokens=attr_tokens,
                            socket_sig=socket_sig,
                            title_rolls=title_rolls,
                            run_seq_id=self._run_sequence_id,
                            seen_mono=mono,
                        )
                    )
                    if canon_name:
                        self._recent_name_seen_at[name_bucket] = mono
            elif canon_name:
                prev_seen = self._recent_name_seen_at.get(name_bucket)
                if prev_seen is not None and (mono - prev_seen) <= FALLBACK_DEDUP_WINDOW_SECONDS:
                    is_dup = True
                self._recent_name_seen_at[name_bucket] = mono

            attr_char = (
                self._active_run.character_name
                if (self._active_run is not None and self._active_run.character_name)
                else self._character_name
            )
            same_combat_char = (
                not attr_char
                or not self._last_combat_char
                or attr_char == self._last_combat_char
            )
            if self._active_run is not None and self._active_run.primary_combat_level_id > 0:
                attr_lvl_id = self._active_run.primary_combat_level_id
            elif self._last_combat_level_id > 0 and same_combat_char:
                # Covers post-boss `Save & Exit -> New Game -> ID with Cain in town` before next field entry!
                attr_lvl_id = self._last_combat_level_id
            elif (
                self._active_run is not None
                and self._active_run.area_known
                and self._active_run.currently_in_town
            ):
                # Pure-town session where this character has not visited any combat field yet
                attr_lvl_id = self._active_run.current_level_id
            else:
                attr_lvl_id = self._last_combat_level_id if same_combat_char else 0

            if attr_lvl_id > 0:
                attr_area = get_level_name_i18n(attr_lvl_id, "zh-CN")
            elif self._active_run is not None and self._active_run.area_name:
                attr_area = self._active_run.area_name
            elif self._last_combat_area and same_combat_char:
                attr_area = self._last_combat_area
            elif (
                self._active_run is not None
                and self._active_run.area_known
                and self._active_run.currently_in_town
                and self._active_run.current_area_name
            ):
                attr_area = self._active_run.current_area_name
            else:
                attr_area = ""

            if self._store is not None:
                self._store.insert_appraisal(
                    session_uuid=self._session_uuid,
                    run_index=cur_run_num,
                    created_at=epoch,
                    character_name=attr_char,
                    area_name=attr_area,
                    level_id=attr_lvl_id,
                    item_name=clean_name,
                    fingerprint=canon_fp or canon_name,
                    is_duplicate=is_dup,
                    verdict=norm_verdict,
                    loot_score=score,
                    one_liner=clean_oneliner,
                    web_searched=web_searched,
                )
            else:
                aid = self._mem_next_app_id
                self._mem_next_app_id += 1
                self._mem_appraisals_archive.append(
                    (
                        aid,
                        self._session_uuid,
                        cur_run_num,
                        epoch,
                        attr_char,
                        attr_area,
                        attr_lvl_id,
                        clean_name,
                        canon_fp or canon_name,
                        1 if is_dup else 0,
                        norm_verdict,
                        score,
                        clean_oneliner,
                    )
                )

            if is_dup:
                self._duplicate_calls += 1
                return False

            self._unique_items += 1
            self._verdict_counts[norm_verdict] = self._verdict_counts.get(norm_verdict, 0) + 1
            self._item_seq += 1

            tier_rank = VERDICT_TIER_RANK[norm_verdict]
            if tier_rank > 0:
                cand_rank = (tier_rank, score, self._item_seq)
                if cand_rank > self._best_rank_tuple:
                    self._best_rank_tuple = cand_rank
                    self._best_drop = BestDropRecord(
                        verdict=norm_verdict,
                        item_name=clean_name,
                        one_liner=clean_oneliner,
                        loot_score=score,
                        run_number=cur_run_num,
                        character_name=attr_char,
                        area_name=attr_area,
                        level_id=attr_lvl_id,
                    )
            return True

    def snapshot(self, *, now_mono: float | None = None) -> SessionStatsSnapshot:
        """Capture an atomic snapshot of current session & run statistics."""
        mono = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            elapsed = max(0.0, mono - self._started_mono)
            in_run = self._active_run is not None
            cur_run_sec = max(0.0, mono - self._active_run.started_mono) if self._active_run is not None else 0.0
            if self._active_run is not None:
                pending_dt = max(0.0, mono - self._active_run.last_tick_mono)
                if self._active_run.area_known and self._active_run.currently_in_town:
                    cur_run_combat_sec = self._active_run.combat_sec
                    cur_run_town_sec = self._active_run.town_sec + pending_dt
                else:
                    cur_run_combat_sec = self._active_run.combat_sec + pending_dt
                    cur_run_town_sec = self._active_run.town_sec
                cur_lvl_id = self._active_run.current_level_id
                cur_area_nm = self._active_run.current_area_name
                cur_in_town = self._active_run.currently_in_town if self._active_run.area_known else False
            else:
                cur_run_combat_sec = 0.0
                cur_run_town_sec = 0.0
                cur_lvl_id = 0
                cur_area_nm = ""
                cur_in_town = False

            comp_runs = self._completed_runs
            run_num = comp_runs + (1 if in_run else 0)
            in_game_total = self._completed_runs_sec + cur_run_sec
            combat_field_total = self._completed_combat_sec + cur_run_combat_sec
            town_total = self._completed_town_sec + cur_run_town_sec

            if comp_runs > 0:
                avg_run = self._completed_runs_sec / comp_runs
            elif in_run:
                avg_run = cur_run_sec
            else:
                avg_run = 0.0

            if self._combat_runs_completed > 0:
                avg_combat_run = self._completed_combat_sec / self._combat_runs_completed
            elif in_run and cur_run_combat_sec > 0.0:
                avg_combat_run = cur_run_combat_sec
            else:
                avg_combat_run = avg_run

            uniq = self._unique_items
            up_c = self._verdict_counts["UPGRADE"]
            kp_c = self._verdict_counts["KEEP"]
            st_c = self._verdict_counts["STASH"]
            cl_c = self._verdict_counts["CLOWN"]

            def _pct(count: int) -> float:
                return (count * 100.0 / uniq) if uniq > 0 else 0.0

            core_hits = up_c + kp_c
            keepable_hits = up_c + kp_c + st_c
            items_per_keep = (uniq / keepable_hits) if keepable_hits > 0 else 0.0

            active_char_key = self._character_name or "__default__"
            active_cs = self._char_combat_states.get(active_char_key)
            c_lvl = active_cs.level if active_cs is not None else 0
            c_mf = active_cs.magic_find_pct if active_cs is not None else 0
            c_latest_exp = active_cs.latest_exp_u32 if active_cs is not None else None
            lvl_pct, rem_exp = compute_level_progress_and_remaining(c_lvl, c_latest_exp)

            char_net_exp = (
                (active_cs.latest_exp_u32 - active_cs.baseline_exp_u32)
                if (
                    active_cs is not None
                    and active_cs.baseline_exp_u32 is not None
                    and active_cs.latest_exp_u32 is not None
                )
                else 0
            )
            session_net_exp = sum(
                (st.latest_exp_u32 - st.baseline_exp_u32)
                for st in self._char_combat_states.values()
                if st.baseline_exp_u32 is not None and st.latest_exp_u32 is not None
            )

            active_run_for_char = (
                self._active_run is not None
                and (self._active_run.character_name or "__default__") == active_char_key
            )
            # Phase 2A: All combat efficiency denominators (`XP/h`, `ETA`, `kills/min`) use pure
            # town-excluded field combat seconds whenever `area_tracking_active` is live!
            if self._area_tracking_active:
                char_eff_sec = (active_cs.completed_combat_sec if active_cs is not None else 0.0) + (
                    cur_run_combat_sec if active_run_for_char else 0.0
                )
                total_eff_combat_sec = combat_field_total
            else:
                char_eff_sec = (active_cs.completed_in_game_sec if active_cs is not None else 0.0) + (
                    cur_run_sec if active_run_for_char else 0.0
                )
                total_eff_combat_sec = in_game_total

            exp_per_hr = (
                (char_net_exp * 3600.0 / char_eff_sec)
                if (char_net_exp > 0 and char_eff_sec >= 5.0)
                else 0.0
            )
            eta_sec = (
                (rem_exp * 3600.0 / exp_per_hr)
                if (1 <= c_lvl < 99 and rem_exp > 0 and exp_per_hr > 0.0)
                else 0.0
            )
            kills_per_min = (
                (self._total_kills * 60.0 / total_eff_combat_sec)
                if (self._total_kills > 0 and total_eff_combat_sec >= 1.0)
                else 0.0
            )
            cur_run_kills = self._active_run.kills_total if self._active_run is not None else 0
            cur_run_merc_rips = self._active_run.merc_deaths if self._active_run is not None else 0

            return SessionStatsSnapshot(
                session_uuid=self._session_uuid,
                session_elapsed_sec=elapsed,
                memory_tracking_active=self._memory_tracking_active,
                character_name=self._character_name,
                last_combat_area=self._last_combat_area,
                in_current_run=in_run,
                current_run_sec=cur_run_sec,
                completed_runs=comp_runs,
                run_number=run_num,
                in_game_total_sec=in_game_total,
                avg_run_sec=avg_run,
                total_calls=self._total_calls,
                unique_items=uniq,
                duplicate_calls=self._duplicate_calls,
                skipped_or_errors=self._skipped_or_errors,
                upgrade_count=up_c,
                keep_count=kp_c,
                stash_count=st_c,
                clown_count=cl_c,
                upgrade_pct=_pct(up_c),
                keep_pct=_pct(kp_c),
                stash_pct=_pct(st_c),
                clown_pct=_pct(cl_c),
                core_hit_rate_pct=_pct(core_hits),
                keepable_rate_pct=_pct(keepable_hits),
                items_per_keepable=items_per_keep,
                best_drop=self._best_drop,
                characters_seen=tuple(self._characters_seen),
                combat_telemetry_active=self._combat_telemetry_active,
                character_level=c_lvl,
                level_progress_pct=lvl_pct,
                magic_find_pct=c_mf,
                total_kills=self._total_kills,
                elite_kills=self._elite_kills,
                boss_kills=self._boss_kills,
                current_run_kills=cur_run_kills,
                kills_per_min=kills_per_min,
                char_net_exp=char_net_exp,
                session_net_exp=session_net_exp,
                exp_per_hour=exp_per_hr,
                eta_next_level_sec=eta_sec,
                merc_deaths=self._merc_deaths,
                current_run_merc_deaths=cur_run_merc_rips,
                area_tracking_active=self._area_tracking_active,
                current_level_id=cur_lvl_id,
                current_area_name=cur_area_nm,
                currently_in_town=cur_in_town,
                last_combat_level_id=self._last_combat_level_id,
                combat_field_total_sec=combat_field_total,
                town_total_sec=town_total,
                current_run_combat_sec=cur_run_combat_sec,
                current_run_town_sec=cur_run_town_sec,
                combat_runs_completed=self._combat_runs_completed,
                avg_combat_run_sec=avg_combat_run,
            )

    def career_snapshot(self, *, now_mono: float | None = None) -> CareerStatsSnapshot:
        """Aggregate all-time `stats.db` history + current live unfinished run into a Career Due-Diligence Snapshot."""
        mono = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            raw_db = self._store.fetch_career_raw_data() if self._store is not None else None
            if raw_db is not None:
                runs_rows, run_areas_rows, appraisals_rows = raw_db
            else:
                runs_rows = list(self._mem_runs_archive)
                run_areas_rows = list(self._mem_run_areas_archive)
                appraisals_rows = list(self._mem_appraisals_archive)

            skipped_now = self._skipped_or_errors
            cur_suid = self._session_uuid

            # Snapshot live active run (if >= MIN_VALID_RUN_SECONDS) without finalizing/mutating it
            has_live_run = False
            live_char = ""
            live_dur = 0.0
            live_combat_sec = 0.0
            live_town_sec = 0.0
            live_kills = 0
            live_elites = 0
            live_bosses = 0
            live_merc_rips = 0
            live_exp_gained = 0
            live_area_entries: list[tuple[int, str, float]] = []

            if self._active_run is not None:
                ar = self._active_run
                cand_dur = max(0.0, mono - ar.started_mono)
                if cand_dur >= MIN_VALID_RUN_SECONDS:
                    has_live_run = True
                    live_dur = cand_dur
                    pending_dt = max(0.0, mono - ar.last_tick_mono)
                    in_town_now = bool(ar.area_known and ar.currently_in_town)
                    live_combat_sec = max(0.0, ar.combat_sec + (0.0 if in_town_now else pending_dt))
                    live_town_sec = max(0.0, ar.town_sec + (pending_dt if in_town_now else 0.0))
                    live_char = (ar.character_name or self._character_name).strip()
                    live_kills = ar.kills_total
                    live_elites = ar.kills_elite
                    live_bosses = ar.kills_boss
                    live_merc_rips = ar.merc_deaths
                    if ar.start_exp_u32 is not None and ar.latest_exp_u32 is not None:
                        live_exp_gained = ar.latest_exp_u32 - ar.start_exp_u32

                    lvl_map = dict(ar.level_combat_sec)
                    nm_map = dict(ar.area_name_combat_sec)
                    if not in_town_now and pending_dt > 0.0:
                        if ar.current_level_id > 0 and not is_town_level_id(ar.current_level_id):
                            lvl_map[ar.current_level_id] = lvl_map.get(ar.current_level_id, 0.0) + pending_dt
                        elif ar.current_area_name and not is_town_location(area_name=ar.current_area_name):
                            nm_map[ar.current_area_name] = nm_map.get(ar.current_area_name, 0.0) + pending_dt

                    for lid, csec in sorted(lvl_map.items()):
                        if lid > 0 and csec > 0.0 and not is_town_level_id(lid):
                            live_area_entries.append((lid, get_level_name_i18n(lid, "zh-CN"), csec))
                    for anm, csec in sorted(nm_map.items()):
                        if anm and csec > 0.0 and not is_town_location(area_name=anm):
                            live_area_entries.append((0, anm, csec))
                    if not live_area_entries and live_combat_sec > 0.0:
                        if ar.primary_combat_level_id > 0:
                            live_area_entries.append(
                                (
                                    ar.primary_combat_level_id,
                                    get_level_name_i18n(ar.primary_combat_level_id, "zh-CN"),
                                    live_combat_sec,
                                )
                            )
                        elif ar.area_name:
                            live_area_entries.append((0, ar.area_name, live_combat_sec))

        # --- Aggregate outside lock over immutable snapshot tuples ---
        active_sessions: set[str] = set()
        if has_live_run or skipped_now > 0:
            active_sessions.add(cur_suid)

        run_areas_by_run: dict[int, list[tuple[int, str, float]]] = {}
        for ra_row in run_areas_rows:
            r_id = int(ra_row[0])  # type: ignore[arg-type]
            r_lid = int(ra_row[1] or 0)  # type: ignore[arg-type]
            r_anm = str(ra_row[2] or "")
            r_csec = float(ra_row[3] or 0.0)  # type: ignore[arg-type]
            if r_csec > 0.0:
                run_areas_by_run.setdefault(r_id, []).append((r_lid, r_anm, r_csec))

        total_runs = 0
        combat_runs = 0
        in_game_total_sec = 0.0
        combat_total_sec = 0.0
        town_total_sec = 0.0
        total_kills = 0
        elite_kills = 0
        boss_kills = 0
        merc_deaths = 0
        total_exp_gained = 0

        # hero_name -> mutable dict
        hero_acc: dict[str, dict[str, float | int]] = {}
        # (canonical_level_id, fallback_area_name) -> mutable dict
        area_acc: dict[tuple[int, str], dict[str, float | int]] = {}

        def _ensure_hero(cname: str) -> dict[str, float | int]:
            rec = hero_acc.get(cname)
            if rec is None:
                rec = {
                    "runs": 0,
                    "combat_runs": 0,
                    "combat_sec": 0.0,
                    "town_sec": 0.0,
                    "kills": 0,
                    "elites": 0,
                    "bosses": 0,
                    "exp": 0,
                    "merc_rips": 0,
                    "uniq": 0,
                    "UPGRADE": 0,
                    "KEEP": 0,
                    "STASH": 0,
                    "CLOWN": 0,
                }
                hero_acc[cname] = rec
            return rec

        def _ensure_area(akey: tuple[int, str]) -> dict[str, float | int]:
            rec = area_acc.get(akey)
            if rec is None:
                rec = {
                    "visits": 0,
                    "combat_sec": 0.0,
                    "uniq": 0,
                    "UPGRADE": 0,
                    "KEEP": 0,
                    "STASH": 0,
                    "CLOWN": 0,
                }
                area_acc[akey] = rec
            return rec

        def _ingest_run_area_entries(entries: list[tuple[int, str, float]]) -> None:
            per_run_canonical: dict[tuple[int, str], float] = {}
            for lid, anm, csec in entries:
                if csec <= 0.0:
                    continue
                c_lid, c_nm, is_combat = resolve_canonical_combat_area(lid, anm)
                if not is_combat:
                    continue
                akey = (c_lid, c_nm)
                per_run_canonical[akey] = per_run_canonical.get(akey, 0.0) + csec
            for akey, tot_csec in per_run_canonical.items():
                arec = _ensure_area(akey)
                arec["combat_sec"] = float(arec["combat_sec"]) + tot_csec
                if tot_csec >= MIN_VALID_RUN_SECONDS:
                    arec["visits"] = int(arec["visits"]) + 1

        for r_row in runs_rows:
            r_id = int(r_row[0])  # type: ignore[arg-type]
            r_suid = str(r_row[1] or "")
            cname = str(r_row[3] or "").strip()
            anm = str(r_row[4] or "").strip()
            p_lid = int(r_row[5] or 0)  # type: ignore[arg-type]
            dur = max(0.0, float(r_row[6] or 0.0))  # type: ignore[arg-type]
            c_sec = max(0.0, float(r_row[7] or 0.0))  # type: ignore[arg-type]
            t_sec = max(0.0, float(r_row[8] or 0.0))  # type: ignore[arg-type]
            kt = max(0, int(r_row[9] or 0))  # type: ignore[arg-type]
            ke = max(0, int(r_row[10] or 0))  # type: ignore[arg-type]
            kb = max(0, int(r_row[11] or 0))  # type: ignore[arg-type]
            xg = int(r_row[12] or 0)  # type: ignore[arg-type]
            mr = max(0, int(r_row[13] or 0))  # type: ignore[arg-type]

            if dur < MIN_VALID_RUN_SECONDS:
                continue
            if r_suid:
                active_sessions.add(r_suid)

            # Backward-compatible fallback for pre-Phase-2A `v1.5.0` runs (`combat_sec == 0` AND `town_sec == 0`)
            if c_sec <= 0.0 and t_sec <= 0.0 and dur > 0.0:
                eff_c_sec = dur
            else:
                eff_c_sec = c_sec

            total_runs += 1
            if eff_c_sec >= MIN_VALID_RUN_SECONDS:
                combat_runs += 1
            in_game_total_sec += dur
            combat_total_sec += eff_c_sec
            town_total_sec += t_sec
            total_kills += kt
            elite_kills += ke
            boss_kills += kb
            merc_deaths += mr
            total_exp_gained += xg

            if cname:
                hrec = _ensure_hero(cname)
                hrec["runs"] = int(hrec["runs"]) + 1
                if eff_c_sec >= MIN_VALID_RUN_SECONDS:
                    hrec["combat_runs"] = int(hrec["combat_runs"]) + 1
                hrec["combat_sec"] = float(hrec["combat_sec"]) + eff_c_sec
                hrec["town_sec"] = float(hrec["town_sec"]) + t_sec
                hrec["kills"] = int(hrec["kills"]) + kt
                hrec["elites"] = int(hrec["elites"]) + ke
                hrec["bosses"] = int(hrec["bosses"]) + kb
                hrec["exp"] = int(hrec["exp"]) + xg
                hrec["merc_rips"] = int(hrec["merc_rips"]) + mr

            sub_areas = run_areas_by_run.get(r_id)
            if sub_areas:
                _ingest_run_area_entries(sub_areas)
            elif eff_c_sec > 0.0:
                _ingest_run_area_entries([(p_lid, anm, eff_c_sec)])

        if has_live_run:
            total_runs += 1
            if live_combat_sec >= MIN_VALID_RUN_SECONDS:
                combat_runs += 1
            in_game_total_sec += live_dur
            combat_total_sec += live_combat_sec
            town_total_sec += live_town_sec
            total_kills += live_kills
            elite_kills += live_elites
            boss_kills += live_bosses
            merc_deaths += live_merc_rips
            total_exp_gained += live_exp_gained

            if live_char:
                hrec = _ensure_hero(live_char)
                hrec["runs"] = int(hrec["runs"]) + 1
                if live_combat_sec >= MIN_VALID_RUN_SECONDS:
                    hrec["combat_runs"] = int(hrec["combat_runs"]) + 1
                hrec["combat_sec"] = float(hrec["combat_sec"]) + live_combat_sec
                hrec["town_sec"] = float(hrec["town_sec"]) + live_town_sec
                hrec["kills"] = int(hrec["kills"]) + live_kills
                hrec["elites"] = int(hrec["elites"]) + live_elites
                hrec["bosses"] = int(hrec["bosses"]) + live_bosses
                hrec["exp"] = int(hrec["exp"]) + live_exp_gained
                hrec["merc_rips"] = int(hrec["merc_rips"]) + live_merc_rips

            if live_area_entries:
                _ingest_run_area_entries(live_area_entries)

        unique_items = 0
        duplicate_calls = 0
        verdict_totals = {"UPGRADE": 0, "KEEP": 0, "STASH": 0, "CLOWN": 0}
        hof_candidates: list[tuple[tuple[int, int, int], str, CareerHallOfFameItem]] = []

        for a_row in appraisals_rows:
            a_id = int(a_row[0])  # type: ignore[arg-type]
            a_suid = str(a_row[1] or "")
            a_created = float(a_row[3] or 0.0)  # type: ignore[arg-type]
            a_char = str(a_row[4] or "").strip()
            a_area = str(a_row[5] or "").strip()
            a_lid = int(a_row[6] or 0)  # type: ignore[arg-type]
            a_item = str(a_row[7] or "").strip()
            a_fp = str(a_row[8] or "").strip()
            a_dup = int(a_row[9] or 0) != 0  # type: ignore[arg-type]
            a_verd = str(a_row[10] or "CLOWN").strip().upper()
            if a_verd not in VERDICT_TIER_RANK:
                a_verd = "CLOWN"
            a_score = clamp_loot_score(a_row[11], a_verd)
            a_one = str(a_row[12] or "").strip()

            if a_suid:
                active_sessions.add(a_suid)

            if a_dup:
                duplicate_calls += 1
                continue

            unique_items += 1
            verdict_totals[a_verd] += 1

            if a_char:
                hrec = _ensure_hero(a_char)
                hrec["uniq"] = int(hrec["uniq"]) + 1
                hrec[a_verd] = int(hrec[a_verd]) + 1

            c_lid, c_nm, is_combat = resolve_canonical_combat_area(a_lid, a_area)
            if is_combat:
                arec = _ensure_area((c_lid, c_nm))
                arec["uniq"] = int(arec["uniq"]) + 1
                arec[a_verd] = int(arec[a_verd]) + 1

            t_rank = VERDICT_TIER_RANK[a_verd]
            if t_rank > 0:
                hof_item = CareerHallOfFameItem(
                    verdict=a_verd,
                    item_name=a_item,
                    one_liner=a_one,
                    loot_score=a_score,
                    character_name=a_char,
                    area_name=get_level_name_i18n(c_lid, "zh-CN") if c_lid > 0 else a_area,
                    level_id=c_lid if c_lid > 0 else a_lid,
                    created_at=a_created,
                )
                hof_candidates.append(((t_rank, a_score, a_id), canonicalize_fingerprint(a_fp), hof_item))

        hof_candidates.sort(key=lambda x: x[0], reverse=True)
        hall_of_fame: list[CareerHallOfFameItem] = []
        seen_hof_multi_fps: set[str] = set()
        for _rk, cfp, h_item in hof_candidates:
            if cfp and "|" in cfp:
                if cfp in seen_hof_multi_fps:
                    continue
                seen_hof_multi_fps.add(cfp)
            hall_of_fame.append(h_item)
            if len(hall_of_fame) >= 5:
                break

        hero_rows_list: list[CareerHeroRow] = []
        for cname, hr in hero_acc.items():
            h_csec = float(hr["combat_sec"])
            h_uniq = int(hr["uniq"])
            h_kills = int(hr["kills"])
            # Exclude pure-town 0-combat, 0-appraisal mule / character-switch pass-throughs (e.g. 11s town login)
            if h_csec <= 0.0 and h_uniq == 0 and h_kills == 0:
                continue
            h_up = int(hr["UPGRADE"])
            h_kp = int(hr["KEEP"])
            h_st = int(hr["STASH"])
            h_cl = int(hr["CLOWN"])
            h_core = h_up + h_kp
            h_keepable = h_core + h_st
            hero_rows_list.append(
                CareerHeroRow(
                    character_name=cname,
                    runs_count=int(hr["runs"]),
                    combat_runs_count=int(hr["combat_runs"]),
                    combat_sec=h_csec,
                    town_sec=float(hr["town_sec"]),
                    kills_total=h_kills,
                    kills_elite=int(hr["elites"]),
                    kills_boss=int(hr["bosses"]),
                    exp_gained=int(hr["exp"]),
                    merc_deaths=int(hr["merc_rips"]),
                    unique_items=h_uniq,
                    upgrade_count=h_up,
                    keep_count=h_kp,
                    stash_count=h_st,
                    clown_count=h_cl,
                    kills_per_min=(h_kills * 60.0 / h_csec) if (h_kills > 0 and h_csec >= 5.0) else 0.0,
                    core_rate_pct=(h_core * 100.0 / h_uniq) if h_uniq > 0 else 0.0,
                    keepable_rate_pct=(h_keepable * 100.0 / h_uniq) if h_uniq > 0 else 0.0,
                    core_per_hour=(h_core * 3600.0 / h_csec) if h_csec >= MIN_HOURLY_RATE_SAMPLE_SECONDS else None,
                    keepable_per_hour=(
                        (h_keepable * 3600.0 / h_csec) if h_csec >= MIN_HOURLY_RATE_SAMPLE_SECONDS else None
                    ),
                )
            )
        hero_rows_list.sort(
            key=lambda h: (
                round(h.combat_sec, 1),
                h.upgrade_count + h.keep_count + h.stash_count,
                h.unique_items,
                h.runs_count,
            ),
            reverse=True,
        )

        area_rows_list: list[CareerAreaRow] = []
        for (a_lid, a_nm), ar_d in area_acc.items():
            a_csec = float(ar_d["combat_sec"])
            a_uniq = int(ar_d["uniq"])
            a_up = int(ar_d["UPGRADE"])
            a_kp = int(ar_d["KEEP"])
            a_st = int(ar_d["STASH"])
            a_cl = int(ar_d["CLOWN"])
            a_core = a_up + a_kp
            a_keepable = a_core + a_st
            disp_nm = get_level_name_i18n(a_lid, "zh-CN") if a_lid > 0 else a_nm
            area_rows_list.append(
                CareerAreaRow(
                    level_id=a_lid,
                    area_name=disp_nm,
                    visits_count=max(int(ar_d["visits"]), 1 if a_uniq > 0 else 0),
                    combat_sec=a_csec,
                    unique_items=a_uniq,
                    upgrade_count=a_up,
                    keep_count=a_kp,
                    stash_count=a_st,
                    clown_count=a_cl,
                    core_rate_pct=(a_core * 100.0 / a_uniq) if a_uniq > 0 else 0.0,
                    keepable_rate_pct=(a_keepable * 100.0 / a_uniq) if a_uniq > 0 else 0.0,
                    keepable_per_hour=(
                        (a_keepable * 3600.0 / a_csec) if a_csec >= MIN_HOURLY_RATE_SAMPLE_SECONDS else None
                    ),
                )
            )
        def _area_rank_key(a: CareerAreaRow) -> tuple[int, float, int, int]:
            keepable = a.upgrade_count + a.keep_count + a.stash_count
            if keepable > 0 or a.combat_sec >= 1800.0:
                tier = 2
            elif a.unique_items > 0 or a.combat_sec >= 600.0:
                tier = 1
            else:
                tier = 0
            return (tier, round(a.combat_sec, 1), keepable, a.unique_items)

        area_rows_list.sort(key=_area_rank_key, reverse=True)

        up_tot = verdict_totals["UPGRADE"]
        kp_tot = verdict_totals["KEEP"]
        st_tot = verdict_totals["STASH"]
        cl_tot = verdict_totals["CLOWN"]
        core_tot = up_tot + kp_tot
        keepable_tot = core_tot + st_tot
        total_calls = unique_items + duplicate_calls + skipped_now

        avg_combat_run = (
            (combat_total_sec / combat_runs)
            if combat_runs > 0
            else ((in_game_total_sec / total_runs) if total_runs > 0 else 0.0)
        )
        kills_pm = (
            (total_kills * 60.0 / combat_total_sec)
            if (total_kills > 0 and combat_total_sec >= 5.0)
            else 0.0
        )
        core_ph = (
            (core_tot * 3600.0 / combat_total_sec)
            if combat_total_sec >= MIN_HOURLY_RATE_SAMPLE_SECONDS
            else None
        )
        keep_ph = (
            (keepable_tot * 3600.0 / combat_total_sec)
            if combat_total_sec >= MIN_HOURLY_RATE_SAMPLE_SECONDS
            else None
        )
        has_mem = bool(total_runs > 0 or combat_total_sec > 0.0 or total_kills > 0)

        return CareerStatsSnapshot(
            sessions_count=len(active_sessions),
            total_runs=total_runs,
            combat_runs=combat_runs,
            has_live_run=has_live_run,
            has_memory_telemetry=has_mem,
            in_game_total_sec=in_game_total_sec,
            combat_field_total_sec=combat_total_sec,
            town_total_sec=town_total_sec,
            avg_combat_run_sec=avg_combat_run,
            total_kills=total_kills,
            elite_kills=elite_kills,
            boss_kills=boss_kills,
            kills_per_min=kills_pm,
            merc_deaths=merc_deaths,
            total_exp_gained=total_exp_gained,
            total_calls=total_calls,
            unique_items=unique_items,
            duplicate_calls=duplicate_calls,
            skipped_or_errors=skipped_now,
            upgrade_count=up_tot,
            keep_count=kp_tot,
            stash_count=st_tot,
            clown_count=cl_tot,
            core_hit_rate_pct=(core_tot * 100.0 / unique_items) if unique_items > 0 else 0.0,
            keepable_rate_pct=(keepable_tot * 100.0 / unique_items) if unique_items > 0 else 0.0,
            items_per_keepable=(unique_items / keepable_tot) if keepable_tot > 0 else 0.0,
            core_per_hour=core_ph,
            keepable_per_hour=keep_ph,
            hero_rows=tuple(hero_rows_list),
            area_rows=tuple(area_rows_list),
            hall_of_fame=tuple(hall_of_fame),
        )

    def close(
        self,
        *,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> None:
        mono = time.monotonic() if now_mono is None else now_mono
        epoch = time.time() if now_epoch is None else now_epoch
        with self._lock:
            self._finalize_active_run_locked(mono, epoch)
            if self._store is not None:
                self._store.record_session_progress(self._session_uuid, epoch, self._completed_runs)
                self._store.close()
                self._store = None


def _lang_idx(lang: str) -> int:
    if lang == "zh-TW":
        return 1
    if lang == "en":
        return 2
    return 0


def format_duration_hms(seconds: float) -> str:
    """Format seconds into `HH:MM:SS`."""
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


def format_duration_hms_compact(seconds: float) -> str:
    """Format seconds into `H:MM:SS` (drops leading zero on single-digit hours to keep 4-column rows compact)."""
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs}:{mins:02d}:{secs:02d}"


def format_duration_ms_short(seconds: float) -> str:
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    if hrs > 0:
        return f"{hrs}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def format_exp_compact(exp_val: int, lang: str = "zh-CN") -> str:
    """Format experience counts cleanly (`万`/`亿` for CJK, `K`/`M` for English)."""
    li = _lang_idx(lang)
    sign = "-" if exp_val < 0 else ""
    a_val = abs(int(exp_val))
    if li == 2:
        if a_val >= 1_000_000_000:
            return f"{sign}{a_val / 1_000_000_000:.2f}B"
        if a_val >= 1_000_000:
            return f"{sign}{a_val / 1_000_000:.2f}M"
        if a_val >= 1_000:
            return f"{sign}{a_val / 1_000:.1f}K"
        return f"{sign}{a_val:,}"

    unit_yi = "亿" if li == 0 else "億"
    unit_wan = "万" if li == 0 else "萬"
    if a_val >= 100_000_000:
        return f"{sign}{a_val / 100_000_000:.2f}{unit_yi}"
    if a_val >= 10_000:
        return f"{sign}{a_val / 10_000:,.1f}{unit_wan}"
    return f"{sign}{a_val:,}"


def format_eta_compact(seconds: float, lang: str = "zh-CN") -> str:
    """Format estimated seconds to next level (`<1分`, `24m`, `11h 24m`, `145h`)."""
    li = _lang_idx(lang)
    if seconds < 60.0:
        return ("<1分", "<1分", "<1m")[li]
    if seconds < 3600.0:
        mins = max(1, int(round(seconds / 60.0)))
        return (f"{mins}分", f"{mins}分", f"{mins}m")[li]
    if seconds < 360_000.0:
        hrs, rem = divmod(int(seconds), 3600)
        mins = rem // 60
        return f"{hrs}h {mins:02d}m"
    return f"{seconds / 3600.0:.0f}h"


def format_session_report_card(
    snap: SessionStatsSnapshot,
    lang: str = "zh-CN",
) -> SessionReportView:
    """Render `SessionStatsSnapshot` into a tri-language Diablo II dark-gold HTML card."""
    li = _lang_idx(lang)

    base_title = (
        "庇护之地 · 本次开荒战报",
        "聖休亞瑞 · 本次拓荒戰報",
        "Sanctuary · Session Loot Report",
    )[li]
    lvl_tag = (
        f" Lv.{snap.character_level}"
        if (snap.combat_telemetry_active and snap.character_level > 0)
        else ""
    )
    if snap.character_name:
        if len(snap.characters_seen) >= 2:
            multi_note = (
                f" (本晚{len(snap.characters_seen)}角色)",
                f" (本晚{len(snap.characters_seen)}角色)",
                f" ({len(snap.characters_seen)} chars)",
            )[li]
            title = f"{base_title}  ·  {snap.character_name}{lvl_tag}{multi_note}"
        else:
            title = f"{base_title}  ·  {snap.character_name}{lvl_tag}"
    else:
        title = base_title

    has_jackpot = (snap.upgrade_count + snap.keep_count) > 0

    if snap.upgrade_count > 0:
        one_liner = (
            f"🔥 今晚已爆出 {snap.upgrade_count} 件【直接换上】神装！红光护体，乘胜追击！",
            f"🔥 今晚已爆出 {snap.upgrade_count} 件【直接換上】神裝！紅光護體，乘勝追擊！",
            f"🔥 {snap.upgrade_count} direct UPGRADE(s) landed tonight! RNGesus smiles upon you!",
        )[li]
    elif snap.keep_count > 0:
        one_liner = (
            f"👑 今晚已入账 {snap.keep_count} 件核心好货，手感正热继续刷！",
            f"👑 今晚已入帳 {snap.keep_count} 件核心好貨，手感正熱繼續刷！",
            f"👑 {snap.keep_count} GG KEEP drop(s) secured tonight—keep the streak rolling!",
        )[li]
    elif snap.unique_items == 0:
        one_liner = (
            "⏳ 战报后台静默统计中——对准装备鉴宝即可自动去重记账！",
            "⏳ 戰報背景靜默統計中——對準裝備鑑寶即可自動去重記帳！",
            "⏳ Silent tracker standing by—appraise loot anytime to log deduplicated drops!",
        )[li]
    elif snap.stash_count > 0:
        one_liner = (
            f"💎 已存下 {snap.stash_count} 件潜力备胎，离真正的大奖只差下一把！",
            f"💎 已存下 {snap.stash_count} 件潛力備胎，離真正的大獎只差下一把！",
            f"💎 {snap.stash_count} solid STASH piece(s) banked—the mega jackpot is one run away!",
        )[li]
    else:
        one_liner = (
            f"🤡 恰西已连收 {snap.clown_count} 件废铁收到手软，攒够人品下一把必出大货！",
            f"🤡 恰西已連收 {snap.clown_count} 件廢鐵收到手軟，攢夠人品下一把必出大貨！",
            f"🤡 Charsi has melted {snap.clown_count} straight pieces of junk—pity timer imminent!",
        )[li]

    # --- Section 1: Session Timers & Quick-Run Progress ---
    lbl_total_time = ("本次时长", "本次時長", "Session Time")[li]
    total_time_str = format_duration_hms(snap.session_elapsed_sec)

    run_sub_html = ""
    has_runs = snap.memory_tracking_active and (snap.run_number > 0 or snap.in_game_total_sec > 0)
    if has_runs:
        mf_inline_html = ""
        if snap.combat_telemetry_active and snap.character_level > 0:
            if snap.area_tracking_active:
                mf_inline_html = (
                    f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
                    f'<span style="color:#A89B87; font-weight:600;">🍀&nbsp;MF</span>&nbsp;'
                    f'<span style="color:#FFE066; font-weight:700;">{snap.magic_find_pct}%</span>'
                )
            else:
                mf_inline_html = (
                    f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
                    f'<span style="color:#A89B87; font-weight:600;">🍀 MF:</span>&nbsp;'
                    f'<span style="color:#FFE066; font-weight:700;">{snap.magic_find_pct}%</span>'
                )

        if snap.area_tracking_active:
            lbl_tot_short = ("总计", "總計", "Total")[li]
            lbl_field = ("野外", "野外", "Field")[li]
            lbl_town = ("城镇", "城鎮", "Town")[li]
            tot_compact_str = format_duration_hms_compact(snap.session_elapsed_sec)
            field_str = format_duration_hms_compact(snap.combat_field_total_sec)
            town_str = format_duration_ms_short(snap.town_total_sec)
            time_line = (
                f'<span style="color:#A89B87; font-weight:600;">⏱️ {lbl_tot_short}:</span> '
                f'<span style="color:#F5EBD6; font-weight:700;">{tot_compact_str}</span>'
                f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
                f'<span style="color:#A89B87; font-weight:600;">⚔️ {lbl_field}:</span> '
                f'<span style="color:#72F29C; font-weight:700;">{field_str}</span>'
                f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
                f'<span style="color:#A89B87; font-weight:600;">🏠 {lbl_town}:</span> '
                f'<span style="color:#CFC6B8; font-weight:600;">{town_str}</span>'
                f"{mf_inline_html}"
            )
            cur_field_s = format_duration_ms_short(snap.current_run_combat_sec)
            avg_field_s = format_duration_ms_short(snap.avg_combat_run_sec)
            cur_area_disp = (
                get_level_name_i18n(snap.current_level_id, lang)
                if snap.current_level_id > 0
                else snap.current_area_name
            )
            if snap.in_current_run:
                if snap.currently_in_town:
                    area_badge = (
                        (
                            f"🏠{cur_area_disp}·停表 {cur_field_s}",
                            f"🏠{cur_area_disp}·停錶 {cur_field_s}",
                            f"🏠{cur_area_disp}·Paused {cur_field_s}",
                        )[li]
                        if cur_area_disp
                        else (
                            f"🏠城镇停表 {cur_field_s}",
                            f"🏠城鎮停錶 {cur_field_s}",
                            f"🏠Town Paused {cur_field_s}",
                        )[li]
                    )
                else:
                    area_badge = f"{cur_area_disp} {cur_field_s}".strip() if cur_area_disp else cur_field_s
                run_txt = (
                    f"第 {snap.run_number} 把进行中 ({area_badge}) · 已完{snap.completed_runs}把 (均\u00a0{avg_field_s})",
                    f"第 {snap.run_number} 把進行中 ({area_badge}) · 已完{snap.completed_runs}把 (均\u00a0{avg_field_s})",
                    f"Run #{snap.run_number} live ({area_badge}) · {snap.completed_runs}\u00a0done (avg\u00a0{avg_field_s})",
                )[li]
            else:
                run_txt = (
                    f"已完成\u00a0{snap.completed_runs}\u00a0把 (均净刷\u00a0{avg_field_s} · 当前在大厅休整)",
                    f"已完成\u00a0{snap.completed_runs}\u00a0把 (均淨刷\u00a0{avg_field_s} · 目前在大廳休整)",
                    f"{snap.completed_runs}\u00a0run(s) completed (avg field\u00a0{avg_field_s} · in lobby)",
                )[li]
        else:
            lbl_ingame = ("局内刷图", "局內刷圖", "In-Map Time")[li]
            ingame_str = format_duration_hms(snap.in_game_total_sec)
            time_line = (
                f'<span style="color:#A89B87; font-weight:600;">⏱️ {lbl_total_time}:</span> '
                f'<span style="color:#F5EBD6; font-weight:700;">{total_time_str}</span>'
                f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
                f'<span style="color:#A89B87; font-weight:600;">⚔️ {lbl_ingame}:</span> '
                f'<span style="color:#72F29C; font-weight:700;">{ingame_str}</span>'
                f"{mf_inline_html}"
            )
            cur_s = format_duration_ms_short(snap.current_run_sec)
            avg_s = format_duration_ms_short(snap.avg_run_sec)
            if snap.in_current_run:
                run_txt = (
                    f"第 {snap.run_number} 把进行中 ({cur_s})  ·  已完成 {snap.completed_runs} 把 (均把 {avg_s})",
                    f"第 {snap.run_number} 把進行中 ({cur_s})  ·  已完成 {snap.completed_runs} 把 (均把 {avg_s})",
                    f"Run #{snap.run_number} live ({cur_s})  ·  {snap.completed_runs} done (avg {avg_s})",
                )[li]
            else:
                run_txt = (
                    f"已完成 {snap.completed_runs} 把 (均把 {avg_s} · 当前在大厅休整)",
                    f"已完成 {snap.completed_runs} 把 (均把 {avg_s} · 目前在大廳休整)",
                    f"{snap.completed_runs} run(s) completed (avg {avg_s} · currently in lobby)",
                )[li]

        lbl_runs = (
            ("速刷", "速刷", "Runs")[li]
            if snap.area_tracking_active
            else ("速刷把数", "速刷把數", "Runs")[li]
        )
        run_sub_html = (
            f'<br/><span style="color:#A89B87; font-weight:600;">🔄 {lbl_runs}:</span> '
            f'<span style="color:#E5C278; font-weight:600;">{html.escape(run_txt)}</span>'
        )
    else:
        time_line = (
            f'<span style="color:#A89B87; font-weight:600;">⏱️ {lbl_total_time}:</span> '
            f'<span style="color:#F5EBD6; font-weight:700;">{total_time_str}</span>'
        )

    sec1_html = f'<div style="margin-bottom:6px; line-height:1.45;">{time_line}{run_sub_html}</div>'

    # --- Section 1.5: Live Combat Efficiency (Offline Single-Player Memory Mode ONLY) ---
    combat_html = ""
    if snap.combat_telemetry_active:
        lbl_kills = ("击杀效率", "擊殺效率", "Kills")[li]
        unit_mobs = (" 怪", " 怪", "")[li]
        rate_unit = ("/分", "/分", "/min")[li]
        lbl_elite = ("👑精英", "👑精英", "👑Elite")[li]
        lbl_boss = ("💀首领", "💀首領", "💀Boss")[li]

        cur_run_kill_note = ""
        if snap.in_current_run and snap.completed_runs >= 1 and snap.current_run_kills > 0:
            cur_run_kill_note = (
                f" (本把 {snap.current_run_kills:,})",
                f" (本把 {snap.current_run_kills:,})",
                f" (run {snap.current_run_kills:,})",
            )[li]

        kill_row = (
            f'<span style="color:#A89B87; font-weight:600;">⚔️ {lbl_kills}:</span> '
            f'<span style="color:#F5EBD6; font-weight:800;">{snap.total_kills:,}{unit_mobs}</span> '
            f'<span style="color:#9FD8E5; font-size:11.5px;">({snap.kills_per_min:.1f}{rate_unit}{html.escape(cur_run_kill_note)})</span>'
            f'&nbsp;&nbsp;<span style="color:#6E6559;">·</span>&nbsp;&nbsp;'
            f'<span style="color:#F5CA6E; font-weight:700;">{lbl_elite} {snap.elite_kills:,}</span>'
            f'&nbsp;&nbsp;<span style="color:#6E6559;">·</span>&nbsp;&nbsp;'
            f'<span style="color:#FF8B7B; font-weight:700;">{lbl_boss} {snap.boss_kills:,}</span>'
        )

        clvl = snap.character_level
        pct = snap.level_progress_pct
        is_multi_char = len(snap.characters_seen) >= 2
        if clvl >= 99:
            lbl_xp = (
                ("本角经验", "本角經驗", "Hero XP")[li]
                if is_multi_char
                else ("经验进度", "經驗進度", "Experience")[li]
            )
            xp_desc = (
                "Lv.99 (100.0% · 满级封顶)",
                "Lv.99 (100.0% · 滿級封頂)",
                "Lv.99 (100.0% · Max Level)",
            )[li]
            xp_row = (
                f'<span style="color:#A89B87; font-weight:600;">✨ {lbl_xp}:</span> '
                f'<span style="color:#FFE066; font-weight:700;">{html.escape(xp_desc)}</span>'
            )
        elif snap.char_net_exp > 0 and snap.exp_per_hour > 0:
            lbl_xp = (
                ("本角经验", "本角經驗", "Hero XP")[li]
                if is_multi_char
                else ("经验效率", "經驗效率", "XP Pace")[li]
            )
            gain_s = f"+{format_exp_compact(snap.char_net_exp, lang)}"
            rate_s = f"{format_exp_compact(int(round(snap.exp_per_hour)), lang)}/h"
            lvl_prefix = f"Lv.{clvl} ({pct:.1f}%)" if not snap.character_name else f"{pct:.1f}%"
            if clvl >= 1 and snap.eta_next_level_sec > 0:
                eta_s = format_eta_compact(snap.eta_next_level_sec, lang)
                eta_tail_html = (
                    f"{html.escape(lvl_prefix)} · 约 {html.escape(eta_s)} 升&nbsp;Lv.{clvl + 1}",
                    f"{html.escape(lvl_prefix)} · 約 {html.escape(eta_s)} 升&nbsp;Lv.{clvl + 1}",
                    f"{html.escape(lvl_prefix)} · ETA {html.escape(eta_s)} -&gt;&nbsp;Lv.{clvl + 1}",
                )[li]
            else:
                eta_tail_html = html.escape(lvl_prefix) if clvl >= 1 else ""
            tail_html = (
                f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
                f'<span style="color:#E5C278; font-weight:600;">{eta_tail_html}</span>'
                if eta_tail_html
                else ""
            )
            xp_row = (
                f'<span style="color:#A89B87; font-weight:600;">✨ {lbl_xp}:</span> '
                f'<span style="color:#72F29C; font-weight:800;">{html.escape(gain_s)}</span> '
                f'<span style="color:#CFC6B8; font-size:11.5px;">({html.escape(rate_s)})</span>'
                f"{tail_html}"
            )
        elif snap.char_net_exp < 0:
            lbl_xp = (
                ("本角经验", "本角經驗", "Hero XP")[li]
                if is_multi_char
                else ("经验效率", "經驗效率", "XP Pace")[li]
            )
            loss_s = format_exp_compact(snap.char_net_exp, lang)
            rec_note = (
                f"{loss_s} (跑尸追回中)",
                f"{loss_s} (撿屍追回中)",
                f"{loss_s} (corpse recovery)",
            )[li]
            lvl_note = f" · {pct:.1f}%" if (clvl >= 1 and snap.character_name) else (f" · Lv.{clvl} ({pct:.1f}%)" if clvl >= 1 else "")
            xp_row = (
                f'<span style="color:#A89B87; font-weight:600;">✨ {lbl_xp}:</span> '
                f'<span style="color:#FF7B73; font-weight:700;">{html.escape(rec_note)}</span>'
                f'<span style="color:#CFC6B8;">{html.escape(lvl_note)}</span>'
            )
        else:
            lbl_xp = (
                ("本角经验", "本角經驗", "Hero XP")[li]
                if is_multi_char
                else ("经验进度", "經驗進度", "XP Progress")[li]
            )
            idle_xp = (
                f"+0 · {pct:.1f}% -> Lv.{clvl + 1}"
                if (clvl >= 1 and snap.character_name)
                else (
                    f"+0 · Lv.{clvl} ({pct:.1f}% -> Lv.{clvl + 1})"
                    if clvl >= 1
                    else ("+0 (等待开怪)", "+0 (等待開怪)", "+0 (awaiting kills)")[li]
                )
            )
            xp_row = (
                f'<span style="color:#A89B87; font-weight:600;">✨ {lbl_xp}:</span> '
                f'<span style="color:#CFC6B8; font-weight:600;">{html.escape(idle_xp)}</span>'
            )

        lbl_merc = ("佣兵状态", "傭兵狀態", "Mercenary")[li]
        if snap.merc_deaths == 0:
            merc_ok = ("零殉职 · 稳如泰山", "零殉職 · 穩如泰山", "0 RIPs · Rock Solid")[li]
            merc_row = (
                f'<span style="color:#A89B87; font-weight:600;">🛡️ {lbl_merc}:</span> '
                f'<span style="color:#72F29C; font-weight:700;">{html.escape(merc_ok)}</span>'
            )
        else:
            if snap.in_current_run and snap.completed_runs >= 1 and snap.current_run_merc_deaths > 0:
                merc_rip = (
                    f"因公殉职 {snap.merc_deaths} 次 (本把 {snap.current_run_merc_deaths} 次)",
                    f"因公殉職 {snap.merc_deaths} 次 (本把 {snap.current_run_merc_deaths} 次)",
                    f"{snap.merc_deaths} RIP(s) ({snap.current_run_merc_deaths} this run)",
                )[li]
            else:
                merc_rip = (
                    f"因公殉职 {snap.merc_deaths} 次",
                    f"因公殉職 {snap.merc_deaths} 次",
                    f"{snap.merc_deaths} RIP(s) tonight",
                )[li]
            merc_row = (
                f'<span style="color:#A89B87; font-weight:600;">⚰️ {lbl_merc}:</span> '
                f'<span style="color:#FF8B7B; font-weight:700;">{html.escape(merc_rip)}</span>'
            )

        combat_html = (
            f'<div style="margin-bottom:6px; padding:5px 8px; background-color:rgba(255,155,85,12); '
            f'border-radius:4px; line-height:1.46;">'
            f"{kill_row}<br/>{xp_row}<br/>{merc_row}"
            f"</div>"
        )

    # --- Section 2: Deduplicated Cyber Appraisal Breakdown ---
    lbl_calls = ("鉴宝调用", "鑑寶呼叫", "Triggers")[li]
    lbl_uniq = ("有效装备", "有效裝備", "Unique Loot")[li]
    unit_times = ("次", "次", "")[li]
    unit_items = ("件", "件", "")[li]

    calls_val = f"{snap.total_calls} {unit_times}".strip()
    uniq_val = f"{snap.unique_items} {unit_items}".strip()

    filter_notes: list[str] = []
    if snap.duplicate_calls > 0:
        filter_notes.append(
            (
                f"重复欣赏 {snap.duplicate_calls}",
                f"重複欣賞 {snap.duplicate_calls}",
                f"{snap.duplicate_calls} dup",
            )[li]
        )
    if snap.skipped_or_errors > 0:
        filter_notes.append(
            (
                f"跳过/异常 {snap.skipped_or_errors}",
                f"跳過/異常 {snap.skipped_or_errors}",
                f"{snap.skipped_or_errors} skipped",
            )[li]
        )
    filter_html = ""
    if filter_notes:
        joined_notes = " · ".join(filter_notes)
        filter_html = (
            f' <span style="color:#9A9082; font-size:11.5px;">({html.escape(joined_notes)})</span>'
        )

    t_up = ("🔥 直接换上", "🔥 直接換上", "🔥 Equip Now")[li]
    t_kp = ("👑 留！好货", "👑 留！好貨", "👑 GG Keep")[li]
    t_st = ("💎 备胎锁箱", "💎 備胎鎖箱", "💎 Stash It")[li]
    t_cl = ("🤡 小丑卖店", "🤡 小丑賣店", "🤡 Charsi")[li]

    sep = ' &nbsp;<span style="color:#5E564B;">|</span>&nbsp; '
    tier_row1 = (
        f'<span style="color:#46FF86; font-weight:700;">{t_up}:</span> '
        f'<span style="color:#EAE2D3; font-weight:700;">{snap.upgrade_count}</span> '
        f'<span style="color:#9E9587; font-size:11.5px;">({snap.upgrade_pct:.1f}%)</span>'
        f"{sep}"
        f'<span style="color:#F5CA6E; font-weight:700;">{t_kp}:</span> '
        f'<span style="color:#EAE2D3; font-weight:700;">{snap.keep_count}</span> '
        f'<span style="color:#9E9587; font-size:11.5px;">({snap.keep_pct:.1f}%)</span>'
    )
    tier_row2 = (
        f'<span style="color:#75BFFF; font-weight:700;">{t_st}:</span> '
        f'<span style="color:#EAE2D3; font-weight:700;">{snap.stash_count}</span> '
        f'<span style="color:#9E9587; font-size:11.5px;">({snap.stash_pct:.1f}%)</span>'
        f"{sep}"
        f'<span style="color:#FF7B73; font-weight:700;">{t_cl}:</span> '
        f'<span style="color:#EAE2D3; font-weight:700;">{snap.clown_count}</span> '
        f'<span style="color:#9E9587; font-size:11.5px;">({snap.clown_pct:.1f}%)</span>'
    )

    lbl_core_rate = ("核心出货率", "核心出貨率", "GG Hit Rate")[li]
    lbl_keep_rate = ("综合留存率", "綜合留存率", "Keepable Rate")[li]
    if snap.items_per_keepable > 0:
        avg_hit_note = (
            f" · 平均每 {snap.items_per_keepable:.1f} 件留 1 件",
            f" · 平均每 {snap.items_per_keepable:.1f} 件留 1 件",
            f" · 1 in {snap.items_per_keepable:.1f} items",
        )[li]
    else:
        avg_hit_note = ""

    rate_color = "#FFE066" if snap.core_hit_rate_pct > 0 else "#CFC6B8"
    sec2_html = (
        f'<div style="margin-bottom:6px; padding:6px 8px; background-color:rgba(255,255,255,10); '
        f'border-radius:4px; line-height:1.48;">'
        f'<span style="color:#A89B87; font-weight:600;">🔍 {lbl_calls}:</span> '
        f'<span style="color:#F5EBD6; font-weight:700;">{html.escape(calls_val)}</span>'
        f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
        f'<span style="color:#A89B87; font-weight:600;">📦 {lbl_uniq}:</span> '
        f'<span style="color:#FFE082; font-weight:700;">{html.escape(uniq_val)}</span>{filter_html}'
        f"<br/>{tier_row1}"
        f"<br/>{tier_row2}"
        f'<br/><span style="color:#A89B87; font-weight:600;">📈 {lbl_core_rate}:</span> '
        f'<span style="color:{rate_color}; font-weight:800;">{snap.core_hit_rate_pct:.2f}%</span>'
        f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
        f'<span style="color:#A89B87; font-weight:600;">{lbl_keep_rate}:</span> '
        f'<span style="color:#9FD8E5; font-weight:700;">{snap.keepable_rate_pct:.2f}%</span>'
        f'<span style="color:#ABA192; font-size:11.5px;">{html.escape(avg_hit_note)}</span>'
        f"</div>"
    )

    # --- Section 3: Best Drop of the Session ---
    lbl_best = ("本次最佳", "本次最佳", "Best Drop")[li]
    if snap.best_drop is not None:
        bd = snap.best_drop
        if bd.verdict == "UPGRADE":
            b_tag = ("直接换上", "直接換上", "EQUIP NOW")[li]
            b_col = "#46FF86"
        elif bd.verdict == "KEEP":
            b_tag = ("好货留用", "好貨留用", "GG KEEP")[li]
            b_col = "#FFE066"
        else:
            b_tag = ("备胎锁箱", "備胎鎖箱", "STASH")[li]
            b_col = "#75BFFF"

        score_word = (f"{bd.loot_score}分", f"{bd.loot_score}分", f"Score {bd.loot_score}")[li]
        run_note = ""
        if bd.run_number > 0:
            run_note = (
                f" · 第{bd.run_number}把",
                f" · 第{bd.run_number}把",
                f" · Run #{bd.run_number}",
            )[li]
        if bd.character_name and (len(snap.characters_seen) >= 2 or bd.character_name != snap.character_name):
            run_note += f" · {bd.character_name}"
        bd_area_disp = (
            get_level_name_i18n(bd.level_id, lang)
            if bd.level_id > 0
            else bd.area_name
        )
        if bd_area_disp:
            run_note += f" · {bd_area_disp}"

        sec3_html = (
            f'<div style="padding:5px 8px; background-color:rgba(214,170,76,20); '
            f'border-left:3px solid {b_col}; border-radius:3px; line-height:1.42;">'
            f'<span style="color:#A89B87; font-weight:600;">🏆 {lbl_best}:</span> '
            f'<span style="color:{b_col}; font-weight:800;">[{html.escape(b_tag)} · {html.escape(score_word)}{html.escape(run_note)}]</span> '
            f'<span style="color:#F7E5B7; font-weight:700;">{html.escape(bd.item_name)}</span>'
            f'<br/><span style="color:#D6CEC0; font-size:11.8px; padding-left:10px;">'
            f"└ {html.escape(bd.one_liner)}</span>"
            f"</div>"
        )
    else:
        empty_best = (
            "暂未开张入库好货，下一道暗金光柱已在路上！",
            "暫未開張入庫好貨，下一道暗金光柱已在路上！",
            "No keepable drops yet—your next golden beam is loading!",
        )[li]
        sec3_html = (
            f'<div style="line-height:1.42;">'
            f'<span style="color:#A89B87; font-weight:600;">🏆 {lbl_best}:</span> '
            f'<span style="color:#8E8578;">{html.escape(empty_best)}</span>'
            f"</div>"
        )

    return SessionReportView(
        title=title,
        one_liner=one_liner,
        html_body=sec1_html + combat_html + sec2_html + sec3_html,
        has_jackpot=has_jackpot,
    )


def format_duration_hm_compact(seconds: float) -> str:
    """Format multi-hour career durations compactly (`45s`, `8m 20s`, `47m`, `6h 47m`)."""
    total = max(0, int(round(seconds)))
    if total < 60:
        return f"{total}s"
    if total < 600:
        mins, secs = divmod(total, 60)
        return f"{mins}m {secs:02d}s" if secs > 0 else f"{mins}m"
    if total < 3600:
        return f"{total // 60}m"
    hrs, rem = divmod(total, 3600)
    return f"{hrs}h {rem // 60:02d}m"


def format_career_report_card(
    snap: CareerStatsSnapshot,
    lang: str = "zh-CN",
) -> SessionReportView:
    """Render cross-session `CareerStatsSnapshot` into a tri-language Sanctuary Due-Diligence HTML card."""
    li = _lang_idx(lang)

    base_title = (
        "庇护之地 · 生涯历史总账",
        "聖休亞瑞 · 生涯歷史總帳",
        "Sanctuary · Career Loot & ROI Ledger",
    )[li]
    if snap.has_memory_telemetry and snap.total_runs > 0:
        live_tag = (" · 含当前局", " · 含目前局", " · incl. live")[li] if snap.has_live_run else ""
        sub_meta = (
            f"累计 {max(1, snap.sessions_count)} 场 / {snap.total_runs} 把{live_tag}",
            f"累計 {max(1, snap.sessions_count)} 場 / {snap.total_runs} 把{live_tag}",
            f"{max(1, snap.sessions_count)} sess / {snap.total_runs} runs{live_tag}",
        )[li]
        title = f"{base_title}  ·  {sub_meta}"
    elif snap.sessions_count > 0:
        sub_meta = (
            f"累计 {snap.sessions_count} 场开荒",
            f"累計 {snap.sessions_count} 場拓荒",
            f"{snap.sessions_count} session(s)",
        )[li]
        title = f"{base_title}  ·  {sub_meta}"
    else:
        title = base_title

    core_tot = snap.upgrade_count + snap.keep_count
    keepable_tot = core_tot + snap.stash_count
    has_jackpot = core_tot > 0

    if snap.total_runs == 0 and snap.unique_items == 0:
        one_liner = (
            "📜 生涯账本已就绪——每次鉴宝与单机刷图均自动永久沉淀至 stats.db！",
            "📜 生涯帳本已就緒——每次鑑寶與單機刷圖均自動永久沉澱至 stats.db！",
            "📜 Career ledger ready—every appraisal and SSF run is permanently logged in stats.db!",
        )[li]
        empty_msg = (
            "尚无历史刷图或鉴宝数据。对准装备按 F9 鉴宝（或开启单机只读内存刷图）即可自动积累跨天角色产能与地图回报率榜！",
            "尚無歷史刷圖或鑑寶資料。對準裝備按 F9 鑑寶（或開啟單機唯讀記憶體刷圖）即可自動累積跨天角色產能與地圖回報率榜！",
            "No historical runs or appraisals yet. Appraise items with F9 (or farm in offline memory mode) to build your Hero & Map ROI rankings!",
        )[li]
        body = (
            f'<div style="padding:6px 8px; background-color:rgba(255,255,255,10); '
            f'border-radius:4px; line-height:1.48; color:#CFC6B8;">{html.escape(empty_msg)}</div>'
        )
        return SessionReportView(title=title, one_liner=one_liner, html_body=body, has_jackpot=False)

    if core_tot > 0:
        kp_w = "keep" if core_tot == 1 else "keeps"
        st_w = "piece" if snap.stash_count == 1 else "pieces"
        up_w = "upgrade" if snap.upgrade_count == 1 else "upgrades"
        if snap.upgrade_count > 0:
            one_liner = (
                f"🏛️ 生涯累计入库 {core_tot} 件核心好货（含 {snap.upgrade_count} 件直接换上），庇护之地尽调报告如下！",
                f"🏛️ 生涯累計入庫 {core_tot} 件核心好貨（含 {snap.upgrade_count} 件直接換上），聖休亞瑞盡調報告如下！",
                f"🏛️ {core_tot} career GG {kp_w} banked ({snap.upgrade_count} direct {up_w})—Sanctuary ROI audit ready!",
            )[li]
        else:
            one_liner = (
                f"👑 生涯累计斩获 {core_tot} 件核心好货、{snap.stash_count} 件备胎，各角色与刷图圣地回报率如下！",
                f"👑 生涯累計斬獲 {core_tot} 件核心好貨、{snap.stash_count} 件備胎，各角色與刷圖聖地回報率如下！",
                f"👑 {core_tot} career GG {kp_w} & {snap.stash_count} stash {st_w}—Hero & Zone ROI audit below!",
            )[li]
    elif snap.stash_count > 0:
        one_liner = (
            f"💎 生涯已储备 {snap.stash_count} 件潜力备胎（共鉴 {snap.unique_items} 件），传家宝大奖正在路上！",
            f"💎 生涯已儲備 {snap.stash_count} 件潛力備胎（共鑑 {snap.unique_items} 件），傳家寶大獎正在路上！",
            f"💎 {snap.stash_count} career stash pieces banked across {snap.unique_items} items—first trophy awaits!",
        )[li]
    else:
        one_liner = (
            f"⚔️ 生涯累计已刷 {snap.total_runs} 把、鉴宝 {snap.unique_items} 件——攒够人品静待第一道传家宝金光！",
            f"⚔️ 生涯累計已刷 {snap.total_runs} 把、鑑寶 {snap.unique_items} 件——攢夠人品靜待第一道傳家寶金光！",
            f"⚔️ {snap.total_runs} career runs & {snap.unique_items} items appraised—pity timer charging for your first trophy!",
        )[li]

    blocks: list[str] = []

    # --- Block 1: Global Career Totals (Combat + Appraisals) ---
    b1_lines: list[str] = []
    if snap.has_memory_telemetry:
        field_s = format_duration_hm_compact(snap.combat_field_total_sec)
        town_s = format_duration_hm_compact(snap.town_total_sec)
        avg_s = format_duration_ms_short(snap.avg_combat_run_sec)
        lbl_time = ("生涯刷图", "生涯刷圖", "Career Time")[li]
        lbl_field = ("野外", "野外", "Field")[li]
        lbl_town = ("城镇", "城鎮", "Town")[li]
        if 0 < snap.combat_runs < snap.total_runs:
            run_summary = (
                f"出城\u00a0{snap.combat_runs}把 (均\u00a0{avg_s})",
                f"出城\u00a0{snap.combat_runs}把 (均\u00a0{avg_s})",
                f"{snap.combat_runs}\u00a0field runs (avg\u00a0{avg_s})",
            )[li]
        else:
            run_summary = (
                f"速刷\u00a0{snap.total_runs}把 (均\u00a0{avg_s})",
                f"速刷\u00a0{snap.total_runs}把 (均\u00a0{avg_s})",
                f"{snap.total_runs}\u00a0runs (avg\u00a0{avg_s})",
            )[li]
        b1_lines.append(
            f'<span style="color:#A89B87; font-weight:600;">⏱️ {lbl_time}:</span> '
            f'<span style="color:#72F29C; font-weight:700;">{lbl_field}\u00a0{html.escape(field_s)}</span> '
            f'<span style="color:#9A9082; font-size:11.5px;">({lbl_town}\u00a0{html.escape(town_s)})</span>'
            f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
            f'<span style="color:#E5C278; font-weight:600;">🔄 {html.escape(run_summary)}</span>'
        )
        if snap.total_kills > 0 or snap.merc_deaths > 0:
            lbl_slay = ("生涯屠魔", "生涯屠魔", "Career Kills")[li]
            u_mob = (" 怪", " 怪", "")[li]
            r_u = ("/分", "/分", "/min")[li]
            l_el = ("👑精英", "👑精英", "👑Elite")[li]
            l_bs = ("💀首领", "💀首領", "💀Boss")[li]
            l_mc = (
                f"⚰️米山\u00a0{snap.merc_deaths}",
                f"⚰️米山\u00a0{snap.merc_deaths}",
                f"⚰️Merc\u00a0{snap.merc_deaths}",
            )[li]
            b1_lines.append(
                f'<span style="color:#A89B87; font-weight:600;">⚔️ {lbl_slay}:</span> '
                f'<span style="color:#F5EBD6; font-weight:800;">{snap.total_kills:,}{u_mob}</span> '
                f'<span style="color:#9FD8E5; font-size:11.5px;">({snap.kills_per_min:.1f}{r_u})</span>'
                f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
                f'<span style="color:#F5CA6E; font-weight:700;">{l_el}\u00a0{snap.elite_kills:,}</span>'
                f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
                f'<span style="color:#FF8B7B; font-weight:700;">{l_bs}\u00a0{snap.boss_kills:,}</span>'
                f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
                f'<span style="color:#CFC6B8; font-weight:600;">{html.escape(l_mc)}</span>'
            )

    lbl_loot = ("生涯鉴宝", "生涯鑑寶", "Career Loot")[li]
    uniq_txt = (
        f"{snap.unique_items}\u00a0件有效",
        f"{snap.unique_items}\u00a0件有效",
        f"{snap.unique_items}\u00a0unique",
    )[li]
    call_note = (
        f"(调用\u00a0{snap.total_calls})",
        f"(呼叫\u00a0{snap.total_calls})",
        f"({snap.total_calls}\u00a0calls)",
    )[li]
    t_up_s = ("🔥换上", "🔥換上", "🔥Up")[li]
    t_kp_s = ("👑好货", "👑好貨", "👑Keep")[li]
    t_st_s = ("💎备胎", "💎備胎", "💎Stash")[li]
    t_cl_s = ("🤡小丑", "🤡小丑", "🤡Charsi")[li]
    b1_lines.append(
        f'<span style="color:#A89B87; font-weight:600;">🔍 {lbl_loot}:</span> '
        f'<span style="color:#FFE082; font-weight:700;">{html.escape(uniq_txt)}</span> '
        f'<span style="color:#9A9082; font-size:11.5px;">{html.escape(call_note)}</span>'
        f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
        f'<span style="color:#46FF86; font-weight:700;">{t_up_s}\u00a0{snap.upgrade_count}</span>'
        f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
        f'<span style="color:#F5CA6E; font-weight:700;">{t_kp_s}\u00a0{snap.keep_count}</span>'
        f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
        f'<span style="color:#75BFFF; font-weight:700;">{t_st_s}\u00a0{snap.stash_count}</span>'
        f'&nbsp;<span style="color:#6E6559;">·</span>&nbsp;'
        f'<span style="color:#FF7B73; font-weight:700;">{t_cl_s}\u00a0{snap.clown_count}</span>'
    )

    lbl_roi = ("出货回报", "出貨回報", "Hit & Yield")[li]
    lbl_c_short = ("核心", "核心", "GG")[li]
    lbl_k_short = ("留存", "留存", "Keepable")[li]
    core_ph_s = f" ({snap.core_per_hour:.2f}/h)" if snap.core_per_hour is not None else ""
    if snap.keepable_per_hour is not None:
        keep_ph_s = f" ({snap.keepable_per_hour:.2f}/h)"
    elif snap.items_per_keepable > 0:
        keep_ph_s = (
            f" (每\u00a0{snap.items_per_keepable:.1f}\u00a0件留1)",
            f" (每\u00a0{snap.items_per_keepable:.1f}\u00a0件留1)",
            f" (1/{snap.items_per_keepable:.1f})",
        )[li]
    else:
        keep_ph_s = ""
    b1_lines.append(
        f'<span style="color:#A89B87; font-weight:600;">📈 {lbl_roi}:</span> '
        f'<span style="color:#CFC6B8;">{lbl_c_short}</span> '
        f'<span style="color:#FFE066; font-weight:800;">{snap.core_hit_rate_pct:.1f}%</span>'
        f'<span style="color:#9FD8E5; font-size:11.5px;">{html.escape(core_ph_s)}</span>'
        f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
        f'<span style="color:#CFC6B8;">{lbl_k_short}</span> '
        f'<span style="color:#72F29C; font-weight:700;">{snap.keepable_rate_pct:.1f}%</span>'
        f'<span style="color:#9FD8E5; font-size:11.5px;">{html.escape(keep_ph_s)}</span>'
    )

    blocks.append(
        f'<div style="margin-bottom:6px; padding:5px 8px; background-color:rgba(255,255,255,10); '
        f'border-radius:4px; line-height:1.45;">{"<br/>".join(b1_lines)}</div>'
    )

    # --- Block 2: Hero Productivity & ROI Comparison (Top 4 Characters) ---
    if snap.hero_rows:
        hdr_hero = (
            "🦸 角色产能尽调 (净野外口径)",
            "🦸 角色產能盡調 (淨野外口徑)",
            "🦸 Hero Productivity & ROI (Pure Field)",
        )[li]
        h_lines = [f'<span style="color:#E5C278; font-weight:700;">{hdr_hero}</span>']
        for hr in snap.hero_rows[:4]:
            h_core = hr.upgrade_count + hr.keep_count
            h_time_s = format_duration_hm_compact(hr.combat_sec)
            eff_h_runs = hr.combat_runs_count if hr.combat_runs_count > 0 else hr.runs_count
            run_u = (f"{eff_h_runs}把", f"{eff_h_runs}把", f"{eff_h_runs}r")[li]
            kpm_part = (
                f" · ⚔️{hr.kills_per_min:.1f}" + ("/分", "/分", "/m")[li]
                if hr.kills_per_min > 0
                else ""
            )
            loot_summary = (
                f"👑{h_core}好货 · 💎{hr.stash_count}备胎",
                f"👑{h_core}好貨 · 💎{hr.stash_count}備胎",
                f"👑{h_core}\u00a0GG · 💎{hr.stash_count}\u00a0St",
            )[li]
            if hr.keepable_per_hour is not None:
                rate_tail = (
                    f" ({hr.keepable_per_hour:.2f}/h · 留{hr.keepable_rate_pct:.0f}%)",
                    f" ({hr.keepable_per_hour:.2f}/h · 留{hr.keepable_rate_pct:.0f}%)",
                    f" ({hr.keepable_per_hour:.2f}/h · {hr.keepable_rate_pct:.0f}%)",
                )[li]
            elif hr.unique_items > 0:
                rate_tail = (
                    f" (鉴{hr.unique_items}件 · 留{hr.keepable_rate_pct:.0f}%)",
                    f" (鑑{hr.unique_items}件 · 留{hr.keepable_rate_pct:.0f}%)",
                    f" ({hr.unique_items}\u00a0ID · {hr.keepable_rate_pct:.0f}%)",
                )[li]
            else:
                rate_tail = ""
            h_lines.append(
                f'<span style="color:#F5EBD6; font-weight:700;">• {html.escape(hr.character_name)}:</span> '
                f'<span style="color:#72F29C; font-weight:600;">{html.escape(h_time_s)}</span> '
                f'<span style="color:#9A9082; font-size:11.5px;">({html.escape(run_u)}{html.escape(kpm_part)})</span>'
                f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
                f'<span style="color:#FFE082; font-weight:600;">{html.escape(loot_summary)}</span>'
                f'<span style="color:#9FD8E5; font-size:11.5px;">{html.escape(rate_tail)}</span>'
            )
        blocks.append(
            f'<div style="margin-bottom:6px; padding:5px 8px; background-color:rgba(255,155,85,11); '
            f'border-radius:4px; line-height:1.44;">{"<br/>".join(h_lines)}</div>'
        )

    # --- Block 3: Top 5 Farming Zones ROI Leaderboard ---
    if snap.area_rows:
        hdr_area = (
            "🗺️ 热门刷图圣地尽调榜 (Top 5)",
            "🗺️ 熱門刷圖聖地盡調榜 (Top 5)",
            "🗺️ Top Farming Zones ROI (Top 5)",
        )[li]
        a_lines = [f'<span style="color:#E5C278; font-weight:700;">{hdr_area}</span>']
        for ar in snap.area_rows[:5]:
            a_disp = get_level_name_i18n(ar.level_id, lang) if ar.level_id > 0 else ar.area_name
            a_core = ar.upgrade_count + ar.keep_count
            t_badge = (
                f'<span style="color:#72F29C; font-weight:600;">{html.escape(format_duration_hm_compact(ar.combat_sec))}</span>'
                f'&nbsp;<span style="color:#6E6559;">|</span>&nbsp;'
                if ar.combat_sec > 0.0
                else ""
            )
            if ar.unique_items == 0:
                no_id_txt = ("暂未鉴宝 (纯刷经验/底材)", "暫未鑑寶 (純刷經驗/鑲材)", "0 appraisals (XP/rune run)")[li]
                detail_html = f'<span style="color:#9A9082; font-size:11.5px;">{html.escape(no_id_txt)}</span>'
            else:
                id_cnt = (f"鉴{ar.unique_items}件", f"鑑{ar.unique_items}件", f"{ar.unique_items}\u00a0ID")[li]
                hit_txt = (
                    f"👑{a_core}好货 · 💎{ar.stash_count}备胎",
                    f"👑{a_core}好貨 · 💎{ar.stash_count}備胎",
                    f"👑{a_core}\u00a0GG · 💎{ar.stash_count}\u00a0St",
                )[li]
                ph_note = f" · {ar.keepable_per_hour:.1f}/h" if ar.keepable_per_hour is not None else ""
                pct_note = (
                    f"(留\u00a0{ar.keepable_rate_pct:.0f}%{ph_note})",
                    f"(留\u00a0{ar.keepable_rate_pct:.0f}%{ph_note})",
                    f"({ar.keepable_rate_pct:.0f}%{ph_note})",
                )[li]
                detail_html = (
                    f'<span style="color:#CFC6B8;">{html.escape(id_cnt)}</span> '
                    f'<span style="color:#FFE082; font-weight:600;">{html.escape(hit_txt)}</span> '
                    f'<span style="color:#9FD8E5; font-size:11.5px;">{html.escape(pct_note)}</span>'
                )
            a_lines.append(
                f'<span style="color:#F5EBD6; font-weight:600;">• {html.escape(a_disp)}:</span> '
                f"{t_badge}{detail_html}"
            )
        blocks.append(
            f'<div style="margin-bottom:6px; padding:5px 8px; background-color:rgba(114,192,232,12); '
            f'border-radius:4px; line-height:1.44;">{"<br/>".join(a_lines)}</div>'
        )

    # --- Block 4: Career Top 5 Hall of Fame ---
    hdr_hof = (
        "🏛️ 生涯传家宝名人堂 (Top 5)",
        "🏛️ 生涯傳家寶名人堂 (Top 5)",
        "🏛️ Career Trophy Hall of Fame (Top 5)",
    )[li]
    if snap.hall_of_fame:
        hof_lines = [f'<span style="color:#FFE066; font-weight:800;">{hdr_hof}</span>']
        for rank_idx, item in enumerate(snap.hall_of_fame[:5], start=1):
            if item.verdict == "UPGRADE":
                v_tag = ("换上", "換上", "EQUIP")[li]
                v_col = "#46FF86"
            elif item.verdict == "KEEP":
                v_tag = ("好货", "好貨", "KEEP")[li]
                v_col = "#FFE066"
            else:
                v_tag = ("备胎", "備胎", "STASH")[li]
                v_col = "#75BFFF"
            sc_s = (f"{item.loot_score}分", f"{item.loot_score}分", f"{item.loot_score}pt")[li]
            prov_parts: list[str] = []
            if item.character_name:
                prov_parts.append(item.character_name)
            it_area = get_level_name_i18n(item.level_id, lang) if item.level_id > 0 else item.area_name
            if it_area:
                prov_parts.append(it_area)
            prov_html = (
                f' <span style="color:#9A9082; font-size:11.5px;">({html.escape(" · ".join(prov_parts))})</span>'
                if prov_parts
                else ""
            )
            hof_lines.append(
                f'<span style="color:#C7A662; font-weight:700;">{rank_idx}.</span> '
                f'<span style="color:{v_col}; font-weight:800;">[{html.escape(v_tag)}·{html.escape(sc_s)}]</span> '
                f'<span style="color:#F7E5B7; font-weight:700;">{html.escape(item.item_name)}</span>'
                f"{prov_html}"
            )
        blocks.append(
            f'<div style="padding:5px 8px; background-color:rgba(214,170,76,20); '
            f'border-left:3px solid #E5B95C; border-radius:3px; line-height:1.43;">{"<br/>".join(hof_lines)}</div>'
        )
    else:
        empty_hof = (
            "暂无非小丑入库装备——鉴定出【备胎/好货/换上】后将自动荣登名人堂！",
            "暫無非小丑入庫裝備——鑑定出【備胎/好貨/換上】後將自動榮登名人堂！",
            "No keepable drops yet—your first STASH / KEEP / UPGRADE will enter the Hall of Fame!",
        )[li]
        blocks.append(
            f'<div style="padding:5px 8px; background-color:rgba(214,170,76,12); '
            f'border-radius:3px; line-height:1.42;">'
            f'<span style="color:#E5C278; font-weight:700;">{hdr_hof}:</span> '
            f'<span style="color:#9A9082;">{html.escape(empty_hof)}</span></div>'
        )

    return SessionReportView(
        title=title,
        one_liner=one_liner,
        html_body="".join(blocks),
        has_jackpot=has_jackpot,
    )
