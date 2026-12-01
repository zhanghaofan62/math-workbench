"""Small, versioned SQLite migrations for MathBank.

The project intentionally avoids a heavyweight migration framework.  This
module keeps schema upgrades explicit, backup-first, and fail-closed.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from sqlalchemy import inspect
from sqlalchemy.engine import Engine

from mathbank.paths import SCHEMA_SNAPSHOT_DIR


LATEST_SCHEMA_VERSION = 63
# Historical upgrade stages use a retryable checkpoint before their final
# idempotent completion stage; v61 is reserved for genuinely complete v61 DBs.
_LEGACY_UPGRADE_CHECKPOINT = 60
LEGACY_REQUIRED_TABLES = {
    "questions",
    "question_curriculums",
    "papers",
    "paper_questions",
}
REQUIRED_TABLES = LEGACY_REQUIRED_TABLES | {
    "question_fingerprints",
    "students",
    "student_import_batches",
    "student_submissions",
    "student_wrong_entries",
    "student_practice_drafts",
    "student_weak_points",
    "student_practice_configs",
    "student_k12_practice_configs",
    "student_progress_tables",
    "student_detailed_progress",
    "student_lesson_feedback",
    "student_diagnosis_snapshots",
    "student_exam_papers",
    "practice_draft_items",
    "game_packages",
    "game_sessions",
    "game_package_assignments",
    "game_attempts",
    "game_runs",
    "game_wallets",
    "game_diamond_transactions",
    "game_coin_accounts",
    "game_coin_transactions",
    "game_resource_definitions",
    "game_resource_balances",
    "game_assets",
    "game_gacha_states",
    "game_gacha_draws",
    "game_pet_states",
    "game_achievement_states",
    "game_achievements",
    "game_chests",
    "game_chest_attempts",
    "game_mails",
    "game_mail_recipients",
    "game_resource_admin_config",
    "fixed_dungeon_runs",
    "fixed_dungeon_attempts",
    "game_question_presentations",
    "fixed_dungeon_rewards",
    "game_dungeon_packages",
    "game_question_reports",
    "game_run_feedback",
    "ai_question_sessions",
    "ai_question_versions",
    "question_format_index",
    "k12_nodes",
    "k12_edges",
    "shanghai_curriculum_nodes",
    "annotation_batches",
    "label_catalog_versions",
    "question_k12_labels",
    "question_shanghai_placements",
    "question_issue_reports",
    "annotation_review_events",
    "bkt_attempt_events",
    "bkt_mastery_states",
    "bkt_inferred_states",
    "bkt_student_skill_settings",
    "bkt_parameters",
    "bkt_daily_job_runs",
    "bkt_daily_automation_runs",
    "bkt_daily_automation_students",
}

V6_QUESTION_FINGERPRINT_COLUMNS = {
    "question_id",
    "fingerprint_version",
    "content_revision_hash",
    "exact_hash",
    "critical_math_hash",
    "answer_hash",
    "simhash_hex",
    "token_count",
    "choice_count",
    "figure_count",
    "visible_image_hashes",
    "tikz_hashes",
    "band0",
    "band1",
    "band2",
    "band3",
    "band4",
    "band5",
    "band6",
    "band7",
    "status",
    "updated_at",
}
V7_QUESTION_FINGERPRINT_COLUMNS = set(V6_QUESTION_FINGERPRINT_COLUMNS)
QUESTION_FINGERPRINT_COLUMNS = V7_QUESTION_FINGERPRINT_COLUMNS | {
    "text_band0",
    "text_band1",
    "text_band2",
    "text_band3",
    "text_band4",
    "text_band5",
    "text_band6",
    "text_band7",
}

V6_QUESTION_FINGERPRINT_INDEXES = {
    "idx_question_fingerprints_exact": ("fingerprint_version", "exact_hash"),
    "idx_question_fingerprints_band0": ("fingerprint_version", "band0"),
    "idx_question_fingerprints_band1": ("fingerprint_version", "band1"),
    "idx_question_fingerprints_band2": ("fingerprint_version", "band2"),
    "idx_question_fingerprints_band3": ("fingerprint_version", "band3"),
    "idx_question_fingerprints_band4": ("fingerprint_version", "band4"),
    "idx_question_fingerprints_band5": ("fingerprint_version", "band5"),
    "idx_question_fingerprints_band6": ("fingerprint_version", "band6"),
    "idx_question_fingerprints_band7": ("fingerprint_version", "band7"),
}

V7_QUESTION_FINGERPRINT_INDEXES = {
    "idx_question_fingerprints_exact": ("fingerprint_version", "exact_hash"),
    "idx_question_fingerprints_band0": (
        "fingerprint_version",
        "band0",
        "token_count",
    ),
    "idx_question_fingerprints_band1": (
        "fingerprint_version",
        "band1",
        "token_count",
    ),
    "idx_question_fingerprints_band2": (
        "fingerprint_version",
        "band2",
        "token_count",
    ),
    "idx_question_fingerprints_band3": (
        "fingerprint_version",
        "band3",
        "token_count",
    ),
    "idx_question_fingerprints_band4": (
        "fingerprint_version",
        "band4",
        "token_count",
    ),
    "idx_question_fingerprints_band5": (
        "fingerprint_version",
        "band5",
        "token_count",
    ),
    "idx_question_fingerprints_band6": (
        "fingerprint_version",
        "band6",
        "token_count",
    ),
    "idx_question_fingerprints_band7": (
        "fingerprint_version",
        "band7",
        "token_count",
    ),
}

QUESTION_FINGERPRINT_INDEXES = {
    **V7_QUESTION_FINGERPRINT_INDEXES,
    "idx_question_fingerprints_text_band0": (
        "fingerprint_version",
        "text_band0",
        "token_count",
    ),
    "idx_question_fingerprints_text_band1": (
        "fingerprint_version",
        "text_band1",
        "token_count",
    ),
    "idx_question_fingerprints_text_band2": (
        "fingerprint_version",
        "text_band2",
        "token_count",
    ),
    "idx_question_fingerprints_text_band3": (
        "fingerprint_version",
        "text_band3",
        "token_count",
    ),
    "idx_question_fingerprints_text_band4": (
        "fingerprint_version",
        "text_band4",
        "token_count",
    ),
    "idx_question_fingerprints_text_band5": (
        "fingerprint_version",
        "text_band5",
        "token_count",
    ),
    "idx_question_fingerprints_text_band6": (
        "fingerprint_version",
        "text_band6",
        "token_count",
    ),
    "idx_question_fingerprints_text_band7": (
        "fingerprint_version",
        "text_band7",
        "token_count",
    ),
}


def _database_path(engine: Engine) -> Path | None:
    database = engine.url.database
    if not database or database == ":memory:":
        return None
    return Path(database).resolve()


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def schema_version(engine: Engine) -> int:
    with engine.connect() as connection:
        return int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())


def create_pre_migration_backup(
    engine: Engine,
    *,
    from_version: int,
    to_version: int,
) -> Path | None:
    """Create and verify a consistent SQLite snapshot before a migration."""

    database_path = _database_path(engine)
    if database_path is None or not database_path.exists():
        return None

    backup_dir = SCHEMA_SNAPSHOT_DIR
    backup_dir.mkdir(parents=True, exist_ok=True)
    timestamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path = backup_dir / (
        f"{database_path.stem}.schema-v{from_version}-to-v{to_version}.{timestamp}.db"
    )

    # Reserve a new name exclusively; never open an existing snapshot as target.
    checksum_path = backup_path.with_suffix(backup_path.suffix + '.sha256')
    if checksum_path.exists():
        raise RuntimeError(f'迁移前快照校验文件已存在: {checksum_path}')
    with backup_path.open('xb'):
        pass
    with closing(sqlite3.connect(database_path)) as source, closing(
        sqlite3.connect(backup_path)
    ) as target:
        source.backup(target)
        journal_mode = str(target.execute("PRAGMA journal_mode=DELETE").fetchone()[0])
        if journal_mode.lower() != "delete":
            raise RuntimeError(
                f"迁移前快照无法转换为独立日志模式: {journal_mode}"
            )
        integrity = target.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise RuntimeError(f"迁移前数据库快照校验失败: {integrity}")

    for suffix in ("-wal", "-shm"):
        sidecar = Path(f"{backup_path}{suffix}")
        if suffix == "-wal" and sidecar.exists() and sidecar.stat().st_size:
            raise RuntimeError(f"迁移前快照仍依赖未归档 WAL: {sidecar}")
        sidecar.unlink(missing_ok=True)

    backup_path.chmod(0o600)
    with checksum_path.open('x', encoding='utf-8') as checksum:
        checksum.write(f"{_sha256(backup_path)}  {backup_path.name}\n")
    checksum_path.chmod(0o600)
    return backup_path


def _ensure_tikz_asset_columns(connection) -> dict[str, int]:
    """Add editable TikZ asset columns when an older table lacks them."""

    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    additions = {
        "answer_tikz_assets": "TEXT DEFAULT '[]'",
        "tikz_reference_image_path": "TEXT DEFAULT ''",
        "content_tikz_assets": "TEXT DEFAULT '[]'",
    }
    stats: dict[str, int] = {}
    for column, definition in additions.items():
        added = column not in columns
        if added:
            connection.exec_driver_sql(
                f"ALTER TABLE questions ADD COLUMN {column} {definition}"
            )
        stats[f"added_{column}"] = int(added)
    return stats


def _ensure_figure_layout_columns(connection) -> dict[str, int]:
    """Add the v9 figure layout preferences without rewriting existing rows."""

    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    additions = {
        "figure_size": "VARCHAR(20) NOT NULL DEFAULT 'auto'",
        "figure_align_custom": "INTEGER NOT NULL DEFAULT 0",
    }
    stats: dict[str, int] = {}
    for column, definition in additions.items():
        added = column not in columns
        if added:
            connection.exec_driver_sql(
                f"ALTER TABLE questions ADD COLUMN {column} {definition}"
            )
        stats[f"added_{column}"] = int(added)
    return stats


def _ensure_knowledge_schema(connection) -> dict[str, int]:
    columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("questions")').fetchall()
    }
    stats = {}
    for column, definition in {
        "primary_knowledge_point_id": "VARCHAR(100) DEFAULT ''",
        "knowledge_confirmed": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        added = column not in columns
        if added:
            connection.exec_driver_sql(
                f"ALTER TABLE questions ADD COLUMN {column} {definition}"
            )
        stats[f"added_{column}"] = int(added)
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS question_knowledge_points (
            id INTEGER PRIMARY KEY,
            question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
            point_id VARCHAR(100) NOT NULL,
            is_primary INTEGER NOT NULL DEFAULT 0,
            CONSTRAINT uq_question_knowledge_point UNIQUE (question_id, point_id)
        )
        """
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_knowledge_points_question "
        "ON question_knowledge_points (question_id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_knowledge_points_point "
        "ON question_knowledge_points (point_id)"
    )
    return stats


