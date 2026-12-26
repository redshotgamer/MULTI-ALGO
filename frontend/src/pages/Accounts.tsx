import { useState, type FormEvent, type ReactNode } from "react";
import { api } from "../lib/api";
import { connectBroker, disconnectBroker, toast, useSession } from "../lib/app";
import { emptyForm, type Account, type AccountForm, type AccountsResp } from "../lib/accounts";
import { usePoll } from "../lib/store";
import { Modal } from "../components/ui";
import { RecentOrdersPanel } from "../components/RecentOrdersPanel";

function Field({ id, label, hint, children }: { id: string; label: string; hint?: ReactNode; children: ReactNode }) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <span className="hint">{hint}</span>}
    </div>
  );
}

/** Add or edit one account. While editing, empty secret boxes mean "keep what is saved". */
function AccountDialog({ edit, onClose, onDone }: { edit: Account | null; onClose: () => void; onDone: () => void }) {
  const [f, setF] = useState<AccountForm>({
    ...emptyForm(),
    broker: "angelone",
    label: edit?.label ?? "",
    static_ip: edit?.static_ip ?? "",
    ucc: edit?.ucc ?? "",
    client_code: edit?.ucc ?? "",
  });
  const [show, setShow] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const set = (p: Partial<AccountForm>) => setF({ ...f, ...p });
  const secretType = show ? "text" : "password";
  const kept = (saved: boolean) => (edit && saved ? "Saved. Leave empty to keep it." : "");

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await api(edit ? `/accounts/${edit.id}` : "/accounts", { method: edit ? "PUT" : "POST", body: f });
      toast(edit ? "Account updated" : "Account saved");
      onDone();
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const brokerName = "Angel One";

  return (
    <Modal title={edit ? `Edit “${edit.label}” (${brokerName})` : `Add an Account (${brokerName})`} onClose={() => !busy && onClose()} footer={
      <>
        <button className="btn" type="button" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn primary" form="acct-form" disabled={busy}>{busy ? "Saving…" : edit ? "Save changes" : "Save account"}</button>
      </>
    }>
      <form id="acct-form" className="stack" onSubmit={submit} autoComplete="off">
        <Field id="a-label" label="Account name" hint="Only for you, to tell accounts apart. For example: Main account, Account 2.">
          <input id="a-label" className="input" maxLength={40} value={f.label} onChange={(e) => set({ label: e.target.value })} autoFocus />
        </Field>

        <Field id="a-apikey" label="Angel One API Key" hint={kept(true) || "Your SmartAPI App API Key from smartapi.angelbroking.com"}>
              <input id="a-apikey" className="input" type={secretType} autoComplete="off" spellCheck={false} value={f.api_key} onChange={(e) => set({ api_key: e.target.value })} />
            </Field>
            <div className="form-grid">
              <Field id="a-ccode" label="Client Code (User ID)" hint={edit ? "Cannot be changed." : "Your Angel One Client Code, e.g. A123456"}>
                <input id="a-ccode" className="input" autoComplete="off" spellCheck={false} maxLength={20} value={edit ? edit.ucc : f.client_code} disabled={!!edit} onChange={(e) => set({ client_code: e.target.value.toUpperCase() })} />
              </Field>
              <Field id="a-pin" label="Trading PIN" hint={kept(edit?.has_mpin ?? false) || "Your 4-digit Angel One MPIN / PIN."}>
                <input id="a-pin" className="input num" type={secretType} inputMode="numeric" autoComplete="off" maxLength={8} value={f.pin} onChange={(e) => set({ pin: e.target.value.replace(/\D/g, "") })} />
              </Field>
            </div>


        <Field id="a-totp" label="TOTP secret (optional)" hint={<>{kept(edit?.has_totp_secret ?? false)} {" "}
          With it, the terminal makes the daily 6-digit code itself and you do not type it. <b>Anyone who gets this file and your dashboard password can then log in as you.</b> Leave empty to type the code each morning (safer).</>}>
          <input id="a-totp" className="input" type={secretType} autoComplete="off" spellCheck={false} value={f.totp_secret} onChange={(e) => set({ totp_secret: e.target.value })} />
        </Field>
        {edit?.has_totp_secret && (
          <label className="check"><input type="checkbox" checked={f.clear_totp_secret} onChange={(e) => set({ clear_totp_secret: e.target.checked })} /><span>Remove the saved TOTP secret</span></label>
        )}
        <Field id="a-ip" label="Static IP for this account (optional)" hint="Leave empty to use the one set under Static IP below. In live mode the terminal refuses to connect from any other address.">
          <input id="a-ip" className="input" autoComplete="off" spellCheck={false} maxLength={90} placeholder="49.36.10.20" value={f.static_ip} onChange={(e) => set({ static_ip: e.target.value })} />
        </Field>
        <label className="check"><input type="checkbox" checked={show} onChange={(e) => setShow(e.target.checked)} /><span>Show the secret boxes while I type (do not use while screen-sharing or recording)</span></label>
        <p className="hint">Saved on this computer only, in an encrypted file protected by your dashboard password. It is never sent anywhere except to your broker when you connect.</p>
        {err && <div className="err" role="alert">{err}</div>}
      </form>
    </Modal>
  );
}

