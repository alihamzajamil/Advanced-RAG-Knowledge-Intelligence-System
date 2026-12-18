# Evaluation: retrieval

Chunking strategies and sizes x retrieval modes x reranking on/off, default embedding model (bge-small-en-v1.5) with contextual headers.

- Dataset: **halvard**, 43 questions (36 answerable). 43 questions over five fictional Halvard Robotics documents (PDF, DOCX, Markdown, text), written for this project. 36 answerable (facts, paraphrases, numbers, tables, error codes, two-document questions, one policy trap) and 7 unanswerable.
- Run: 2026-12-17T05:41:15+00:00 UTC, 445.0 s, app 0.1.0, Python 3.11.15, Darwin x86_64, 12 logical CPUs
- One answerable question is 2.8 percentage points of a recall or accuracy figure: treat small differences as noise.

## Retrieval

| Variant | Chunks | P@1 | R@1 | R@5 | R@10 | MRR | nDCG@5 | Page R@5 | p50 ms | p95 ms |
|---|---|---|---|---|---|---|---|---|---|---|
| structure/256+32, dense | 26 | 0.917 | 0.889 | 0.944 | 0.972 | 0.929 | 0.931 | 1.000 | 23.510 | 42.130 |
| structure/256+32, dense + rerank | 26 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 1003 | 1351 |
| structure/256+32, keyword | 26 | 0.944 | 0.917 | 1.000 | 1.000 | 0.968 | 0.974 | 1.000 | 3.630 | 6.280 |
| structure/256+32, keyword + rerank | 26 | 0.944 | 0.917 | 0.972 | 1.000 | 0.961 | 0.962 | 1.000 | 250 | 1020 |
| structure/256+32, hybrid | 26 | 0.917 | 0.889 | 0.972 | 1.000 | 0.944 | 0.948 | 1.000 | 25.690 | 44.500 |
| structure/256+32, hybrid + rerank | 26 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 781 | 1464 |
| recursive/256+32, dense | 9 | 0.778 | 0.750 | 1.000 | 1.000 | 0.877 | 0.905 | 1.000 | 20.700 | 24.180 |
| recursive/256+32, dense + rerank | 9 | 0.917 | 0.889 | 1.000 | 1.000 | 0.958 | 0.969 | 1.000 | 502 | 567 |
| recursive/256+32, keyword | 9 | 0.944 | 0.917 | 1.000 | 1.000 | 0.972 | 0.980 | 1.000 | 2.310 | 3.080 |
| recursive/256+32, keyword + rerank | 9 | 0.917 | 0.889 | 1.000 | 1.000 | 0.958 | 0.969 | 1.000 | 224 | 391 |
| recursive/256+32, hybrid | 9 | 0.861 | 0.833 | 1.000 | 1.000 | 0.926 | 0.945 | 1.000 | 22.560 | 29.760 |
| recursive/256+32, hybrid + rerank | 9 | 0.917 | 0.889 | 1.000 | 1.000 | 0.958 | 0.969 | 1.000 | 485 | 730 |
| fixed/256+32, dense | 9 | 0.833 | 0.806 | 1.000 | 1.000 | 0.896 | 0.922 | 1.000 | 20.340 | 22.300 |
| fixed/256+32, dense + rerank | 9 | 0.917 | 0.889 | 1.000 | 1.000 | 0.954 | 0.966 | 1.000 | 448 | 515 |
| fixed/256+32, keyword | 9 | 0.944 | 0.917 | 1.000 | 1.000 | 0.972 | 0.977 | 1.000 | 2.030 | 2.930 |
| fixed/256+32, keyword + rerank | 9 | 0.917 | 0.889 | 1.000 | 1.000 | 0.954 | 0.966 | 1.000 | 277 | 429 |
| fixed/256+32, hybrid | 9 | 0.861 | 0.833 | 1.000 | 1.000 | 0.931 | 0.949 | 1.000 | 26.110 | 34.470 |
| fixed/256+32, hybrid + rerank | 9 | 0.917 | 0.889 | 1.000 | 1.000 | 0.954 | 0.966 | 1.000 | 439 | 853 |
| semantic/256, dense | 19 | 0.806 | 0.778 | 0.944 | 1.000 | 0.873 | 0.884 | 1.000 | 21.210 | 23.980 |
| semantic/256, dense + rerank | 19 | 0.972 | 0.944 | 0.972 | 1.000 | 0.976 | 0.969 | 1.000 | 834 | 1910 |
| semantic/256, keyword | 19 | 0.944 | 0.917 | 1.000 | 1.000 | 0.972 | 0.976 | 1.000 | 1.950 | 2.890 |
| semantic/256, keyword + rerank | 19 | 0.972 | 0.944 | 0.972 | 1.000 | 0.977 | 0.969 | 1.000 | 268 | 617 |
| semantic/256, hybrid | 19 | 0.917 | 0.889 | 1.000 | 1.000 | 0.951 | 0.962 | 1.000 | 21.400 | 23.880 |
| semantic/256, hybrid + rerank | 19 | 0.972 | 0.944 | 0.972 | 1.000 | 0.976 | 0.969 | 1.000 | 782 | 1135 |
| structure/128+16, dense | 29 | 0.917 | 0.889 | 0.944 | 0.972 | 0.929 | 0.931 | 1.000 | 20.910 | 23.790 |
| structure/128+16, dense + rerank | 29 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 336 | 398 |
| structure/128+16, keyword | 29 | 0.917 | 0.889 | 1.000 | 1.000 | 0.954 | 0.963 | 1.000 | 4.960 | 7.990 |
| structure/128+16, keyword + rerank | 29 | 0.944 | 0.917 | 0.972 | 1.000 | 0.962 | 0.962 | 1.000 | 135 | 381 |
| structure/128+16, hybrid | 29 | 0.917 | 0.889 | 1.000 | 1.000 | 0.950 | 0.963 | 1.000 | 21.830 | 31.620 |
| structure/128+16, hybrid + rerank | 29 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 389 | 539 |
| structure/448+32, dense | 26 | 0.917 | 0.889 | 0.944 | 0.972 | 0.929 | 0.931 | 1.000 | 27.570 | 31.050 |
| structure/448+32, dense + rerank | 26 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 717 | 836 |
| structure/448+32, keyword | 26 | 0.917 | 0.889 | 1.000 | 1.000 | 0.954 | 0.963 | 1.000 | 2.030 | 3.110 |
| structure/448+32, keyword + rerank | 26 | 0.944 | 0.917 | 0.972 | 1.000 | 0.961 | 0.962 | 1.000 | 191 | 669 |
| structure/448+32, hybrid | 26 | 0.917 | 0.889 | 0.972 | 1.000 | 0.949 | 0.952 | 1.000 | 22.900 | 26.220 |
| structure/448+32, hybrid + rerank | 26 | 0.944 | 0.917 | 0.972 | 0.972 | 0.958 | 0.962 | 1.000 | 710 | 757 |