def _ensure_labeling_schema(connection) -> dict[str, int]:
    """Create versioned K12 and Shanghai annotation storage."""

    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS k12_nodes (
            id VARCHAR(160) PRIMARY KEY,
            source_id VARCHAR(120) NOT NULL,
            graph_version VARCHAR(100) NOT NULL,
            node_type VARCHAR(30) NOT NULL,
            name VARCHAR(255) NOT NULL,
            grade VARCHAR(40) NOT NULL DEFAULT '',
            properties_json TEXT NOT NULL DEFAULT '{}',
            imported_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_k12_node_graph_version UNIQUE (source_id, graph_version)
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS k12_edges (
            id INTEGER PRIMARY KEY,
            source_id VARCHAR(160) NOT NULL,
            target_id VARCHAR(160) NOT NULL,
            relation VARCHAR(50) NOT NULL,
            graph_version VARCHAR(100) NOT NULL,
            properties_json TEXT NOT NULL DEFAULT '{}',
            CONSTRAINT uq_k12_edge_version UNIQUE (source_id, target_id, relation, graph_version)
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS shanghai_curriculum_nodes (
            id VARCHAR(160) PRIMARY KEY,
            source_version VARCHAR(100) NOT NULL,
            grade VARCHAR(40) NOT NULL,
            volume VARCHAR(20) NOT NULL DEFAULT '',
            node_type VARCHAR(20) NOT NULL,
            title VARCHAR(255) NOT NULL,
            parent_id VARCHAR(160) NOT NULL DEFAULT '',
            ordinal INTEGER NOT NULL DEFAULT 0,
            CONSTRAINT uq_shanghai_curriculum_node_version UNIQUE (id, source_version)
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS annotation_batches (
            id VARCHAR(128) PRIMARY KEY,
            target VARCHAR(40) NOT NULL DEFAULT 'k12_and_shanghai',
            status VARCHAR(30) NOT NULL DEFAULT 'proposed',
            graph_version VARCHAR(100) NOT NULL DEFAULT '',
            curriculum_version VARCHAR(100) NOT NULL DEFAULT '',
            prompt_version VARCHAR(100) NOT NULL DEFAULT '',
            model_config_json TEXT NOT NULL DEFAULT '{}',
            stats_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at DATETIME
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS label_catalog_versions (
            id INTEGER PRIMARY KEY,
            catalog_kind VARCHAR(40) NOT NULL,
            version VARCHAR(100) NOT NULL,
            item_count INTEGER NOT NULL DEFAULT 0,
            relation_count INTEGER NOT NULL DEFAULT 0,
            details_json TEXT NOT NULL DEFAULT '{}',
            imported_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_label_catalog_version UNIQUE (catalog_kind, version)
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS question_k12_labels (
            id INTEGER PRIMARY KEY,
            question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
            node_id VARCHAR(160) NOT NULL REFERENCES k12_nodes(id) ON DELETE RESTRICT,
            label_role VARCHAR(40) NOT NULL,
            batch_id VARCHAR(128) NOT NULL REFERENCES annotation_batches(id) ON DELETE CASCADE,
            status VARCHAR(30) NOT NULL DEFAULT 'proposed',
            confidence FLOAT NOT NULL DEFAULT 0,
            evidence_json TEXT NOT NULL DEFAULT '[]',
            model_votes_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_at DATETIME,
            CONSTRAINT uq_question_k12_label_batch UNIQUE (question_id, node_id, label_role, batch_id)
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS question_shanghai_placements (
            id INTEGER PRIMARY KEY,
            question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
            curriculum_node_id VARCHAR(160) NOT NULL REFERENCES shanghai_curriculum_nodes(id) ON DELETE RESTRICT,
            batch_id VARCHAR(128) NOT NULL REFERENCES annotation_batches(id) ON DELETE CASCADE,
            is_primary INTEGER NOT NULL DEFAULT 1,
            status VARCHAR(30) NOT NULL DEFAULT 'proposed',
            confidence FLOAT NOT NULL DEFAULT 0,
            evidence_json TEXT NOT NULL DEFAULT '[]',
            model_votes_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            reviewed_at DATETIME,
            CONSTRAINT uq_question_shanghai_placement_batch UNIQUE (question_id, curriculum_node_id, batch_id)
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS annotation_review_events (
            id INTEGER PRIMARY KEY,
            batch_id VARCHAR(128) NOT NULL REFERENCES annotation_batches(id) ON DELETE CASCADE,
            question_id INTEGER NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
            action VARCHAR(40) NOT NULL,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    indexes = (
        "CREATE INDEX IF NOT EXISTS idx_k12_nodes_type ON k12_nodes (node_type, grade, name)",
        "CREATE INDEX IF NOT EXISTS idx_k12_edges_source ON k12_edges (source_id, relation)",
        "CREATE INDEX IF NOT EXISTS idx_k12_edges_target ON k12_edges (target_id, relation)",
        "CREATE INDEX IF NOT EXISTS idx_shanghai_curriculum_lookup ON shanghai_curriculum_nodes (grade, node_type, parent_id, ordinal)",
        "CREATE INDEX IF NOT EXISTS idx_shanghai_curriculum_parent ON shanghai_curriculum_nodes (parent_id, ordinal)",
        "CREATE INDEX IF NOT EXISTS idx_annotation_batches_status ON annotation_batches (status, created_at)",
        "CREATE INDEX IF NOT EXISTS idx_question_k12_labels_current ON question_k12_labels (question_id, status, label_role)",
        "CREATE INDEX IF NOT EXISTS idx_question_k12_labels_node ON question_k12_labels (node_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_question_shanghai_current ON question_shanghai_placements (question_id, status, is_primary)",
        "CREATE INDEX IF NOT EXISTS idx_question_shanghai_node ON question_shanghai_placements (curriculum_node_id, status)",
        "CREATE INDEX IF NOT EXISTS idx_annotation_review_events_batch ON annotation_review_events (batch_id, created_at)",
    )
    for statement in indexes:
        connection.exec_driver_sql(statement)
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_label_catalog_kind_imported "
        "ON label_catalog_versions (catalog_kind, imported_at)"
    )
    _validate_labeling_schema(connection)
    return {"added_labeling_tables": 8}


def _validate_labeling_schema(connection) -> None:
    required_columns = {
        "k12_nodes": {"id", "source_id", "graph_version", "node_type", "name", "grade", "properties_json"},
        "k12_edges": {"source_id", "target_id", "relation", "graph_version", "properties_json"},
        "shanghai_curriculum_nodes": {"id", "source_version", "grade", "volume", "node_type", "title", "parent_id", "ordinal"},
        "label_catalog_versions": {"id", "catalog_kind", "version", "item_count", "relation_count", "details_json", "imported_at"},
        "annotation_batches": {"id", "target", "status", "graph_version", "curriculum_version", "prompt_version", "model_config_json", "stats_json", "created_at", "completed_at"},
        "question_k12_labels": {"id", "question_id", "node_id", "label_role", "batch_id", "status", "confidence", "evidence_json", "model_votes_json", "created_at", "reviewed_at"},
        "question_shanghai_placements": {"id", "question_id", "curriculum_node_id", "batch_id", "is_primary", "status", "confidence", "evidence_json", "model_votes_json", "created_at", "reviewed_at"},
        "annotation_review_events": {"id", "batch_id", "question_id", "action", "payload_json", "created_at"},
    }
    for table_name, expected_columns in required_columns.items():
        columns = {
            row[1]
            for row in connection.exec_driver_sql(
                f'PRAGMA table_info("{table_name}")'
            ).fetchall()
        }
        if not expected_columns.issubset(columns):
            missing = ", ".join(sorted(expected_columns - columns))
            raise RuntimeError(f"数据库表 {table_name} 缺少标注字段: {missing}")


def _ensure_formula_error_ignore_column(connection) -> dict[str, int]:
    """Add the durable per-question formula-error dismissal flag."""

    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    added = "formula_error_ignored" not in columns
    if added:
        connection.exec_driver_sql(
            "ALTER TABLE questions ADD COLUMN "
            "formula_error_ignored INTEGER NOT NULL DEFAULT 0"
        )
    return {"added_formula_error_ignore_column": int(added)}


def _ensure_question_favorite_column(connection) -> dict[str, int]:
    """Add the durable module-two favorite flag."""

    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    added = "is_favorite" not in columns
    if added:
        connection.exec_driver_sql(
            "ALTER TABLE questions ADD COLUMN is_favorite INTEGER NOT NULL DEFAULT 0"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS ix_questions_is_favorite ON questions (is_favorite)"
    )
    return {"added_question_favorite_column": int(added)}


def _ensure_question_source_file_column(connection) -> dict[str, int]:
    """Add the original import file name as the second question source."""

    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    added = "source_file" not in columns
    if added:
        connection.exec_driver_sql(
            "ALTER TABLE questions ADD COLUMN source_file VARCHAR(255) NOT NULL DEFAULT ''"
        )
    return {"added_question_source_file_column": int(added)}


def _validate_question_source_file_schema(connection) -> None:
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    if "source_file" not in columns:
        raise RuntimeError("questions 缺少题目文件来源字段 source_file")


def _validate_question_favorite_schema(connection) -> None:
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    if "is_favorite" not in columns:
        raise RuntimeError("questions 缺少收藏字段 is_favorite")


def _validate_formula_error_ignore_schema(connection) -> None:
    """Fail closed if the dismissal flag is missing or contains invalid data."""

    table_info = connection.exec_driver_sql(
        'PRAGMA table_info("questions")'
    ).fetchall()
    info_by_name = {row[1]: row for row in table_info}
    column_info = info_by_name.get("formula_error_ignored")
    if column_info is None:
        raise RuntimeError(
            "数据库表 questions 缺少核心字段: formula_error_ignored"
        )
    if int(column_info[3]) != 1 or str(column_info[4]).strip("'\"") != "0":
        raise RuntimeError("questions.formula_error_ignored 结构异常")
    invalid_count = int(
        connection.exec_driver_sql(
            "SELECT COUNT(*) FROM questions "
            "WHERE formula_error_ignored NOT IN (0, 1)"
        ).scalar_one()
    )
    if invalid_count:
        raise RuntimeError(
            "questions.formula_error_ignored 包含无效值"
        )


def _ensure_format_review_schema(connection) -> dict[str, int]:
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    added_column = "format_reviewed_hash" not in columns
    if added_column:
        connection.exec_driver_sql(
            "ALTER TABLE questions ADD COLUMN "
            "format_reviewed_hash VARCHAR(64) NOT NULL DEFAULT ''"
        )
    question_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    added_revision_column = "format_revision_hash" not in question_columns
    if added_revision_column:
        connection.exec_driver_sql(
            "ALTER TABLE questions ADD COLUMN "
            "format_revision_hash VARCHAR(64) NOT NULL DEFAULT ''"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_questions_format_revision_hash "
        "ON questions (format_revision_hash)"
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS question_format_index (
            question_id INTEGER NOT NULL PRIMARY KEY
                REFERENCES questions(id) ON DELETE CASCADE,
            revision VARCHAR(64) NOT NULL DEFAULT '',
            checker_version INTEGER NOT NULL DEFAULT 0,
            issue_mask INTEGER NOT NULL DEFAULT 0,
            asset_count INTEGER NOT NULL DEFAULT 0,
            report_json TEXT NOT NULL DEFAULT '{}',
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    index_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("question_format_index")'
        ).fetchall()
    }
    added_checker_version_column = "checker_version" not in index_columns
    if added_checker_version_column:
        connection.exec_driver_sql(
            "ALTER TABLE question_format_index ADD COLUMN "
            "checker_version INTEGER NOT NULL DEFAULT 0"
        )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_format_index_mask "
        "ON question_format_index (issue_mask, question_id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_format_index_assets "
        "ON question_format_index (asset_count, question_id)"
    )
    return {
        "added_format_review_hash": int(added_column),
        "added_format_revision_hash": int(added_revision_column),
        "added_format_checker_version": int(added_checker_version_column),
    }


def _validate_format_review_schema(connection) -> None:
    columns = {
        row[1]: row
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("questions")'
        ).fetchall()
    }
    reviewed = columns.get("format_reviewed_hash")
    revision = columns.get("format_revision_hash")
    if reviewed is None or revision is None or int(reviewed[3]) != 1 or int(revision[3]) != 1:
        raise RuntimeError("数据库表 questions 缺少格式筛选状态字段")
    tables = {
        row[0]
        for row in connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "question_format_index" not in tables:
        raise RuntimeError("数据库缺少可重建的 question_format_index 表")
    index_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("question_format_index")'
        ).fetchall()
    }
    required = {
        "question_id", "revision", "checker_version", "issue_mask",
        "asset_count", "report_json", "updated_at"
    }
    if not required.issubset(index_columns):
        raise RuntimeError("数据库表 question_format_index 结构异常")
    indexes = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA index_list("question_format_index")'
        ).fetchall()
    }
    expected_indexes = {
        "idx_question_format_index_mask": ("issue_mask", "question_id"),
        "idx_question_format_index_assets": ("asset_count", "question_id"),
    }
    if not set(expected_indexes).issubset(indexes):
        raise RuntimeError("数据库表 question_format_index 缺少筛选索引")
    for index_name, expected_columns in expected_indexes.items():
        actual_columns = tuple(
            row[2]
            for row in connection.exec_driver_sql(
                f'PRAGMA index_info("{index_name}")'
            ).fetchall()
        )
        if actual_columns != expected_columns:
            raise RuntimeError(
                f"数据库索引 {index_name} 结构异常"
            )


def _validate_figure_layout_schema(connection) -> None:
    """Fail closed when a v9 database lacks either layout preference."""

    table_info = connection.exec_driver_sql(
        'PRAGMA table_info("questions")'
    ).fetchall()
    info_by_name = {row[1]: row for row in table_info}
    column_info = info_by_name.get("figure_size")
    if column_info is None:
        raise RuntimeError("数据库表 questions 缺少核心字段: figure_size")
    if int(column_info[3]) != 1 or str(column_info[4]).strip("'\"") != "auto":
        raise RuntimeError("questions.figure_size 结构异常")
    invalid_count = int(
        connection.exec_driver_sql(
            "SELECT COUNT(*) FROM questions "
            "WHERE figure_size NOT IN ('auto', 'small', 'medium', 'large')"
        ).scalar_one()
    )
    if invalid_count:
        raise RuntimeError("questions.figure_size 包含无效值")
    custom_info = info_by_name.get("figure_align_custom")
    if custom_info is None:
        raise RuntimeError(
            "数据库表 questions 缺少核心字段: figure_align_custom"
        )
    if int(custom_info[3]) != 1 or str(custom_info[4]).strip("'\"") != "0":
        raise RuntimeError("questions.figure_align_custom 结构异常")
    invalid_custom_count = int(
        connection.exec_driver_sql(
            "SELECT COUNT(*) FROM questions WHERE figure_align_custom NOT IN (0, 1)"
        ).scalar_one()
    )
    if invalid_custom_count:
        raise RuntimeError("questions.figure_align_custom 包含无效值")


def _validate_question_fingerprint_schema(
    connection,
    *,
    expected_columns: set[str] | None = None,
    expected_indexes: dict[str, tuple[str, ...]] | None = None,
) -> None:
    """Fail closed when a versioned fingerprint table is structurally damaged."""

    expected_columns = (
        QUESTION_FINGERPRINT_COLUMNS
        if expected_columns is None
        else expected_columns
    )
    expected_indexes = (
        QUESTION_FINGERPRINT_INDEXES
        if expected_indexes is None
        else expected_indexes
    )

    table_names = {
        row[0]
        for row in connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    if "question_fingerprints" not in table_names:
        raise RuntimeError(
            "数据库结构不完整，缺少必要数据表: question_fingerprints"
        )

    table_info = connection.exec_driver_sql(
        'PRAGMA table_info("question_fingerprints")'
    ).fetchall()
    columns = {row[1] for row in table_info}
    missing_columns = expected_columns - columns
    if missing_columns:
        raise RuntimeError(
            "数据库表 question_fingerprints 缺少核心字段: "
            + ", ".join(sorted(missing_columns))
        )
    unexpected_columns = columns - expected_columns
    if unexpected_columns:
        raise RuntimeError(
            "数据库表 question_fingerprints 包含与版本不符的字段: "
            + ", ".join(sorted(unexpected_columns))
        )

    primary_key = [
        row[1]
        for row in sorted(table_info, key=lambda item: item[5])
        if row[5]
    ]
    if primary_key != ["question_id", "fingerprint_version"]:
        raise RuntimeError("question_fingerprints 复合主键结构异常")

    foreign_keys = connection.exec_driver_sql(
        'PRAGMA foreign_key_list("question_fingerprints")'
    ).fetchall()
    has_question_cascade = any(
        row[2] == "questions"
        and row[3] == "question_id"
        and row[4] == "id"
        and str(row[6]).upper() == "CASCADE"
        for row in foreign_keys
    )
    if not has_question_cascade:
        raise RuntimeError("question_fingerprints 缺少 questions 级联删除外键")

    index_rows = {
        row[1]: row
        for row in connection.exec_driver_sql(
            'PRAGMA index_list("question_fingerprints")'
        ).fetchall()
    }
    missing_indexes = set(expected_indexes) - set(index_rows)
    if missing_indexes:
        raise RuntimeError(
            "question_fingerprints 缺少查重索引: "
            + ", ".join(sorted(missing_indexes))
        )
    managed_indexes = {
        name
        for name in index_rows
        if name.startswith("idx_question_fingerprints_")
    }
    unexpected_indexes = managed_indexes - set(expected_indexes)
    if unexpected_indexes:
        raise RuntimeError(
            "question_fingerprints 包含与版本不符的查重索引: "
            + ", ".join(sorted(unexpected_indexes))
        )
    for index_name, expected_columns in expected_indexes.items():
        actual_columns = tuple(
            row[2]
            for row in connection.exec_driver_sql(
                f'PRAGMA index_info("{index_name}")'
            ).fetchall()
        )
        if actual_columns != expected_columns:
            raise RuntimeError(f"question_fingerprints 索引结构异常: {index_name}")
        index_row = index_rows[index_name]
        if int(index_row[2]) != 0:
            raise RuntimeError(
                f"question_fingerprints 查重索引不得设为唯一: {index_name}"
            )
        if len(index_row) < 5 or int(index_row[4]) != 0:
            raise RuntimeError(
                f"question_fingerprints 查重索引不得设为部分索引: {index_name}"
            )


def _ensure_question_fingerprint_table(connection) -> int:
    """Create the rebuildable fingerprint table with current lookup indexes."""

    table_exists = bool(
        connection.exec_driver_sql(
            "SELECT 1 FROM sqlite_master "
            "WHERE type='table' AND name='question_fingerprints'"
        ).first()
    )
    if not table_exists:
        connection.exec_driver_sql(
            """
            CREATE TABLE question_fingerprints (
                question_id INTEGER NOT NULL,
                fingerprint_version INTEGER NOT NULL,
                content_revision_hash VARCHAR(64) NOT NULL DEFAULT '',
                exact_hash VARCHAR(64) NOT NULL DEFAULT '',
                critical_math_hash VARCHAR(64) NOT NULL DEFAULT '',
                answer_hash VARCHAR(64) NOT NULL DEFAULT '',
                simhash_hex VARCHAR(32) NOT NULL DEFAULT '',
                token_count INTEGER NOT NULL DEFAULT 0,
                choice_count INTEGER NOT NULL DEFAULT 0,
                figure_count INTEGER NOT NULL DEFAULT 0,
                visible_image_hashes TEXT NOT NULL DEFAULT '[]',
                tikz_hashes TEXT NOT NULL DEFAULT '[]',
                text_band0 VARCHAR(16) NOT NULL DEFAULT '',
                text_band1 VARCHAR(16) NOT NULL DEFAULT '',
                text_band2 VARCHAR(16) NOT NULL DEFAULT '',
                text_band3 VARCHAR(16) NOT NULL DEFAULT '',
                text_band4 VARCHAR(16) NOT NULL DEFAULT '',
                text_band5 VARCHAR(16) NOT NULL DEFAULT '',
                text_band6 VARCHAR(16) NOT NULL DEFAULT '',
                text_band7 VARCHAR(16) NOT NULL DEFAULT '',
                band0 INTEGER NOT NULL DEFAULT 0,
                band1 INTEGER NOT NULL DEFAULT 0,
                band2 INTEGER NOT NULL DEFAULT 0,
                band3 INTEGER NOT NULL DEFAULT 0,
                band4 INTEGER NOT NULL DEFAULT 0,
                band5 INTEGER NOT NULL DEFAULT 0,
                band6 INTEGER NOT NULL DEFAULT 0,
                band7 INTEGER NOT NULL DEFAULT 0,
                status VARCHAR(20) NOT NULL DEFAULT 'pending',
                updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (question_id, fingerprint_version),
                CONSTRAINT fk_question_fingerprints_question
                    FOREIGN KEY(question_id) REFERENCES questions(id) ON DELETE CASCADE
            )
            """
        )
        for index_name, columns in QUESTION_FINGERPRINT_INDEXES.items():
            connection.exec_driver_sql(
                f"CREATE INDEX {index_name} ON question_fingerprints "
                f"({', '.join(columns)})"
            )

    _validate_question_fingerprint_schema(connection)
    return int(not table_exists)


def _ensure_student_schema(connection) -> dict[str, int]:
    tables = {
        "students": """CREATE TABLE IF NOT EXISTS students (
            id INTEGER PRIMARY KEY, name VARCHAR(100) NOT NULL, grade VARCHAR(50) NOT NULL DEFAULT '',
            class_name VARCHAR(100) NOT NULL DEFAULT '', practice_level INTEGER,
            bkt_excluded BOOLEAN NOT NULL DEFAULT 0,
            contact VARCHAR(200) NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '', weak_point_ids_json TEXT NOT NULL DEFAULT '[]',
            extra_json TEXT NOT NULL DEFAULT '{}', created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
        "student_import_batches": """CREATE TABLE IF NOT EXISTS student_import_batches (
            id INTEGER PRIMARY KEY, filename VARCHAR(255) NOT NULL DEFAULT '', record_count INTEGER NOT NULL DEFAULT 0,
            imported_count INTEGER NOT NULL DEFAULT 0, skipped_count INTEGER NOT NULL DEFAULT 0,
            raw_json TEXT NOT NULL DEFAULT '[]', created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
        "student_submissions": """CREATE TABLE IF NOT EXISTS student_submissions (
            id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            import_batch_id INTEGER REFERENCES student_import_batches(id) ON DELETE SET NULL,
            date VARCHAR(32) NOT NULL DEFAULT '', bank_id VARCHAR(200) NOT NULL DEFAULT '', bank_name VARCHAR(255) NOT NULL DEFAULT '',
            doc_id VARCHAR(255) NOT NULL DEFAULT '', score VARCHAR(50) NOT NULL DEFAULT '', duration_sec INTEGER NOT NULL DEFAULT 0,
            raw_json TEXT NOT NULL DEFAULT '{}', created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_student_submission_identity UNIQUE (student_id, date, bank_id, doc_id))""",
        "student_wrong_entries": """CREATE TABLE IF NOT EXISTS student_wrong_entries (
            id INTEGER PRIMARY KEY, submission_id INTEGER NOT NULL REFERENCES student_submissions(id) ON DELETE CASCADE,
            original_number VARCHAR(50) NOT NULL DEFAULT '', question_id INTEGER REFERENCES questions(id) ON DELETE SET NULL,
            question_text TEXT NOT NULL DEFAULT '', options_json TEXT NOT NULL DEFAULT '[]', answer TEXT NOT NULL DEFAULT '',
            explanation TEXT NOT NULL DEFAULT '', tags_json TEXT NOT NULL DEFAULT '[]', difficulty VARCHAR(50) NOT NULL DEFAULT '',
            wrong_count INTEGER NOT NULL DEFAULT 1, first_wrong_rate INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
        "student_practice_drafts": """CREATE TABLE IF NOT EXISTS student_practice_drafts (
            id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            title VARCHAR(255) NOT NULL DEFAULT '', config_json TEXT NOT NULL DEFAULT '{}', question_ids_json TEXT NOT NULL DEFAULT '[]',
            practice_date VARCHAR(32) NOT NULL DEFAULT '', version INTEGER NOT NULL DEFAULT 1,
            status VARCHAR(30) NOT NULL DEFAULT 'draft', created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)""",
    }
    for name, ddl in tables.items():
        connection.exec_driver_sql(ddl)
    student_columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("students")').fetchall()
    }
    if "practice_level" not in student_columns:
        connection.exec_driver_sql('ALTER TABLE students ADD COLUMN "practice_level" INTEGER')
    draft_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(student_practice_drafts)").fetchall()}
    if "practice_date" not in draft_columns:
        connection.exec_driver_sql("ALTER TABLE student_practice_drafts ADD COLUMN practice_date VARCHAR(32) NOT NULL DEFAULT ''")
    if "version" not in draft_columns:
        connection.exec_driver_sql("ALTER TABLE student_practice_drafts ADD COLUMN version INTEGER NOT NULL DEFAULT 1")
    for name in ("student_submissions", "student_practice_drafts"):
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS idx_{name}_student_id ON {name} (student_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_student_wrong_entries_submission_id ON student_wrong_entries (submission_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_student_wrong_entries_question_id ON student_wrong_entries (question_id)")
    return {"added_student_tables": len(tables), "added_student_practice_level": int("practice_level" not in student_columns)}


def _ensure_student_practice_level_column(connection) -> dict[str, int]:
    columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("students")').fetchall()
    }
    if "practice_level" in columns:
        return {"added_student_practice_level": 0}
    connection.exec_driver_sql('ALTER TABLE students ADD COLUMN "practice_level" INTEGER')
    return {"added_student_practice_level": 1}


def _ensure_student_bkt_excluded_column(connection) -> dict[str, int]:
    """Add the teacher's per-student opt-out from daily BKT packages."""
    columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("students")').fetchall()
    }
    if "bkt_excluded" in columns:
        return {"added_student_bkt_excluded": 0}
    connection.exec_driver_sql(
        'ALTER TABLE students ADD COLUMN "bkt_excluded" BOOLEAN NOT NULL DEFAULT 0'
    )
    return {"added_student_bkt_excluded": 1}


def _ensure_student_progress_kind_column(connection) -> dict[str, int]:
    """Separate the teacher progress grid from the student learning grid."""
    columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("student_progress_tables")').fetchall()
    }
    if "kind" in columns:
        return {"added_student_progress_kind": 0}
    connection.exec_driver_sql(
        'ALTER TABLE student_progress_tables ADD COLUMN "kind" VARCHAR(32) NOT NULL DEFAULT \'progress\''
    )
    return {"added_student_progress_kind": 1}


def _ensure_student_workflow_schema(connection) -> dict[str, int]:
    """Create normalized records for the student practice workflow.

    The older JSON columns remain the recovery/compatibility representation.
    These tables are the queryable source for review, assignment and analytics.
    """

    tables = {
        "student_weak_points": """CREATE TABLE IF NOT EXISTS student_weak_points (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            original_tag VARCHAR(255) NOT NULL DEFAULT '',
            point_id VARCHAR(100) NOT NULL DEFAULT '',
            point_path TEXT NOT NULL DEFAULT '',
            source_system VARCHAR(30) NOT NULL DEFAULT 'outline',
            k12_node_id VARCHAR(160) NOT NULL DEFAULT '',
            source VARCHAR(40) NOT NULL DEFAULT 'imported',
            status VARCHAR(30) NOT NULL DEFAULT 'pending',
            confidence REAL NOT NULL DEFAULT 0,
            notes TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "student_practice_configs": """CREATE TABLE IF NOT EXISTS student_practice_configs (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
            config_json TEXT NOT NULL DEFAULT '{}',
            version INTEGER NOT NULL DEFAULT 1,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "student_k12_practice_configs": """CREATE TABLE IF NOT EXISTS student_k12_practice_configs (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
            config_json TEXT NOT NULL DEFAULT '{}',
            version INTEGER NOT NULL DEFAULT 1,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "practice_draft_items": """CREATE TABLE IF NOT EXISTS practice_draft_items (
            id INTEGER PRIMARY KEY,
            draft_id INTEGER NOT NULL REFERENCES student_practice_drafts(id) ON DELETE CASCADE,
            question_id INTEGER REFERENCES questions(id) ON DELETE SET NULL,
            order_index INTEGER NOT NULL DEFAULT 0,
            selection_source VARCHAR(30) NOT NULL DEFAULT 'auto',
            replacement_of_question_id INTEGER,
            snapshot_json TEXT NOT NULL DEFAULT '{}',
            item_status VARCHAR(30) NOT NULL DEFAULT 'active',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )""",
        "game_package_assignments": """CREATE TABLE IF NOT EXISTS game_package_assignments (
            id INTEGER PRIMARY KEY,
            package_id INTEGER NOT NULL REFERENCES game_packages(id) ON DELETE CASCADE,
            student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
            student_name_snapshot VARCHAR(100) NOT NULL DEFAULT '',
            draft_id INTEGER REFERENCES student_practice_drafts(id) ON DELETE SET NULL,
            config_version INTEGER NOT NULL DEFAULT 1,
            question_ids_json TEXT NOT NULL DEFAULT '[]',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_game_package_student UNIQUE (package_id, student_id, student_name_snapshot)
        )""",
        "game_attempts": """CREATE TABLE IF NOT EXISTS game_attempts (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
            package_id INTEGER NOT NULL REFERENCES game_packages(id) ON DELETE CASCADE,
            student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
            question_id INTEGER,
            question_index INTEGER NOT NULL DEFAULT 0,
            phase VARCHAR(20) NOT NULL DEFAULT 'initial',
            review_round INTEGER NOT NULL DEFAULT 0,
            choice VARCHAR(20) NOT NULL DEFAULT '',
            display_choice VARCHAR(20),
            question_instance_id VARCHAR(120),
            correct INTEGER NOT NULL DEFAULT 0,
            client_id VARCHAR(120) NOT NULL DEFAULT '',
            answered_at_ms INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_game_attempt_client UNIQUE (session_id, client_id)
        )""",
    }
    for name, ddl in tables.items():
        connection.exec_driver_sql(ddl)
    weak_columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(student_weak_points)").fetchall()}
    if "source_system" not in weak_columns:
        connection.exec_driver_sql("ALTER TABLE student_weak_points ADD COLUMN source_system VARCHAR(30) NOT NULL DEFAULT 'outline'")
    if "k12_node_id" not in weak_columns:
        connection.exec_driver_sql("ALTER TABLE student_weak_points ADD COLUMN k12_node_id VARCHAR(160) NOT NULL DEFAULT ''")
    indexes = {
        "idx_student_weak_points_student": "student_weak_points (student_id, status)",
        "idx_student_weak_points_k12": "student_weak_points (student_id, source_system, k12_node_id, status)",
        "idx_practice_draft_items_draft": "practice_draft_items (draft_id, order_index)",
        "idx_game_package_assignments_package": "game_package_assignments (package_id)",
        "idx_game_package_assignments_student": "game_package_assignments (student_id)",
        "idx_game_attempts_session": "game_attempts (session_id, question_index)",
        "idx_game_attempts_student": "game_attempts (student_id, answered_at_ms)",
    }
    for name, expression in indexes.items():
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {name} ON {expression}")
    return {"added_student_workflow_tables": len(tables)}


def _ensure_student_progress_schema(connection) -> dict[str, int]:
    """Create teacher-maintained progress stores."""

    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS student_progress_tables (
            id INTEGER PRIMARY KEY,
            columns_json TEXT NOT NULL DEFAULT '[]',
            rows_json TEXT NOT NULL DEFAULT '[]',
            version INTEGER NOT NULL DEFAULT 1,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS student_detailed_progress (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
            lessons_json TEXT NOT NULL DEFAULT '[]',
            version INTEGER NOT NULL DEFAULT 1,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_student_detailed_progress_student "
        "ON student_detailed_progress (student_id)"
    )
    return {"added_student_progress_tables": 1, "added_student_detailed_progress": 1}


def _ensure_bkt_schema(connection) -> dict[str, int]:
    tables = {
        "bkt_attempt_events": """CREATE TABLE IF NOT EXISTS bkt_attempt_events (
            id INTEGER PRIMARY KEY,
            source_table VARCHAR(80) NOT NULL,
            source_attempt_id VARCHAR(120) NOT NULL,
            student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
            question_id INTEGER NOT NULL,
            skill_id VARCHAR(160) NOT NULL,
            graph_version VARCHAR(100) NOT NULL DEFAULT '',
            correct BOOLEAN NOT NULL,
            answered_at_ms INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_bkt_attempt_source UNIQUE (source_table, source_attempt_id)
        )""",
        "bkt_mastery_states": """CREATE TABLE IF NOT EXISTS bkt_mastery_states (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            skill_id VARCHAR(160) NOT NULL,
            graph_version VARCHAR(100) NOT NULL DEFAULT '',
            model_version VARCHAR(80) NOT NULL,
            mastery_probability FLOAT NOT NULL DEFAULT 0.3,
            direct_mastery_probability FLOAT NOT NULL DEFAULT 0.3,
            direct_attempt_count INTEGER NOT NULL DEFAULT 0,
            direct_correct_count INTEGER NOT NULL DEFAULT 0,
            state_kind VARCHAR(20) NOT NULL DEFAULT 'direct',
            attempt_count INTEGER NOT NULL DEFAULT 0,
            correct_count INTEGER NOT NULL DEFAULT 0,
            last_answered_at_ms INTEGER NOT NULL DEFAULT 0,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_bkt_mastery_scope UNIQUE (student_id, skill_id, graph_version, model_version)
        )""",
        "bkt_inferred_states": """CREATE TABLE IF NOT EXISTS bkt_inferred_states (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            skill_id VARCHAR(160) NOT NULL,
            graph_version VARCHAR(100) NOT NULL DEFAULT '',
            model_version VARCHAR(80) NOT NULL,
            inference_version VARCHAR(40) NOT NULL DEFAULT 'prerequisite-v1',
            inferred_mastery_probability FLOAT NOT NULL DEFAULT 0.3,
            evidence_count INTEGER NOT NULL DEFAULT 0,
            evidence_weight FLOAT NOT NULL DEFAULT 0.0,
            evidence_source VARCHAR(40) NOT NULL DEFAULT 'prerequisite_path',
            relation_path_json TEXT NOT NULL DEFAULT '[]',
            source_skill_ids_json TEXT NOT NULL DEFAULT '[]',
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_bkt_inferred_scope UNIQUE (student_id, skill_id, graph_version, model_version, inference_version)
        )""",
        "bkt_parameters": """CREATE TABLE IF NOT EXISTS bkt_parameters (
            id INTEGER PRIMARY KEY,
            skill_id VARCHAR(160) NOT NULL,
            graph_version VARCHAR(100) NOT NULL DEFAULT '',
            model_version VARCHAR(80) NOT NULL,
            prior FLOAT NOT NULL DEFAULT 0.3,
            learns FLOAT NOT NULL DEFAULT 0.12,
            guesses FLOAT NOT NULL DEFAULT 0.2,
            slips FLOAT NOT NULL DEFAULT 0.1,
            forgets FLOAT NOT NULL DEFAULT 0.0,
            training_source VARCHAR(30) NOT NULL DEFAULT 'shared_default',
            training_students INTEGER NOT NULL DEFAULT 0,
            training_attempts INTEGER NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_bkt_parameter_scope UNIQUE (skill_id, graph_version, model_version)
        )""",
        "bkt_student_skill_settings": """CREATE TABLE IF NOT EXISTS bkt_student_skill_settings (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            skill_id VARCHAR(160) NOT NULL,
            graph_version VARCHAR(100) NOT NULL DEFAULT '',
            out_of_scope BOOLEAN NOT NULL DEFAULT 0,
            confirmed_weak BOOLEAN NOT NULL DEFAULT 0,
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_bkt_student_skill_setting UNIQUE (student_id, skill_id, graph_version)
        )""",
        "bkt_daily_job_runs": """CREATE TABLE IF NOT EXISTS bkt_daily_job_runs (
            id INTEGER PRIMARY KEY,
            job_date VARCHAR(10) NOT NULL UNIQUE,
            status VARCHAR(20) NOT NULL DEFAULT 'running',
            imported_events INTEGER NOT NULL DEFAULT 0,
            states_updated INTEGER NOT NULL DEFAULT 0,
            drafts_created INTEGER NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at DATETIME
        )""",
    }
    for ddl in tables.values():
        connection.exec_driver_sql(ddl)
    mastery_columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("bkt_mastery_states")').fetchall()
    }
    for name, definition in {
        "direct_mastery_probability": "FLOAT NOT NULL DEFAULT 0.3",
        "direct_attempt_count": "INTEGER NOT NULL DEFAULT 0",
        "direct_correct_count": "INTEGER NOT NULL DEFAULT 0",
        "state_kind": "VARCHAR(20) NOT NULL DEFAULT 'direct'",
    }.items():
        if name not in mastery_columns:
            connection.exec_driver_sql(
                f'ALTER TABLE bkt_mastery_states ADD COLUMN "{name}" {definition}'
            )
    connection.exec_driver_sql(
        """UPDATE bkt_mastery_states
        SET direct_mastery_probability = mastery_probability,
            direct_attempt_count = attempt_count,
            direct_correct_count = correct_count,
            state_kind = 'direct'"""
    )
    indexes = {
        "idx_bkt_attempt_student_skill_order": "bkt_attempt_events (student_id, skill_id, answered_at_ms, id)",
        "idx_bkt_attempt_skill": "bkt_attempt_events (skill_id, graph_version)",
        "idx_bkt_mastery_student": "bkt_mastery_states (student_id, graph_version, model_version)",
        "idx_bkt_inferred_student": "bkt_inferred_states (student_id, graph_version, model_version)",
        "idx_bkt_parameters_active": "bkt_parameters (graph_version, model_version)",
        "idx_bkt_student_skill_setting_student": "bkt_student_skill_settings (student_id, graph_version, out_of_scope)",
    }
    for name, target in indexes.items():
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {name} ON {target}")
    return {"added_bkt_tables": len(tables)}


def _ensure_bkt_teacher_calibration_schema(connection) -> dict[str, int]:
    """Persist teacher-set BKT mastery anchors and their active lifecycle."""
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("bkt_student_skill_settings")'
        ).fetchall()
    }
    definitions = {
        "calibration_prior": "FLOAT",
        "calibration_started_at_ms": "INTEGER",
        "calibration_attempt_count": "INTEGER NOT NULL DEFAULT 0",
        "calibration_active": "BOOLEAN NOT NULL DEFAULT 0",
        "calibration_source": "VARCHAR(40) NOT NULL DEFAULT ''",
    }
    added = 0
    for name, definition in definitions.items():
        if name in columns:
            continue
        connection.exec_driver_sql(
            f'ALTER TABLE bkt_student_skill_settings ADD COLUMN "{name}" {definition}'
        )
        added += 1
    return {"added_bkt_teacher_calibration_columns": added}


def _ensure_student_lesson_feedback_schema(connection) -> dict[str, int]:
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS student_lesson_feedback (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            lesson_date VARCHAR(10) NOT NULL,
            raw_text TEXT NOT NULL DEFAULT '',
            structured_json TEXT NOT NULL DEFAULT '{}',
            revisions_json TEXT NOT NULL DEFAULT '[]',
            status VARCHAR(20) NOT NULL DEFAULT 'pending',
            error_message TEXT NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_student_feedback_date UNIQUE (student_id, lesson_date)
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_student_lesson_feedback_student_date "
        "ON student_lesson_feedback (student_id, lesson_date DESC)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_student_lesson_feedback_status "
        "ON student_lesson_feedback (status, updated_at)"
    )
    return {"added_student_lesson_feedback": 1}


def _ensure_student_diagnosis_schema(connection) -> dict[str, int]:
    """Create immutable student diagnosis snapshots for report history."""
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS student_diagnosis_snapshots (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            payload_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_student_diagnosis_student_created "
        "ON student_diagnosis_snapshots (student_id, created_at)"
    )
    return {"added_student_diagnosis_snapshots": 1}


def _ensure_student_exam_paper_schema(connection) -> dict[str, int]:
    """Create the dated recent-exam archive for module-five student profiles."""
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS student_exam_papers (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            title VARCHAR(200) NOT NULL DEFAULT '近期试卷',
            subject VARCHAR(50) NOT NULL DEFAULT '数学',
            notes TEXT NOT NULL DEFAULT '',
            exam_date VARCHAR(10) NOT NULL DEFAULT '',
            exam_time VARCHAR(5) NOT NULL DEFAULT '',
            exam_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            source_filename VARCHAR(255) NOT NULL DEFAULT '',
            pages_json TEXT NOT NULL DEFAULT '[]',
            file_size INTEGER NOT NULL DEFAULT 0,
            page_count INTEGER NOT NULL DEFAULT 0,
            status VARCHAR(20) NOT NULL DEFAULT 'analyzing',
            stage VARCHAR(50) NOT NULL DEFAULT 'queued',
            error_message TEXT NOT NULL DEFAULT '',
            report_json TEXT NOT NULL DEFAULT '{}',
            result_json TEXT NOT NULL DEFAULT '[]',
            declared_total_score FLOAT,
            declared_student_score FLOAT,
            ai_total_score FLOAT,
            ai_max_score FLOAT,
            total_score FLOAT NOT NULL DEFAULT 0,
            max_score FLOAT NOT NULL DEFAULT 0,
            percentage FLOAT NOT NULL DEFAULT 0,
            question_count INTEGER NOT NULL DEFAULT 0,
            correct_count INTEGER NOT NULL DEFAULT 0,
            remote_analysis_id VARCHAR(64) NOT NULL DEFAULT '',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    columns = {
        row[1]
        for row in connection.exec_driver_sql("PRAGMA table_info(student_exam_papers)").fetchall()
    }
    if "notes" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE student_exam_papers ADD COLUMN notes TEXT NOT NULL DEFAULT ''"
        )
    for column_name, definition in {
        "declared_total_score": "FLOAT",
        "declared_student_score": "FLOAT",
        "ai_total_score": "FLOAT",
        "ai_max_score": "FLOAT",
    }.items():
        if column_name not in columns:
            connection.exec_driver_sql(
                f'ALTER TABLE student_exam_papers ADD COLUMN "{column_name}" {definition}'
            )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_student_exam_papers_student_exam_at "
        "ON student_exam_papers (student_id, exam_at DESC)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_student_exam_papers_status_updated "
        "ON student_exam_papers (status, updated_at)"
    )
    return {"added_student_exam_papers": 1}


def _ensure_cloud_sync_columns(connection) -> dict[str, int]:
    """Add stable cross-install identities and relay bookkeeping."""
    added = 0
    definitions = {
        "students": {
            "student_uuid": "VARCHAR(64) NOT NULL DEFAULT ''",
            "game_code": "VARCHAR(64) NOT NULL DEFAULT ''",
        },
        "game_packages": {
            "assignment_id": "VARCHAR(64) NOT NULL DEFAULT ''",
            "cloud_sync_status": "VARCHAR(30) NOT NULL DEFAULT 'not_configured'",
            "cloud_published_at": "DATETIME",
            "cloud_last_sync_at": "DATETIME",
            "cloud_last_error": "TEXT NOT NULL DEFAULT ''",
        },
        "game_sessions": {
            "student_uuid_snapshot": "VARCHAR(64) NOT NULL DEFAULT ''",
            "cloud_device_id": "VARCHAR(128) NOT NULL DEFAULT ''",
            "cloud_session_token_hash": "VARCHAR(128) NOT NULL DEFAULT ''",
            "cloud_synced_at": "DATETIME",
            "source": "VARCHAR(20) NOT NULL DEFAULT 'local'",
            "cloud_submission_id": "VARCHAR(160) NOT NULL DEFAULT ''",
        },
    }
    for table, columns in definitions.items():
        existing = {row[1] for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")').fetchall()}
        for name, definition in columns.items():
            if name not in existing:
                connection.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}')
                added += 1
    for name, expression in {
        "idx_students_student_uuid": "students (student_uuid)",
        "idx_game_packages_assignment_id": "game_packages (assignment_id)",
        "idx_game_sessions_cloud_submission": "game_sessions (cloud_submission_id)",
    }.items():
        connection.exec_driver_sql(f"CREATE INDEX IF NOT EXISTS {name} ON {expression}")
    connection.exec_driver_sql("UPDATE students SET student_uuid=lower(hex(randomblob(16))) WHERE student_uuid='' OR student_uuid IS NULL")
    connection.exec_driver_sql("UPDATE game_packages SET assignment_id=lower(hex(randomblob(16))) WHERE assignment_id='' OR assignment_id IS NULL")
    legacy_session_uuid_fallbacks = int(
        connection.exec_driver_sql(
            """
            SELECT COUNT(*)
            FROM game_sessions
            WHERE (student_uuid_snapshot = '' OR student_uuid_snapshot IS NULL)
              AND NOT EXISTS (
                  SELECT 1
                  FROM students
                  WHERE students.id = game_sessions.student_id
              )
            """
        ).scalar_one()
    )
    # Some v12 installations contain historical game sessions that were
    # created before a student record was attached, or whose student was later
    # removed.  Keep those sessions addressable with a deterministic legacy
    # identity instead of attempting to write NULL into the v13 NOT NULL
    # snapshot column.
    connection.exec_driver_sql(
        """
        UPDATE game_sessions
        SET student_uuid_snapshot = COALESCE(
            (
                SELECT NULLIF(students.student_uuid, '')
                FROM students
                WHERE students.id = game_sessions.student_id
            ),
            'legacy-session-' || CAST(game_sessions.id AS TEXT)
        )
        WHERE student_uuid_snapshot = '' OR student_uuid_snapshot IS NULL
        """
    )
    return {
        "added_cloud_sync_columns": added,
        "legacy_session_uuid_fallbacks": legacy_session_uuid_fallbacks,
    }


def _validate_student_schema(connection) -> None:
    required = {
        "students", "student_import_batches", "student_submissions",
        "student_wrong_entries", "student_practice_drafts", "student_weak_points",
        "student_practice_configs", "student_progress_tables", "student_detailed_progress", "practice_draft_items", "game_packages", "game_sessions",
        "game_package_assignments", "game_attempts",
        "game_runs", "game_wallets", "game_diamond_transactions",
    }
    actual = {
        row[0] for row in connection.exec_driver_sql(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    }
    missing = required - actual
    if missing:
        raise RuntimeError("数据库结构不完整，缺少学生模块数据表: " + ", ".join(sorted(missing)))


    required_columns = {
        "students": {"student_uuid", "game_code", "practice_level", "bkt_excluded"},
        "game_packages": {"assignment_id", "cloud_sync_status", "cloud_published_at", "cloud_last_sync_at", "cloud_last_error"},
        "game_sessions": {"student_uuid_snapshot", "cloud_device_id", "cloud_session_token_hash", "cloud_synced_at", "source", "cloud_submission_id"},
        "game_attempts": {"run_id"},
        "game_runs": {"pet_asset_id"},
        "fixed_dungeon_runs": {"pet_asset_id"},
    }
    for table, columns in required_columns.items():
        actual_columns = {row[1] for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")').fetchall()}
        missing_columns = columns - actual_columns
        if missing_columns:
            raise RuntimeError(f"table {table} is missing cloud sync columns: {', '.join(sorted(missing_columns))}")


def _ensure_game_schema(connection) -> dict[str, int]:
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_packages (
        id INTEGER PRIMARY KEY, practice_date VARCHAR(32) NOT NULL, package_version INTEGER NOT NULL DEFAULT 1,
        package_json TEXT NOT NULL DEFAULT '{}', is_current INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_sessions (
        id INTEGER PRIMARY KEY, package_id INTEGER NOT NULL REFERENCES game_packages(id) ON DELETE CASCADE,
        student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
        student_name VARCHAR(100) NOT NULL, progress_json TEXT NOT NULL DEFAULT '{}',
        status VARCHAR(30) NOT NULL DEFAULT 'not_started', created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP)""")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_packages_date ON game_packages (practice_date, is_current)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_sessions_package ON game_sessions (package_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_sessions_student ON game_sessions (student_name)")
    columns = {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(game_sessions)").fetchall()}
    if "student_id" not in columns:
        connection.exec_driver_sql("ALTER TABLE game_sessions ADD COLUMN student_id INTEGER REFERENCES students(id) ON DELETE SET NULL")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_sessions_student_id ON game_sessions (student_id)")
    return {"added_game_tables": 2}


def _ensure_game_economy_schema(connection) -> dict[str, int]:
    """Add independent challenge rounds and the non-spendable reward ledger."""

    attempt_columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("game_attempts")').fetchall()
    }
    added_run_id = 0
    if "run_id" not in attempt_columns:
        connection.exec_driver_sql(
            "ALTER TABLE game_attempts ADD COLUMN run_id VARCHAR(120) NOT NULL DEFAULT ''"
        )
        added_run_id = 1
    if "display_choice" not in attempt_columns:
        connection.exec_driver_sql("ALTER TABLE game_attempts ADD COLUMN display_choice VARCHAR(20)")
    if "question_instance_id" not in attempt_columns:
        connection.exec_driver_sql("ALTER TABLE game_attempts ADD COLUMN question_instance_id VARCHAR(120)")
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_attempts_run ON game_attempts (run_id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_attempts_question_instance "
        "ON game_attempts (question_instance_id)"
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS game_runs (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
            run_id VARCHAR(120) NOT NULL,
            run_number INTEGER NOT NULL DEFAULT 1,
            pet_asset_id VARCHAR(100),
            status VARCHAR(20) NOT NULL DEFAULT 'in_progress',
            outcome VARCHAR(20) NOT NULL DEFAULT 'in_progress',
            progress_json TEXT NOT NULL DEFAULT '{}',
            reward_json TEXT NOT NULL DEFAULT '{}',
            started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at DATETIME,
            CONSTRAINT uq_game_run_id UNIQUE (session_id, run_id)
        )"""
    )
    run_columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("game_runs")').fetchall()
    }
    if "pet_asset_id" not in run_columns:
        connection.exec_driver_sql('ALTER TABLE game_runs ADD COLUMN "pet_asset_id" VARCHAR(100)')
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_runs_session ON game_runs (session_id, run_number)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_runs_outcome ON game_runs (outcome, completed_at)"
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS game_wallets (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
            balance INTEGER NOT NULL DEFAULT 0 CHECK (balance >= 0),
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS game_diamond_transactions (
            id INTEGER PRIMARY KEY,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
            run_id VARCHAR(120) NOT NULL,
            assignment_id VARCHAR(64) NOT NULL,
            practice_date VARCHAR(32) NOT NULL,
            amount INTEGER NOT NULL,
            reason VARCHAR(30) NOT NULL,
            idempotency_key VARCHAR(240) NOT NULL UNIQUE,
            details_json TEXT NOT NULL DEFAULT '{}',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    for column in ("student_id", "session_id", "run_id", "assignment_id", "practice_date", "reason", "created_at"):
        connection.exec_driver_sql(
            f"CREATE INDEX IF NOT EXISTS idx_game_diamond_{column} "
            f"ON game_diamond_transactions ({column})"
        )
    return {"added_game_run_id": added_run_id, "added_game_economy_tables": 3}


def _ensure_game_v3_columns(connection) -> dict[str, int]:
    """Add the additive v3 run, chest, attempt, and pity snapshot columns."""
    additions = {
        "game_gacha_states": {
            "draws_since_rare": "INTEGER NOT NULL DEFAULT 0",
        },
        "game_chests": {
            "contract_version": "INTEGER NOT NULL DEFAULT 2",
            "tier": "VARCHAR(20) NOT NULL DEFAULT 'advanced'",
            "energy_threshold": "INTEGER NOT NULL DEFAULT 0",
        },
        "fixed_dungeon_runs": {
            "failure_reason": "VARCHAR(80) NOT NULL DEFAULT ''",
            "contract_version": "INTEGER NOT NULL DEFAULT 2",
            "current_hp": "FLOAT NOT NULL DEFAULT 100",
            "max_hp": "FLOAT NOT NULL DEFAULT 100",
            "damage_cap": "FLOAT NOT NULL DEFAULT 15",
            "chest_energy": "FLOAT NOT NULL DEFAULT 0",
            "chest_tier": "VARCHAR(20) NOT NULL DEFAULT 'none'",
            "last_raw_damage": "FLOAT NOT NULL DEFAULT 0",
            "last_damage": "FLOAT NOT NULL DEFAULT 0",
            "last_armor_damage": "FLOAT NOT NULL DEFAULT 0",
            "last_health_damage": "FLOAT NOT NULL DEFAULT 0",
            "last_armor_overflow_wasted": "FLOAT NOT NULL DEFAULT 0",
            "last_chest_energy_gained": "FLOAT NOT NULL DEFAULT 0",
            "question_batch_size": "INTEGER NOT NULL DEFAULT 20",
            "question_batch_index": "INTEGER NOT NULL DEFAULT 0",
        },
        "fixed_dungeon_attempts": {
            "feedback_json": "TEXT NOT NULL DEFAULT '{}'",
        },
    }
    added = 0
    for table, columns_to_add in additions.items():
        columns = {
            row[1]
            for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")').fetchall()
        }
        for name, definition in columns_to_add.items():
            if name in columns:
                continue
            connection.exec_driver_sql(
                f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}'
            )
            added += 1
    return {"added_game_v3_columns": added}


def _ensure_game_portal_schema(connection) -> dict[str, int]:
    """Create the authoritative coin, asset, and fixed-dungeon schema."""

    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_coin_accounts (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
        coins INTEGER NOT NULL DEFAULT 0 CHECK (coins >= 0),
        stamina_date VARCHAR(32) NOT NULL DEFAULT '',
        stamina_used INTEGER NOT NULL DEFAULT 0 CHECK (stamina_used >= 0),
        revision INTEGER NOT NULL DEFAULT 1,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_coin_transactions (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        amount INTEGER NOT NULL,
        currency VARCHAR(20) NOT NULL DEFAULT 'coins',
        reason VARCHAR(80) NOT NULL,
        reference_id VARCHAR(160) NOT NULL DEFAULT '',
        idempotency_key VARCHAR(240) NOT NULL UNIQUE,
        details_json TEXT NOT NULL DEFAULT '{}',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_assets (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        asset_id VARCHAR(100) NOT NULL,
        kind VARCHAR(20) NOT NULL,
        name VARCHAR(160) NOT NULL,
        power_bonus FLOAT NOT NULL DEFAULT 0,
        equipped BOOLEAN NOT NULL DEFAULT 0,
        slot VARCHAR(30) NOT NULL DEFAULT '',
        level INTEGER NOT NULL DEFAULT 0,
        durability INTEGER NOT NULL DEFAULT 0 CHECK (durability >= 0),
        max_durability INTEGER NOT NULL DEFAULT 0 CHECK (max_durability >= 0),
        hunger_value INTEGER,
        hunger_date VARCHAR(32),
        revision INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_asset_student_asset UNIQUE (student_id, asset_id)
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_gacha_states (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
        banner_id VARCHAR(100) NOT NULL DEFAULT 'starter-banner',
        draw_count INTEGER NOT NULL DEFAULT 0 CHECK (draw_count >= 0),
        armor_fragments INTEGER NOT NULL DEFAULT 0 CHECK (armor_fragments >= 0),
        armor_fragments_by_slot_json TEXT NOT NULL DEFAULT '{}',
        weapon_fragments INTEGER NOT NULL DEFAULT 0 CHECK (weapon_fragments >= 0),
        rare_equipment_fragments INTEGER NOT NULL DEFAULT 0 CHECK (rare_equipment_fragments >= 0),
        rare_pet_fragments INTEGER NOT NULL DEFAULT 0 CHECK (rare_pet_fragments >= 0),
        revision INTEGER NOT NULL DEFAULT 1,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_gacha_draws (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        banner_id VARCHAR(100) NOT NULL,
        config_version INTEGER NOT NULL DEFAULT 1,
        idempotency_key VARCHAR(240) NOT NULL UNIQUE,
        quantity INTEGER NOT NULL CHECK (quantity IN (1, 10)),
        cost INTEGER NOT NULL CHECK (cost >= 0),
        draw_count_before INTEGER NOT NULL,
        draw_count_after INTEGER NOT NULL,
        results_json TEXT NOT NULL DEFAULT '[]',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        cloud_synced_at DATETIME
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_pet_states (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
        cat_food_count INTEGER NOT NULL DEFAULT 0 CHECK (cat_food_count >= 0),
        revision INTEGER NOT NULL DEFAULT 1,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_resource_definitions (
        resource_key VARCHAR(100) PRIMARY KEY,
        display_name VARCHAR(160) NOT NULL,
        unit VARCHAR(30) NOT NULL DEFAULT '个',
        resource_group VARCHAR(40) NOT NULL DEFAULT 'general',
        default_amount INTEGER NOT NULL DEFAULT 0 CHECK (default_amount >= 0),
        daily_limit INTEGER CHECK (daily_limit IS NULL OR daily_limit >= 0),
        editable BOOLEAN NOT NULL DEFAULT 1,
        enabled BOOLEAN NOT NULL DEFAULT 1,
        sort_order INTEGER NOT NULL DEFAULT 0,
        metadata_json TEXT NOT NULL DEFAULT '{}',
        revision INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_resource_balances (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        resource_key VARCHAR(100) NOT NULL REFERENCES game_resource_definitions(resource_key) ON DELETE RESTRICT,
        amount INTEGER NOT NULL DEFAULT 0 CHECK (amount >= 0),
        revision INTEGER NOT NULL DEFAULT 1,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        cloud_synced_at DATETIME,
        CONSTRAINT uq_game_resource_student_key UNIQUE (student_id, resource_key)
    )""")
    builtin_resources = (
        ("coins", "金币", "个", "currency", None, 10),
        ("diamonds", "钻石", "颗", "currency", None, 20),
        ("stamina", "每日体力", "点", "daily", 5, 30),
        ("cat_food", "猫粮", "袋", "consumable", None, 40),
        ("roast_meat", "烤肉", "份", "consumable", None, 41),
        ("armor_fragments", "防具碎片", "片", "material", None, 50),
        ("weapon_fragments", "武器碎片", "片", "material", None, 60),
        ("rare_equipment_fragments", "稀有装备碎片", "片", "material", None, 70),
        ("rare_pet_fragments", "稀有宠物碎片", "片", "material", None, 80),
        ("armor_fragment:head", "头部碎片", "片", "material", None, 101),
        ("armor_fragment:chest", "胸部碎片", "片", "material", None, 102),
        ("armor_fragment:leftHand", "左手碎片", "片", "material", None, 103),
        ("armor_fragment:rightHand", "右手碎片", "片", "material", None, 104),
        ("armor_fragment:leftLeg", "左腿碎片", "片", "material", None, 105),
        ("armor_fragment:rightLeg", "右腿碎片", "片", "material", None, 106),
    )
    for resource_definition in builtin_resources:
        connection.exec_driver_sql(
            """INSERT OR IGNORE INTO game_resource_definitions
               (resource_key, display_name, unit, resource_group, daily_limit, sort_order)
               VALUES (?, ?, ?, ?, ?, ?)""",
            resource_definition,
        )
    for query in (
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'coins', coins, revision FROM game_coin_accounts""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'diamonds', balance, 1 FROM game_wallets""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT a.student_id, 'stamina',
                  MAX(0, 5 - a.stamina_used),
                  a.revision
           FROM game_coin_accounts a JOIN students s ON s.id=a.student_id""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'cat_food', cat_food_count, revision FROM game_pet_states""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'armor_fragments', armor_fragments, revision FROM game_gacha_states""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'weapon_fragments', weapon_fragments, revision FROM game_gacha_states""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'rare_equipment_fragments', rare_equipment_fragments, revision FROM game_gacha_states""",
        """INSERT OR IGNORE INTO game_resource_balances (student_id, resource_key, amount, revision)
           SELECT student_id, 'rare_pet_fragments', rare_pet_fragments, revision FROM game_gacha_states""",
    ):
        connection.exec_driver_sql(query)
    slot_resources = {
        "head": "armor_fragment:head",
        "chest": "armor_fragment:chest",
        "leftHand": "armor_fragment:leftHand",
        "rightHand": "armor_fragment:rightHand",
        "leftLeg": "armor_fragment:leftLeg",
        "rightLeg": "armor_fragment:rightLeg",
    }
    for row in connection.exec_driver_sql(
        "SELECT student_id, armor_fragments_by_slot_json, revision FROM game_gacha_states"
    ).mappings():
        try:
            fragments = json.loads(row["armor_fragments_by_slot_json"] or "{}")
        except (TypeError, ValueError):
            fragments = {}
        if not isinstance(fragments, dict):
            fragments = {}
        for slot, resource_key in slot_resources.items():
            connection.exec_driver_sql(
                """INSERT OR IGNORE INTO game_resource_balances
                   (student_id, resource_key, amount, revision) VALUES (?, ?, ?, ?)""",
                (row["student_id"], resource_key, max(0, int(fragments.get(slot) or 0)), row["revision"]),
            )
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_achievement_states (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
        revision INTEGER NOT NULL DEFAULT 1,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_achievements (
        id INTEGER PRIMARY KEY,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        achievement_id VARCHAR(180) NOT NULL,
        dungeon_id VARCHAR(100) NOT NULL,
        difficulty VARCHAR(20) NOT NULL,
        kind VARCHAR(30) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'claimable',
        reward_coins INTEGER NOT NULL DEFAULT 100,
        source_run_id VARCHAR(120) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        claimed_at DATETIME,
        CONSTRAINT uq_game_achievement_student_id UNIQUE (student_id, achievement_id)
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_chests (
        id INTEGER PRIMARY KEY,
        chest_id VARCHAR(120) NOT NULL UNIQUE,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        source_run_id VARCHAR(120) NOT NULL,
        dungeon_id VARCHAR(100) NOT NULL,
        difficulty VARCHAR(20) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'locked',
        puzzle_json TEXT NOT NULL,
        solution_json TEXT NOT NULL,
        attempt_count INTEGER NOT NULL DEFAULT 0,
        coin_reward INTEGER NOT NULL DEFAULT 100,
        diamond_reward INTEGER NOT NULL DEFAULT 5,
        revision INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        opened_at DATETIME
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_chest_attempts (
        id INTEGER PRIMARY KEY,
        chest_id VARCHAR(120) NOT NULL,
        client_request_id VARCHAR(160) NOT NULL,
        request_fingerprint VARCHAR(64) NOT NULL,
        response_json TEXT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_chest_attempt_request UNIQUE (chest_id, client_request_id)
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS fixed_dungeon_runs (
        id INTEGER PRIMARY KEY,
        run_id VARCHAR(120) NOT NULL UNIQUE,
            student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
            student_name VARCHAR(100) NOT NULL DEFAULT '测试学生',
            pet_asset_id VARCHAR(100),
        dungeon_id VARCHAR(100) NOT NULL,
        node_id VARCHAR(100) NOT NULL,
        assigned_question_ids_json TEXT NOT NULL DEFAULT '[]',
        base_question_count INTEGER NOT NULL DEFAULT 20,
        unused_question_ids_json TEXT NOT NULL DEFAULT '[]',
        question_pool_json TEXT NOT NULL DEFAULT '[]',
        started_date VARCHAR(32) NOT NULL DEFAULT '',
        start_client_id VARCHAR(160) NOT NULL DEFAULT '',
        question_pool_version INTEGER NOT NULL DEFAULT 1,
        actual_power FLOAT NOT NULL DEFAULT 10,
        effective_power FLOAT NOT NULL DEFAULT 10,
        power_cap INTEGER NOT NULL DEFAULT 14,
        enemy_max_hp FLOAT NOT NULL DEFAULT 200,
        enemy_hp FLOAT NOT NULL DEFAULT 200,
        max_lives INTEGER NOT NULL DEFAULT 5,
        lives_remaining INTEGER NOT NULL DEFAULT 5,
        phase VARCHAR(20) NOT NULL DEFAULT 'initial',
        status VARCHAR(30) NOT NULL DEFAULT 'in_progress',
        outcome VARCHAR(30) NOT NULL DEFAULT 'in_progress',
        wrong_question_ids_json TEXT NOT NULL DEFAULT '[]',
        pending_review_ids_json TEXT NOT NULL DEFAULT '[]',
        next_question_offset INTEGER NOT NULL DEFAULT 0,
        reward_json TEXT NOT NULL DEFAULT '{}',
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS fixed_dungeon_attempts (
        id INTEGER PRIMARY KEY,
        run_id VARCHAR(120) NOT NULL,
        student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
        question_id INTEGER NOT NULL,
        phase VARCHAR(20) NOT NULL DEFAULT 'initial',
        choice TEXT NOT NULL DEFAULT '',
        display_choice VARCHAR(20),
        question_instance_id VARCHAR(120),
        correct BOOLEAN NOT NULL DEFAULT 0,
        damage INTEGER NOT NULL DEFAULT 0,
        lives_after INTEGER NOT NULL DEFAULT 5,
        client_id VARCHAR(120) NOT NULL,
        answered_at_ms INTEGER NOT NULL DEFAULT 0,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_fixed_dungeon_attempt_client UNIQUE (run_id, client_id)
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_question_presentations (
        id INTEGER PRIMARY KEY,
        question_instance_id VARCHAR(120) NOT NULL UNIQUE,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        run_id VARCHAR(120) NOT NULL,
        run_type VARCHAR(20) NOT NULL,
        question_id VARCHAR(160) NOT NULL,
        source_key VARCHAR(240) NOT NULL,
        content_version VARCHAR(64) NOT NULL,
        phase VARCHAR(20) NOT NULL,
        occurrence INTEGER NOT NULL DEFAULT 1,
        display_order_json TEXT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_question_presentation_occurrence UNIQUE (run_id, question_id, phase, occurrence)
    )""")
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_question_presentation_source "
        "ON game_question_presentations (student_id, source_key, content_version, created_at)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_question_presentation_run "
        "ON game_question_presentations (run_id, question_id, phase, occurrence)"
    )
    fixed_attempt_columns = {
        row[1] for row in connection.exec_driver_sql('PRAGMA table_info("fixed_dungeon_attempts")').fetchall()
    }
    for name, definition in {
        "display_choice": "VARCHAR(20)",
        "question_instance_id": "VARCHAR(120)",
    }.items():
        if name not in fixed_attempt_columns:
            connection.exec_driver_sql(f'ALTER TABLE fixed_dungeon_attempts ADD COLUMN "{name}" {definition}')
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_fixed_dungeon_attempts_question_instance "
        "ON fixed_dungeon_attempts (question_instance_id)"
    )
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS fixed_dungeon_rewards (
        id INTEGER PRIMARY KEY,
        run_id VARCHAR(120) NOT NULL,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        reward_date VARCHAR(32) NOT NULL,
        amount INTEGER NOT NULL DEFAULT 0,
        daily_reward_amount INTEGER NOT NULL DEFAULT 0,
        perfect_bonus INTEGER NOT NULL DEFAULT 0,
        remaining_lives INTEGER NOT NULL DEFAULT 0,
        idempotency_key VARCHAR(240) NOT NULL UNIQUE,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")

    fixed_run_columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("fixed_dungeon_runs")').fetchall()
    }
    if "pet_asset_id" not in fixed_run_columns:
        connection.exec_driver_sql('ALTER TABLE fixed_dungeon_runs ADD COLUMN "pet_asset_id" VARCHAR(100)')
        fixed_run_columns.add("pet_asset_id")
    for name, definition in {
        "base_question_count": "INTEGER NOT NULL DEFAULT 20",
        "unused_question_ids_json": "TEXT NOT NULL DEFAULT '[]'",
        "question_pool_json": "TEXT NOT NULL DEFAULT '[]'",
        "started_date": "VARCHAR(32) NOT NULL DEFAULT ''",
        "start_client_id": "VARCHAR(160) NOT NULL DEFAULT ''",
        "pet_asset_id": "VARCHAR(100)",
        "package_name": "VARCHAR(100) NOT NULL DEFAULT ''",
        "package_difficulty": "VARCHAR(20) NOT NULL DEFAULT ''",
        "package_content_version": "VARCHAR(80) NOT NULL DEFAULT ''",
        "question_presentation_version": "INTEGER NOT NULL DEFAULT 0",
        "enemy_max_armor": "FLOAT NOT NULL DEFAULT 0",
        "enemy_armor": "FLOAT NOT NULL DEFAULT 0",
        "monster_id": "VARCHAR(80) NOT NULL DEFAULT ''",
        "armor_type": "VARCHAR(40) NOT NULL DEFAULT ''",
        "weapon_asset_id": "VARCHAR(120) NOT NULL DEFAULT ''",
        "weapon_level": "INTEGER",
        "weapon_power": "FLOAT NOT NULL DEFAULT 0",
        "weapon_damage_type": "VARCHAR(40) NOT NULL DEFAULT ''",
        "matchup_formula_version": "INTEGER NOT NULL DEFAULT 1",
        "combo_correct_count": "INTEGER NOT NULL DEFAULT 0",
        "combo_required": "INTEGER",
    }.items():
        if name not in fixed_run_columns:
            connection.exec_driver_sql(
                f'ALTER TABLE fixed_dungeon_runs ADD COLUMN "{name}" {definition}'
            )

    for name, definition in {
        "level": "INTEGER NOT NULL DEFAULT 0",
        "durability": "INTEGER NOT NULL DEFAULT 0",
        "max_durability": "INTEGER NOT NULL DEFAULT 0",
        "hunger_value": "INTEGER",
        "hunger_date": "VARCHAR(32)",
        "upgrade_progress": "INTEGER NOT NULL DEFAULT 0",
    }.items():
        asset_columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info("game_assets")').fetchall()}
        if name not in asset_columns:
            connection.exec_driver_sql(f'ALTER TABLE game_assets ADD COLUMN "{name}" {definition}')
    gacha_columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info("game_gacha_states")').fetchall()}
    if "armor_fragments_by_slot_json" not in gacha_columns:
        connection.exec_driver_sql("ALTER TABLE game_gacha_states ADD COLUMN armor_fragments_by_slot_json TEXT NOT NULL DEFAULT '{}'")
    if "weapon_fragments" not in gacha_columns:
        connection.exec_driver_sql("ALTER TABLE game_gacha_states ADD COLUMN weapon_fragments INTEGER NOT NULL DEFAULT 0 CHECK (weapon_fragments >= 0)")
    # Replace the retired permanent sword asset with the durable crafted sword.
    # If a newer copy already exists, drop only the duplicate legacy row first
    # so the per-student asset-id constraint remains valid during migration.
    connection.exec_driver_sql(
        """DELETE FROM game_assets
           WHERE asset_id='lost-sword'
             AND EXISTS (
               SELECT 1 FROM game_assets newer
               WHERE newer.student_id=game_assets.student_id
                 AND newer.asset_id='best-sword'
             )"""
    )
    connection.exec_driver_sql(
        """UPDATE game_assets
           SET asset_id='best-sword', kind='equipment', name='全村最好的剑',
               slot='weapon', power_bonus=4, level=0, durability=4,
               max_durability=4, equipped=COALESCE(equipped, 0)
           WHERE asset_id='lost-sword'"""
    )
    connection.exec_driver_sql(
        """UPDATE game_assets
           SET kind='equipment', name='全村最好的剑', slot='weapon',
               power_bonus=4, level=0,
               durability=CASE WHEN durability <= 0 THEN 0 ELSE 4 END,
               max_durability=4
           WHERE asset_id='best-sword'"""
    )
    # Existing starter assets predate levels and hunger. Preserve any already
    # upgraded pet power; only legacy level-zero purchases receive the new
    # starting value. The condition keeps this migration idempotent.
    connection.exec_driver_sql("UPDATE game_assets SET power_bonus=0, level=0 WHERE asset_id='lost-sword' AND kind='equipment' AND level=0")
    connection.exec_driver_sql("UPDATE game_assets SET power_bonus=3, level=1, hunger_value=COALESCE(hunger_value,100), hunger_date=COALESCE(hunger_date,date(created_at,'+8 hours')) WHERE asset_id='abandoned-cat' AND kind='pet' AND COALESCE(level,0)=0 AND COALESCE(power_bonus,0)<=1")
    connection.exec_driver_sql("UPDATE game_assets SET hunger_value=COALESCE(hunger_value,100), hunger_date=COALESCE(hunger_date,date(created_at,'+8 hours')) WHERE asset_id='abandoned-cat' AND kind='pet'")
    connection.exec_driver_sql("UPDATE game_assets SET hunger_value=100, hunger_date=date(created_at,'+8 hours') WHERE kind='pet' AND hunger_value IS NULL")
    connection.exec_driver_sql("UPDATE game_assets SET upgrade_progress=COALESCE(upgrade_progress, 0) WHERE kind='pet'")

    added_sync_columns = 0
    for table, name in (
        ("game_coin_transactions", "cloud_synced_at"),
        ("game_coin_accounts", "cloud_synced_at"),
        ("game_resource_balances", "cloud_synced_at"),
        ("game_assets", "cloud_synced_at"),
        ("game_chest_attempts", "cloud_synced_at"),
        ("fixed_dungeon_runs", "cloud_synced_at"),
    ):
        columns = {
            row[1]
            for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")').fetchall()
        }
        if name not in columns:
            connection.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "{name}" DATETIME')
            added_sync_columns += 1
        connection.exec_driver_sql(
            f'CREATE INDEX IF NOT EXISTS "idx_{table}_{name}" ON "{table}" ("{name}")'
        )

    for name, table, columns in (
        ("idx_game_coin_accounts_cloud_synced", "game_coin_accounts", "cloud_synced_at, student_id"),
        ("idx_game_resource_balances_student", "game_resource_balances", "student_id, resource_key"),
        ("idx_game_resource_balances_cloud_synced", "game_resource_balances", "cloud_synced_at, student_id"),
        ("idx_game_resource_definitions_enabled", "game_resource_definitions", "enabled, sort_order"),
        ("idx_game_assets_cloud_synced", "game_assets", "cloud_synced_at, student_id"),
        ("idx_game_chest_attempts_cloud_synced", "game_chest_attempts", "cloud_synced_at, id"),
        ("idx_game_coin_transactions_student", "game_coin_transactions", "student_id, id"),
        ("idx_game_coin_transactions_reference", "game_coin_transactions", "reference_id"),
        ("idx_game_assets_student", "game_assets", "student_id"),
        ("idx_game_gacha_states_student", "game_gacha_states", "student_id"),
        ("idx_game_gacha_draws_student", "game_gacha_draws", "student_id, id"),
        ("idx_game_pet_states_student", "game_pet_states", "student_id"),
        ("idx_game_achievement_student", "game_achievements", "student_id, status, id"),
        ("idx_game_chests_student", "game_chests", "student_id, status, id"),
        ("idx_game_chest_attempts_chest", "game_chest_attempts", "chest_id, id"),
        ("idx_fixed_dungeon_runs_student", "fixed_dungeon_runs", "student_id, status"),
        ("idx_fixed_dungeon_attempts_run", "fixed_dungeon_attempts", "run_id, id"),
        ("idx_fixed_dungeon_rewards_student", "fixed_dungeon_rewards", "student_id, reward_date"),
    ):
        connection.exec_driver_sql(
            f'CREATE INDEX IF NOT EXISTS "{name}" ON "{table}" ({columns})'
        )
    v3_stats = _ensure_game_v3_columns(connection)
    return {"added_game_portal_tables": 13, "added_game_portal_sync_columns": added_sync_columns,
            **v3_stats}


def _ensure_game_dungeon_publication_schema(connection) -> dict[str, int]:
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_dungeon_packages (
        id INTEGER PRIMARY KEY,
        dungeon_id VARCHAR(100) NOT NULL,
        difficulty VARCHAR(20) NOT NULL,
        package_version INTEGER NOT NULL,
        content_version VARCHAR(80) NOT NULL,
        package_name VARCHAR(100) NOT NULL,
        package_json TEXT NOT NULL,
        archive_name VARCHAR(160) NOT NULL,
        status VARCHAR(20) NOT NULL DEFAULT 'published',
        published_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_dungeon_version UNIQUE (dungeon_id, difficulty, package_version),
        CONSTRAINT uq_game_dungeon_content UNIQUE (dungeon_id, difficulty, content_version)
    )""")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_dungeon_latest ON game_dungeon_packages (dungeon_id, difficulty, package_version)")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_question_reports (
        id INTEGER PRIMARY KEY,
        report_id VARCHAR(120) NOT NULL UNIQUE,
        client_request_id VARCHAR(160) NOT NULL,
        session_id INTEGER NOT NULL,
        student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
        run_id VARCHAR(120) NOT NULL,
        question_id VARCHAR(160) NOT NULL,
        dungeon_id VARCHAR(100) NOT NULL,
        difficulty VARCHAR(20) NOT NULL,
        package_version INTEGER NOT NULL,
        content_version VARCHAR(80) NOT NULL,
        report_type VARCHAR(30) NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        status VARCHAR(20) NOT NULL DEFAULT 'open',
        revision INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_question_report_request UNIQUE (session_id, client_request_id)
    )""")
    report_columns = {row[1] for row in connection.exec_driver_sql('PRAGMA table_info("game_question_reports")').fetchall()}
    if "cloud_synced_at" not in report_columns:
        connection.exec_driver_sql("ALTER TABLE game_question_reports ADD COLUMN cloud_synced_at DATETIME")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_question_reports_cloud_synced ON game_question_reports (cloud_synced_at, id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_question_reports_status ON game_question_reports (status, id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_game_question_reports_question ON game_question_reports (question_id, id)")
    return {"added_game_dungeon_publication_tables": 2}


def _ensure_game_run_feedback_schema(connection) -> dict[str, int]:
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_run_feedback (
        id INTEGER PRIMARY KEY,
        feedback_id VARCHAR(120) NOT NULL UNIQUE,
        client_request_id VARCHAR(160) NOT NULL,
        session_id INTEGER NOT NULL REFERENCES game_sessions(id) ON DELETE CASCADE,
        student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
        run_id VARCHAR(120) NOT NULL,
        run_type VARCHAR(20) NOT NULL,
        daily_mode VARCHAR(20),
        dungeon_id VARCHAR(100),
        dungeon_title VARCHAR(160),
        difficulty VARCHAR(20),
        description TEXT NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_run_feedback_request UNIQUE (session_id, client_request_id),
        CONSTRAINT uq_game_run_feedback_run UNIQUE (run_id)
    )""")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_game_run_feedback_feedback_id ON game_run_feedback (feedback_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_game_run_feedback_session_id ON game_run_feedback (session_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_game_run_feedback_student_id ON game_run_feedback (student_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_game_run_feedback_run_id ON game_run_feedback (run_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_game_run_feedback_dungeon_id ON game_run_feedback (dungeon_id)")
    connection.exec_driver_sql("CREATE INDEX IF NOT EXISTS ix_game_run_feedback_created_at ON game_run_feedback (created_at)")
    return {"added_game_run_feedback_table": 1}


def _ensure_question_issue_report_schema(connection) -> dict[str, int]:
    """Create the teacher question-report table used by the wrong book and prep desk.

    Deliberately no foreign key to ``questions``: a deleted question must not
    cascade-delete the report history. Orphan reports are filtered out by the
    question-list join in module one.
    """
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS question_issue_reports (
        id INTEGER PRIMARY KEY,
        report_id VARCHAR(120) NOT NULL UNIQUE,
        question_id INTEGER NOT NULL,
        module VARCHAR(30) NOT NULL,
        context_id VARCHAR(120) NOT NULL DEFAULT '',
        context_label VARCHAR(255) NOT NULL DEFAULT '',
        report_type VARCHAR(30) NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        reporter VARCHAR(120) NOT NULL DEFAULT '',
        status VARCHAR(20) NOT NULL DEFAULT 'open',
        revision INTEGER NOT NULL DEFAULT 1,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_issue_reports_question "
        "ON question_issue_reports (question_id, status, id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_issue_reports_status "
        "ON question_issue_reports (status, id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_question_issue_reports_module "
        "ON question_issue_reports (module, status, id)"
    )
    # 2026-11-29：知识漫游的学生报错也要记「谁报的」。加可空默认列属于自愈
    # 改动，不升 schema 版本（与既有 ensure_* 函数同一约定）。
    columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("question_issue_reports")'
        ).fetchall()
    }
    if "reporter" not in columns:
        connection.exec_driver_sql(
            "ALTER TABLE question_issue_reports "
            "ADD COLUMN reporter VARCHAR(120) NOT NULL DEFAULT ''"
        )
    return {"added_question_issue_reports_table": 1}


def _ensure_game_mail_schema(connection) -> dict[str, int]:
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_mails (
        id INTEGER PRIMARY KEY,
        mail_id VARCHAR(120) NOT NULL UNIQUE,
        category VARCHAR(20) NOT NULL CHECK (category IN ('announcement', 'reward')),
        title VARCHAR(160) NOT NULL,
        content TEXT NOT NULL DEFAULT '',
        reward_resource_key VARCHAR(100),
        reward_amount INTEGER NOT NULL DEFAULT 0 CHECK (reward_amount >= 0),
        reward_display_name VARCHAR(160),
        reward_unit VARCHAR(30),
        reward_items_json TEXT NOT NULL DEFAULT '[]',
        client_request_id VARCHAR(160) NOT NULL UNIQUE,
        request_fingerprint VARCHAR(64) NOT NULL,
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
    )""")
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_mail_recipients (
        id INTEGER PRIMARY KEY,
        mail_id VARCHAR(120) NOT NULL REFERENCES game_mails(mail_id) ON DELETE CASCADE,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        read_at DATETIME,
        claimed_at DATETIME,
        deleted_at DATETIME,
        claim_request_id VARCHAR(160),
        claim_fingerprint VARCHAR(64),
        claim_transaction_id VARCHAR(240),
        created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
        CONSTRAINT uq_game_mail_recipient UNIQUE (mail_id, student_id)
    )""")
    mail_columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("game_mails")').fetchall()
    }
    added_reward_display_name = "reward_display_name" not in mail_columns
    if added_reward_display_name:
        connection.exec_driver_sql(
            "ALTER TABLE game_mails ADD COLUMN reward_display_name VARCHAR(160)"
        )
    added_reward_unit = "reward_unit" not in mail_columns
    if added_reward_unit:
        connection.exec_driver_sql(
            "ALTER TABLE game_mails ADD COLUMN reward_unit VARCHAR(30)"
        )
    added_reward_items = "reward_items_json" not in mail_columns
    if added_reward_items:
        connection.exec_driver_sql(
            "ALTER TABLE game_mails ADD COLUMN reward_items_json TEXT NOT NULL DEFAULT '[]'"
        )
        # Seeded legacy rows keep their single reward in the original columns;
        # the JSON list is built on read when it is still empty.
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_mail_recipient_inbox "
        "ON game_mail_recipients (student_id, deleted_at, id)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_game_mail_recipients_mail "
        "ON game_mail_recipients (mail_id, student_id)"
    )
    return {
        "added_game_mail_tables": 2,
        "added_game_mail_reward_display_name": int(added_reward_display_name),
        "added_game_mail_reward_unit": int(added_reward_unit),
        "added_game_mail_reward_items": int(added_reward_items),
    }


def _ensure_ai_question_schema(connection) -> dict[str, int]:
    """Create local Module 5 workspaces and immutable published snapshots."""

    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS ai_question_sessions (
            id INTEGER PRIMARY KEY,
            title VARCHAR(255) NOT NULL DEFAULT '',
            config_json TEXT NOT NULL DEFAULT '{}',
            messages_json TEXT NOT NULL DEFAULT '[]',
            workspace_json TEXT NOT NULL DEFAULT '[]',
            publish_batch_id VARCHAR(128) NOT NULL DEFAULT '',
            status VARCHAR(30) NOT NULL DEFAULT 'working',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
        )"""
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS ai_question_versions (
            id INTEGER PRIMARY KEY,
            session_id INTEGER NOT NULL REFERENCES ai_question_sessions(id) ON DELETE CASCADE,
            version INTEGER NOT NULL DEFAULT 1,
            config_json TEXT NOT NULL DEFAULT '{}',
            prompt_text TEXT NOT NULL DEFAULT '',
            questions_json TEXT NOT NULL DEFAULT '[]',
            imported_question_ids_json TEXT NOT NULL DEFAULT '[]',
            batch_id VARCHAR(128) NOT NULL DEFAULT '',
            status VARCHAR(30) NOT NULL DEFAULT 'published',
            created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_ai_question_version UNIQUE (session_id, version)
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_ai_question_sessions_status ON ai_question_sessions (status)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_ai_question_versions_session ON ai_question_versions (session_id, version)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_ai_question_versions_batch ON ai_question_versions (batch_id)"
    )
    session_columns = {
        row[1]
        for row in connection.exec_driver_sql(
            'PRAGMA table_info("ai_question_sessions")'
        ).fetchall()
    }
    if "publish_batch_id" not in session_columns:
        connection.exec_driver_sql(
            "ALTER TABLE ai_question_sessions ADD COLUMN publish_batch_id VARCHAR(128) NOT NULL DEFAULT ''"
        )
    return {"added_ai_question_tables": 2}


def _rebuild_relationship_tables(engine: Engine, *, from_version: int) -> dict[str, int]:
    """Rebuild relation tables with real FKs while repairing legacy drift."""

    stats: dict[str, int] = {}
    # AUTOCOMMIT lets us issue an explicit BEGIN IMMEDIATE.  Relying on the
    # sqlite3 driver's implicit transaction behavior is unsafe for DDL because
    # older driver modes may otherwise auto-commit CREATE/DROP statements.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=OFF")
        transaction_started = False
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            transaction_started = True
            locked_version = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())
            if locked_version != from_version:
                raise RuntimeError(f"数据库版本在迁移期间改变: {locked_version}，请重新启动")
            before_curriculums = int(
                connection.exec_driver_sql("SELECT COUNT(*) FROM question_curriculums").scalar_one()
            )
            before_paper_questions = int(
                connection.exec_driver_sql("SELECT COUNT(*) FROM paper_questions").scalar_one()
            )

            connection.exec_driver_sql("DROP TABLE IF EXISTS question_curriculums__new")
            connection.exec_driver_sql(
                """
                CREATE TABLE question_curriculums__new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    question_id INTEGER NOT NULL,
                    version_code VARCHAR(50) NOT NULL,
                    compulsory VARCHAR(100) DEFAULT '',
                    chapter VARCHAR(100) DEFAULT '',
                    knowledge VARCHAR(100) DEFAULT '',
                    CONSTRAINT uq_question_curriculum_version
                        UNIQUE (question_id, version_code),
                    CONSTRAINT fk_question_curriculums_question
                        FOREIGN KEY(question_id) REFERENCES questions(id) ON DELETE CASCADE
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO question_curriculums__new
                    (id, question_id, version_code, compulsory, chapter, knowledge)
                SELECT qc.id, qc.question_id, qc.version_code,
                       qc.compulsory, qc.chapter, qc.knowledge
                FROM question_curriculums AS qc
                JOIN questions AS q ON q.id = qc.question_id
                JOIN (
                    SELECT question_id, version_code, MAX(id) AS keep_id
                    FROM question_curriculums
                    GROUP BY question_id, version_code
                ) AS newest ON newest.keep_id = qc.id
                """
            )
            connection.exec_driver_sql("DROP TABLE question_curriculums")
            connection.exec_driver_sql(
                "ALTER TABLE question_curriculums__new RENAME TO question_curriculums"
            )
            connection.exec_driver_sql(
                "CREATE INDEX idx_question_curriculums_lookup "
                "ON question_curriculums (version_code, compulsory, chapter, knowledge)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX idx_question_curriculums_qid "
                "ON question_curriculums (question_id)"
            )

            connection.exec_driver_sql("DROP TABLE IF EXISTS paper_questions__new")
            connection.exec_driver_sql(
                """
                CREATE TABLE paper_questions__new (
                    id INTEGER NOT NULL PRIMARY KEY,
                    paper_id INTEGER NOT NULL,
                    question_id INTEGER NOT NULL,
                    order_index INTEGER NOT NULL DEFAULT 0,
                    score INTEGER NOT NULL DEFAULT 5 CHECK (score >= 0),
                    CONSTRAINT uq_paper_question_order UNIQUE (paper_id, order_index),
                    CONSTRAINT fk_paper_questions_paper
                        FOREIGN KEY(paper_id) REFERENCES papers(id) ON DELETE CASCADE,
                    CONSTRAINT fk_paper_questions_question
                        FOREIGN KEY(question_id) REFERENCES questions(id) ON DELETE CASCADE
                )
                """
            )
            connection.exec_driver_sql(
                """
                INSERT INTO paper_questions__new
                    (id, paper_id, question_id, order_index, score)
                SELECT pq.id, pq.paper_id, pq.question_id,
                       COALESCE(pq.order_index, 0),
                       CASE WHEN pq.score IS NULL OR pq.score < 0 THEN 0 ELSE pq.score END
                FROM paper_questions AS pq
                JOIN papers AS p ON p.id = pq.paper_id
                JOIN questions AS q ON q.id = pq.question_id
                JOIN (
                    SELECT paper_id, COALESCE(order_index, 0), MAX(id) AS keep_id
                    FROM paper_questions
                    GROUP BY paper_id, COALESCE(order_index, 0)
                ) AS newest ON newest.keep_id = pq.id
                """
            )
            connection.exec_driver_sql("DROP TABLE paper_questions")
            connection.exec_driver_sql(
                "ALTER TABLE paper_questions__new RENAME TO paper_questions"
            )
            connection.exec_driver_sql(
                "CREATE INDEX idx_paper_questions_paper_id ON paper_questions (paper_id)"
            )
            connection.exec_driver_sql(
                "CREATE INDEX idx_paper_questions_question_id ON paper_questions (question_id)"
            )
            connection.exec_driver_sql(
                """
                UPDATE papers
                SET total_score = COALESCE(
                    (
                        SELECT SUM(pq.score)
                        FROM paper_questions AS pq
                        WHERE pq.paper_id = papers.id
                    ),
                    0
                )
                """
            )

            remaining_curriculums = int(
                connection.exec_driver_sql("SELECT COUNT(*) FROM question_curriculums").scalar_one()
            )
            remaining_paper_questions = int(
                connection.exec_driver_sql("SELECT COUNT(*) FROM paper_questions").scalar_one()
            )
            tikz_column_stats = _ensure_tikz_asset_columns(connection)
            figure_layout_stats = _ensure_figure_layout_columns(connection)
            knowledge_stats = _ensure_knowledge_schema(connection)
            labeling_stats = _ensure_labeling_schema(connection)
            formula_error_ignore_stats = _ensure_formula_error_ignore_column(connection)
            format_review_stats = _ensure_format_review_schema(connection)
            favorite_stats = _ensure_question_favorite_column(connection)
            added_question_fingerprints = _ensure_question_fingerprint_table(connection)
            student_stats = _ensure_student_schema(connection)
            bkt_exclusion_stats = _ensure_student_bkt_excluded_column(connection)
            game_stats = _ensure_game_schema(connection)
            workflow_stats = _ensure_student_workflow_schema(connection)
            game_economy_stats = _ensure_game_economy_schema(connection)
            game_portal_stats = _ensure_game_portal_schema(connection)
            game_mail_stats = _ensure_game_mail_schema(connection)
            dungeon_publication_stats = _ensure_game_dungeon_publication_schema(connection)
            run_feedback_stats = _ensure_game_run_feedback_schema(connection)
            progress_stats = _ensure_student_progress_schema(connection)
            feedback_stats = _ensure_student_lesson_feedback_schema(connection)
            diagnosis_stats = _ensure_student_diagnosis_schema(connection)
            bkt_stats = _ensure_bkt_schema(connection)
            bkt_stats.update(_ensure_bkt_teacher_calibration_schema(connection))
            cloud_stats = _ensure_cloud_sync_columns(connection)
            ai_question_stats = _ensure_ai_question_schema(connection)
            difficulty_stats = _ensure_question_difficulty_schema(connection)
            _validate_figure_layout_schema(connection)
            _validate_formula_error_ignore_schema(connection)
            _validate_format_review_schema(connection)
            _validate_question_favorite_schema(connection)
            _validate_student_schema(connection)
            _validate_labeling_schema(connection)

            violations = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
            if violations:
                raise RuntimeError(f"迁移后仍存在外键异常: {violations[:5]}")

            connection.exec_driver_sql(f"PRAGMA user_version={_LEGACY_UPGRADE_CHECKPOINT}")
            connection.exec_driver_sql("COMMIT")
            transaction_started = False
            stats = {
                "removed_question_curriculums": before_curriculums - remaining_curriculums,
                "removed_paper_questions": before_paper_questions - remaining_paper_questions,
                "added_question_fingerprints": added_question_fingerprints,
                **tikz_column_stats,
                **figure_layout_stats,
                **knowledge_stats,
                **labeling_stats,
                **formula_error_ignore_stats,
                **format_review_stats,
                **favorite_stats,
                **student_stats,
                **bkt_exclusion_stats,
                **game_stats,
                **game_economy_stats,
                **game_portal_stats,
                **game_mail_stats,
                **dungeon_publication_stats,
                **run_feedback_stats,
                **workflow_stats,
                **progress_stats,
                **feedback_stats,
                **diagnosis_stats,
                **bkt_stats,
                **cloud_stats,
                **ai_question_stats,
                **difficulty_stats,
            }
        except Exception:
            if transaction_started:
                connection.exec_driver_sql("ROLLBACK")
            raise
        finally:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            enabled = int(connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one())
            if enabled != 1:
                raise RuntimeError("迁移连接未能恢复 SQLite 外键检查")
    return stats


def _ensure_bkt_daily_automation_schema(connection) -> dict[str, int]:
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS bkt_daily_automation_runs (
            id INTEGER PRIMARY KEY,
            job_date VARCHAR(10) NOT NULL UNIQUE,
            status VARCHAR(30) NOT NULL DEFAULT 'running',
            stage VARCHAR(30) NOT NULL DEFAULT 'pulling',
            pull_attempts INTEGER NOT NULL DEFAULT 0,
            summary_json TEXT NOT NULL DEFAULT '{}',
            error TEXT NOT NULL DEFAULT '',
            started_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            completed_at DATETIME
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_bkt_automation_run_date_status "
        "ON bkt_daily_automation_runs (job_date, status)"
    )
    connection.exec_driver_sql(
        """CREATE TABLE IF NOT EXISTS bkt_daily_automation_students (
            id INTEGER PRIMARY KEY,
            run_id INTEGER NOT NULL REFERENCES bkt_daily_automation_runs(id) ON DELETE CASCADE,
            student_id INTEGER REFERENCES students(id) ON DELETE SET NULL,
            student_uuid VARCHAR(64) NOT NULL DEFAULT '',
            student_name VARCHAR(100) NOT NULL DEFAULT '',
            status VARCHAR(30) NOT NULL DEFAULT 'pending',
            stage VARCHAR(30) NOT NULL DEFAULT 'profile',
            draft_id INTEGER REFERENCES student_practice_drafts(id) ON DELETE SET NULL,
            question_count INTEGER NOT NULL DEFAULT 0,
            upload_attempts INTEGER NOT NULL DEFAULT 0,
            cloud_assignment_id VARCHAR(64) NOT NULL DEFAULT '',
            error TEXT NOT NULL DEFAULT '',
            updated_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
            CONSTRAINT uq_bkt_automation_run_student UNIQUE (run_id, student_uuid)
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_bkt_automation_students_status "
        "ON bkt_daily_automation_students (run_id, status, stage)"
    )
    return {"added_bkt_daily_automation_tables": 2}


def _ensure_question_difficulty_schema(connection) -> dict[str, int]:
    """Add continuous solve-rate and review fields used by the five-level scale."""

    columns = {
        row[1]
        for row in connection.exec_driver_sql('PRAGMA table_info("questions")').fetchall()
    }
    definitions = {
        "expected_solve_rate": 'REAL',
        "difficulty_model_confidence": "REAL",
        "difficulty_review_status": "VARCHAR(30)",
        "difficulty_review_reason": "TEXT NOT NULL DEFAULT ''",
        "difficulty_candidate_solve_rate": "REAL",
        "difficulty_candidate_level": "VARCHAR(30) NOT NULL DEFAULT ''",
    }
    added = 0
    for name, sql_type in definitions.items():
        if name not in columns:
            connection.exec_driver_sql(f'ALTER TABLE questions ADD COLUMN "{name}" {sql_type}')
            added += 1
    return {"added_question_difficulty_columns": added}


def _ensure_game_resource_admin_schema(connection) -> dict[str, int]:
    """Persist the teacher-managed game balance and card-pool configuration."""

    existed = connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='game_resource_admin_config'"
    ).first() is not None
    connection.exec_driver_sql("""CREATE TABLE IF NOT EXISTS game_resource_admin_config (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        config_json TEXT NOT NULL DEFAULT '{}',
        revision INTEGER NOT NULL DEFAULT 1 CHECK (revision >= 1),
        updated_at TEXT NOT NULL DEFAULT ''
    )""")
    return {"added_game_resource_admin_config": int(not existed)}


def _migrate_pet_food_v8(connection) -> dict[str, int]:
    """Move old roast-meat stock into mithril ore during the backup-first upgrade."""
    tables = {row[0] for row in connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    if not {"game_resource_definitions", "game_resource_balances"}.issubset(tables):
        return {"migrated_legacy_pet_food_balances": 0}
    connection.exec_driver_sql(
        """INSERT OR IGNORE INTO game_resource_definitions
           (resource_key, display_name, unit, resource_group, default_amount, daily_limit,
            editable, enabled, sort_order, metadata_json, revision, created_at, updated_at)
           VALUES ('mithril_ore', '秘银矿', '份', 'consumable', 0, NULL, 0, 1, 39, '{}', 1,
                   CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"""
    )
    connection.exec_driver_sql(
        """UPDATE game_resource_definitions SET display_name='秘银矿', unit='份',
           resource_group='consumable', enabled=1 WHERE resource_key='mithril_ore'"""
    )
    connection.exec_driver_sql(
        """INSERT OR IGNORE INTO game_resource_balances
           (student_id, resource_key, amount, revision, updated_at)
           SELECT student_id, 'mithril_ore', 0, revision, CURRENT_TIMESTAMP
           FROM game_resource_balances WHERE resource_key='roast_meat'"""
    )
    result = connection.exec_driver_sql(
        """UPDATE game_resource_balances AS mithril SET
           amount = mithril.amount + (SELECT roast.amount FROM game_resource_balances AS roast
             WHERE roast.student_id=mithril.student_id AND roast.resource_key='roast_meat'),
           revision = revision + 1, updated_at=CURRENT_TIMESTAMP
           WHERE mithril.resource_key='mithril_ore' AND EXISTS (
             SELECT 1 FROM game_resource_balances AS roast
             WHERE roast.student_id=mithril.student_id AND roast.resource_key='roast_meat'
               AND roast.amount > 0)"""
    )
    connection.exec_driver_sql(
        "UPDATE game_resource_balances SET amount=0, revision=revision+1, updated_at=CURRENT_TIMESTAMP "
        "WHERE resource_key='roast_meat' AND amount > 0"
    )
    connection.exec_driver_sql(
        "UPDATE game_resource_definitions SET display_name='已停用食物', enabled=0 "
        "WHERE resource_key='roast_meat'"
    )
    return {"migrated_legacy_pet_food_balances": int(result.rowcount or 0)}


def _ensure_game_v5_combat_schema(connection) -> dict[str, int]:
    """Persist v5 armor combat snapshots without rewriting existing run history."""
    additions = {
        "game_gacha_draws": {
            "contract_version": "INTEGER NOT NULL DEFAULT 2",
        },
        "fixed_dungeon_runs": {
            "max_hp_bonus_rate": "FLOAT NOT NULL DEFAULT 0",
            "shield_on_run_start": "FLOAT NOT NULL DEFAULT 0",
            "shield_remaining": "FLOAT NOT NULL DEFAULT 0",
            "damage_reduction_rate": "FLOAT NOT NULL DEFAULT 0",
            "dodge_chance": "FLOAT NOT NULL DEFAULT 0",
            "counter_chance": "FLOAT NOT NULL DEFAULT 0",
            "counter_damage": "FLOAT NOT NULL DEFAULT 0",
            "heal_every_correct_count": "INTEGER NOT NULL DEFAULT 5",
            "heal_max_hp_rate": "FLOAT NOT NULL DEFAULT 0",
            "correct_answers_toward_healing": "INTEGER NOT NULL DEFAULT 0",
            "asset_config_revision": "INTEGER NOT NULL DEFAULT 0",
            "run_start_asset_config_revision": "INTEGER NOT NULL DEFAULT 0",
        },
    }
    added = 0
    for table, columns_to_add in additions.items():
        existing = {
            row[1] for row in connection.exec_driver_sql(f'PRAGMA table_info("{table}")').fetchall()
        }
        if not existing:
            continue
        for name, definition in columns_to_add.items():
            if name in existing:
                continue
            connection.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {definition}')
            added += 1
    return {"added_game_v5_combat_columns": added}


def _ensure_game_armor_rarity_fragment_schema(connection) -> dict[str, int]:
    """Move legacy slot armor fragments into the new shared rarity balances."""
    rarity_labels = {"ordinary": "普通防具碎片", "advanced": "高级防具碎片",
                     "rare": "稀有防具碎片", "legendary": "传说防具碎片"}
    for index, (rarity, label) in enumerate(rarity_labels.items(), start=51):
        connection.exec_driver_sql(
            """INSERT OR IGNORE INTO game_resource_definitions
               (resource_key, display_name, unit, resource_group, default_amount, sort_order)
               VALUES (?, ?, '片', 'material', 0, ?)""",
            (f"armor_fragments:{rarity}", label, index),
        )
    for key in ("armor_fragments", "armor_fragment:head", "armor_fragment:chest",
                "armor_fragment:leftHand", "armor_fragment:rightHand",
                "armor_fragment:leftLeg", "armor_fragment:rightLeg"):
        connection.exec_driver_sql(
            "UPDATE game_resource_definitions SET enabled = 0 WHERE resource_key = ?", (key,)
        )
    connection.exec_driver_sql("""
        INSERT OR IGNORE INTO game_resource_balances
            (student_id, resource_key, amount, revision)
        SELECT s.student_id, 'armor_fragments:ordinary',
               MAX(COALESCE(legacy.amount, 0), COALESCE(slots.amount, 0)),
               MAX(COALESCE(legacy.revision, 1), COALESCE(slots.revision, 1))
        FROM game_gacha_states s
        LEFT JOIN game_resource_balances legacy
          ON legacy.student_id = s.student_id AND legacy.resource_key = 'armor_fragments'
        LEFT JOIN (
          SELECT student_id, SUM(amount) AS amount, MAX(revision) AS revision
          FROM game_resource_balances
          WHERE resource_key IN ('armor_fragment:head','armor_fragment:chest',
             'armor_fragment:leftHand','armor_fragment:rightHand',
             'armor_fragment:leftLeg','armor_fragment:rightLeg')
          GROUP BY student_id
        ) slots ON slots.student_id = s.student_id
    """)
    connection.exec_driver_sql(
        "UPDATE game_resource_balances SET amount = 0 WHERE resource_key = 'armor_fragments'"
    )
    connection.exec_driver_sql(
        "UPDATE game_resource_balances SET amount = 0 WHERE resource_key LIKE 'armor_fragment:%'"
    )
    connection.exec_driver_sql(
        "UPDATE game_gacha_states SET armor_fragments = 0, armor_fragments_by_slot_json = '{}'"
    )
    connection.exec_driver_sql(
        "UPDATE game_coin_accounts SET cloud_synced_at = NULL WHERE student_id IN "
        "(SELECT student_id FROM game_gacha_states)"
    )
    return {"added_armor_fragment_rarity_balances": len(rarity_labels)}


def _upgrade_current_question_difficulty_column(
    engine: Engine, *, schema_version: int
) -> tuple[dict[str, int], Path | None]:
    """Back up and transactionally repair databases marked current without the v38 column."""

    with engine.connect() as connection:
        columns = {
            row[1]
            for row in connection.exec_driver_sql('PRAGMA table_info("questions")').fetchall()
        }
    required_columns = {
        "expected_solve_rate",
        "difficulty_model_confidence",
        "difficulty_review_status",
        "difficulty_review_reason",
        "difficulty_candidate_solve_rate",
        "difficulty_candidate_level",
    }
    if required_columns.issubset(columns):
        return {"added_question_difficulty_columns": 0}, None

    backup = create_pre_migration_backup(
        engine, from_version=schema_version, to_version=schema_version
    )
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        transaction_started = False
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            transaction_started = True
            stats = _ensure_question_difficulty_schema(connection)
            connection.exec_driver_sql("COMMIT")
            transaction_started = False
            return stats, backup
        except Exception:
            if transaction_started:
                connection.exec_driver_sql("ROLLBACK")
            raise


# ---------------------------------------------------------------------------
# HANDOUT：讲义系统基础表（单元 / 条目 / 课次 / 笔记 / 主题 / 知识组）
# ---------------------------------------------------------------------------

HANDOUT_GROUP_SEEDS = ()

HANDOUT_THEME_VIOLET = {
    "name": "theme-violet",
    "label": "题库紫主题 v3（紫罗兰 #8B5CF6）",
    "heading_style": "pill",
    "palette": {
        "primary": "#8B5CF6",
        "primary_dark": "#7C3AED",
        "deep": "#6D28D9",
        "accent": "#A78BFA",
        "light": "#EDE9FE",
        "lighter": "#F5F3FF",
        "tint": "#FAF8FF",
        "line": "#C4B5FD",
        "line_soft": "#DDD6FE",
        "hairline": "#E7E2F6",
        "text": "#1F2937",
        "text_soft": "#374151",
        "muted": "#6B7280",
        "faint": "#9CA3AF",
        "rule": "#CBC2E8",
        "white": "#FFFFFF",
    },
    "fonts": {"heading": "微软雅黑", "body": "宋体",
              "body_latin": "Times New Roman", "math": "Cambria Math"},
    "sizes": {
        "cover_title": 26, "cover_subtitle": 11.5, "topics": 10.5, "meta": 10.5,
        "h1": 15, "h2": 13.5, "h3": 11.5, "body": 11, "option": 10.5,
        "small": 8.5, "tip": 10, "answer": 10.5, "note": 9.5,
    },
    "spacing": {
        "body_line": 396, "body_after": 110, "body_before": 0,
        "h1_before": 360, "h1_after": 200, "h1_line": 520,
        "h2_before": 300, "h2_after": 120,
        "h3_before": 200, "h3_after": 90,
        "h1_char_spacing": 40, "work_line": 460,
    },
    "heading_pill": {"fill": "#8B5CF6", "text": "#FFFFFF",
                     "pad_x_pt": 13.0, "height_pt": 24.0, "offset_bias_pt": 2.5},
    "margins_cm": {"top": 2.1, "bottom": 2.1, "left": 2.4, "right": 2.4,
                   "header": 1.0, "footer": 0.9},
}


def _seed_handout_groups(connection) -> int:
    has_nodes = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='k12_nodes'"
    ).fetchone()
    if not has_nodes:
        return 0
    # 真实章节组由 scripts/build_handout_groups.py 按上海映射写入（sort_order 为
    # 年级*100+章序，例如 6101 / 9127）。只要库里已经有真实章节组，就不要再种入
    # 「角平分线 / 勾股定理」这两个演示种子组，否则每次重启都会把已清理的
    # 种子组和重复 Concept 重新带回来。
    has_real_groups = connection.exec_driver_sql(
        "SELECT 1 FROM handout_groups WHERE sort_order < 90000 LIMIT 1"
    ).fetchone()
    if has_real_groups:
        return 0
    inserted = 0
    for index, (name, grade, concept_names) in enumerate(HANDOUT_GROUP_SEEDS, start=1):
        # 演示种子组只是最初的三五道示例，固定排在真实章节之后。
        # 真实章节由 scripts/build_handout_groups.py 按「年级*100+章序」写入（如 9127），
        # 所以种子的 sort_order 取 999xx，任何课程顺序的章节都排在它前面。
        sort_order = 99900 + index
        row = connection.exec_driver_sql(
            "SELECT id, sort_order FROM handout_groups WHERE name = ? AND grade = ?", (name, grade)
        ).fetchone()
        if row:
            if int(row[1] or 0) < 90000:
                connection.exec_driver_sql(
                    "UPDATE handout_groups SET sort_order = ?, updated_at = datetime('now')"
                    " WHERE id = ?",
                    (sort_order, row[0]),
                )
            continue
        placeholders = ",".join("?" for _ in concept_names)
        rows = connection.exec_driver_sql(
            "SELECT id FROM k12_nodes WHERE node_type = 'Concept' AND name IN ("
            + placeholders + ") ORDER BY id",
            tuple(concept_names),
        ).fetchall()
        concept_ids = [str(item[0]) for item in rows]
        connection.exec_driver_sql(
            "INSERT INTO handout_groups (name, grade, concept_ids_json, sort_order)"
            " VALUES (?, ?, ?, ?)",
            (name, grade, json.dumps(concept_ids, ensure_ascii=False), sort_order),
        )
        inserted += 1
    return inserted


def _seed_handout_theme(connection) -> int:
    row = connection.exec_driver_sql(
        "SELECT id FROM handout_themes WHERE name = ?", (HANDOUT_THEME_VIOLET["name"],)
    ).fetchone()
    if row:
        return 0
    connection.exec_driver_sql(
        "INSERT INTO handout_themes (name, config_json, is_default) VALUES (?, ?, 1)",
        (HANDOUT_THEME_VIOLET["name"], json.dumps(HANDOUT_THEME_VIOLET, ensure_ascii=False)),
    )
    return 1


def _ensure_handout_wrong_question_schema(connection) -> dict[str, int]:
    """学生错题表：备课台标记的题进入学生档案，下一份讲义的前课复习自动取用。

    只新建空表与索引，不改写任何既有行，所以既挂在 ``_ensure_handout_schema``
    里（旧库升级时一并建表），也挂在 ``migrate_database`` 的当前版本自愈分支
    （已升级到最新版本的库打开服务时补齐），不需要升级 schema 版本号。
    """

    existed = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='handout_wrong_questions'"
    ).fetchone() is not None
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS handout_wrong_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL,
            lesson_id INTEGER,
            unit_id INTEGER,
            lesson_title TEXT NOT NULL DEFAULT '',
            lesson_date TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            marked_at TEXT NOT NULL DEFAULT (datetime('now')),
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(student_id, question_id)
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_handout_wrong_student "
        "ON handout_wrong_questions(student_id, marked_at)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_handout_wrong_question "
        "ON handout_wrong_questions(question_id)"
    )
    return {"added_handout_wrong_questions": int(not existed)}


_LINK_TABLE_DDL = '''CREATE TABLE IF NOT EXISTS finished_handout_link_versions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          finished_handout_id INTEGER NOT NULL, source_sha TEXT NOT NULL,
          teacher_sha TEXT NOT NULL, block_id TEXT NOT NULL,
          question_id INTEGER, bank_sha TEXT, status TEXT NOT NULL
            CHECK(status IN ('safe_link','review','unmatched')),
          evidence TEXT NOT NULL, origin TEXT NOT NULL CHECK(origin IN ('manual','automatic')),
          actor TEXT NOT NULL, created_at TEXT NOT NULL,
          CHECK((question_id IS NULL AND bank_sha IS NULL) OR
                (question_id IS NOT NULL AND bank_sha IS NOT NULL)),
          CHECK(status != 'safe_link' OR question_id IS NOT NULL),
          CHECK(status != 'unmatched' OR question_id IS NULL)
        )'''
_LINK_INDEX_DDL = '''CREATE INDEX IF NOT EXISTS finished_handout_link_lookup
          ON finished_handout_link_versions(finished_handout_id, teacher_sha, block_id, id DESC)'''


def _ensure_finished_handout_link_schema(connection) -> dict[str, int]:
    """Install the link store DDL inside the caller's SQLite transaction.

    Do not call install_schema: it starts and commits its own transaction. Compare
    SQLite's stored definitions against fresh canonical DDL so IF NOT EXISTS
    cannot silently accept a conflicting table or index.
    """
    existed = connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='finished_handout_link_versions'"
    ).fetchone() is not None
    connection.exec_driver_sql(_LINK_TABLE_DDL)
    connection.exec_driver_sql(_LINK_INDEX_DDL)
    _validate_finished_handout_link_schema(connection)
    return {'added_finished_handout_link_versions': int(not existed)}


def _validate_finished_handout_link_schema(connection) -> None:
    """Fail closed on missing or incompatible versioned link objects."""
    with closing(sqlite3.connect(':memory:')) as reference:
        reference.execute(_LINK_TABLE_DDL)
        reference.execute(_LINK_INDEX_DDL)
        for kind, name in (('table', 'finished_handout_link_versions'),
                           ('index', 'finished_handout_link_lookup')):
            expected = reference.execute(
                'SELECT sql FROM sqlite_master WHERE type=? AND name=?', (kind, name)
            ).fetchone()[0]
            actual = connection.exec_driver_sql(
                'SELECT sql FROM sqlite_master WHERE type=? AND name=?', (kind, name)
            ).fetchone()
            if actual is None or ''.join(actual[0].lower().split()) != ''.join(expected.lower().split()):
                raise RuntimeError(f'数据库结构不兼容: {name}')


def _ensure_finished_handouts_schema(connection) -> dict[str, int]:
    """成品讲义模块：按「册次 × 讲义/试卷」存放已转换好的讲义文件。

    与 ``handout_units`` 完全独立——不挂知识点、不挂难度，不参与讲义库的
    知识点 × 难度格子。只建空表和索引，不改写既有行，因此既挂在讲义表
    自愈分支里，也挂在当前版本自愈分支里，不需要升级 schema 版本号。
    """

    existed = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='finished_handouts'"
    ).fetchone() is not None
    from mathbank.finished_handouts import INDEX_DDL, TABLE_DDL  # noqa: PLC0415 - 避免核心迁移模块的导入环

    connection.exec_driver_sql(TABLE_DDL)
    connection.exec_driver_sql(INDEX_DDL)
    return {"added_finished_handouts": int(not existed)}
def _ensure_handout_doc_schema(connection) -> dict[str, int]:
    """外部机构 Word 讲义：原样入库的「文档讲义」+ 切出来的题。

    这类讲义只进讲义库、不进题库（文档里的题没有题库题号，不参与组卷与
    BKT），与 ``handout_units`` 的知识点单元是两套东西。只新建空表与索引、
    不改写任何既有行，所以既挂在 ``_ensure_handout_schema`` 里，也挂在
    ``migrate_database`` 的当前版本自愈分支，不需要升级 schema 版本号。
    """

    existed = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='handout_doc_units'"
    ).fetchone() is not None
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS handout_doc_units (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            grade TEXT NOT NULL DEFAULT '',
            scope TEXT NOT NULL DEFAULT 'doc',
            kind TEXT NOT NULL DEFAULT 'section',
            source_org TEXT NOT NULL DEFAULT '',
            source_file TEXT NOT NULL DEFAULT '',
            outline_scope TEXT NOT NULL DEFAULT 'k12',
            concept_ids_json TEXT NOT NULL DEFAULT '[]',
            concept_names_json TEXT NOT NULL DEFAULT '[]',
            level_band TEXT NOT NULL DEFAULT 'level_3',
            question_count INTEGER NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'draft',
            version INTEGER NOT NULL DEFAULT 1,
            fingerprint TEXT NOT NULL DEFAULT '',
            raw_dir TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS handout_doc_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            unit_id INTEGER NOT NULL REFERENCES handout_doc_units(id) ON DELETE CASCADE,
            order_index INTEGER NOT NULL DEFAULT 0,
            label TEXT NOT NULL DEFAULT '',
            stem TEXT NOT NULL DEFAULT '',
            answer TEXT NOT NULL DEFAULT '',
            analysis TEXT NOT NULL DEFAULT '',
            images_json TEXT NOT NULL DEFAULT '[]',
            difficulty_hint TEXT NOT NULL DEFAULT '',
            work_lines INTEGER NOT NULL DEFAULT 8,
            created_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_handout_doc_items_unit "
        "ON handout_doc_items(unit_id, order_index)"
    )
    # 同一份 Word（按内容指纹）只能有一个权威版本，和 handout_units 的排他发布一致
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_handout_doc_units_published "
        "ON handout_doc_units(fingerprint) WHERE status = 'published'"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_handout_doc_units_status "
        "ON handout_doc_units(status, updated_at)"
    )
    return {
        "added_handout_doc_schema": int(not existed),
        "added_handout_doc_images": _ensure_handout_doc_image_column(connection),
    }


def _ensure_handout_doc_image_column(connection) -> int:
    """文档讲义题干的配图单独存一份 JSON（题库侧叫 ``image_paths``）。"""

    if connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='handout_doc_items'"
    ).fetchone() is None:
        return 0
    columns = {
        str(row[1]) for row in connection.exec_driver_sql(
            "PRAGMA table_info(handout_doc_items)"
        ).fetchall()
    }
    if "images_json" in columns:
        return 0
    connection.exec_driver_sql(
        "ALTER TABLE handout_doc_items ADD COLUMN images_json TEXT NOT NULL DEFAULT '[]'"
    )
    return 1


def _ensure_custom_outline_schema(connection) -> dict[str, int]:
    """自定义大纲：老师手搭节点 + 关联现有 K12 / 学科网知识点。

    只新建空表与索引，不改写任何既有行，所以既挂在 ``_ensure_handout_schema``
    里（旧库升级时一并建表），也挂在 ``migrate_database`` 的当前版本自愈分支
    （已升级到最新版本的库打开服务时补齐），不需要升级 schema 版本号。
    """

    nodes_existed = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='custom_outline_nodes'"
    ).fetchone() is not None
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS custom_outline_nodes (
            id TEXT PRIMARY KEY,
            parent_id TEXT NOT NULL DEFAULT '',
            title TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS custom_outline_links (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            node_id TEXT NOT NULL REFERENCES custom_outline_nodes(id) ON DELETE CASCADE,
            source_scope TEXT NOT NULL,
            source_node_id TEXT NOT NULL,
            sort_order INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            UNIQUE(node_id, source_scope, source_node_id)
        )"""
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_custom_outline_nodes_parent "
        "ON custom_outline_nodes(parent_id, sort_order)"
    )
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_custom_outline_links_node "
        "ON custom_outline_links(node_id, sort_order)"
    )
    return {"added_custom_outline_nodes": int(not nodes_existed)}



def _ensure_handout_outline_scope(connection) -> dict[str, int]:
    """讲义单元记录自己属于哪套大纲，并重建资产视图（可重复执行）。

    旧库里的单元全部来自上海 K12 结构，统一补成 ``k12``；学科网大纲生成的
    单元写 ``outline``，两套结构因此能在同一个讲义库里并行存在。
    """

    columns = connection.exec_driver_sql("PRAGMA table_info(handout_units)").fetchall()
    added = 0
    if columns and "outline_scope" not in {row[1] for row in columns}:
        connection.exec_driver_sql(
            "ALTER TABLE handout_units ADD COLUMN outline_scope TEXT NOT NULL DEFAULT 'k12'"
        )
        added = 1
    # SQLite 不支持 CREATE OR REPLACE VIEW：先删后建，保证新增列在旧库视图里也可见。
    connection.exec_driver_sql("DROP VIEW IF EXISTS v_handout_assets")
    connection.exec_driver_sql(
        """
        CREATE VIEW v_handout_assets AS
        SELECT u.id AS unit_id, u.concept_id, u.outline_scope, u.level_band, u.title,
               u.version, u.status, u.est_minutes, u.updated_at,
               g.id AS group_id, g.name AS group_name,
               (SELECT COUNT(*) FROM handout_unit_items i WHERE i.unit_id = u.id) AS item_count
        FROM handout_units u LEFT JOIN handout_groups g ON g.id = u.group_id
        """
    )
    return {"added_handout_outline_scope": added}


def _create_lesson_plan_items_table(connection, table: str = "lesson_plan_items") -> None:
    """按周课表的课次表：一节课 = 某天 + 老师自己填的起止时间。

    ``weekday`` 1–5 = 周一…周五；``start_time`` / ``end_time`` 是 ``HH:MM``。
    唯一约束是「一张规划的一周里，同一天同一个开始时间只能有一节课」，与科目无关
    （数学和物理共用一张表）。课表的行由本周实际课次推导，不落库。
    """

    connection.exec_driver_sql(
        f"""
        CREATE TABLE IF NOT EXISTS {table} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            plan_id INTEGER NOT NULL REFERENCES lesson_plans(id) ON DELETE CASCADE,
            subject VARCHAR(16) NOT NULL DEFAULT 'math',
            week_no INTEGER NOT NULL DEFAULT 1,
            weekday INTEGER NOT NULL DEFAULT 1,
            start_time VARCHAR(5) NOT NULL DEFAULT '15:30',
            end_time VARCHAR(5) NOT NULL DEFAULT '16:30',
            lesson_date DATE,
            duration_minutes INTEGER NOT NULL DEFAULT 60,
            topic TEXT NOT NULL DEFAULT '',
            goal_text TEXT NOT NULL DEFAULT '',
            goal_percent INTEGER NOT NULL DEFAULT 100,
            actual_percent INTEGER,
            actual_note TEXT NOT NULL DEFAULT '',
            status VARCHAR(16) NOT NULL DEFAULT 'planned',
            updated_at DATETIME NOT NULL DEFAULT (datetime('now')),
            CONSTRAINT uq_lesson_plan_cell UNIQUE (plan_id, week_no, weekday, start_time)
        )"""
    )


def _lesson_plan_period_starts(connection) -> dict[int, list[tuple[str, str]]]:
    """读每张规划的默认时间段，供旧数据回填起止时间用。"""

    starts = ["15:30", "16:30", "18:30", "19:30"]
    fallback = [(start, _add_minutes(start, 60)) for start in starts]
    periods: dict[int, list[tuple[str, str]]] = {}
    for plan_id, raw in connection.exec_driver_sql(
        "SELECT id, periods_json FROM lesson_plans"
    ).fetchall():
        entries: list[tuple[str, str]] = []
        try:
            parsed = json.loads(raw or "[]")
        except (TypeError, ValueError):
            parsed = []
        if isinstance(parsed, list):
            for entry in parsed:
                if not isinstance(entry, dict):
                    continue
                start = str(entry.get("start") or "").strip()
                end = str(entry.get("end") or "").strip()
                if _valid_clock(start) and _valid_clock(end) and end > start:
                    entries.append((start, end))
        periods[int(plan_id)] = entries or fallback
    return periods


def _valid_clock(text: str) -> bool:
    if not isinstance(text, str) or len(text) != 5 or text[2] != ":":
        return False
    hour, minute = text[:2], text[3:]
    return hour.isdigit() and minute.isdigit() and 0 <= int(hour) <= 23 and 0 <= int(minute) <= 59


def _add_minutes(start: str, minutes: int) -> str:
    total = int(start[:2]) * 60 + int(start[3:]) + max(5, int(minutes or 60))
    total = min(total, 23 * 60 + 59)
    return f"{total // 60:02d}:{total % 60:02d}"


def _rebuild_lesson_plan_items_with_times(connection) -> int:
    """把课次表升级成「自己填起止时间」的版本（一次性数据迁移）。

    旧表可能是更早的「科目时段」表（slot 1–6），也可能是第一版课表（weekday + slot）。
    两种情况都按同一口径回填：星期优先沿用已有 weekday，其次取 ``lesson_date`` 的真实
    星期，最后退回旧 slot 映射；开始时间取该 slot 对应的默认时间段起点；结束时间 =
    开始 + 原 ``duration_minutes``（1.5 小时的课仍然保留 1.5 小时）。课次内容、进度、
    状态、日期一律原样保留。
    """

    columns = {
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(lesson_plan_items)")
    }
    has_weekday = "weekday" in columns
    has_slot = "slot" in columns
    select_cols = [
        "id", "plan_id", "subject", "week_no", "lesson_date", "duration_minutes",
        "topic", "goal_text", "goal_percent", "actual_percent", "actual_note",
        "status", "updated_at",
    ]
    if has_weekday:
        select_cols.append("weekday")
    if has_slot:
        select_cols.append("slot")
    rows = connection.exec_driver_sql(
        "SELECT " + ", ".join(select_cols) + " FROM lesson_plan_items ORDER BY id"
    ).fetchall()
    index = {name: pos for pos, name in enumerate(select_cols)}
    periods_by_plan = _lesson_plan_period_starts(connection)
    old_weekday = {1: 1, 2: 1, 3: 1, 4: 1, 5: 2, 6: 4}
    prepared = []
    for row in rows:
        def value(name: str):
            pos = index.get(name)
            return row[pos] if pos is not None else None

        lesson_date = value("lesson_date")
        weekday = None
        if has_weekday and value("weekday") is not None:
            try:
                candidate = int(value("weekday"))
                if 1 <= candidate <= 5:
                    weekday = candidate
            except (TypeError, ValueError):
                weekday = None
        if weekday is None and lesson_date:
            try:
                weekday = dt.date.fromisoformat(str(lesson_date)).weekday() + 1
            except ValueError:
                weekday = None
        if weekday is None:
            weekday = old_weekday.get(int(value("slot") or 1), 1)
        weekday = max(1, min(5, int(weekday)))
        period_list = periods_by_plan.get(int(value("plan_id") or 0)) or [
            ("15:30", "16:30")
        ]
        slot = int(value("slot") or 1)
        start = period_list[slot - 1][0] if 1 <= slot <= len(period_list) else period_list[0][0]
        duration = int(value("duration_minutes") or 60)
        duration = max(5, min(duration, 23 * 60 + 59))
        end = _add_minutes(start, duration)
        if end <= start:  # 开始时间太晚时把开始往前挪，保证结束晚于开始
            start = "23:00"
            end = "23:59"
        prepared.append(
            (
                int(value("id")),
                int(value("plan_id")),
                value("subject") or "math",
                int(value("week_no") or 1),
                weekday,
                start,
                end,
                lesson_date,
                max(5, (int(end[:2]) * 60 + int(end[3:])) - (int(start[:2]) * 60 + int(start[3:]))),
                value("topic") or "",
                value("goal_text") or "",
                int(value("goal_percent") or 100),
                value("actual_percent"),
                value("actual_note") or "",
                value("status") or "planned",
                value("updated_at"),
            )
        )
    connection.exec_driver_sql("DROP TABLE IF EXISTS lesson_plan_items_v3")
    _create_lesson_plan_items_table(connection, "lesson_plan_items_v3")
    for entry in prepared:
        connection.exec_driver_sql(
            "INSERT INTO lesson_plan_items_v3 (id, plan_id, subject, week_no, weekday, "
            "start_time, end_time, lesson_date, duration_minutes, topic, goal_text, "
            "goal_percent, actual_percent, actual_note, status, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            entry,
        )
    connection.exec_driver_sql("DROP TABLE lesson_plan_items")
    connection.exec_driver_sql("ALTER TABLE lesson_plan_items_v3 RENAME TO lesson_plan_items")
    return len(prepared)


def _ensure_lesson_plan_schema(connection) -> dict[str, int]:
    """学生课时规划管理两张表：规划表头 + 每节课（周课表模式）。

    平时只新建空表、加可空列，挂在本版本的启动自愈分支；唯一一次「改写既有行」的是
    旧课次表升级到课表模式（``weekday`` 列不存在时重建，见
    :func:`_rebuild_lesson_plan_items_with_times`）。升级前 ``migrate_database`` 的口径
    不变：不升 schema 版本号，重建时逐行保留课次内容与进度，只重算星期 / 第几节。
    """

    existed = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='lesson_plan_items'"
    ).fetchone() is not None
    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS lesson_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_name VARCHAR(100) NOT NULL DEFAULT '',
            title VARCHAR(200) NOT NULL DEFAULT '',
            phase VARCHAR(100) NOT NULL DEFAULT '',
            start_date DATE,
            weeks INTEGER NOT NULL DEFAULT 10,
            hours_per_week INTEGER NOT NULL DEFAULT 4,
            note TEXT NOT NULL DEFAULT '',
            periods_json TEXT NOT NULL DEFAULT '',
            version INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL DEFAULT (datetime('now')),
            updated_at DATETIME NOT NULL DEFAULT (datetime('now'))
        )"""
    )

    # 表头增量列：家长专属只读二维码 + 课表时间段（行）。既有行取默认值。
    existing_columns = {
        row[1] for row in connection.exec_driver_sql("PRAGMA table_info(lesson_plans)")
    }
    added = 0
    for name, ddl in (
        ("share_token", "VARCHAR(64) NOT NULL DEFAULT ''"),
        ("share_enabled", "INTEGER NOT NULL DEFAULT 0"),
        ("share_created_at", "DATETIME"),
        ("share_expires_at", "DATETIME"),
        ("periods_json", "TEXT NOT NULL DEFAULT ''"),
    ):
        if name in existing_columns:
            continue
        connection.exec_driver_sql(f"ALTER TABLE lesson_plans ADD COLUMN {name} {ddl}")
        added += 1
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_lesson_plans_share_token "
        "ON lesson_plans(share_token) WHERE share_token <> ''"
    )

    # 课次表：新库直接建课表结构；旧库（没有 start_time 列）重建一次。
    rebuilt = 0
    if not existed:
        _create_lesson_plan_items_table(connection)
    else:
        item_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(lesson_plan_items)")
        }
        if "start_time" not in item_columns:
            rebuilt = _rebuild_lesson_plan_items_with_times(connection)
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_lesson_plan_items_plan "
        "ON lesson_plan_items(plan_id, subject, week_no)"
    )
    return {
        "added_lesson_plan_items": int(not existed),
        "added_lesson_plan_share_columns": added,
        "rebuilt_lesson_plan_items": rebuilt,
    }


def _ensure_growth_timeline_schema(connection) -> dict[str, int]:
    """成长时间线（机构学生家长只读成长记录）三件事。

    1. ``student_lesson_feedback.mastery_percent`` 自愈加列（可空）：老师手填的
       本节实际掌握度百分比，家长时间线的小进度条按它着色。
    2. ``growth_manual_nodes``：没有走 AI 反馈的课（一周多节只发一次反馈时），
       老师手动补的课节点。
    3. ``growth_shares``：每个学生一条家长只读分享令牌，只读 ``/g/{token}``。

    与 ``_ensure_lesson_plan_schema`` 同一套约定：只新建空表、加可空列，不改写
    任何既有行，所以同时挂在 ``_upgrade_derived_schema``（旧库升级）和
    ``migrate_database`` 的当前版本自愈分支，**不需要升级 schema 版本号**。
    """

    # 旧库升级（v2–v5）时本函数可能先于 _ensure_student_lesson_feedback_schema 执行，
    # 那时反馈表还不存在：表不存在就先跳过加列，等本函数在 v63 自愈分支再跑一次。
    feedback_table_exists = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='student_lesson_feedback'"
    ).fetchone() is not None
    feedback_columns = (
        {row[1] for row in connection.exec_driver_sql("PRAGMA table_info(student_lesson_feedback)")}
        if feedback_table_exists else set()
    )
    added_columns = 0
    if feedback_table_exists and "mastery_percent" not in feedback_columns:
        # 可空是刻意的：历史反馈没有老师填过的掌握度，读侧显示「未录入」并由老师补填。
        connection.exec_driver_sql(
            "ALTER TABLE student_lesson_feedback ADD COLUMN mastery_percent INTEGER"
        )
        added_columns += 1

    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS growth_manual_nodes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
            lesson_date VARCHAR(10) NOT NULL,
            topic VARCHAR(500) NOT NULL DEFAULT '',
            mastery_percent INTEGER,
            parent_feedback TEXT NOT NULL DEFAULT '',
            calculation_ability_stars INTEGER NOT NULL DEFAULT 0,
            classroom_performance_stars INTEGER NOT NULL DEFAULT 0,
            duration_minutes INTEGER,
            created_at DATETIME NOT NULL DEFAULT (datetime('now')),
            updated_at DATETIME NOT NULL DEFAULT (datetime('now'))
        )"""
    )
    # 同一天允许多节手动节点（周一一节数学一节物理、补课等），因此不建唯一约束。
    connection.exec_driver_sql(
        "CREATE INDEX IF NOT EXISTS idx_growth_manual_nodes_student_date "
        "ON growth_manual_nodes (student_id, lesson_date, id)"
    )

    connection.exec_driver_sql(
        """
        CREATE TABLE IF NOT EXISTS growth_shares (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            student_id INTEGER NOT NULL UNIQUE REFERENCES students(id) ON DELETE CASCADE,
            token VARCHAR(64) NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at DATETIME NOT NULL DEFAULT (datetime('now')),
            expires_at DATETIME
        )"""
    )
    connection.exec_driver_sql(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_growth_shares_token "
        "ON growth_shares (token)"
    )
    return {"added_growth_timeline": 1, "added_feedback_mastery_column": added_columns}


