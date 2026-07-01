from __future__ import annotations
import time
from typing import Optional
from datetime import datetime

import psycopg2
from psycopg2.extras import RealDictCursor
from just_dance_db_config import DB_CONFIG

_SQL_CREATE_VIEW_SESSION_SUMMARY = """
CREATE OR REPLACE VIEW session_summary AS
SELECT
    s.session_id,
    s.participant_name,
    s.song AS exercise_name,
    s.timestamp AS session_date,
    COUNT(rd.detail_id) AS total_reps,
    COUNT(CASE WHEN rd.estado IN ('PERFECT','GREAT','GOOD','OK') THEN 1 END) AS valid_reps,
    ROUND(CAST(AVG(rd.score_pct) AS numeric), 1) AS avg_score,
    ROUND(CAST(MAX(rd.score_pct) AS numeric), 1) AS best_score,
    ROUND(CAST(SUM(rd.duration_s) AS numeric), 1) AS total_duration_s,
    MAX(s.final_score) AS final_score
FROM sessions s
LEFT JOIN repetition_details rd ON rd.session_id = s.session_id
GROUP BY s.session_id, s.participant_name, s.song, s.timestamp
ORDER BY s.timestamp DESC;
"""

_SQL_CREATE_TABLES = """
CREATE TABLE IF NOT EXISTS sessions (
    session_id      SERIAL PRIMARY KEY,
    timestamp       TIMESTAMP NOT NULL DEFAULT NOW(),
    participant_id  VARCHAR(100) NOT NULL DEFAULT 'UNKNOWN',
    participant_name VARCHAR(200) NOT NULL DEFAULT 'PACIENTE',
    condition       VARCHAR(20) NOT NULL DEFAULT 'CPU',
    song            VARCHAR(200) NOT NULL,
    difficulty      VARCHAR(20) NOT NULL DEFAULT 'NORMAL',
    final_score     INTEGER NOT NULL DEFAULT 0,
    max_score       INTEGER NOT NULL DEFAULT 0,
    session_duration_s DOUBLE PRECISION NOT NULL DEFAULT 0,
    fps_avg         DOUBLE PRECISION,
    fps_min         DOUBLE PRECISION,
    fps_max         DOUBLE PRECISION,
    latency_avg_ms  DOUBLE PRECISION,
    inference_avg_ms DOUBLE PRECISION,
    cpu_avg_pct     DOUBLE PRECISION,
    gpu_avg_pct     DOUBLE PRECISION,
    ram_avg_mb      DOUBLE PRECISION,
    total_frames    INTEGER DEFAULT 0,
    dropped_frames  INTEGER DEFAULT 0,
    kp_dropout_avg  DOUBLE PRECISION,
    kp_stability    DOUBLE PRECISION,
    angular_variability DOUBLE PRECISION,
    trajectory_consistency DOUBLE PRECISION,
    likert_fluidez          INTEGER,
    likert_facilidad        INTEGER,
    likert_precision_puntaje INTEGER,
    likert_confianza        INTEGER,
    likert_satisfaccion     INTEGER,
    best_combo      INTEGER DEFAULT 0,
    perfects_pct    DOUBLE PRECISION DEFAULT 0,
    tracking_quality_pct DOUBLE PRECISION DEFAULT 0,
    advice          TEXT,
    session_mode    VARCHAR(10) DEFAULT 'reps'
);

CREATE TABLE IF NOT EXISTS rep_results (
    rep_id      SERIAL PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    rep_number  INTEGER NOT NULL,
    score       DOUBLE PRECISION NOT NULL DEFAULT 0,
    rating      VARCHAR(20) NOT NULL DEFAULT 'MISS',
    duration_s  DOUBLE PRECISION,
    too_fast    BOOLEAN DEFAULT FALSE,
    rating_points INTEGER NOT NULL DEFAULT 0,
    valid       BOOLEAN NOT NULL DEFAULT FALSE,
    phase_state VARCHAR(50),
    in_start_ms DOUBLE PRECISION,
    in_target_ms DOUBLE PRECISION,
    created_at  TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS joint_stats (
    stat_id     SERIAL PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    joint_name  VARCHAR(50) NOT NULL,
    avg_score   DOUBLE PRECISION NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS error_attempts (
    error_id    SERIAL PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    error_number INTEGER NOT NULL,
    phase_state VARCHAR(50)
);

CREATE TABLE IF NOT EXISTS rating_counts (
    rating_id   SERIAL PRIMARY KEY,
    session_id  INTEGER NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
    rating      VARCHAR(20) NOT NULL,
    count       INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS repetition_details (
    detail_id       SERIAL PRIMARY KEY,
    participant_id  VARCHAR(100) NOT NULL,
    participant_name VARCHAR(200) NOT NULL DEFAULT 'PACIENTE',
    exercise_name   VARCHAR(200) NOT NULL,
    rep_number      INTEGER NOT NULL,
    score_pct       DOUBLE PRECISION NOT NULL DEFAULT 0,
    duration_s      DOUBLE PRECISION NOT NULL DEFAULT 0,
    estado          VARCHAR(20) NOT NULL DEFAULT 'INCORRECTO',
    session_id      INTEGER REFERENCES sessions(session_id) ON DELETE SET NULL,
    created_at      TIMESTAMP NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_rep_results_session ON rep_results(session_id);
CREATE INDEX IF NOT EXISTS idx_joint_stats_session ON joint_stats(session_id);
CREATE INDEX IF NOT EXISTS idx_error_attempts_session ON error_attempts(session_id);
CREATE INDEX IF NOT EXISTS idx_rating_counts_session ON rating_counts(session_id);
CREATE INDEX IF NOT EXISTS idx_sessions_participant ON sessions(participant_id);
CREATE INDEX IF NOT EXISTS idx_sessions_song ON sessions(song);
CREATE INDEX IF NOT EXISTS idx_repetition_details_participant ON repetition_details(participant_id);
CREATE INDEX IF NOT EXISTS idx_repetition_details_exercise ON repetition_details(exercise_name);
"""


