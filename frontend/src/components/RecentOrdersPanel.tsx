import { useMemo, useState } from "react";
import { dash, int, px, shortTime } from "../lib/format";
import { usePoll } from "../lib/store";
import type { Listing, OrderRow } from "../lib/types";

const ORDER_TYPE_LABEL: Record<string, string> = {
  L: "Limit",
  MKT: "Market",
  SL: "SL",
  "SL-M": "SL-M",
};

type StatusBucket = "ALL" | "FILLED" | "CANCELLED" | "FAILED" | "OPEN";

export function normalizeOrderStatus(o: OrderRow): {
  bucket: Exclude<StatusBucket, "ALL">;
  label: string;
  chipClass: string;
} {
  const s = (o.status || "").toUpperCase();
  if (s === "COMPLETE" || s === "FILLED" || s === "TRADED") {
    return { bucket: "FILLED", label: "FILLED", chipClass: "up" };
  }
  if (s === "CANCELLED" || s === "CANCELED") {
    return { bucket: "CANCELLED", label: "CANCELLED", chipClass: "flat" };
  }
  if (s === "REJECTED" || s === "FAILED" || s === "ERROR") {
    return { bucket: "FAILED", label: "FAILED", chipClass: "down" };
  }
  if (o.open || s === "OPEN" || s === "PENDING" || s === "TRIGGER_PENDING" || s === "AFTER MARKET ORDER REQ RECEIVED") {
    return { bucket: "OPEN", label: s === "TRIGGER_PENDING" ? "PENDING" : "OPEN", chipClass: "warn" };
  }
  return { bucket: "OPEN", label: o.status || "OPEN", chipClass: "flat" };
}

export function formatContractLabel(o: OrderRow): string {
  const raw = (o.label || o.symbol || o.key || "").trim();
  if (!raw) return dash;
  return raw.replace(/\bCE\b/i, "CALL").replace(/\bPE\b/i, "PUT");
}

function priceSummary(o: OrderRow): string {
  if (o.avg_price && o.avg_price > 0 && normalizeOrderStatus(o).bucket === "FILLED") {
    return px(o.avg_price);
  }
  if (o.order_type === "MKT") return "Market";
  if (o.order_type === "SL-M") return `Trig ${px(o.trigger)}`;
  if (o.order_type === "SL") return `${px(o.price)} / ${px(o.trigger)}`;
  return px(o.price);
}

/**
 * Compact table of recent orders for one specific account (or all accounts when accountId is omitted).
 * Shows contract (e.g. BANKNIFTY 82500 CALL), order type, qty, price, time, and FILLED / CANCELLED / FAILED badge.
 */