### Recall@5 by question type

| Variant | code (n=2) | docx (n=9) | fact (n=12) | md (n=8) | multi-document (n=2) | number (n=11) | paraphrase (n=3) | pdf (n=13) | reasoning (n=2) | scope (n=1) | table (n=2) | trap (n=1) | txt (n=4) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| structure/256+32, dense | 1.000 | 0.889 | 1.000 | 1.000 | 1.000 | 0.909 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, keyword | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, keyword + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/256+32, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| recursive/256+32, dense | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| recursive/256+32, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| recursive/256+32, keyword | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| recursive/256+32, keyword + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| recursive/256+32, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| recursive/256+32, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| fixed/256+32, dense | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| fixed/256+32, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| fixed/256+32, keyword | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| fixed/256+32, keyword + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| fixed/256+32, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| fixed/256+32, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| semantic/256, dense | 1.000 | 0.889 | 1.000 | 1.000 | 1.000 | 0.909 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| semantic/256, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| semantic/256, keyword | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| semantic/256, keyword + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| semantic/256, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| semantic/256, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/128+16, dense | 1.000 | 0.889 | 1.000 | 1.000 | 1.000 | 0.909 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/128+16, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/128+16, keyword | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| structure/128+16, keyword + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/128+16, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| structure/128+16, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/448+32, dense | 1.000 | 0.889 | 1.000 | 1.000 | 1.000 | 0.909 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/448+32, dense + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/448+32, keyword | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 |
| structure/448+32, keyword + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/448+32, hybrid | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |
| structure/448+32, hybrid + rerank | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 0.923 | 1.000 | 0.000 | 1.000 | 1.000 | 1.000 |