class RehabDatabase:
    def __init__(self, config: Optional[dict] = None):
        self._cfg = config or DB_CONFIG
        self._conn: Optional[psycopg2.extensions.connection] = None

    def connect(self):
        if self._conn is None or self._conn.closed:
            self._conn = psycopg2.connect(**self._cfg)
            self._conn.autocommit = False
        return self._conn

    def close(self):
        if self._conn and not self._conn.closed:
            self._conn.close()

    @property
    def connected(self) -> bool:
        return self._conn is not None and not self._conn.closed

    def ensure_tables(self):
        conn = self.connect()
        with conn.cursor() as cur:
            cur.execute(_SQL_CREATE_TABLES)
            cur.execute("""
                ALTER TABLE sessions ADD COLUMN IF NOT EXISTS session_mode VARCHAR(10) DEFAULT 'reps'
            """)
            cur.execute("""
                ALTER TABLE rep_results ADD COLUMN IF NOT EXISTS duration_s DOUBLE PRECISION
            """)
            cur.execute("""
                ALTER TABLE rep_results ADD COLUMN IF NOT EXISTS too_fast BOOLEAN DEFAULT FALSE
            """)
            cur.execute(_SQL_CREATE_VIEW_SESSION_SUMMARY)
        conn.commit()

    def insert_session(self, data: dict) -> int:
        conn = self.connect()
        numeric_cols = (
            "final_score", "max_score", "session_duration_s",
            "fps_avg", "fps_min", "fps_max",
            "latency_avg_ms", "inference_avg_ms",
            "cpu_avg_pct", "gpu_avg_pct", "ram_avg_mb",
            "total_frames", "dropped_frames",
            "kp_dropout_avg", "kp_stability",
            "angular_variability", "trajectory_consistency",
            "best_combo", "perfects_pct", "tracking_quality_pct",
        )
        int_cols = (
            "likert_fluidez", "likert_facilidad",
            "likert_precision_puntaje", "likert_confianza",
            "likert_satisfaccion",
        )
        safe = {}
        for k, v in data.items():
            if k in numeric_cols:
                try:
                    safe[k] = float(v) if v is not None else None
                except (TypeError, ValueError):
                    safe[k] = None
            elif k in int_cols:
                try:
                    safe[k] = int(v) if v is not None else None
                except (TypeError, ValueError):
                    safe[k] = None
            else:
                safe[k] = v if v is not None else ""

        cols = []
        vals = []
        placeholders = []
        for k in (
            "timestamp", "participant_id", "participant_name",
            "condition", "song", "difficulty",
            "final_score", "max_score", "session_duration_s",
            "fps_avg", "fps_min", "fps_max",
            "latency_avg_ms", "inference_avg_ms",
            "cpu_avg_pct", "gpu_avg_pct", "ram_avg_mb",
            "total_frames", "dropped_frames",
            "kp_dropout_avg", "kp_stability",
            "angular_variability", "trajectory_consistency",
            "likert_fluidez", "likert_facilidad",
            "likert_precision_puntaje", "likert_confianza",
            "likert_satisfaccion",
            "best_combo", "perfects_pct", "tracking_quality_pct",
            "advice",
            "session_mode",
        ):
            if k in safe and safe[k] is not None and safe[k] != "":
                cols.append(k)
                vals.append(safe[k])
                placeholders.append("%s")

        if not cols:
            return 0

        sql = f"INSERT INTO sessions ({', '.join(cols)}) VALUES ({', '.join(placeholders)}) RETURNING session_id"
        with conn.cursor() as cur:
            cur.execute(sql, vals)
            session_id = cur.fetchone()[0]
        conn.commit()
        return session_id

    def insert_rep_results(self, session_id: int, results: list):
        if not results:
            return
        conn = self.connect()
        with conn.cursor() as cur:
            for r in results:
                # Mapear campos del controlador a la base de datos
                rep_number = r.get("rep_number") or r.get("rep_idx") or 0
                score = r.get("score") or r.get("similarity") or 0.0
                rating = r.get("rating") or r.get("status") or "MISS"
                duration_s = r.get("duration_s")
                too_fast = bool(r.get("too_fast", False))
                cur.execute(
                    """INSERT INTO rep_results
                       (session_id, rep_number, score, rating, duration_s, too_fast,
                        rating_points, valid, phase_state, in_start_ms, in_target_ms)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)""",
                    (
                        session_id,
                        int(rep_number),
                        float(score),
                        str(rating),
                        float(duration_s) if duration_s is not None else None,
                        too_fast,
                        int(r.get("rating_points", 0)),
                        bool(r.get("valid", False)),
                        r.get("phase", r.get("phase_state")),
                        r.get("in_start_ms"),
                        r.get("in_target_ms"),
                    ),
                )
        conn.commit()

    def insert_joint_stats(self, session_id: int, joint_stats: dict):
        if not joint_stats:
            return
        conn = self.connect()
        count = joint_stats.get("count", 0)
        if count <= 0:
            return
        with conn.cursor() as cur:
            for joint_name, total in joint_stats.items():
                if joint_name == "count":
                    continue
                avg = float(total) / count * 100.0
                cur.execute(
                    "INSERT INTO joint_stats (session_id, joint_name, avg_score) VALUES (%s, %s, %s)",
                    (session_id, joint_name, round(avg, 2)),
                )
        conn.commit()

    def insert_error_attempts(self, session_id: int, attempts: list):
        if not attempts:
            return
        conn = self.connect()
        with conn.cursor() as cur:
            for i, attempt in enumerate(attempts):
                cur.execute(
                    "INSERT INTO error_attempts (session_id, error_number, phase_state) VALUES (%s, %s, %s)",
                    (session_id, i + 1, attempt.get("phase_state") or attempt.get("phase") or ""),
                )
        conn.commit()

    def insert_rating_counts(self, session_id: int, counts: dict):
        if not counts:
            return
        conn = self.connect()
        with conn.cursor() as cur:
            for rating, count in counts.items():
                if count > 0:
                    cur.execute(
                        "INSERT INTO rating_counts (session_id, rating, count) VALUES (%s, %s, %s)",
                        (session_id, rating, int(count)),
                    )
        conn.commit()

    def insert_repetition_details(self, session_id: int, participant_id: str,
                                   participant_name: str, exercise_name: str,
                                   rep_results: list):
        if not rep_results:
            return
        conn = self.connect()
        with conn.cursor() as cur:
            for r in rep_results:
                rep_number = r.get("rep_number") or r.get("rep_idx") or 0
                score = r.get("score") or r.get("similarity") or 0.0
                duration_s = r.get("duration_s") or 0.0
                status = str(r.get("status", "")).upper()
                too_fast = bool(r.get("too_fast", False))
                error_type = r.get("error_type", "")

                if error_type == "aborted" or status in ("INCORRECTO",):
                    estado = "INCORRECTO"
                elif too_fast:
                    estado = "RÁPIDO"
                elif status in ("MISS", "OMITIDA", "SKIPPED"):
                    estado = "INCORRECTO"
                elif status in ("PERFECT", "GREAT", "GOOD", "OK"):
                    estado = status
                else:
                    estado = "INCORRECTO"

                cur.execute(
                    """INSERT INTO repetition_details
                       (participant_id, participant_name, exercise_name,
                        rep_number, score_pct, duration_s, estado, session_id)
                       VALUES (%s, %s, %s, %s, %s, %s, %s, %s)""",
                    (participant_id, participant_name, exercise_name,
                     int(rep_number), round(float(score), 1), float(duration_s), estado, session_id),
                )
        conn.commit()

    def get_repetition_details(self, participant_id: str, exercise_name: str,
                                limit: int = 50) -> list[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """SELECT rep_number, score_pct, duration_s, estado, created_at
                   FROM repetition_details
                   WHERE participant_id = %s AND exercise_name = %s
                   ORDER BY created_at DESC, rep_number ASC
                   LIMIT %s""",
                (participant_id, exercise_name, limit),
            )
            return cur.fetchall()

    def get_all_repetition_details(self, participant_id: str,
                                    limit: int = 100) -> list[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """SELECT exercise_name, rep_number, score_pct, duration_s, estado, created_at
                   FROM repetition_details
                   WHERE participant_id = %s
                   ORDER BY created_at DESC, rep_number ASC
                   LIMIT %s""",
                (participant_id, limit),
            )
            return cur.fetchall()

    def get_session(self, session_id: int) -> Optional[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute("SELECT * FROM sessions WHERE session_id = %s", (session_id,))
            return cur.fetchone()

    def get_sessions_for_participant(self, participant_id: str, limit: int = 20) -> list[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM sessions WHERE participant_id = %s ORDER BY timestamp DESC LIMIT %s",
                (participant_id, limit),
            )
            return cur.fetchall()

    def get_sessions_for_exercise(self, song: str, limit: int = 20) -> list[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM sessions WHERE song = %s ORDER BY timestamp DESC LIMIT %s",
                (song, limit),
            )
            return cur.fetchall()

    def get_session_summaries(self, limit: int = 50) -> list[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM session_summary LIMIT %s",
                (limit,),
            )
            return cur.fetchall()

    def get_session_summaries_for_participant(self, participant_name: str, limit: int = 20) -> list[dict]:
        conn = self.connect()
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                "SELECT * FROM session_summary WHERE participant_name = %s LIMIT %s",
                (participant_name, limit),
            )
            return cur.fetchall()


