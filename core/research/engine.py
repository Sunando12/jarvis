"""Evidence-aware Research & Intelligence Engine for J.A.R.V.I.S.

Searches multiple local and web sources, extracts provenance-tracked evidence,
detects conflicting claims, distinguishes verified facts from inferences and
uncertainties, and persists research history.
"""
from __future__ import annotations

import json
import re
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence

from core.knowledge_search import KnowledgeSearchEngine


@dataclass(frozen=True)
class SourceEvidence:
    source_id: str
    source_type: str  # "local_code" | "memory" | "web" | "custom"
    title: str
    location: str
    snippet: str
    reliability: float = 0.8
    retrieved_at: float = field(default_factory=time.time)


@dataclass(frozen=True)
class ConflictFinding:
    topic: str
    source_a: str
    claim_a: str
    source_b: str
    claim_b: str


@dataclass
class ResearchReport:
    query: str
    summary: str
    verified_facts: List[str] = field(default_factory=list)
    inferences: List[str] = field(default_factory=list)
    uncertainties: List[str] = field(default_factory=list)
    unsupported_claims: List[str] = field(default_factory=list)
    conflicts: List[ConflictFinding] = field(default_factory=list)
    sources: List[SourceEvidence] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)

    def to_markdown(self) -> str:
        lines = [f"# Research Report: {self.query}", "", f"## Summary\n{self.summary}", ""]
        if self.verified_facts:
            lines.append("## Verified Information")
            lines.extend(f"- {f}" for f in self.verified_facts)
            lines.append("")
        if self.inferences:
            lines.append("## Model / Analytical Inferences")
            lines.extend(f"- {i}" for i in self.inferences)
            lines.append("")
        if self.uncertainties:
            lines.append("## Uncertainties & Gaps")
            lines.extend(f"- {u}" for u in self.uncertainties)
            lines.append("")
        if self.conflicts:
            lines.append("## Conflicting Evidence")
            for c in self.conflicts:
                lines.append(f"- **{c.topic}**: [{c.source_a}] '{c.claim_a}' vs [{c.source_b}] '{c.claim_b}'")
            lines.append("")
        if self.sources:
            lines.append("## Sources & Citations")
            for s in self.sources:
                lines.append(f"- `[{s.source_id}]` ({s.source_type}, rel={s.reliability:.2f}): {s.title} — `{s.location}`")
        return "\n".join(lines)

    def get_citations(self) -> List[str]:
        """Return formatted citation strings for all gathered sources."""
        return [f"[{s.source_id}] {s.title} ({s.location})" for s in self.sources]


SourceProvider = Callable[[str, int], Sequence[SourceEvidence]]


