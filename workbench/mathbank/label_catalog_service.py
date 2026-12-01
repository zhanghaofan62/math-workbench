"""Import and query the versioned K12/Shanghai label catalogs."""

from __future__ import annotations

import json

from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from mathbank.database import (
    K12Edge,
    K12Node,
    LabelCatalogVersion,
    ShanghaiCurriculumNode,
)
from mathbank.k12_catalog import (
    K12_GRAPH_VERSION,
    SHANGHAI_CURRICULUM_VERSION,
    load_k12_graph,
    load_shanghai_curriculum,
    relevant_k12_edges,
    relevant_k12_nodes,
)


def import_label_catalogs(db: Session) -> dict:
    """Idempotently import the current immutable resource versions."""

    graph = load_k12_graph()
    nodes = relevant_k12_nodes(graph)
    node_keys = {item["source_id"] for item in nodes}
    edges = relevant_k12_edges(graph, node_keys)
    curriculum_nodes = load_shanghai_curriculum()

    existing_nodes = {
        item[0]
        for item in db.query(K12Node.id)
        .filter(K12Node.graph_version == K12_GRAPH_VERSION)
        .all()
    }
    new_nodes = [
        item for item in nodes if item["id"] not in existing_nodes
    ]
    if new_nodes:
        db.bulk_insert_mappings(
            K12Node,
            [
                {
                    "id": item["id"],
                    "source_id": item["source_id"],
                    "graph_version": item["graph_version"],
                    "node_type": item["node_type"],
                    "name": item["name"],
                    "grade": item["grade"],
                    "properties_json": json.dumps(item["properties"], ensure_ascii=False),
                }
                for item in new_nodes
            ],
        )

    edge_rows = [
        {
            "source_id": item["source_id"],
            "target_id": item["target_id"],
            "relation": item["relation"],
            "graph_version": item["graph_version"],
            "properties_json": json.dumps(item["properties"], ensure_ascii=False),
        }
        for item in edges
    ]
    if edge_rows:
        db.execute(
            sqlite_insert(K12Edge.__table__)
            .values(edge_rows)
            .on_conflict_do_nothing(
                index_elements=["source_id", "target_id", "relation", "graph_version"]
            )
        )

    existing_curriculum_ids = {
        item[0]
        for item in db.query(ShanghaiCurriculumNode.id)
        .filter(ShanghaiCurriculumNode.source_version == SHANGHAI_CURRICULUM_VERSION)
        .all()
    }
    new_curriculum_nodes = [
        item for item in curriculum_nodes if item["id"] not in existing_curriculum_ids
    ]
    if new_curriculum_nodes:
        db.bulk_insert_mappings(ShanghaiCurriculumNode, new_curriculum_nodes)

    graph_version = (
        db.query(LabelCatalogVersion)
        .filter_by(catalog_kind="k12_math", version=K12_GRAPH_VERSION)
        .first()
    )
    if graph_version is None:
        graph_version = LabelCatalogVersion(
            catalog_kind="k12_math",
            version=K12_GRAPH_VERSION,
        )
        db.add(graph_version)
    graph_version.item_count = len(nodes)
    graph_version.relation_count = len(edges)
    graph_version.details_json = json.dumps(
        {
            "node_types": {
                label: sum(1 for item in nodes if item["node_type"] == label)
                for label in sorted({item["node_type"] for item in nodes})
            },
            "source": "mathbank/resources/k12/math.json",
        },
        ensure_ascii=False,
    )

    curriculum_version = (
        db.query(LabelCatalogVersion)
        .filter_by(catalog_kind="shanghai_math_6_9", version=SHANGHAI_CURRICULUM_VERSION)
        .first()
    )
    if curriculum_version is None:
        curriculum_version = LabelCatalogVersion(
            catalog_kind="shanghai_math_6_9",
            version=SHANGHAI_CURRICULUM_VERSION,
        )
        db.add(curriculum_version)
    curriculum_version.item_count = len(curriculum_nodes)
    curriculum_version.relation_count = sum(
        1 for item in curriculum_nodes if item["parent_id"]
    )
    curriculum_version.details_json = json.dumps(
        {
            "chapter_count": sum(1 for item in curriculum_nodes if item["node_type"] == "chapter"),
            "section_count": sum(1 for item in curriculum_nodes if item["node_type"] == "section"),
            "source": "mathbank/resources/curriculums/shanghai_math_6_9_source.md",
        },
        ensure_ascii=False,
    )
    db.commit()
    return {
        "k12_graph_version": K12_GRAPH_VERSION,
        "k12_node_count": len(nodes),
        "k12_inserted_nodes": len(new_nodes),
        "k12_edge_count": len(edges),
        "shanghai_curriculum_version": SHANGHAI_CURRICULUM_VERSION,
        "shanghai_node_count": len(curriculum_nodes),
        "shanghai_inserted_nodes": len(new_curriculum_nodes),
    }


def imported_catalog_summary(db: Session) -> dict:
    versions = (
        db.query(LabelCatalogVersion)
        .order_by(LabelCatalogVersion.catalog_kind, LabelCatalogVersion.imported_at.desc())
        .all()
    )
    items = [
        {
            "kind": item.catalog_kind,
            "version": item.version,
            "item_count": item.item_count,
            "relation_count": item.relation_count,
            "details": json.loads(item.details_json or "{}"),
            "imported_at": item.imported_at.isoformat() + "Z" if item.imported_at else None,
        }
        for item in versions
    ]
    return {
        "items": items,
        "active": {
            kind: next((item for item in items if item["kind"] == kind), None)
            for kind in ("k12_math", "shanghai_math_6_9")
        },
    }
