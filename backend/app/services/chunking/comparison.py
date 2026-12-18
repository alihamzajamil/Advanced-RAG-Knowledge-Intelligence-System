"""Structural statistics for a chunking result, and side-by-side comparison of configurations.

Everything here is measured from the chunks themselves; nothing estimates retrieval quality.
Whether a strategy *retrieves better* is answered by the evaluation framework (M7), against
labelled questions. These statistics explain *why* results differ:

* **size**: token count distribution, chunks under the minimum / over the hard maximum;
* **coverage**: share of the document's non-whitespace characters inside at least one chunk
  (below 1.0 means text was lost);
* **redundancy**: total chunk tokens / distinct document tokens covered, minus 1 (cost of
  overlap: extra embedding and index size);
* **boundaries**: share of chunk ends that fall on a sentence end and on a block end (a cut in
  mid-sentence splits a fact between two chunks);
* **sections/pages**: chunks mixing content from several sections, or spanning a page break.
"""

from __future__ import annotations

import statistics
from dataclasses import dataclass

from app.services.chunking.chunker import ChunkingResult
from app.services.chunking.document import DocumentView
from app.services.ingestion.types import BlockKind
from app.services.text.sentences import sentence_spans
from app.services.text.tokenization import TokenIndex, Tokenizer


@dataclass(frozen=True)
class SizeStats:
    min: int
    max: int
    mean: float
    median: float
    p90: float
    stdev: float


@dataclass(frozen=True)
class ChunkingStats:
    chunk_count: int
    tokens: SizeStats
    below_min_count: int
    above_max_count: int
    coverage: float
    redundancy: float
    sentence_boundary_rate: float
    block_boundary_rate: float
    multi_section_count: int
    multi_page_count: int
    elapsed_ms: float


def _percentile(values: list[int], q: float) -> float:
    if len(values) == 1:
        return float(values[0])
    return float(statistics.quantiles(values, n=100, method="inclusive")[int(q) - 1])


def _size_stats(values: list[int]) -> SizeStats:
    if not values:
        return SizeStats(0, 0, 0.0, 0.0, 0.0, 0.0)
    return SizeStats(
        min=min(values),
        max=max(values),
        mean=round(statistics.fmean(values), 1),
        median=float(statistics.median(values)),
        p90=round(_percentile(values, 90), 1),
        stdev=round(statistics.pstdev(values), 1),
    )


def chunking_stats(
    result: ChunkingResult, document: DocumentView, tokenizer: Tokenizer
) -> ChunkingStats:
    text = document.text
    chunks = result.chunks
    config = result.config
    sizes = [chunk.token_count for chunk in chunks]

    covered = bytearray(len(text))
    for chunk in chunks:
        covered[chunk.start : chunk.end] = b"\x01" * (chunk.end - chunk.start)
    content = [i for i, char in enumerate(text) if not char.isspace()]
    coverage = sum(covered[i] for i in content) / len(content) if content else 1.0

    tokens = TokenIndex(text, tokenizer)
    distinct = sum(1 for start, end in tokens.tokens if all(covered[start:end]))
    redundancy = sum(sizes) / distinct - 1 if distinct else 0.0

    # The final chunk always ends at the end of the text: only internal cuts are informative.
    cuts = [chunk.end for chunk in chunks[:-1]]
    sentence_ends = {
        end for block in document.blocks for _, end in sentence_spans(text, block.start, block.end)
    }
    block_ends = {block.end for block in document.blocks}

    multi_section = 0
    for chunk in chunks:
        sections = {
            document.section_index(block.start)
            for block in document.blocks
            if block.kind is not BlockKind.HEADING
            and block.start < chunk.end
            and block.end > chunk.start
        }
        multi_section += len(sections) > 1

    return ChunkingStats(
        chunk_count=len(chunks),
        tokens=_size_stats(sizes),
        below_min_count=sum(size < config.min_chunk_size for size in sizes),
        above_max_count=sum(size > config.max_chunk_size for size in sizes),
        coverage=round(coverage, 4),
        redundancy=round(redundancy, 4),
        sentence_boundary_rate=(
            round(sum(cut in sentence_ends for cut in cuts) / len(cuts), 4) if cuts else 1.0
        ),
        block_boundary_rate=(
            round(sum(cut in block_ends for cut in cuts) / len(cuts), 4) if cuts else 1.0
        ),
        multi_section_count=multi_section,
        multi_page_count=sum(chunk.page_start != chunk.page_end for chunk in chunks),
        elapsed_ms=result.elapsed_ms,
    )
