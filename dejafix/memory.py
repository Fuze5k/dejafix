"""The crew's collective memory: how a maintainer's answer becomes a learning, and how it is read back.

A learning is one memory, "Known issue uv#N: ...", saved with `memory_add` and promoted into the datapack's
collective memory with `memory_promote`. Meko keeps a promoted memory as it is (no agent can rewrite it), so an
update is a further learning under the same issue, marked with the date of the answer it was written from; a
reader takes the newest. Nothing is overwritten: the memory keeps what the crew knew, and since when.
"""

from __future__ import annotations

import json
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from dejafix.load_docs import document_state
from dejafix.meko import Meko

LEARNING_PREFIX = "Known issue uv#{}:"
KNOWN_PREFIX = re.compile(r"^Known issue uv#\d+:\s*")
TAGGED = re.compile(
    r"^Known issue uv#(?P<issue>\d+): "
    r"(?:\((?:also reported as uv#(?P<reported>\d+))?(?:; )?"
    r"(?:(?P<how>updated|answered|checked) (?P<day>\d{4}-\d\d-\d\d))?\) )?"
)
INDEX_TIMEOUT = 600  # seconds for Meko Cloud to index a learning filed as a document


def learning_text(
    filed_under: int, reported_as: int, learning: str, at: str | None = None, how: str = "updated"
) -> str:
    """The learning as it is saved. The pipeline sets the issue number and the date, not the model. The date says
    how old the words are: `updated` or `answered` by the maintainers on that day, or `checked` on GitHub then."""
    body = KNOWN_PREFIX.sub("", learning.strip(), count=1)
    tags = [f"also reported as uv#{reported_as}"] if reported_as != filed_under else []
    tags += [f"{how} {at[:10]}"] if at else []
    return " ".join([LEARNING_PREFIX.format(filed_under), *([f"({'; '.join(tags)})"] if tags else []), body])


@dataclass(frozen=True)
class Learning:
    memory_id: str
    text: str
    created_at: str

    @property
    def reported_as(self) -> int | None:
        """The issue whose maintainers' answer it was written from."""
        match = TAGGED.match(self.text)
        return int(match["reported"] or match["issue"]) if match else None

    @property
    def issue(self) -> int | None:
        """The issue it is filed under."""
        match = TAGGED.match(self.text)
        return int(match["issue"]) if match else None

    @property
    def day(self) -> str:
        """The day its words are from: the one it is marked with, or else the day it was saved."""
        match = TAGGED.match(self.text)
        return (match and match["day"]) or self.created_at[:10]

    @property
    def checked(self) -> bool:
        """Whether `dejafix.refresh` wrote it, from everything the maintainers had said."""
        match = TAGGED.match(self.text)
        return bool(match) and match["how"] == "checked"