def _ensure_handout_schema(connection) -> dict[str, int]:
    """创建讲义系统六表、视图、索引，并种入默认知识组与主题（可重复执行）。"""
    tables = {
        "handout_groups": """
            CREATE TABLE IF NOT EXISTS handout_groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                grade TEXT NOT NULL DEFAULT '',
                concept_ids_json TEXT NOT NULL DEFAULT '[]',
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(name, grade)
            )""",
        "handout_themes": """
            CREATE TABLE IF NOT EXISTS handout_themes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                config_json TEXT NOT NULL DEFAULT '{}',
                is_default INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )""",
        "handout_units": """
            CREATE TABLE IF NOT EXISTS handout_units (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                concept_id TEXT NOT NULL,
                outline_scope TEXT NOT NULL DEFAULT 'k12',
                group_id INTEGER,
                level_band TEXT NOT NULL DEFAULT 'level_3',
                title TEXT NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                status TEXT NOT NULL DEFAULT 'draft',
                est_minutes INTEGER NOT NULL DEFAULT 25,
                theme_id INTEGER,
                template_json TEXT NOT NULL DEFAULT '{}',
                content_json TEXT NOT NULL DEFAULT '{}',
                fingerprint TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now')),
                UNIQUE(concept_id, level_band, version)
            )""",
        "handout_unit_items": """
            CREATE TABLE IF NOT EXISTS handout_unit_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                unit_id INTEGER NOT NULL,
                step TEXT NOT NULL,
                order_index INTEGER NOT NULL DEFAULT 0,
                question_id INTEGER NOT NULL,
                difficulty TEXT NOT NULL DEFAULT '',
                role_note TEXT NOT NULL DEFAULT '',
                work_lines INTEGER NOT NULL DEFAULT 8,
                hint TEXT NOT NULL DEFAULT '',
                probe TEXT NOT NULL DEFAULT '',
                teach_note TEXT NOT NULL DEFAULT '',
                source_note TEXT NOT NULL DEFAULT '',
                UNIQUE(unit_id, question_id)
            )""",
        "handout_lessons": """
            CREATE TABLE IF NOT EXISTS handout_lessons (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_id INTEGER,
                student_name TEXT NOT NULL DEFAULT '',
                grade TEXT NOT NULL DEFAULT '',
                title TEXT NOT NULL,
                lesson_date TEXT NOT NULL,
                unit_ids_json TEXT NOT NULL DEFAULT '[]',
                review_json TEXT NOT NULL DEFAULT '{}',
                intake_json TEXT NOT NULL DEFAULT '{}',
                overrides_json TEXT NOT NULL DEFAULT '{}',
                status TEXT NOT NULL DEFAULT 'draft',
                docx_path TEXT NOT NULL DEFAULT '',
                pdf_path TEXT NOT NULL DEFAULT '',
                page_count INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )""",
        "handout_notes": """
            CREATE TABLE IF NOT EXISTS handout_notes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question_id INTEGER NOT NULL,
                unit_id INTEGER,
                lesson_id INTEGER,
                student_id INTEGER,
                kind TEXT NOT NULL DEFAULT 'prep',
                body_md TEXT NOT NULL DEFAULT '',
                ink_json TEXT NOT NULL DEFAULT '{}',
                ink_png_path TEXT NOT NULL DEFAULT '',
                tags_json TEXT NOT NULL DEFAULT '[]',
                error_tags_json TEXT NOT NULL DEFAULT '[]',
                synced_at TEXT,
                created_at TEXT NOT NULL DEFAULT (datetime('now')),
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )""",
        "handout_concept_texts": """
            CREATE TABLE IF NOT EXISTS handout_concept_texts (
                concept_id TEXT PRIMARY KEY,
                text TEXT NOT NULL DEFAULT '',
                source TEXT NOT NULL DEFAULT 'manual',
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )""",
        "handout_figure_picks": """
            CREATE TABLE IF NOT EXISTS handout_figure_picks (
                question_id INTEGER PRIMARY KEY,
                image_name TEXT NOT NULL,
                updated_at TEXT NOT NULL DEFAULT (datetime('now'))
            )""",
    }
    for ddl in tables.values():
        connection.exec_driver_sql(ddl)

    statements = (
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_handout_units_published "
        "ON handout_units(concept_id, level_band) WHERE status = 'published'",
        "CREATE INDEX IF NOT EXISTS idx_handout_units_concept ON handout_units(concept_id, level_band)",
        "CREATE INDEX IF NOT EXISTS idx_handout_items_unit ON handout_unit_items(unit_id, step, order_index)",
        "CREATE INDEX IF NOT EXISTS idx_handout_lessons_student ON handout_lessons(student_id, lesson_date)",
        "CREATE INDEX IF NOT EXISTS idx_handout_notes_q ON handout_notes(question_id, created_at DESC)",
        "CREATE INDEX IF NOT EXISTS idx_handout_notes_student ON handout_notes(student_id, created_at DESC)",
    )
    for sql in statements:
        connection.exec_driver_sql(sql)
    outline_scope_stats = _ensure_handout_outline_scope(connection)

    # BKT 答题事件表可能尚未建立（例如空库/测试库），索引按需创建
    has_attempts = connection.exec_driver_sql(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='bkt_attempt_events'"
    ).fetchone()
    if has_attempts:
        connection.exec_driver_sql(
            "CREATE INDEX IF NOT EXISTS idx_bkt_attempt_student_question "
            "ON bkt_attempt_events(student_id, question_id, answered_at_ms)"
        )

    stats = {
        "handout_tables": len(tables),
        "handout_groups_seeded": _seed_handout_groups(connection),
        "handout_theme_seeded": _seed_handout_theme(connection),
    }
    stats.update(outline_scope_stats)
    stats.update(_ensure_handout_wrong_question_schema(connection))
    stats.update(_ensure_finished_handouts_schema(connection))
    stats.update(_ensure_custom_outline_schema(connection))
    stats.update(_ensure_handout_doc_schema(connection))

    return stats


