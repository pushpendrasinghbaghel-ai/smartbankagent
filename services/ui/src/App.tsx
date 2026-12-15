import { useEffect, useRef, useState } from "react";
import Admin from "./Admin";
import { chat, confirm, feedback, getFaults, type ChatResponse, type Pending } from "./api";

type Msg =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; text: string; meta: ChatResponse; rating?: "up" | "down" };

const CUSTOMERS = [
  { id: "cust-demo-001", name: "Asha Verma" },
  { id: "cust-demo-002", name: "Rohan Mehta" },
];
const SUGGESTIONS = ["What is my balance?", "Show my last 5 transactions", "How much did I spend on dining?", "Transfer 5000 to Ravi"];
// crypto.randomUUID only exists in secure contexts (HTTPS or localhost); plain http://<ip> needs a fallback.
const newSession = () => {
  const id = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : Math.random().toString(16).slice(2).padEnd(8, "0");
  return `sess-${id.slice(0, 8)}`;
};

export default function App() {
  const [hash, setHash] = useState(window.location.hash);
  useEffect(() => {
    const on = () => setHash(window.location.hash);
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return hash === "#/admin" ? <Admin /> : <Chat />;
}

function Chat() {
  const [activeFault, setActiveFault] = useState<string | null>(null);
  const [customer, setCustomer] = useState(CUSTOMERS[0].id);
  const [session, setSession] = useState(newSession);
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [pending, setPending] = useState<Pending | null>(null);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const nextId = useRef(1);
  const bottom = useRef<HTMLDivElement>(null);

  useEffect(() => {
    bottom.current?.scrollIntoView({ behavior: "smooth" }); // braces matter: an effect must not return a value
  }, [msgs, pending, busy]);

  useEffect(() => {
    const poll = () => getFaults().then((f) => setActiveFault(f.scenario)).catch(() => setActiveFault(null));
    poll();
    const t = setInterval(poll, 5000);
    return () => clearInterval(t);
  }, []);

  const apply = (res: ChatResponse) => {
    setMsgs((m) => [...m, { id: nextId.current++, role: "assistant", text: res.reply, meta: res }]);
    setPending(res.status === "awaiting_confirmation" ? res.pending : null);
  };

  const run = async (fn: () => Promise<ChatResponse>) => {
    setBusy(true);
    setError(null);
    try {
      apply(await fn());
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(false);
    }
  };

  const send = (text: string) => {
    const t = text.trim();
    if (!t || busy) return;
    setInput("");
    setPending(null); // typing instead of confirming cancels the pending transfer (server does the same)
    setMsgs((m) => [...m, { id: nextId.current++, role: "user", text: t }]);
    void run(() => chat(t, session, customer));
  };

  const decide = (approve: boolean) => {
    setMsgs((m) => [...m, { id: nextId.current++, role: "user", text: approve ? "Confirm transfer" : "Cancel transfer" }]);
    setPending(null);
    void run(() => confirm(session, approve, customer));
  };

  const rate = async (msg: Msg & { role: "assistant" }, label: "up" | "down") => {
    setMsgs((m) => m.map((x) => (x.id === msg.id ? { ...x, rating: label } : x)));
    try {
      await feedback(session, msg.meta.trace_id, msg.meta.span_id, label);
    } catch (e) {
      setError(String(e));
    }
  };

  const reset = (c = customer) => {
    setCustomer(c);
    setSession(newSession());
    setMsgs([]);
    setPending(null);
    setError(null);
  };

  return (
    <div className="app">
      <header>
        <div>
          <h1>SmartBank Assistant</h1>
          <p className="sub">Demo bank · synthetic data · multi-agent · traced with OpenTelemetry + OpenInference</p>
        </div>
        <div className="controls">
          <select value={customer} onChange={(e) => reset(e.target.value)} aria-label="Customer">
            {CUSTOMERS.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
          <button className="ghost" onClick={() => reset()}>New session</button>
          <a className="ghost linkbtn" href="#/admin">Demo controls</a>
        </div>
      </header>

      {activeFault && (
        <div className="banner">
          <span>Demo scenario active: <b>{activeFault}</b></span>
          <a href="#/admin">Demo controls</a>
        </div>
      )}
      <main>
        {msgs.length === 0 && (
          <div className="empty">
            <p>Try one of these:</p>
            <div className="chips">
              {SUGGESTIONS.map((s) => (
                <button key={s} className="chip" onClick={() => send(s)}>{s}</button>
              ))}
            </div>
          </div>
        )}

        {msgs.map((m) => (
          <div key={m.id} className={`row ${m.role}`}>
            <div className={`bubble ${m.role} ${m.role === "assistant" && m.meta.blocked ? "blocked" : ""}`}>
              <div className="text">{m.text}</div>
              {m.role === "assistant" && (
                <div className="meta">
                  <span className="tag">{m.meta.blocked ? "blocked by guardrail" : `agent: ${m.meta.route}`}</span>
                  <span className="trace" title="Trace id (find it in Arize / Dynatrace)">trace {m.meta.trace_id.slice(0, 8)}</span>
                  <span className="thumbs">
                    <button className={m.rating === "up" ? "on" : ""} onClick={() => rate(m, "up")} aria-label="Helpful">👍</button>
                    <button className={m.rating === "down" ? "on" : ""} onClick={() => rate(m, "down")} aria-label="Not helpful">👎</button>
                  </span>
                </div>
              )}
            </div>
          </div>
        ))}

        {pending && (
          <div className="card" role="group" aria-label="Confirm transfer">
            <h2>Confirm transfer</h2>
            <dl>
              <dt>Amount</dt><dd>{pending.currency} {pending.amount}</dd>
              <dt>To</dt><dd>{pending.beneficiary_name}</dd>
              <dt>From</dt><dd>{pending.from_account}</dd>
              <dt>Risk check</dt>
              <dd><span className={`risk ${pending.risk}`}>{pending.risk}</span>{" "}
                {pending.risk_reasons.length > 0 && <small>{pending.risk_reasons.join("; ")}</small>}</dd>
            </dl>
            <div className="actions">
              <button className="primary" disabled={busy} onClick={() => decide(true)}>Confirm</button>
              <button className="ghost" disabled={busy} onClick={() => decide(false)}>Cancel</button>
            </div>
          </div>
        )}

        {busy && <div className="typing">Assistant is working…</div>}
        {error && <div className="error">{error}</div>}
        <div ref={bottom} />
      </main>

      <form onSubmit={(e) => { e.preventDefault(); send(input); }}>
        <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask about balance, statements or transfers…" disabled={busy} />
        <button className="primary" disabled={busy || !input.trim()}>Send</button>
      </form>
      <footer>session {session} · {customer}</footer>
    </div>
  );
}
