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

from dataclasses import dataclass
import html
import logging
from pathlib import Path
import re
import sqlite3
import threading
import time
import uuid

from src.d2r_monster_dict import PLAYER_LEVEL_EXP_THRESHOLD

logger = logging.getLogger(__name__)

MIN_VALID_RUN_SECONDS = 2.0
FALLBACK_DEDUP_WINDOW_SECONDS = 120.0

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
        "the pandemonium fortress",
        "harrogath",
        "罗格营地",
        "鲁·高因",
        "库拉斯特海港",
        "群魔堡垒",
        "哈洛加斯",
        "羅格營地",
        "魯高因",
        "庫拉斯特海港",
        "群魔堡壘",
    }
)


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
    # Must carry at least 3 meaningful chars to avoid trivial collisions like `"|"`
    alnum = re.sub(r"[^0-9a-z\u4e00-\u9fff]+", "", cleaned)
    if len(alnum) < 3:
        return ""
    return cleaned[:180]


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


@dataclass(frozen=True, slots=True)
class SessionReportView:
    """Rendered tri-language dark-gold HTML report card ready for `ClownRadarOverlay`."""

    title: str
    one_liner: str
    html_body: str
    has_jackpot: bool = False


@dataclass(slots=True)
class _ActiveRunState:
    db_run_id: int | None
    run_index: int
    started_mono: float
    started_epoch: float
    character_name: str
    area_name: str
    session_token: int = 0
    kills_total: int = 0
    kills_elite: int = 0
    kills_boss: int = 0
    merc_deaths: int = 0
    start_exp_u32: int | None = None
    latest_exp_u32: int | None = None