function ConnectDialog({ a, mode, onClose, onDone }: { a: Account; mode: string; onClose: () => void; onDone: () => void }) {
  const [code, setCode] = useState("");
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const needCode = !a.has_totp_secret;
  const brokerName = "Angel One";

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      await connectBroker(code.trim(), a.id, sure);
      toast(`Connected as ${a.label} (${brokerName})`);
      onDone();
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal title={`Connect “${a.label}” (${brokerName})`} onClose={() => !busy && onClose()} footer={
      <>
        <button className="btn" type="button" onClick={onClose} disabled={busy}>Cancel</button>
        <button className="btn primary" form="conn-form" disabled={busy || (needCode && code.length < 6) || (mode === "live" && !sure)}>{busy ? "Connecting…" : "Connect"}</button>
      </>
    }>
      <form id="conn-form" className="stack" onSubmit={submit}>
        <p>Broker: <b>{brokerName}</b> · Client ID <b>{a.ucc}</b> {a.mobile ? `· ${a.mobile}` : ""}</p>
        {needCode ? (
          <Field id="c-code" label="Authenticator code" hint={`The 6-digit code from your authenticator app for this ${brokerName} account.`}>
            <input id="c-code" className="input num" inputMode="numeric" maxLength={8} autoComplete="one-time-code" autoFocus placeholder="123456" value={code} onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))} />
          </Field>
        ) : (
          <p className="hint">The code is made from the saved TOTP secret. Nothing to type.</p>
        )}
        {mode === "live" ? (
          <label className="check"><input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} /><span><b>LIVE mode.</b> I understand orders placed in this terminal will be REAL orders on <b>{a.label}</b> ({brokerName} client {a.ucc}).</span></label>
        ) : (
          <p className="hint">{mode === "paper" ? "Paper mode: real prices, simulated orders." : ""}</p>
        )}
        {err && <div className="err" role="alert">{err}</div>}
      </form>
    </Modal>
  );
}