_db_instance: Optional[RehabDatabase] = None


def get_db() -> RehabDatabase:
    global _db_instance
    if _db_instance is None:
        _db_instance = RehabDatabase()
        try:
            _db_instance.connect()
            _db_instance.ensure_tables()
            print("[DB] PostgreSQL conectado y tablas listas.")
        except Exception as e:
            print(f"[DB ERROR] No se pudo conectar a PostgreSQL: {e}")
            _db_instance = None
    return _db_instance


def save_session(
    session_data: dict,
    rep_results: Optional[list] = None,
    joint_stats: Optional[dict] = None,
    error_attempts: Optional[list] = None,
    rating_counts: Optional[dict] = None,
) -> Optional[int]:
    try:
        db = get_db()
        if db is None:
            return None
        sid = db.insert_session(session_data)
        if sid:
            if rep_results:
                db.insert_rep_results(sid, rep_results)
            if joint_stats:
                db.insert_joint_stats(sid, joint_stats)
            if error_attempts:
                db.insert_error_attempts(sid, error_attempts)
            if rating_counts:
                db.insert_rating_counts(sid, rating_counts)

            all_reps = sorted(
                list(rep_results or []) + list(error_attempts or []),
                key=lambda e: int(e.get("_chrono_idx", 0))
            )
            if all_reps:
                db.insert_repetition_details(
                    session_id=sid,
                    participant_id=session_data.get("participant_id", "UNKNOWN"),
                    participant_name=session_data.get("participant_name", "PACIENTE"),
                    exercise_name=session_data.get("song", ""),
                    rep_results=all_reps,
                )
        print(f"[DB] Sesion {sid} guardada en PostgreSQL.")
        return sid
    except Exception as e:
        print(f"[DB ERROR] No se pudo guardar la sesion: {e}")
        return None