class ResearchEngine:
    """Multi-source research synthesizer with provenance, conflict detection, and history."""

    def __init__(
        self,
        knowledge_engine: Optional[KnowledgeSearchEngine] = None,
        history_file: Path | str = Path("data/research_history.jsonl"),
        extra_providers: Optional[Sequence[SourceProvider]] = None,
    ) -> None:
        self.knowledge = knowledge_engine or KnowledgeSearchEngine()
        self.history_file = Path(history_file)
        self.extra_providers: List[SourceProvider] = list(extra_providers or [])
        self._lock = threading.Lock()

    def register_provider(self, provider: SourceProvider) -> None:
        self.extra_providers.append(provider)

    def attach_memory_provider(self, memory_store: Any) -> None:
        """Register LocalMemory as a provenance-tracked research source."""
        def _mem_provider(query: str, limit: int) -> List[SourceEvidence]:
            records = memory_store.retrieve_semantic_context(query, top_k=limit)
            return [
                SourceEvidence(
                    source_id=f"mem-{idx}",
                    source_type="memory",
                    title=f"LocalMemory ({rec.kind})",
                    location="local_sqlite",
                    snippet=rec.text[:240],
                    reliability=0.75,
                )
                for idx, rec in enumerate(records, start=1)
            ]
        self.register_provider(_mem_provider)

    def attach_playwright_provider(self, playwright_plugin: Any) -> None:
        """Register PlaywrightPlugin live web search as a research source."""
        def _web_provider(query: str, limit: int) -> List[SourceEvidence]:
            res = playwright_plugin.web_search(query=query, max_results=limit)
            if not getattr(res, "ok", False):
                return []
            raw_results = (getattr(res, "data", {}) or {}).get("results", [])
            items: List[SourceEvidence] = []
            for idx, r in enumerate(raw_results, start=1):
                url = str(r.get("url", ""))
                title = str(r.get("title", url or "Web Result"))
                snippet = str(r.get("snippet", "")) or title
                items.append(
                    SourceEvidence(
                        source_id=f"web-{idx}",
                        source_type="web",
                        title=title,
                        location=url,
                        snippet=snippet[:300],
                        reliability=0.70,
                    )
                )
            return items
        self.register_provider(_web_provider)

    def investigate(self, query: str, max_per_source: int = 5) -> ResearchReport:
        """Gather evidence from all configured sources, compare claims, and build a grounded report."""
        evidence: List[SourceEvidence] = []

        # 1. Local codebase / docs search
        local_hits = self.knowledge.search(query, max_results=max_per_source)
        for idx, hit in enumerate(local_hits, start=1):
            evidence.append(
                SourceEvidence(
                    source_id=f"local-{idx}",
                    source_type="local_code",
                    title=f"{hit['file']}:{hit['line']}",
                    location=str(hit["file"]),
                    snippet=str(hit["snippet"]),
                    reliability=0.95,
                )
            )

        # 2. Additional registered source providers (e.g., memory, web/Playwright)
        for provider in self.extra_providers:
            try:
                items = provider(query, max_per_source)
                evidence.extend(items)
            except Exception:
                continue

        conflicts = self._detect_conflicts(evidence)
        verified_facts: List[str] = []
        inferences: List[str] = []
        uncertainties: List[str] = []

        if not evidence:
            uncertainties.append(f"No verifiable evidence found across {1 + len(self.extra_providers)} source(s) for '{query}'.")
            summary = f"Insufficient evidence to verify claims about '{query}'."
        else:
            for ev in evidence[:8]:
                verified_facts.append(f"[{ev.source_id}] {ev.snippet} (from {ev.location})")
            if len({e.source_type for e in evidence}) == 1:
                uncertainties.append("Evidence comes from a single source type; cross-source corroboration is limited.")
            if conflicts:
                uncertainties.append(f"Detected {len(conflicts)} potential conflict(s) across sources requiring review.")
            inferences.append(
                f"Synthesized {len(evidence)} evidence item(s) across {len({e.source_type for e in evidence})} source type(s)."
            )
            summary = (
                f"Found {len(evidence)} relevant evidence item(s) for '{query}'. "
                f"Verified facts: {len(verified_facts)}; Conflicts: {len(conflicts)}."
            )

        report = ResearchReport(
            query=query,
            summary=summary,
            verified_facts=verified_facts,
            inferences=inferences,
            uncertainties=uncertainties,
            conflicts=conflicts,
            sources=evidence,
        )
        self._save_history(report)
        return report

    def verify_claims(self, claims: Sequence[str], evidence: Sequence[SourceEvidence]) -> Dict[str, List[str]]:
        """Classify candidate claims as supported or unsupported against gathered evidence."""
        corpus = " ".join(e.snippet.lower() for e in evidence)
        supported: List[str] = []
        unsupported: List[str] = []
        for claim in claims:
            tokens = [t for t in re.findall(r"\b[a-z0-9_]{4,}\b", claim.lower())]
            if not tokens:
                unsupported.append(claim)
                continue
            matched = sum(1 for t in tokens if t in corpus)
            if (matched / len(tokens)) >= 0.45:
                supported.append(claim)
            else:
                unsupported.append(claim)
        return {"supported": supported, "unsupported": unsupported}

    @staticmethod
    def _detect_conflicts(evidence: Sequence[SourceEvidence]) -> List[ConflictFinding]:
        """Detect simple numeric or polarity conflicts between distinct sources on shared keywords."""
        conflicts: List[ConflictFinding] = []
        num_re = re.compile(r"\b(\d+(?:\.\d+)?)\b")
        neg_re = re.compile(r"\b(not|never|disabled|false|unsupported|fail(?:ed)?)\b", re.IGNORECASE)

        for i in range(len(evidence)):
            for j in range(i + 1, len(evidence)):
                a, b = evidence[i], evidence[j]
                if a.location == b.location:
                    continue
                toks_a = set(re.findall(r"\b[a-z]{4,}\b", a.snippet.lower()))
                toks_b = set(re.findall(r"\b[a-z]{4,}\b", b.snippet.lower()))
                shared = toks_a.intersection(toks_b)
                if len(shared) < 2:
                    continue

                nums_a = set(num_re.findall(a.snippet))
                nums_b = set(num_re.findall(b.snippet))
                if nums_a and nums_b and nums_a != nums_b:
                    conflicts.append(
                        ConflictFinding(
                            topic=", ".join(sorted(shared)[:3]),
                            source_a=a.source_id,
                            claim_a=a.snippet[:140],
                            source_b=b.source_id,
                            claim_b=b.snippet[:140],
                        )
                    )
                    continue

                if bool(neg_re.search(a.snippet)) != bool(neg_re.search(b.snippet)):
                    conflicts.append(
                        ConflictFinding(
                            topic=", ".join(sorted(shared)[:3]),
                            source_a=a.source_id,
                            claim_a=a.snippet[:140],
                            source_b=b.source_id,
                            claim_b=b.snippet[:140],
                        )
                    )
        return conflicts

    def _save_history(self, report: ResearchReport) -> None:
        entry = {
            "timestamp": report.created_at,
            "query": report.query,
            "summary": report.summary,
            "source_count": len(report.sources),
            "conflict_count": len(report.conflicts),
        }
        with self._lock:
            self.history_file.parent.mkdir(parents=True, exist_ok=True)
            with open(self.history_file, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def get_history(self, limit: int = 20) -> List[Dict[str, Any]]:
        if not self.history_file.exists():
            return []
        with self._lock:
            lines = [ln.strip() for ln in self.history_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        return [json.loads(ln) for ln in lines[-limit:]][::-1]