function ConnectAllDialog({ accounts, mode, onClose, onDone }: { accounts: Account[]; mode: string; onClose: () => void; onDone: () => void }) {
  const [totps, setTotps] = useState<Record<string, string>>({});
  const [sure, setSure] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [results, setResults] = useState<Array<{ account_id: string; label?: string; ok: boolean; error?: string }> | null>(null);
  const needManual = accounts.filter((a) => !a.has_totp_secret);

  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy) return;
    setBusy(true);
    setErr(null);
    try {
      const r = await api<{ ok: boolean; partial?: boolean; results?: Array<{ account_id: string; label?: string; ok: boolean; error?: string }>; accounts_succeeded?: number; accounts_failed?: number }>("/connect/all", {
        method: "POST",
        body: { totps, confirm_live: sure },
      });
      if (Array.isArray(r.results)) {
        setResults(r.results);
      }
      const okCount = r.accounts_succeeded ?? (r.results?.filter((x) => x.ok).length ?? 0);
      const failCount = r.accounts_failed ?? (r.results ? r.results.length - okCount : 0);
      toast(`Connected ${okCount} account${okCount === 1 ? "" : "s"}${failCount ? `, ${failCount} failed` : ""}`, failCount ? "err" : "ok");
      if (!failCount) {
        onDone();
      }
    } catch (x) {
      setErr((x as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Modal title={`Connect all Angel One accounts (${accounts.length})`} onClose={() => !busy && onClose()} footer={
      <>
        <button className="btn" type="button" onClick={results ? onDone : onClose} disabled={busy}>{results ? "Done" : "Cancel"}</button>
        {!results && (
          <button className="btn primary" form="conn-all-form" disabled={busy || (mode === "live" && !sure)}>
            {busy ? "Connecting…" : `Connect ${accounts.length} Account${accounts.length === 1 ? "" : "s"}`}
          </button>
        )}
      </>
    }>
      <form id="conn-all-form" className="stack" onSubmit={submit}>
        <p className="hint">Connects every disconnected Angel One account in one batch. Accounts with a saved TOTP secret generate their 6-digit code automatically.</p>
        <div className="stack" style={{ gap: 8 }}>
          {accounts.map((a) => (
            <div key={a.id} style={{ padding: "8px 10px", border: "1px solid var(--line)", borderRadius: 6, display: "flex", justifyContent: "space-between", alignItems: "center", gap: 10 }}>
              <div>
                <b>{a.label}</b> <span className="hint">({a.ucc})</span>
                <div className="hint">{a.has_totp_secret ? "TOTP secret saved — auto code" : "Enter 6-digit authenticator code"}</div>
              </div>
              {!a.has_totp_secret && !results && (
                <input
                  className="input num"
                  style={{ width: 120 }}
                  inputMode="numeric"
                  maxLength={8}
                  placeholder="123456"
                  value={totps[a.id] ?? ""}
                  onChange={(e) => setTotps({ ...totps, [a.id]: e.target.value.replace(/\D/g, "") })}
                />
              )}
            </div>
          ))}
        </div>
        {needManual.length > 0 && !results && (
          <span className="hint">Tip: save TOTP secrets on accounts you want to connect with a single click next time.</span>
        )}
        {mode === "live" && !results && (
          <label className="check">
            <input type="checkbox" checked={sure} onChange={(e) => setSure(e.target.checked)} />
            <span><b>LIVE mode.</b> I understand orders placed in this terminal can be REAL orders on all connected Angel One accounts.</span>
          </label>
        )}
        {results && (
          <div className="notice" role="status">
            <b>Connection results</b>
            <div style={{ display: "grid", gap: 6, marginTop: 8 }}>
              {results.map((res) => (
                <div key={res.account_id} style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <span>{res.label ?? res.account_id}</span>
                  <span style={{ textAlign: "right" }}>
                    <b style={{ color: res.ok ? "var(--up)" : "var(--down)" }}>{res.ok ? "Connected" : "Failed"}</b>
                    {res.error && <span className="hint" style={{ display: "block", color: "var(--down)" }}>{res.error}</span>}
                  </span>
                </div>
              ))}
            </div>
          </div>
        )}
        {err && <div className="err" role="alert">{err}</div>}
      </form>
    </Modal>
  );
}

interface ConnectLinkItem {
  token: string;
  url_path: string;
  account_id: string;
  label: string;
  ucc_masked?: string;
  expires_at: number;
}

function ConnectLinksDialog({
  links,
  onClose,
  onRevoked,
}: {
  links: ConnectLinkItem[];
  onClose: () => void;
  onRevoked: (token: string) => void;
}) {
  const [busyTok, setBusyTok] = useState<string | null>(null);

  const fullUrl = (path: string) => `${window.location.origin}${path}`;

  async function copyText(text: string, msg: string) {
    try {
      await navigator.clipboard.writeText(text);
      toast(msg);
    } catch {
      toast("Could not copy — select and copy manually", "err");
    }
  }

  async function revoke(tok: string) {
    setBusyTok(tok);
    try {
      await api(`/accounts/connect-links/${encodeURIComponent(tok)}`, { method: "DELETE" });
      toast("Connect link revoked");
      onRevoked(tok);
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusyTok(null);
    }
  }

  const allText = links
    .map((l) => `${l.label} (${l.ucc_masked || "Angel One"}): ${fullUrl(l.url_path)}`)
    .join("\n");

  return (
    <Modal
      title={links.length === 1 ? `TOTP Connect Link · ${links[0].label}` : `TOTP Connect Links (${links.length})`}
      onClose={onClose}
      footer={
        <>
          {links.length > 1 && (
            <button className="btn" type="button" onClick={() => copyText(allText, "All links copied")}>
              Copy all links
            </button>
          )}
          <button className="btn primary" type="button" onClick={onClose}>Done</button>
        </>
      }
    >
      <div className="stack">
        <p className="hint" style={{ margin: 0 }}>
          Send each link directly to its account owner. They only enter their <b>6-digit Angel One TOTP</b> — no dashboard password needed. Every link is <b>single-use</b> and expires automatically.
        </p>
        {links.length === 0 ? (
          <p className="hint" style={{ margin: 0 }}>All links have been revoked.</p>
        ) : (
          <div className="stack" style={{ gap: 10 }}>
            {links.map((l) => {
              const url = fullUrl(l.url_path);
              const waText = encodeURIComponent(`Please open this link and enter your 6-digit Angel One TOTP to connect ${l.label}:\n${url}`);
              return (
                <div key={l.token} style={{ padding: "10px 12px", border: "1px solid var(--line)", borderRadius: 6, background: "var(--raised)" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 8, marginBottom: 6 }}>
                    <b>{l.label} {l.ucc_masked ? <span className="hint">({l.ucc_masked})</span> : null}</b>
                    <span className="hint">
                      expires {new Date(l.expires_at * 1000).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit" })}
                    </span>
                  </div>
                  <input
                    className="input"
                    readOnly
                    value={url}
                    onFocus={(e) => e.currentTarget.select()}
                    style={{ fontSize: 12, marginBottom: 8 }}
                  />
                  <div className="row wrap" style={{ gap: 6 }}>
                    <button className="btn primary sm" type="button" onClick={() => copyText(url, `Copied link for ${l.label}`)}>
                      Copy link
                    </button>
                    <a className="btn sm" href={`https://wa.me/?text=${waText}`} target="_blank" rel="noopener noreferrer">
                      WhatsApp
                    </a>
                    <button className="btn ghost sm" type="button" disabled={busyTok === l.token} onClick={() => revoke(l.token)}>
                      {busyTok === l.token ? "Revoking…" : "Revoke"}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </Modal>
  );
}

export function AccountsPanel() {
  const s = useSession();
  const { data, error, reload } = usePoll<AccountsResp>("/accounts", 5000);
  const [dlg, setDlg] = useState<null | { kind: "add" } | { kind: "connect_all" } | { kind: "links"; links: ConnectLinkItem[] } | { kind: "edit" | "connect" | "delete" | "disconnect"; a: Account }>(null);
  const [expandedOrdersId, setExpandedOrdersId] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const rows = data?.accounts ?? [];
  const disconnectedAngel = rows.filter((a) => !a.connected && a.broker === "angelone");
  const connectedAny = data?.connected ?? false;
  const close = () => setDlg(null);
  const done = () => { setDlg(null); reload(); };

  async function generateSingleLink(a: Account) {
    setBusy(true);
    try {
      const r = await api<ConnectLinkItem & { ok: boolean }>(`/accounts/${a.id}/connect-link`, {
        method: "POST",
        body: { ttl_minutes: 30 },
      });
      setDlg({ kind: "links", links: [r] });
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  }

  async function generateBatchLinks() {
    setBusy(true);
    try {
      const r = await api<{ ok: boolean; links: ConnectLinkItem[] }>("/accounts/connect-links", {
        method: "POST",
        body: { ttl_minutes: 30, include_totp_saved: false },
      });
      setDlg({ kind: "links", links: r.links });
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  }

  async function generateSharedLink() {
    setBusy(true);
    try {
      const r = await api<ConnectLinkItem & { ok: boolean }>("/accounts/connect-link/shared", {
        method: "POST",
        body: { ttl_minutes: 30 },
      });
      setDlg({ kind: "links", links: [r] });
    } catch (e) {
      toast((e as Error).message, "err");
    } finally {
      setBusy(false);
    }
  }

  async function run(fn: () => Promise<unknown>, ok: string) {
    setBusy(true);
    try {
      await fn();
      toast(ok);
      done();
    } catch (e) {
      toast((e as Error).message, "err");
      setDlg(null);
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="panel" style={{ marginBottom: 12 }}>
      <div className="panel-h">Trading Accounts (Angel One)</div>
      <div className="panel-b stack">
        {error && !data && <div className="notice bad">{error}</div>}
        {data && !data.readable && <div className="notice bad" role="alert">{data.problem}</div>}
        {data && !data.can_connect && <div className="notice">Sample mode uses invented data and never logs in to brokers. You can still save accounts here; to connect one, choose <b>Paper trade</b> (real prices, simulated orders) in the <b>Trading mode</b> box above.</div>}
        {data && data.can_connect && !connectedAny && rows.length > 0 && <div className="notice warn">Not connected to any account. Press Connect on one below.</div>}
        {rows.map((a) => {
          const isAngel = a.broker === "angelone";
          const showOrders = expandedOrdersId === a.id;
          return (
            <div key={a.id} className="acct" style={{ flexDirection: "column", alignItems: "stretch", gap: 8 }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
                <div className="acct-main">
                  <div className="acct-title">
                    <b>{a.label}</b>
                    <span
                      className="chip"
                      style={{
                        background: isAngel ? "rgba(37,99,235,0.12)" : "rgba(220,38,38,0.12)",
                        color: isAngel ? "#2563eb" : "#dc2626",
                        borderColor: isAngel ? "rgba(37,99,235,0.3)" : "rgba(220,38,38,0.3)",
                        fontWeight: 700,
                      }}
                    >
                      Angel One
                    </span>
                    {a.connected && <span className="chip up">Connected</span>}
                    {a.default && <span className="chip flat">Default</span>}
                    {a.source === "env" && <span className="chip flat">From .env file</span>}
                  </div>
                  <div className="acct-sub">
                    Client ID {a.ucc} · {`API Key ••••${a.token}`}
                    {" · "}{a.has_totp_secret ? "TOTP secret saved" : "type the code each time"}
                    {a.static_ip ? ` · IP ${a.static_ip}` : ""}
                  </div>
                </div>
                <div className="row wrap">
                  {a.connected && (
                    <button
                      className={`btn sm ${showOrders ? "primary" : ""}`}
                      type="button"
                      onClick={() => setExpandedOrdersId(showOrders ? null : a.id)}
                    >
                      {showOrders ? "Hide orders" : "Recent orders"}
                    </button>
                  )}
                  {a.connected
                    ? <button className="btn sm" disabled={busy} onClick={() => setDlg({ kind: "disconnect", a })}>Disconnect</button>
                    : (
                      <>
                        <button className="btn primary sm" disabled={busy || !data?.can_connect} title={!data?.can_connect ? "Choose Paper trade under Trading mode first" : undefined} onClick={() => setDlg({ kind: "connect", a })}>Connect</button>
                        {isAngel && (
                          <button className="btn sm" disabled={busy || !data?.can_connect} title="Create a single-use TOTP link to send to this user" onClick={() => generateSingleLink(a)}>TOTP link</button>
                        )}
                      </>
                    )}
                  {a.editable && <button className="btn sm" disabled={busy || a.connected} onClick={() => setDlg({ kind: "edit", a })}>Edit</button>}
                  {!a.default && rows.length > 1 && <button className="btn ghost sm" disabled={busy} onClick={() => run(() => api(`/accounts/${a.id}/default`, { method: "POST", body: {} }), "Default account changed")}>Make default</button>}
                  {a.editable && <button className="btn ghost sm" disabled={busy || a.connected} onClick={() => setDlg({ kind: "delete", a })}>Delete</button>}
                </div>
              </div>
              {a.connected && showOrders && (
                <RecentOrdersPanel
                  accountId={a.id}
                  title={`Recent orders · ${a.label}`}
                  limit={12}
                />
              )}
            </div>
          );
        })}
        {data && !rows.length && data.readable && <p className="hint">No account saved yet. Add your Angel One account to connect to your own prices and orders.</p>}
        <div className="row wrap">
          <button className="btn" disabled={!data?.readable} onClick={() => setDlg({ kind: "add" })}>+ Add an account</button>
          {data?.can_connect && disconnectedAngel.length > 1 && (
            <button className="btn primary" disabled={busy} onClick={() => setDlg({ kind: "connect_all" })}>
              ⚡ Connect all ({disconnectedAngel.length})
            </button>
          )}
          {data?.can_connect && disconnectedAngel.some((a) => !a.has_totp_secret) && (
            <button className="btn" disabled={busy} onClick={generateBatchLinks}>
              Send TOTP links ({disconnectedAngel.filter((a) => !a.has_totp_secret).length})
            </button>
          )}
          {data?.can_connect && rows.some((a) => a.broker === "angelone") && (
            <button className="btn" disabled={busy} onClick={generateSharedLink} title="Create ONE link for all users — each user enters their Client ID + TOTP">
              Shared link (All)
            </button>
          )}
          <span className="hint">You can save several Angel One accounts and connect them all at once, or send single-use TOTP links so each user connects their own account directly.</span>
        </div>
        <p className="hint">Details are saved on this computer only, encrypted with your dashboard password, and are never shown again after saving. Each account keeps its own trade journal. Switching accounts is blocked while a strategy or the Algo is running. Positions stay open at the broker when you disconnect.</p>
        {s?.mode === "live" && <div className="notice warn">LIVE mode: double-check which account you connect. Orders will be real.</div>}
      </div>

      {dlg?.kind === "add" && <AccountDialog edit={null} onClose={close} onDone={done} />}
      {dlg?.kind === "connect_all" && <ConnectAllDialog accounts={disconnectedAngel} mode={data?.mode ?? "paper"} onClose={close} onDone={done} />}
      {dlg?.kind === "links" && (
        <ConnectLinksDialog
          links={dlg.links}
          onClose={close}
          onRevoked={(tok) => setDlg((cur) => cur?.kind === "links" ? { kind: "links", links: cur.links.filter((x) => x.token !== tok) } : cur)}
        />
      )}
      {dlg?.kind === "edit" && <AccountDialog edit={dlg.a} onClose={close} onDone={done} />}
      {dlg?.kind === "connect" && <ConnectDialog a={dlg.a} mode={data?.mode ?? "paper"} onClose={close} onDone={done} />}
      {dlg?.kind === "disconnect" && (
        <Modal title={`Disconnect “${dlg.a.label}”?`} onClose={close} footer={
          <>
            <button className="btn" onClick={close}>Stay connected</button>
            <button className="btn danger solid" disabled={busy} onClick={() => run(() => disconnectBroker(dlg.a.id), "Disconnected")}>Disconnect</button>
          </>
        }>
          <p>The terminal logs out of Angel One for <b>{dlg.a.label}</b>. <b>Positions and orders stay as they are at the broker</b>; this terminal just stops watching them. It is refused while a strategy or the Algo is running.</p>
        </Modal>
      )}
      {dlg?.kind === "delete" && (
        <Modal title={`Delete “${dlg.a.label}”?`} onClose={close} footer={
          <>
            <button className="btn" onClick={close}>Keep it</button>
            <button className="btn danger solid" disabled={busy} onClick={() => run(() => api(`/accounts/${dlg.a.id}`, { method: "DELETE" }), "Account deleted")}>Delete</button>
          </>
        }>
          <p>This removes the saved token, MPIN and other details from this computer. Trades already in the journal stay.</p>
        </Modal>
      )}
    </section>
  );
}