def _upgrade_derived_schema(engine: Engine, *, from_version: int, target_version: int = LATEST_SCHEMA_VERSION) -> dict[str, int]:
    """Upgrade v2-v5 databases with TikZ fields and the current derived table."""

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        transaction_started = False
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            transaction_started = True
            locked_version = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())
            if locked_version != from_version:
                raise RuntimeError(f"数据库版本在迁移期间改变: {locked_version}，请重新启动")
            stats = _ensure_tikz_asset_columns(connection)
            stats.update(_ensure_figure_layout_columns(connection))
            stats.update(_ensure_knowledge_schema(connection))
            stats.update(_ensure_labeling_schema(connection))
            stats.update(_ensure_formula_error_ignore_column(connection))
            stats.update(_ensure_format_review_schema(connection))
            stats.update(_ensure_student_schema(connection))
            stats.update(_ensure_student_bkt_excluded_column(connection))
            stats.update(_ensure_game_schema(connection))
            stats.update(_ensure_student_workflow_schema(connection))
            stats.update(_ensure_game_economy_schema(connection))
            stats.update(_ensure_game_portal_schema(connection))
            stats.update(_ensure_game_mail_schema(connection))
            stats.update(_ensure_game_dungeon_publication_schema(connection))
            stats.update(_ensure_game_run_feedback_schema(connection))
            stats.update(_ensure_question_issue_report_schema(connection))
            stats.update(_ensure_lesson_plan_schema(connection))
            stats.update(_ensure_game_v5_combat_schema(connection))
            stats.update(_ensure_student_progress_schema(connection))
            stats.update(_ensure_student_lesson_feedback_schema(connection))
            stats.update(_ensure_growth_timeline_schema(connection))
            stats.update(_ensure_student_diagnosis_schema(connection))
            stats.update(_ensure_student_exam_paper_schema(connection))
            stats.update(_ensure_bkt_schema(connection))
            stats.update(_ensure_bkt_teacher_calibration_schema(connection))
            stats.update(_ensure_bkt_daily_automation_schema(connection))
            stats.update(_ensure_cloud_sync_columns(connection))
            stats.update(_ensure_ai_question_schema(connection))
            stats.update(_ensure_question_difficulty_schema(connection))
            stats.update(_ensure_question_favorite_column(connection))
            stats.update(_ensure_question_source_file_column(connection))
            stats["added_question_fingerprints"] = (
                _ensure_question_fingerprint_table(connection)
            )
            _validate_figure_layout_schema(connection)
            _validate_formula_error_ignore_schema(connection)
            _validate_format_review_schema(connection)
            _validate_question_favorite_schema(connection)
            _validate_question_source_file_schema(connection)
            _validate_student_schema(connection)
            connection.exec_driver_sql(f"PRAGMA user_version={target_version}")
            connection.exec_driver_sql("COMMIT")
            transaction_started = False
            return stats
        except Exception:
            if transaction_started:
                connection.exec_driver_sql("ROLLBACK")
            raise


