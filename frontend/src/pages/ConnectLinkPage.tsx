import { useEffect, useState, type FormEvent } from "react";

interface LinkInfo {
  ok: boolean;
  shared?: boolean;
  account_label: string;
  ucc_masked: string;
  broker: string;
  mode: string;
  expires_at: number;
}

export function ConnectLinkPage({ token }: { token: string }) {
  const [info, setInfo] = useState<LinkInfo | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const [clientCode, setClientCode] = useState("");
  const [totp, setTotp] = useState("");
  const [confirmLive, setConfirmLive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [doneMsg, setDoneMsg] = useState<string | null>(null);
  const [connectedLabel, setConnectedLabel] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    fetch(`/api/connect-link/${encodeURIComponent(token)}`, { cache: "no-store" })
      .then(async (res) => {
        const data = await res.json().catch(() => ({}));
        if (!alive) return;
        if (!res.ok || !data.ok) {
          setLoadErr(data.error || "This connect link is invalid, expired, or has already been used.");
          return;
        }
        setInfo(data as LinkInfo);
      })
      .catch(() => {
        if (alive) setLoadErr("Could not reach the server. Please try again.");
      });
    return () => { alive = false; };
  }, [token]);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy || !info) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await fetch(`/api/connect-link/${encodeURIComponent(token)}`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "X-Terminal": "1",
        },
        body: JSON.stringify({
          totp: totp.trim(),
          client_code: clientCode.trim().toUpperCase(),
          confirm_live: confirmLive,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) {
        setErr(data.error || "Could not connect account.");
        return;
      }
      setConnectedLabel(data.account_label || info.account_label);
      setDoneMsg(data.message || "Account connected! You can safely close this tab.");
    } catch {
      setErr("Network error while connecting. Please try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: 16 }}>
      <section className="panel" style={{ width: "100%", maxWidth: 420 }}>
        <div className="panel-h" style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <span>Connect Angel One Account</span>
          <span className="chip flat">Angel One</span>
        </div>
        <div className="panel-b stack">
          {doneMsg ? (
            <div className="stack" style={{ textAlign: "center", padding: "12px 0" }}>
              <div className="chip up" style={{ alignSelf: "center", fontWeight: 700, padding: "5px 12px" }}>Connected</div>
              <h2 style={{ margin: "4px 0" }}>{connectedLabel ?? info?.account_label ?? "Account"}</h2>
              <p className="hint" style={{ margin: 0 }}>{doneMsg}</p>
              {info?.shared && (
                <button
                  className="btn"
                  type="button"
                  onClick={() => {
                    setDoneMsg(null);
                    setConnectedLabel(null);
                    setClientCode("");
                    setTotp("");
                    setErr(null);
                  }}
                >
                  Connect another account
                </button>
              )}
            </div>
          ) : loadErr ? (
            <div className="stack">
              <div className="notice bad" role="alert">{loadErr}</div>
              <p className="hint" style={{ margin: 0 }}>Ask the terminal admin to send you a fresh connect link.</p>
            </div>
          ) : !info ? (
            <p className="hint" style={{ margin: 0 }}>Checking connect link…</p>
          ) : (
            <form className="stack" onSubmit={submit} autoComplete="off">
              <div style={{ padding: "10px 12px", background: "var(--raised)", borderRadius: 6, border: "1px solid var(--line)" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8 }}>
                  <b>{info.shared ? "Enter your Client ID & TOTP" : info.account_label}</b>
                  <span className={`chip ${info.mode === "live" ? "down" : "flat"}`}>
                    {info.mode.toUpperCase()}
                  </span>
                </div>
                {!info.shared && <div className="hint" style={{ marginTop: 4 }}>Client ID: <b>{info.ucc_masked}</b></div>}
              </div>
              {info.shared && (
                <div className="field">
                  <label htmlFor="link-cid">Angel One Client ID</label>
                  <input
                    id="link-cid"
                    className="input"
                    autoComplete="off"
                    spellCheck={false}
                    maxLength={20}
                    autoFocus
                    placeholder="e.g. A123456"
                    value={clientCode}
                    onChange={(e) => setClientCode(e.target.value.toUpperCase())}
                  />
                  <span className="hint">Your Angel One Client Code (User ID). The system matches it to your saved account automatically.</span>
                </div>
              )}
              <div className="field">
                <label htmlFor="link-totp">6-digit Authenticator Code (TOTP)</label>
                <input
                  id="link-totp"
                  className="input num"
                  inputMode="numeric"
                  maxLength={6}
                  autoComplete="one-time-code"
                  autoFocus={!info.shared}
                  placeholder="123456"
                  value={totp}
                  onChange={(e) => setTotp(e.target.value.replace(/\D/g, ""))}
                />
                <span className="hint">Open your authenticator app and enter the current 6-digit code for this Angel One account.</span>
              </div>
              {info.mode === "live" && (
                <label className="check">
                  <input type="checkbox" checked={confirmLive} onChange={(e) => setConfirmLive(e.target.checked)} />
                  <span><b>LIVE mode.</b> I understand orders placed on {info.shared ? "this account" : <b>{info.account_label}</b>} will be REAL orders.</span>
                </label>
              )}
              {err && <div className="err" role="alert">{err}</div>}
              <button
                className="btn primary"
                type="submit"
                disabled={busy || (info.shared && !clientCode.trim()) || totp.length !== 6 || (info.mode === "live" && !confirmLive)}
                style={{ height: 38 }}
              >
                {busy ? "Connecting…" : "Connect Account"}
              </button>
              <span className="hint" style={{ textAlign: "center" }}>
                {info.shared ? "Shared connect link" : "Single-use secure link"} · expires at {new Date(info.expires_at * 1000).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}.
              </span>
            </form>
          )}
        </div>
      </section>
    </div>
  );
}
