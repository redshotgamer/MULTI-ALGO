"""
HTTP + WebSocket API for the terminal UI.

Security model (single owner per instance, bound to localhost by default):
  * one password -> random session cookie (HttpOnly, SameSite=Strict); sessions are in memory only
  * every state-changing request must carry the custom header `X-Terminal: 1` (a cross-site page cannot send it)
  * the WebSocket checks the cookie AND that the Origin matches the Host (blocks cross-site WebSocket hijacking)
  * login attempts are rate limited; nothing secret (Kotak keys, MPIN, TOTP secret) is ever sent to the browser
"""
from __future__ import annotations

import asyncio
import hmac
import logging
import os
import re
import secrets
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from fastapi import Depends, FastAPI, HTTPException, Request, Response, WebSocket
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..clock import IST
from ..market.chain import ChainUnavailable
from ..market.charts import TIMEFRAMES
from ..rules.strategies import describe, parse, templates
from ..models import OrderError
from ..services import Services, instrument_meta, market_status, mcx_status
from ..trading.models import OrderTicket

log = logging.getLogger("web")
DIST = Path(__file__).parent / "dist"
COOKIE = "nt_session"
SESSION_TTL = 12 * 3600
KEY_RE = re.compile(r"^[a-z_]{2,10}\|[A-Za-z0-9 &.\-_]{1,40}$")
MAX_WS_KEYS = 400


# ---------------------------------------------------------------------------------- bodies
class LoginIn(BaseModel):
    password: str = Field(max_length=200)


class ConnectIn(BaseModel):
    totp: str = Field("", max_length=12)
    account_id: str = Field("", max_length=20)
    confirm_live: bool = False


class ConnectAllIn(BaseModel):
    totps: dict[str, str] = Field(default_factory=dict)
    confirm_live: bool = False


class ConnectLinkCreateIn(BaseModel):
    ttl_minutes: int = Field(30, ge=5, le=1440)


class ConnectLinksBatchIn(BaseModel):
    ttl_minutes: int = Field(30, ge=5, le=1440)
    include_totp_saved: bool = False


class ConnectLinkUseIn(BaseModel):
    totp: str = Field("", max_length=12)
    client_code: str = Field("", max_length=30)
    confirm_live: bool = False


class AccountIn(BaseModel):
    broker: Literal["kotak", "angelone"] = "kotak"
    label: str = Field("", max_length=40)
    # Kotak fields
    consumer_key: str = Field("", max_length=300)
    mobile: str = Field("", max_length=24)
    ucc: str = Field("", max_length=30)
    mpin: str = Field("", max_length=12)
    # Angel One fields
    api_key: str = Field("", max_length=300)
    client_code: str = Field("", max_length=30)
    pin: str = Field("", max_length=12)
    # Common fields
    totp_secret: str = Field("", max_length=80)
    clear_totp_secret: bool = False
    static_ip: str = Field("", max_length=64)


class NetworkIn(BaseModel):
    mode: Literal["auto", "own"]
    own_ips: str = Field("", max_length=120)


class NetworkConfirmIn(BaseModel):
    v4: bool = False
    v6: bool = False


class OrderIn(BaseModel):
    key: str = Field(max_length=80)
    side: Literal["B", "S"]
    lots: int = Field(0, ge=0, le=1000)
    qty: int = Field(0, ge=0, le=10_000_000)
    product: Literal["MIS", "NRML", "CNC"] = "MIS"
    order_type: Literal["L", "MKT", "SL", "SL-M"] = "L"
    price: float = Field(0, ge=0, le=10_000_000)
    trigger: float = Field(0, ge=0, le=10_000_000)
    validity: Literal["DAY", "IOC"] = "DAY"
    client_id: str = Field("", max_length=64)
    account_id: str = Field("", max_length=64)


class DisconnectIn(BaseModel):
    account_id: str = Field("", max_length=64)


class ModifyIn(BaseModel):
    order_type: Literal["L", "MKT", "SL", "SL-M"]
    lots: int = Field(0, ge=0, le=1000)
    qty: int = Field(0, ge=0, le=10_000_000)
    price: float = Field(0, ge=0, le=10_000_000)
    trigger: float = Field(0, ge=0, le=10_000_000)
    validity: Literal["DAY", "IOC"] = "DAY"


class ModeIn(BaseModel):
    mode: str = Field(max_length=8)
    confirm: str = Field(default="", max_length=16)


class DrawingsIn(BaseModel):
    drawings: list[dict] = Field(default_factory=list, max_length=60)


class CsvImportIn(BaseModel):
    csv: str = Field(max_length=5_000_000)


class NameIn(BaseModel):
    name: str = Field(max_length=40)


class KeyIn(BaseModel):
    key: str = Field(max_length=80)


class KeysIn(BaseModel):
    keys: list[str] | None = Field(None, max_length=200)


class OrderIdsIn(BaseModel):
    keys: list[str] = Field(max_length=MAX_WS_KEYS)


class PauseIn(BaseModel):
    paused: bool = True
    strategy_id: int | None = None


class AlgoStartIn(BaseModel):
    strategy_id: int | None = None
    confirm_live: bool = False
    account_id: str = Field("", max_length=100)


class StrategyIn(BaseModel):
    spec: dict


class BacktestIn(BaseModel):
    strategy_id: int = Field(ge=1)
    days: list[str] = Field(min_length=1, max_length=60)
    start_time: str = Field("09:10", pattern=r"^\d{2}:\d{2}$")
    cost: float = Field(0, ge=0, le=100000)


class SampleDaysIn(BaseModel):
    days: int = Field(20, ge=3, le=40)


class StartIn(BaseModel):
    confirm_live: bool = False
    account_id: str = Field("", max_length=100)


class NoteIn(BaseModel):
    body: str = Field("", max_length=2000)
    tags: list[str] = Field(default_factory=list, max_length=8)


