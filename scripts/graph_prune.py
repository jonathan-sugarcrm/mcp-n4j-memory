#!/usr/bin/env python3
"""Operator-only delete for memory graph pointers (G6 exception).

This is an operator tool, not an MCP tool. It is not registered with any MCP
server, is not imported by memfiles/, is not copied into any Dockerfile and is
not in docker-compose. It is the one permitted Cypher write in this repo:
scripts/check_thin_delta.sh allow-lists this path and no other.

Selectors (exactly one, both exact, no wildcard or regex):
  --name <pointer name>      equality on n.name
  --element-id <elementId>   equality on elementId(n)

Guardrails:
  * Dry run by default. Nothing is written unless --confirm is given.
  * Zero or more than one match is refused (exit 2) in both modes.
  * Only nodes with subtype MEMORY_FILE may be deleted. --force-any-subtype
    lifts this and is DANGEROUS: it can delete conversation, message or user data.
  * --confirm runs the match, the checks and one DETACH DELETE in one write
    transaction, so the checks and the delete see the same node.
  * The password comes from NEO4J_PASSWORD and is never printed.

Connection: NEO4J_URI (default bolt://localhost:7687), NEO4J_USER (default neo4j),
NEO4J_PASSWORD (required), NEO4J_DATABASE (default neo4j).

Exit codes: 0 done (dry run or deleted); 1 config or connection error;
2 usage error or refusal (nothing written).
"""

import argparse
import json
import os
import sys

ALLOWED_SUBTYPE = "MEMORY_FILE"

SELECT_BY_NAME = (
    "MATCH (n) WHERE n.name = $value "
    "WITH n OPTIONAL MATCH (n)-[r]-() "
    "RETURN elementId(n) AS element_id, labels(n) AS labels, n.name AS name, "
    "n.subtype AS subtype, n.metadata AS metadata, count(r) AS relationship_count"
)
SELECT_BY_ELEMENT_ID = (
    "MATCH (n) WHERE elementId(n) = $value "
    "WITH n OPTIONAL MATCH (n)-[r]-() "
    "RETURN elementId(n) AS element_id, labels(n) AS labels, n.name AS name, "
    "n.subtype AS subtype, n.metadata AS metadata, count(r) AS relationship_count"
)
DELETE_ONE = "MATCH (n) WHERE elementId(n) = $element_id DETACH DELETE n"


class Refused(Exception):
    """A guard failed. Raised before any delete, so nothing is written."""


def _open_driver():
    password = os.environ.get("NEO4J_PASSWORD")
    if not password:
        raise RuntimeError("NEO4J_PASSWORD is not set")
    from neo4j import GraphDatabase  # lazy: the tests run without the driver
    uri = os.environ.get("NEO4J_URI", "bolt://localhost:7687")
    user = os.environ.get("NEO4J_USER", "neo4j")
    return GraphDatabase.driver(uri, auth=(user, password))


def build_parser():
    parser = argparse.ArgumentParser(
        description="Operator-only: delete one memory graph pointer by exact name or "
                    "elementId. Dry run unless --confirm is given.")
    selector = parser.add_mutually_exclusive_group(required=True)
    selector.add_argument("--name", help="exact pointer name (n.name)")
    selector.add_argument("--element-id", help="exact elementId(n)")
    parser.add_argument("--confirm", action="store_true",
                        help="perform the DETACH DELETE (default: dry run)")
    parser.add_argument("--force-any-subtype", action="store_true",
                        help="DANGEROUS: allow deleting a node whose subtype is not "
                             "MEMORY_FILE (may remove conversation, message or user data)")
    return parser


def _pointer_path(metadata):
    if isinstance(metadata, str):
        try:
            metadata = json.loads(metadata)
        except ValueError:
            return None
    if isinstance(metadata, dict):
        return metadata.get("path")
    return None


def _summarise(row):
    return {
        "element_id": row["element_id"],
        "labels": list(row["labels"] or []),
        "name": row["name"],
        "subtype": row["subtype"],
        "path": _pointer_path(row["metadata"]),
        "relationships": row["relationship_count"],
    }


def _check(nodes, force_any_subtype):
    if not nodes:
        raise Refused("selector matched 0 nodes")
    if len(nodes) > 1:
        raise Refused(f"selector matched {len(nodes)} nodes; an exact selector must match one")
    node = nodes[0]
    if node["subtype"] != ALLOWED_SUBTYPE and not force_any_subtype:
        raise Refused(f"subtype is {node['subtype']!r}, not {ALLOWED_SUBTYPE}; "
                      "--force-any-subtype overrides this (dangerous)")
    return node


def _select(args):
    if args.name is not None:
        return SELECT_BY_NAME, args.name
    return SELECT_BY_ELEMENT_ID, args.element_id


def _nodes(result):
    return [_summarise(dict(row)) for row in result]


def _dry_run(session, args):
    query, value = _select(args)
    nodes = _nodes(session.run(query, value=value))
    for node in nodes:
        print(f"matched: element_id={node['element_id']} labels={node['labels']} "
              f"name={node['name']} subtype={node['subtype']} path={node['path']} "
              f"relationships_to_remove={node['relationships']}")
    _check(nodes, args.force_any_subtype)
    print("dry run: 1 node would be DETACH DELETEd. Nothing written. "
          "Re-run with --confirm to delete.")
    return 0


def _confirm(session, args):
    query, value = _select(args)

    def delete_in_tx(tx):
        node = _check(_nodes(tx.run(query, value=value)), args.force_any_subtype)
        tx.run(DELETE_ONE, element_id=node["element_id"]).consume()
        return node

    node = session.execute_write(delete_in_tx)
    print(json.dumps({
        "deleted": True,
        "element_id": node["element_id"],
        "name": node["name"],
        "subtype": node["subtype"],
        "relationships_removed": node["relationships"],
    }))
    return 0


def main(argv=None, opener=None):
    try:
        args = build_parser().parse_args(argv)
    except SystemExit as exc:
        return exc.code if isinstance(exc.code, int) else 2
    value = args.name if args.name is not None else args.element_id
    if not value.strip():
        print("refused: the selector must not be blank", file=sys.stderr)
        return 2

    try:
        driver = (opener or _open_driver)()
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    try:
        database = os.environ.get("NEO4J_DATABASE", "neo4j")
        with driver.session(database=database) as session:
            if args.confirm:
                return _confirm(session, args)
            return _dry_run(session, args)
    except Refused as exc:
        print(f"refused: {exc}. Nothing was written.", file=sys.stderr)
        return 2
    except Exception as exc:  # print the type only: driver messages may carry detail
        print(f"error: {type(exc).__name__}", file=sys.stderr)
        return 1
    finally:
        driver.close()


if __name__ == "__main__":
    sys.exit(main())
