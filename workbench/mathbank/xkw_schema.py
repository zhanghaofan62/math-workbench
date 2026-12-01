"""Additive schema for the future XKW catalog and isolated BKT epoch.

The migration coordinator owns the surrounding BEGIN IMMEDIATE/backup/version
change. This module does not commit, activate an epoch, or touch legacy tables.
"""
from __future__ import annotations

import sqlite3


STATEMENTS = (
    """CREATE TABLE IF NOT EXISTS xkw_catalog_revisions (
        revision TEXT PRIMARY KEY, source_sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL, status TEXT NOT NULL CHECK(status IN ('draft','published','retired'))
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_catalog_revisions_no_replace BEFORE INSERT ON xkw_catalog_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision=NEW.revision)
        BEGIN SELECT RAISE(ABORT, 'catalog revision identity is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_catalog_revisions_no_identity_update BEFORE UPDATE OF revision,source_sha256,created_at ON xkw_catalog_revisions
        BEGIN SELECT RAISE(ABORT, 'catalog revision identity is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_catalog_revisions_no_status_rewind BEFORE UPDATE OF status ON xkw_catalog_revisions
        WHEN (OLD.status='published' AND NEW.status='draft') OR (OLD.status='retired' AND NEW.status<>'retired')
        BEGIN SELECT RAISE(ABORT, 'catalog status cannot rewind'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_catalog_revisions_no_delete BEFORE DELETE ON xkw_catalog_revisions
        BEGIN SELECT RAISE(ABORT, 'catalog revision identity is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_nodes (
        node_id TEXT PRIMARY KEY, created_revision TEXT NOT NULL,
        FOREIGN KEY(created_revision) REFERENCES xkw_catalog_revisions(revision)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_nodes_no_replace BEFORE INSERT ON xkw_nodes
        WHEN EXISTS(SELECT 1 FROM xkw_nodes WHERE node_id=NEW.node_id)
        BEGIN SELECT RAISE(ABORT, 'node identities are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_nodes_no_published_insert BEFORE INSERT ON xkw_nodes
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision=NEW.created_revision AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_nodes_no_update BEFORE UPDATE ON xkw_nodes
        BEGIN SELECT RAISE(ABORT, 'node identities are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_nodes_no_delete BEFORE DELETE ON xkw_nodes
        BEGIN SELECT RAISE(ABORT, 'node identities are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_node_revisions (
        revision TEXT NOT NULL, node_id TEXT NOT NULL, parent_id TEXT,
        title TEXT NOT NULL, system TEXT NOT NULL, path_json TEXT NOT NULL,
        path_text TEXT NOT NULL, is_leaf INTEGER NOT NULL CHECK(is_leaf IN (0,1)),
        PRIMARY KEY(revision,node_id), UNIQUE(revision,path_text),
        FOREIGN KEY(revision) REFERENCES xkw_catalog_revisions(revision),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(parent_id) REFERENCES xkw_nodes(node_id)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_revisions_no_published_insert BEFORE INSERT ON xkw_node_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision=NEW.revision AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_revisions_no_published_update BEFORE UPDATE ON xkw_node_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision IN (OLD.revision,NEW.revision) AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_revisions_no_published_delete BEFORE DELETE ON xkw_node_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision=OLD.revision AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_path_aliases (
        revision TEXT NOT NULL, path_text TEXT NOT NULL, node_id TEXT NOT NULL,
        kind TEXT NOT NULL CHECK(kind IN ('current','historical')),
        PRIMARY KEY(revision,path_text),
        FOREIGN KEY(revision) REFERENCES xkw_catalog_revisions(revision),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_path_aliases_no_published_insert BEFORE INSERT ON xkw_path_aliases
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision=NEW.revision AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_path_aliases_no_published_update BEFORE UPDATE ON xkw_path_aliases
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision IN (OLD.revision,NEW.revision) AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_path_aliases_no_published_delete BEFORE DELETE ON xkw_path_aliases
        WHEN EXISTS(SELECT 1 FROM xkw_catalog_revisions WHERE revision=OLD.revision AND status<>'draft')
        BEGIN SELECT RAISE(ABORT, 'published catalog is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_node_lineage (
        id INTEGER PRIMARY KEY, from_node_id TEXT NOT NULL, to_node_id TEXT NOT NULL,
        action TEXT NOT NULL CHECK(action IN ('split','merge')),
        reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL, reason TEXT NOT NULL,
        FOREIGN KEY(from_node_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(to_node_id) REFERENCES xkw_nodes(node_id),
        UNIQUE(from_node_id,to_node_id,action), CHECK(from_node_id<>to_node_id)
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_location_revisions (
        revision TEXT PRIMARY KEY, input_sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
        catalog_revision TEXT NOT NULL REFERENCES xkw_catalog_revisions(revision)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_location_revisions_no_replace BEFORE INSERT ON xkw_location_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_location_revisions WHERE revision=NEW.revision)
        BEGIN SELECT RAISE(ABORT, 'location revision is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_location_revisions_no_update BEFORE UPDATE ON xkw_location_revisions
        BEGIN SELECT RAISE(ABORT, 'location revision is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_location_revisions_no_delete BEFORE DELETE ON xkw_location_revisions
        BEGIN SELECT RAISE(ABORT, 'location revision is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_node_location_evidence (
        revision TEXT NOT NULL, node_id TEXT NOT NULL, position_status TEXT NOT NULL
          CHECK(position_status IN ('has_candidates','no_evidence','unrecognized')),
        evidence_json TEXT NOT NULL,
        PRIMARY KEY(revision,node_id),
        FOREIGN KEY(revision) REFERENCES xkw_location_revisions(revision),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_evidence_no_replace BEFORE INSERT ON xkw_node_location_evidence
        WHEN EXISTS(SELECT 1 FROM xkw_node_location_evidence WHERE revision=NEW.revision AND node_id=NEW.node_id)
        BEGIN SELECT RAISE(ABORT, 'node evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_evidence_no_update BEFORE UPDATE ON xkw_node_location_evidence
        BEGIN SELECT RAISE(ABORT, 'node evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_evidence_no_delete BEFORE DELETE ON xkw_node_location_evidence
        BEGIN SELECT RAISE(ABORT, 'node evidence is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_node_locations (
        revision TEXT NOT NULL, node_id TEXT NOT NULL, school_system TEXT NOT NULL,
        grade TEXT NOT NULL, term TEXT NOT NULL, chapter TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('unclassified','foundation','application')),
        status TEXT NOT NULL CHECK(status IN ('candidate','confirmed','rejected')),
        evidence_json TEXT NOT NULL, reviewer TEXT NOT NULL DEFAULT '', reviewed_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(revision,node_id,school_system,grade,term,chapter,role),
        FOREIGN KEY(revision) REFERENCES xkw_location_revisions(revision),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(revision,node_id) REFERENCES xkw_node_location_evidence(revision,node_id),
        CHECK(status <> 'confirmed' OR (role <> 'unclassified' AND reviewer <> '' AND reviewed_at <> ''))
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_locations_no_replace BEFORE INSERT ON xkw_node_locations
        WHEN EXISTS(SELECT 1 FROM xkw_node_locations WHERE revision=NEW.revision AND node_id=NEW.node_id
          AND school_system=NEW.school_system AND grade=NEW.grade AND term=NEW.term
          AND chapter=NEW.chapter AND role=NEW.role)
        BEGIN SELECT RAISE(ABORT, 'location evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_locations_no_overwrite BEFORE UPDATE ON xkw_node_locations
        WHEN EXISTS(SELECT 1 FROM xkw_node_locations WHERE revision=NEW.revision AND node_id=NEW.node_id
          AND school_system=NEW.school_system AND grade=NEW.grade AND term=NEW.term
          AND chapter=NEW.chapter AND role=NEW.role AND rowid<>OLD.rowid)
        BEGIN SELECT RAISE(ABORT, 'location evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_locations_no_evidence_update BEFORE UPDATE OF
        revision,node_id,school_system,grade,term,chapter,evidence_json ON xkw_node_locations
        BEGIN SELECT RAISE(ABORT, 'location evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_node_locations_no_delete BEFORE DELETE ON xkw_node_locations
        BEGIN SELECT RAISE(ABORT, 'location evidence is immutable'); END""",
    """CREATE UNIQUE INDEX IF NOT EXISTS xkw_one_confirmed_foundation
        ON xkw_node_locations(revision,node_id,school_system) WHERE status='confirmed' AND role='foundation'""",
    """CREATE TRIGGER IF NOT EXISTS xkw_no_replace_foundation_insert BEFORE INSERT ON xkw_node_locations
        WHEN NEW.status='confirmed' AND NEW.role='foundation' AND EXISTS(
          SELECT 1 FROM xkw_node_locations WHERE revision=NEW.revision AND node_id=NEW.node_id
          AND school_system=NEW.school_system AND status='confirmed' AND role='foundation')
        BEGIN SELECT RAISE(ABORT, 'confirmed foundation already exists'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_no_replace_foundation_update BEFORE UPDATE ON xkw_node_locations
        WHEN NEW.status='confirmed' AND NEW.role='foundation' AND EXISTS(
          SELECT 1 FROM xkw_node_locations WHERE revision=NEW.revision AND node_id=NEW.node_id
          AND school_system=NEW.school_system AND status='confirmed' AND role='foundation' AND rowid<>OLD.rowid)
        BEGIN SELECT RAISE(ABORT, 'confirmed foundation already exists'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_location_review_events (
        request_id TEXT PRIMARY KEY, revision TEXT NOT NULL, target_kind TEXT NOT NULL
          CHECK(target_kind IN ('node_location','question_scope')),
        target_key TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('confirm','reject')),
        evidence_sha256 TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
        reason TEXT NOT NULL, reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL,
        CHECK(request_id<>'' AND target_key<>'' AND evidence_sha256<>'' AND reason<>'' AND reviewer<>'' AND reviewed_at<>'')
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_location_review_events_no_replace BEFORE INSERT ON xkw_location_review_events
        WHEN EXISTS(SELECT 1 FROM xkw_location_review_events WHERE request_id=NEW.request_id)
        BEGIN SELECT RAISE(ABORT, 'review events are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_location_review_events_no_update BEFORE UPDATE ON xkw_location_review_events
        BEGIN SELECT RAISE(ABORT, 'review events are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_location_review_events_no_delete BEFORE DELETE ON xkw_location_review_events
        BEGIN SELECT RAISE(ABORT, 'review events are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_question_scope_revisions (
        revision TEXT PRIMARY KEY, input_sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
        catalog_revision TEXT NOT NULL REFERENCES xkw_catalog_revisions(revision)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_scope_revisions_no_replace BEFORE INSERT ON xkw_question_scope_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_question_scope_revisions WHERE revision=NEW.revision)
        BEGIN SELECT RAISE(ABORT, 'question scope revision is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_scope_revisions_no_update BEFORE UPDATE ON xkw_question_scope_revisions
        BEGIN SELECT RAISE(ABORT, 'question scope revision is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_scope_revisions_no_delete BEFORE DELETE ON xkw_question_scope_revisions
        BEGIN SELECT RAISE(ABORT, 'question scope revision is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_question_scopes (
        revision TEXT NOT NULL, question_id INTEGER NOT NULL, school_system TEXT NOT NULL,
        max_grade_level REAL, status TEXT NOT NULL CHECK(status IN ('candidate','confirmed','rejected')),
        evidence_json TEXT NOT NULL, reviewer TEXT NOT NULL DEFAULT '', reviewed_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(revision,question_id,school_system),
        FOREIGN KEY(revision) REFERENCES xkw_question_scope_revisions(revision),
        CHECK(max_grade_level IS NULL OR max_grade_level >= 0),
        CHECK(status <> 'confirmed' OR (max_grade_level IS NOT NULL AND reviewer <> '' AND reviewed_at <> ''))
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_question_scopes_no_replace BEFORE INSERT ON xkw_question_scopes
        WHEN EXISTS(SELECT 1 FROM xkw_question_scopes WHERE revision=NEW.revision AND question_id=NEW.question_id
                    AND school_system=NEW.school_system)
        BEGIN SELECT RAISE(ABORT, 'question scope evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_question_scopes_no_evidence_update BEFORE UPDATE OF
        revision,question_id,school_system,evidence_json ON xkw_question_scopes
        BEGIN SELECT RAISE(ABORT, 'question scope evidence is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_question_scopes_no_delete BEFORE DELETE ON xkw_question_scopes
        BEGIN SELECT RAISE(ABORT, 'question scope evidence is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_relation_revisions (
        revision TEXT PRIMARY KEY, catalog_revision TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(catalog_revision) REFERENCES xkw_catalog_revisions(revision)
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_relations (
        revision TEXT NOT NULL, prerequisite_id TEXT NOT NULL, successor_id TEXT NOT NULL,
        relation_type TEXT NOT NULL CHECK(relation_type IN ('required','helpful')),
        status TEXT NOT NULL CHECK(status IN ('candidate','confirmed','rejected','disabled')),
        source TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', evidence TEXT NOT NULL DEFAULT '',
        reviewer TEXT NOT NULL DEFAULT '', reviewed_at TEXT NOT NULL DEFAULT '',
        PRIMARY KEY(revision,prerequisite_id,successor_id),
        FOREIGN KEY(revision) REFERENCES xkw_relation_revisions(revision),
        FOREIGN KEY(prerequisite_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(successor_id) REFERENCES xkw_nodes(node_id),
        CHECK(prerequisite_id<>successor_id),
        CHECK(status <> 'confirmed' OR (source <> '' AND reason <> '' AND evidence <> '' AND reviewer <> '' AND reviewed_at <> ''))
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_relation_review_events (
        request_id TEXT PRIMARY KEY, revision TEXT NOT NULL, prerequisite_id TEXT NOT NULL,
        successor_id TEXT NOT NULL, action TEXT NOT NULL CHECK(action IN ('confirm','reject','disable')),
        before_json TEXT NOT NULL, after_json TEXT NOT NULL, source TEXT NOT NULL, reason TEXT NOT NULL,
        evidence TEXT NOT NULL, reviewer TEXT NOT NULL, reviewed_at TEXT NOT NULL,
        FOREIGN KEY(revision) REFERENCES xkw_relation_revisions(revision),
        FOREIGN KEY(prerequisite_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(successor_id) REFERENCES xkw_nodes(node_id),
        CHECK(request_id<>'' AND source<>'' AND reason<>'' AND evidence<>'' AND reviewer<>'' AND reviewed_at<>'')
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_relation_review_events_no_replace BEFORE INSERT ON xkw_relation_review_events
        WHEN EXISTS(SELECT 1 FROM xkw_relation_review_events WHERE request_id=NEW.request_id)
        BEGIN SELECT RAISE(ABORT, 'relation review events are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_relation_review_events_no_update BEFORE UPDATE ON xkw_relation_review_events
        BEGIN SELECT RAISE(ABORT, 'relation review events are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_relation_review_events_no_delete BEFORE DELETE ON xkw_relation_review_events
        BEGIN SELECT RAISE(ABORT, 'relation review events are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_legacy_session_fk_exceptions (
        session_id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, legacy_uuid TEXT NOT NULL,
        source_version INTEGER NOT NULL CHECK(source_version BETWEEN 0 AND 60), recorded_at TEXT NOT NULL,
        CHECK(session_id>0 AND student_id>0 AND legacy_uuid<>'' AND recorded_at<>'')
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_legacy_fk_seal (
        singleton INTEGER PRIMARY KEY CHECK(singleton=1), exception_count INTEGER NOT NULL CHECK(exception_count>=0),
        records_sha256 TEXT NOT NULL CHECK(length(records_sha256)=64)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_fk_seal_no_replace BEFORE INSERT ON xkw_legacy_fk_seal
        WHEN EXISTS(SELECT 1 FROM xkw_legacy_fk_seal WHERE singleton=NEW.singleton)
        BEGIN SELECT RAISE(ABORT, 'legacy exception seal is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_fk_seal_no_update BEFORE UPDATE ON xkw_legacy_fk_seal
        BEGIN SELECT RAISE(ABORT, 'legacy exception seal is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_fk_seal_no_delete BEFORE DELETE ON xkw_legacy_fk_seal
        BEGIN SELECT RAISE(ABORT, 'legacy exception seal is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_exception_no_append BEFORE INSERT ON xkw_legacy_session_fk_exceptions
        WHEN EXISTS(SELECT 1 FROM xkw_legacy_fk_seal WHERE singleton=1)
        BEGIN SELECT RAISE(ABORT, 'legacy exception set is sealed'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_session_exception_no_replace BEFORE INSERT ON xkw_legacy_session_fk_exceptions
        WHEN EXISTS(SELECT 1 FROM xkw_legacy_session_fk_exceptions WHERE session_id=NEW.session_id)
        BEGIN SELECT RAISE(ABORT, 'legacy exception is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_session_exception_no_update BEFORE UPDATE ON xkw_legacy_session_fk_exceptions
        BEGIN SELECT RAISE(ABORT, 'legacy exception is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_legacy_session_exception_no_delete BEFORE DELETE ON xkw_legacy_session_fk_exceptions
        BEGIN SELECT RAISE(ABORT, 'legacy exception is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_bkt_models (
        model_version TEXT PRIMARY KEY, prior REAL NOT NULL CHECK(prior BETWEEN 0 AND 1),
        learns REAL NOT NULL CHECK(learns BETWEEN 0 AND 1), guesses REAL NOT NULL CHECK(guesses BETWEEN 0 AND 1),
        slips REAL NOT NULL CHECK(slips BETWEEN 0 AND 1), forgets REAL NOT NULL CHECK(forgets BETWEEN 0 AND 1),
        created_at TEXT NOT NULL
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_models_immutable_insert BEFORE INSERT ON xkw_bkt_models
        WHEN EXISTS(SELECT 1 FROM xkw_bkt_models WHERE model_version=NEW.model_version)
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_models_immutable_update BEFORE UPDATE ON xkw_bkt_models
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_models_immutable_delete BEFORE DELETE ON xkw_bkt_models
        BEGIN SELECT RAISE(ABORT, 'model versions are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_bkt_epochs (
        epoch_id TEXT PRIMARY KEY, status TEXT NOT NULL CHECK(status IN ('draft','active','archived')),
        starts_at_ms INTEGER NOT NULL CHECK(starts_at_ms > 0), catalog_revision TEXT NOT NULL,
        label_revision TEXT NOT NULL, model_version TEXT NOT NULL, projection_version TEXT NOT NULL,
        source_watermarks_json TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(catalog_revision) REFERENCES xkw_catalog_revisions(revision),
        FOREIGN KEY(model_version) REFERENCES xkw_bkt_models(model_version)
    )""",
    """CREATE UNIQUE INDEX IF NOT EXISTS xkw_bkt_single_active_epoch
        ON xkw_bkt_epochs(status) WHERE status='active'""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_no_archived_insert BEFORE INSERT ON xkw_bkt_epochs
        WHEN NEW.status='archived' BEGIN SELECT RAISE(ABORT, 'archived epoch must have been active'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_status_transition BEFORE UPDATE OF status ON xkw_bkt_epochs
        WHEN NOT (OLD.status=NEW.status OR (OLD.status='draft' AND NEW.status='active') OR (OLD.status='active' AND NEW.status='archived'))
        BEGIN SELECT RAISE(ABORT, 'invalid epoch status transition'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_no_replace_active_insert BEFORE INSERT ON xkw_bkt_epochs
        WHEN NEW.status='active' AND EXISTS(SELECT 1 FROM xkw_bkt_epochs WHERE status='active')
        BEGIN SELECT RAISE(ABORT, 'active epoch already exists'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_no_replace_active_update BEFORE UPDATE OF status ON xkw_bkt_epochs
        WHEN NEW.status='active' AND EXISTS(SELECT 1 FROM xkw_bkt_epochs WHERE status='active' AND epoch_id<>OLD.epoch_id)
        BEGIN SELECT RAISE(ABORT, 'active epoch already exists'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_immutable_insert BEFORE INSERT ON xkw_bkt_epochs
        WHEN EXISTS(SELECT 1 FROM xkw_bkt_epochs WHERE epoch_id=NEW.epoch_id)
        BEGIN SELECT RAISE(ABORT, 'epoch identities are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_immutable_fields BEFORE UPDATE OF
        epoch_id,starts_at_ms,catalog_revision,label_revision,model_version,projection_version,source_watermarks_json,created_at
        ON xkw_bkt_epochs BEGIN SELECT RAISE(ABORT, 'epoch identities are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_epochs_immutable_delete BEFORE DELETE ON xkw_bkt_epochs
        BEGIN SELECT RAISE(ABORT, 'epoch identities are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_question_label_revisions (
        label_revision TEXT PRIMARY KEY, label_policy TEXT NOT NULL, catalog_revision TEXT NOT NULL,
        question_id INTEGER NOT NULL CHECK(question_id>0), node_id TEXT NOT NULL,
        question_baseline_sha256 TEXT NOT NULL, created_at TEXT NOT NULL,
        FOREIGN KEY(catalog_revision) REFERENCES xkw_catalog_revisions(revision),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id),
        CHECK(label_revision<>'' AND label_policy<>'' AND length(question_baseline_sha256)=64 AND created_at<>'')
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_label_revisions_no_replace BEFORE INSERT ON xkw_question_label_revisions
        WHEN EXISTS(SELECT 1 FROM xkw_question_label_revisions WHERE label_revision=NEW.label_revision)
        BEGIN SELECT RAISE(ABORT, 'label revisions are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_label_revisions_no_update BEFORE UPDATE ON xkw_question_label_revisions
        BEGIN SELECT RAISE(ABORT, 'label revisions are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_label_revisions_no_delete BEFORE DELETE ON xkw_question_label_revisions
        BEGIN SELECT RAISE(ABORT, 'label revisions are immutable'); END""",
    # Children precede their immutable seal; deferred FKs prevent orphan commits.
    """CREATE TABLE IF NOT EXISTS xkw_package_publications (
        publication_id TEXT PRIMARY KEY, epoch_id TEXT NOT NULL, source_kind TEXT NOT NULL CHECK(source_kind IN ('game','fixed_dungeon')),
        package_key TEXT NOT NULL, package_content_sha256 TEXT NOT NULL CHECK(length(package_content_sha256)=64),
        published_at_ms INTEGER NOT NULL, question_count INTEGER NOT NULL CHECK(question_count>0),
        UNIQUE(source_kind,package_key), UNIQUE(publication_id,epoch_id,source_kind),
        FOREIGN KEY(epoch_id) REFERENCES xkw_bkt_epochs(epoch_id)
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_package_question_snapshots (
        publication_id TEXT NOT NULL, question_id INTEGER NOT NULL, label_revision TEXT NOT NULL, node_id TEXT NOT NULL,
        PRIMARY KEY(publication_id,question_id), UNIQUE(publication_id,question_id,label_revision,node_id),
        FOREIGN KEY(publication_id) REFERENCES xkw_package_publications(publication_id) DEFERRABLE INITIALLY DEFERRED,
        FOREIGN KEY(label_revision) REFERENCES xkw_question_label_revisions(label_revision)
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_run_bindings (
        epoch_id TEXT NOT NULL, source_kind TEXT NOT NULL, run_id TEXT NOT NULL, student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'),
        assignment_id TEXT NOT NULL, publication_id TEXT NOT NULL, started_at_ms INTEGER NOT NULL,
        question_count INTEGER NOT NULL CHECK(question_count>0), PRIMARY KEY(source_kind,run_id),
        UNIQUE(epoch_id,source_kind,run_id,student_uuid,assignment_id,publication_id),
        FOREIGN KEY(publication_id,epoch_id,source_kind) REFERENCES xkw_package_publications(publication_id,epoch_id,source_kind)
    )""",
    """CREATE TABLE IF NOT EXISTS xkw_run_question_assignments (
        epoch_id TEXT NOT NULL, source_kind TEXT NOT NULL, run_id TEXT NOT NULL, student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'),
        assignment_id TEXT NOT NULL, publication_id TEXT NOT NULL, question_id INTEGER NOT NULL,
        label_revision TEXT NOT NULL, node_id TEXT NOT NULL, PRIMARY KEY(source_kind,run_id,question_id),
        UNIQUE(epoch_id,source_kind,run_id,student_uuid,assignment_id,question_id,node_id,label_revision),
        FOREIGN KEY(epoch_id,source_kind,run_id,student_uuid,assignment_id,publication_id)
          REFERENCES xkw_run_bindings(epoch_id,source_kind,run_id,student_uuid,assignment_id,publication_id) DEFERRABLE INITIALLY DEFERRED,
        FOREIGN KEY(publication_id,question_id,label_revision,node_id)
          REFERENCES xkw_package_question_snapshots(publication_id,question_id,label_revision,node_id)
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_publication_seal BEFORE INSERT ON xkw_package_publications
        BEGIN
          SELECT CASE WHEN EXISTS(SELECT 1 FROM xkw_package_publications WHERE publication_id=NEW.publication_id OR (source_kind=NEW.source_kind AND package_key=NEW.package_key)) THEN RAISE(ABORT,'publication identity immutable') END;
          SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM xkw_bkt_epochs e JOIN xkw_catalog_revisions c ON c.revision=e.catalog_revision
             WHERE e.epoch_id=NEW.epoch_id AND e.status='active' AND c.status='published' AND NEW.published_at_ms>=e.starts_at_ms) THEN RAISE(ABORT,'publication epoch invalid') END;
          SELECT CASE WHEN (SELECT count(*) FROM xkw_package_question_snapshots WHERE publication_id=NEW.publication_id)<>NEW.question_count THEN RAISE(ABORT,'publication incomplete') END;
          SELECT CASE WHEN EXISTS(SELECT 1 FROM xkw_package_question_snapshots q JOIN xkw_question_label_revisions l ON l.label_revision=q.label_revision
             JOIN xkw_bkt_epochs e ON e.epoch_id=NEW.epoch_id LEFT JOIN xkw_node_revisions n ON n.revision=e.catalog_revision AND n.node_id=q.node_id
             WHERE q.publication_id=NEW.publication_id AND (l.question_id<>q.question_id OR l.node_id<>q.node_id OR l.catalog_revision<>e.catalog_revision OR l.label_policy<>e.label_revision OR n.is_leaf IS NOT 1)) THEN RAISE(ABORT,'publication label mismatch') END;
        END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_package_question_sealed BEFORE INSERT ON xkw_package_question_snapshots
        WHEN EXISTS(SELECT 1 FROM xkw_package_publications WHERE publication_id=NEW.publication_id) OR EXISTS(SELECT 1 FROM xkw_package_question_snapshots WHERE publication_id=NEW.publication_id AND question_id=NEW.question_id)
        BEGIN SELECT RAISE(ABORT,'publication sealed'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_binding_seal BEFORE INSERT ON xkw_run_bindings
        BEGIN
          SELECT CASE WHEN EXISTS(SELECT 1 FROM xkw_run_bindings WHERE source_kind=NEW.source_kind AND run_id=NEW.run_id) THEN RAISE(ABORT,'run identity immutable') END;
          SELECT CASE WHEN NOT EXISTS(SELECT 1 FROM xkw_package_publications p JOIN xkw_bkt_epochs e ON e.epoch_id=p.epoch_id
             WHERE p.publication_id=NEW.publication_id AND p.epoch_id=NEW.epoch_id AND p.source_kind=NEW.source_kind AND e.status IN ('active','archived') AND NEW.started_at_ms>=p.published_at_ms AND NEW.started_at_ms>=e.starts_at_ms) THEN RAISE(ABORT,'run epoch or time invalid') END;
          SELECT CASE WHEN (SELECT count(*) FROM xkw_run_question_assignments WHERE source_kind=NEW.source_kind AND run_id=NEW.run_id)<>NEW.question_count THEN RAISE(ABORT,'assignment incomplete') END;
          SELECT CASE WHEN EXISTS(SELECT 1 FROM xkw_run_question_assignments a WHERE a.source_kind=NEW.source_kind AND a.run_id=NEW.run_id AND (a.epoch_id<>NEW.epoch_id OR a.student_uuid<>NEW.student_uuid OR a.assignment_id<>NEW.assignment_id OR a.publication_id<>NEW.publication_id)) THEN RAISE(ABORT,'assignment mismatch') END;
        END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_assignment_sealed BEFORE INSERT ON xkw_run_question_assignments
        WHEN EXISTS(SELECT 1 FROM xkw_run_bindings WHERE source_kind=NEW.source_kind AND run_id=NEW.run_id) OR EXISTS(SELECT 1 FROM xkw_run_question_assignments WHERE source_kind=NEW.source_kind AND run_id=NEW.run_id AND question_id=NEW.question_id)
        BEGIN SELECT RAISE(ABORT,'assignment sealed'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_run_question_snapshots (
        epoch_id TEXT NOT NULL, source_kind TEXT NOT NULL CHECK(source_kind IN ('game','fixed_dungeon')),
        run_id TEXT NOT NULL, question_instance_id TEXT NOT NULL, assignment_id TEXT NOT NULL,
        student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'), question_id INTEGER NOT NULL, node_id TEXT NOT NULL, label_revision TEXT NOT NULL,
        PRIMARY KEY(epoch_id,source_kind,run_id,question_instance_id),
        UNIQUE(source_kind,run_id,question_instance_id),
        UNIQUE(epoch_id,source_kind,run_id,question_instance_id,student_uuid,question_id),
        UNIQUE(epoch_id,source_kind,run_id,question_instance_id,student_uuid,assignment_id,question_id,node_id,label_revision),
        FOREIGN KEY(epoch_id) REFERENCES xkw_bkt_epochs(epoch_id), FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(label_revision) REFERENCES xkw_question_label_revisions(label_revision),
        FOREIGN KEY(epoch_id,source_kind,run_id,student_uuid,assignment_id,question_id,node_id,label_revision)
          REFERENCES xkw_run_question_assignments(epoch_id,source_kind,run_id,student_uuid,assignment_id,question_id,node_id,label_revision),
        CHECK(run_id<>'' AND question_instance_id<>'' AND assignment_id<>'' AND student_uuid<>'' AND label_revision<>'')
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_run_snapshots_immutable_insert BEFORE INSERT ON xkw_run_question_snapshots
        WHEN EXISTS(SELECT 1 FROM xkw_run_question_snapshots WHERE source_kind=NEW.source_kind
                    AND run_id=NEW.run_id AND question_instance_id=NEW.question_instance_id)
        BEGIN SELECT RAISE(ABORT, 'run snapshots are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_run_snapshots_immutable_update BEFORE UPDATE ON xkw_run_question_snapshots
        BEGIN SELECT RAISE(ABORT, 'run snapshots are immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_run_snapshots_immutable_delete BEFORE DELETE ON xkw_run_question_snapshots
        BEGIN SELECT RAISE(ABORT, 'run snapshots are immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_response_provenance (
        epoch_id TEXT NOT NULL, source_kind TEXT NOT NULL CHECK(source_kind IN ('game','fixed_dungeon')),
        run_id TEXT NOT NULL, response_id TEXT NOT NULL, question_instance_id TEXT NOT NULL,
        student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'), question_id INTEGER NOT NULL, answered_at_ms INTEGER NOT NULL CHECK(answered_at_ms>0),
        phase TEXT NOT NULL, correct INTEGER NOT NULL CHECK(correct IN (0,1)),
        action TEXT NOT NULL CHECK(action IN ('student_answer','reported_question','system_answer','unknown')),
        timed_out INTEGER CHECK(timed_out IN (0,1)), system_answered INTEGER CHECK(system_answered IN (0,1)),
        reported INTEGER CHECK(reported IN (0,1)),
        PRIMARY KEY(source_kind,run_id,response_id),
        UNIQUE(epoch_id,source_kind,run_id,response_id),
        UNIQUE(epoch_id,source_kind,run_id,response_id,question_instance_id,student_uuid,question_id),
        FOREIGN KEY(epoch_id,source_kind,run_id,question_instance_id,student_uuid,question_id)
          REFERENCES xkw_run_question_snapshots(epoch_id,source_kind,run_id,question_instance_id,student_uuid,question_id),
        CHECK(run_id<>'' AND response_id<>'' AND question_instance_id<>'' AND student_uuid<>'')
    )""",
    """CREATE TRIGGER IF NOT EXISTS xkw_provenance_immutable_insert BEFORE INSERT ON xkw_response_provenance
        WHEN EXISTS(SELECT 1 FROM xkw_response_provenance WHERE source_kind=NEW.source_kind
                    AND run_id=NEW.run_id AND response_id=NEW.response_id)
        BEGIN SELECT RAISE(ABORT, 'response provenance is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_provenance_immutable_update BEFORE UPDATE ON xkw_response_provenance
        BEGIN SELECT RAISE(ABORT, 'response provenance is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_provenance_immutable_delete BEFORE DELETE ON xkw_response_provenance
        BEGIN SELECT RAISE(ABORT, 'response provenance is immutable'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_bkt_events (
        epoch_id TEXT NOT NULL, projection_version TEXT NOT NULL, source_kind TEXT NOT NULL
            CHECK(source_kind IN ('game','fixed_dungeon')),
        run_id TEXT NOT NULL, response_id TEXT NOT NULL, student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'),
        assignment_id TEXT NOT NULL, question_instance_id TEXT NOT NULL, question_id INTEGER NOT NULL, node_id TEXT NOT NULL,
        label_revision TEXT NOT NULL, answered_at_ms INTEGER NOT NULL CHECK(answered_at_ms > 0),
        correct INTEGER NOT NULL CHECK(correct IN (0,1)), evidence_kind TEXT NOT NULL,
        PRIMARY KEY(epoch_id,projection_version,source_kind,run_id,response_id),
        UNIQUE(epoch_id,projection_version,source_kind,run_id,question_instance_id),
        UNIQUE(epoch_id,projection_version,source_kind,run_id,question_id),
        FOREIGN KEY(epoch_id) REFERENCES xkw_bkt_epochs(epoch_id),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id),
        FOREIGN KEY(label_revision) REFERENCES xkw_question_label_revisions(label_revision),
        FOREIGN KEY(epoch_id,source_kind,run_id,response_id,question_instance_id,student_uuid,question_id)
          REFERENCES xkw_response_provenance(epoch_id,source_kind,run_id,response_id,question_instance_id,student_uuid,question_id),
        FOREIGN KEY(epoch_id,source_kind,run_id,question_instance_id,student_uuid,assignment_id,question_id,node_id,label_revision)
          REFERENCES xkw_run_question_snapshots(epoch_id,source_kind,run_id,question_instance_id,student_uuid,assignment_id,question_id,node_id,label_revision),
        CHECK(student_uuid<>'' AND run_id<>'' AND response_id<>'' AND assignment_id<>'' AND question_instance_id<>'' AND label_revision<>'')
    )""",
    # The source ledger is not yet bound to real scoring transactions. Even a
    # syntactically consistent provenance row must not activate evidence.
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_events_capture_disabled BEFORE INSERT ON xkw_bkt_events
        BEGIN SELECT RAISE(ABORT, 'BKT evidence capture is not activated'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_events_immutable_insert BEFORE INSERT ON xkw_bkt_events
        WHEN EXISTS(SELECT 1 FROM xkw_bkt_events WHERE epoch_id=NEW.epoch_id AND projection_version=NEW.projection_version
                    AND source_kind=NEW.source_kind AND run_id=NEW.run_id
                    AND (response_id=NEW.response_id OR question_instance_id=NEW.question_instance_id OR question_id=NEW.question_id))
        BEGIN SELECT RAISE(ABORT, 'BKT event identity is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_events_immutable_update BEFORE UPDATE ON xkw_bkt_events
        BEGIN SELECT RAISE(ABORT, 'BKT event identity is immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_bkt_events_immutable_delete BEFORE DELETE ON xkw_bkt_events
        BEGIN SELECT RAISE(ABORT, 'BKT event identity is immutable'); END""",
    """CREATE INDEX IF NOT EXISTS xkw_bkt_events_replay
        ON xkw_bkt_events(epoch_id,student_uuid,node_id,answered_at_ms,source_kind,run_id,response_id)""",
    """CREATE TABLE IF NOT EXISTS xkw_bkt_mastery (
        epoch_id TEXT NOT NULL, model_version TEXT NOT NULL, student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'),
        node_id TEXT NOT NULL, mastery REAL NOT NULL CHECK(mastery BETWEEN 0 AND 1),
        attempts INTEGER NOT NULL CHECK(attempts >= 0), correct INTEGER NOT NULL CHECK(correct >= 0 AND correct <= attempts),
        last_answered_at_ms INTEGER NOT NULL, PRIMARY KEY(epoch_id,model_version,student_uuid,node_id),
        FOREIGN KEY(epoch_id) REFERENCES xkw_bkt_epochs(epoch_id),
        FOREIGN KEY(node_id) REFERENCES xkw_nodes(node_id), CHECK(student_uuid<>'')
    )""",
)

# Do not rely on recursive_triggers: SQLite REPLACE otherwise skips DELETE triggers.
STATEMENTS += tuple(
    f"CREATE TRIGGER IF NOT EXISTS {table}_no_{action.lower()} BEFORE {action} ON {table} "
    f"BEGIN SELECT RAISE(ABORT, 'immutable publication evidence'); END"
    for table in ('xkw_package_publications', 'xkw_package_question_snapshots',
                  'xkw_run_bindings', 'xkw_run_question_assignments')
    for action in ('UPDATE', 'DELETE')
)


# Teacher decisions are separate from answer events and replay projections.
STATEMENTS += (
    """CREATE TABLE IF NOT EXISTS xkw_teacher_settings (
        student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'), catalog_revision TEXT NOT NULL, node_id TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision>0), out_of_scope INTEGER NOT NULL CHECK(out_of_scope IN (0,1)),
        confirmed_weak INTEGER NOT NULL CHECK(confirmed_weak IN (0,1)),
        calibration_active INTEGER NOT NULL CHECK(calibration_active IN (0,1)),
        calibration_prior REAL, observation_started_at TEXT, observation_token TEXT,
        PRIMARY KEY(student_uuid,catalog_revision,node_id),
        FOREIGN KEY(catalog_revision,node_id) REFERENCES xkw_node_revisions(revision,node_id),
        CHECK(NOT(out_of_scope=1 AND confirmed_weak=1)),
        CHECK(calibration_active=0 OR (confirmed_weak=1 AND out_of_scope=0 AND calibration_prior IS NOT NULL AND calibration_prior BETWEEN 0 AND 1 AND observation_started_at IS NOT NULL AND observation_token IS NOT NULL))
    ) WITHOUT ROWID""",
    """CREATE TRIGGER IF NOT EXISTS xkw_teacher_settings_no_replace BEFORE INSERT ON xkw_teacher_settings
       WHEN EXISTS(SELECT 1 FROM xkw_teacher_settings WHERE student_uuid=NEW.student_uuid AND catalog_revision=NEW.catalog_revision AND node_id=NEW.node_id)
       BEGIN SELECT RAISE(ABORT,'teacher setting cannot be replaced'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_teacher_settings_identity BEFORE UPDATE OF student_uuid,catalog_revision,node_id ON xkw_teacher_settings
       BEGIN SELECT RAISE(ABORT,'teacher setting identity immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_teacher_settings_no_delete BEFORE DELETE ON xkw_teacher_settings
       BEGIN SELECT RAISE(ABORT,'teacher setting cannot be deleted'); END""",
    """CREATE TABLE IF NOT EXISTS xkw_teacher_setting_events (
        request_id TEXT PRIMARY KEY, student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'), catalog_revision TEXT NOT NULL, node_id TEXT NOT NULL,
        request_json TEXT NOT NULL, before_json TEXT NOT NULL, after_json TEXT NOT NULL,
        actor TEXT NOT NULL, reason TEXT NOT NULL, occurred_at TEXT NOT NULL,
        FOREIGN KEY(catalog_revision,node_id) REFERENCES xkw_node_revisions(revision,node_id),
        CHECK(request_id<>'' AND actor<>'' AND reason<>'' AND occurred_at<>'')
    ) WITHOUT ROWID""",
    """CREATE TRIGGER IF NOT EXISTS xkw_teacher_setting_events_no_replace BEFORE INSERT ON xkw_teacher_setting_events
       WHEN EXISTS(SELECT 1 FROM xkw_teacher_setting_events WHERE request_id=NEW.request_id)
       BEGIN SELECT RAISE(ABORT,'teacher events immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_teacher_setting_events_no_update BEFORE UPDATE ON xkw_teacher_setting_events
       BEGIN SELECT RAISE(ABORT,'teacher events immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_teacher_setting_events_no_delete BEFORE DELETE ON xkw_teacher_setting_events
       BEGIN SELECT RAISE(ABORT,'teacher events immutable'); END""",
)


# Isolated future origin structure. Inserts remain disabled; foreign keys only
# bind XKW snapshots, not real attempts. Avoid triggers referencing optional
# legacy source tables: SQLite would reject unrelated ALTER TABLE operations in
# minimal/initial databases. A future handler must verify source rows itself.
STATEMENTS += (
    """CREATE TABLE IF NOT EXISTS xkw_server_origins (
        source_kind TEXT NOT NULL CHECK(typeof(source_kind)='text' AND source_kind IN ('game','fixed_dungeon')),
        attempt_id INTEGER NOT NULL CHECK(typeof(attempt_id)='integer' AND attempt_id>0),
        epoch_id TEXT NOT NULL CHECK(typeof(epoch_id)='text' AND length(epoch_id)>0 AND epoch_id=trim(epoch_id)),
        run_id TEXT NOT NULL CHECK(typeof(run_id)='text' AND length(run_id)>0 AND run_id=trim(run_id)),
        question_instance_id TEXT NOT NULL CHECK(typeof(question_instance_id)='text' AND length(question_instance_id)>0 AND question_instance_id=trim(question_instance_id)),
        student_uuid TEXT NOT NULL CHECK(typeof(student_uuid)='text' AND length(student_uuid)=32 AND length(CAST(student_uuid AS BLOB))=32 AND student_uuid NOT GLOB '*[^0-9a-f]*' AND student_uuid<>'00000000000000000000000000000000'),
        assignment_id TEXT NOT NULL CHECK(typeof(assignment_id)='text' AND length(assignment_id)>0 AND assignment_id=trim(assignment_id)),
        question_id INTEGER NOT NULL CHECK(typeof(question_id)='integer' AND question_id>0),
        node_id TEXT NOT NULL CHECK(typeof(node_id)='text' AND length(node_id)>0 AND node_id=trim(node_id)),
        label_revision TEXT NOT NULL CHECK(typeof(label_revision)='text' AND length(label_revision)>0 AND label_revision=trim(label_revision)),
        action TEXT NOT NULL CHECK(action IN ('student_answer','reported_question','system_answer','timeout')),
        correct INTEGER NOT NULL CHECK(typeof(correct)='integer' AND correct IN (0,1)),
        phase TEXT NOT NULL CHECK(typeof(phase)='text' AND phase IN ('initial','review')),
        answered_at_ms INTEGER NOT NULL CHECK(typeof(answered_at_ms)='integer' AND answered_at_ms>0),
        PRIMARY KEY(source_kind,attempt_id),
        FOREIGN KEY(epoch_id,source_kind,run_id,question_instance_id,student_uuid,assignment_id,question_id,node_id,label_revision)
          REFERENCES xkw_run_question_snapshots(epoch_id,source_kind,run_id,question_instance_id,student_uuid,assignment_id,question_id,node_id,label_revision)
    ) WITHOUT ROWID""",
    """CREATE TRIGGER IF NOT EXISTS xkw_server_origins_capture_disabled BEFORE INSERT ON xkw_server_origins
        BEGIN SELECT RAISE(ABORT, 'server origin capture is not activated'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_server_origins_no_replace BEFORE INSERT ON xkw_server_origins
       WHEN EXISTS(SELECT 1 FROM xkw_server_origins WHERE source_kind=NEW.source_kind AND attempt_id=NEW.attempt_id)
       BEGIN SELECT RAISE(ABORT,'origin identity immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_server_origins_no_update BEFORE UPDATE ON xkw_server_origins
       BEGIN SELECT RAISE(ABORT,'origin immutable'); END""",
    """CREATE TRIGGER IF NOT EXISTS xkw_server_origins_no_delete BEFORE DELETE ON xkw_server_origins
       BEGIN SELECT RAISE(ABORT,'origin immutable'); END""",
)


def require_sqlite_transaction(connection) -> None:
    """Inspect the real DBAPI transaction, not SQLAlchemy's logical autobegin."""
    raw = getattr(connection, "connection", connection)
    raw = getattr(raw, "driver_connection", raw)
    if not getattr(raw, "in_transaction", False):
        raise RuntimeError("caller must begin a transaction on the real SQLite connection")
    if raw.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
        raise RuntimeError("foreign_keys must be enabled")


def install_schema(connection) -> None:
    """Create empty structures within the caller's transaction, without commit."""
    require_sqlite_transaction(connection)
    execute = getattr(connection, "exec_driver_sql", None) or connection.execute
    for statement in STATEMENTS:
        execute(statement)
    validate_schema(connection)


def validate_schema(connection) -> None:
    """Check versioned objects without creating, repairing, or committing them."""
    execute = getattr(connection, "exec_driver_sql", None) or connection.execute
    with sqlite3.connect(":memory:") as reference:
        for statement in STATEMENTS:
            reference.execute(statement)
        expected = {(kind, name): sql for kind, name, sql in reference.execute(
            "SELECT type,name,sql FROM sqlite_master WHERE name GLOB 'xkw_*' AND sql IS NOT NULL"
        )}
        actual = {(row[0], row[1]): row[2] for row in execute(
            "SELECT type,name,sql FROM sqlite_master WHERE sql IS NOT NULL AND "
            "(name GLOB 'xkw_*' OR (type='trigger' AND tbl_name GLOB 'xkw_*'))"
        ).fetchall()}
        # Exact canonical SQL: normalization can alter literals and hide bad CHECKs.
        # The BKT event capture gate is the one object that activation may remove:
        # its absence is a deliberate, audited activation step. Every other object
        # must match the frozen definition exactly, and a re-created gate must too.
        optional_absent = {('trigger', 'xkw_bkt_events_capture_disabled')}
        for key in sorted(set(expected) | set(actual)):
            if expected.get(key) != actual.get(key):
                if key in optional_absent and key not in actual and key in expected:
                    continue
                raise RuntimeError(f"Incompatible XKW schema: {key[1]}")