def _upgrade_v6_or_v7_fingerprint_schema(
    engine: Engine,
    *,
    from_version: int,
) -> dict[str, int]:
    """Upgrade v6/v7 indexes, v8 text bands, and the v9 figure layout."""

    if from_version not in {6, 7}:
        raise ValueError(f"unsupported fingerprint schema upgrade: {from_version}")

    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        transaction_started = False
        try:
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            transaction_started = True
            locked_version = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())
            if locked_version != from_version:
                raise RuntimeError(f"数据库版本在迁移期间改变: {locked_version}，请重新启动")
            _validate_question_fingerprint_schema(
                connection,
                expected_columns=(
                    V6_QUESTION_FINGERPRINT_COLUMNS
                    if from_version == 6
                    else V7_QUESTION_FINGERPRINT_COLUMNS
                ),
                expected_indexes=(
                    V6_QUESTION_FINGERPRINT_INDEXES
                    if from_version == 6
                    else V7_QUESTION_FINGERPRINT_INDEXES
                ),
            )
            rebuilt_indexes = 0
            if from_version == 6:
                for index_name, columns in V7_QUESTION_FINGERPRINT_INDEXES.items():
                    if index_name == "idx_question_fingerprints_exact":
                        continue
                    connection.exec_driver_sql(f'DROP INDEX "{index_name}"')
                    connection.exec_driver_sql(
                        f'CREATE INDEX "{index_name}" ON question_fingerprints '
                        f"({', '.join(columns)})"
                    )
                    rebuilt_indexes += 1

            for band_no in range(8):
                connection.exec_driver_sql(
                    "ALTER TABLE question_fingerprints "
                    f"ADD COLUMN text_band{band_no} VARCHAR(16) "
                    "NOT NULL DEFAULT ''"
                )

            added_text_indexes = 0
            for band_no in range(8):
                index_name = f"idx_question_fingerprints_text_band{band_no}"
                columns = QUESTION_FINGERPRINT_INDEXES[index_name]
                connection.exec_driver_sql(
                    f'CREATE INDEX "{index_name}" ON question_fingerprints '
                    f"({', '.join(columns)})"
                )
                added_text_indexes += 1
            _validate_question_fingerprint_schema(connection)
            figure_layout_stats = _ensure_figure_layout_columns(connection)
            knowledge_stats = _ensure_knowledge_schema(connection)
            labeling_stats = _ensure_labeling_schema(connection)
            formula_error_ignore_stats = _ensure_formula_error_ignore_column(connection)
            format_review_stats = _ensure_format_review_schema(connection)
            favorite_stats = _ensure_question_favorite_column(connection)
            _ensure_student_schema(connection)
            _ensure_game_schema(connection)
            workflow_stats = _ensure_student_workflow_schema(connection)
            game_economy_stats = _ensure_game_economy_schema(connection)
            game_portal_stats = _ensure_game_portal_schema(connection)
            game_mail_stats = _ensure_game_mail_schema(connection)
            dungeon_publication_stats = _ensure_game_dungeon_publication_schema(connection)
            issue_report_stats = _ensure_question_issue_report_schema(connection)
            progress_stats = _ensure_student_progress_schema(connection)
            feedback_stats = _ensure_student_lesson_feedback_schema(connection)
            diagnosis_stats = _ensure_student_diagnosis_schema(connection)
            bkt_stats = _ensure_bkt_schema(connection)
            bkt_stats.update(_ensure_bkt_teacher_calibration_schema(connection))
            cloud_stats = _ensure_cloud_sync_columns(connection)
            ai_question_stats = _ensure_ai_question_schema(connection)
            difficulty_stats = _ensure_question_difficulty_schema(connection)
            source_file_stats = _ensure_question_source_file_column(connection)
            _validate_figure_layout_schema(connection)
            _validate_formula_error_ignore_schema(connection)
            _validate_format_review_schema(connection)
            _validate_question_favorite_schema(connection)
            _validate_question_source_file_schema(connection)
            connection.exec_driver_sql(f"PRAGMA user_version={_LEGACY_UPGRADE_CHECKPOINT}")
            connection.exec_driver_sql("COMMIT")
            transaction_started = False
            return {
                "rebuilt_question_fingerprint_indexes": rebuilt_indexes,
                "added_question_fingerprint_text_columns": 8,
                "added_question_fingerprint_text_indexes": added_text_indexes,
                **figure_layout_stats,
                **knowledge_stats,
                **labeling_stats,
                **formula_error_ignore_stats,
                **format_review_stats,
                **favorite_stats,
                **workflow_stats,
                **game_economy_stats,
                **game_portal_stats,
                **game_mail_stats,
                **dungeon_publication_stats,
                **issue_report_stats,
                **progress_stats,
                **feedback_stats,
                **diagnosis_stats,
                **bkt_stats,
                **cloud_stats,
                **ai_question_stats,
                **difficulty_stats,
            }
        except Exception:
            if transaction_started:
                connection.exec_driver_sql("ROLLBACK")
            raise


