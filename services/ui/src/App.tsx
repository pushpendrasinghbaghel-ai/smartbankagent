import { useEffect, useRef, useState, type ReactNode } from "react";
import Admin from "./Admin";
import UserBadge from "./UserBadge";
import { Logo, TopBar } from "./Layout";
import { Check, Copy, List, Pie, Plus, Send, Shield, ShieldOff, Sliders, ThumbDown, ThumbUp, Transfer, Wallet } from "./icons";
import { chat, confirm, feedback, getFaults, type ChatResponse, type Pending } from "./api";

type Msg =
  | { id: number; role: "user"; text: string }
  | { id: number; role: "assistant"; text: string; meta: ChatResponse; rating?: "up" | "down" };

const CUSTOMERS = [
  { id: "cust-demo-001", name: "Asha Verma" },
  { id: "cust-demo-002", name: "Rohan Mehta" },
];
const SUGGESTIONS: { text: string; hint: string; icon: ReactNode }[] = [
  { text: "What is my balance?", hint: "Accounts", icon: <Wallet /> },
  { text: "Show my last 5 transactions", hint: "Activity", icon: <List /> },
  { text: "How much did I spend on dining?", hint: "Insights", icon: <Pie /> },
  { text: "Transfer 5000 to Ravi", hint: "Payments", icon: <Transfer /> },
];
// The agents behind a reply, shown in the activity panel. `route` is what the supervisor returns.
const AGENTS = [
  { key: "supervisor", name: "Supervisor", desc: "Routes each request" },
  { key: "statement", name: "Statement agent", desc: "Balances, history, statements" },
  { key: "transfer", name: "Transfer agent", desc: "Payees, limits, confirmation" },
  { key: "fraud", name: "Fraud-risk agent", desc: "Scores every transfer" },
  { key: "general", name: "General agent", desc: "Everything else" },
];
// crypto.randomUUID only exists in secure contexts (HTTPS or localhost); plain http://<ip> needs a fallback.
const newSession = () => {
  const id = typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : Math.random().toString(16).slice(2).padEnd(8, "0");
  return `sess-${id.slice(0, 8)}`;
};
const greeting = () => {
  const h = new Date().getHours();
  return h < 12 ? "Good morning" : h < 18 ? "Good afternoon" : "Good evening";
};
const initials = (name: string) => name.split(" ").map((p) => p[0]).join("").slice(0, 2).toUpperCase();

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
  const [copied, setCopied] = useState(false);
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

  const me = CUSTOMERS.find((c) => c.id === customer)!;
  const last = [...msgs].reverse().find((m): m is Msg & { role: "assistant" } => m.role === "assistant");
  const lastMeta = last?.meta;
  // activity panel state per agent: idle | on (handled the last turn) | blocked
  const agentState = (key: string): "idle" | "on" | "blocked" => {
    if (!lastMeta) return "idle";
    if (lastMeta.blocked) return "idle";
    if (key === "supervisor") return "on";
    if (key === "fraud") return lastMeta.route === "transfer" ? "on" : "idle";
    return lastMeta.route === key ? "on" : "idle";
  };
  const copyTrace = () => {
    if (!lastMeta) return;
    void navigator.clipboard?.writeText(lastMeta.trace_id).then(() => { setCopied(true); setTimeout(() => setCopied(false), 1500); }).catch(() => undefined);
  };

  return (
    <div className="shell">
      <TopBar>
        <label className="select-pill" aria-label="Customer">
          <span className="avatar sm">{initials(me.name)}</span>
          <select value={customer} onChange={(e) => reset(e.target.value)}>
            {CUSTOMERS.map((c) => (
              <option key={c.id} value={c.id}>{c.name}</option>
            ))}
          </select>
        </label>
        <UserBadge />
        <a className="navlink" href="#/admin"><Sliders size={16} /><span>Demo controls</span></a>
      </TopBar>

      {activeFault && (
        <div className="banner">
          <span>Demo scenario active: <b>{activeFault}</b></span>
          <a href="#/admin">Demo controls</a>
        </div>
      )}

      <div className="workspace">
        <section className="chatpanel">
          <div className="chathead">
            <Logo size={36} />
            <div className="chathead-text">
              <h1>SmartBank Assistant</h1>
              <p><span className="live" /> Online · multi-agent · every step traced</p>
            </div>
            <button className="ghost" onClick={() => reset()}><Plus size={16} /> New session</button>
          </div>

          <main>
            {msgs.length === 0 && (
              <div className="welcome">
                <h2>{greeting()}, {me.name.split(" ")[0]}</h2>
                <p>Ask about your accounts, or move money. I'll show which agent handled each request.</p>
                <div className="chips">
                  {SUGGESTIONS.map((s) => (
                    <button key={s.text} className="chip" onClick={() => send(s.text)}>
                      <span className="chip-icon">{s.icon}</span>
                      <span className="chip-text"><span className="chip-hint">{s.hint}</span>{s.text}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {msgs.map((m) => (
              <div key={m.id} className={`row ${m.role}`}>
                {m.role === "assistant" && <span className="bot-avatar"><Logo size={30} /></span>}
                <div className={`bubble ${m.role} ${m.role === "assistant" && m.meta.blocked ? "blocked" : ""}`}>
                  <div className="text">{m.text}</div>
                  {m.role === "assistant" && (
                    <div className="meta">
                      <span className={`tag ${m.meta.blocked ? "danger" : m.meta.route}`}>
                        {m.meta.blocked ? <><ShieldOff size={12} /> Blocked by guardrail</> : `${m.meta.route} agent`}
                      </span>
                      <span className="trace" title="Trace id (find it in Arize / Dynatrace)">trace {m.meta.trace_id.slice(0, 8)}</span>
                      <span className="thumbs">
                        <button className={m.rating === "up" ? "on" : ""} onClick={() => rate(m, "up")} aria-label="Helpful"><ThumbUp size={15} /></button>
                        <button className={m.rating === "down" ? "on" : ""} onClick={() => rate(m, "down")} aria-label="Not helpful"><ThumbDown size={15} /></button>
                      </span>
                    </div>
                  )}
                </div>
              </div>
            ))}

            {pending && (
              <div className="card" role="group" aria-label="Confirm transfer">
                <div className="card-head"><Shield size={16} /> Authorize transfer</div>
                <div className="amount">{pending.currency} {pending.amount}</div>
                <dl>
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
                <p className="card-note">Money moves only after you confirm. The assistant cannot execute a transfer on its own.</p>
              </div>
            )}

            {busy && <div className="typing"><i /><i /><i /><span>Agents are working…</span></div>}
            {error && <div className="error">{error}</div>}
            <div ref={bottom} />
          </main>

          <form onSubmit={(e) => { e.preventDefault(); send(input); }}>
            <input value={input} onChange={(e) => setInput(e.target.value)} placeholder="Ask about balance, statements or transfers…" disabled={busy} />
            <button className="primary send" disabled={busy || !input.trim()} aria-label="Send"><Send size={18} /></button>
          </form>
        </section>

        <aside className="side">
          <div className="panel profile">
            <span className="avatar lg">{initials(me.name)}</span>
            <div>
              <strong>{me.name}</strong>
              <small>{customer}</small>
            </div>
          </div>

          <div className="panel">
            <h3>Agent activity</h3>
            {lastMeta?.blocked && (
              <div className="guard blocked"><ShieldOff size={16} /> Input guardrail blocked this request before any agent or tool ran.</div>
            )}
            <ul className="agents">
              {AGENTS.map((a) => (
                <li key={a.key} className={agentState(a.key)}>
                  <span className="dot" />
                  <div><b>{a.name}</b><small>{a.desc}</small></div>
                </li>
              ))}
            </ul>
            {lastMeta && !lastMeta.blocked && lastMeta.reason && (
              <p className="reason"><b>Why this agent:</b> {lastMeta.reason}</p>
            )}
            {lastMeta ? (
              <button className="tracebtn" onClick={copyTrace} title="Copy trace id">
                <span>trace {lastMeta.trace_id.slice(0, 16)}…</span>{copied ? <Check size={15} /> : <Copy size={15} />}
              </button>
            ) : (
              <p className="hint">Send a message to see which agents handle it.</p>
            )}
          </div>

          <div className="panel trust">
            <Shield size={18} />
            <p>Demo bank with synthetic data. Transfers always need your confirmation, and every step is traced with OpenTelemetry and OpenInference.</p>
          </div>
          <p className="session">session {session}</p>
        </aside>
      </div>
    </div>
  );
}
