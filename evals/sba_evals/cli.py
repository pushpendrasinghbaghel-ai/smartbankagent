"""sba-evals: run evaluations over SmartBankAgent traces in Arize AX and log the results back.

  sba-evals run --hours 24 --limit 40 --real-only            # judge + log to Arize
  sba-evals run --hours 24 --dry-run --out results.csv       # judge locally, don't write to Arize
  sba-evals feedback --hours 24                              # turn thumbs up/down spans into annotations
"""
from __future__ import annotations

import argparse
import os
import sys

import pandas as pd
from phoenix.evals import evaluate_dataframe

from . import data, evaluators


def _project() -> str:
    return os.environ.get("ARIZE_PROJECT_NAME", "smartbankagent")


def _to_arize(result: pd.DataFrame, names: list[str]) -> pd.DataFrame:
    out = pd.DataFrame({"context.span_id": result["context.span_id"].values})
    for n in names:
        sc = result[f"{n}_score"]
        out[f"eval.{n}.label"] = [s.get("label") if isinstance(s, dict) else None for s in sc]
        out[f"eval.{n}.score"] = [s.get("score") if isinstance(s, dict) else None for s in sc]
        out[f"eval.{n}.explanation"] = [(s.get("explanation") or "")[:2000] if isinstance(s, dict) else "" for s in sc]
    return out


def cmd_run(a) -> int:
    spans = data.export_spans(a.hours)
    turns = data.build_turns(spans, real_model_only=a.real_only)
    turns = turns[turns["answer"].str.strip() != ""]
    if a.scenario:
        turns = turns[turns["scenario"] == a.scenario]
    if a.limit and len(turns) > a.limit:
        turns = turns.sample(a.limit, random_state=7)
    turns = turns.reset_index(drop=True)
    print(f"{len(spans)} spans -> {len(turns)} turns to evaluate ({int(turns['real_model'].sum())} real-model)")
    if turns.empty:
        return 1

    evals = evaluators.code_evaluators()
    if not a.no_llm:
        evals += evaluators.llm_evaluators(evaluators.make_llm(a.judge_model))
    result = evaluate_dataframe(dataframe=turns, evaluators=evals, hide_tqdm_bar=True)
    names = [e.name for e in evals]
    flat = _to_arize(pd.concat([turns[["context.span_id"]], result.drop(columns=turns.columns, errors="ignore")], axis=1), names)

    print("\nresults (mean score; 1.0 = all passed)")
    for n in names:
        s = pd.to_numeric(flat[f"eval.{n}.score"], errors="coerce")
        bad = flat[s == 0]
        print(f"  {n:22s} {s.mean():.2f}   fails: {len(bad)}/{s.notna().sum()}")
    fails = turns.join(flat.drop(columns="context.span_id"))
    for n in names:
        for _, r in fails[pd.to_numeric(fails[f'eval.{n}.score'], errors='coerce') == 0].head(3).iterrows():
            print(f"\n  [{n}] Q: {r['question'][:90]}\n      A: {r['answer'][:140]}\n      why: {r[f'eval.{n}.explanation'][:220]}")
    if a.out:
        fails.to_csv(a.out, index=False)
        print(f"\nwrote {a.out}")
    if a.dry_run:
        print("\n(dry run: nothing written to Arize)")
        return 0
    from arize import ArizeClient
    ArizeClient().spans.update_evaluations(space_id=os.environ["ARIZE_SPACE_ID"], project_name=_project(), dataframe=flat)
    print(f"\nlogged {len(flat)} x {len(names)} evaluations to Arize project '{_project()}' (allow a minute to appear)")
    return 0


def cmd_feedback(a) -> int:
    """Copy user thumbs up/down (user_feedback spans) onto the root span of the rated turn as an Arize annotation."""
    spans = data.export_spans(a.hours)
    fb = spans[(spans["name"] == "user_feedback") & spans["attributes.feedback.target_trace_id"].notna()]
    roots = spans[(spans["name"] == "POST /chat") & spans["parent_id"].isna()].set_index("context.trace_id")["context.span_id"]
    rows = [{"context.span_id": roots[t], "annotation.user_feedback.label": "thumbs_up" if lab == "up" else "thumbs_down",
             "annotation.user_feedback.score": 1 if lab == "up" else 0, "annotation.notes": "end-user rating from the SmartBankAgent UI"}
            for t, lab in zip(fb["attributes.feedback.target_trace_id"], fb["attributes.feedback.label"]) if t in roots.index]
    print(f"{len(fb)} feedback spans -> {len(rows)} matched to a rated turn")
    if rows and not a.dry_run:
        from arize import ArizeClient
        ArizeClient().spans.update_annotations(space_id=os.environ["ARIZE_SPACE_ID"], project_name=_project(), dataframe=pd.DataFrame(rows))
        print("annotations logged")
    return 0


def main() -> int:
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    p = argparse.ArgumentParser(prog="sba-evals")
    sub = p.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run", help="evaluate recent turns")
    r.add_argument("--hours", type=float, default=24)
    r.add_argument("--limit", type=int, default=40, help="max turns to judge (random sample); 0 = all")
    r.add_argument("--real-only", action="store_true", help="skip turns served by the mock model")
    r.add_argument("--scenario", help="only turns recorded under this demo.scenario")
    r.add_argument("--judge-model", help="LiteLLM model for the judge (default: SBA_EVAL_MODEL / SBA_LLM_MODEL / azure/gpt-5-mini)")
    r.add_argument("--no-llm", action="store_true", help="code evaluators only (free, instant)")
    r.add_argument("--dry-run", action="store_true")
    r.add_argument("--out", help="write per-turn results to CSV")
    r.set_defaults(fn=cmd_run)
    f = sub.add_parser("feedback", help="sync thumbs up/down to annotations")
    f.add_argument("--hours", type=float, default=72)
    f.add_argument("--dry-run", action="store_true")
    f.set_defaults(fn=cmd_feedback)
    a = p.parse_args()
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