### Questions whose evidence is not at rank 1

- structure/256+32, dense: q13 (MRR 0.33), q20 (MRR 0.12), q36 (MRR 0.00)
- structure/256+32, dense + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- structure/256+32, keyword: q13 (MRR 0.33), q36 (MRR 0.50)
- structure/256+32, keyword + rerank: q13 (MRR 0.50), q36 (MRR 0.11)
- structure/256+32, hybrid: q13 (MRR 0.33), q20 (MRR 0.50), q36 (MRR 0.17)
- structure/256+32, hybrid + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- recursive/256+32, dense: q01 (MRR 0.50), q02 (MRR 0.33), q05 (MRR 0.50), q09 (MRR 0.50), q17 (MRR 0.50), q19 (MRR 0.50), q20 (MRR 0.50), q33 (MRR 0.25)
- recursive/256+32, dense + rerank: q01 (MRR 0.50), q02 (MRR 0.50), q20 (MRR 0.50)
- recursive/256+32, keyword: q01 (MRR 0.50), q36 (MRR 0.50)
- recursive/256+32, keyword + rerank: q01 (MRR 0.50), q02 (MRR 0.50), q20 (MRR 0.50)
- recursive/256+32, hybrid: q01 (MRR 0.33), q05 (MRR 0.50), q19 (MRR 0.50), q20 (MRR 0.50), q33 (MRR 0.50)
- recursive/256+32, hybrid + rerank: q01 (MRR 0.50), q02 (MRR 0.50), q20 (MRR 0.50)
- fixed/256+32, dense: q02 (MRR 0.33), q10 (MRR 0.33), q13 (MRR 0.50), q17 (MRR 0.33), q20 (MRR 0.50), q33 (MRR 0.25)
- fixed/256+32, dense + rerank: q01 (MRR 0.50), q02 (MRR 0.33), q20 (MRR 0.50)
- fixed/256+32, keyword: q01 (MRR 0.50), q36 (MRR 0.50)
- fixed/256+32, keyword + rerank: q01 (MRR 0.50), q02 (MRR 0.33), q20 (MRR 0.50)
- fixed/256+32, hybrid: q02 (MRR 0.50), q10 (MRR 0.50), q13 (MRR 0.50), q20 (MRR 0.50), q33 (MRR 0.50)
- fixed/256+32, hybrid + rerank: q01 (MRR 0.50), q02 (MRR 0.33), q20 (MRR 0.50)
- semantic/256, dense: q02 (MRR 0.33), q03 (MRR 0.50), q09 (MRR 0.50), q13 (MRR 0.33), q20 (MRR 0.12), q21 (MRR 0.50), q36 (MRR 0.14)
- semantic/256, dense + rerank: q36 (MRR 0.14)
- semantic/256, keyword: q01 (MRR 0.50), q13 (MRR 0.50)
- semantic/256, keyword + rerank: q36 (MRR 0.17)
- semantic/256, hybrid: q13 (MRR 0.50), q20 (MRR 0.50), q36 (MRR 0.25)
- semantic/256, hybrid + rerank: q36 (MRR 0.14)
- structure/128+16, dense: q13 (MRR 0.33), q20 (MRR 0.12), q36 (MRR 0.00)
- structure/128+16, dense + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- structure/128+16, keyword: q01 (MRR 0.50), q13 (MRR 0.33), q36 (MRR 0.50)
- structure/128+16, keyword + rerank: q13 (MRR 0.50), q36 (MRR 0.12)
- structure/128+16, hybrid: q13 (MRR 0.50), q20 (MRR 0.50), q36 (MRR 0.20)
- structure/128+16, hybrid + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- structure/448+32, dense: q13 (MRR 0.33), q20 (MRR 0.12), q36 (MRR 0.00)
- structure/448+32, dense + rerank: q13 (MRR 0.50), q36 (MRR 0.00)
- structure/448+32, keyword: q01 (MRR 0.50), q13 (MRR 0.33), q36 (MRR 0.50)
- structure/448+32, keyword + rerank: q13 (MRR 0.50), q36 (MRR 0.11)
- structure/448+32, hybrid: q13 (MRR 0.50), q20 (MRR 0.50), q36 (MRR 0.17)
- structure/448+32, hybrid + rerank: q13 (MRR 0.50), q36 (MRR 0.00)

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
