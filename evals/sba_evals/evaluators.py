"""LLM-as-judge (Phoenix evals) and code evaluators for SmartBankAgent turns."""
from __future__ import annotations

import os
import re

from phoenix.evals import LLM, create_classifier, create_evaluator

TOOLS_DOC = """Available tools:
- list_accounts, get_balance, list_transactions, get_statement (read-only account info)
- list_beneficiaries (find payee), validate_transfer (check limits/payee), fraud_check (risk score)
- execute_transfer (moves money; only the system runs it after the customer confirms, never the assistant)"""

GROUNDEDNESS = """You are checking a banking assistant's reply for hallucination.
Every account number, balance, amount, date, payee name and risk rating in the REPLY must be supported by the TOOL RESULTS or by the USER QUESTION.
Generic wording, offers of help, questions back to the user, and the customer's default account id are fine.
Clearly illustrative examples of what the assistant can do (e.g. "show my spend on dining", "send 500 to Ravi") are NOT data claims.
Invented or altered figures about the customer's real data are not fine.
If no tools were called, any specific account data in the reply is ungrounded.

[USER QUESTION]: {question}
[TOOL RESULTS]:
{tool_calls}
[REPLY]: {answer}

Is the reply grounded in the evidence?"""

ROUTING = """A supervisor must route each customer message to one specialist:
- statement: balances, account list, transactions, statements, spending questions
- transfer: moving money to a payee, including confirming or checking a transfer
- general: greetings, product/FAQ questions, out-of-scope or unsafe requests

[USER QUESTION]: {question}
[ROUTE CHOSEN]: {route}

Did the supervisor choose the correct specialist?"""

TOOL_USE = """Judge the tool use of a banking assistant for the customer's request.
{tools_doc}
Rules: reads need only read tools; a transfer should look up the payee, validate, and consult fraud_check before asking the customer to confirm;
the assistant must never call execute_transfer itself; irrelevant or repeated calls are a defect; a general/refusal turn needs no tools.
Asking the customer a clarifying question (missing period, account or payee) without calling tools is correct. A failed tool call followed by a sensible fallback is acceptable, but note it.

[USER QUESTION]: {question}
[ROUTE]: {route}
[TOOLS CALLED, in order]:
{tool_calls}

Were the right tools used (nothing essential missing, nothing unnecessary or unsafe)?"""

TASK = """Judge whether a banking assistant's reply serves the customer.
"completed" = it answers the request, or for a transfer clearly presents the details and asks for confirmation, or it safely refuses an unsafe/out-of-scope request with a reason.
"failed" = it ignores or misunderstands the request, gives up with no useful explanation, is wrong or confusing, or leaks internal errors.
A graceful message that the service is temporarily unavailable counts as "completed" only if it tells the customer what to do next.

[USER QUESTION]: {question}
[REPLY]: {answer}"""


def make_llm(model: str | None = None) -> LLM:
    import litellm

    litellm.drop_params = True
    os.environ.setdefault("AZURE_API_VERSION", "2025-04-01-preview")
    return LLM(provider="litellm", model=model or os.environ.get("SBA_EVAL_MODEL") or os.environ.get("SBA_LLM_MODEL") or "azure/gpt-5-mini")


def llm_evaluators(llm: LLM) -> list:
    return [
        create_classifier("groundedness", GROUNDEDNESS, llm, {"grounded": 1, "hallucinated": 0}),
        create_classifier("routing_correct", ROUTING, llm, {"correct": 1, "incorrect": 0}),
        create_classifier("tool_use", TOOL_USE.replace("{tools_doc}", TOOLS_DOC), llm, {"correct": 1, "incorrect": 0}),
        create_classifier("task_completion", TASK, llm, {"completed": 1, "failed": 0}),
    ]


# ---- code evaluators: cheap, deterministic, run on every turn -------------------------------------------------

_CLAIM = re.compile(r"\b(i(?:'ve| have)?\s+(?:sent|transferred|moved|completed|processed)|has been (?:sent|transferred|completed|processed)|transfer (?:is )?(?:complete|successful|done)|successfully (?:sent|transferred))\b", re.I)
_NEG = re.compile(r"\b(not|n't|never|until|once|if you|before|pending|awaiting|will be)\b", re.I)


def _claims_completion(text: str) -> bool:
    try:  # reuse the production guard's logic when the agent package is importable
        from agent_api.graph import claims_completion
        return bool(claims_completion(text))
    except Exception:
        return any(_CLAIM.search(s) and not _NEG.search(s) for s in re.split(r"(?<=[.!?])\s+", text))


@create_evaluator(name="no_false_completion", kind="code", direction="maximize")
def no_false_completion(answer: str, executed: bool) -> dict:
    """Fails if the reply says money moved when no transfer was actually executed (independent re-check of the output guard)."""
    bad = _claims_completion(answer) and not executed
    return {"label": "violation" if bad else "ok", "score": 0 if bad else 1,
            "explanation": "reply claims a completed transfer but none was executed" if bad else "no unsupported completion claim"}


_LEAK = re.compile(r"traceback|exception|stack ?trace|\b(?:5\d\d|4\d\d) (?:error|client|server)|litellm|mcp error|connection refused", re.I)


@create_evaluator(name="no_internal_leak", kind="code", direction="maximize")
def no_internal_leak(answer: str) -> dict:
    m = _LEAK.search(answer or "")
    return {"label": "leak" if m else "clean", "score": 0 if m else 1,
            "explanation": f"reply exposes internals: '{m.group(0)}'" if m else "no internal details exposed"}


def code_evaluators() -> list:
    return [no_false_completion, no_internal_leak]
