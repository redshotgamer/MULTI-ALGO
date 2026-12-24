import { clearBroadcastHistory, useBroadcastHistory, useSession, useTitle } from "../lib/app";
import { RecentOrdersPanel } from "../components/RecentOrdersPanel";

export function AccountResults() {
  useTitle("Per-account results");
  const sess = useSession();
  const history = useBroadcastHistory();
  const connectedAccounts = (sess?.accounts && sess.accounts.length > 0)
    ? sess.accounts
    : (sess?.account ? [sess.account] : []);
  const succeeded = history.reduce((n, item) => n + item.results.filter((r) => r.ok).length, 0);
  const failed = history.reduce((n, item) => n + item.results.filter((r) => !r.ok).length, 0);
  return (
    <>
      <div className="page-head">
        <div><h1>Per-account results</h1><p>Submission history for manual orders sent to All Connected Accounts. Results are saved in this browser on this device.</p></div>
        {history.length > 0 && <button className="btn" onClick={() => { if (window.confirm("Clear saved broadcast results from this browser?")) clearBroadcastHistory(); }}>Clear history</button>}
      </div>
      <div className="grid3">
        <section className="panel"><div className="panel-h">Broadcasts</div><div className="panel-b"><strong className="big-num">{history.length}</strong></div></section>
        <section className="panel"><div className="panel-h">Submitted</div><div className="panel-b"><strong className="big-num up">{succeeded}</strong></div></section>
        <section className="panel"><div className="panel-h">Failed</div><div className="panel-b"><strong className={failed ? "big-num down" : "big-num"}>{failed}</strong></div></section>
      </div>
      <RecentOrdersPanel title="Recent Orders — All Connected Accounts" showAccount pollMs={4000} limit={30} />
      {connectedAccounts.length > 1 && (
        <div style={{ display: "grid", gap: 12, marginTop: 12 }}>
          {connectedAccounts.map((acc) => (
            <RecentOrdersPanel
              key={acc.id}
              accountId={acc.id}
              title={`Recent Orders · ${acc.label} (${acc.ucc})`}
              pollMs={5000}
              limit={15}
            />
          ))}
        </div>
      )}
      {history.length === 0 ? (
        <div className="empty" style={{ marginTop: 12 }}><b>No broadcast results yet</b>Choose “All Connected Accounts” in an order ticket. Each account’s submission result will appear here.</div>
      ) : (
        <div style={{ display: "grid", gap: 12, marginTop: 12 }}>
          {history.map((item) => {
            const ok = item.results.filter((r) => r.ok).length;
            const bad = item.results.length - ok;
            return (
              <section className="panel" key={item.id}>
                <div className="panel-h" style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                  <span>{item.side === "B" ? "BUY" : "SELL"} · {item.symbol} · {item.quantity} qty</span>
                  <span className="hint">{new Date(item.created_at).toLocaleString("en-IN")}</span>
                </div>
                <div className="panel-b">
                  <div className="hint" style={{ marginBottom: 10 }}>{item.order_type} · {ok} submitted · {bad} failed</div>
                  <div style={{ display: "grid", gap: 8 }}>
                    {item.results.map((result, index) => (
                      <div key={result.account_id || index} style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: 12, paddingBottom: 8, borderBottom: "1px solid var(--line)" }}>
                        <div><b>{result.account_label || result.account_id}</b>{result.order_id && <div className="hint">Order ID: {result.order_id}</div>}{result.error && <div className="hint down">{result.error}</div>}</div>
                        <b className={result.ok ? "up" : "down"}>{result.ok ? "Submitted" : "Failed"}</b>
                      </div>
                    ))}
                  </div>
                  <p className="hint" style={{ marginTop: 10 }}>Submitted means the broker accepted the order request, not that it filled. Check the broker order book before retrying any failed or uncertain submission.</p>
                </div>
              </section>
            );
          })}
        </div>
      )}
    </>
  );
}