export function RecentOrdersList({
  rows,
  showAccount = false,
  limit = 15,
}: {
  rows: OrderRow[];
  showAccount?: boolean;
  limit?: number;
}) {
  const visible = rows.slice(0, limit);
  if (visible.length === 0) {
    return <p className="hint" style={{ margin: 0 }}>No recent orders for this filter.</p>;
  }
  return (
    <div className="tscroll">
      <table className="t">
        <thead>
          <tr>
            {showAccount && <th>Account</th>}
            <th>Contract / Order</th>
            <th>Side</th>
            <th>Type</th>
            <th className="num">Qty</th>
            <th className="num">Price</th>
            <th>Status</th>
            <th>Time</th>
          </tr>
        </thead>
        <tbody>
          {visible.map((o) => {
            const st = normalizeOrderStatus(o);
            const ot = ORDER_TYPE_LABEL[o.order_type] ?? o.order_type ?? dash;
            return (
              <tr key={`${o.account_id || "default"}-${o.id}`}>
                {showAccount && (
                  <td>
                    <b>{o.account_label || o.account_id || "Default"}</b>
                  </td>
                )}
                <td>
                  <b style={{ fontSize: 12.5 }}>{formatContractLabel(o)}</b>
                  {o.tag && o.tag !== "manual" && (
                    <span className="chip flat" style={{ marginLeft: 6, fontSize: 10 }}>{o.tag}</span>
                  )}
                  {o.reason && st.bucket === "FAILED" && (
                    <div className="hint" style={{ color: "var(--down)", fontSize: 11 }}>{o.reason}</div>
                  )}
                </td>
                <td>
                  <span className={`chip ${o.side === "B" ? "up" : "down"}`}>
                    {o.side === "B" ? "BUY" : "SELL"}
                  </span>
                </td>
                <td>
                  <span style={{ fontSize: 12 }}>{ot}</span>
                  {o.product && <span className="hint" style={{ marginLeft: 4 }}>{o.product}</span>}
                </td>
                <td className="num">
                  {o.filled > 0 && o.filled !== o.qty ? `${int(o.filled)}/${int(o.qty)}` : int(o.qty)}
                </td>
                <td className="num">{priceSummary(o)}</td>
                <td>
                  <span className={`chip ${st.chipClass}`} style={{ fontWeight: 700 }}>
                    {st.label}
                  </span>
                </td>
                <td className="hint">{o.time ? shortTime(o.time) : dash}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * Full Recent Orders panel with status filters (All / Filled / Cancelled / Failed / Open)
 * and summary counters. Used on both Settings -> Trading Accounts and Per-account Results.
 */
export function RecentOrdersPanel({
  accountId,
  title = "Recent Orders",
  showAccount = false,
  pollMs = 5000,
  limit = 20,
}: {
  accountId?: string;
  title?: string;
  showAccount?: boolean;
  pollMs?: number;
  limit?: number;
}) {
  const path = accountId ? `/orders?account_id=${encodeURIComponent(accountId)}` : "/orders";
  const { data, error } = usePoll<Listing<OrderRow>>(path, pollMs);
  const [filter, setFilter] = useState<StatusBucket>("ALL");

  const allRows = data?.rows ?? [];

  const counts = useMemo(() => {
    const c = { FILLED: 0, CANCELLED: 0, FAILED: 0, OPEN: 0 };
    for (const o of allRows) {
      c[normalizeOrderStatus(o).bucket] += 1;
    }
    return c;
  }, [allRows]);

  const filtered = useMemo(() => {
    if (filter === "ALL") return allRows;
    return allRows.filter((o) => normalizeOrderStatus(o).bucket === filter);
  }, [allRows, filter]);

  return (
    <section className="panel" style={{ marginTop: 12 }}>
      <div className="panel-h" style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: 8 }}>
        <span>{title}</span>
        <div className="row wrap" style={{ gap: 6 }}>
          <button type="button" className={`btn sm ${filter === "ALL" ? "primary" : "ghost"}`} onClick={() => setFilter("ALL")}>
            All ({allRows.length})
          </button>
          <button type="button" className={`btn sm ${filter === "FILLED" ? "primary" : "ghost"}`} onClick={() => setFilter("FILLED")}>
            Filled ({counts.FILLED})
          </button>
          <button type="button" className={`btn sm ${filter === "CANCELLED" ? "primary" : "ghost"}`} onClick={() => setFilter("CANCELLED")}>
            Cancelled ({counts.CANCELLED})
          </button>
          <button type="button" className={`btn sm ${filter === "FAILED" ? "primary" : "ghost"}`} onClick={() => setFilter("FAILED")}>
            Failed ({counts.FAILED})
          </button>
          {counts.OPEN > 0 && (
            <button type="button" className={`btn sm ${filter === "OPEN" ? "primary" : "ghost"}`} onClick={() => setFilter("OPEN")}>
              Open ({counts.OPEN})
            </button>
          )}
        </div>
      </div>
      <div className="panel-b">
        {error && !data ? (
          <div className="notice bad">{error}</div>
        ) : data && !data.ok && data.reason === "not_connected" ? (
          <p className="hint" style={{ margin: 0 }}>Connect an account to view its recent orders.</p>
        ) : allRows.length === 0 ? (
          <p className="hint" style={{ margin: 0 }}>No orders placed yet in this session.</p>
        ) : (
          <RecentOrdersList rows={filtered} showAccount={showAccount} limit={limit} />
        )}
      </div>
    </section>
  );
}
