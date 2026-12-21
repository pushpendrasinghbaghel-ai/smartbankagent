import { useEffect, useState } from "react";
import { Logout } from "./icons";

interface Me { user?: string; email?: string; preferredUsername?: string }

const initials = (s: string) => {
  const parts = s.split(/[._\-\s@]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : s.slice(0, 2)).toUpperCase();
};

// Shows who is signed in when the UI is served behind the GitHub login proxy (oauth2-proxy exposes /oauth2/userinfo).
// Without the proxy (plain http://localhost:5173) that URL is not JSON, so nothing is rendered.
export default function UserBadge() {
  const [me, setMe] = useState<Me | null>(null);
  useEffect(() => {
    fetch("/oauth2/userinfo", { headers: { accept: "application/json" } })
      .then(async (r) => {
        if (!r.ok || !(r.headers.get("content-type") || "").includes("json")) return null;
        return (await r.json()) as Me;
      })
      .then((j) => setMe(j && (j.email || j.user || j.preferredUsername) ? j : null))
      .catch(() => setMe(null));
  }, []);
  if (!me) return null;
  const name = me.preferredUsername || me.user || me.email || "";
  return (
    <div className="userbadge" title={me.email ? `${name} · ${me.email}` : name}>
      <span className="avatar sm">{initials(name)}</span>
      <span className="who"><strong>{name}</strong>{me.email && <small>{me.email}</small>}</span>
      <a className="signout" href="/oauth2/sign_out?rd=%2F" aria-label="Sign out" title="Sign out"><Logout size={16} /></a>
    </div>
  );
}
