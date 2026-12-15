import { useEffect, useState } from "react";
import { activateScenario, clearFaults, getScenarios, resetDemo, type Scenario } from "./api";

export default function Admin() {
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [active, setActive] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = async () => {
    try {
      const r = await getScenarios();
      setScenarios(r.scenarios);
      setActive(r.active);
    } catch (e) {
      setError(String(e));
    }
  };
  useEffect(() => {
    void load();
  }, []);

  const act = async (key: string, fn: () => Promise<unknown>, done: string) => {
    setBusy(key);
    setError(null);
    try {
      await fn();
      setNote(done);
      await load();
    } catch (e) {
      setError(String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="app admin">
      <header>
        <div>
          <h1>Demo controls</h1>
          <p className="sub">Inject faults, then use the chat and compare Arize (AI quality) with Dynatrace (service health).</p>
        </div>
        <div className="controls">
          <a className="ghost linkbtn" href="#/">Back to chat</a>
        </div>
      </header>
      <main>
        <div className="toolbar">
          <button className="ghost" disabled={busy !== null} onClick={() => act("clear", clearFaults, "All faults cleared.")}>Clear all faults</button>
          <button className="ghost danger" disabled={busy !== null}
            onClick={() => window.confirm("Reset balances, history and faults to the initial demo state?") &&
              act("reset", resetDemo, "Demo data reset and faults cleared.")}>Reset demo data</button>
          <span className="status">{active ? <>Active: <b>{active}</b></> : "No faults active"}</span>
        </div>
        {note && <div className="note">{note}</div>}
        {error && <div className="error">{error}</div>}
        <div className="grid">
          {scenarios.map((s) => (
            <section key={s.id} className={`scenario ${active === s.id ? "active" : ""}`}>
              <h2>{s.title}{active === s.id && <span className="badge">active</span>}</h2>
              <p>{s.description}</p>
              <p className="try">Ask: <q>{s.try}</q></p>
              <details>
                <summary>What to look at</summary>
                <p><b>Arize:</b> {s.arize}</p>
                <p><b>Dynatrace:</b> {s.dynatrace}</p>
              </details>
              <button className="primary" disabled={busy !== null || active === s.id}
                onClick={() => act(s.id, () => activateScenario(s.id), `Activated: ${s.title}`)}>
                {active === s.id ? "Active" : "Activate"}
              </button>
            </section>
          ))}
        </div>
      </main>
    </div>
  );
}
