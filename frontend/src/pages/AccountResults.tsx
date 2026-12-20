import { useMemo, useState } from "react";
import { useSession, useTitle } from "../lib/app";
import { dash, px, shortTime } from "../lib/format";
import { usePoll } from "../lib/store";
import type { Listing, OrderRow, TradeRow } from "../lib/types";

type AccountBucket = { id: string; label: string; orders: OrderRow[]; trades: TradeRow[] };

export function AccountResults() {
  useTitle("Account Results");
  const session = useSession();
  const [tab, setTab] = useState<"orders" | "trades">("orders");
  const ordersPoll = usePoll<Listing<OrderRow>>("/orders", 3000);
  const tradesPoll = usePoll<Listing<TradeRow>>("/trades", 5000);
  const orders = ordersPoll.data?.rows ?? [];
  const trades = tradesPoll.data?.rows ?? [];

  const accounts = useMemo(() => {
    const map = new Map<string, AccountBucket>();
    for (const account of session?.accounts ?? []) {
      map.set(account.id, { id: account.id, label: account.label, orders: [], trades: [] });
    }
    if (session?.account && !map.has(session.account.id)) {
      map.set(session.account.id, { id: session.account.id, label: session.account.label, orders: [], trades: [] });
    }
    for (const order of orders) {
      const id = order.account_id || "unassigned";
      const bucket = map.get(id) ?? { id, label: order.account_label || (id === "unassigned" ? "Unassigned account" : id), orders: [], trades: [] };
      bucket.orders.push(order);
      map.set(id, bucket);
    }
    for (const trade of trades) {
      const id = trade.account_id || "unassigned";
      const bucket = map.get(id) ?? { id, label: trade.account_label || (id === "unassigned" ? "Unassigned account" : id), orders: [], trades: [] };
      bucket.trades.push(trade);
      map.set(id, bucket);
    }
    return Array.from(map.values());
  }, [session?.accounts, session?.account, orders, trades]);

  const totalOrders = accounts.reduce((sum, account) => sum + account.orders.length, 0);
  const totalTrades = accounts.reduce((sum, account) => sum + account.trades.length, 0);

  return (
    <>
      <div className="page-head">
        <div>
          <h1>Account Results</h1>
          <p>Order and trade activity separated by connected account. Data refreshes automatically from the broker order books.</p>
        </div>
      </div>
      {session?.mode === "live" && (
        <div className="notice bad" style={{ marginBottom: 12 }}>
          Live account data. “Submitted” or “Open” does not mean an order has filled. Confirm execution in the broker order book.
        </div>
      )}
      <section className="panel">
        <div className="panel-h" style={{ display: "flex", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
          <span>Per-account activity</span>
          <span className="hint">{accounts.length} account{accounts.length === 1 ? "" : "s"}</span>
        </div>
        <div className="tabs" role="tablist" aria-label="Account result type">
          <button role="tab" className="tab" aria-selected={tab === "orders"} onClick={() => setTab("orders")}>Orders <span className="count">{totalOrders}</span></button>
          <button role="tab" className="tab" aria-selected={tab === "trades"} onClick={() => setTab("trades")}>Trades <span className="count">{totalTrades}</span></button>
        </div>
        {accounts.length === 0 ? (
          <div className="empty"><b>No connected accounts</b>Connect an Angel One account in Settings to view account activity.</div>
        ) : accounts.map((account) => {
          const openCount = account.orders.filter((order) => order.open).length;
          const filledCount = account.orders.filter((order) => /complete|filled|executed/i.test(order.status)).length;
          return (
            <section key={account.id} style={{ borderBottom: "1px solid var(--border)" }}>
              <div style={{ padding: "12px 14px", display: "flex", alignItems: "center", justifyContent: "space-between", gap: 12, flexWrap: "wrap" }}>
                <div>
                  <b>{account.label}</b>
                  <div className="hint">{account.id}</div>
                </div>
                <div className="row wrap" style={{ gap: 14 }}>
                  <span className="hint">{account.orders.length} orders</span>
                  <span className="hint">{openCount} open</span>
                  <span className="hint">{filledCount} filled</span>
                  <span className="hint">{account.trades.length} trades</span>
                </div>
              </div>
              {tab === "orders" ? (
                account.orders.length ? (
                  <div className="tscroll">
                    <table className="t" style={{ minWidth: 680 }}>
                      <thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th className="num">Qty</th><th className="num">Filled</th><th>Type</th><th>Status</th><th>Order ID</th></tr></thead>
                      <tbody>{account.orders.map((order) => (
                        <tr key={order.id} className={order.status === "CANCELLED" || order.status === "REJECTED" ? "dim" : ""}>
                          <td className="muted">{shortTime(order.time)}</td><td><b>{order.label || order.symbol}</b></td>
                          <td><span className={`chip ${order.side === "B" ? "buy" : "sell"}`}>{order.side === "B" ? "Buy" : "Sell"}</span></td>
                          <td className="num">{order.qty}</td><td className="num">{order.filled}</td><td>{order.order_type}</td>
                          <td>{order.status || dash}{order.reason && <div className="hint">{order.reason}</div>}</td><td className="muted">{order.id}</td>
                        </tr>
                      ))}</tbody>
                    </table>
                  </div>
                ) : <div className="hint" style={{ padding: "8px 14px 14px" }}>No orders returned for this account.</div>
              ) : (
                account.trades.length ? (
                  <div className="tscroll">
                    <table className="t" style={{ minWidth: 600 }}>
                      <thead><tr><th>Time</th><th>Symbol</th><th>Side</th><th className="num">Qty</th><th className="num">Price</th><th>Order ID</th></tr></thead>
                      <tbody>{account.trades.map((trade, index) => (
                        <tr key={trade.trade_id || trade.order_id + index}>
                          <td className="muted">{shortTime(trade.time)}</td><td><b>{trade.label || trade.symbol}</b></td>
                          <td><span className={`chip ${trade.side === "B" ? "buy" : "sell"}`}>{trade.side === "B" ? "Buy" : "Sell"}</span></td>
                          <td className="num">{trade.qty}</td><td className="num">{px(trade.price)}</td><td className="muted">{trade.order_id}</td>
                        </tr>
                      ))}</tbody>
                    </table>
                  </div>
                ) : <div className="hint" style={{ padding: "8px 14px 14px" }}>No trades returned for this account.</div>
              )}
            </section>
          );
        })}
        {((ordersPoll.data && !ordersPoll.data.ok) || (tradesPoll.data && !tradesPoll.data.ok)) && (
          <div className="notice bad" style={{ margin: 12 }}>One or more broker activity feeds could not be read. The displayed results may be incomplete; check the broker order book.</div>
        )}
      </section>
      <p className="hint" style={{ marginTop: 10 }}>This page shows orders and trades returned by the connected broker feeds. It does not keep a separate historical log of broadcast attempts or infer fills from successful submissions.</p>
    </>
  );
}