class CollectiveMemory:
    """The learnings of one datapack. `ids` gives the arguments every Meko call of the caller needs."""

    def __init__(self, meko: Meko, *, cloud: bool) -> None:
        self.meko = meko
        self.cloud = cloud

    def metadata(self, value: dict[str, Any]) -> dict[str, Any] | str:
        """Meko Cloud takes metadata as a JSON string; the local Meko takes the object."""
        return json.dumps(value) if self.cloud else value

    def learnings_of(self, issue: int, ids: dict[str, str]) -> list[Learning]:
        """The learnings filed under `issue`: the newest written from each report of it, oldest report first."""
        return [learning for learning in self.newest(ids) if learning.issue == issue]

    def newest(self, ids: dict[str, str]) -> list[Learning]:
        """The last version of every learning, one per report, in the order the reports were first learned."""
        found = sorted(
            (Learning(m["id"], m["data"], m.get("created_at") or "") for m in self._promoted(ids)),
            key=lambda learning: learning.created_at,
        )
        newest: dict[tuple[int | None, int | None], Learning] = {}
        for learning in found:
            if learning.issue is not None:
                # A dict keeps the place of the first version and takes the text of the last.
                newest[learning.issue, learning.reported_as] = learning
        return list(newest.values())

    def _promoted(self, ids: dict[str, str]) -> list[dict[str, Any]]:
        """All promoted memories. A list that comes back short is an error: a learning missing from it would
        look like an issue nobody has answered."""
        if not self.cloud:
            return self.meko.promoted_memories(ids["datapack_id"])
        memories: dict[str, dict[str, Any]] = {}
        page = pages = 1
        total = 0
        while page <= pages:
            reply = self.meko.call("memory_get_all", **ids, promoted=True, page=page, page_size=100)
            memories |= {m["id"]: m for m in reply["promoted_memories"]}
            page, pages, total = page + 1, reply["total_pages"], reply["total"]
        if len(memories) < total:
            raise RuntimeError(f"Meko listed {len(memories)} of {total} promoted memories")
        return list(memories.values())

    def ranks(self, issue: int, queries: list[str], ids: dict[str, str]) -> list[int | None]:
        """Where a learning of `issue` ranks in the knowledge-base results of each query (None: absent)."""
        prefix = LEARNING_PREFIX.format(issue)
        ranks: list[int | None] = []
        for query in queries:
            reply = self.meko.call("context_search", **ids, query=query, force_source="knowledge_base")
            found = reply["results"]["knowledge_base"] or []
            ranks.append(
                next((i for i, hit in enumerate(found, 1) if hit["chunk_text"].startswith(prefix)), None)
            )
        return ranks

    def save(self, text: str, metadata: dict[str, Any], ids: dict[str, str]) -> str:
        """Save an approved learning and promote it, so every agent of the datapack finds it."""
        added = self.meko.call("memory_add", **ids, text=text, metadata=self.metadata(metadata))
        memory_id = added["results"][0]["id"]
        promoted = self.meko.call(
            "memory_promote", **(ids | {"agent_id": "maintainer"}), memory_ids=[memory_id]
        )
        if memory_id not in promoted.get("inserted_ids", []) + promoted.get("updated_ids", []):
            raise RuntimeError(f"promotion of {memory_id} failed: {promoted}")
        return memory_id

    def file_as_document(self, text: str, memory_id: str, ids: dict[str, str]) -> None:
        """Meko Cloud puts a promoted memory into the knowledge base without a usable vector (its distance to
        any query, even its own text, is ~0.99; checked 2026-11-23, yugabyte/meko#548), so context_search's
        knowledge-base cutoff drops it and only a keyword match finds it. The same text filed as a knowledge-base
        document is embedded like the docs. Plain text: Meko Cloud makes no chunk from a Markdown file without a
        heading, and a .txt file is one chunk with the text as it is. Returns once it is indexed."""
        with tempfile.TemporaryDirectory(prefix="dejafix-learning-") as tmp:
            path = Path(tmp) / f"learning-{memory_id}.txt"
            path.write_text(text + "\n")
            key = self.meko.call("knowledgebase_upload_file", **ids, path=str(path))["document_key"]
            deadline = time.monotonic() + INDEX_TIMEOUT
            while True:
                status = self.meko.call("knowledgebase_document_status", **ids, document_key=key)
                state, chunks = document_state(status)
                if state == "COMPLETED" and chunks:
                    return
                if state in ("COMPLETED", "FAILED") or time.monotonic() > deadline:
                    raise RuntimeError(f"learning {memory_id}: document {key} {state}, {chunks} chunks")
                time.sleep(5)


def saved_learnings(record: dict[str, Any]) -> list[dict[str, Any]]:
    """Every version of the learning a replayed ticket gave, oldest first, as its record holds them. The runs
    before 2026-12 have one version and no answer date; a refreshed learning (`dejafix.refresh`) has the day it was
    checked on GitHub as well."""
    versions = [record, *record.get("updates", [])]
    return [
        {
            "memory_id": v["learning_id"],
            "reported_as": record["ticket"],
            "filed_under": v.get("learning_filed_under", record["ticket"]),
            "answered_at": v.get("learning_answered_at"),
            "checked_at": v.get("learning_checked_at"),
            "learning": v["learning"],
        }
        for v in versions
        if v.get("learning_id")
    ]


def newest_learnings(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The last version from each report, in the order they were learned: what a crew that starts today should know.
    The older ones stay in the records; in the memory an answer that is no longer true could be found and quoted."""
    versions = sorted(
        (v for r in records for v in saved_learnings(r)),
        key=lambda v: v["checked_at"] or v["answered_at"] or "",
    )
    newest = {v["reported_as"]: v for v in versions}
    return sorted(newest.values(), key=lambda v: v["answered_at"] or "")


def restore(meko: Meko, records: list[dict[str, Any]], ids: dict[str, str], *, cloud: bool) -> int:
    """Put recorded learnings into another datapack, so a new crew starts with them: the newest from each report,
    marked with its date. No agent runs."""
    memory = CollectiveMemory(meko, cloud=cloud)
    learned = newest_learnings(records)
    for version in learned:
        filed_under, reported_as = version["filed_under"], version["reported_as"]
        checked = version["checked_at"]
        day, how = (checked, "checked") if checked else (version["answered_at"], "answered")
        text = learning_text(filed_under, reported_as, version["learning"], day, how)
        metadata = {
            "issue": filed_under,
            "reported_as": reported_as,
            "approved_by": "maintainer",
            "answered_at": version["answered_at"],
        }
        memory_id = memory.save(text, metadata, ids)
        if cloud:
            memory.file_as_document(text, memory_id, ids)
    return len(learned)
