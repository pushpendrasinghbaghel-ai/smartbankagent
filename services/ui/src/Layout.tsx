import { useId, type ReactNode } from "react";

// Hexagon "vault" crest with an S ribbon whose ends are two agent nodes (the multi-agent idea).
// onDark: bright mint-to-blue for the navy top bar; otherwise deeper tones that stay readable on white.
export function Logo({ size = 36, onDark = false }: { size?: number; onDark?: boolean }) {
  const id = useId().replace(/:/g, "");
  const [c1, c2] = onDark ? ["#2df0d2", "#3b8cff"] : ["#0fb5a4", "#2b6fff"];
  return (
    <svg width={size} height={size} viewBox="0 0 48 48" aria-hidden="true">
      <defs>
        <linearGradient id={id} x1="0" y1="0" x2="1" y2="1"><stop offset="0" stopColor={c1} /><stop offset="1" stopColor={c2} /></linearGradient>
      </defs>
      <path d="M24 3.5 41.5 13.5v21L24 44.5 6.5 34.5v-21z" fill={onDark ? "rgba(255,255,255,.06)" : "rgba(15,181,164,.08)"} stroke={`url(#${id})`} strokeWidth="2" strokeLinejoin="round" />
      <path d="M31 17c-2-3.5-14-3.2-14 2.6 0 6.2 14 3.4 14 9.8 0 5.6-12 6-15 1.8" fill="none" stroke={`url(#${id})`} strokeWidth="3.6" strokeLinecap="round" />
      <circle cx="31" cy="17" r="2.6" fill={c1} /><circle cx="16" cy="31.2" r="2.6" fill={c2} />
      <path d="M37 9v5M34.5 11.5h5" stroke={onDark ? "#9ffbed" : c1} strokeWidth="1.6" strokeLinecap="round" />
    </svg>
  );
}

export function TopBar({ children }: { children?: ReactNode }) {
  return (
    <nav className="topbar">
      <a className="brand" href="#/" aria-label="SmartBank home">
        <Logo size={38} onDark />
        <span className="brand-name"><span>Smart</span><b>Bank</b></span>
        <span className="brand-tag">AI</span>
      </a>
      <div className="topbar-right">{children}</div>
    </nav>
  );
}
