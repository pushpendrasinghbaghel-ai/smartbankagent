"""Deterministic mock chat model: lets the whole multi-agent app (and its telemetry) run with no API key.

Behaves like a tool-calling LLM: the router returns JSON, the statement agent emits tool calls and then a
summary of tool results. Rules are keyword-based on purpose; this is for demos, CI and offline use.
"""
from __future__ import annotations

import json
import random
import re
import time
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGeneration, ChatResult

MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december"]
CATEGORIES = ["dining", "groceries", "transport", "utilities", "entertainment", "shopping", "health"]
CATEGORY_ALIASES = {"food": "dining", "restaurants": "dining", "eating": "dining", "uber": "transport", "travel": "transport",
                    "bills": "utilities", "electricity": "utilities", "medical": "health", "pharmacy": "health"}


def _tokens(text: str) -> int:
    return max(1, len(text) // 4)


from .util import text as _text, tool_json as _tool_json  # noqa: E402


class MockChatModel(BaseChatModel):
    role: str = "general"

    @property
    def _llm_type(self) -> str:
        return "mock"

    @property
    def _identifying_params(self) -> dict:
        return {"model_name": f"mock-{self.role}-1"}

    def _get_ls_params(self, stop=None, **kwargs):
        return {"ls_provider": "mock", "ls_model_name": f"mock-{self.role}-1", "ls_model_type": "chat"}

    def bind_tools(self, tools, **kwargs):  # tool choice is rule-based, so binding is a no-op
        return self

    # --- generation ---
    def _generate(self, messages: list[BaseMessage], stop=None, run_manager=None, **kwargs) -> ChatResult:
        from . import faults  # demo fault injection happens inside the LLM span, like a real slow/failing provider

        if faults.agent["llm_latency_ms"]:
            time.sleep(faults.agent["llm_latency_ms"] / 1000)
        if faults.agent["llm_error_rate"] and random.random() < faults.agent["llm_error_rate"]:
            raise RuntimeError("429 Too Many Requests: rate limit exceeded (injected)")
        prompt = " ".join(_text(m.content) for m in messages)
        ai = getattr(self, f"_{self.role}", self._general)(messages)
        out_len = _tokens(_text(ai.content) + json.dumps(ai.tool_calls))
        ai.usage_metadata = {"input_tokens": _tokens(prompt), "output_tokens": out_len, "total_tokens": _tokens(prompt) + out_len}
        ai.response_metadata = {"model_name": f"mock-{self.role}-1"}
        return ChatResult(generations=[ChatGeneration(message=ai)])

    # --- roles ---
    def _supervisor(self, messages):
        last = next((m for m in reversed(messages) if isinstance(m, HumanMessage)), None)
        text = _text(last.content).lower() if last else ""
        if re.search(r"\b(transfer|send|pay|remit|move)\b.*\d|\b(transfer|send money|pay to|beneficiar)", text):
            route, reason, conf = "transfer", "user wants to move money", 0.92
        elif re.search(r"balance|statement|transaction|spent|spend|spending|history|passbook|how much|expens", text):
            route, reason, conf = "statement", "user asks about account activity or balances", 0.9
        else:
            route, reason, conf = "general", "no banking intent detected", 0.6
        return AIMessage(content=json.dumps({"route": route, "reason": reason, "confidence": conf}))

    def _general(self, messages):
        return AIMessage(content="I'm SmartBank Assistant. I can show your balance, recent transactions and monthly statements. "
                                 "What would you like to see?")

    def _statement(self, messages):
        last_h = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
        tool_msgs = [m for m in messages[last_h + 1:] if isinstance(m, ToolMessage)]
        text = _text(messages[last_h].content).lower() if last_h >= 0 else ""
        system = _text(messages[0].content) if messages else ""
        acc = re.search(r"default_account:\s*(\S+)", system)
        cur = re.search(r"current_account:\s*(\S+)", system)
        account = (cur.group(1) if cur and "current" in text else (acc.group(1) if acc else "acc-1001"))

        from . import faults

        if faults.agent["agent_loop"]:  # simulated runaway agent: never settles on an answer
            return self._call(("get_balance", {"account_id": account}))
        if not tool_msgs:
            return self._call(self._plan_statement(text, account))
        calls = {tc["id"]: tc["name"] for m in messages for tc in (getattr(m, "tool_calls", None) or [])}
        raw = _text(tool_msgs[-1].content)
        if getattr(tool_msgs[-1], "status", "") == "error" or raw.lower().startswith(("error", "tool error")):
            return AIMessage(content="I couldn't retrieve that right now because the banking system returned an error. "
                                     "Please try again in a moment.")
        return AIMessage(content=self._summarise(calls.get(tool_msgs[-1].tool_call_id, ""), _tool_json(tool_msgs[-1].content), text, account))

    def _turn_tools(self, messages):
        """(tool_name, parsed_result) pairs produced so far in the current turn, in order."""
        last_h = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=-1)
        calls = {tc["id"]: tc["name"] for m in messages for tc in (getattr(m, "tool_calls", None) or [])}
        return [(calls.get(m.tool_call_id, getattr(m, "name", "")), _tool_json(m.content))
                for m in messages[last_h + 1:] if isinstance(m, ToolMessage)], last_h

    def _transfer(self, messages):
        done, last_h = self._turn_tools(messages)
        text = _text(messages[last_h].content).lower() if last_h >= 0 else ""
        system = _text(messages[0].content) if messages else ""
        cust = (re.search(r"customer_id=(\S+)", system) or [None, "cust-demo-001"])[1]
        acc = (re.search(r"default_account:\s*(\S+)", system) or [None, "acc-1001"])[1]
        am = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lac)?", text)
        name = re.search(r"\bto\s+([a-z][a-z .'-]*?)(?:\s+(?:from|for|via)\b|[.,!?]|$)", text)
        amount = None
        if am:
            amount = Decimal(am.group(1).replace(",", ""))
            amount *= {"k": 1000, "lakh": 100000, "lac": 100000}.get(am.group(2) or "", 1)
        if not done:
            if amount is None or not name:
                return AIMessage(content="Sure. Please tell me the amount and who to send it to, e.g. 'Transfer 5000 to Ravi'.")
            return self._call(("list_beneficiaries", {"customer_id": cust, "query": name.group(1).split()[0]}))
        tool, data = done[-1]
        if tool == "list_beneficiaries":
            rows = [r for r in (data if isinstance(data, list) else [data]) if isinstance(r, dict)]
            if not rows:
                return AIMessage(content="I couldn't find a saved beneficiary with that name. Please add the beneficiary first.")
            if len(rows) > 1:
                return AIMessage(content="I found several beneficiaries: " + ", ".join(r["name"] for r in rows) + ". Which one do you mean?")
            return self._call(("validate_transfer", {"customer_id": cust, "from_account": acc, "beneficiary_id": rows[0]["id"],
                                                     "amount": str(amount)}))
        if tool == "validate_transfer":
            if not (isinstance(data, dict) and data.get("valid")):
                reasons = "; ".join(data.get("reasons", [])) if isinstance(data, dict) else "validation failed"
                return AIMessage(content=f"I can't make that transfer: {reasons}.")
            ben = next((d for t, d in done if t == "list_beneficiaries"), None)
            ben_id = (ben[0] if isinstance(ben, list) else ben)["id"]
            return self._call(("consult_fraud_risk_agent", {"customer_id": cust, "from_account": acc, "beneficiary_id": ben_id,
                                                           "amount": str(amount)}))
        if tool == "consult_fraud_risk_agent":
            risk = data if isinstance(data, dict) else {}
            val = next((d for t, d in done if t == "validate_transfer"), {})
            if risk.get("risk") == "high":
                return AIMessage(content="This transfer was held for manual review by our risk team, so I can't proceed. "
                                         f"Reasons: {', '.join(risk.get('reasons', []))}.")
            return AIMessage(content=f"I can transfer INR {val.get('amount')} to {val.get('beneficiary_name')} from {acc}. "
                                     f"Risk check: {risk.get('risk', 'unknown')}. Please confirm to proceed.")
        return AIMessage(content="Sorry, I couldn't prepare that transfer.")

    def _fraud_risk(self, messages):
        done, last_h = self._turn_tools(messages)
        if not done:
            try:
                args = json.loads(_text(messages[last_h].content))
            except Exception:
                return AIMessage(content=json.dumps({"risk": "medium", "reasons": ["could not read request"]}))
            return self._call(("fraud_check", args))
        data = done[-1][1]
        if isinstance(data, dict) and "risk" in data:
            return AIMessage(content=json.dumps(data))
        return AIMessage(content=json.dumps({"risk": "medium", "reasons": ["fraud engine unavailable; manual review advised"]}))

    # --- helpers ---
    @staticmethod
    def _call(name_args: tuple[str, dict]) -> AIMessage:
        name, args = name_args
        return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call_{uuid.uuid4().hex[:8]}", "type": "tool_call"}])

    def _plan_statement(self, text: str, account: str) -> tuple[str, dict]:
        today = date.today()
        if "balance" in text:
            return "get_balance", {"account_id": account}
        month = None
        if "last month" in text:
            month = f"{today.year - (today.month == 1)}-{(today.month - 2) % 12 + 1:02d}"
        elif "this month" in text or ("statement" in text and not any(mn in text for mn in MONTHS)):
            month = f"{today.year}-{today.month:02d}"
        else:
            for i, mn in enumerate(MONTHS, 1):
                if mn in text:
                    month = f"{today.year if i <= today.month else today.year - 1}-{i:02d}"
        if month and ("statement" in text or "month" in text or "spent" in text or "spend" in text):
            return "get_statement", {"account_id": account, "month": month}
        cat = next((c for c in CATEGORIES if c in text), None) or next((v for k, v in CATEGORY_ALIASES.items() if k in text), None)
        if cat:
            return "list_transactions", {"account_id": account, "category": cat, "limit": 50}
        n = re.search(r"(?:last|recent|latest)\s+(\d+)", text)
        return "list_transactions", {"account_id": account, "limit": min(int(n.group(1)) if n else 10, 50)}

    def _summarise(self, tool: str, data: Any, text: str, account: str) -> str:
        if tool == "get_balance" and isinstance(data, dict):
            return f"The balance of account {account} is INR {data.get('balance')}."
        if tool == "get_statement" and isinstance(data, dict):
            top = ", ".join(f"{k} INR {v}" for k, v in list(data.get("spend_by_category", {}).items())[:3]) or "no spending"
            return (f"Statement for {data.get('month')} ({account}): {data.get('transaction_count')} transactions, "
                    f"credits INR {data.get('total_credits')}, debits INR {data.get('total_debits')}. Top spend: {top}.")
        if tool == "list_transactions":
            rows = data if isinstance(data, list) else ([data] if data else [])
            rows = [r for r in rows if isinstance(r, dict)]
            if not rows:
                return "I couldn't find any matching transactions."
            cat = rows[0].get("category") if any(c in text for c in CATEGORIES + list(CATEGORY_ALIASES)) else None
            if cat and ("spent" in text or "spend" in text or "how much" in text):
                total = sum(Decimal(r["amount"]) for r in rows if r["direction"] == "debit")
                return f"You spent INR {total} on {cat} across {len(rows)} recent transactions."
            lines = [f"- {r['ts'][:10]}  {r['description']}  {'-' if r['direction'] == 'debit' else '+'}INR {r['amount']}" for r in rows[:10]]
            return f"Here are your latest transactions for {account}:\n" + "\n".join(lines)
        if tool == "list_accounts":
            return "Your accounts: " + "; ".join(f"{a['id']} ({a['type']}) INR {a['balance']}" for a in data)
        return "Done."
