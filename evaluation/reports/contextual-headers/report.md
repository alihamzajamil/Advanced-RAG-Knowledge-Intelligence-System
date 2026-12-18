# Evaluation: contextual-headers

Does prefixing each chunk's embedding text with its document title and section path help? Structure chunking, 256 tokens.

- Dataset: **halvard**, 43 questions (36 answerable). 43 questions over five fictional Halvard Robotics documents (PDF, DOCX, Markdown, text), written for this project. 36 answerable (facts, paraphrases, numbers, tables, error codes, two-document questions, one policy trap) and 7 unanswerable.
- Run: 2026-12-17T05:52:27+00:00 UTC, 147.7 s, app 0.1.0, Python 3.11.15, Darwin x86_64, 12 logical CPUs
- One answerable question is 2.8 percentage points of a recall or accuracy figure: treat small differences as noise.

## Retrieval

| Variant | Chunks | P@1 | R@1 | R@5 | R@10 | MRR | nDCG@5 | Page R@5 | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|---|---|---|
| structure/256+32, dense | 26 | 0.917 | 0.889 | 0.944 | 0.972 | 0.929 | 0.931 | 1.000 | 21.790 | 24.620 |
| structure/256+32, dense + rerank | 26 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 806 | 1014 |
| structure/256+32, hybrid | 26 | 0.917 | 0.889 | 0.972 | 1.000 | 0.944 | 0.948 | 1.000 | 20.930 | 30.110 |
| structure/256+32, hybrid + rerank | 26 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 765 | 973 |
| structure/256+32 no-headers, dense | 26 | 0.889 | 0.861 | 0.972 | 1.000 | 0.913 | 0.925 | 1.000 | 22.130 | 26.050 |
| structure/256+32 no-headers, dense + rerank | 26 | 0.917 | 0.889 | 0.972 | 0.972 | 0.940 | 0.948 | 1.000 | 754 | 928 |
| structure/256+32 no-headers, hybrid | 26 | 0.889 | 0.861 | 1.000 | 1.000 | 0.929 | 0.947 | 1.000 | 22.780 | 24.500 |
| structure/256+32 no-headers, hybrid + rerank | 26 | 0.917 | 0.889 | 0.972 | 0.972 | 0.940 | 0.948 | 1.000 | 734 | 809 |

### Recall@5 by question type

| Variant | code (n=2) | docx (n=9) | fact (n=12) | md (n=8) | multi-document (n=2) | number (n=11) | paraphrase (n=3) | pdf (n=13) | reasoning (n=2) | scope (n=1) | table (n=2) | trap (n=1) | txt (n=4) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| structure/256+32, dense | 1.000 | 0.889 | 1.000 | 1.000 | 1.000 | 0.909 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32 no-headers, dense | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32 no-headers, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32 no-headers, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32 no-headers, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |

### Questions whose evidence is not at rank 1

- structure/256+32, dense: q13 (MRR 0.33), q20 (MRR 0.12), q36 (MRR 0.00)
- structure/256+32, dense + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- structure/256+32, hybrid: q13 (MRR 0.33), q20 (MRR 0.50), q36 (MRR 0.17)
- structure/256+32, hybrid + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- structure/256+32 no-headers, dense: q13 (MRR 0.25), q16 (MRR 0.33), q20 (MRR 0.20), q36 (MRR 0.10)
- structure/256+32 no-headers, dense + rerank: q13 (MRR 0.50), q16 (MRR 0.33), q36 (MRR 0.00)
- structure/256+32 no-headers, hybrid: q13 (MRR 0.25), q16 (MRR 0.50), q20 (MRR 0.50), q36 (MRR 0.20)
- structure/256+32 no-headers, hybrid + rerank: q13 (MRR 0.50), q16 (MRR 0.33), q36 (MRR 0.00)

### Evidence-gate calibration (structure/256+32, hybrid + rerank)

The answer pipeline refuses without calling the LLM when the best rerank score is below a threshold. Each row shows how that threshold would treat this dataset.

| Threshold | Answerable passed | Unanswerable blocked |
|---|---|---|
| 0.000 | 36/36 | 0/7 |
| 0.001 | 36/36 | 3/7 |
| 0.003 | 36/36 | 3/7 |
| 0.005 | 36/36 | 3/7 |
| 0.010 | 35/36 | 3/7 |
| 0.020 | 33/36 | 3/7 |
| 0.050 | 33/36 | 3/7 |
| 0.100 | 32/36 | 3/7 |
| 0.200 | 32/36 | 3/7 |

Lowest-scoring answerable questions: q28 0.0065, q36 0.0149, q12 0.0157. Highest-scoring unanswerable questions: q39 0.9887, q38 0.9650, q40 0.9494, q37 0.8132.

## Method

All retrieval metrics and every answer metric except *verification* are deterministic.

- Evidence is labelled as verbatim quotes. A chunk *covers* a quote when it contains at least half of it, and is *relevant* when it overlaps a quote by at least half of the shorter of the two. Quotes are located in the indexed text, and their page labels are checked before anything is measured.
- precision@k: relevant chunks in the top k ÷ k. recall@k: quotes covered in the top k ÷ quotes. MRR: 1 / rank of the first relevant chunk. nDCG@k: each quote credited once, at the first rank covering it. Page recall@k: labelled (document, page) pairs among the top-k chunks (PDF evidence only).
- Accuracy: answered, and every key fact present (numbers matched as whole numbers, alternatives accepted). Citation precision/recall: cited sources that are relevant / quotes covered by cited sources. Context precision/recall: the same for every source given to the model. Answer relevance: cosine similarity between the question's and the answer's embeddings (a proxy; it says nothing about correctness).
- **LLM-based:** *verification* is the generating model (the same 4B model) checking its own answer against the sources. It is a self-assessment, not an independent judge; the tables show how often it agrees with the deterministic correctness labels.
- Limitations: a small, self-authored corpus and dataset (questions written by the same person who wrote the documents tend to reuse their vocabulary, which favours keyword search). Key-fact matching can miss a correct paraphrase (e.g. 'a quarter' for '25%').