# ------------------------------------------------------------------------------------ app
def create_app(svc: Services, password: str) -> FastAPI:
    if len(password) < 8:
        raise RuntimeError("DASHBOARD_PASSWORD must be set in .env and be at least 8 characters")
    svc.vault.unlock(password)
    app = FastAPI(title="PUNJAB AI", docs_url=None, redoc_url=None, openapi_url=None)
    sessions: dict[str, float] = {}
    fails: dict[str, list[float]] = {}
    recent_orders: dict[str, tuple[float, dict]] = {}
    order_lock = threading.Lock()
    connect_links: dict[str, dict] = {}
    link_fails: dict[str, list[float]] = {}
    link_lock = threading.Lock()

    # ------------------------------------------------------------------ security helpers
    def valid_token(tok: str | None) -> bool:
        if not tok:
            return False
        exp = sessions.get(tok)
        if exp is None:
            return False
        if exp < time.time():
            sessions.pop(tok, None)
            return False
        return True

    def auth(request: Request) -> None:
        if not valid_token(request.cookies.get(COOKIE)):
            raise HTTPException(401, "Not logged in")

    def guard(request: Request) -> None:
        auth(request)
        if request.headers.get("x-terminal") != "1":
            raise HTTPException(403, "Missing X-Terminal header")

    @app.middleware("http")
    async def headers(request: Request, call_next):
        resp = await call_next(request)
        resp.headers["X-Content-Type-Options"] = "nosniff"
        resp.headers["X-Frame-Options"] = "DENY"
        resp.headers["Referrer-Policy"] = "no-referrer"
        resp.headers["Content-Security-Policy"] = ("default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
                                                   "connect-src 'self' ws: wss:; frame-ancestors 'none'; base-uri 'none'")
        if request.url.path.startswith("/api"):
            resp.headers["Cache-Control"] = "no-store"
        return resp

    def fail(msg: str, code: int = 400) -> JSONResponse:
        return JSONResponse({"ok": False, "error": msg}, status_code=code)

    def safe(fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except OrderError as e:
            return fail(str(e))
        except HTTPException:
            raise
        except Exception as e:
            log.exception("api error")
            return fail(f"{type(e).__name__}: {str(e)[:200]}", 500)

    # ----------------------------------------------------------------------------- auth
    @app.get("/api/auth/status")
    def auth_status(request: Request):
        return {"logged_in": valid_token(request.cookies.get(COOKIE)), "mode": svc.mode}

    @app.post("/api/auth/login")
    def login(body: LoginIn, request: Request, response: Response):
        if request.headers.get("x-terminal") != "1":
            raise HTTPException(403, "Missing X-Terminal header")
        ip = request.client.host if request.client else "?"
        now = time.time()
        recent = [t for t in fails.get(ip, []) if now - t < 300]
        if len(recent) >= 5:
            return fail("Too many wrong passwords. Wait 5 minutes.", 429)
        if not hmac.compare_digest(body.password.encode(), password.encode()):
            fails[ip] = recent + [now]
            time.sleep(0.4)
            return fail("Wrong password", 401)
        fails.pop(ip, None)
        tok = secrets.token_urlsafe(32)
        sessions[tok] = now + SESSION_TTL
        response.set_cookie(COOKIE, tok, max_age=SESSION_TTL, httponly=True, samesite="strict",
                            secure=request.url.scheme == "https", path="/")
        return {"ok": True}

    @app.post("/api/auth/logout", dependencies=[Depends(guard)])
    def logout(request: Request, response: Response):
        sessions.pop(request.cookies.get(COOKIE, ""), None)
        response.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    # --------------------------------------------------------------------------- session
    def activity() -> dict:
        """What is running right now; the phone's bottom bar shows it as small badges."""
        try:
            eng = svc.algo.engine
            return {"strategies": len(svc.rules.running()), "algo": bool(eng and not eng.finished.is_set())}
        except Exception:
            return {"strategies": 0, "algo": False}

    def ip_alert() -> str | None:
        """A warning line for the top of every page when a LIVE setup would have its orders rejected for the IP."""
        if svc.mode != "live":
            return None
        try:
            st = svc.network_status()
        except Exception:
            return None
        return st["message"] if st["bad"] or st["verdict"] == "unset" else None

    _server_start_time = time.time()

    @app.get("/api/health")
    @app.get("/healthz")
    def health_check():
        return {
            "ok": True,
            "status": "healthy",
            "mode": svc.mode,
            "pid": os.getpid(),
            "uptime_s": round(time.time() - _server_start_time, 1),
            "connected": svc.connected,
            "accounts": len(svc.accounts),
        }

    @app.get("/api/logs", dependencies=[Depends(auth)])
    def read_tail_logs(lines: int = 50):
        try:
            import glob
            log_files = sorted(glob.glob("logs/terminal-*.log"))
            if not log_files:
                return {"ok": False, "reason": "no log files found"}
            with open(log_files[-1], "r", encoding="utf-8", errors="ignore") as f:
                content = f.readlines()
            return {"ok": True, "file": log_files[-1], "lines": content[-lines:]}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    @app.get("/api/session", dependencies=[Depends(auth)])
    def session_info():
        try:
            hub = svc.hub
            age = hub.age_s()
            feed = svc.feed
            lim = svc.trading.limits
            return {
                "mode": svc.mode, "needs_connect": svc.needs_connect, "connected": svc.connected,
                "my_ip": getattr(svc.session, "my_ip", None), "ip_alert": ip_alert(), "activity": activity(), "market": market_status(), "market_mcx": mcx_status(close_override=svc.cfg.mcx_close_time), "commodities": svc.commodity_cards(),
                "feed": {"connected": bool(getattr(feed, "connected", False)), "age_s": None if age is None else round(age, 1),
                         "ticks": hub.tick_count, "subscribed": len(hub.wanted())},
                "catalog_loading": svc.catalog.loading, "indices": svc.index_cards(), "account": svc.account,
                "accounts": list(svc.accounts.values()), "active_account_id": svc.active_account_id,
                "limits": {"max_lots_per_order": lim.max_lots_per_order, "max_order_value": lim.max_order_value,
                           "block_after_loss": lim.block_after_loss, "max_daily_loss": svc.cfg.risk.max_daily_loss,
                           "squareoff_buffer_pct": lim.squareoff_buffer_pct},
            }
        except Exception as e:
            import traceback
            traceback.print_exc()
            log.exception("session_info failed")
            raise HTTPException(500, detail=str(e) + "\n" + traceback.format_exc())

    @app.get("/api/mode", dependencies=[Depends(auth)])
    def mode_get():
        return {"ok": True, **svc.mode_info()}

    @app.post("/api/mode", dependencies=[Depends(guard)])
    def mode_set(body: ModeIn):
        with order_lock:
            return guarded(lambda: {"ok": True, **svc.set_mode(body.mode, body.confirm)})

    @app.post("/api/connect", dependencies=[Depends(guard)])
    def connect(body: ConnectIn):
        def go():
            svc.connect(body.totp.strip() or None, body.account_id.strip(), body.confirm_live)
            return {"ok": True}
        return guarded(go)

    @app.post("/api/connect/all", dependencies=[Depends(guard)])
    def connect_all(body: ConnectAllIn):
        return guarded(lambda: svc.connect_all(body.totps, body.confirm_live))

    # ------------------------------------------------------------------ single-use TOTP connect links
    def _prune_links(now: float) -> None:
        for tok in [t for t, rec in connect_links.items() if rec["expires_at"] <= now or rec["used"]]:
            connect_links.pop(tok, None)

    def _masked_ucc(ucc: str) -> str:
        u = (ucc or "").strip()
        return (u[:1] + "•••" + u[-2:]) if len(u) > 3 else u

    def _create_link_for_account(aid: str, ttl_minutes: int) -> dict:
        if svc.mode == "sample":
            raise RuntimeError("Sample mode has no broker accounts to connect. Switch to Paper trade first.")
        acct = svc.vault.get(aid)
        if acct.get("broker", "angelone") != "angelone":
            raise RuntimeError("Connect links are supported for Angel One accounts only.")
        if aid in svc.accounts:
            raise RuntimeError(f"'{acct.get('label', aid)}' is already connected.")
        now = time.time()
        with link_lock:
            _prune_links(now)
            for old_tok in [t for t, rec in connect_links.items() if rec["account_id"] == aid]:
                connect_links.pop(old_tok, None)
            tok = secrets.token_urlsafe(24)
            expires_at = now + ttl_minutes * 60
            rec = {
                "token": tok,
                "account_id": aid,
                "label": acct.get("label", aid),
                "ucc_masked": _masked_ucc(acct.get("client_code") or acct.get("ucc", "")),
                "broker": "angelone",
                "created_at": now,
                "expires_at": expires_at,
                "used": False,
                "attempts": 0,
            }
            connect_links[tok] = rec
            return {
                "ok": True,
                "token": tok,
                "url_path": f"/connect/{tok}",
                "account_id": aid,
                "label": rec["label"],
                "ucc_masked": rec["ucc_masked"],
                "expires_at": expires_at,
            }

    @app.get("/api/accounts/connect-links", dependencies=[Depends(auth)])
    def connect_links_list():
        now = time.time()
        with link_lock:
            _prune_links(now)
            items = [
                {
                    "token": rec["token"],
                    "url_path": f"/connect/{rec['token']}",
                    "account_id": rec["account_id"],
                    "label": rec["label"],
                    "ucc_masked": rec["ucc_masked"],
                    "expires_at": rec["expires_at"],
                }
                for rec in connect_links.values()
                if not rec["used"]
            ]
        return {"ok": True, "links": items}

    @app.post("/api/accounts/connect-links", dependencies=[Depends(guard)])
    def connect_links_batch(body: ConnectLinksBatchIn = ConnectLinksBatchIn()):
        def go():
            if svc.mode == "sample":
                raise RuntimeError("Sample mode has no broker accounts to connect. Switch to Paper trade first.")
            saved = svc.vault.public(connected_ids=list(svc.accounts.keys()))
            targets = [
                a for a in saved
                if a.get("broker", "angelone") == "angelone"
                and not a.get("connected")
                and (body.include_totp_saved or not a.get("has_totp_secret"))
            ]
            if not targets:
                raise RuntimeError("No disconnected Angel One accounts need a TOTP link right now.")
            links = [_create_link_for_account(a["id"], body.ttl_minutes) for a in targets]
            return {"ok": True, "links": links}
        return guarded(go)

    @app.post("/api/accounts/connect-link/shared", dependencies=[Depends(guard)])
    def connect_link_shared_create(body: ConnectLinkCreateIn = ConnectLinkCreateIn()):
        def go():
            if svc.mode == "sample":
                raise RuntimeError("Sample mode has no broker accounts to connect. Switch to Paper trade first.")
            saved = svc.vault.public(connected_ids=list(svc.accounts.keys()))
            if not any(a.get("broker", "angelone") == "angelone" for a in saved):
                raise RuntimeError("No saved Angel One accounts. Add an account first.")
            now = time.time()
            with link_lock:
                _prune_links(now)
                for old_tok in [t for t, rec in connect_links.items() if rec["account_id"] == "*"]:
                    connect_links.pop(old_tok, None)
                tok = secrets.token_urlsafe(24)
                expires_at = now + body.ttl_minutes * 60
                connect_links[tok] = {
                    "token": tok,
                    "account_id": "*",
                    "shared": True,
                    "label": "All Angel One Accounts (Shared Link)",
                    "ucc_masked": "",
                    "broker": "angelone",
                    "created_at": now,
                    "expires_at": expires_at,
                    "used": False,
                    "attempts": 0,
                }
                return {
                    "ok": True,
                    "shared": True,
                    "token": tok,
                    "url_path": f"/connect/{tok}",
                    "account_id": "*",
                    "label": "All Angel One Accounts (Shared Link)",
                    "ucc_masked": "Client ID + TOTP",
                    "expires_at": expires_at,
                }
        return guarded(go)

    @app.post("/api/accounts/{aid}/connect-link", dependencies=[Depends(guard)])
    def connect_link_create(aid: str, body: ConnectLinkCreateIn = ConnectLinkCreateIn()):
        return guarded(lambda: _create_link_for_account(aid, body.ttl_minutes))

    @app.delete("/api/accounts/connect-links/{token}", dependencies=[Depends(guard)])
    def connect_link_revoke(token: str):
        with link_lock:
            connect_links.pop(token, None)
        return {"ok": True}

    @app.get("/api/connect-link/{token}")
    def connect_link_info(token: str):
        now = time.time()
        with link_lock:
            rec = connect_links.get(token)
            if not rec or rec["expires_at"] <= now or rec["used"]:
                return fail("This connect link is invalid, expired, or has already been used.", 404)
            aid = rec["account_id"]
            if aid != "*" and aid in svc.accounts:
                rec["used"] = True
                return fail("This account is already connected.", 409)
            return {
                "ok": True,
                "shared": bool(rec.get("shared")),
                "account_label": rec["label"],
                "ucc_masked": rec["ucc_masked"],
                "broker": "angelone",
                "mode": svc.mode,
                "expires_at": rec["expires_at"],
            }

    @app.post("/api/connect-link/{token}")
    def connect_link_submit(token: str, body: ConnectLinkUseIn, request: Request):
        if request.headers.get("x-terminal") != "1":
            raise HTTPException(403, "Missing X-Terminal header")
        ip = request.client.host if request.client else "?"
        now = time.time()
        with link_lock:
            recent = [t for t in link_fails.get(ip, []) if now - t < 300]
            if len(recent) >= 5:
                return fail("Too many failed attempts. Wait 5 minutes and try again.", 429)
            rec = connect_links.get(token)
            if not rec or rec["expires_at"] <= now or rec["used"]:
                return fail("This connect link is invalid, expired, or has already been used.", 404)
            is_shared = bool(rec.get("shared")) or rec["account_id"] == "*"
            aid = rec["account_id"]
            label = rec["label"]

        if is_shared:
            client_code = (body.client_code or "").strip().upper()
            if not client_code:
                return fail("Enter your Angel One Client ID.")
            saved = svc.vault.public(connected_ids=list(svc.accounts.keys()))
            match = next(
                (
                    a for a in saved
                    if a.get("broker", "angelone") == "angelone"
                    and (a.get("ucc") or "").strip().upper() == client_code
                ),
                None,
            )
            if match is None:
                with link_lock:
                    link_fails[ip] = recent + [now]
                return fail("No saved Angel One account found for that Client ID.", 404)
            aid = match["id"]
            label = match.get("label", aid)
            if match.get("connected") or aid in svc.accounts:
                return fail(f"'{label}' is already connected.", 409)

        code = re.sub(r"\D", "", body.totp or "")
        if len(code) != 6:
            return fail("Enter the 6-digit authenticator code from your Angel One app.")
        if svc.mode == "live" and not body.confirm_live:
            return fail("LIVE mode: please confirm that orders on this account may be REAL.")
        try:
            svc.connect(code, account_id=aid, confirm_live=body.confirm_live)
        except Exception as exc:
            with link_lock:
                link_fails[ip] = recent + [now]
                if not is_shared and token in connect_links:
                    connect_links[token]["attempts"] += 1
                    if connect_links[token]["attempts"] >= 3:
                        connect_links.pop(token, None)
                        return fail("Too many wrong codes. This link has been disabled; ask for a new link.", 403)
            return fail(str(exc), 400)
        with link_lock:
            link_fails.pop(ip, None)
            if not is_shared and token in connect_links:
                connect_links[token]["used"] = True
        return {"ok": True, "account_label": label, "message": "Account connected! You can safely close this tab."}

    @app.post("/api/disconnect", dependencies=[Depends(guard)])
    def disconnect(body: DisconnectIn = DisconnectIn()):
        def go():
            svc.disconnect(body.account_id.strip() or None)
            return {"ok": True}
        return guarded(go)

    # ------------------------------------------------------------------------ saved accounts
    def accounts_view() -> dict:
        v = svc.vault
        conn_ids = list(svc.accounts.keys())
        return {"ok": True, "mode": svc.mode, "can_connect": svc.mode != "sample", "connected": svc.connected,
                "active": svc.account["id"] if svc.account else None, "default": v.default_id(), "readable": v.readable, "problem": v.problem,
                "accounts": v.public(connected_ids=conn_ids)}

    @app.get("/api/accounts", dependencies=[Depends(auth)])
    def accounts_list():
        return accounts_view()

    @app.post("/api/accounts", dependencies=[Depends(guard)])
    def accounts_add(body: AccountIn):
        def go():
            aid = svc.vault.add(body.model_dump())
            return {**accounts_view(), "id": aid}
        return guarded(go)

    @app.put("/api/accounts/{aid}", dependencies=[Depends(guard)])
    def accounts_update(aid: str, body: AccountIn):
        def go():
            if aid in svc.accounts or (svc.account and svc.account["id"] == aid):
                raise RuntimeError("This account is connected. Disconnect it before editing it.")
            svc.vault.update(aid, body.model_dump())
            return accounts_view()
        return guarded(go)

    @app.delete("/api/accounts/{aid}", dependencies=[Depends(guard)])
    def accounts_delete(aid: str):
        def go():
            if aid in svc.accounts or (svc.account and svc.account["id"] == aid):
                raise RuntimeError("This account is connected. Disconnect it before deleting it.")
            svc.vault.delete(aid)
            return accounts_view()
        return guarded(go)

    @app.post("/api/accounts/{aid}/default", dependencies=[Depends(guard)])
    def accounts_default(aid: str):
        return guarded(lambda: (svc.vault.set_default(aid), accounts_view())[1])

    @app.post("/api/accounts/{aid}/activate", dependencies=[Depends(guard)])
    def accounts_activate(aid: str):
        if aid in svc.accounts:
            svc.active_account_id = aid
        return {"ok": True, "active": svc.active_account_id}

    # --------------------------------------------------------------------------- static IP
    @app.get("/api/network", dependencies=[Depends(auth)])
    def network_get():
        return svc.network_status()

    @app.post("/api/network/detect", dependencies=[Depends(guard)])
    def network_detect():
        def go():
            svc.netip.detect(force=True)
            return svc.network_status()
        return guarded(go)

    @app.put("/api/network", dependencies=[Depends(guard)])
    def network_set(body: NetworkIn):
        def go():
            svc.netip.set_policy(body.mode, body.own_ips)
            return svc.network_status()
        return guarded(go)

    @app.post("/api/network/confirm", dependencies=[Depends(guard)])
    def network_confirm(body: NetworkConfirmIn):
        def go():
            svc.netip.confirm_registered(body.v4, body.v6)
            return svc.network_status()
        return guarded(go)

    # ---------------------------------------------------------------------- market data
    @app.get("/api/quotes", dependencies=[Depends(auth)])
    def quotes(keys: str = ""):
        ks = [k for k in keys.split(",") if KEY_RE.match(k)][:100]
        return {"quotes": [q.to_wire() for q in svc.hub.snapshot(ks)]}

    @app.get("/api/instrument", dependencies=[Depends(auth)])
    def instrument(key: str = ""):
        """One instrument's lot, tick and kind as the server knows it (the order ticket uses this for commodities)."""
        if not KEY_RE.match(key):
            raise HTTPException(422, "Bad key")
        i = svc.catalog.get(key)
        if i is None:
            raise HTTPException(404, "Unknown instrument")
        return {"instrument": i.to_dict()}

    # ---------------------------------------------------------------------- charts
    @app.get("/api/chart", dependencies=[Depends(auth)])
    def chart(key: str = "", tf: str = "5", limit: int = 600):
        if not KEY_RE.match(key):
            raise HTTPException(422, "Bad key")
        inst = svc.catalog.get(key)
        if inst is None:
            raise HTTPException(404, "Unknown instrument")
        if tf not in TIMEFRAMES:
            raise HTTPException(422, "Timeframe must be one of " + ", ".join(TIMEFRAMES))
        svc.charts.watch(key)
        # Historical candles are an additive chart data source. The existing quote
        # listener continues recording live ticks and remains the source of live updates.
        if svc.mode != "sample":
            sess = svc.get_valid_angel_session()
            exchange = {"nse_cm": "NSE", "nse_fo": "NFO", "bse_cm": "BSE",
                        "bse_fo": "BFO", "mcx_fo": "MCX"}.get(inst.segment)
            if sess and exchange and svc.charts.history_due(key):
                try:
                    client = getattr(sess, "client", None)
                    fetch = getattr(client, "getCandleData", None)
                    if callable(fetch):
                        end = datetime.now(IST)
                        start = end - timedelta(days=29)
                        reply = fetch({
                            "exchange": exchange,
                            "symboltoken": str(inst.token),
                            "interval": "ONE_MINUTE",
                            "fromdate": start.strftime("%Y-%m-%d %H:%M"),
                            "todate": end.strftime("%Y-%m-%d %H:%M"),
                        })
                        if isinstance(reply, dict) and reply.get("status") is True:
                            imported = svc.charts.import_history(key, reply.get("data") or [])
                            if not imported:
                                log.warning("Angel One returned no usable historical candles for %s", key)
                        else:
                            message = reply.get("message", "invalid response") if isinstance(reply, dict) else "invalid response"
                            log.warning("Angel One historical candles unavailable for %s: %s", key, str(message)[:160])
                except Exception as e:
                    log.warning("Angel One historical candle request failed for %s: %s", key, str(e)[:160])
        data = svc.charts.candles(key, tf, limit)
        q = svc.hub.get(key)
        return {"ok": True, "key": key, "inst": inst.to_dict(), "invented": svc.mode == "sample",
                "historical": svc.charts.has_history(key),
                "last": None if q is None else {"ltp": q.ltp, "prev_close": q.prev_close}, **data}

    @app.get("/api/chart/recent", dependencies=[Depends(auth)])
    def chart_recent():
        out = []
        for k in svc.charts.recent():
            i = svc.catalog.get(k)
            out.append({"key": k, "label": i.label() if i else k})
        return {"recent": out}

    @app.get("/api/chart/drawings", dependencies=[Depends(auth)])
    def chart_drawings(key: str = ""):
        if not KEY_RE.match(key):
            raise HTTPException(422, "Bad key")
        return {"drawings": svc.charts.drawings(key)}

    @app.put("/api/chart/drawings", dependencies=[Depends(guard)])
    def chart_drawings_set(key: str, body: DrawingsIn):
        if not KEY_RE.match(key):
            raise HTTPException(422, "Bad key")
        return guarded(lambda: {"ok": True, "drawings": svc.charts.set_drawings(key, body.drawings)})

    @app.get("/api/search", dependencies=[Depends(auth)])
    def search(q: str = "", limit: int = 25):
        q = q.strip()[:60]
        try:
            res = svc.catalog.search(q, max(1, min(limit, 40))) if len(q) >= 1 else []
            loading = getattr(svc.catalog, "loading", False) and not res
            return {"loading": bool(loading), "results": [i.to_dict() for i in res if i]}
        except Exception as e:
            log.warning("search error for %r: %r", q, e)
            return {"loading": False, "results": []}

    # ---------------------------------------------------------------------- watchlists
    @app.get("/api/watchlists", dependencies=[Depends(auth)])
    def watchlists():
        return {"lists": svc.store.watchlists()}

    @app.post("/api/watchlists", dependencies=[Depends(guard)])
    def wl_create(body: NameIn):
        return safe(lambda: {"ok": True, "id": svc.store.create_watchlist(body.name)})

    @app.patch("/api/watchlists/{wl_id}", dependencies=[Depends(guard)])
    def wl_rename(wl_id: int, body: NameIn):
        return safe(lambda: (svc.store.rename_watchlist(wl_id, body.name), {"ok": True})[1])

    @app.delete("/api/watchlists/{wl_id}", dependencies=[Depends(guard)])
    def wl_delete(wl_id: int):
        return safe(lambda: (svc.store.delete_watchlist(wl_id), {"ok": True})[1])

    @app.post("/api/watchlists/{wl_id}/items", dependencies=[Depends(guard)])
    def wl_add(wl_id: int, body: KeyIn):
        def go():
            inst = svc.catalog.get(body.key)
            if inst is None:
                raise OrderError("Unknown instrument - search for it again")
            svc.store.add_item(wl_id, body.key, instrument_meta(inst))
            return {"ok": True}
        try:
            return safe(go)
        except ValueError as e:
            return fail(str(e))

    @app.delete("/api/watchlists/{wl_id}/items", dependencies=[Depends(guard)])
    def wl_remove(wl_id: int, key: str):
        return safe(lambda: (svc.store.remove_item(wl_id, key), {"ok": True})[1])

    @app.put("/api/watchlists/{wl_id}/order", dependencies=[Depends(guard)])
    def wl_order(wl_id: int, body: OrderIdsIn):
        return safe(lambda: (svc.store.reorder_items(wl_id, body.keys), {"ok": True})[1])

    # ---------------------------------------------------------------------------- trading
    def view(fn):
        def go():
            if svc.gateway is None:
                return {"ok": False, "rows": [], "reason": "not_connected"}
            return fn()
        return safe(go)

    @app.get("/api/orders", dependencies=[Depends(auth)])
    def orders(account_id: str = ""):
        return safe(lambda: svc.trading.orders_view(account_id.strip() or None))

    @app.get("/api/trades", dependencies=[Depends(auth)])
    def trades(account_id: str = ""):
        return safe(lambda: svc.trading.trades_view(account_id.strip() or None))

    @app.get("/api/positions", dependencies=[Depends(auth)])
    def positions(account_id: str = ""):
        return safe(lambda: svc.trading.positions_view(account_id.strip() or None))

    @app.get("/api/funds", dependencies=[Depends(auth)])
    def funds(account_id: str = ""):
        def go():
            if not svc.gateway and not svc.gateways:
                return {"ok": False, "reason": "not_connected"}
            aid = account_id.strip() if account_id else None
            gw = svc.get_gateway(aid)
            f = gw.funds() if gw else None
            return {"ok": f is not None, "funds": f.to_dict() if f else None}
        return safe(go)

    @app.post("/api/orders", dependencies=[Depends(guard)])
    def place(body: OrderIn):
        def go():
            now = time.time()
            with order_lock:
                # Check and reserve the idempotency key while holding the same lock as
                # broker submission. Checking before the lock lets two simultaneous
                # requests both pass and place duplicate orders.
                for k in [k for k, (created, _) in recent_orders.items() if now - created > 120]:
                    recent_orders.pop(k, None)
                if body.client_id and body.client_id in recent_orders:
                    return recent_orders[body.client_id][1]
                target = body.account_id.strip() if body.account_id and body.account_id.strip() != "default" else None
                if target == "all":
                    # Broadcast the exact same validated ticket quantity to every connected account.
                    # Keep each result independent: one broker rejection must not hide successful submissions.
                    results = []
                    # Only Angel One accounts are eligible for this broadcast. This
                    # remains safe while legacy broker records may still exist.
                    aids = [aid for aid, account in svc.accounts.items() if account.get("broker") == "angelone"]
                    if not aids:
                        raise OrderError("No connected Angel One accounts. Connect at least one Angel One account first.")
                    t = OrderTicket(body.key, body.side, body.lots, body.qty, body.product, body.order_type,
                                    body.price, body.trigger, body.validity)
                    _, broadcast_qty, _ = svc.trading.validate(t)
                    for aid in aids:
                        try:
                            res = svc.trading.place(t, account_id=aid)
                            results.append({"account_id": aid, "ok": True, **res})
                        except Exception as exc:
                            results.append({"account_id": aid, "ok": False, "error": str(exc)})
                    succeeded = [r for r in results if r["ok"]]
                    failed = [r for r in results if not r["ok"]]
                    out = {"ok": bool(succeeded) and not failed, "partial": bool(succeeded) and bool(failed),
                           "results": results, "order_id": succeeded[0]["order_id"] if len(succeeded) == 1 else "",
                           "qty_per_account": broadcast_qty,
                           "accounts_succeeded": len(succeeded), "accounts_failed": len(failed)}
                else:
                    t = OrderTicket(body.key, body.side, body.lots, body.qty, body.product, body.order_type,
                                    body.price, body.trigger, body.validity)
                    res = svc.trading.place(t, account_id=target)
                    out = {"ok": True, **res}
                if body.client_id:
                    recent_orders[body.client_id] = (now, out)
                return out
        return safe(go)

    @app.put("/api/orders/{order_id}", dependencies=[Depends(guard)])
    def modify(order_id: str, body: ModifyIn):
        def go():
            with order_lock:
                svc.trading.modify(order_id, order_type=body.order_type, lots=body.lots, qty=body.qty, price=body.price,
                                   trigger=body.trigger, validity=body.validity)
            return {"ok": True}
        return safe(go)

    @app.delete("/api/orders/{order_id}", dependencies=[Depends(guard)])
    def cancel(order_id: str):
        def go():
            with order_lock:
                svc.trading.cancel(order_id)
            return {"ok": True}
        return safe(go)

    @app.post("/api/squareoff/preview", dependencies=[Depends(guard)])
    def squareoff_preview(body: KeysIn):
        return safe(lambda: {"ok": True, "orders": svc.trading.squareoff_preview(body.keys)})

    @app.post("/api/squareoff", dependencies=[Depends(guard)])
    def squareoff(body: KeysIn):
        def go():
            with order_lock:
                return {"ok": True, "results": svc.trading.squareoff(body.keys)}
        return safe(go)

    @app.post("/api/panic", dependencies=[Depends(guard)])
    def panic():
        def go():
            with order_lock:
                return {"ok": True, **svc.trading.panic()}
        return safe(go)

    # ----------------------------------------------------------------------- option chain + OI
    UND_RE = re.compile(r"^[A-Z0-9&\-]{1,20}$")
    EXP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

    def chain_call(fn, und: str = ""):
        try:
            if not svc.chain.ready:
                return {"ok": False, "underlying": und, "reason": "not_connected"}
            return fn()
        except ChainUnavailable as e:
            return {"ok": False, "underlying": und, "reason": "unavailable", "error": str(e)}
        except HTTPException:
            raise
        except Exception as e:
            log.exception("chain error")
            return {"ok": False, "underlying": und, "reason": "unavailable", "error": f"{type(e).__name__}: {str(e)[:160]}"}

    @app.get("/api/chain/underlyings", dependencies=[Depends(auth)])
    def chain_underlyings():
        return {"ok": svc.chain.ready, "underlyings": svc.chain.underlyings()}

    @app.get("/api/chain/search", dependencies=[Depends(auth)])
    def chain_search(q: str = "", limit: int = 12):
        """Find any index or F&O stock that has options, to open its chain."""
        q = q.strip()[:30]
        return chain_call(lambda: {"ok": True, "results": svc.chain.search(q, max(1, min(limit, 30))) if q else []})

    @app.get("/api/chain", dependencies=[Depends(auth)])
    def chain(underlying: str = "NIFTY", expiry: str = "", window: int = 12):
        und = underlying.strip().upper()
        if not UND_RE.match(und) or (expiry and not EXP_RE.match(expiry)):
            raise HTTPException(422, "Bad underlying or expiry")
        window = max(0, min(window, 60))
        return chain_call(lambda: {"ok": True, **svc.chain.get(und, expiry or None, window or None)}, und=und)

    @app.get("/api/chain/series", dependencies=[Depends(auth)])
    def chain_series(underlying: str, expiry: str):
        und = underlying.strip().upper()
        if not UND_RE.match(und) or not EXP_RE.match(expiry):
            raise HTTPException(422, "Bad underlying or expiry")
        return {"ok": True, "points": svc.chain.series(und, expiry)}

    @app.get("/api/chain/futures", dependencies=[Depends(auth)])
    def chain_futures(underlying: str = "NIFTY"):
        und = underlying.strip().upper()
        if not UND_RE.match(und):
            raise HTTPException(422, "Bad underlying")
        hits = svc.catalog.search(f"{und} FUT", 15) if svc.catalog else []
        futs = [h for h in hits if getattr(h, "kind", "") == "FUT" and getattr(h, "name", "") == und]
        if not futs:
            futs = [h for h in hits if getattr(h, "kind", "") == "FUT" and getattr(h, "symbol", "").startswith(und)]
        futs = sorted(futs, key=lambda f: f.expiry or date.max)
        out = []
        for f in futs:
            q = svc.hub.get(f.key) if svc.hub else None
            ltp = q.ltp if q else None
            pc = q.prev_close if q and q.prev_close else None
            out.append({
                "key": f.key,
                "symbol": f.symbol,
                "name": f.name,
                "expiry": f.expiry.isoformat() if f.expiry else None,
                "lot": f.lot,
                "tick": f.tick,
                "ltp": ltp,
                "pc": pc,
            })
        return {"ok": True, "underlying": und, "futures": out}

    # ------------------------------------------------------------------- rule strategies helpers
    def guarded(fn):
        def go():
            try:
                return fn()
            except (ValueError, RuntimeError, KeyError) as e:
                return fail(str(e).strip("'") or type(e).__name__)
        return safe(go)

    def checked(spec: dict):
        st, errs, warns = parse(spec)
        return st, errs, warns

    def strategy_row(row: dict) -> dict:
        st, errs, warns = parse(row["spec"])
        snap = svc.rules.status(row["id"])
        return {"id": row["id"], "name": row["name"], "spec": row["spec"], "valid": st is not None, "errors": errs, "warnings": warns,
                "summary": describe(st) if st else [], "state": snap, "running": row["id"] in svc.rules.running(), "updated": row["updated"]}

    # ------------------------------------------------------------------------------ algo
    @app.get("/api/algo", dependencies=[Depends(auth)])
    def algo_state():
        running_ids = svc.rules.running()
        all_strategies = [strategy_row(r) for r in svc.store.list_strategies()]
        running_strats = [s for s in all_strategies if s["id"] in running_ids]
        available_strats = [s for s in all_strategies if s["id"] not in running_ids and s["valid"]]

        total_pnl = 0.0
        realised_pnl = 0.0
        unrealised_pnl = 0.0
        for s in running_strats:
            snap = s.get("state")
            if snap and "pnl" in snap and isinstance(snap["pnl"], dict):
                total_pnl += float(snap["pnl"].get("total", 0.0) or 0.0)
                realised_pnl += float(snap["pnl"].get("realised", 0.0) or 0.0)
                unrealised_pnl += float(snap["pnl"].get("unrealised", 0.0) or 0.0)

        legacy = svc.algo.snapshot()
        return {
            "ok": True,
            "running": running_strats,
            "available": available_strats,
            "running_count": len(running_strats),
            "total_pnl": round(total_pnl, 2),
            "realised_pnl": round(realised_pnl, 2),
            "unrealised_pnl": round(unrealised_pnl, 2),
            "mode": svc.mode,
            "connected": svc.connected,
            **legacy,
        }

    @app.post("/api/algo/start", dependencies=[Depends(guard)])
    def algo_start(body: AlgoStartIn | None = None):
        def go():
            sid = body.strategy_id if body and body.strategy_id else None
            confirm_live = body.confirm_live if body else False
            account_id = body.account_id.strip() if body else ""
            if sid is not None:
                if svc.mode == "live" and not confirm_live:
                    raise RuntimeError("Live mode: confirm that this strategy may place REAL orders")
                with order_lock:
                    runner = svc.rules.start(sid, account_id=account_id)
                out = {"ok": True, "started_id": sid}
                if hasattr(runner, "runners"):
                    out["accounts_started"] = len(runner.runners)
                    out["accounts_failed"] = len(getattr(runner, "errors", {}))
                    out["errors"] = getattr(runner, "errors", {})
                return out
            # If no sid given, start first available valid strategy
            running_ids = svc.rules.running()
            for r in svc.store.list_strategies():
                if r["id"] not in running_ids:
                    st, _, _ = parse(r["spec"])
                    if st is not None:
                        if svc.mode == "live" and not confirm_live:
                            raise RuntimeError("Live mode: confirm that this strategy may place REAL orders")
                        with order_lock:
                            runner = svc.rules.start(r["id"], account_id=account_id)
                        out = {"ok": True, "started_id": r["id"]}
                        if hasattr(runner, "runners"):
                            out["accounts_started"] = len(runner.runners)
                            out["accounts_failed"] = len(getattr(runner, "errors", {}))
                            out["errors"] = getattr(runner, "errors", {})
                        return out
            # Fallback to legacy controller if no rules strategies available
            svc.algo.start()
            return {"ok": True}
        return safe(go)

    @app.post("/api/algo/pause", dependencies=[Depends(guard)])
    def algo_pause(body: PauseIn):
        def go():
            if body.strategy_id is not None:
                (svc.rules.pause if body.paused else svc.rules.resume)(body.strategy_id)
            else:
                for sid in svc.rules.running():
                    (svc.rules.pause if body.paused else svc.rules.resume)(sid)
                svc.algo.pause(body.paused)
            return {"ok": True}
        return safe(go)

    @app.post("/api/algo/kill", dependencies=[Depends(guard)])
    def algo_kill():
        def go():
            svc.rules.kill_all("Stopped from Algo dashboard")
            try:
                svc.algo.kill()
            except Exception:
                pass
            return {"ok": True}
        return safe(go)

    # ------------------------------------------------------------------- rule strategies

    @app.get("/api/strategy-templates", dependencies=[Depends(auth)])
    def strategy_templates():
        out = []
        for t in templates():
            st, _, _ = parse(t["spec"])
            out.append({**t, "spec": st.to_json()})                    # fully normalised: every field present with its default
        return {"ok": True, "templates": out}

    @app.post("/api/strategies/validate", dependencies=[Depends(guard)])
    def strategies_validate(body: StrategyIn):
        st, errs, warns = checked(body.spec)
        return {"ok": st is not None, "errors": errs, "warnings": warns, "summary": describe(st) if st else []}

    @app.get("/api/strategies", dependencies=[Depends(auth)])
    def strategies_list():
        return {
            "ok": True,
            "mode": svc.mode,
            "connected": svc.connected,
            "accounts": list(svc.accounts.values()),
            "active_account_id": svc.active_account_id,
            "strategies": [strategy_row(r) for r in svc.store.list_strategies()],
        }

    @app.get("/api/strategies/{sid}", dependencies=[Depends(auth)])
    def strategies_get(sid: int):
        row = svc.store.get_strategy(sid)
        if row is None:
            raise HTTPException(404, "No such strategy")
        return {"ok": True, "strategy": strategy_row(row)}

    @app.post("/api/strategies", dependencies=[Depends(guard)])
    def strategies_create(body: StrategyIn):
        def go():
            st, errs, warns = checked(body.spec)
            if st is None:
                return {"ok": False, "errors": errs, "warnings": warns}
            sid = svc.store.save_strategy(None, st.name, st.to_json())
            return {"ok": True, "id": sid, "warnings": warns}
        return guarded(go)

    @app.put("/api/strategies/{sid}", dependencies=[Depends(guard)])
    def strategies_update(sid: int, body: StrategyIn):
        def go():
            if sid in svc.rules.running():
                raise RuntimeError("Stop the strategy before editing it")
            st, errs, warns = checked(body.spec)
            if st is None:
                return {"ok": False, "errors": errs, "warnings": warns}
            svc.store.save_strategy(sid, st.name, st.to_json())
            return {"ok": True, "id": sid, "warnings": warns}
        return guarded(go)

    @app.delete("/api/strategies/{sid}", dependencies=[Depends(guard)])
    def strategies_delete(sid: int):
        def go():
            if sid in svc.rules.running():
                raise RuntimeError("Stop the strategy before deleting it")
            svc.store.delete_strategy(sid)
            return {"ok": True}
        return guarded(go)

    @app.get("/api/strategies/{sid}/state", dependencies=[Depends(auth)])
    def strategies_state(sid: int):
        return {"ok": True, "state": svc.rules.status(sid), "running": sid in svc.rules.running()}

    @app.post("/api/strategies/{sid}/start", dependencies=[Depends(guard)])
    def strategies_start(sid: int, body: StartIn):
        def go():
            if svc.mode == "live" and not body.confirm_live:
                raise RuntimeError("Live mode: confirm that this strategy may place REAL orders")
            with order_lock:
                runner = svc.rules.start(sid, account_id=body.account_id)
            out: dict = {"ok": True}
            if hasattr(runner, "runners"):
                out["accounts_started"] = len(runner.runners)
                out["accounts_failed"] = len(getattr(runner, "errors", {}))
                out["errors"] = getattr(runner, "errors", {})
            return out
        return guarded(go)

    @app.post("/api/strategies/{sid}/pause", dependencies=[Depends(guard)])
    def strategies_pause(sid: int, body: PauseIn):
        def go():
            (svc.rules.pause if body.paused else svc.rules.resume)(sid)
            return {"ok": True}
        return guarded(go)

    @app.post("/api/strategies/{sid}/stop", dependencies=[Depends(guard)])
    def strategies_stop(sid: int):
        def go():
            svc.rules.stop(sid)
            return {"ok": True}
        return guarded(go)

    # ------------------------------------------------------------------------------ journal
    DAY_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
    NOTE_RE = re.compile(r"^(trip:[0-9a-f]{12}|day:\d{4}-\d{2}-\d{2})$")

    @app.get("/api/journal", dependencies=[Depends(auth)])
    def journal(frm: str = "", to: str = "", tag: str = ""):
        if (frm and not DAY_RE.match(frm)) or (to and not DAY_RE.match(to)) or len(tag) > 40:
            raise HTTPException(422, "Bad filter")
        if svc.gateway is None:
            return {"ok": False, "reason": "not_connected"}
        return safe(lambda: {"ok": True, **svc.journal.report(frm or None, to or None, tag or None)})

    @app.put("/api/journal/notes/{nid}", dependencies=[Depends(guard)])
    def journal_note(nid: str, body: NoteIn):
        if not NOTE_RE.match(nid):
            raise HTTPException(422, "Bad note id")
        return safe(lambda: (svc.store.set_note(nid, body.body, body.tags), {"ok": True})[1])

    @app.post("/api/journal/demo", dependencies=[Depends(guard)])
    def journal_demo():
        return guarded(lambda: {"ok": True, "added": svc.journal.seed_demo()})

    @app.delete("/api/journal/demo", dependencies=[Depends(guard)])
    def journal_demo_clear():
        return guarded(lambda: (svc.journal.clear_demo(), {"ok": True})[1])

    # ------------------------------------------------------------------------------ back-test
    @app.get("/api/backtest/days", dependencies=[Depends(auth)])
    def bt_days():
        strategies = []
        for r in svc.store.list_strategies():
            spec, errs, _ = parse(r["spec"])
            strategies.append({"id": r["id"], "name": r["name"], "valid": spec is not None, "underlying": spec.underlying if spec else None})
        return {"ok": True, "src": svc.bt_src, "sample": svc.bt_src == "sample", "recorder": svc.recorder.status() if svc.recorder else None,
                "days": svc.history.days(svc.bt_src), "strategies": strategies, "running": svc.backtest.running()}

    @app.post("/api/backtest/sample-days", dependencies=[Depends(guard)])
    def bt_sample(body: SampleDaysIn):
        if svc.bt_src != "sample":
            raise HTTPException(400, "Invented days are only for sample mode. In paper and live mode the terminal records real days.")
        from datetime import timedelta
        from ..clock import now_ist
        from ..history import synth_day, weekdays_back
        end = now_ist().date() - timedelta(days=1)
        for d in weekdays_back(end, body.days):
            synth_day(svc.history, d)
        return {"ok": True, "days": len(svc.history.days("sample"))}

    @app.delete("/api/backtest/sample-days", dependencies=[Depends(guard)])
    def bt_sample_clear():
        if svc.bt_src != "sample":
            raise HTTPException(400, "Only for sample mode")
        svc.history.clear("sample")
        return {"ok": True}

    @app.post("/api/backtest/import-csv", dependencies=[Depends(guard)])
    def bt_import_csv(body: CsvImportIn):
        try:
            return {"ok": True, **svc.history.import_csv(svc.bt_src, body.csv)}
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    @app.post("/api/backtest/run", dependencies=[Depends(guard)])
    def bt_run(body: BacktestIn):
        if any(not DAY_RE.match(d) for d in body.days):
            raise HTTPException(422, "Bad day")
        row = svc.store.get_strategy(body.strategy_id)
        if row is None:
            raise HTTPException(404, "No such strategy")
        return guarded(lambda: {"ok": True, **svc.backtest.start(row["name"], row["spec"], svc.bt_src, body.days, body.start_time, body.cost)})

    @app.get("/api/backtest/job", dependencies=[Depends(auth)])
    def bt_job():
        return {"ok": True, "job": svc.backtest.status()}

    @app.post("/api/backtest/stop", dependencies=[Depends(guard)])
    def bt_stop():
        svc.backtest.stop()
        return {"ok": True}

    # ------------------------------------------------------------------------------ NSE public data
    @app.get("/api/nse/fii-dii", dependencies=[Depends(auth)])
    def nse_fii_dii():
        return safe(svc.nse.fii_dii)

    @app.get("/api/nse/delivery", dependencies=[Depends(auth)])
    def nse_delivery(day: str = "", q: str = ""):
        if (day and not DAY_RE.match(day)) or len(q) > 20 or not re.match(r"^[A-Za-z0-9&\- ]*$", q):
            raise HTTPException(422, "Bad request")
        return safe(svc.nse.delivery, day, q)

    @app.get("/api/nse/fo", dependencies=[Depends(auth)])
    def nse_fo(day: str = ""):
        if day and not DAY_RE.match(day):
            raise HTTPException(422, "Bad request")
        return safe(svc.nse.fo, day)

    # ------------------------------------------------------------------------------ alerts
    @app.get("/api/alerts", dependencies=[Depends(auth)])
    def alerts_status():
        return {"ok": True, **svc.alerts.status()}

    @app.post("/api/alerts/test", dependencies=[Depends(guard)])
    def alerts_test():
        return safe(svc.alerts.test)

    # -------------------------------------------------------------------------- websocket
    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        origin, host = websocket.headers.get("origin"), websocket.headers.get("host")
        if origin and urlparse(origin).netloc != host:
            await websocket.close(code=1008)
            return
        if not valid_token(websocket.cookies.get(COOKIE)):
            await websocket.close(code=1008)
            return
        await websocket.accept()
        owner = f"ws{id(websocket)}"
        subs: set[str] = set()
        seen: dict[str, int] = {}

        async def reader():
            while True:
                msg = await websocket.receive_json()
                op, keys = msg.get("op"), [k for k in (msg.get("keys") or []) if isinstance(k, str) and KEY_RE.match(k)]
                if op == "sub":
                    new = [k for k in keys if k not in subs][: max(0, MAX_WS_KEYS - len(subs))]
                    subs.update(new)
                    for k in new:
                        seen.pop(k, None)
                    svc.hub.want(owner, new)
                elif op == "unsub":
                    subs.difference_update(keys)
                    svc.hub.release(owner, keys)

        async def writer():
            while True:
                changed = svc.hub.changed_since(subs, seen)
                if changed:
                    for q in changed:
                        seen[q.key] = q.ver
                    await websocket.send_json({"t": "q", "d": [q.to_wire() for q in changed]})
                await asyncio.sleep(0.2)

        tasks = [asyncio.create_task(reader()), asyncio.create_task(writer())]
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in tasks:
                t.cancel()
            svc.hub.release_owner(owner)

    # --------------------------------------------------------------------------- frontend
    if (DIST / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}", include_in_schema=False)
    def spa(path: str):
        if path.startswith("api/") or path == "ws":
            raise HTTPException(404)
        f = (DIST / path).resolve()
        no_cache = {"Cache-Control": "no-cache, no-store, must-revalidate", "Pragma": "no-cache", "Expires": "0"}
        if path and f.is_file() and DIST.resolve() in f.parents:
            if path in ("sw.js", "manifest.webmanifest", "manifest.json", "index.html"):
                return FileResponse(f, headers=no_cache)
            return FileResponse(f)
        idx = DIST / "index.html"
        if idx.is_file():
            return FileResponse(idx, headers=no_cache)
        return HTMLResponse("<h2>Frontend not built</h2><p>Run <code>cd frontend &amp;&amp; npm install &amp;&amp; npm run build</code>.</p>",
                            status_code=503)

    return app