@dataclass(slots=True)
class _CharCombatState:
    character_name: str
    level: int = 0
    magic_find_pct: int = 0
    baseline_exp_u32: int | None = None
    latest_exp_u32: int | None = None
    completed_in_game_sec: float = 0.0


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
                    started_at REAL NOT NULL,
                    ended_at REAL,
                    duration_sec REAL NOT NULL DEFAULT 0.0,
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
                """
            )
            # Seamless in-place migration for existing Phase 1A `stats.db` databases
            existing_run_cols = {
                str(row[1]) for row in conn.execute("PRAGMA table_info(runs)").fetchall()
            }
            for col_name in ("kills_total", "kills_elite", "kills_boss", "exp_gained", "merc_deaths"):
                if col_name not in existing_run_cols:
                    conn.execute(f"ALTER TABLE runs ADD COLUMN {col_name} INTEGER NOT NULL DEFAULT 0")
            conn.commit()
            self._conn = conn
        except Exception as exc:
            logger.warning("SQLite stats store disabled (could not open %s): %s", self.db_path, exc)
            self._conn = None

    def record_session_start(self, session_uuid: str, started_at: float) -> None:
        with self._lock:
            if self._conn is None:
                return
            try:
                self._conn.execute(
                    "INSERT OR REPLACE INTO sessions(session_uuid, started_at, completed_runs) VALUES (?, ?, 0)",
                    (session_uuid, started_at),
                )
                self._conn.commit()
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
                self._conn.commit()
            except Exception as exc:
                logger.debug("SQLite record_session_progress skipped: %s", exc)

    def insert_completed_run(
        self,
        *,
        session_uuid: str,
        run_index: int,
        character_name: str,
        area_name: str,
        started_at: float,
        ended_at: float,
        duration_sec: float,
        kills_total: int = 0,
        kills_elite: int = 0,
        kills_boss: int = 0,
        exp_gained: int = 0,
        merc_deaths: int = 0,
    ) -> int | None:
        with self._lock:
            if self._conn is None:
                return None
            try:
                cur = self._conn.execute(
                    """
                    INSERT INTO runs(
                        session_uuid, run_index, character_name, area_name,
                        started_at, ended_at, duration_sec,
                        kills_total, kills_elite, kills_boss, exp_gained, merc_deaths
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_uuid,
                        run_index,
                        character_name,
                        area_name,
                        started_at,
                        ended_at,
                        duration_sec,
                        kills_total,
                        kills_elite,
                        kills_boss,
                        exp_gained,
                        merc_deaths,
                    ),
                )
                self._conn.execute(
                    "UPDATE sessions SET ended_at = ?, completed_runs = ? WHERE session_uuid = ?",
                    (ended_at, run_index, session_uuid),
                )
                self._conn.commit()
                return int(cur.lastrowid) if cur.lastrowid is not None else None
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
                        session_uuid, run_index, created_at, character_name, area_name,
                        item_name, fingerprint, is_duplicate, verdict, loot_score, one_liner, web_searched
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        session_uuid,
                        run_index,
                        created_at,
                        character_name,
                        area_name,
                        item_name,
                        fingerprint,
                        1 if is_duplicate else 0,
                        verdict,
                        loot_score,
                        one_liner,
                        1 if web_searched else 0,
                    ),
                )
                self._conn.commit()
            except Exception as exc:
                logger.debug("SQLite insert_appraisal skipped: %s", exc)

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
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
        self._character_name: str = ""
        self._characters_seen: list[str] = []
        self._last_combat_area: str = ""

        self._active_run: _ActiveRunState | None = None
        self._completed_runs: int = 0
        self._completed_runs_sec: float = 0.0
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
            prev_char = self._character_name
            prev_area = self._last_combat_area
            prev_mem_active = self._memory_tracking_active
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
            self._character_name = prev_char
            self._characters_seen = [prev_char] if prev_char else []
            self._last_combat_area = prev_area

            self._completed_runs = 0
            self._completed_runs_sec = 0.0
            self._run_sequence_id = 1 if was_in_game else 0
            self._active_run = (
                _ActiveRunState(
                    db_run_id=None,
                    run_index=1,
                    started_mono=mono,
                    started_epoch=epoch,
                    character_name=prev_char,
                    area_name=prev_area,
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
                )

            if self._store is not None:
                self._store.record_session_start(self._session_uuid, epoch)

    def _finalize_active_run_locked(self, mono: float, epoch: float) -> None:
        run = self._active_run
        if run is None:
            return
        self._active_run = None
        dur = max(0.0, mono - run.started_mono)
        if dur < MIN_VALID_RUN_SECONDS:
            return
        self._completed_runs += 1
        self._completed_runs_sec += dur
        c_name = run.character_name or self._character_name
        if c_name:
            cs = self._char_combat_states.setdefault(c_name, _CharCombatState(character_name=c_name))
            cs.completed_in_game_sec += dur
        run_exp_gained = (
            (run.latest_exp_u32 - run.start_exp_u32)
            if (run.start_exp_u32 is not None and run.latest_exp_u32 is not None)
            else 0
        )
        if self._store is not None:
            self._store.insert_completed_run(
                session_uuid=self._session_uuid,
                run_index=self._completed_runs,
                character_name=c_name,
                area_name=run.area_name or self._last_combat_area,
                started_at=run.started_epoch,
                ended_at=epoch,
                duration_sec=dur,
                kills_total=run.kills_total,
                kills_elite=run.kills_elite,
                kills_boss=run.kills_boss,
                exp_gained=run_exp_gained,
                merc_deaths=run.merc_deaths,
            )

    def observe_game_state(
        self,
        *,
        in_game: bool,
        character_name: str = "",
        area_name: str = "",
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
            if clean_area and clean_area.lower() not in TOWN_AREA_NAMES:
                self._last_combat_area = clean_area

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
                        character_name=self._character_name,
                        area_name=self._last_combat_area or clean_area,
                        session_token=session_token,
                    )
                else:
                    if clean_char:
                        self._active_run.character_name = clean_char
                    if self._last_combat_area:
                        self._active_run.area_name = self._last_combat_area
                    if session_token != 0 and self._active_run.session_token == 0:
                        self._active_run.session_token = session_token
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
        new_total_kills: int = 0,
        new_elite_kills: int = 0,
        new_boss_kills: int = 0,
        new_merc_deaths: int = 0,
        now_mono: float | None = None,
        now_epoch: float | None = None,
    ) -> None:
        """Ingest incremental 1.0s offline single-player combat & player XP/MF telemetry."""
        mono = time.monotonic() if now_mono is None else now_mono
        epoch = time.time() if now_epoch is None else now_epoch
        clean_char = (character_name or "").strip()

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
                    character_name=self._character_name,
                    area_name=self._last_combat_area,
                    session_token=session_token,
                )
            else:
                if clean_char:
                    self._active_run.character_name = clean_char
                if session_token != 0 and self._active_run.session_token == 0:
                    self._active_run.session_token = session_token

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
            cur_run_num = self._completed_runs + (1 if self._active_run is not None else 0)
            name_bucket = (self._run_sequence_id, canon_name)

            is_dup = False
            if canon_fp:
                if canon_fp in self._seen_fingerprints:
                    is_dup = True
                else:
                    self._seen_fingerprints.add(canon_fp)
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
            attr_area = (
                self._active_run.area_name
                if (self._active_run is not None and self._active_run.area_name)
                else self._last_combat_area
            )

            if self._store is not None:
                self._store.insert_appraisal(
                    session_uuid=self._session_uuid,
                    run_index=cur_run_num,
                    created_at=epoch,
                    character_name=attr_char,
                    area_name=attr_area,
                    item_name=clean_name,
                    fingerprint=canon_fp or canon_name,
                    is_duplicate=is_dup,
                    verdict=norm_verdict,
                    loot_score=score,
                    one_liner=clean_oneliner,
                    web_searched=web_searched,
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
                    )
            return True

    def snapshot(self, *, now_mono: float | None = None) -> SessionStatsSnapshot:
        """Capture an atomic snapshot of current session & run statistics."""
        mono = time.monotonic() if now_mono is None else now_mono
        with self._lock:
            elapsed = max(0.0, mono - self._started_mono)
            in_run = self._active_run is not None
            cur_run_sec = max(0.0, mono - self._active_run.started_mono) if self._active_run is not None else 0.0
            comp_runs = self._completed_runs
            run_num = comp_runs + (1 if in_run else 0)
            in_game_total = self._completed_runs_sec + cur_run_sec
            if comp_runs > 0:
                avg_run = self._completed_runs_sec / comp_runs
            elif in_run:
                avg_run = cur_run_sec
            else:
                avg_run = 0.0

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
            char_in_game_sec = (active_cs.completed_in_game_sec if active_cs is not None else 0.0) + (
                cur_run_sec if active_run_for_char else 0.0
            )
            exp_per_hr = (
                (char_net_exp * 3600.0 / char_in_game_sec)
                if (char_net_exp > 0 and char_in_game_sec >= 5.0)
                else 0.0
            )
            eta_sec = (
                (rem_exp * 3600.0 / exp_per_hr)
                if (1 <= c_lvl < 99 and rem_exp > 0 and exp_per_hr > 0.0)
                else 0.0
            )
            kills_per_min = (
                (self._total_kills * 60.0 / in_game_total)
                if (self._total_kills > 0 and in_game_total >= 1.0)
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
    """Format seconds into `HH:MM:SS` (or `MM:SS` when `< 3600s` and compact requested)."""
    total = max(0, int(seconds))
    hrs, rem = divmod(total, 3600)
    mins, secs = divmod(rem, 60)
    return f"{hrs:02d}:{mins:02d}:{secs:02d}"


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
        lbl_ingame = ("局内刷图", "局內刷圖", "In-Map Time")[li]
        ingame_str = format_duration_hms(snap.in_game_total_sec)
        mf_inline_html = ""
        if snap.combat_telemetry_active and snap.character_level > 0:
            mf_inline_html = (
                f'&nbsp;&nbsp;<span style="color:#6E6559;">|</span>&nbsp;&nbsp;'
                f'<span style="color:#A89B87; font-weight:600;">🍀 MF:</span> '
                f'<span style="color:#FFE066; font-weight:700;">{snap.magic_find_pct}%</span>'
            )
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
        lbl_runs = ("速刷把数", "速刷把數", "Runs")[li]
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
