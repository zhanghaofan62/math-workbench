import datetime
import sqlite3
import json
import uuid
from pathlib import Path
from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
    text,
)
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from sqlalchemy.orm import Session as SQLAlchemySession
from sqlalchemy.pool import NullPool
from mathbank.paths import DATABASE_FILE, sqlite_url
from mathbank.question_types import normalize_section_order


FIGURE_ALIGN_VALUES = frozenset({"right", "center", "bottom_left", "bottom_right"})
FIGURE_SIZE_VALUES = frozenset({"auto", "small", "medium", "large"})


def normalize_figure_size(value) -> str:
    """Return the persisted figure-size enum or its safe default."""

    normalized = str(value or "").strip()
    return normalized if normalized in FIGURE_SIZE_VALUES else "auto"


# SQLite Database URL
SQLALCHEMY_DATABASE_URL = sqlite_url(DATABASE_FILE)

engine = create_engine(
    SQLALCHEMY_DATABASE_URL,
    connect_args={"check_same_thread": False},
    # SQLite is a local single-user store. Short-lived connections avoid a
    # QueuePool waiter blocking question detail requests behind stale sessions.
    poolclass=NullPool,
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


@event.listens_for(Engine, "connect")
def _configure_sqlite_connection(dbapi_connection, _connection_record):
    """Apply relational safety settings to every SQLite connection."""

    if not isinstance(dbapi_connection, sqlite3.Connection):
        return
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def _utcnow_naive():
    """Return UTC without tzinfo for the existing SQLite DateTime columns."""

    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def configure_sqlite_wal(database_engine: Engine) -> str | None:
    """Prefer WAL, but keep a local single-user database usable with DELETE."""

    database_name = database_engine.url.database
    if not database_name or database_name == ":memory:":
        return None
    wal_error = None
    try:
        with database_engine.connect().execution_options(
            isolation_level="AUTOCOMMIT"
        ) as connection:
            mode = str(
                connection.exec_driver_sql("PRAGMA journal_mode=WAL").scalar_one()
            ).lower()
            if mode == "wal":
                connection.exec_driver_sql("PRAGMA synchronous=NORMAL")
                connection.exec_driver_sql("PRAGMA wal_autocheckpoint=1000")
            else:
                wal_error = f"journal_mode returned {mode}"
    except SQLAlchemyError as exc:
        mode = ""
        wal_error = f"{type(exc).__name__}: {exc}"

    if mode != "wal":
        try:
            with database_engine.connect().execution_options(
                isolation_level="AUTOCOMMIT"
            ) as connection:
                mode = str(
                    connection.exec_driver_sql("PRAGMA journal_mode=DELETE").scalar_one()
                ).lower()
                if mode != "delete":
                    raise RuntimeError(
                        f"SQLite 无法启用 WAL 或 DELETE 日志模式，当前模式: {mode}"
                    )
                connection.exec_driver_sql("PRAGMA synchronous=FULL")
        except SQLAlchemyError as exc:
            raise RuntimeError("SQLite WAL 降级至 DELETE 模式失败") from exc
        print(
            "[Database Warning] WAL mode is unavailable; using the safer "
            f"single-user DELETE journal fallback ({wal_error}).",
            flush=True,
        )
    try:
        Path(database_name).resolve().chmod(0o600)
    except OSError:
        pass
    return mode

class Question(Base):
    __tablename__ = "questions"

    id = Column(Integer, primary_key=True, index=True)
    content = Column(Text, nullable=False)  # 题干 (LaTeX + markdown)
    question_type = Column(String(50), default="single_choice", index=True)  # single_choice, multi_choice, fill_in_blank, detailed_answer
    category_compulsory = Column(String(100), default="", index=True)  # 必修/选修/选择性必修
    category_chapter = Column(String(100), default="", index=True)  # 章节
    category_knowledge = Column(String(100), default="", index=True)  # 知识点
    difficulty = Column(String(50), default="level_3", index=True)
    expected_solve_rate = Column(Float, nullable=True)
    difficulty_model_confidence = Column(Float, nullable=True)
    difficulty_review_status = Column(String(30), nullable=True, index=True)
    difficulty_review_reason = Column(Text, nullable=False, default="")
    difficulty_candidate_solve_rate = Column(Float, nullable=True)
    difficulty_candidate_level = Column(String(30), nullable=False, default="")
    is_favorite = Column(Boolean, nullable=False, default=False, server_default="0", index=True)
    source = Column(String(200), default="")  # 来源
    source_file = Column(String(255), nullable=False, default="")  # 题目所在文件（第二种来源）
    answer_markdown = Column(Text, default="")  # 答案与解析 (LaTeX + markdown)
    review = Column(Text, default="")  # 评述 (允许空白)
    association_group_id = Column(String(100), default="", index=True)  # 关联题目分组ID (支持传递关系)
    _image_paths = Column(Text, default="[]", name="image_paths")  # 以JSON字符串形式存储相对路径列表
    tikz_code = Column(Text, default="")  # TikZ 几何绘图源代码
    tikz_reference_image_path = Column(Text, default="")  # 题干 TikZ 自动重绘时的原题参考图
    _content_tikz_assets = Column(Text, default="[]", name="content_tikz_assets")  # 题干多图 TikZ 源码与渲染图映射
    _answer_tikz_assets = Column(Text, default="[]", name="answer_tikz_assets")  # 解答多图 TikZ 源码与渲染图映射
    figure_align = Column(String(50), default="right")  # 插图排版位置: right (题干右侧), center (下方居中), bottom_left (下方居左), bottom_right (下方居右)
    figure_align_custom = Column(
        Boolean, nullable=False, default=False, server_default="0"
    )  # 是否由用户明确选择过插图位置
    figure_size = Column(
        String(20), nullable=False, default="auto", server_default="auto"
    )  # 题末可分离插图尺寸: auto, small, medium, large
    tags = Column(Text, default="")  # 自定义标签 (逗号分隔或字符串)
    usage_count = Column(Integer, default=0, index=True)  # 组卷引用次数
    primary_knowledge_point_id = Column(String(100), default="", index=True)
    knowledge_confirmed = Column(Boolean, nullable=False, default=False, server_default="0")
    formula_error_ignored = Column(
        Boolean, nullable=False, default=False, server_default="0"
    )  # 人工确认公式无误后，跳过后续格式筛选
    format_reviewed_hash = Column(
        String(64), nullable=False, default="", server_default=""
    )  # 人工保存确认时对应的题目内容版本
    format_revision_hash = Column(
        String(64), nullable=False, default="", server_default=""
    )  # 格式诊断缓存所对应的题目内容版本
    created_at = Column(DateTime, default=_utcnow_naive)
    knowledge_points = relationship(
        "QuestionKnowledgePoint",
        cascade="all, delete-orphan",
        passive_deletes=True,
        order_by="QuestionKnowledgePoint.is_primary.desc(), QuestionKnowledgePoint.id.asc()",
    )

    @property
    def image_paths(self):
        try:
            value = json.loads(self._image_paths)
            return value if isinstance(value, list) else []
        except Exception:
            return []

    @image_paths.setter
    def image_paths(self, value):
        if isinstance(value, list):
            self._image_paths = json.dumps(value)
        else:
            self._image_paths = "[]"

    @property
    def answer_tikz_assets(self):
        try:
            value = json.loads(self._answer_tikz_assets or "[]")
            return value if isinstance(value, list) else []
        except Exception:
            return []

    @answer_tikz_assets.setter
    def answer_tikz_assets(self, value):
        if isinstance(value, list):
            self._answer_tikz_assets = json.dumps(value, ensure_ascii=False)
        else:
            self._answer_tikz_assets = "[]"

    @property
    def content_tikz_assets(self):
        try:
            value = json.loads(self._content_tikz_assets or "[]")
            return value if isinstance(value, list) else []
        except Exception:
            return []

    @content_tikz_assets.setter
    def content_tikz_assets(self, value):
        if isinstance(value, list):
            self._content_tikz_assets = json.dumps(value, ensure_ascii=False)
        else:
            self._content_tikz_assets = "[]"

    @property
    def display_image_paths(self):
        """Return question figures while keeping AI-only references hidden."""

        hidden_references = {
            str(self.tikz_reference_image_path or "").strip()
        }
        for asset in [*self.content_tikz_assets, *self.answer_tikz_assets]:
            if not isinstance(asset, dict):
                continue
            reference = str(asset.get("reference_image_path") or "").strip()
            if reference:
                hidden_references.add(reference)
        hidden_references.discard("")
        return [path for path in self.image_paths if path not in hidden_references]

    def to_dict(self):
        knowledge_points = [item.to_dict() for item in self.knowledge_points]
        return {
            "id": self.id,
            "content": self.content or "",
            "question_type": self.question_type or "single_choice",
            "category_compulsory": self.category_compulsory or "",
            "category_chapter": self.category_chapter or "",
            "category_knowledge": self.category_knowledge or "",
            "difficulty": self.difficulty,
            "expected_solve_rate": self.expected_solve_rate,
            "difficulty_model_confidence": self.difficulty_model_confidence,
            "difficulty_review_status": self.difficulty_review_status,
            "difficulty_review_reason": self.difficulty_review_reason or "",
            "difficulty_candidate_solve_rate": self.difficulty_candidate_solve_rate,
            "difficulty_candidate_level": self.difficulty_candidate_level or "",
            "is_favorite": bool(self.is_favorite),
            "source": self.source or "",
            "source_file": self.source_file or "",
            "answer_markdown": self.answer_markdown or "",
            "has_answer": bool((self.answer_markdown or "").strip()),
            "review": self.review or "",
            "association_group_id": self.association_group_id or "",
            "image_paths": self.display_image_paths,
            "tikz_code": self.tikz_code or "",
            "tikz_reference_image_path": self.tikz_reference_image_path or "",
            "content_tikz_assets": self.content_tikz_assets,
            "answer_tikz_assets": self.answer_tikz_assets,
            "figure_align": self.figure_align or "right",
            "figure_align_custom": bool(self.figure_align_custom),
            "figure_size": normalize_figure_size(self.figure_size),
            "tags": self.tags or "",
            "primary_knowledge_point_id": self.primary_knowledge_point_id or "",
            "knowledge_confirmed": bool(self.knowledge_confirmed),
            "formula_error_ignored": bool(self.formula_error_ignored),
            "knowledge_points": knowledge_points,
            "usage_count": self.usage_count or 0,
            "created_at": (self.created_at.isoformat() + "Z") if self.created_at else None
        }

    def to_summary_dict(self):
        knowledge_points = [item.to_dict() for item in self.knowledge_points]
        return {
            "id": self.id,
            "content": self.content or "",
            "question_type": self.question_type or "single_choice",
            "category_compulsory": self.category_compulsory or "",
            "category_chapter": self.category_chapter or "",
            "category_knowledge": self.category_knowledge or "",
            "difficulty": self.difficulty,
            "expected_solve_rate": self.expected_solve_rate,
            "difficulty_model_confidence": self.difficulty_model_confidence,
            "difficulty_review_status": self.difficulty_review_status,
            "difficulty_review_reason": self.difficulty_review_reason or "",
            "difficulty_candidate_solve_rate": self.difficulty_candidate_solve_rate,
            "difficulty_candidate_level": self.difficulty_candidate_level or "",
            "is_favorite": bool(self.is_favorite),
            "source": self.source or "",
            "source_file": self.source_file or "",
            "has_answer": bool((self.answer_markdown or "").strip()),
            "association_group_id": self.association_group_id or "",
            "image_paths": self.display_image_paths,
            "tikz_code": self.tikz_code or "",
            "figure_align": self.figure_align or "right",
            "figure_align_custom": bool(self.figure_align_custom),
            "figure_size": normalize_figure_size(self.figure_size),
            "tags": self.tags or "",
            "primary_knowledge_point_id": self.primary_knowledge_point_id or "",
            "knowledge_confirmed": bool(self.knowledge_confirmed),
            "formula_error_ignored": bool(self.formula_error_ignored),
            "knowledge_points": knowledge_points,
            "usage_count": self.usage_count or 0,
            "created_at": (self.created_at.isoformat() + "Z") if self.created_at else None
        }


@event.listens_for(SQLAlchemySession, "before_flush")
def _stamp_question_format_revision(session, _flush_context, _instances):
    from mathbank.format_checker import question_format_revision

    for item in session.new.union(session.dirty):
        if isinstance(item, Question):
            item.format_revision_hash = question_format_revision(item)


class QuestionKnowledgePoint(Base):
    """Validated leaf knowledge points assigned to a question."""

    __tablename__ = "question_knowledge_points"

    __table_args__ = (
        UniqueConstraint("question_id", "point_id", name="uq_question_knowledge_point"),
        Index("idx_question_knowledge_points_point", "point_id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    point_id = Column(String(100), nullable=False, index=True)
    is_primary = Column(Boolean, nullable=False, default=False, server_default="0")

    def to_dict(self):
        payload = {"id": self.point_id, "is_primary": bool(self.is_primary)}
        try:
            from mathbank.knowledge_outline import node_index

            point = node_index().get(self.point_id)
            if point:
                payload.update(
                    {
                        "title": point["title"],
                        "path": point["path"],
                        "path_text": point["path_text"],
                        "system": point["system"],
                    }
                )
        except Exception:
            pass
        return payload

class QuestionCurriculum(Base):
    __tablename__ = "question_curriculums"

    __table_args__ = (
        UniqueConstraint(
            "question_id",
            "version_code",
            name="uq_question_curriculum_version",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    version_code = Column(String(50), index=True, nullable=False)  # 'A', 'B', 'S'
    compulsory = Column(String(100), default="", index=True)
    chapter = Column(String(100), default="", index=True)
    knowledge = Column(String(100), default="", index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "question_id": self.question_id,
            "version_code": self.version_code,
            "compulsory": self.compulsory,
            "chapter": self.chapter,
            "knowledge": self.knowledge
        }


class K12Node(Base):
    """Imported K12 graph node; the source graph is kept versioned locally."""

    __tablename__ = "k12_nodes"

    __table_args__ = (
        UniqueConstraint("source_id", "graph_version", name="uq_k12_node_graph_version"),
        Index("idx_k12_nodes_type", "node_type", "grade", "name"),
    )

    id = Column(String(160), primary_key=True)
    source_id = Column(String(120), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, index=True)
    node_type = Column(String(30), nullable=False, index=True)
    name = Column(String(255), nullable=False, index=True)
    grade = Column(String(40), nullable=False, default="", index=True)
    properties_json = Column(Text, nullable=False, default="{}")
    imported_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    @property
    def properties(self):
        try:
            value = json.loads(self.properties_json or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def to_dict(self):
        return {
            "id": self.id,
            "graph_version": self.graph_version,
            "node_type": self.node_type,
            "name": self.name,
            "grade": self.grade or "",
            "properties": self.properties,
        }


class K12Edge(Base):
    """Imported relation between two K12 nodes."""

    __tablename__ = "k12_edges"

    __table_args__ = (
        UniqueConstraint("source_id", "target_id", "relation", "graph_version", name="uq_k12_edge_version"),
        Index("idx_k12_edges_source", "source_id", "relation"),
        Index("idx_k12_edges_target", "target_id", "relation"),
    )

    id = Column(Integer, primary_key=True, index=True)
    source_id = Column(String(160), nullable=False, index=True)
    target_id = Column(String(160), nullable=False, index=True)
    relation = Column(String(50), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, index=True)
    properties_json = Column(Text, nullable=False, default="{}")

    @property
    def properties(self):
        try:
            value = json.loads(self.properties_json or "{}")
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    def to_dict(self):
        return {
            "source_id": self.source_id,
            "target_id": self.target_id,
            "relation": self.relation,
            "graph_version": self.graph_version,
            "properties": self.properties,
        }


class BKTAttemptEvent(Base):
    """Immutable, idempotent snapshot of an eligible K12 answer event."""

    __tablename__ = "bkt_attempt_events"
    __table_args__ = (
        UniqueConstraint("source_table", "source_attempt_id", name="uq_bkt_attempt_source"),
        Index("idx_bkt_attempt_student_skill_order", "student_id", "skill_id", "answered_at_ms", "id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    source_table = Column(String(80), nullable=False)
    source_attempt_id = Column(String(120), nullable=False)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    question_id = Column(Integer, nullable=False, index=True)
    skill_id = Column(String(160), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, default="")
    correct = Column(Boolean, nullable=False)
    answered_at_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)


class BKTMasteryState(Base):
    """Latest mastery estimate for one student, node and model snapshot."""

    __tablename__ = "bkt_mastery_states"
    __table_args__ = (
        UniqueConstraint("student_id", "skill_id", "graph_version", "model_version", name="uq_bkt_mastery_scope"),
        Index("idx_bkt_mastery_student", "student_id", "graph_version", "model_version"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String(160), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, default="")
    model_version = Column(String(80), nullable=False)
    mastery_probability = Column(Float, nullable=False, default=0.3)
    direct_mastery_probability = Column(Float, nullable=False, default=0.3)
    direct_attempt_count = Column(Integer, nullable=False, default=0)
    direct_correct_count = Column(Integer, nullable=False, default=0)
    state_kind = Column(String(20), nullable=False, default="direct")
    attempt_count = Column(Integer, nullable=False, default=0)
    correct_count = Column(Integer, nullable=False, default=0)
    last_answered_at_ms = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class BKTInferredState(Base):
    """Graph-derived mastery estimate kept separate from direct answer evidence."""

    __tablename__ = "bkt_inferred_states"
    __table_args__ = (
        UniqueConstraint(
            "student_id", "skill_id", "graph_version", "model_version", "inference_version",
            name="uq_bkt_inferred_scope",
        ),
        Index("idx_bkt_inferred_student", "student_id", "graph_version", "model_version"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String(160), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, default="")
    model_version = Column(String(80), nullable=False)
    inference_version = Column(String(40), nullable=False, default="prerequisite-v1")
    inferred_mastery_probability = Column(Float, nullable=False, default=0.3)
    evidence_count = Column(Integer, nullable=False, default=0)
    evidence_weight = Column(Float, nullable=False, default=0.0)
    evidence_source = Column(String(40), nullable=False, default="prerequisite_path")
    relation_path_json = Column(Text, nullable=False, default="[]")
    source_skill_ids_json = Column(Text, nullable=False, default="[]")
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class BKTStudentSkillSetting(Base):
    """Student-specific BKT controls for out-of-scope and confirmed weak skills."""

    __tablename__ = "bkt_student_skill_settings"
    __table_args__ = (
        UniqueConstraint("student_id", "skill_id", "graph_version", name="uq_bkt_student_skill_setting"),
        Index("idx_bkt_student_skill_setting_student", "student_id", "graph_version", "out_of_scope"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    skill_id = Column(String(160), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, default="")
    out_of_scope = Column(Boolean, nullable=False, default=False)
    confirmed_weak = Column(Boolean, nullable=False, default=False)
    calibration_prior = Column(Float, nullable=True)
    calibration_started_at_ms = Column(Integer, nullable=True)
    calibration_attempt_count = Column(Integer, nullable=False, default=0)
    calibration_active = Column(Boolean, nullable=False, default=False)
    calibration_source = Column(String(40), nullable=False, default="")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class BKTParameter(Base):
    """Versioned four/five-parameter BKT configuration per K12 skill."""

    __tablename__ = "bkt_parameters"
    __table_args__ = (
        UniqueConstraint("skill_id", "graph_version", "model_version", name="uq_bkt_parameter_scope"),
        Index("idx_bkt_parameters_active", "graph_version", "model_version"),
    )

    id = Column(Integer, primary_key=True, index=True)
    skill_id = Column(String(160), nullable=False, index=True)
    graph_version = Column(String(100), nullable=False, default="")
    model_version = Column(String(80), nullable=False)
    prior = Column(Float, nullable=False, default=0.3)
    learns = Column(Float, nullable=False, default=0.12)
    guesses = Column(Float, nullable=False, default=0.2)
    slips = Column(Float, nullable=False, default=0.1)
    forgets = Column(Float, nullable=False, default=0.0)
    training_source = Column(String(30), nullable=False, default="shared_default")
    training_students = Column(Integer, nullable=False, default=0)
    training_attempts = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)


class BKTJobRun(Base):
    """Daily processing ledger; a date can be safely retried or forced."""

    __tablename__ = "bkt_daily_job_runs"
    __table_args__ = (UniqueConstraint("job_date", name="uq_bkt_job_date"),)

    id = Column(Integer, primary_key=True, index=True)
    job_date = Column(String(10), nullable=False, index=True)
    status = Column(String(20), nullable=False, default="running", index=True)
    imported_events = Column(Integer, nullable=False, default=0)
    states_updated = Column(Integer, nullable=False, default=0)
    drafts_created = Column(Integer, nullable=False, default=0)
    summary_json = Column(Text, nullable=False, default="{}")
    error = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    completed_at = Column(DateTime)


class BKTDailyAutomationRun(Base):
    """Persistent ledger for the scheduled pull, train, generate, and publish flow."""

    __tablename__ = "bkt_daily_automation_runs"
    __table_args__ = (UniqueConstraint("job_date", name="uq_bkt_automation_job_date"),)

    id = Column(Integer, primary_key=True, index=True)
    job_date = Column(String(10), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="running", index=True)
    stage = Column(String(30), nullable=False, default="pulling")
    pull_attempts = Column(Integer, nullable=False, default=0)
    summary_json = Column(Text, nullable=False, default="{}")
    error = Column(Text, nullable=False, default="")
    started_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)
    completed_at = Column(DateTime)

    def to_dict(self, students=None):
        try:
            summary = json.loads(self.summary_json or "{}")
        except (TypeError, ValueError):
            summary = {}
        return {
            "id": self.id,
            "job_date": self.job_date,
            "status": self.status,
            "stage": self.stage,
            "pull_attempts": self.pull_attempts,
            "summary": summary,
            "error": self.error or "",
            "started_at": self.started_at.isoformat() + "Z" if self.started_at else None,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
            "completed_at": self.completed_at.isoformat() + "Z" if self.completed_at else None,
            "students": [item.to_dict() for item in (students or [])],
        }


class BKTDailyAutomationStudent(Base):
    """Per-student outcome for one scheduled daily automation run."""

    __tablename__ = "bkt_daily_automation_students"
    __table_args__ = (
        UniqueConstraint("run_id", "student_uuid", name="uq_bkt_automation_run_student"),
        Index("idx_bkt_automation_students_status", "run_id", "status", "stage"),
    )

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(Integer, ForeignKey("bkt_daily_automation_runs.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    student_uuid = Column(String(64), nullable=False, default="")
    student_name = Column(String(100), nullable=False, default="")
    status = Column(String(30), nullable=False, default="pending", index=True)
    stage = Column(String(30), nullable=False, default="profile")
    draft_id = Column(Integer, ForeignKey("student_practice_drafts.id", ondelete="SET NULL"), nullable=True)
    question_count = Column(Integer, nullable=False, default=0)
    upload_attempts = Column(Integer, nullable=False, default=0)
    cloud_assignment_id = Column(String(64), nullable=False, default="")
    error = Column(Text, nullable=False, default="")
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        return {
            "id": self.id,
            "student_id": self.student_id,
            "student_uuid": self.student_uuid or "",
            "student_name": self.student_name or "",
            "status": self.status,
            "stage": self.stage,
            "draft_id": self.draft_id,
            "question_count": self.question_count,
            "upload_attempts": self.upload_attempts,
            "cloud_assignment_id": self.cloud_assignment_id or "",
            "error": self.error or "",
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class ShanghaiCurriculumNode(Base):
    """Shanghai textbook location generated from the user supplied directory."""

    __tablename__ = "shanghai_curriculum_nodes"

    __table_args__ = (
        UniqueConstraint("id", "source_version", name="uq_shanghai_curriculum_node_version"),
        Index("idx_shanghai_curriculum_lookup", "grade", "node_type", "parent_id", "ordinal"),
    )

    id = Column(String(160), primary_key=True)
    source_version = Column(String(100), nullable=False, index=True)
    grade = Column(String(40), nullable=False, index=True)
    volume = Column(String(20), nullable=False, default="", index=True)
    node_type = Column(String(20), nullable=False, index=True)
    title = Column(String(255), nullable=False)
    parent_id = Column(String(160), nullable=False, default="", index=True)
    ordinal = Column(Integer, nullable=False, default=0)

    def to_dict(self):
        return {
            "id": self.id,
            "source_version": self.source_version,
            "grade": self.grade,
            "volume": self.volume or "",
            "node_type": self.node_type,
            "title": self.title,
            "parent_id": self.parent_id or "",
            "ordinal": self.ordinal or 0,
        }


class AnnotationBatch(Base):
    """Auditable run of K12/Shanghai question annotation."""

    __tablename__ = "annotation_batches"

    id = Column(String(128), primary_key=True)
    target = Column(String(40), nullable=False, default="k12_and_shanghai", index=True)
    status = Column(String(30), nullable=False, default="proposed", index=True)
    graph_version = Column(String(100), nullable=False, default="")
    curriculum_version = Column(String(100), nullable=False, default="")
    prompt_version = Column(String(100), nullable=False, default="")
    model_config_json = Column(Text, nullable=False, default="{}")
    stats_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    completed_at = Column(DateTime)

    def to_dict(self):
        def parsed(value, default):
            try:
                result = json.loads(value or "")
                return result if isinstance(result, type(default)) else default
            except (TypeError, ValueError):
                return default
        return {
            "id": self.id,
            "target": self.target,
            "status": self.status,
            "graph_version": self.graph_version,
            "curriculum_version": self.curriculum_version,
            "prompt_version": self.prompt_version,
            "model_config": parsed(self.model_config_json, {}),
            "stats": parsed(self.stats_json, {}),
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "completed_at": self.completed_at.isoformat() + "Z" if self.completed_at else None,
        }


class LabelCatalogVersion(Base):
    """Imported immutable catalog snapshot and row counts."""

    __tablename__ = "label_catalog_versions"

    __table_args__ = (
        UniqueConstraint("catalog_kind", "version", name="uq_label_catalog_version"),
        Index("idx_label_catalog_kind_imported", "catalog_kind", "imported_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    catalog_kind = Column(String(40), nullable=False, index=True)
    version = Column(String(100), nullable=False)
    item_count = Column(Integer, nullable=False, default=0)
    relation_count = Column(Integer, nullable=False, default=0)
    details_json = Column(Text, nullable=False, default="{}")
    imported_at = Column(DateTime, default=_utcnow_naive, nullable=False)


class QuestionK12Label(Base):
    """Versioned K12 label proposal attached to a question and batch."""

    __tablename__ = "question_k12_labels"

    __table_args__ = (
        UniqueConstraint("question_id", "node_id", "label_role", "batch_id", name="uq_question_k12_label_batch"),
        Index("idx_question_k12_labels_current", "question_id", "status", "label_role"),
        Index("idx_question_k12_labels_node", "node_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    node_id = Column(String(160), ForeignKey("k12_nodes.id", ondelete="RESTRICT"), nullable=False, index=True)
    label_role = Column(String(40), nullable=False, index=True)
    batch_id = Column(String(128), ForeignKey("annotation_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    status = Column(String(30), nullable=False, default="proposed", index=True)
    confidence = Column(Float, nullable=False, default=0.0)
    evidence_json = Column(Text, nullable=False, default="[]")
    model_votes_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    reviewed_at = Column(DateTime)

    def to_dict(self):
        def parsed(value, default):
            try:
                result = json.loads(value or "")
                return result if isinstance(result, type(default)) else default
            except (TypeError, ValueError):
                return default
        return {
            "id": self.id,
            "question_id": self.question_id,
            "node_id": self.node_id,
            "label_role": self.label_role,
            "batch_id": self.batch_id,
            "status": self.status,
            "confidence": float(self.confidence or 0.0),
            "evidence": parsed(self.evidence_json, []),
            "model_votes": parsed(self.model_votes_json, {}),
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "reviewed_at": self.reviewed_at.isoformat() + "Z" if self.reviewed_at else None,
        }


class QuestionShanghaiPlacement(Base):
    """Versioned Shanghai chapter/section placement for a question."""

    __tablename__ = "question_shanghai_placements"

    __table_args__ = (
        UniqueConstraint("question_id", "curriculum_node_id", "batch_id", name="uq_question_shanghai_placement_batch"),
        Index("idx_question_shanghai_placements_current", "question_id", "status", "is_primary"),
        Index("idx_question_shanghai_placements_node", "curriculum_node_id", "status"),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    curriculum_node_id = Column(String(160), ForeignKey("shanghai_curriculum_nodes.id", ondelete="RESTRICT"), nullable=False, index=True)
    batch_id = Column(String(128), ForeignKey("annotation_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    is_primary = Column(Boolean, nullable=False, default=True, server_default="1")
    status = Column(String(30), nullable=False, default="proposed", index=True)
    confidence = Column(Float, nullable=False, default=0.0)
    evidence_json = Column(Text, nullable=False, default="[]")
    model_votes_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    reviewed_at = Column(DateTime)

    def to_dict(self):
        def parsed(value, default):
            try:
                result = json.loads(value or "")
                return result if isinstance(result, type(default)) else default
            except (TypeError, ValueError):
                return default
        return {
            "id": self.id,
            "question_id": self.question_id,
            "curriculum_node_id": self.curriculum_node_id,
            "batch_id": self.batch_id,
            "is_primary": bool(self.is_primary),
            "status": self.status,
            "confidence": float(self.confidence or 0.0),
            "evidence": parsed(self.evidence_json, []),
            "model_votes": parsed(self.model_votes_json, {}),
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "reviewed_at": self.reviewed_at.isoformat() + "Z" if self.reviewed_at else None,
        }


class AnnotationReviewEvent(Base):
    """Append-only audit event for annotation review and rollback."""

    __tablename__ = "annotation_review_events"

    id = Column(Integer, primary_key=True, index=True)
    batch_id = Column(String(128), ForeignKey("annotation_batches.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="CASCADE"), nullable=False, index=True)
    action = Column(String(40), nullable=False, index=True)
    payload_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)


class QuestionFingerprint(Base):
    """Rebuildable duplicate-detection indexes derived from question content."""

    __tablename__ = "question_fingerprints"

    __table_args__ = (
        Index(
            "idx_question_fingerprints_exact",
            "fingerprint_version",
            "exact_hash",
        ),
        Index(
            "idx_question_fingerprints_band0",
            "fingerprint_version",
            "band0",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band1",
            "fingerprint_version",
            "band1",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band2",
            "fingerprint_version",
            "band2",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band3",
            "fingerprint_version",
            "band3",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band4",
            "fingerprint_version",
            "band4",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band5",
            "fingerprint_version",
            "band5",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band6",
            "fingerprint_version",
            "band6",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_band7",
            "fingerprint_version",
            "band7",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band0",
            "fingerprint_version",
            "text_band0",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band1",
            "fingerprint_version",
            "text_band1",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band2",
            "fingerprint_version",
            "text_band2",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band3",
            "fingerprint_version",
            "text_band3",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band4",
            "fingerprint_version",
            "text_band4",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band5",
            "fingerprint_version",
            "text_band5",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band6",
            "fingerprint_version",
            "text_band6",
            "token_count",
        ),
        Index(
            "idx_question_fingerprints_text_band7",
            "fingerprint_version",
            "text_band7",
            "token_count",
        ),
    )

    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        primary_key=True,
        nullable=False,
    )
    fingerprint_version = Column(Integer, primary_key=True, nullable=False)
    content_revision_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    exact_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    critical_math_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    answer_hash = Column(
        String(64), default="", server_default=text("''"), nullable=False
    )
    simhash_hex = Column(
        String(32), default="", server_default=text("''"), nullable=False
    )
    token_count = Column(Integer, default=0, server_default=text("0"), nullable=False)
    choice_count = Column(Integer, default=0, server_default=text("0"), nullable=False)
    figure_count = Column(Integer, default=0, server_default=text("0"), nullable=False)
    visible_image_hashes = Column(
        Text, default="[]", server_default=text("'[]'"), nullable=False
    )
    tikz_hashes = Column(
        Text, default="[]", server_default=text("'[]'"), nullable=False
    )
    text_band0 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band1 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band2 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band3 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band4 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band5 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band6 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    text_band7 = Column(
        String(16), default="", server_default=text("''"), nullable=False
    )
    band0 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band1 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band2 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band3 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band4 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band5 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band6 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    band7 = Column(Integer, default=0, server_default=text("0"), nullable=False)
    status = Column(
        String(20),
        default="pending",
        server_default=text("'pending'"),
        nullable=False,
    )
    updated_at = Column(
        DateTime,
        default=_utcnow_naive,
        onupdate=_utcnow_naive,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )

class QuestionFormatIndex(Base):
    """Rebuildable format-diagnostic cache used to keep filtered paging fast."""

    __tablename__ = "question_format_index"

    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        primary_key=True,
    )
    revision = Column(String(64), nullable=False, default="")
    checker_version = Column(Integer, nullable=False, default=0, server_default=text("0"))
    issue_mask = Column(Integer, nullable=False, default=0)
    asset_count = Column(Integer, nullable=False, default=0)
    report_json = Column(Text, nullable=False, default="{}")
    updated_at = Column(
        DateTime,
        default=_utcnow_naive,
        onupdate=_utcnow_naive,
        server_default=text("CURRENT_TIMESTAMP"),
        nullable=False,
    )


class Paper(Base):
    __tablename__ = "papers"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(200), nullable=False)
    subtitle = Column(String(200), default="")
    paper_type = Column(String(50), default="exam")  # exam, quiz, handout
    total_score = Column(Integer, default=150)
    metadata_json = Column(Text, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive)
    # 教师测试版：NULL = 管理员存量试卷；教师只可见/可改自己的试卷。
    # 列由 mathbank.teacher_portal.ensure_teacher_schema 自愈添加，不升 schema 版本。
    owner_teacher_id = Column(String(64), nullable=True)

    def to_dict(self):
        meta = {}
        try:
            parsed_meta = json.loads(self.metadata_json or "{}")
            meta = parsed_meta if isinstance(parsed_meta, dict) else {}
        except Exception:
            meta = {}
        source_visibility = meta.get("question_source_visibility")
        if not isinstance(source_visibility, dict):
            source_visibility = {}
        else:
            source_visibility = {
                str(key): value
                for key, value in source_visibility.items()
                if isinstance(value, bool)
            }
        return {
            "id": self.id,
            "title": self.title,
            "subtitle": self.subtitle,
            "paper_type": self.paper_type,
            "total_score": self.total_score,
            "show_secret": meta.get("show_secret", True),
            "show_notice": meta.get("show_notice", True),
            "section_order": normalize_section_order(meta.get("section_order")),
            "content_blocks_version": int(meta.get("content_blocks_version") or 1),
            "content_blocks": meta.get("content_blocks") if isinstance(meta.get("content_blocks"), list) else [],
            "question_source_visibility": source_visibility,
            "metadata_json": self.metadata_json,
            "created_at": (self.created_at.isoformat() + "Z") if self.created_at else None
        }

class PaperQuestion(Base):
    __tablename__ = "paper_questions"

    __table_args__ = (
        UniqueConstraint("paper_id", "order_index", name="uq_paper_question_order"),
        CheckConstraint("score >= 0", name="ck_paper_question_score_nonnegative"),
    )

    id = Column(Integer, primary_key=True, index=True)
    paper_id = Column(
        Integer,
        ForeignKey("papers.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    question_id = Column(
        Integer,
        ForeignKey("questions.id", ondelete="CASCADE"),
        index=True,
        nullable=False,
    )
    order_index = Column(Integer, default=0)
    score = Column(Integer, default=5)

    def to_dict(self):
        return {
            "id": self.id,
            "paper_id": self.paper_id,
            "question_id": self.question_id,
            "order_index": self.order_index,
            "score": self.score
        }


class Student(Base):
    __tablename__ = "students"
    id = Column(Integer, primary_key=True, index=True)
    name = Column(String(100), nullable=False, index=True)
    grade = Column(String(50), default="", nullable=False)
    class_name = Column(String(100), default="", nullable=False)
    # Teacher-assigned practice ceiling: 1 = all five question levels, 5 = level_1 only.
    practice_level = Column(Integer, nullable=True)
    # Teacher opt-out: excluded students never receive a daily BKT package.
    bkt_excluded = Column(Boolean, nullable=False, default=False, server_default="0")
    # 教师测试版：NULL = 管理员存量；教师只能看到/管理自己名下的学生。
    # 列由 mathbank.teacher_portal.ensure_teacher_schema 自愈添加，不升 schema 版本。
    owner_teacher_id = Column(String(64), nullable=True)
    contact = Column(String(200), default="", nullable=False)
    notes = Column(Text, default="", nullable=False)
    student_uuid = Column(String(64), default=lambda: uuid.uuid4().hex, nullable=False, index=True)
    game_code = Column(String(64), default="", nullable=False)
    weak_point_ids_json = Column(Text, default="[]", nullable=False)
    extra_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self, *, include_details=True):
        def parse_json(raw, fallback):
            try:
                value = json.loads(raw or "")
                return value if isinstance(value, type(fallback)) else fallback
            except Exception:
                return fallback
        extra = parse_json(self.extra_json, {})
        result = {
            "id": self.id,
            "name": self.name,
            "grade": self.grade or "",
            "class_name": self.class_name or "",
            "practice_level": self.practice_level,
            "bkt_excluded": bool(self.bkt_excluded),
            # A hidden student keeps every row and every historical result; the
            # flag only removes the name from name-selection screens outside
            # module 3. It lives in extra_json so no schema migration is needed.
            "hidden": bool(extra.get("hidden")),
            "contact": self.contact or "",
            "notes": self.notes or "",
            "student_uuid": self.student_uuid or "",
            "game_code": self.game_code or "",
            "has_game_code": bool((self.game_code or "").strip()),
            "weak_point_ids": parse_json(self.weak_point_ids_json, []),
            "extra": extra,
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }
        if include_details:
            result["submission_count"] = len(self.submissions)
            result["wrong_entry_count"] = sum(len(item.wrong_entries) for item in self.submissions)
        return result


class StudentProgressTable(Base):
    """The teacher-maintained, free-form student progress grid."""

    __tablename__ = "student_progress_tables"
    id = Column(Integer, primary_key=True, index=True)
    kind = Column(String(32), default="progress", nullable=False, server_default="progress")
    columns_json = Column(Text, default="[]", nullable=False)
    rows_json = Column(Text, default="[]", nullable=False)
    version = Column(Integer, default=1, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        def parsed(raw, fallback):
            try:
                value = json.loads(raw or "")
                return value if isinstance(value, type(fallback)) else fallback
            except Exception:
                return fallback

        return {
            "id": self.id,
            "kind": self.kind or "progress",
            "columns": parsed(self.columns_json, []),
            "rows": parsed(self.rows_json, []),
            "version": self.version,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class StudentDetailedProgress(Base):
    """Structured, teacher-maintained lesson progress for one student."""

    __tablename__ = "student_detailed_progress"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    lessons_json = Column(Text, default="[]", nullable=False)
    version = Column(Integer, default=1, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        try:
            lessons = json.loads(self.lessons_json or "[]")
        except (TypeError, ValueError):
            lessons = []
        return {
            "id": self.id,
            "student_id": self.student_id,
            "lessons": lessons if isinstance(lessons, list) else [],
            "version": self.version,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class StudentLessonFeedback(Base):
    """One AI-assisted lesson feedback record per student and lesson date."""

    __tablename__ = "student_lesson_feedback"
    __table_args__ = (
        UniqueConstraint("student_id", "lesson_date", name="uq_student_feedback_date"),
    )
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    lesson_date = Column(String(10), nullable=False, index=True)
    raw_text = Column(Text, nullable=False, default="")
    structured_json = Column(Text, nullable=False, default="{}")
    revisions_json = Column(Text, nullable=False, default="[]")
    # 老师手填的本节实际掌握度（0-100）。这节到底掌握了多少，AI 不判断，
    # 只由老师给数字；空值表示历史反馈还没补填，家长页显示「未录入」。
    mastery_percent = Column(Integer, nullable=True)
    status = Column(String(20), nullable=False, default="pending", index=True)
    error_message = Column(Text, nullable=False, default="")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        try:
            structured = json.loads(self.structured_json or "{}")
        except (TypeError, ValueError):
            structured = {}
        try:
            revisions = json.loads(self.revisions_json or "[]")
        except (TypeError, ValueError):
            revisions = []
        return {
            "id": self.id,
            "student_id": self.student_id,
            "lesson_date": self.lesson_date,
            "raw_text": self.raw_text or "",
            "structured": structured if isinstance(structured, dict) else {},
            "revisions": revisions if isinstance(revisions, list) else [],
            "mastery_percent": None if self.mastery_percent is None else int(self.mastery_percent),
            "status": self.status or "pending",
            "error_message": self.error_message or "",
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class StudentDiagnosisSnapshot(Base):
    """Immutable generated learning diagnosis used for progress comparisons."""

    __tablename__ = "student_diagnosis_snapshots"
    __table_args__ = (Index("idx_student_diagnosis_student_created", "student_id", "created_at"),)

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    payload_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)

    def to_dict(self):
        try:
            payload = json.loads(self.payload_json or "{}")
        except (TypeError, ValueError):
            payload = {}
        return {
            "id": self.id,
            "student_id": self.student_id,
            "payload": payload if isinstance(payload, dict) else {},
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }


class StudentExamPaper(Base):
    """A dated recent exam paper archived under one student's profile."""

    __tablename__ = "student_exam_papers"
    __table_args__ = (
        Index("idx_student_exam_papers_student_exam_at", "student_id", "exam_at"),
        Index("idx_student_exam_papers_status_updated", "status", "updated_at"),
    )

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(200), default="近期试卷", nullable=False)
    subject = Column(String(50), default="数学", nullable=False)
    notes = Column(Text, default="", nullable=False)
    exam_date = Column(String(10), default="", nullable=False)
    exam_time = Column(String(5), default="", nullable=False)
    # Beijing wall-clock time used for sorting and display.  Kept naive on
    # purpose: the teacher enters a local exam date/time, never a UTC instant.
    exam_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    source_filename = Column(String(255), default="", nullable=False)
    pages_json = Column(Text, default="[]", nullable=False)
    file_size = Column(Integer, default=0, nullable=False)
    page_count = Column(Integer, default=0, nullable=False)
    status = Column(String(20), default="analyzing", nullable=False)
    stage = Column(String(50), default="queued", nullable=False)
    error_message = Column(Text, default="", nullable=False)
    report_json = Column(Text, default="{}", nullable=False)
    result_json = Column(Text, default="[]", nullable=False)
    declared_total_score = Column(Float, nullable=True)
    declared_student_score = Column(Float, nullable=True)
    ai_total_score = Column(Float, nullable=True)
    ai_max_score = Column(Float, nullable=True)
    total_score = Column(Float, default=0, nullable=False)
    max_score = Column(Float, default=0, nullable=False)
    percentage = Column(Float, default=0, nullable=False)
    question_count = Column(Integer, default=0, nullable=False)
    correct_count = Column(Integer, default=0, nullable=False)
    remote_analysis_id = Column(String(64), default="", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self, *, include_detail=False):
        def parsed(raw, fallback):
            try:
                value = json.loads(raw or "")
                return value if isinstance(value, type(fallback)) else fallback
            except (TypeError, ValueError):
                return fallback

        pages = parsed(self.pages_json, [])
        result = {
            "id": self.id,
            "student_id": self.student_id,
            "title": self.title or "近期试卷",
            "subject": self.subject or "数学",
            "notes": self.notes or "",
            "exam_date": self.exam_date or "",
            "exam_time": self.exam_time or "",
            "exam_at": self.exam_at.strftime("%Y-%m-%dT%H:%M") if self.exam_at else "",
            "source_filename": self.source_filename or "",
            "pages": pages if isinstance(pages, list) else [],
            "file_size": int(self.file_size or 0),
            "page_count": int(self.page_count or 0),
            "status": self.status or "analyzing",
            "stage": self.stage or "queued",
            "error_message": self.error_message or "",
            "declared_total_score": round(float(self.declared_total_score), 2) if self.declared_total_score is not None else None,
            "declared_student_score": round(float(self.declared_student_score), 2) if self.declared_student_score is not None else None,
            "ai_total_score": round(float(self.ai_total_score), 2) if self.ai_total_score is not None else None,
            "ai_max_score": round(float(self.ai_max_score), 2) if self.ai_max_score is not None else None,
            "score_source": "teacher" if self.declared_student_score is not None else "ai",
            "total_score": round(float(self.total_score or 0), 2),
            "max_score": round(float(self.max_score or 0), 2),
            "percentage": round(float(self.percentage or 0), 1),
            "question_count": int(self.question_count or 0),
            "correct_count": int(self.correct_count or 0),
            "created_at": self.created_at.isoformat(timespec="milliseconds") + "Z" if self.created_at else None,
            "updated_at": self.updated_at.isoformat(timespec="milliseconds") + "Z" if self.updated_at else None,
        }
        if include_detail:
            result["report"] = parsed(self.report_json, {})
            result["results"] = parsed(self.result_json, [])
        return result


class StudentImportBatch(Base):
    __tablename__ = "student_import_batches"
    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(255), default="", nullable=False)
    record_count = Column(Integer, default=0, nullable=False)
    imported_count = Column(Integer, default=0, nullable=False)
    skipped_count = Column(Integer, default=0, nullable=False)
    raw_json = Column(Text, default="[]", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    def to_dict(self):
        return {"id": self.id, "filename": self.filename, "record_count": self.record_count,
                "imported_count": self.imported_count, "skipped_count": self.skipped_count,
                "created_at": self.created_at.isoformat() + "Z" if self.created_at else None}


class StudentSubmission(Base):
    __tablename__ = "student_submissions"
    __table_args__ = (UniqueConstraint("student_id", "date", "bank_id", "doc_id", name="uq_student_submission_identity"),)
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    import_batch_id = Column(Integer, ForeignKey("student_import_batches.id", ondelete="SET NULL"), nullable=True, index=True)
    date = Column(String(32), default="", nullable=False, index=True)
    bank_id = Column(String(200), default="", nullable=False)
    bank_name = Column(String(255), default="", nullable=False)
    doc_id = Column(String(255), default="", nullable=False)
    score = Column(String(50), default="", nullable=False)
    duration_sec = Column(Integer, default=0, nullable=False)
    raw_json = Column(Text, default="{}", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    student = relationship("Student", back_populates="submissions")
    wrong_entries = relationship("StudentWrongEntry", back_populates="submission", cascade="all, delete-orphan", passive_deletes=True)

    def to_dict(self, include_wrong=True):
        result = {"id": self.id, "student_id": self.student_id, "date": self.date, "bank_id": self.bank_id,
                  "bank_name": self.bank_name, "doc_id": self.doc_id, "score": self.score,
                  "duration_sec": self.duration_sec, "created_at": self.created_at.isoformat() + "Z" if self.created_at else None}
        if include_wrong:
            result["wrong_entries"] = [item.to_dict() for item in self.wrong_entries]
        return result


class StudentWrongEntry(Base):
    __tablename__ = "student_wrong_entries"
    id = Column(Integer, primary_key=True, index=True)
    submission_id = Column(Integer, ForeignKey("student_submissions.id", ondelete="CASCADE"), nullable=False, index=True)
    original_number = Column(String(50), default="", nullable=False)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True)
    question_text = Column(Text, default="", nullable=False)
    options_json = Column(Text, default="[]", nullable=False)
    answer = Column(Text, default="", nullable=False)
    explanation = Column(Text, default="", nullable=False)
    tags_json = Column(Text, default="[]", nullable=False)
    difficulty = Column(String(50), default="", nullable=False)
    wrong_count = Column(Integer, default=1, nullable=False)
    first_wrong_rate = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    submission = relationship("StudentSubmission", back_populates="wrong_entries")

    def to_dict(self):
        def array(raw):
            try:
                value = json.loads(raw or "[]")
                return value if isinstance(value, list) else []
            except Exception:
                return []
        return {"id": self.id, "submission_id": self.submission_id, "original_number": self.original_number,
                "question_id": self.question_id, "question_text": self.question_text, "options": array(self.options_json),
                "answer": self.answer, "explanation": self.explanation, "tags": array(self.tags_json),
                "difficulty": self.difficulty, "wrong_count": self.wrong_count, "first_wrong_rate": self.first_wrong_rate}


class PracticeDraft(Base):
    __tablename__ = "student_practice_drafts"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    title = Column(String(255), default="", nullable=False)
    config_json = Column(Text, default="{}", nullable=False)
    question_ids_json = Column(Text, default="[]", nullable=False)
    practice_date = Column(String(32), default="", nullable=False, index=True)
    version = Column(Integer, default=1, nullable=False)
    status = Column(String(30), default="draft", nullable=False, index=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        def parsed(raw, fallback):
            try:
                value = json.loads(raw or "")
                return value if isinstance(value, type(fallback)) else fallback
            except Exception:
                return fallback
        return {"id": self.id, "student_id": self.student_id, "title": self.title, "config": parsed(self.config_json, {}),
                "question_ids": parsed(self.question_ids_json, []), "practice_date": self.practice_date or "",
                "version": self.version, "status": self.status,
                "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
                "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None}


class StudentWeakPoint(Base):
    __tablename__ = "student_weak_points"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    original_tag = Column(String(255), default="", nullable=False)
    point_id = Column(String(100), default="", nullable=False, index=True)
    point_path = Column(Text, default="", nullable=False)
    # Keep the legacy outline point and K12 graph point in separate fields.
    source_system = Column(String(30), default="outline", nullable=False, index=True)
    k12_node_id = Column(String(160), default="", nullable=False, index=True)
    source = Column(String(40), default="imported", nullable=False)
    status = Column(String(30), default="pending", nullable=False, index=True)
    confidence = Column(Integer, default=0, nullable=False)
    notes = Column(Text, default="", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        return {"id": self.id, "student_id": self.student_id, "original_tag": self.original_tag or "",
                "point_id": self.point_id or "", "point_path": self.point_path or "", "source": self.source,
                "source_system": self.source_system or "outline", "k12_node_id": self.k12_node_id or "",
                "status": self.status, "confidence": self.confidence or 0, "notes": self.notes or "",
                "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
                "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None}


class StudentPracticeConfig(Base):
    __tablename__ = "student_practice_configs"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True)
    config_json = Column(Text, default="{}", nullable=False)
    version = Column(Integer, default=1, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        try:
            config = json.loads(self.config_json or "{}")
        except Exception:
            config = {}
        return {"id": self.id, "student_id": self.student_id, "config": config,
                "version": self.version, "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None}


class StudentK12PracticeConfig(Base):
    __tablename__ = "student_k12_practice_configs"

    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True)
    config_json = Column(Text, default="{}", nullable=False)
    version = Column(Integer, default=1, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        try:
            config = json.loads(self.config_json or "{}")
        except Exception:
            config = {}
        return {"id": self.id, "student_id": self.student_id, "config": config,
                "version": self.version, "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None}


class PracticeDraftItem(Base):
    __tablename__ = "practice_draft_items"
    id = Column(Integer, primary_key=True, index=True)
    draft_id = Column(Integer, ForeignKey("student_practice_drafts.id", ondelete="CASCADE"), nullable=False, index=True)
    question_id = Column(Integer, ForeignKey("questions.id", ondelete="SET NULL"), nullable=True, index=True)
    order_index = Column(Integer, default=0, nullable=False)
    selection_source = Column(String(30), default="auto", nullable=False)
    replacement_of_question_id = Column(Integer, nullable=True)
    snapshot_json = Column(Text, default="{}", nullable=False)
    item_status = Column(String(30), default="active", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self, question=None):
        try:
            snapshot = json.loads(self.snapshot_json or "{}")
        except Exception:
            snapshot = {}
        return {"id": self.id, "draft_id": self.draft_id, "question_id": self.question_id,
                "order_index": self.order_index, "selection_source": self.selection_source,
                "replacement_of_question_id": self.replacement_of_question_id,
                "snapshot": snapshot, "item_status": self.item_status,
                "question": question.to_summary_dict() if question else None}


class GamePackage(Base):
    __tablename__ = "game_packages"
    id = Column(Integer, primary_key=True, index=True)
    practice_date = Column(String(32), nullable=False, index=True)
    package_version = Column(Integer, nullable=False, default=1)
    package_json = Column(Text, nullable=False, default="{}")
    is_current = Column(Boolean, nullable=False, default=True, server_default="1")
    assignment_id = Column(String(64), default=lambda: uuid.uuid4().hex, nullable=False, index=True)
    cloud_sync_status = Column(String(30), default="not_configured", nullable=False)
    cloud_published_at = Column(DateTime, nullable=True)
    cloud_last_sync_at = Column(DateTime, nullable=True)
    cloud_last_error = Column(Text, default="", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    def to_dict(self):
        try:
            payload = json.loads(self.package_json or "{}")
        except Exception:
            payload = {}
        return {"id": self.id, "practice_date": self.practice_date, "package_version": self.package_version,
                "assignment_id": self.assignment_id or "",
                "cloud_sync_status": self.cloud_sync_status or "not_configured",
                "cloud_published_at": self.cloud_published_at.isoformat() + "Z" if self.cloud_published_at else None,
                "cloud_last_sync_at": self.cloud_last_sync_at.isoformat() + "Z" if self.cloud_last_sync_at else None,
                "cloud_last_error": self.cloud_last_error or "",
                "student_names": payload.get("student_names", []), "question_count": len(payload.get("questions", [])),
                "is_current": bool(self.is_current), "created_at": self.created_at.isoformat() + "Z" if self.created_at else None}


class GameSession(Base):
    __tablename__ = "game_sessions"
    id = Column(Integer, primary_key=True, index=True)
    package_id = Column(Integer, ForeignKey("game_packages.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    student_name = Column(String(100), nullable=False, index=True)
    progress_json = Column(Text, nullable=False, default="{}")
    status = Column(String(30), nullable=False, default="not_started", index=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)
    student_uuid_snapshot = Column(String(64), default="", nullable=False, index=True)
    cloud_device_id = Column(String(128), default="", nullable=False)
    cloud_session_token_hash = Column(String(128), default="", nullable=False)
    cloud_synced_at = Column(DateTime, nullable=True)
    source = Column(String(20), default="local", nullable=False, index=True)
    cloud_submission_id = Column(String(160), default="", nullable=False, index=True)

    def to_dict(self):
        try:
            progress = json.loads(self.progress_json or "{}")
        except Exception:
            progress = {}
        return {"id": self.id, "package_id": self.package_id, "student_name": self.student_name,
                "student_id": self.student_id,
                "student_uuid": self.student_uuid_snapshot or "",
                "source": self.source or "local",
                "progress": progress, "status": self.status,
                "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
                "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None}


Student.submissions = relationship("StudentSubmission", back_populates="student", cascade="all, delete-orphan", passive_deletes=True)
Student.weak_points = relationship("StudentWeakPoint", cascade="all, delete-orphan", passive_deletes=True)
Student.practice_config = relationship("StudentPracticeConfig", uselist=False, cascade="all, delete-orphan", passive_deletes=True)
Student.detailed_progress = relationship("StudentDetailedProgress", uselist=False, cascade="all, delete-orphan", passive_deletes=True)


class GamePackageAssignment(Base):
    __tablename__ = "game_package_assignments"
    __table_args__ = (UniqueConstraint("package_id", "student_id", "student_name_snapshot", name="uq_game_package_student"),)
    id = Column(Integer, primary_key=True, index=True)
    package_id = Column(Integer, ForeignKey("game_packages.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    student_name_snapshot = Column(String(100), default="", nullable=False)
    draft_id = Column(Integer, ForeignKey("student_practice_drafts.id", ondelete="SET NULL"), nullable=True)
    config_version = Column(Integer, default=1, nullable=False)
    question_ids_json = Column(Text, default="[]", nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    def to_dict(self):
        try:
            question_ids = json.loads(self.question_ids_json or "[]")
        except Exception:
            question_ids = []
        return {"id": self.id, "package_id": self.package_id, "student_id": self.student_id,
                "student_name": self.student_name_snapshot, "draft_id": self.draft_id,
                "config_version": self.config_version, "question_ids": question_ids}


class GameAttempt(Base):
    __tablename__ = "game_attempts"
    __table_args__ = (UniqueConstraint("session_id", "client_id", name="uq_game_attempt_client"),)
    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("game_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    package_id = Column(Integer, ForeignKey("game_packages.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    question_id = Column(Integer, nullable=True, index=True)
    question_index = Column(Integer, default=0, nullable=False)
    phase = Column(String(20), default="initial", nullable=False)
    review_round = Column(Integer, default=0, nullable=False)
    run_id = Column(String(120), default="", nullable=False, index=True)
    choice = Column(String(20), default="", nullable=False)
    display_choice = Column(String(20), nullable=True)
    question_instance_id = Column(String(120), nullable=True, index=True)
    correct = Column(Boolean, default=False, nullable=False)
    client_id = Column(String(120), default="", nullable=False)
    answered_at_ms = Column(Integer, default=0, nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    def to_dict(self):
        return {"id": self.id, "session_id": self.session_id, "package_id": self.package_id,
                "student_id": self.student_id, "question_id": self.question_id,
                "question_index": self.question_index, "phase": self.phase,
                "review_round": self.review_round, "run_id": self.run_id or "", "choice": self.choice,
                "display_choice": self.display_choice,
                "question_instance_id": self.question_instance_id,
                "correct": bool(self.correct), "client_id": self.client_id,
                "answered_at_ms": self.answered_at_ms}


class GameRun(Base):
    __tablename__ = "game_runs"
    __table_args__ = (UniqueConstraint("session_id", "run_id", name="uq_game_run_id"),)
    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("game_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(String(120), nullable=False)
    run_number = Column(Integer, nullable=False, default=1)
    pet_asset_id = Column(String(100), nullable=True)
    status = Column(String(20), nullable=False, default="in_progress", index=True)
    outcome = Column(String(20), nullable=False, default="in_progress", index=True)
    progress_json = Column(Text, nullable=False, default="{}")
    reward_json = Column(Text, nullable=False, default="{}")
    started_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    completed_at = Column(DateTime, nullable=True, index=True)

    def to_dict(self):
        try:
            progress = json.loads(self.progress_json or "{}")
        except (TypeError, ValueError):
            progress = {}
        try:
            reward = json.loads(self.reward_json or "{}")
        except (TypeError, ValueError):
            reward = {}
        return {"id": self.id, "session_id": self.session_id, "run_id": self.run_id,
                "run_number": self.run_number, "status": self.status, "outcome": self.outcome,
                "progress": progress, "reward": reward,
                "started_at": self.started_at.isoformat() + "Z" if self.started_at else None,
                "completed_at": self.completed_at.isoformat() + "Z" if self.completed_at else None}


class GameWallet(Base):
    __tablename__ = "game_wallets"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    balance = Column(Integer, nullable=False, default=0)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class GameCoinAccount(Base):
    """Authoritative online coin and daily stamina account for the game."""

    __tablename__ = "game_coin_accounts"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    coins = Column(Integer, nullable=False, default=0)
    stamina_date = Column(String(32), nullable=False, default="")
    stamina_used = Column(Integer, nullable=False, default=0)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class GameResourceDefinition(Base):
    """Catalog of resource keys exposed to every game module and teacher tools."""

    __tablename__ = "game_resource_definitions"
    resource_key = Column(String(100), primary_key=True)
    display_name = Column(String(160), nullable=False)
    unit = Column(String(30), nullable=False, default="个")
    resource_group = Column(String(40), nullable=False, default="general")
    default_amount = Column(Integer, nullable=False, default=0)
    daily_limit = Column(Integer, nullable=True)
    editable = Column(Boolean, nullable=False, default=True)
    enabled = Column(Boolean, nullable=False, default=True, index=True)
    sort_order = Column(Integer, nullable=False, default=0)
    metadata_json = Column(Text, nullable=False, default="{}")
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class GameResourceBalance(Base):
    """Authoritative per-student amount for every catalogued resource key."""

    __tablename__ = "game_resource_balances"
    __table_args__ = (
        UniqueConstraint("student_id", "resource_key", name="uq_game_resource_student_key"),
        CheckConstraint("amount >= 0", name="ck_game_resource_balance_nonnegative"),
    )
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    resource_key = Column(String(100), ForeignKey("game_resource_definitions.resource_key", ondelete="RESTRICT"), nullable=False, index=True)
    amount = Column(Integer, nullable=False, default=0)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class GameCoinTransaction(Base):
    """Idempotent coin and stamina ledger owned by the question-bank server."""

    __tablename__ = "game_coin_transactions"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_game_coin_idempotency"),)
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    amount = Column(Integer, nullable=False)
    currency = Column(String(20), nullable=False, default="coins")
    reason = Column(String(80), nullable=False)
    reference_id = Column(String(160), nullable=False, default="")
    idempotency_key = Column(String(240), nullable=False)
    details_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class GameAsset(Base):
    """Student-owned equipment and pet assets used by the online game."""

    __tablename__ = "game_assets"
    __table_args__ = (UniqueConstraint("student_id", "asset_id", name="uq_game_asset_student_asset"),)
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_id = Column(String(100), nullable=False)
    kind = Column(String(20), nullable=False)
    name = Column(String(160), nullable=False)
    power_bonus = Column(Float, nullable=False, default=0)
    equipped = Column(Boolean, nullable=False, default=False)
    slot = Column(String(30), nullable=False, default="")
    level = Column(Integer, nullable=False, default=0)
    durability = Column(Integer, nullable=False, default=0)
    max_durability = Column(Integer, nullable=False, default=0)
    hunger_value = Column(Integer, nullable=True)
    hunger_date = Column(String(32), nullable=True)
    upgrade_progress = Column(Integer, nullable=False, default=0)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class GameGachaState(Base):
    """Persistent state for the single configurable student card pool."""

    __tablename__ = "game_gacha_states"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    banner_id = Column(String(100), nullable=False, default="starter-banner")
    draw_count = Column(Integer, nullable=False, default=0)
    draws_since_rare = Column(Integer, nullable=False, default=0, server_default=text("0"))
    armor_fragments = Column(Integer, nullable=False, default=0)
    armor_fragments_by_slot_json = Column(Text, nullable=False, default="{}")
    weapon_fragments = Column(Integer, nullable=False, default=0)
    rare_equipment_fragments = Column(Integer, nullable=False, default=0)
    rare_pet_fragments = Column(Integer, nullable=False, default=0)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class GamePetState(Base):
    """Student pet inventory not tied to an individual pet asset."""

    __tablename__ = "game_pet_states"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    cat_food_count = Column(Integer, nullable=False, default=0)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class GameAchievementState(Base):
    """Monotonic revision for a student's achievement collection."""

    __tablename__ = "game_achievement_states"
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, unique=True, index=True)
    revision = Column(Integer, nullable=False, default=1)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)


class GameAchievement(Base):
    """First-clear and no-damage achievements earned by confirmed runs."""

    __tablename__ = "game_achievements"
    __table_args__ = (
        UniqueConstraint("student_id", "achievement_id", name="uq_game_achievement_student_id"),
    )
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    achievement_id = Column(String(180), nullable=False)
    dungeon_id = Column(String(100), nullable=False)
    difficulty = Column(String(20), nullable=False)
    kind = Column(String(30), nullable=False)
    status = Column(String(20), nullable=False, default="claimable", index=True)
    reward_coins = Column(Integer, nullable=False, default=100)
    source_run_id = Column(String(120), nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    claimed_at = Column(DateTime, nullable=True)


class GameChest(Base):
    """Persistent server-generated three-variable lock and deferred reward."""

    __tablename__ = "game_chests"
    __table_args__ = (UniqueConstraint("chest_id", name="uq_game_chest_id"),)
    id = Column(Integer, primary_key=True, index=True)
    chest_id = Column(String(120), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    source_run_id = Column(String(120), nullable=False, index=True)
    dungeon_id = Column(String(100), nullable=False)
    difficulty = Column(String(20), nullable=False)
    contract_version = Column(Integer, nullable=False, default=2, server_default=text("2"))
    tier = Column(String(20), nullable=False, default="advanced", server_default=text("'advanced'"))
    energy_threshold = Column(Integer, nullable=False, default=0, server_default=text("0"))
    status = Column(String(20), nullable=False, default="locked", index=True)
    puzzle_json = Column(Text, nullable=False)
    solution_json = Column(Text, nullable=False)
    attempt_count = Column(Integer, nullable=False, default=0)
    coin_reward = Column(Integer, nullable=False, default=100)
    diamond_reward = Column(Integer, nullable=False, default=5)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    opened_at = Column(DateTime, nullable=True)


class GameChestAttempt(Base):
    """Idempotent answer submissions for a chest lock."""

    __tablename__ = "game_chest_attempts"
    __table_args__ = (UniqueConstraint("chest_id", "client_request_id", name="uq_game_chest_attempt_request"),)
    id = Column(Integer, primary_key=True, index=True)
    chest_id = Column(String(120), nullable=False, index=True)
    client_request_id = Column(String(160), nullable=False)
    request_fingerprint = Column(String(64), nullable=False)
    response_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class GameGachaDraw(Base):
    """Immutable, idempotent card-pool result retained for audit and sync."""

    __tablename__ = "game_gacha_draws"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_game_gacha_draw_idempotency"),)
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    banner_id = Column(String(100), nullable=False)
    contract_version = Column(Integer, nullable=False, default=2, server_default=text("2"))
    config_version = Column(Integer, nullable=False, default=1)
    idempotency_key = Column(String(240), nullable=False)
    quantity = Column(Integer, nullable=False)
    cost = Column(Integer, nullable=False)
    draw_count_before = Column(Integer, nullable=False)
    draw_count_after = Column(Integer, nullable=False)
    results_json = Column(Text, nullable=False, default="[]")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class GameDiamondTransaction(Base):
    __tablename__ = "game_diamond_transactions"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_game_diamond_idempotency"),)
    id = Column(Integer, primary_key=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    session_id = Column(Integer, ForeignKey("game_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    assignment_id = Column(String(64), nullable=False, index=True)
    practice_date = Column(String(32), nullable=False, index=True)
    amount = Column(Integer, nullable=False)
    reason = Column(String(30), nullable=False, index=True)
    idempotency_key = Column(String(240), nullable=False)
    details_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)


class FixedDungeonRun(Base):
    """A persistent run for the local fixed-dungeon prototype."""

    __tablename__ = "fixed_dungeon_runs"
    __table_args__ = (UniqueConstraint("run_id", name="uq_fixed_dungeon_run_id"),)

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    student_name = Column(String(100), nullable=False, default="测试学生")
    pet_asset_id = Column(String(100), nullable=True)
    dungeon_id = Column(String(100), nullable=False, index=True)
    node_id = Column(String(100), nullable=False, index=True)
    assigned_question_ids_json = Column(Text, nullable=False, default="[]")
    base_question_count = Column(Integer, nullable=False, default=20, server_default=text("20"))
    unused_question_ids_json = Column(Text, nullable=False, default="[]", server_default=text("'[]'"))
    question_pool_json = Column(Text, nullable=False, default="[]", server_default=text("'[]'"))
    started_date = Column(String(32), nullable=False, default="")
    start_client_id = Column(String(160), nullable=False, default="")
    question_pool_version = Column(Integer, nullable=False, default=1)
    package_name = Column(String(100), nullable=False, default="")
    package_difficulty = Column(String(20), nullable=False, default="")
    package_content_version = Column(String(80), nullable=False, default="")
    actual_power = Column(Float, nullable=False, default=10)
    effective_power = Column(Float, nullable=False, default=10)
    power_cap = Column(Integer, nullable=False, default=14)
    contract_version = Column(Integer, nullable=False, default=2, server_default=text("2"))
    question_presentation_version = Column(Integer, nullable=False, default=0, server_default=text("0"))
    current_hp = Column(Float, nullable=False, default=100, server_default=text("100"))
    max_hp = Column(Float, nullable=False, default=100, server_default=text("100"))
    max_hp_bonus_rate = Column(Float, nullable=False, default=0, server_default=text("0"))
    shield_on_run_start = Column(Float, nullable=False, default=0, server_default=text("0"))
    shield_remaining = Column(Float, nullable=False, default=0, server_default=text("0"))
    damage_reduction_rate = Column(Float, nullable=False, default=0, server_default=text("0"))
    dodge_chance = Column(Float, nullable=False, default=0, server_default=text("0"))
    counter_chance = Column(Float, nullable=False, default=0, server_default=text("0"))
    counter_damage = Column(Float, nullable=False, default=0, server_default=text("0"))
    heal_every_correct_count = Column(Integer, nullable=False, default=5, server_default=text("5"))
    heal_max_hp_rate = Column(Float, nullable=False, default=0, server_default=text("0"))
    correct_answers_toward_healing = Column(Integer, nullable=False, default=0, server_default=text("0"))
    asset_config_revision = Column(Integer, nullable=False, default=0, server_default=text("0"))
    run_start_asset_config_revision = Column(Integer, nullable=False, default=0, server_default=text("0"))
    damage_cap = Column(Float, nullable=False, default=15, server_default=text("15"))
    chest_energy = Column(Float, nullable=False, default=0, server_default=text("0"))
    chest_tier = Column(String(20), nullable=False, default="none", server_default=text("'none'"))
    last_raw_damage = Column(Float, nullable=False, default=0)
    last_damage = Column(Float, nullable=False, default=0)
    last_armor_damage = Column(Float, nullable=False, default=0)
    last_health_damage = Column(Float, nullable=False, default=0)
    last_armor_overflow_wasted = Column(Float, nullable=False, default=0)
    last_chest_energy_gained = Column(Float, nullable=False, default=0)
    question_batch_size = Column(Integer, nullable=False, default=20, server_default=text("20"))
    question_batch_index = Column(Integer, nullable=False, default=0, server_default=text("0"))
    enemy_max_hp = Column(Float, nullable=False, default=200)
    enemy_hp = Column(Float, nullable=False, default=200)
    enemy_max_armor = Column(Float, nullable=False, default=0)
    enemy_armor = Column(Float, nullable=False, default=0)
    monster_id = Column(String(80), nullable=False, default="")
    armor_type = Column(String(40), nullable=False, default="")
    weapon_asset_id = Column(String(120), nullable=False, default="")
    weapon_level = Column(Integer, nullable=True)
    weapon_power = Column(Float, nullable=False, default=0)
    weapon_damage_type = Column(String(40), nullable=False, default="")
    matchup_formula_version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    combo_correct_count = Column(Integer, nullable=False, default=0)
    combo_required = Column(Integer, nullable=True)
    max_lives = Column(Integer, nullable=False, default=5)
    lives_remaining = Column(Integer, nullable=False, default=5)
    phase = Column(String(20), nullable=False, default="initial")
    status = Column(String(30), nullable=False, default="in_progress", index=True)
    outcome = Column(String(30), nullable=False, default="in_progress", index=True)
    failure_reason = Column(String(80), nullable=False, default="", server_default=text("''"))
    wrong_question_ids_json = Column(Text, nullable=False, default="[]")
    pending_review_ids_json = Column(Text, nullable=False, default="[]")
    next_question_offset = Column(Integer, nullable=False, default=0)
    reward_json = Column(Text, nullable=False, default="{}")
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class FixedDungeonAttempt(Base):
    """One answer in a fixed-dungeon run, including repeated review answers."""

    __tablename__ = "fixed_dungeon_attempts"
    __table_args__ = (UniqueConstraint("run_id", "client_id", name="uq_fixed_dungeon_attempt_client"),)

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    question_id = Column(Integer, nullable=False, index=True)
    phase = Column(String(20), nullable=False, default="initial")
    choice = Column(Text, nullable=False, default="")
    display_choice = Column(String(20), nullable=True)
    question_instance_id = Column(String(120), nullable=True, index=True)
    correct = Column(Boolean, nullable=False, default=False)
    damage = Column(Float, nullable=False, default=0)
    feedback_json = Column(Text, nullable=False, default="{}")
    lives_after = Column(Integer, nullable=False, default=5)
    client_id = Column(String(120), nullable=False)
    answered_at_ms = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)


class GameQuestionPresentation(Base):
    """Immutable cloud-owned display order for one answerable question occurrence."""

    __tablename__ = "game_question_presentations"
    __table_args__ = (
        UniqueConstraint(
            "run_id", "question_id", "phase", "occurrence",
            name="uq_game_question_presentation_occurrence",
        ),
        Index(
            "idx_game_question_presentation_source",
            "student_id", "source_key", "content_version", "created_at",
        ),
    )

    id = Column(Integer, primary_key=True, index=True)
    question_instance_id = Column(String(120), nullable=False, unique=True, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    run_type = Column(String(20), nullable=False)
    question_id = Column(String(160), nullable=False)
    source_key = Column(String(240), nullable=False)
    content_version = Column(String(64), nullable=False)
    phase = Column(String(20), nullable=False)
    occurrence = Column(Integer, nullable=False, default=1)
    display_order_json = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)


class FixedDungeonReward(Base):
    """Idempotent reward ledger for the local prototype."""

    __tablename__ = "fixed_dungeon_rewards"
    __table_args__ = (UniqueConstraint("idempotency_key", name="uq_fixed_dungeon_reward_key"),)

    id = Column(Integer, primary_key=True, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    reward_date = Column(String(32), nullable=False, index=True)
    amount = Column(Integer, nullable=False, default=0)
    daily_reward_amount = Column(Integer, nullable=False, default=0)
    perfect_bonus = Column(Integer, nullable=False, default=0)
    remaining_lives = Column(Integer, nullable=False, default=0)
    idempotency_key = Column(String(240), nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)


class GameQuestionReport(Base):
    """Idempotent student reports for a published dungeon question."""

    __tablename__ = "game_question_reports"
    __table_args__ = (
        UniqueConstraint("session_id", "client_request_id", name="uq_game_question_report_request"),
    )

    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(String(120), nullable=False, unique=True, index=True)
    client_request_id = Column(String(160), nullable=False)
    session_id = Column(Integer, nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    question_id = Column(String(160), nullable=False, index=True)
    dungeon_id = Column(String(100), nullable=False, index=True)
    difficulty = Column(String(20), nullable=False)
    package_version = Column(Integer, nullable=False)
    content_version = Column(String(80), nullable=False)
    report_type = Column(String(30), nullable=False)
    description = Column(Text, nullable=False, default="")
    status = Column(String(20), nullable=False, default="open", index=True)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)
    cloud_synced_at = Column(DateTime, nullable=True, index=True)


class QuestionIssueReport(Base):
    """Teacher-reported question/output problem (print garbling, content, formula).

    Reports are created from the wrong-book and lesson-prep pages, where a
    teacher notices printing problems that are invisible in the browser. The
    record intentionally has no foreign key to ``questions``: deleting a
    question must not erase the audit trail, and the module-one filter simply
    ignores reports whose question no longer exists.
    """

    __tablename__ = "question_issue_reports"
    __table_args__ = (
        Index("idx_question_issue_reports_question", "question_id", "status", "id"),
        Index("idx_question_issue_reports_status", "status", "id"),
        Index("idx_question_issue_reports_module", "module", "status", "id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    report_id = Column(String(120), nullable=False, unique=True, index=True)
    question_id = Column(Integer, nullable=False, index=True)
    module = Column(String(30), nullable=False, index=True)
    context_id = Column(String(120), nullable=False, default="")
    context_label = Column(String(255), nullable=False, default="")
    report_type = Column(String(30), nullable=False)
    description = Column(Text, nullable=False, default="")
    # 知识漫游里是学生点报错，备课台 / 错题本是老师点报错；这里记「谁报的」。
    reporter = Column(String(120), nullable=False, default="", server_default="")
    status = Column(String(20), nullable=False, default="open", index=True)
    revision = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)
    updated_at = Column(
        DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False
    )


class GameRunFeedback(Base):
    """One optional experience-feedback submission per authenticated game run."""

    __tablename__ = "game_run_feedback"
    __table_args__ = (
        UniqueConstraint("session_id", "client_request_id", name="uq_game_run_feedback_request"),
        UniqueConstraint("run_id", name="uq_game_run_feedback_run"),
    )

    id = Column(Integer, primary_key=True, index=True)
    feedback_id = Column(String(120), nullable=False, unique=True, index=True)
    client_request_id = Column(String(160), nullable=False)
    session_id = Column(Integer, ForeignKey("game_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="SET NULL"), nullable=True, index=True)
    run_id = Column(String(120), nullable=False, index=True)
    run_type = Column(String(20), nullable=False)
    daily_mode = Column(String(20), nullable=True)
    dungeon_id = Column(String(100), nullable=True, index=True)
    dungeon_title = Column(String(160), nullable=True)
    difficulty = Column(String(20), nullable=True)
    description = Column(Text, nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)


class GameMail(Base):
    """Immutable teacher-authored message and optional resource reward."""

    __tablename__ = "game_mails"
    __table_args__ = (UniqueConstraint("client_request_id", name="uq_game_mail_request"),)

    id = Column(Integer, primary_key=True, index=True)
    mail_id = Column(String(120), nullable=False, unique=True, index=True)
    category = Column(String(20), nullable=False, index=True)
    title = Column(String(160), nullable=False)
    content = Column(Text, nullable=False, default="")
    reward_resource_key = Column(String(100), nullable=True)
    reward_amount = Column(Integer, nullable=False, default=0)
    reward_display_name = Column(String(160), nullable=True)
    reward_unit = Column(String(30), nullable=True)
    reward_items_json = Column(Text, nullable=False, default="[]")
    client_request_id = Column(String(160), nullable=False)
    request_fingerprint = Column(String(64), nullable=False)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)


class GameMailRecipient(Base):
    """Per-student inbox state for a shared immutable mail message."""

    __tablename__ = "game_mail_recipients"
    __table_args__ = (
        UniqueConstraint("mail_id", "student_id", name="uq_game_mail_recipient"),
        Index("idx_game_mail_recipient_inbox", "student_id", "deleted_at", "id"),
    )

    id = Column(Integer, primary_key=True, index=True)
    mail_id = Column(String(120), ForeignKey("game_mails.mail_id", ondelete="CASCADE"), nullable=False, index=True)
    student_id = Column(Integer, ForeignKey("students.id", ondelete="CASCADE"), nullable=False, index=True)
    read_at = Column(DateTime, nullable=True)
    claimed_at = Column(DateTime, nullable=True)
    deleted_at = Column(DateTime, nullable=True)
    claim_request_id = Column(String(160), nullable=True)
    claim_fingerprint = Column(String(64), nullable=True)
    claim_transaction_id = Column(String(240), nullable=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False, index=True)


class GameDungeonPackage(Base):
    """Immutable reviewed publication, including its full answer snapshot."""

    __tablename__ = "game_dungeon_packages"
    __table_args__ = (
        UniqueConstraint("dungeon_id", "difficulty", "package_version", name="uq_game_dungeon_version"),
        UniqueConstraint("dungeon_id", "difficulty", "content_version", name="uq_game_dungeon_content"),
    )

    id = Column(Integer, primary_key=True, index=True)
    dungeon_id = Column(String(100), nullable=False, index=True)
    difficulty = Column(String(20), nullable=False, index=True)
    package_version = Column(Integer, nullable=False)
    content_version = Column(String(80), nullable=False, index=True)
    package_name = Column(String(100), nullable=False)
    package_json = Column(Text, nullable=False)
    archive_name = Column(String(160), nullable=False)
    status = Column(String(20), nullable=False, default="published")
    published_at = Column(DateTime, default=_utcnow_naive, nullable=False)


class AIQuestionSession(Base):
    """Local Module 5 conversation and its replaceable working set."""

    __tablename__ = "ai_question_sessions"

    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), default="", nullable=False)
    config_json = Column(Text, default="{}", nullable=False)
    messages_json = Column(Text, default="[]", nullable=False)
    workspace_json = Column(Text, default="[]", nullable=False)
    publish_batch_id = Column(String(128), default="", nullable=False)
    status = Column(String(30), default="working", nullable=False, index=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)
    updated_at = Column(DateTime, default=_utcnow_naive, onupdate=_utcnow_naive, nullable=False)

    def to_dict(self):
        def parsed(raw, fallback):
            try:
                value = json.loads(raw or "")
                return value if isinstance(value, type(fallback)) else fallback
            except (TypeError, ValueError):
                return fallback

        return {
            "id": self.id,
            "title": self.title or "",
            "config": parsed(self.config_json, {}),
            "messages": parsed(self.messages_json, []),
            "workspace": parsed(self.workspace_json, []),
            "publish_batch_id": self.publish_batch_id or "",
            "status": self.status or "working",
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
            "updated_at": self.updated_at.isoformat() + "Z" if self.updated_at else None,
        }


class AIQuestionVersion(Base):
    """Immutable local snapshot created only after a full Module 5 publish."""

    __tablename__ = "ai_question_versions"
    __table_args__ = (
        UniqueConstraint("session_id", "version", name="uq_ai_question_version"),
    )

    id = Column(Integer, primary_key=True, index=True)
    session_id = Column(Integer, ForeignKey("ai_question_sessions.id", ondelete="CASCADE"), nullable=False, index=True)
    version = Column(Integer, default=1, nullable=False)
    config_json = Column(Text, default="{}", nullable=False)
    prompt_text = Column(Text, default="", nullable=False)
    questions_json = Column(Text, default="[]", nullable=False)
    imported_question_ids_json = Column(Text, default="[]", nullable=False)
    batch_id = Column(String(128), default="", nullable=False, index=True)
    status = Column(String(30), default="published", nullable=False, index=True)
    created_at = Column(DateTime, default=_utcnow_naive, nullable=False)

    def to_dict(self):
        def parsed(raw, fallback):
            try:
                value = json.loads(raw or "")
                return value if isinstance(value, type(fallback)) else fallback
            except (TypeError, ValueError):
                return fallback

        return {
            "id": self.id,
            "session_id": self.session_id,
            "version": self.version,
            "config": parsed(self.config_json, {}),
            "prompt": self.prompt_text or "",
            "questions": parsed(self.questions_json, []),
            "imported_question_ids": parsed(self.imported_question_ids_json, []),
            "batch_id": self.batch_id or "",
            "status": self.status or "published",
            "created_at": self.created_at.isoformat() + "Z" if self.created_at else None,
        }

# Dependency to get db session
def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()

# Create tables
def init_db():
    from mathbank.db_migrations import (
        LEGACY_REQUIRED_TABLES,
        LATEST_SCHEMA_VERSION,
        REQUIRED_TABLES,
        create_pre_migration_backup,
        migrate_database,
        schema_version,
        _validate_finished_handout_link_schema,
        _validate_xkw_schema,
    )

    # Refuse a future schema before create_all or any legacy ALTER can mutate it.
    current_version = schema_version(engine)
    if current_version > LATEST_SCHEMA_VERSION:
        raise RuntimeError(
            f"数据库版本 {current_version} 高于程序支持版本 "
            f"{LATEST_SCHEMA_VERSION}，请升级程序。"
        )
    with engine.connect() as connection:
        existing_tables = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
        core_tables = existing_tables & LEGACY_REQUIRED_TABLES
        if existing_tables:
            upgradeable_layouts = (
                {"questions"},
                {"questions", "question_curriculums"},
                LEGACY_REQUIRED_TABLES,
            )
            if current_version != 0:
                upgradeable_layouts = (LEGACY_REQUIRED_TABLES,)
            if core_tables not in upgradeable_layouts:
                missing = ", ".join(sorted(LEGACY_REQUIRED_TABLES - core_tables))
                raise RuntimeError(f"数据库结构不完整，缺少必要数据表: {missing}")
            if current_version >= LATEST_SCHEMA_VERSION:
                missing = REQUIRED_TABLES - existing_tables
                if missing:
                    raise RuntimeError(
                        "数据库结构不完整，缺少必要数据表: "
                        + ", ".join(sorted(missing))
                    )

            # Old releases legitimately had only the question tables.  Accept
            # those known layouts, but reject a similarly named damaged table
            # before create_all can disguise the missing core columns.
            required_columns = {
                "questions": {
                    "id", "content", "question_type", "category_compulsory",
                    "category_chapter", "category_knowledge", "difficulty",
                    "source", "answer_markdown", "image_paths", "created_at",
                },
                "question_curriculums": {
                    "id", "question_id", "version_code", "compulsory",
                    "chapter", "knowledge",
                },
                "papers": {
                    "id", "title", "subtitle", "paper_type", "total_score",
                    "metadata_json", "created_at",
                },
                "paper_questions": {
                    "id", "paper_id", "question_id", "order_index", "score",
                },
            }
            if current_version >= 3:
                required_columns["questions"].add("answer_tikz_assets")
            if current_version >= 4:
                required_columns["questions"].add("tikz_reference_image_path")
            if current_version >= 5:
                required_columns["questions"].add("content_tikz_assets")
            if current_version >= 9:
                required_columns["questions"].add("figure_size")
                required_columns["questions"].add("figure_align_custom")
            if current_version >= LATEST_SCHEMA_VERSION:
                required_columns["questions"].update(
                    {"format_reviewed_hash", "format_revision_hash", "is_favorite"}
                )
            # Validate versioned state before create_all or legacy normalizers
            # can mutate a damaged database. The migration repeats these checks
            # under its write lock, closing races after this read-only preflight.
            if current_version in (61, 62, 63):
                if current_version == 63:
                    from mathbank.xkw_migration import validate_xkw_foreign_keys
                    validate_xkw_foreign_keys(connection)
                elif connection.exec_driver_sql('PRAGMA foreign_key_check').first():
                    raise RuntimeError('existing foreign key violations prevent migration')
                if current_version < 63 and connection.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE name GLOB 'xkw_*' LIMIT 1"
                ).first():
                    raise RuntimeError('Unexpected XKW objects before schema v63')
                link_present = connection.exec_driver_sql(
                    "SELECT 1 FROM sqlite_master WHERE name IN "
                    "('finished_handout_link_versions','finished_handout_link_lookup') LIMIT 1"
                ).first()
                if current_version >= 62 or link_present:
                    _validate_finished_handout_link_schema(connection)
                if current_version >= 63:
                    _validate_xkw_schema(connection)
            for table_name in core_tables:
                columns = {
                    row[1]
                    for row in connection.exec_driver_sql(
                        f'PRAGMA table_info("{table_name}")'
                    ).fetchall()
                }
                missing_columns = required_columns[table_name] - columns
                if missing_columns:
                    missing = ", ".join(sorted(missing_columns))
                    raise RuntimeError(
                        f"数据库表 {table_name} 缺少核心字段: {missing}"
                    )
    pre_migration_backup = None
    if current_version < LATEST_SCHEMA_VERSION and existing_tables:
        pre_migration_backup = create_pre_migration_backup(
            engine,
            from_version=current_version,
            to_version=LATEST_SCHEMA_VERSION,
        )

    if existing_tables:
        # Existing databases must leave fingerprint table/index creation or
        # replacement to the explicit migration transaction below.  create_all
        # remains responsible only for filling the known legacy core layout
        # when upgrading very old question-only databases.
        Base.metadata.create_all(
            bind=engine,
            tables=[
                Question.__table__,
                QuestionKnowledgePoint.__table__,
                QuestionCurriculum.__table__,
                Paper.__table__,
                PaperQuestion.__table__,
            ],
        )
    else:
        Base.metadata.create_all(bind=engine)
    # Create indexes manually and execute automatic migrations for SQLite databases to ensure maximum performance at scale
    try:
        with engine.begin() as conn:
            # Check column existence
            cursor = conn.execute(text("PRAGMA table_info(questions)"))
            columns = [row[1] for row in cursor.fetchall()]
            
            if "review" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN review TEXT DEFAULT ''"))
                print("Added column 'review' to questions table successfully.")
                
            if "association_group_id" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN association_group_id VARCHAR(100) DEFAULT ''"))
                print("Added column 'association_group_id' to questions table successfully.")
                
            if "tikz_code" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN tikz_code TEXT DEFAULT ''"))
                print("Added column 'tikz_code' to questions table successfully.")

            if "figure_align" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN figure_align VARCHAR(50) DEFAULT 'right'"))
                print("Added column 'figure_align' to questions table successfully.")
                
            if "tags" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN tags TEXT DEFAULT ''"))
                print("Added column 'tags' to questions table successfully.")
                
            if "usage_count" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN usage_count INTEGER DEFAULT 0"))
                print("Added column 'usage_count' to questions table successfully.")

            conn.execute(text("""
                UPDATE questions
                SET difficulty='basic'
                WHERE lower(trim(difficulty)) IN ('basic', 'easy_error', 'normal', 'easy')
                   OR trim(difficulty) IN ('基础', '基础题')
            """))
            conn.execute(text("""
                UPDATE questions
                SET difficulty='medium'
                WHERE lower(trim(difficulty)) IN ('medium', 'challenge')
                   OR trim(difficulty) IN ('中等', '中等题')
            """))
            conn.execute(text("""
                UPDATE questions
                SET difficulty='advanced'
                WHERE lower(trim(difficulty)) IN ('advanced', 'qiangji', 'hard')
                   OR trim(difficulty) IN ('压轴', '压轴题')
            """))

            if "primary_knowledge_point_id" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN primary_knowledge_point_id VARCHAR(100) DEFAULT ''"))
                print("Added column 'primary_knowledge_point_id' to questions table successfully.")

            if "knowledge_confirmed" not in columns:
                conn.execute(text("ALTER TABLE questions ADD COLUMN knowledge_confirmed INTEGER NOT NULL DEFAULT 0"))
                print("Added column 'knowledge_confirmed' to questions table successfully.")

            QuestionKnowledgePoint.__table__.create(bind=conn, checkfirst=True)
                
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_category_compulsory ON questions (category_compulsory)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_category_chapter ON questions (category_chapter)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_category_knowledge ON questions (category_knowledge)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_question_type ON questions (question_type)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_difficulty ON questions (difficulty)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_association_group_id ON questions (association_group_id)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_tags ON questions (tags)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_questions_usage_count ON questions (usage_count)"))

            # Create indexes on question_curriculums
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_question_curriculums_lookup ON question_curriculums (version_code, compulsory, chapter, knowledge)"))
            conn.execute(text("CREATE INDEX IF NOT EXISTS idx_question_curriculums_qid ON question_curriculums (question_id)"))

            # Auto-migrate legacy data to A-version question_curriculums
            cursor = conn.execute(text("SELECT COUNT(*) FROM question_curriculums"))
            count = cursor.fetchone()[0]
            if count == 0:
                conn.execute(text("""
                    INSERT INTO question_curriculums (question_id, version_code, compulsory, chapter, knowledge)
                    SELECT id, 'A', category_compulsory, category_chapter, category_knowledge
                    FROM questions
                """))
                print("Successfully auto-migrated legacy question categories to A-version question_curriculums mapping.")
    except Exception as e:
        raise RuntimeError("数据库旧字段或索引迁移失败，服务已停止启动") from e

    migration_result = migrate_database(
        engine, pre_migration_backup=pre_migration_backup
    )
    configure_sqlite_wal(engine)
    if migration_result.get("from_version") != migration_result.get("to_version"):
        print(f"[Database] Schema migration complete: {migration_result}")
