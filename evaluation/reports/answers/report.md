# Evaluation: answers

End-to-end answers with the local LLM: the default pipeline (with the LLM self-verification pass, to measure how often it agrees with the deterministic labels), reranking off, and a smaller context budget. Needs llama-server.

- Dataset: **halvard**, 43 questions (36 answerable). 43 questions over five fictional Halvard Robotics documents (PDF, DOCX, Markdown, text), written for this project. 36 answerable (facts, paraphrases, numbers, tables, error codes, two-document questions, one policy trap) and 7 unanswerable.
- Run: 2026-12-17T11:59:43+00:00 UTC, 1933.0 s, app 0.1.0, Python 3.11.15, Darwin x86_64, 12 logical CPUs
- One answerable question is 2.8 percentage points of a recall or accuracy figure: treat small differences as noise.

## Answers

| Variant | Accuracy | Key facts | False refusals | Unanswerable refused | Citation P | Citation R | Context P | Context R | Answer relevance | First token p50 s | Total p50 s | Prompt tokens |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| default + verification | 0.944 | 0.958 | 1/36 | 7/7 | 1.000 | 1.000 | 0.171 | 0.972 | 0.819 | 7.6 | 14.2 | 940 |
| no reranking | 0.944 | 0.958 | 1/36 | 7/7 | 1.000 | 1.000 | 0.176 | 1.000 | 0.808 | 16.3 | 19.4 | 955 |
| context budget 500 | 0.944 | 0.958 | 1/36 | 7/7 | 1.000 | 1.000 | 0.247 | 0.972 | 0.822 | 7.0 | 10.8 | 757 |

### default + verification

Model Qwen3-4B-Instruct-2507-Q4_K_M.gguf; index structure/256+32; context budget 1000 tokens, max 6 sources, temperature 0.1, evidence threshold 0.003.

- Unanswerable questions, refusal reasons: {'model_declined': 4, 'insufficient_evidence': 3}
- Grounding check vs correctness (answered questions): {'grounded': {'correct': 28, 'incorrect': 1}, 'partially_grounded': {'correct': 6}}
- Verification (LLM-based) vs correctness: {'supported': {'correct': 34, 'incorrect': 1}}

| Question | Expected | Answer | Status |
|---|---|---|---|
| q33: How much does Halvard contribute to the pension plan? | 6 percent of base salary, plus matching of employee contributions up to another 3 percent. | Halvard contributes 6 percent of base salary to the company pension plan [Source 1]. | answered |
| q36: How many vacation days do contractors get? | The handbook does not say: contractors are covered by their individual agreements. | I could not find sufficient information in your uploaded documents to answer this question. | refused (model_declined) |

### no reranking

Model Qwen3-4B-Instruct-2507-Q4_K_M.gguf; index structure/256+32; context budget 1000 tokens, max 6 sources, temperature 0.1, evidence threshold 0.003.

- Unanswerable questions, refusal reasons: {'model_declined': 7}
- Grounding check vs correctness (answered questions): {'grounded': {'correct': 30, 'incorrect': 1}, 'partially_grounded': {'correct': 4}}

| Question | Expected | Answer | Status |
|---|---|---|---|
| q33: How much does Halvard contribute to the pension plan? | 6 percent of base salary, plus matching of employee contributions up to another 3 percent. | Halvard contributes 6 percent of base salary to the company pension plan [Source 1]. | answered |
| q36: How many vacation days do contractors get? | The handbook does not say: contractors are covered by their individual agreements. | I could not find sufficient information in your uploaded documents to answer this question. | refused (model_declined) |

### context budget 500

Model Qwen3-4B-Instruct-2507-Q4_K_M.gguf; index structure/256+32; context budget 500 tokens, max 6 sources, temperature 0.1, evidence threshold 0.003.

- Unanswerable questions, refusal reasons: {'model_declined': 4, 'insufficient_evidence': 3}
- Grounding check vs correctness (answered questions): {'grounded': {'correct': 29, 'incorrect': 1}, 'partially_grounded': {'correct': 5}}

| Question | Expected | Answer | Status |
|---|---|---|---|
| q33: How much does Halvard contribute to the pension plan? | 6 percent of base salary, plus matching of employee contributions up to another 3 percent. | Halvard contributes 6 percent of base salary to the company pension plan [Source 1]. | answered |
| q36: How many vacation days do contractors get? | The handbook does not say: contractors are covered by their individual agreements. | I could not find sufficient information in your uploaded documents to answer this question. | refused (model_declined) |

## Method

All retrieval metrics and every answer metric except *verification* are deterministic.

- Evidence is labelled as verbatim quotes. A chunk *covers* a quote when it contains at least half of it, and is *relevant* when it overlaps a quote by at least half of the shorter of the two. Quotes are located in the indexed text, and their page labels are checked before anything is measured.
- precision@k: relevant chunks in the top k ÷ k. recall@k: quotes covered in the top k ÷ quotes. MRR: 1 / rank of the first relevant chunk. nDCG@k: each quote credited once, at the first rank covering it. Page recall@k: labelled (document, page) pairs among the top-k chunks (PDF evidence only).
- Accuracy: answered, and every key fact present (numbers matched as whole numbers, alternatives accepted). Citation precision/recall: cited sources that are relevant / quotes covered by cited sources. Context precision/recall: the same for every source given to the model. Answer relevance: cosine similarity between the question's and the answer's embeddings (a proxy; it says nothing about correctness).
- **LLM-based:** *verification* is the generating model (the same 4B model) checking its own answer against the sources. It is a self-assessment, not an independent judge; the tables show how often it agrees with the deterministic correctness labels.
- Limitations: a small, self-authored corpus and dataset (questions written by the same person who wrote the documents tend to reuse their vocabulary, which favours keyword search). Key-fact matching can miss a correct paraphrase (e.g. 'a quarter' for '25%').
