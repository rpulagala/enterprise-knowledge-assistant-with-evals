"""Find sections for a question. Permission, version and deletion rules are inside every query, never applied after."""
from __future__ import annotations

from engine.db import Connection
from engine.embeddings import embed_question
from engine.types import AssistantConfig, Retrieved, Section

SECTION_COLUMNS = """
  s.id, d.code || '#' || s.number AS ref, d.code AS document_code, v.title AS document_title, v.version, s.number,
  s.heading, s.text, v.effective_date, v.trust
"""

# Any word may match, and ts_rank_cd puts sections with more of them, closer together, first.
KEYWORD = """
  WITH q AS (SELECT replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery AS query)
  SELECT c.section_id, max(ts_rank_cd(c.search, q.query, 1)) AS score
  FROM q, chunk c
  JOIN readable_section(%(employee)s) r ON r.section_id = c.section_id
  WHERE c.index_build_id = %(index)s AND c.search @@ q.query
  GROUP BY c.section_id
  ORDER BY score DESC, c.section_id
  LIMIT %(limit)s
"""
VECTOR = """
  SELECT c.section_id, max(1 - (c.embedding <=> %(vector)s::vector)) AS score
  FROM chunk c
  JOIN readable_section(%(employee)s) r ON r.section_id = c.section_id
  WHERE c.index_build_id = %(index)s
  GROUP BY c.section_id
  ORDER BY score DESC, c.section_id
  LIMIT %(limit)s
"""


def keyword_search(db: Connection, question: str, employee_id: int, index: int, limit: int) -> list[tuple[int, float]]:
    rows = db.execute(KEYWORD, {"question": question, "employee": employee_id, "index": index, "limit": limit})
    return [(row["section_id"], row["score"]) for row in rows]


def vector_search(
    db: Connection, question: str, employee_id: int, index: int, limit: int, model: str
) -> list[tuple[int, float]]:
    vector = embed_question(question, model)
    rows = db.execute(VECTOR, {"vector": vector, "employee": employee_id, "index": index, "limit": limit})
    return [(row["section_id"], row["score"]) for row in rows]


def read_sections(db: Connection, employee_id: int, section_ids: list[int]) -> dict[int, Section]:
    """Read text under the same rules again, so a right removed since the search still counts."""
    rows = db.execute(
        f"""SELECT {SECTION_COLUMNS}
            FROM readable_section(%s) r
            JOIN section s ON s.id = r.section_id
            JOIN document_version v ON v.id = r.document_version_id
            JOIN document d ON d.id = r.document_id
            WHERE s.id = ANY (%s)""",  # noqa: S608 - only a constant is inserted
        (employee_id, section_ids),
    )
    return {row["id"]: Section(**row) for row in rows}


def retrieve(db: Connection, question: str, employee_id: int, config: AssistantConfig) -> list[Retrieved]:
    settings = config.search
    limit, mode = settings["candidates"], settings["mode"]
    keyword = keyword_search(db, question, employee_id, config.index_build_id, limit) if mode != "vector" else []
    vector = (
        vector_search(db, question, employee_id, config.index_build_id, limit, config.embedding_model)
        if mode != "keyword" else []
    )
    keyword_at = {section: (rank, score) for rank, (section, score) in enumerate(keyword, 1)}
    vector_at = {section: (rank, score) for rank, (section, score) in enumerate(vector, 1)}

    # Reciprocal rank fusion. The two scores are on different scales, so only the ranks are combined.
    fused = {
        section: sum(1 / (settings["rrf_k"] + at[section][0]) for at in (keyword_at, vector_at) if section in at)
        for section in {**keyword_at, **vector_at}
    }
    order = sorted(fused, key=lambda section: (-fused[section], section))
    texts = read_sections(db, employee_id, order)
    order = [section for section in order if section in texts]
    return [
        Retrieved(
            section=texts[section],
            keyword_rank=keyword_at.get(section, (None, None))[0],
            keyword_score=keyword_at.get(section, (None, None))[1],
            vector_rank=vector_at.get(section, (None, None))[0],
            vector_score=vector_at.get(section, (None, None))[1],
            fused_rank=rank,
            fused_score=fused[section],
            sent_to_model=rank <= settings["send"],
        )
        for rank, section in enumerate(order, 1)
    ]