def _validate_xkw_schema(connection) -> None:
    """Validate versioned objects without silently recreating missing objects."""
    from mathbank.xkw_schema import validate_schema
    validate_schema(connection)


def _upgrade_xkw(connection, *, legacy_source_version=None) -> dict:
    from mathbank.xkw_migration import upgrade_v62

    # A v62 database cannot contain any partial, possibly populated v63 objects.
    if connection.exec_driver_sql(
        "SELECT 1 FROM sqlite_master WHERE name GLOB 'xkw_*' LIMIT 1"
    ).first():
        raise RuntimeError('Unexpected XKW objects in schema v62')
    result = upgrade_v62(connection, legacy_source_version=legacy_source_version)
    _validate_xkw_schema(connection)
    return result


def migrate_database(
    engine: Engine,
    *,
    pre_migration_backup: Path | None = None,
) -> dict[str, object]:
    """Upgrade the connected SQLite database and fail loudly on errors."""

    current = schema_version(engine)
    if current > LATEST_SCHEMA_VERSION:
        raise RuntimeError(
            f"数据库版本 {current} 高于程序支持版本 {LATEST_SCHEMA_VERSION}，请升级程序。"
        )
    table_names = set(inspect(engine).get_table_names())
    if current in {61, 62, LATEST_SCHEMA_VERSION}:
        backup = (pre_migration_backup or create_pre_migration_backup(
            engine, from_version=current, to_version=LATEST_SCHEMA_VERSION
        )) if current < LATEST_SCHEMA_VERSION else None
        if current < LATEST_SCHEMA_VERSION and _database_path(engine) is not None and backup is None:
            raise RuntimeError('迁移前数据库快照未创建')
        if not REQUIRED_TABLES.issubset(table_names):
            missing = ", ".join(sorted(REQUIRED_TABLES - table_names))
            raise RuntimeError(f"数据库结构不完整，缺少必要数据表: {missing}")
        difficulty_backup = None
        difficulty_stats = {}
        if current == LATEST_SCHEMA_VERSION:
            with engine.connect() as connection:
                _validate_finished_handout_link_schema(connection)
                _validate_xkw_schema(connection)
                from mathbank.xkw_migration import validate_xkw_foreign_keys
                validate_xkw_foreign_keys(connection)
            difficulty_stats, difficulty_backup = _upgrade_current_question_difficulty_column(
                engine, schema_version=current
            )
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            locked_version = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())
            if locked_version not in (61, 62, LATEST_SCHEMA_VERSION) or locked_version < current:
                raise RuntimeError(f"数据库版本在迁移期间改变: {locked_version}")
            if locked_version >= 62:
                _validate_finished_handout_link_schema(connection)
            if locked_version == LATEST_SCHEMA_VERSION:
                _validate_xkw_schema(connection)
            if locked_version == LATEST_SCHEMA_VERSION:
                from mathbank.xkw_migration import validate_xkw_foreign_keys
                preserved_legacy_orphans = validate_xkw_foreign_keys(connection)
            elif connection.exec_driver_sql('PRAGMA foreign_key_check').first():
                raise RuntimeError('existing foreign key violations prevent migration')
            else:
                preserved_legacy_orphans = 0
            if current == 61:
                difficulty_stats = _ensure_question_difficulty_schema(connection)
            student_practice_stats = _ensure_student_practice_level_column(connection)
            source_file_stats = _ensure_question_source_file_column(connection)
            bkt_exclusion_stats = _ensure_student_bkt_excluded_column(connection)
            progress_kind_stats = _ensure_student_progress_kind_column(connection)
            game_v5_stats = _ensure_game_v5_combat_schema(connection)
            bkt_stats = _ensure_bkt_schema(connection)
            bkt_stats.update(_ensure_bkt_teacher_calibration_schema(connection))
            automation_stats = _ensure_bkt_daily_automation_schema(connection)
            run_feedback_stats = _ensure_game_run_feedback_schema(connection)
            issue_report_stats = _ensure_question_issue_report_schema(connection)
            exam_paper_stats = _ensure_student_exam_paper_schema(connection)
            handout_wrong_stats = _ensure_handout_wrong_question_schema(connection)
            handout_outline_stats = _ensure_handout_outline_scope(connection)
            finished_handouts_stats = _ensure_finished_handouts_schema(connection)
            custom_outline_stats = _ensure_custom_outline_schema(connection)
            handout_doc_stats = _ensure_handout_doc_schema(connection)
            lesson_plan_stats = _ensure_lesson_plan_schema(connection)
            growth_timeline_stats = _ensure_growth_timeline_schema(connection)

            # Keep the current schema self-healing when a compatible model
            # column was added alongside a release without a version bump.
            asset_columns = {
                row[1]
                for row in connection.exec_driver_sql('PRAGMA table_info("game_assets")').fetchall()
            }
            if "upgrade_progress" not in asset_columns:
                connection.exec_driver_sql(
                    'ALTER TABLE game_assets ADD COLUMN "upgrade_progress" INTEGER NOT NULL DEFAULT 0'
                )
            fixed_run_columns = {
                row[1]
                for row in connection.exec_driver_sql('PRAGMA table_info("fixed_dungeon_runs")').fetchall()
            }
            if "matchup_formula_version" not in fixed_run_columns:
                connection.exec_driver_sql(
                    'ALTER TABLE fixed_dungeon_runs ADD COLUMN "matchup_formula_version" INTEGER NOT NULL DEFAULT 1'
                )
            # A reset can recreate an empty ORM schema while SQLite keeps the
            # latest user_version. These derived indexes are not ORM metadata,
            # so rebuild them only for that empty-database case. Non-empty
            # databases continue through strict validation and fail closed.
            question_count = int(
                connection.exec_driver_sql("SELECT COUNT(*) FROM questions").scalar_one()
            )
            if question_count == 0:
                connection.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS idx_question_format_index_mask "
                    "ON question_format_index (issue_mask, question_id)"
                )
                connection.exec_driver_sql(
                    "CREATE INDEX IF NOT EXISTS idx_question_format_index_assets "
                    "ON question_format_index (asset_count, question_id)"
                )
            _validate_question_fingerprint_schema(connection)
            _validate_figure_layout_schema(connection)
            _validate_formula_error_ignore_schema(connection)
            _validate_format_review_schema(connection)
            _validate_question_favorite_schema(connection)
            _validate_question_source_file_schema(connection)
            _validate_student_schema(connection)
            _validate_labeling_schema(connection)
            link_stats = {}
            if locked_version == 61:
                link_stats = _ensure_finished_handout_link_schema(connection)
                connection.exec_driver_sql('PRAGMA user_version=62')
            if locked_version < LATEST_SCHEMA_VERSION:
                _upgrade_xkw(connection)
        return {
            "from_version": current,
            "to_version": LATEST_SCHEMA_VERSION,
            "backup": str(backup or difficulty_backup) if (backup or difficulty_backup) else None,
            "preserved_legacy_orphans": preserved_legacy_orphans,
            **link_stats,
            **difficulty_stats,
            **student_practice_stats,
            **source_file_stats,
            **bkt_exclusion_stats,
            **progress_kind_stats,
            **game_v5_stats,
            **bkt_stats,
            **automation_stats,
            **run_feedback_stats,
            **issue_report_stats,
            **exam_paper_stats,
            **handout_wrong_stats,
            **handout_outline_stats,
            **finished_handouts_stats,
            **custom_outline_stats,
            **handout_doc_stats,
            **lesson_plan_stats,
            **growth_timeline_stats,

        }

    if not table_names:
        # A caller may version an empty database immediately before creating the
        # current ORM metadata.
        with engine.begin() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.exec_driver_sql("BEGIN IMMEDIATE")
            locked_version = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())
            if locked_version == LATEST_SCHEMA_VERSION:
                _validate_finished_handout_link_schema(connection)
                _validate_xkw_schema(connection)
                from mathbank.xkw_migration import validate_xkw_foreign_keys
                validate_xkw_foreign_keys(connection)
            elif locked_version == current == 0:
                _ensure_game_resource_admin_schema(connection)
                _ensure_finished_handout_link_schema(connection)
                connection.exec_driver_sql('PRAGMA user_version=62')
                _upgrade_xkw(connection)
            else:
                raise RuntimeError(f"数据库版本在迁移期间改变: {locked_version}")
        return {"from_version": current, "to_version": LATEST_SCHEMA_VERSION, "backup": None}
    if not LEGACY_REQUIRED_TABLES.issubset(table_names):
        missing = ", ".join(sorted(LEGACY_REQUIRED_TABLES - table_names))
        raise RuntimeError(f"数据库结构不完整，缺少必要数据表: {missing}")

    backup = pre_migration_backup or create_pre_migration_backup(
        engine, from_version=current, to_version=LATEST_SCHEMA_VERSION
    )
    if _database_path(engine) is not None and backup is None:
        raise RuntimeError('迁移前数据库快照未创建')
    if current < 2:
        stats = _rebuild_relationship_tables(engine, from_version=current)
    elif current in {6, 7}:
        stats = _upgrade_v6_or_v7_fingerprint_schema(
            engine,
            from_version=current,
        )
    else:
        # Keep the established v8 -> v9 figure-layout migration contract.
        # The next startup upgrades v9 to the normalized student workflow.
        stats = _upgrade_derived_schema(engine, from_version=current, target_version=9 if current == 8 else _LEGACY_UPGRADE_CHECKPOINT)
        if current == 8:
            stats["workflow_tables_pending_next_start"] = True
            return {
                "from_version": current,
                "to_version": 9,
                "backup": str(backup) if backup else None,
                **stats,
            }
    with engine.begin() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.exec_driver_sql("BEGIN IMMEDIATE")
        locked_version = int(connection.exec_driver_sql("PRAGMA user_version").scalar_one())
        if locked_version != _LEGACY_UPGRADE_CHECKPOINT:
            raise RuntimeError(f"数据库版本在迁移期间改变: {locked_version}，请重新启动")
        resource_admin_stats = _ensure_game_resource_admin_schema(connection)
        armor_fragment_stats = _ensure_game_armor_rarity_fragment_schema(connection)
        game_v5_stats = _ensure_game_v5_combat_schema(connection)
        automation_stats = _ensure_bkt_daily_automation_schema(connection)
        exam_paper_stats = _ensure_student_exam_paper_schema(connection)
        pet_food_stats = _migrate_pet_food_v8(connection)
        handout_stats = _ensure_handout_schema(connection)
        source_file_stats = _ensure_question_source_file_column(connection)
        issue_report_stats = _ensure_question_issue_report_schema(connection)
        progress_kind_stats = _ensure_student_progress_kind_column(connection)
        lesson_plan_stats = _ensure_lesson_plan_schema(connection)
        growth_timeline_stats = _ensure_growth_timeline_schema(connection)
        link_stats = _ensure_finished_handout_link_schema(connection)
        connection.exec_driver_sql('PRAGMA user_version=62')
        xkw_stats = _upgrade_xkw(connection, legacy_source_version=current)
    stats.update(link_stats)
    stats['preserved_legacy_orphans'] = xkw_stats['preserved_legacy_orphans']
    stats.update(resource_admin_stats)
    stats.update(armor_fragment_stats)
    stats.update(game_v5_stats)
    stats.update(automation_stats)
    stats.update(exam_paper_stats)
    stats.update(source_file_stats)
    stats.update(pet_food_stats)
    stats.update(handout_stats)
    stats.update(issue_report_stats)
    stats.update(progress_kind_stats)
    stats.update(lesson_plan_stats)
    stats.update(growth_timeline_stats)
    return {
        "from_version": current,
        "to_version": LATEST_SCHEMA_VERSION,
        "backup": str(backup) if backup else None,
        **stats,
    }
