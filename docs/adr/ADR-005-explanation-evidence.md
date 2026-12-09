# ADR-005: Typed ExplanationEvidence Schema & Numeric-Verified Narrator

## Status
Accepted

## Context
Free-form LLM explanations risk fabricating medicine counts, facility codes, or savings numbers in clinical supply chains.

## Decision
Every recommendation persists an immutable `ExplanationEvidence` JSON structure populated from deterministic domain outputs (LightGBM `pred_contrib` TreeSHAP, SBA/TSB decomposition, FEFO wastage deltas, and MILP allocations). Deterministic bilingual (`en`/`hi`) templates render prose by default. Any optional LLM phrasing layer receives only serialized `ExplanationEvidence` and must pass a strict regex numeric/entity membership check (`verify_llm_narrative`), falling back immediately to templates on any mismatch.

## Consequences
- Zero hallucinated numbers or facility/batch codes can reach end users.
