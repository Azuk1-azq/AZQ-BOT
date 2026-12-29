import asyncio
import atexit
import gc
import bisect
import copy
import csv
import functools
import hashlib
import hmac
import io
import ipaddress
import json
import logging
import logging.handlers
import math
import os
import platform
import random
import re
import secrets
import shlex
import shutil
import signal
import threading
import time
from array import array
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Optional
from types import SimpleNamespace
from urllib.parse import quote, urlparse

import subprocess
import sys

from contextlib import contextmanager
from collections import OrderedDict
from weakref import WeakValueDictionary
from urllib.parse import parse_qs, urlsplit
import sqlite3
import tempfile
# 依存関係はデプロイ時に管理する。起動中にはインストールしない。

import discord
from PIL import Image, ImageDraw, ImageFilter, ImageFont, ImageOps

import aiohttp
from aiohttp import web
from discord import app_commands
from discord.ext import commands, tasks


TOKEN = "YOUR-TOKEN"
TOKEN = os.getenv("DISCORD_TOKEN") or TOKEN
DEV_GUILD_ID = ""
DEV_GUILD_ID = os.getenv("DEV_GUILD_ID", DEV_GUILD_ID).strip()
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DASHBOARD_URL = (os.getenv("DASHBOARD_URL") or "").strip().rstrip("/")
CLIENT_SECRET = os.getenv("DISCORD_CLIENT_SECRET") or ""
TLS_CERT = (os.getenv("TLS_CERT") or "").strip()
TLS_KEY = (os.getenv("TLS_KEY") or "").strip()
TLS_READY = bool(TLS_CERT and TLS_KEY)
WEB_URL = (os.getenv("WEB_URL") or "").strip().rstrip("/")
if WEB_URL and not re.match(r"^https?://", WEB_URL, re.I):
    WEB_URL = ("https://" if TLS_READY else "http://") + WEB_URL
WEB_READY = bool(WEB_URL)
RECAPTCHA_SITE_KEY = (os.getenv("RECAPTCHA_SITE_KEY") or "").strip()
RECAPTCHA_SECRET_KEY = (os.getenv("RECAPTCHA_SECRET_KEY") or "").strip()
RECAPTCHA_READY = bool(RECAPTCHA_SITE_KEY and RECAPTCHA_SECRET_KEY)
RECAPTCHA_VERIFY_URL = "https://www.google.com/recaptcha/api/siteverify"
VPN_LIST_URLS = [u for u in (os.getenv("VPN_LIST_URLS") or
                             "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/vpn/ipv4.txt,"
                             "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/datacenter/ipv4.txt,"
                             "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/vpn/ipv6.txt,"
                             "https://raw.githubusercontent.com/X4BNet/lists_vpn/main/output/datacenter/ipv6.txt").split(",") if u.strip()]
VPN_LIST_AUTO = os.getenv("VPN_LIST_AUTO", "1") != "0"
# IPの国とブラウザのタイムゾーンが食い違ったらVPN扱いにする(0で無効。CF_PROXY=1 のときだけ働く)
GEO_TZ_CHECK = os.getenv("GEO_TZ_CHECK", "1") != "0"
if DASHBOARD_URL and not re.match(r"^https?://", DASHBOARD_URL, re.I):
    DASHBOARD_URL = ("https://" if TLS_READY else "http://") + DASHBOARD_URL
DASH_BASE = DASHBOARD_URL or WEB_URL
OAUTH_READY = bool(DASH_BASE and CLIENT_SECRET)
DATA_DIR = os.getenv("DATA_DIR") or os.path.join(BASE_DIR, "data")
try:
    PORT = int(os.getenv("PORT", "0") or 0)
except ValueError:
    PORT = 0

BLUE, RED, GREEN, YELLOW, GRAY = 0x5865F2, 0xED4245, 0x57F287, 0xFEE75C, 0x99AAB5
SUPPORT_URL = "https://discord.gg/tAKTK9MYdc"
INVITE_RE = re.compile(r"(?:discord\.gg|discord(?:app)?\.com/invite)/[\w-]+", re.I)
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36"

LOG_FORMAT = "%(asctime)s.%(msecs)03d [%(levelname)-8s] %(name)s [%(filename)s:%(lineno)d %(funcName)s] %(message)s"
if os.name == "posix":
    os.umask(0o077)
LOG_HANDLERS = [logging.StreamHandler()]
try:
    LOG_HANDLERS.append(logging.handlers.RotatingFileHandler(
        os.path.join(os.getenv("LOG_DIR") or os.path.dirname(os.path.abspath(__file__)), "azqbot.log"),
        maxBytes=5 * 1024 * 1024, backupCount=5, encoding="utf-8"))
except OSError:
    pass
logging.basicConfig(level=logging.INFO, format=LOG_FORMAT, datefmt="%Y-%m-%d %H:%M:%S", handlers=LOG_HANDLERS)
log = logging.getLogger("azqbot")

class _PrivateLog(logging.Filter):
    def filter(self, record):
        if record.name.startswith(("discord.gateway", "discord.voice_state", "discord.player")):
            if record.levelno < logging.WARNING:
                return False
        if record.exc_info or record.name.startswith(("discord.", "aiohttp.", "asyncio")):
            kind = record.exc_info[0].__name__ if record.exc_info and record.exc_info[0] else record.levelname
            record.msg, record.args = "event=%s", (kind,)
            record.exc_info = record.exc_text = record.stack_info = None
        try:
            msg = record.getMessage()
        except (TypeError,ValueError):
            msg = "log format error"
        for val in (TOKEN, CLIENT_SECRET, RECAPTCHA_SECRET_KEY):
            if val and val in msg:
                msg = msg.replace(val, "[redacted]")
        record.msg = re.sub(r'https?://\S+', '[URL]', msg).replace('\n',' ').replace('\r',' ')[:700]
        record.args = ()
        return True

for handler in LOG_HANDLERS:
    handler.addFilter(_PrivateLog())

_locks = WeakValueDictionary()
def _lock_for(*key):
    return _locks.setdefault(key, asyncio.Lock())

_limits = defaultdict(OrderedDict)
def _admit(group, key, maximum, seconds=60):
    entries = _limits[group]
    now = time.monotonic()
    while entries and next(iter(entries.values()))[0] <= now:
        entries.popitem(last=False)
    if key not in entries:
        if len(entries) >= 12000:
            entries.popitem(last=False)  # 満杯でも新しい利用者を締め出さない(古い記録から捨てる)
        entries[key] = [now + seconds, 0]
    if entries[key][1] >= maximum:
        return False
    entries[key][1] += 1
    return True

def _member_guard(fn):
    @functools.wraps(fn)
    async def guarded(*args, **kwargs):
        obj = args[0]
        if isinstance(obj, discord.Interaction):
            gid, uid = obj.guild_id, obj.user.id
        else:
            gid, uid = obj.guild.id, obj.id
        async with _lock_for("member", gid, uid):
            return await fn(*args, **kwargs)
    return guarded


class _HideRemoteIP(logging.Filter):
    """aiohttpがエラー時に出力する接続元IPを伏せる"""

    def filter(self, record: logging.LogRecord) -> bool:
        if str(record.msg).startswith("Error handling request from"):
            record.args = ("(IPは記録しません)",)
        return True


logging.getLogger("aiohttp.server").addFilter(_HideRemoteIP())

os.makedirs(DATA_DIR, exist_ok=True)
def _single_instance_lock():
    """同じデータフォルダで BOT を2つ同時に起動しない(二重応答・設定の上書きを防ぐ)。Windowsにも対応。"""
    try:
        import fcntl
    except ImportError:
        import msvcrt
        fh = open(os.path.join(DATA_DIR, "bot.lock"), "a+b")
        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError:
            raise SystemExit("別のインスタンスが起動中です")
        return fh
    fh = open(os.path.join(DATA_DIR, "bot.lock"), "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.seek(0)
        pid = fh.read().strip()
        detail = ""
        raise SystemExit(
            "すでに別のプロセスでこのBOTが起動しています。二重起動を防ぐため終了します。\n"
            f"先に動いているプロセス: PID {pid or '不明'}" + (f"\n{detail}" if detail else "") + "\n"
            "(止め方: systemd のサービスなら systemctl stop <サービス名> / 手動起動なら kill <PID>)")
    fh.seek(0)
    fh.truncate()
    fh.write(str(os.getpid()))
    fh.flush()
    return fh
_instance_file = _single_instance_lock() if __name__ == "__main__" else None

DEFAULTS = {
    "log_channel": None,
    "welcome": {"channel": None, "style": "join", "message": "ようこそ {user} さん！ {server} へ 🎉 (あなたは {count} 人目です)",
                "image": {"enabled": False, "title": "WELCOME", "subtitle": "{server} へようこそ!", "style": "black",
                          "color": True, "show_count": True, "bg": False}},
    "leave": {"enabled": True, "channel": None, "message": ""},
    "autorole": None,
    "warn_limit": 3,
    "warn_timeout_minutes": 60,
    "warns": {},
    "automod": {
        "enabled": True,
        "spam_count": 5,
        "spam_seconds": 6,
        "dup_count": 3,
        "mention_limit": 5,
        "block_invites": True,
        "block_links": False,
        "spam_action": "auto",
        "isolate_role": None,
        "isolate_minutes": 10,
        "slow_seconds": 10,
        "slow_minutes": 10,
        "strikes_to_timeout": 3,
        "punish_minutes": 10,
        "raid_joins": 5,
        "raid_seconds": 10,
        "ng_words": [],
        "ignore_channels": [],
        "ignore_roles": [],
    },
    "kaso": {"enabled": False, "channel": None, "threshold": 20, "last_alert": 0},
    "verify": {
        "enabled": False,
        "mode": "button",
        "role": None,
        "unverified_role": None,
        "panel_channel": None,
        "panel_message": None,
        "panel_title": "✅ メンバー認証",
        "panel_text": "下のボタンを押して認証を完了すると、サーバーのチャンネルが利用できるようになります。\n荒らし・BOT対策へのご協力をお願いします。",
        "panel_button": "認証する",
        "min_account_days": 0,
        "kick_minutes": 0,
        "max_attempts": 3,
        "lockout_minutes": 10,
        "violation": "deny",
        "bot_check": False,
        "block_default_avatar": False,
        "block_rejoin": False,
        "block_cluster": False,
        "block_vpn": True,
        "block_alt_ip": True,
        "ip_hashes": {},
        "suspect_action": "hold",
        "flagged": {},
        "suspects": {},
        "pending": {},
        "stats": {"verified": 0, "failed": 0, "denied": 0, "kicked": 0},
    },
    "ticket": {
        "enabled": False,
        "category": None,
        "staff_roles": [],
        "transcript_channel": None,
        "panel_channel": None,
        "panel_message": None,
        "panel_title": "🎫 サポートチケット",
        "panel_text": "ご質問・ご相談・報告は、下のボタンからチケットを作成してください。\n専用の非公開チャンネルが作成され、スタッフが対応します。",
        "max_open": 1,
        "auto_close_hours": 0,
        "ping_staff": True,
        "dm_transcript": True,
        "counter": 0,
        "open": {},
        "blocked": [],
        "stats": {"created": 0, "closed": 0},
    },
    "rolepanel": {
        "panels": {},
    },
    "meigen": {"enabled": True},
    "sticky": {},
}


def deep_merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            deep_merge(base[k], v)
        else:
            base[k] = v
    return base


STORE_SAVE_DELAY = 1.5


def _sync_parent(path):
    if os.name == "posix":
        fd = os.open(os.path.dirname(os.path.abspath(path)), os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

async def json_dump_chunked(obj, depth=3, every=64):
    # No coroutine interleaving inside one guild snapshot.
    parts = []
    for key, data in list(obj.items()):
        parts.append(json.dumps(str(key)) + ":" + json.dumps(data,ensure_ascii=False,separators=(",",":")))
        await asyncio.sleep(0)
    return "{" + ",".join(parts) + "}"

ECO_SAVE_HIST = 60        # 保存する短期チャートの本数(メモリ上は ECO_STOCK_HIST 本のまま)
ECO_SAVE_HH_IDLE = 12     # 誰も株を持っていないサーバーで保存する5分足の本数

def _eco_slim(g: dict) -> dict:
    """保存用に、短期チャートだけを間引いたコピーを返す(元のデータ・価格・日足・所持金・保有株は変えない)"""
    mk = g.get("stocks")
    if not mk:
        return g
    held = any(isinstance(h, dict) and int(h.get("n", 0) or 0) > 0
               for u in g.get("users", {}).values() for h in (u.get("stocks") or {}).values())
    out = {}
    for sym, st in mk.items():
        row = dict(st)
        row["hist"] = (st.get("hist") or [])[-ECO_SAVE_HIST:] if held else []
        if not held:
            row["hh"] = (st.get("hh") or [])[-ECO_SAVE_HH_IDLE:]
        out[sym] = row
    return {**g, "stocks": out}

async def _write_economy(st):
    # The coroutine is shielded by the caller. Serialize exactly one guild per turn.
    tmp=st.path+".tmp"
    with open(tmp,"wb") as f:
        f.write(b"{")
        for index,(gid,data) in enumerate(list(st.data.items())):
            row=json.dumps(_eco_slim(data),ensure_ascii=False,separators=(",",":")).encode()
            f.write((b"," if index else b"")+json.dumps(gid).encode()+b":")
            await asyncio.to_thread(f.write,row)
            del row
        f.write(b"}")
        f.flush()
        await asyncio.to_thread(os.fsync,f.fileno())
    def publish():
        with st._lock:
            if os.path.exists(st.path):
                backup=st.path+".bak"
                shutil.copyfile(st.path,backup+".tmp")
                os.replace(backup+".tmp",backup)
            os.replace(tmp,st.path)
            _sync_parent(st.path)
    await asyncio.to_thread(publish)

async def _flush_store(st):
    async with st._flush_gate:
        if not st._dirty:
            return True
        st._dirty = False
        try:
            watermark = _journal_watermark() if st is globals().get("eco") else None
            if st is globals().get("eco"):
                task = asyncio.create_task(_write_economy(st))
            else:
                payload = await json_dump_chunked(st.data)
                task = asyncio.create_task(asyncio.to_thread(st._write, payload))
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                await task
                raise
            if watermark:
                _prune_journal(watermark)
            return True
        except asyncio.CancelledError:
            st._dirty = True
            raise
        except Exception:
            st._dirty = True
            log.exception("save failed")
            return False


class Store:
    def __init__(self, directory: str):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, "guilds.json")
        self.data: dict = {}
        self.existed = os.path.exists(self.path)
        self._dirty = False
        self._task: Optional[asyncio.Task] = None
        self._write_lock = threading.Lock()
        self._flush_gate = asyncio.Lock()
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    raw = json.load(f)
                for gid, cfg in raw.items():
                    self.data[gid] = deep_merge(copy.deepcopy(DEFAULTS), cfg)
            except Exception:
                log.exception("設定ファイルの読み込みに失敗しました")
                bak = self.path + ".bak"
                if os.path.exists(bak):
                    try:
                        with open(bak, encoding="utf-8") as f:
                            raw = json.load(f)
                        for gid, cfg in raw.items():
                            self.data[gid] = deep_merge(copy.deepcopy(DEFAULTS), cfg)
                        log.warning("バックアップ(%s)から設定を復旧しました", os.path.basename(bak))
                    except Exception:
                        raise RuntimeError("guilds.json とバックアップを確認してください") from None
                else:
                    raise RuntimeError("guilds.json の読み込み失敗") from None

    def get(self, guild_id: int) -> dict:
        key = str(guild_id)
        if key not in self.data:
            self.data[key] = copy.deepcopy(DEFAULTS)
        return self.data[key]

    def save(self) -> None:
        """保存の要求。短時間に何度呼ばれても、まとめて1回だけ別スレッドでファイルに書く(イベントループを止めない)。"""
        self._dirty = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self.flush()
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._flush_later())

    async def _flush_later(self) -> None:
        while self._dirty:
            await asyncio.sleep(STORE_SAVE_DELAY)
            await self.flush_async()

    def _dump(self) -> str:
        return json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))

    def _write(self, payload: str) -> None:
        with self._write_lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            # 直前の正常な内容をバックアップとして残す(ディスク故障・中断などで新ファイルが壊れたときの復旧用)
            try:
                if os.path.exists(self.path) and os.path.getsize(self.path) > 0:
                    shutil.copyfile(self.path, self.path + ".bak")
            except OSError:
                log.warning("設定のバックアップ(guilds.json.bak)を作成できませんでした")
            os.replace(tmp, self.path)
            _sync_parent(self.path)

    async def flush_async(self):
        return await _flush_store(self)

    def flush(self) -> None:
        """今すぐ同期で保存する(終了時・ループ外用)"""
        if not self._dirty:
            return
        self._dirty = False
        try:
            self._write(self._dump())
        except Exception:
            self._dirty = True
            log.exception("設定の保存に失敗しました")


store = Store(DATA_DIR)
atexit.register(store.flush)


class UserPrefs:
    """ユーザー個別の設定(サーバーをまたいで共通)。{ユーザーID: {"meigen": "allow"|"deny", "asked": 確認DMの送信時刻}}"""

    def __init__(self, directory: str):
        self.path = os.path.join(directory, "user_prefs.json")
        self.data: dict = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                log.exception("ユーザー設定の読み込みに失敗しました。空の設定で起動します。")

    def rec(self, user_id: int) -> dict:
        return self.data.setdefault(str(user_id), {})

    def save(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)


user_prefs = UserPrefs(DATA_DIR)

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


class AzqBot(commands.Bot):
    def __init__(self):
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            activity=discord.Game("/help | AZQ BOT"),
            help_command=None,
        )
        self.started_at = time.time()
        self.session: Optional[aiohttp.ClientSession] = None
        self.web_runner: Optional[web.AppRunner] = None

    async def setup_hook(self):
        self.session = aiohttp.ClientSession(headers={"User-Agent": BROWSER_UA})
        self.tree.add_command(config_group)
        self.tree.add_command(verify_group)
        self.add_view(VerifyPanelView())
        self.tree.add_command(ticket_group)
        self.tree.add_command(ticketconfig_group)
        self.add_view(TicketPanelView())
        self.add_view(TicketControlView())
        self.add_view(TicketClosedView())
        self.add_view(MeigenConsentView())
        self.tree.add_command(rolepanel_group)
        for _cfg in store.data.values():
            for _mid, _p in _cfg.get("rolepanel", {}).get("panels", {}).items():
                self.add_view(RolePanelView(_p["roles"]), message_id=int(_mid))
        srvadm_install()
        levels_install()
        economy_install()
        sticky_install()
        detail_log_install()
        self.tree.add_command(remind_group)
        if DEV_GUILD_ID.isdigit():
            guild = discord.Object(id=int(DEV_GUILD_ID))
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            log.info("スラッシュコマンドを GUILD_ID=%s に同期しました", DEV_GUILD_ID)
        else:
            await self.tree.sync()
            log.info("スラッシュコマンドをグローバル同期しました")
        if eco._dirty:
            eco.save()
        await start_web()
        kaso_watch.start()
        cleanup_trackers.start()
        verify_watch.start()
        ticket_watch.start()
        activity_save.start()
        remind_watch.start()
        self._lag_task = asyncio.create_task(loop_lag_monitor())
        # 起動時に読み込んだ大量のデータ(ユーザー・株の履歴)を、ガベージコレクションの走査対象から外す。
        # フルGCがデータ全体を舐めて数十〜数百ms止まるのを防ぐ(数が増えるほど効く)
        gc.collect()
        gc.freeze()

    async def close(self):
        t = getattr(self, "_tls_task", None)
        if t:
            t.cancel()
        if self.web_runner:
            await self.web_runner.cleanup()
        for player in list(music_players.values()):
            await music_end(player)
        for job in list(_media_jobs):
            job.cancel()
        await asyncio.gather(*list(_media_jobs), return_exceptions=True)
        for loop in list(globals().values()):
            if isinstance(loop, tasks.Loop) and loop.is_running():
                loop.cancel()
        if self.session:
            await self.session.close()
        await super().close()
        await act_flush_async()
        await reminders.flush_async()
        for st in (store, lg, levels, eco):
            if not await st.flush_async():
                log.error("終了時に保存失敗 %s", type(st).__name__)


bot = AzqBot()


async def loop_lag_monitor():
    """処理がイベントループを塞いで応答が遅れていないかを監視し、詰まったらログに警告を出す(原因調査用)"""
    await bot.wait_until_ready()
    interval = 5
    while not bot.is_closed():
        t0 = time.monotonic()
        await asyncio.sleep(interval)
        lag = time.monotonic() - t0 - interval
        if lag > 1.0:
            log.warning("イベントループが約 %.1f 秒間、詰まりました。重い処理が応答を遅らせています。", lag)


def _tls_mtime() -> float:
    return max(os.path.getmtime(TLS_CERT), os.path.getmtime(TLS_KEY))


async def tls_reload_loop(ctx) -> None:
    """証明書ファイルが更新されたら読み込み直す(Let's Encrypt は約60日ごとに更新される)。新しい接続から反映される。"""
    try:
        last = _tls_mtime()
    except OSError:
        last = 0.0
    while True:
        await asyncio.sleep(6 * 3600)
        try:
            m = _tls_mtime()
            if m != last:
                ctx.load_cert_chain(TLS_CERT, TLS_KEY)
                last = m
                log.info("TLS証明書を再読み込みしました")
        except Exception:
            log.exception("TLS証明書の再読み込みに失敗しました")


async def start_web():
    """SnapDeploy等のコンテナ環境向けヘルスチェック用の簡易HTTPサーバー"""

    async def health(_request):
        lat = bot.latency
        return web.json_response({
            "status": "ok",
            "guilds": len(bot.guilds),
            "latency_ms": None if lat != lat else round(lat * 1000),
        })

    port = PORT or (int(os.getenv("WEB_PORT") or 8080) if (DASH_BASE or WEB_READY) else 0)
    if not port:
        log.info("Webサーバーは無効です(PORT または WEB_URL を設定すると有効になります)")
        return
    @web.middleware
    async def cf_only(request, handler):
        if CF_PROXY and request.path != "/health" and not _is_cf_peer(request.remote or ""):
            log.warning("Cloudflare以外からのアクセスを拒否: path=%s", request.path)
            raise web.HTTPForbidden()
        return await handler(request)

    app = web.Application(client_max_size=6 * 1024 * 1024, middlewares=[cf_only] if CF_PROXY else [])
    app.router.add_get("/health", health)
    app.router.add_get("/eco", eco_page)
    app.router.add_get("/api/eco/{gid}", eco_api_get)
    app.router.add_post("/api/eco/{gid}", eco_api_post)
    app.router.add_post("/api/eco/{gid}/session", eco_exchange)
    if DASH_BASE:
        add_dashboard_routes(app)
    else:
        app.router.add_get("/", health)
    if WEB_READY:
        app.router.add_get("/v", web_verify_get)
        app.router.add_post("/v", web_verify_post)
    # 標準のアクセスログは接続元IPとURL内のトークンを記録するので無効にする
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    ssl_ctx = None
    if TLS_READY:
        try:
            import ssl
            ssl_ctx = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
            ssl_ctx.load_cert_chain(TLS_CERT, TLS_KEY)
        except Exception as e:
            log.error("TLS証明書を読み込めませんでした(%s)。HTTPでは起動しません。TLS_CERT / TLS_KEY のパスと権限を確認してください: %s", TLS_CERT, e)
            await runner.cleanup()
            return
    try:
        await web.TCPSite(runner, "0.0.0.0", port, ssl_context=ssl_ctx).start()
    except OSError as e:
        log.warning("Webサーバーを起動できませんでした(ポート %s: %s)。BOTは続行します。"
                    "すでに別のBOTプロセスが動いていないか確認してください。", port, e)
        await runner.cleanup()
        return
    bot.web_runner = runner
    if WEB_READY and GEO_TZ_CHECK and not CF_PROXY:
        log.info("IPの国とタイムゾーンの照合は、Cloudflare経由(CF_PROXY=1)でないため行いません(VPNリストの判定は働きます)")
    if WEB_READY:
        bot._vpn_task = asyncio.create_task(vpn_list_loop())
    if ssl_ctx:
        bot._tls_task = asyncio.create_task(tls_reload_loop(ssl_ctx))
    if WEB_READY:
        log.info("Web認証のreCAPTCHA: %s", "有効" if RECAPTCHA_READY else "無効(RECAPTCHA_SITE_KEY / RECAPTCHA_SECRET_KEY が未設定)")
    log.info("Webサーバー起動: 0.0.0.0:%s (%s / ダッシュボード: %s)", port, "HTTPS" if ssl_ctx else "HTTP",
             "有効(OAuth)" if OAUTH_READY else "無効(DISCORD_CLIENT_SECRET が未設定)" if DASH_BASE else "無効")


# Personal access never appears in a query string or in stored application state.
_eco_links = OrderedDict()
_eco_sessions = OrderedDict()

def _trim_expired(cache):
    now = time.monotonic()
    while cache and next(iter(cache.values()))[0] <= now:
        cache.popitem(last=False)

def _eco_url(gid, uid):
    if not DASH_BASE.startswith("https://"):
        return None
    _trim_expired(_eco_links)
    if len(_eco_links) >= 10000:
        return None
    code = secrets.token_urlsafe(32)
    _eco_links[code] = (time.monotonic()+300, gid, uid)
    return f"{DASH_BASE}/eco?g={gid}#join={code}"

def _same_origin(request):
    if (not DASH_BASE.startswith("https://") or request.headers.get("Origin") != str(URL(DASH_BASE).origin())
            or request.headers.get("X-Requested-With") != "azq-eco" or request.content_type != "application/json"):
        raise web.HTTPForbidden()

async def eco_exchange(request):
    _same_origin(request)
    if not _admit("exchange", _ip_key(client_ip(request)), 60):
        raise web.HTTPTooManyRequests()
    try:
        data = await request.json()
    except (ValueError,UnicodeError):
        raise web.HTTPBadRequest() from None
    if not isinstance(data, dict) or not isinstance(data.get("code"), str):
        raise web.HTTPBadRequest()
    _trim_expired(_eco_sessions)
    entry = _eco_links.get(data["code"])
    if not entry or entry[0] <= time.monotonic() or str(entry[1]) != request.match_info["gid"]:
        raise web.HTTPUnauthorized()
    _, gid, uid = entry
    g = bot.get_guild(gid)
    if not g or not g.get_member(uid) or len(_eco_sessions) >= 10000:
        raise web.HTTPForbidden()
    del _eco_links[data["code"]]
    sid = secrets.token_urlsafe(32)
    key = f"__Host-azqeco-{gid}"
    _eco_sessions.pop(request.cookies.get(key, ""), None)
    _eco_sessions[sid] = (time.monotonic()+1800, gid, uid)
    resp = web.json_response({"ok":True}, headers={"Cache-Control":"no-store"})
    resp.set_cookie(key, sid, path="/", httponly=True, secure=True, samesite="Strict", max_age=1800)
    return resp

def _eco_principal(request, g):
    _trim_expired(_eco_sessions)
    sid = request.cookies.get(f"__Host-azqeco-{g.id}", "")
    session = _eco_sessions.get(sid)
    if not session or session[1] != g.id or not g.get_member(session[2]):
        raise web.HTTPUnauthorized()
    return session[2]

def _web_budget(gid, uid, action):
    if not _admit("eco-user", (gid,uid), 100) or not _admit("eco-guild",gid,1800):
        raise web.HTTPTooManyRequests()
    if action.startswith("eco_mk_") and not _admit("market", (gid,uid), 1, max(CMD_COOLDOWN,0.3)):
        raise web.HTTPTooManyRequests(text="少し待ってください")
def _eco_ctx(request) -> str:
    """経済Web用ログの共通情報(トークン本体は秘匿のため出さない)"""
    ua = (request.headers.get("User-Agent") or "-")[:80]
    return f"ua={ua!r}"


async def eco_page(request):
    log.info("経済Web: ページ配信 g=%s %s", request.query.get("g", "-"), _eco_ctx(request))
    try:
        with open(os.path.join(BASE_DIR, "economyweb.html"), encoding="utf-8") as f:
            page = f.read()
    except OSError:
        log.error("経済Web: economyweb.html が見つかりません dir=%s", BASE_DIR)
        return web.Response(text="economyweb.html が bot.py と同じフォルダにありません。", status=404)
    return web.Response(text=page, content_type="text/html",
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})


def _eco_page_snapshot(g: discord.Guild, uid: Optional[int]) -> dict:
    eco_snap = _eco_snapshot(g)
    mk = eco_market(g.id)
    for row in eco_snap["stocks"]:
        row["hist"] = [x for x in mk.get(row["sym"], {}).get("hist", [])][-30:]
    c = eco.cfg(g.id)
    out = {"ok": True, "gid": str(g.id), "name": g.name,
           "cfg": {"symbol": c["symbol"], "name": c["name"], "debt_max": c["debt_max"],
                   "gamble_enabled": c["gamble_enabled"], "max_bet": c["max_bet"],
                   "stock_enabled": c.get("stock_enabled", True), "drop_rate": c.get("drop_rate", 0),
                   "rank_include_stocks": c.get("rank_include_stocks", True)},
           "stocks": eco_snap["stocks"], "items": eco_snap["items"], "top": eco_snap["top"],
           "me": None, "user": None}
    if uid:
        m = g.get_member(uid)
        out["user"] = m.display_name if m else None
        out["me"] = _web_me(g, uid)
        out["plus"] = _plus_state(g, uid)
    return out


async def eco_api_get(request):
    try:
        gid = int(request.match_info["gid"])
    except ValueError:
        raise web.HTTPNotFound()
    t0 = time.perf_counter()
    g = bot.get_guild(gid)
    if not g:
        log.warning("経済Web GET: サーバー不明 gid=%s %s", gid, _eco_ctx(request))
        raise web.HTTPNotFound()
    if not eco.cfg(gid).get("eco_enabled", True):
        log.info("経済Web GET: 経済機能オフ guild=%s(%s)", g.name, gid)
        raise web.HTTPForbidden(text="このサーバーでは経済機能がオフになっています。")
    if not _admit("eco-read-ip", _ip_key(client_ip(request)), 180):
        raise web.HTTPTooManyRequests()
    uid = _eco_principal(request, g)
    _web_budget(gid,uid,"read")
    try:
        snap = _eco_page_snapshot(g, uid)
    except Exception:
        log.exception("経済Web GET: スナップショット生成に失敗 guild=%s(%s) uid=%s", g.name, gid, uid)
        raise web.HTTPInternalServerError(text="内部エラーが発生しました。")
    log.info("経済Web GET: guild=%s(%s) uid=%s mode=%s stocks=%d items=%d %.1fms",
             g.name, gid, uid or "-", "user" if uid else "view",
             len(snap.get("stocks", [])), len(snap.get("items", [])), (time.perf_counter() - t0) * 1000)
    return web.json_response(snap, headers={"Cache-Control": "no-store"})


async def eco_api_post(request):
    try:
        gid = int(request.match_info["gid"])
    except ValueError:
        raise web.HTTPNotFound()
    t0 = time.perf_counter()
    g = bot.get_guild(gid)
    if not g:
        log.warning("経済Web POST: サーバー不明 gid=%s %s", gid, _eco_ctx(request))
        raise web.HTTPNotFound()
    if not eco.cfg(gid).get("eco_enabled", True):
        log.info("経済Web POST: 経済機能オフ guild=%s(%s)", g.name, gid)
        raise web.HTTPForbidden(text="このサーバーでは経済機能がオフになっています。")
    _same_origin(request)
    if not _admit("eco-write-ip", _ip_key(client_ip(request)), 300):
        raise web.HTTPTooManyRequests()
    uid = _eco_principal(request, g)
    m = g.get_member(uid)
    if not m:
        log.warning("経済Web POST: 非メンバー guild=%s(%s) uid=%s", g.name, gid, uid)
        raise web.HTTPForbidden(text="サーバーに参加していないため、操作できません。")
    d = None
    try:
        d = await request.json()
        if not isinstance(d, dict):
            raise web.HTTPBadRequest(text="入力が正しくありません")
        fn = ECO_WEB_HANDLERS.get(str(d.get("action")))
        if not fn:
            raise web.HTTPBadRequest(text="不明な操作です")
        if not g.get_member(uid):
            raise web.HTTPForbidden()
        _web_budget(g.id, uid, str(d["action"]))
        res = await fn(g, m, d)
        msg, data = res if isinstance(res, tuple) else (res, None)
        log.info("経済操作 guild=%s user=%s action=%s", g.id, uid, d["action"])
    except web.HTTPException:
        raise
    except SettingsError as e:
        log.info("経済操作拒否 guild=%s user=%s kind=%s",g.id,m.id,type(e).__name__)
        raise web.HTTPBadRequest(text=str(e))
    except SrvAdmError as e:
        log.info("経済操作拒否 guild=%s user=%s kind=%s",g.id,m.id,type(e).__name__)
        raise web.HTTPBadRequest(text=str(e))
    except (ValueError, TypeError, KeyError, AttributeError):
        log.exception("経済専用画面の操作でエラー: guild=%s user=%s action=%s payload_keys=%s", g.id, m.id,
                      (d.get("action") if isinstance(d, dict) else None), sorted(d.keys()) if isinstance(d, dict) else None)
        raise web.HTTPBadRequest(text="入力が正しくありません")
    except Exception:
        log.exception("経済専用画面の操作で予期しないエラー: %s", (d.get("action") if isinstance(d, dict) else None))
        raise web.HTTPInternalServerError(text="内部エラーが発生しました。もう一度お試しください。")
    return web.json_response({"ok": True, "msg": msg, "data": data}, headers={"Cache-Control": "no-store"})


def make_embed(title: str, desc: Optional[str] = None, color: int = BLUE) -> discord.Embed:
    return discord.Embed(title=title, description=desc, color=color, timestamp=discord.utils.utcnow())


async def send_log(guild: discord.Guild, embed: discord.Embed) -> None:
    try:
        record_log(guild.id, embed)
    except Exception:
        log.exception("管理ログの保存に失敗しました")
    channel_id = store.get(guild.id)["log_channel"]
    channel = guild.get_channel(channel_id) if channel_id else None
    if channel:
        try:
            await channel.send(embed=embed)
        except discord.HTTPException:
            pass


def hierarchy_error(interaction: discord.Interaction, target: discord.Member) -> Optional[str]:
    guild = interaction.guild
    if target.id == interaction.user.id:
        return "自分自身には実行できません。"
    if target.id == guild.me.id:
        return "BOT自身には実行できません。"
    if target.id == guild.owner_id:
        return "サーバーオーナーには実行できません。"
    if interaction.user.id != guild.owner_id and target.top_role >= interaction.user.top_role:
        return "あなたと同位以上のロールを持つメンバーには実行できません。"
    if target.top_role >= guild.me.top_role:
        return "BOTのロールより上位(または同位)のメンバーです。サーバー設定でBOTのロールを上に移動してください。"
    return rank_conflict(interaction.user, target)


async def try_dm(user: discord.abc.User, text: str) -> None:
    try:
        await user.send(text)
    except discord.HTTPException:
        pass


class AzqCheckError(app_commands.CheckFailure):
    """コマンド実行前のガード(連投制限・二重実行制限)で止めたときのエラー(メッセージをそのままユーザーに見せる)"""


# ═════════════════════════ 連投・二重実行ガード(低コア向けの負荷対策) ═════════════════════════
# 連投しても、コマンド本体は一切実行せず「残り秒数」だけを返す。処理はガード側だけで完結するため負荷がほぼゼロ。
# ・全コマンド共通: 1人あたりコマンドごとに CMD_COOLDOWN 秒の間隔(既定3秒)
# ・重めのコマンド(/rank /ranking /kaso /ping など): 同じサーバーで同時に1つだけ実行

CMD_COOLDOWN = max(0.0, float(os.getenv("CMD_COOLDOWN") or 3))
_cmd_cd: dict = {}          # {(ギルドID, ユーザーID, コマンド名): 再実行できる時刻(monotonic)}
_inflight: dict = {}        # {(サーバーID, コマンド名): 実行中フラグ}


def one_at_a_time(cmd_name: str):
    """同じサーバーで同じコマンドを同時に1つしか実行しない。前の処理が残っているときは待つように案内して中断する。"""
    def deco(fn):
        @functools.wraps(fn)
        async def wrapper(interaction: discord.Interaction, *args, **kwargs):
            key = (interaction.guild_id or 0, cmd_name)
            if _inflight.get(key):
                raise AzqCheckError(f"⏳ 前の `/{cmd_name}` がまだ処理中です。完了してからもう一度お試しください。")
            _inflight[key] = True
            try:
                return await fn(interaction, *args, **kwargs)
            finally:
                _inflight.pop(key, None)
        return wrapper
    return deco


def _spam_guard_check(interaction: discord.Interaction) -> None:
    """全スラッシュコマンド共通の連投ガード。コマンド本体を実行する前に判定し、残り秒数を返して中断する。"""
    if CMD_COOLDOWN <= 0:
        return
    cmd = interaction.command
    # 自動補完(autocomplete)は弾かない
    if cmd is None or interaction.type is discord.InteractionType.autocomplete:
        return
    root = getattr(cmd, "root_parent", None) or cmd
    name = getattr(root, "name", str(root))
    key = (interaction.guild_id or 0, interaction.user.id, name)
    if name == "market" and getattr(cmd, "name", "") in ("bid","buy","auction","sell","cancel"):
        if not _admit("market", (interaction.guild_id, interaction.user.id), 1, max(CMD_COOLDOWN,0.3)):
            raise AzqCheckError("少し待ってから再度操作してください。")
    now = time.monotonic()
    nxt = _cmd_cd.get(key, 0)
    if nxt > now:
        wait = math.ceil(nxt - now)
        raise AzqCheckError(f"⏳ 連投を防ぐため、あと **{wait}秒** 待ってから実行してください。(`/{name}`)")
    _cmd_cd[key] = now + CMD_COOLDOWN

def _cmd_ctx(interaction):
    command = getattr(interaction.command, "qualified_name", "-")
    return f"guild={interaction.guild_id} user={interaction.user.id} cmd=/{command} ref={interaction.id}"


@bot.event
async def on_app_command_completion(interaction: discord.Interaction, command):
    log.info("コマンド実行: %s", _cmd_ctx(interaction))


@bot.tree.error
async def on_app_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    log.warning("command failed %s kind=%s", _cmd_ctx(interaction), type(error).__name__)
    if isinstance(error, RankError):
        msg = str(error)
    elif isinstance(error, AzqCheckError):
        msg = str(error)
    elif isinstance(error, app_commands.MissingPermissions):
        msg = "❌ このコマンドを実行する権限がありません。"
    elif isinstance(error, app_commands.BotMissingPermissions):
        msg = "❌ BOTに必要な権限が不足しています: " + ", ".join(error.missing_permissions)
    elif isinstance(error, app_commands.CommandOnCooldown):
        msg = f"⏳ {error.retry_after:.0f}秒後にもう一度お試しください。"
    elif isinstance(error, app_commands.NoPrivateMessage):
        msg = "❌ このコマンドはサーバー内でのみ使えます。"
    elif isinstance(error, app_commands.CommandInvokeError) and isinstance(error.original, discord.Forbidden):
        msg = "❌ BOTの権限が不足しています。(ロールの順位・チャンネル権限を確認してください)"
    elif isinstance(error, app_commands.CheckFailure):
        msg = "❌ このコマンドは実行できません。"
    else:
        msg = "⚠️ エラーが発生しました。しばらくしてからもう一度お試しください。"
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)

recent_msgs = defaultdict(lambda: deque(maxlen=30))
recent_dups = defaultdict(lambda: deque(maxlen=10))
strikes = defaultdict(deque)
join_times = defaultdict(deque)
last_raid_alert = {}


# ───────────────────────── 招待リンク/URLの回避対策 ─────────────────────────
import unicodedata

_ZW_RE = re.compile("[­͏؜ᅟᅠ឴឵᠋-᠎​-‏‪-‮⁠-⁯ㅤ︀-️﻿ﾠ]")
_FOLD = str.maketrans({
    # 似た文字(キリル/ギリシャ等)
    "а": "a", "е": "e", "о": "o", "с": "c", "р": "p", "і": "i", "ѕ": "s", "ԁ": "d", "ɡ": "g", "ց": "g", "ɑ": "a",
    "ο": "o", "ι": "i", "ν": "v", "ԛ": "q", "һ": "h", "ɩ": "i", "ӏ": "i",
    # 数字・記号の置き換え(l33t)
    "0": "o", "1": "i", "3": "e", "4": "a", "5": "s", "7": "t", "@": "a", "$": "s", "!": "i", "|": "i",
    # 点・スラッシュの亜種
    "。": ".", "｡": ".", "・": ".", "·": ".", "•": ".", "․": ".", "‧": ".", "﹒": ".", "∙": ".", "⋅": ".",
    "⁄": "/", "∕": "/", "⧸": "/", "╱": "/", "＼": "\\", "\\": "/", "〳": "/", "丿": "/",
})
_S = r"[^a-z0-9/]{0,3}"          # 文字の間に挟まれた飾り(空白・記号・♡など最大3文字)


def _spaced(word: str) -> str:
    return _S.join(re.escape(c) for c in word)


_DISCORD = _spaced("discord")
_INVITE_PATTERNS = re.compile("|".join([
    rf"(?<![a-z0-9])(?:\.{_S}g{_S}g|g{_S}g{_S}\.){_S}/{_S}[a-z0-9]",                        # .gg/xxx  gg./xxx  . g g /xxx
    rf"{_DISCORD}(?:{_S}app)?{_S}(?:gg|me|li){_S}/",                                            # discord.gg/ discordgg/ d i s c o r d . g g /
    rf"{_DISCORD}(?:{_S}app)?{_S}com{_S}/{_S}invite",                                           # discord.com/invite
    rf"(?<![a-z0-9])(?:dsc|invite){_S}gg{_S}/",                                                  # dsc.gg/ invite.gg/
    rf"(?<![a-z0-9]){_spaced('discord')}{_S}\.{_S}gift",                                         # discord.gift
]))
_LINK_PATTERNS = re.compile("|".join([
    r"[^\s]{0,6}ps?\s*:\s*/\s*/",                                                                # https:// ttps:// ♡ps:// hxxp:// h**ps://
    r"(?<![a-z0-9])www\s*\.\s*[a-z0-9-]{2,}",                                                    # www.example
    r"[a-z0-9-]{2,}\s*(?:\.|\(\.\)|\[\.\]|\{\.\}|\bdot\b)\s*(?:com|net|org|io|gg|xyz|jp|me|co|info|app|dev|li|ru|cc|tk|gift)\b",
]))


def normalize_text(text: str) -> str:
    """ゼロ幅文字・全角・装飾・似た文字・数字置換をならして、リンク判定用の文字列にする"""
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(ch for ch in t if not unicodedata.combining(ch))
    t = _ZW_RE.sub("", t).lower()
    t = re.sub(r"[\s(\[{]*\bdot\b[\s)\]}]*", ".", t)
    return t.translate(_FOLD)


def has_invite(text: str) -> bool:
    if not text:
        return False
    if INVITE_RE.search(text):
        return True
    t = normalize_text(text)
    if _INVITE_PATTERNS.search(t):
        return True
    # 文字の間を完全に詰めたもの(例: d i s c o r d . g g / x)も確認
    packed = re.sub(r"[^a-z0-9/.]", "", t)
    return bool(re.search(r"discord(?:app)?\.?(?:gg|me|li)/|discord(?:app)?\.com/invite|(?<![a-z0-9])(?:dsc|invite)\.?gg/", packed))


def has_link(text: str) -> bool:
    if not text:
        return False
    return bool(_LINK_PATTERNS.search(normalize_text(text)))


slowed: dict = {}          # (guild_id, user_id) -> [解除時刻, 最後の投稿時刻]
_slow_note: dict = {}


async def isolate_member(member: discord.Member, am: dict) -> bool:
    """隔離ロールを一定時間付ける(期限は temp_role_watch が自動で外す)。付けられたらTrue"""
    role = member.guild.get_role(am.get("isolate_role") or 0)
    if lg is None or not _safe_auto(member.guild,role):
        return False
    async with _lock_for("role",member.guild.id,member.id,role.id):
        existing = lg.get(member.guild.id)["temp_roles"]
        if len(existing)>=5000 and not any(t["r"]==role.id and t["u"]==member.id for t in existing):
            return False
        try:
            await member.add_roles(role, reason="[AZQ BOT AutoMod] 連投による隔離")
        except discord.HTTPException:
            log.warning("隔離ロールを付与できません(BOTのロール位置/権限を確認) guild=%s", member.guild.id)
            return False
        c = lg.get(member.guild.id)
        c["temp_roles"] = [t for t in c["temp_roles"] if not (t["u"] == member.id and t["r"] == role.id)]
        c["temp_roles"].append({"u": member.id, "r": role.id, "exp": time.time() + am["isolate_minutes"] * 60, "by": member.guild.me.id})
        lg.save()
    return True



async def punish(message: discord.Message, reason: str, heavy: bool = False, extra: Optional[list] = None, spam: bool = False):
    guild, member = message.guild, message.author
    am = store.get(guild.id)["automod"]

    targets = [m for m in (extra or []) if m.channel.id == message.channel.id] or [message]
    try:
        if len(targets) > 1:
            await message.channel.delete_messages(targets)
        else:
            await message.delete()
    except discord.HTTPException:
        pass

    now = time.time()
    key = (guild.id, member.id)
    dq = strikes[key]
    dq.append(now)
    while dq and now - dq[0] > 300:
        dq.popleft()

    timed_out = False
    spam_note = ""
    if spam:
        # 連投した本人にだけ: 隔離ロール or 個人低速モード(他のメンバー・チャンネルには影響しない)
        act = am.get("spam_action", "auto")
        if act == "auto":
            act = "role" if am.get("isolate_role") else "slow"
        if act == "role" and await isolate_member(member, am):
            spam_note = f"\n🚧 {am['isolate_minutes']}分間 隔離しました。"
        elif act in ("role", "slow"):
            slowed[key] = [now + am["slow_minutes"] * 60, now]
            spam_note = f"\n🐢 {am['slow_minutes']}分間、{am['slow_seconds']}秒に1回しか投稿できません。"
            if act == "role":
                spam_note += "(隔離ロール未設定/付与失敗のため低速に切替)"
        else:
            heavy = True
    if (heavy and not (spam and spam_note)) or (not spam and len(dq) >= am["strikes_to_timeout"]):
        try:
            await member.timeout(timedelta(minutes=am["punish_minutes"]), reason=f"[AZQ BOT AutoMod] {reason}")
            timed_out = True
            dq.clear()
        except discord.HTTPException:
            pass

    note = f"{member.mention} ⚠️ **{reason}** を検知したためメッセージを削除しました。"
    if timed_out:
        note += f"\n🔇 {am['punish_minutes']}分間タイムアウトしました。"
    note += spam_note
    try:
        await message.channel.send(note, delete_after=8)
    except discord.HTTPException:
        pass

    e = make_embed("🛡️ AutoMod 発動", color=RED)
    e.add_field(name="ユーザー", value=f"{member} (`{member.id}`)")
    e.add_field(name="チャンネル", value=message.channel.mention)
    e.add_field(name="理由", value=reason)
    e.add_field(name="処置", value=("削除 + タイムアウト" if timed_out else
                                  ("削除 + " + spam_note.strip().split("。")[0].lstrip("🚧🐢 ") if spam_note else f"削除 (警告 {len(dq)}/{am['strikes_to_timeout']})")))
    if message.content:
        e.add_field(name="内容", value=message.content[:500], inline=False)
    await send_log(guild, e)


@bot.event
async def on_message(message: discord.Message):
    if message.guild and not message.author.bot and isinstance(message.channel, discord.TextChannel):
        record_activity(message.guild.id, message.channel.id, message.author.id, message.created_at.timestamp())
    if message.author.bot or not message.guild or not isinstance(message.author, discord.Member):
        return
    am = store.get(message.guild.id)["automod"]
    if not am["enabled"]:
        return
    member = message.author
    perms = member.guild_permissions
    if perms.administrator or perms.manage_messages:
        return
    if message.channel.id in am["ignore_channels"] or any(r.id in am["ignore_roles"] for r in member.roles):
        return

    content = message.content
    lowered = content.lower()
    key = (message.guild.id, member.id)
    now = time.time()

    sl = slowed.get(key)
    if sl:
        if now > sl[0]:
            slowed.pop(key, None)
        elif now - sl[1] < am["slow_seconds"]:
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            if now - _slow_note.get(key, 0) > 15:
                _slow_note[key] = now
                try:
                    await message.channel.send(f"{member.mention} 🐢 低速モード中です。{am['slow_seconds']}秒に1回だけ投稿できます。", delete_after=5)
                except discord.HTTPException:
                    pass
            return
        else:
            sl[1] = now

    for word in am["ng_words"]:
        if word and (word.lower() in lowered or word.lower() in normalize_text(content)):
            return await punish(message, "NGワード")
    if am["block_invites"] and (has_invite(content) or any(has_invite(getattr(em, "url", None) or "") or has_invite(em.description or "") for em in message.embeds)):
        return await punish(message, "招待リンクの投稿(回避表記を含む)")
    if am.get("block_links") and has_link(content):
        return await punish(message, "リンクの投稿")
    # 重複メンションは1つとして数え、@everyone / @here もカウントする(同一ユーザーへの連続メンションで誤検知しない)
    mention_total = (len({m.id for m in message.mentions}) + len({r.id for r in message.role_mentions})
                     + (1 if message.mention_everyone else 0))
    if mention_total >= am["mention_limit"]:
        return await punish(message, "メンション過多", heavy=True)

    dq = recent_msgs[key]
    dq.append((now, message))
    while dq and now - dq[0][0] > am["spam_seconds"]:
        dq.popleft()
    if len(dq) >= am["spam_count"]:
        msgs = [m for _, m in dq]
        dq.clear()
        return await punish(message, "連投(スパム)", heavy=True, extra=msgs, spam=True)

    if content:
        dd = recent_dups[key]
        dd.append((now, content))
        if sum(1 for t, c in dd if c == content and now - t <= 30) >= am["dup_count"]:
            dd.clear()
            return await punish(message, "同一メッセージの連続投稿", spam=True)


async def apply_autorole(member: discord.Member) -> None:
    cfg = store.get(member.guild.id)
    role = member.guild.get_role(cfg["autorole"]) if cfg["autorole"] else None
    if _safe_auto(member.guild, role):
        try:
            await member.add_roles(role, reason="AZQ BOT 自動ロール")
        except discord.HTTPException:
            pass


def welcome_channel(guild: discord.Guild) -> Optional[discord.TextChannel]:
    """ようこそメッセージの送信先。設定されていれば、そのチャンネル。未設定(または削除済み)のときは、
    名前に welcome(または「ようこそ」)を含むテキストチャンネルを自動で探す(BOTが送信できるもののみ・名前が welcome ちょうどのものを優先)"""
    wc = store.get(guild.id)["welcome"]
    ch = guild.get_channel(wc["channel"]) if wc["channel"] else None
    if ch:
        return ch
    me = guild.me
    cands = [c for c in guild.text_channels if "welcome" in c.name.lower() or "ようこそ" in c.name]
    if me is not None:
        cands = [c for c in cands if c.permissions_for(me).view_channel and c.permissions_for(me).send_messages]
    cands.sort(key=lambda c: (c.name.lower() != "welcome", c.position))
    return cands[0] if cands else None


async def send_welcome(member: discord.Member, test: bool = False) -> tuple:
    """ウェルカムメッセージ(画像つき)を送る。失敗した理由を文字列で返す(成功なら None)。戻り値: (送れたか, 理由・補足)。送れなかった理由はログにも残す"""
    guild = member.guild
    wc = store.get(guild.id)["welcome"]
    ch = welcome_channel(guild)
    if not ch:
        return False, "送信先チャンネルが設定されていません(または削除されています)。名前に welcome を含むチャンネルも見つかりませんでした。"
    p = ch.permissions_for(guild.me)
    if not (p.view_channel and p.send_messages):
        log.warning("ウェルカムを送れません: BOTに #%s での「チャンネルを見る・メッセージを送信」権限がありません guild=%s", ch.name, guild.id)
        return False, f"BOTが #{ch.name} で「チャンネルを見る・メッセージを送信」を行えません。"
    style = wc.get("style", "join")
    im, file, note = wc.get("image") or {}, None, ""
    if im.get("enabled"):
        if not p.attach_files:
            log.warning("ウェルカム画像を付けられません: BOTに #%s での「ファイルを添付」権限がありません guild=%s", ch.name, guild.id)
            note = f"画像は付けられませんでした。BOTに #{ch.name} での「ファイルを添付」権限がありません。"
        else:
            try:
                file = await make_welcome_file(member, im)
            except Exception as e:
                log.exception("ウェルカム画像の生成に失敗しました。文章だけ送ります。")
                note = f"画像を作れなかったので文章だけ送りました({type(e).__name__})。BOTのログを確認してください。"
    use_embed = p.embed_links
    if not use_embed:
        note = (note + " " if note else "") + f"BOTに #{ch.name} での「埋め込みリンク」権限がないため、通常のメッセージで送りました。"
    prefix = "🧪 **テスト送信**(メンバーが参加したときは、この内容が送られます)\n" if test else ""
    try:
        if use_embed and style == "join":
            joined = (member.joined_at or discord.utils.utcnow()).astimezone(JST).strftime("%Y-%m-%d %H:%M:%S")
            e = discord.Embed(title=f"【+】ようこそ{guild.name}へ！"[:256],
                              description=f"{member.mention} さんがサーバーに参加しました！\n\n（参加日時: {joined}）",
                              color=GREEN)
            e.set_thumbnail(url=member.display_avatar.url)
            if file:
                e.set_image(url="attachment://welcome.png")
            await ch.send(prefix.strip() or None, embed=e, file=file or discord.utils.MISSING,
                          allowed_mentions=discord.AllowedMentions.none())
        else:
            text = (wc["message"].replace("{user}", member.mention)
                    .replace("{server}", guild.name).replace("{count}", str(guild.member_count)))
            if use_embed:
                e = discord.Embed(description=text[:4000], color=BLUE)
                if file:
                    e.set_image(url="attachment://welcome.png")
                await ch.send(prefix.strip() or None, embed=e, file=file or discord.utils.MISSING,
                              allowed_mentions=discord.AllowedMentions.none())
            else:
                kw = {"file": file} if file else {}
                await ch.send((prefix + text)[:2000], allowed_mentions=discord.AllowedMentions(users=[member]), **kw)
    except discord.HTTPException as e:
        log.warning("ウェルカムの送信に失敗 guild=%s channel=%s: %s", guild.id, ch.id, e)
        return False, f"Discordに送信を拒否されました({e.status})。BOTの権限を確認してください。"
    return True, note or None


async def send_leave(member, test: bool = False) -> tuple:
    """退出メッセージを送る。戻り値: (送れたか, 理由・補足)。メッセージ未設定なら赤いカード形式、設定済みならその文章を埋め込みで送る"""
    guild = member.guild
    cfg = store.get(guild.id)
    lc = cfg["leave"]
    if not lc.get("enabled", True):
        return False, "退出メッセージが無効になっています。"
    cid = lc["channel"] or cfg["welcome"]["channel"]  # 未指定のときは、ようこそチャンネルに送る
    ch = guild.get_channel(cid) if cid else None
    if not ch:
        return False, "送信先チャンネルが設定されていません(または削除されています)。"
    p = ch.permissions_for(guild.me)
    if not (p.view_channel and p.send_messages):
        log.warning("退出メッセージを送れません: BOTに #%s での「チャンネルを見る・メッセージを送信」権限がありません guild=%s", ch.name, guild.id)
        return False, f"BOTが #{ch.name} で「チャンネルを見る・メッセージを送信」を行えません。"
    name = member.display_name
    left = discord.utils.utcnow().astimezone(JST).strftime("%Y-%m-%d %H:%M:%S")
    prefix = "🧪 **テスト送信**(メンバーが退出したときは、この内容が送られます)" if test else ""
    note = ""
    try:
        if lc["message"]:
            text = (lc["message"].replace("{user}", name).replace("{server}", guild.name).replace("{count}", str(guild.member_count)))
            if p.embed_links:
                await ch.send(prefix or None, embed=discord.Embed(description=text[:4000], color=RED), allowed_mentions=NONE)
            else:
                await ch.send(((prefix + "\n") if prefix else "") + text[:1900], allowed_mentions=NONE)
        else:
            title, desc = f"【-】{name}さんが退出しました", (f"**{name}** さんがサーバーから退出しました。\n\n（退出日時: {left}）\n現在のサーバー人数: {guild.member_count}")
            if p.embed_links:
                e = discord.Embed(title=title[:256], description=desc, color=RED)
                e.set_thumbnail(url=member.display_avatar.url)
                await ch.send(prefix or None, embed=e, allowed_mentions=NONE)
            else:
                await ch.send(((prefix + "\n") if prefix else "") + f"**{title}**\n{desc}", allowed_mentions=NONE)
        if not p.embed_links:
            note = f"BOTに #{ch.name} での「埋め込みリンク」権限がないため、通常のメッセージで送りました。"
    except discord.HTTPException as e:
        log.warning("退出メッセージの送信に失敗 guild=%s channel=%s: %s", guild.id, ch.id, e)
        return False, f"Discordに送信を拒否されました({e.status})。BOTの権限を確認してください。"
    return True, note or None


@bot.event
@_member_guard
async def on_member_join(member: discord.Member):
    log.info("メンバー参加: %s(%s) guild=%s(%s) アカウント作成=%s bot=%s", member, member.id, member.guild.name, member.guild.id, member.created_at.strftime("%Y-%m-%d"), member.bot)
    guild = member.guild
    cfg = store.get(guild.id)

    _invalidate((guild.id,member.id))
    cfg["verify"]["suspects"].pop(str(member.id),None)
    gated = verify_active(cfg) and not member.bot
    if gated:
        v = cfg["verify"]
        ur = guild.get_role(v["unverified_role"]) if v["unverified_role"] else None
        if _safe_auto(guild, ur):
            try:
                await member.add_roles(ur, reason="AZQ BOT 未認証ロール")
            except discord.HTTPException:
                log.warning("未認証ロールの付与に失敗 guild=%s", guild.id)
        v["pending"][str(member.id)] = int(time.time())
        reasons = detect_join_suspects(member, v)
        store.save()
        if reasons:
            await send_log(guild, make_embed("🛡️ 疑わしい参加(認証前)", f"{member.mention} (`{member.id}`)\n理由: " + " / ".join(reasons)
                                           + "\n認証ボタンを押しても、設定に従って保留またはキックされます。", YELLOW))
    else:
        await apply_autorole(member)
    try:
        await send_welcome(member)
    except Exception:
        log.exception("ウェルカムメッセージの送信で想定外のエラー guild=%s", guild.id)

    age_days = (discord.utils.utcnow() - member.created_at).days
    e = make_embed("📥 メンバー参加", f"{member.mention} (`{member.id}`)", GREEN)
    e.add_field(name="アカウント作成", value=discord.utils.format_dt(member.created_at, "R"))
    if gated:
        e.add_field(name="🔐 認証", value="認証待ち")
    if age_days < 3:
        e.add_field(name="⚠️ 新規アカウント", value=f"作成から{age_days}日", inline=False)
        e.color = YELLOW
    await send_log(guild, e)

    am = cfg["automod"]
    now = time.time()
    dq = join_times[guild.id]
    dq.append(now)
    while dq and now - dq[0] > am["raid_seconds"]:
        dq.popleft()
    if am["enabled"] and len(dq) >= am["raid_joins"]:
        boosted = verify_active(cfg)
        if boosted:
            raid_until[guild.id] = now + RAID_VERIFY_SECONDS
        if now - last_raid_alert.get(guild.id, 0) > 60:
            last_raid_alert[guild.id] = now
            text = (f"{am['raid_seconds']}秒以内に **{len(dq)}人** が参加しました。\n"
                    "`/lock` でチャンネルを閉じる、`/ban` 等で対処してください。")
            if boosted:
                text += (f"\n🔐 認証を **{RAID_VERIFY_SECONDS // 60}分間** 自動で強化しました"
                         f"(画像認証 + アカウント作成{RAID_MIN_ACCOUNT_DAYS}日以上)。解除: `/verify raid enabled:False`")
            await send_log(guild, make_embed("🚨 レイドの疑い", text, RED))


@bot.event
@_member_guard
async def on_member_remove(member: discord.Member):
    log.info("メンバー退出: %s(%s) guild=%s(%s)", member, member.id, member.guild.name, member.guild.id)
    v = store.get(member.guild.id)["verify"]
    _invalidate((member.guild.id,member.id))
    verify_last.pop((member.guild.id,member.id),None)
    if v["suspects"].pop(str(member.id),None) is not None:
        store.save()
    if v["pending"].pop(str(member.id), None) is not None:
        store.save()
    for cid, info in list(store.get(member.guild.id)["ticket"]["open"].items()):
        if info["owner"] == member.id and not info.get("closed"):
            tch = member.guild.get_channel(int(cid))
            if tch:
                try:
                    await tch.send(f"⚠️ チケット作成者 ({member}) がサーバーから退出しました。不要なら `/ticket close` で閉じてください。")
                except discord.HTTPException:
                    pass
    if not member.bot:
        try:
            await send_leave(member)
        except Exception:
            log.exception("退出メッセージの送信で想定外のエラー guild=%s", member.guild.id)
    e = make_embed("📤 メンバー退出", f"{member} (`{member.id}`)", GRAY)
    await send_log(member.guild, e)


@bot.event
async def on_message_delete(message: discord.Message):
    if message.author.bot or not message.guild or not message.content:
        return
    e = make_embed("🗑️ メッセージ削除", color=GRAY)
    e.add_field(name="投稿者", value=f"{message.author} (`{message.author.id}`)")
    e.add_field(name="チャンネル", value=message.channel.mention)
    e.add_field(name="内容", value=message.content[:1000], inline=False)
    e.add_field(name="メッセージID", value=f"`{message.id}`")
    if message.attachments:
        e.add_field(name="添付", value="\n".join(a.filename for a in message.attachments[:5])[:500], inline=False)
    await send_log(message.guild, e)


@bot.event
async def on_message_edit(before: discord.Message, after: discord.Message):
    if before.author.bot or not before.guild or before.content == after.content:
        return
    e = make_embed("✏️ メッセージ編集", color=GRAY)
    e.add_field(name="投稿者", value=f"{before.author} (`{before.author.id}`)")
    e.add_field(name="チャンネル", value=before.channel.mention)
    e.add_field(name="編集前", value=(before.content or "(なし)")[:500], inline=False)
    e.add_field(name="編集後", value=(after.content or "(なし)")[:500], inline=False)
    e.add_field(name="リンク", value=f"[ジャンプ]({after.jump_url})", inline=False)
    e.add_field(name="メッセージID", value=f"`{before.id}`")
    await send_log(before.guild, e)


@bot.event
async def on_connect():
    global act_conn_time
    if act_conn_time is None:
        act_conn_time = time.time()


@bot.event
async def on_ready():
    log.info("ログイン: %s (id=%s) サーバー数=%d ユーザー数=%d 遅延=%.0fms discord.py=%s python=%s",
             bot.user, bot.user.id, len(bot.guilds), sum(g.member_count or 0 for g in bot.guilds),
             bot.latency * 1000, discord.__version__, platform.python_version())
    if getattr(bot, "_restored", False):
        return
    bot._restored = True
    init_activity_gaps()
    if not store.existed and bot.guilds:
        log.warning("設定ファイル %s がありません。初回起動か、再起動でデータが初期化された可能性があります。"
                    "DATA_DIR に永続ボリュームを指定してください。", store.path)
    try:
        await restore_panels()
    except Exception:
        log.exception("パネルの復元チェックでエラー")


async def _panel_gone(guild: discord.Guild, channel_id, message_id) -> Optional[discord.TextChannel]:
    ch = guild.get_channel(channel_id) if channel_id else None
    if not isinstance(ch, discord.TextChannel) or not message_id:
        return None
    try:
        await ch.fetch_message(int(message_id))
    except discord.NotFound:
        return ch
    except discord.HTTPException:
        pass
    return None


async def restore_panels() -> None:
    async def one(guild: discord.Guild):
        cfg = store.data.get(str(guild.id))
        if not cfg:
            return
        v, tc = cfg["verify"], cfg["ticket"]
        jobs = []
        if verify_active(cfg):
            jobs.append(("認証", v, post_panel))
        if tc["enabled"]:
            jobs.append(("チケット", tc, post_ticket_panel))
        for name, c, poster in jobs:
            ch = await _panel_gone(guild, c["panel_channel"], c["panel_message"])
            if ch and _can_post(ch, guild.me):
                try:
                    await poster(guild, ch)
                    log.info("%sパネルを自動復元しました guild=%s", name, guild.id)
                except discord.HTTPException:
                    log.warning("%sパネルの復元に失敗 guild=%s", name, guild.id)
        panels = cfg["rolepanel"]["panels"]
        for mid, p in list(panels.items()):
            ch = await _panel_gone(guild, p["channel"], mid)
            if ch and _can_post(ch, guild.me):
                try:
                    msg = await ch.send(embed=rp_embed(p), view=RolePanelView(p["roles"]))
                except discord.HTTPException:
                    log.warning("ロールパネルの復元に失敗 guild=%s", guild.id)
                    continue
                panels[str(msg.id)] = panels.pop(mid)
                store.save()
                bot.add_view(RolePanelView(p["roles"]), message_id=msg.id)
                log.info("ロールパネルを自動復元しました guild=%s", guild.id)
    # 1サーバーの復元に失敗しても、他のサーバーのパネルは復元する
    await run_for_guilds("restore_panels", one)


@bot.event
async def on_raw_message_delete(payload: discord.RawMessageDeleteEvent):
    cfg = store.data.get(str(payload.guild_id)) if payload.guild_id else None
    if not cfg:
        return
    changed = False
    if cfg["rolepanel"]["panels"].pop(str(payload.message_id), None) is not None:
        changed = True
    for c in (cfg["verify"], cfg["ticket"]):
        if c["panel_message"] == payload.message_id:
            c["panel_message"] = None
            changed = True
    if changed:
        store.save()


def intro_embeds() -> list:
    """導入時・/about で表示する説明(短縮版・機能ごとに分けたフィールド)"""
    e = discord.Embed(title="🛡️ AZQ BOT でできること",
                      description="サーバー運営をこれ1つで。設定は **`/web` 推奨**(またはスラッシュコマンド)で操作できます。", color=BLUE)
    e.add_field(name="🎭 ロールパネル", value="ボタンでロールを付け外し。\n`/rolepanel create`", inline=False)
    e.add_field(name="🛡️ 荒らし検知", value="連投・招待リンク・NGワード・レイドを自動対処。導入後すぐ有効。", inline=False)
    e.add_field(name="🔐 メンバー認証", value="ボタン/計算/画像/Web認証で荒らしを防止。\n`/verify setup`", inline=False)
    e.add_field(name="📈 レベル", value="発言とVC滞在でXPが貯まり、ランクカードやランキングで確認できます。他のBOTからの移行も簡単です。\n`/rank` `/ranking` `/level migrate`", inline=False)
    e.add_field(name="📜 ログ", value="参加・削除・処罰などを記録。\n`/config log_channel`", inline=False)
    e.add_field(name="🚀 まずは", value=f"BOTのロールを上に移動 → `/web` 推奨(またはスラッシュコマンド `/config log_channel`) → `/help`\n📢 お知らせはサポートサーバーのみ: {SUPPORT_URL}", inline=False)
    return [e]


def intro_view() -> discord.ui.View:
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="サポートサーバーに参加", emoji="📢", style=discord.ButtonStyle.link, url=SUPPORT_URL))
    return view


async def send_intro(dest) -> None:
    await dest.send(embeds=intro_embeds(), view=intro_view())


@bot.event
async def on_guild_join(guild: discord.Guild):
    log.info("サーバーに参加: %s (%s) メンバー数=%s", guild.name, guild.id, guild.member_count)
    me = guild.me
    targets = []
    if guild.system_channel:
        targets.append(guild.system_channel)
    targets += [c for c in guild.text_channels if c is not guild.system_channel]
    for ch in targets:
        p = ch.permissions_for(me)
        if p.view_channel and p.send_messages and p.embed_links:
            try:
                await send_intro(ch)
                return
            except discord.HTTPException:
                continue
    try:
        owner = guild.owner or await guild.fetch_member(guild.owner_id)
        await owner.send(content=f"**{guild.name}** にAZQ BOTが参加しました。使い方の説明です。")
        await send_intro(owner)
    except discord.HTTPException:
        log.info("参加メッセージを送信できませんでした guild=%s", guild.id)


@bot.tree.command(name="about", description="AZQ BOTでできることを表示します")
async def about_cmd(interaction: discord.Interaction):
    await interaction.response.send_message(embeds=intro_embeds(), view=intro_view(), ephemeral=True)


@bot.event
async def on_guild_remove(guild: discord.Guild):
    log.info("サーバーから退出: %s (%s)", guild.name, guild.id)
    act.pop(guild.id, None)
    act_locks.pop(guild.id, None)
    try:
        os.remove(welcome_bg_path(guild.id))
    except OSError:
        pass


# ═════════════════════════ 複数サーバー運用のための安定化 ═════════════════════════
# 1サーバーでのエラーや重い処理が、他のサーバーの処理や定期ループ全体を止めないようにする。
# ・定期ループは「サーバーごとに隔離」して実行し、1サーバーで失敗しても他は続行
# ・同時実行数を LOOP_CONCURRENCY に制限し、Discord API にも優しくする
# ・CPUを使う画像処理は HEAVY_WORKERS 分のスレッドプールで実行(イベントループを塞がない)

LOOP_CONCURRENCY = max(2, min(16, int(os.getenv("LOOP_CONCURRENCY") or 8)))
_loop_sem: Optional[asyncio.Semaphore] = None


def _loop_semaphore() -> asyncio.Semaphore:
    global _loop_sem
    if _loop_sem is None:  # イベントループ内で最初に使われたときに作る
        _loop_sem = asyncio.Semaphore(LOOP_CONCURRENCY)
    return _loop_sem


async def guard_guild(label: str, guild, coro_fn, *args) -> None:
    """1サーバー分の定期処理を隔離して実行する。そのサーバーでエラーが起きても、ログに残して他のサーバーは続行する。"""
    try:
        async with _loop_semaphore():
            await coro_fn(*args)
    except Exception:
        gid = getattr(guild, "id", guild)
        log.exception("定期処理でエラーが発生しました(%s) guild=%s。他のサーバーは続行します", label, gid)


async def run_for_guilds(label: str, fn) -> None:
    """全サーバーに対して、同時実行数を制限しながら fn(guild) を実行する(サーバーごとに隔離)。"""
    guilds = [g for g in list(bot.guilds) if not g.unavailable]
    if not guilds:
        return
    remaining = iter(guilds)
    async def worker():
        for guild in remaining:
            await guard_guild(label, guild, fn, guild)
    await asyncio.gather(*(worker() for _ in range(min(len(guilds), LOOP_CONCURRENCY))))


@tasks.loop(minutes=10)
async def cleanup_trackers():
    try:
        now = time.time()
        for tracker in (recent_msgs, recent_dups):
            for k in [k for k, dq in tracker.items() if not dq or now - dq[-1][0] > 120]:
                tracker.pop(k, None)
        for k in [k for k, dq in strikes.items() if not dq or now - dq[-1] > 300]:
            strikes.pop(k, None)
        for k in [k for k, (_, exp, *_rest) in verify_challenges.items() if exp < now]:
            verify_challenges.pop(k, None)
        with _db:
            _db.execute("DELETE FROM attempts WHERE until<=? AND start<=?",(now,now-900))
        for token, rec in list(web_nonces.items()):
            if rec["exp"] <= now:
                web_nonces.pop(token,None)
        _trim_expired(_eco_sessions)
        _trim_expired(_eco_links)
        for k in [k for k, rec in verify_fails.items() if now - rec[1] > 900]:
            verify_fails.pop(k, None)
        for k in [k for k, until in verify_lock.items() if until < now]:
            verify_lock.pop(k, None)
        for k in [k for k, t in verify_last.items() if now - t > 60]:
            verify_last.pop(k, None)
        for k in [k for k, until in raid_until.items() if until < now]:
            raid_until.pop(k, None)
        for k in [k for k, t in ticket_last.items() if now - t > TICKET_COOLDOWN]:
            ticket_last.pop(k, None)
        # 連投ガードの記録が大きくなりすぎたら整理(有効期限が切れた分を削除)
        if len(_cmd_cd) > 20000:
            mono = time.monotonic()
            for k in [k for k, v in _cmd_cd.items() if v <= mono]:
                _cmd_cd.pop(k, None)
    except Exception:
        log.exception("定期クリーンアップでエラーが発生しました。次回の実行で続行します")


ACT_BUCKET = 900
ACT_KEEP = 8 * 86400
ACT_MAX_USERS = 300_000
ACT_SAVE_MINUTES = 5
ACT_FILE = os.path.join(DATA_DIR, "activity.json")
ACT_BACKFILL_CONCURRENCY = 4
act: dict = {}
act_locks: dict = {}
act_dirty = False
act_loaded_saved = 0.0
act_conn_time: Optional[float] = None
_scan_sem: Optional[asyncio.Semaphore] = None
_act_write_lock = threading.Lock()


def _load_activity() -> None:
    global act_loaded_saved
    if not os.path.exists(ACT_FILE):
        return
    try:
        with open(ACT_FILE, encoding="utf-8") as f:
            raw = json.load(f)
        act_loaded_saved = float(raw.get("saved", 0))
        for gid, r in raw.get("g", {}).items():
            act[int(gid)] = {"b": {int(b): {int(c): int(n) for c, n in chs.items()} for b, chs in r.get("b", {}).items()},
                             "u": {int(u): float(t) for u, t in r.get("u", {}).items()},
                             "gaps": [[float(x), float(y)] for x, y in r.get("gaps", [])]}
    except Exception:
        log.exception("過疎診断の記録の読み込みに失敗しました。空の状態で始めます。")
        act.clear()


_load_activity()


def _act_rec(gid: int) -> dict:
    rec = act.get(gid)
    if rec is None:
        now = time.time()
        rec = act[gid] = {"b": {}, "u": {}, "gaps": [[now - ACT_KEEP, now]]}
    return rec


def record_activity(guild_id: int, channel_id: int, author_id: int, ts: float) -> None:
    global act_dirty
    rec = _act_rec(guild_id)
    chs = rec["b"].setdefault(int(ts // ACT_BUCKET), {})
    chs[channel_id] = chs.get(channel_id, 0) + 1
    if ts > rec["u"].get(author_id, 0):
        rec["u"][author_id] = ts
    act_dirty = True


def init_activity_gaps() -> None:
    """起動時(on_ready)に1回だけ。止まっていた期間・記録のなかったサーバーを「欠け」として登録し、BOTにいないサーバーの記録を捨てる"""
    global act_dirty
    end = act_conn_time or time.time()
    floor = end - ACT_KEEP
    ids = {g.id for g in bot.guilds}
    for gid in [g for g in act if g not in ids]:
        act.pop(gid, None)
    for gid in ids:
        rec = act.get(gid)
        if rec is None:
            act[gid] = {"b": {}, "u": {}, "gaps": [[floor, end]]}
        elif end - act_loaded_saved > 30:
            rec["gaps"].append([max(act_loaded_saved, floor), end])
    act_dirty = True


async def _backfill_activity(guild: discord.Guild, lo: float, hi: float) -> None:
    after = datetime.fromtimestamp(lo, timezone.utc)
    before = datetime.fromtimestamp(hi, timezone.utc)
    me = guild.me
    channels = [c for c in guild.text_channels
                if c.permissions_for(me).view_channel and c.permissions_for(me).read_message_history]
    sem = asyncio.Semaphore(ACT_BACKFILL_CONCURRENCY)

    async def one(c: discord.TextChannel):
        async with sem:
            try:
                async for m in c.history(after=after, before=before, limit=None):
                    if not m.author.bot:
                        record_activity(guild.id, c.id, m.author.id, m.created_at.timestamp())
            except discord.HTTPException:
                log.warning("過疎診断: 履歴の取得に失敗 guild=%s channel=%s", guild.id, c.id)

    await asyncio.gather(*(one(c) for c in channels))


async def ensure_activity(guild: discord.Guild, since: float) -> None:
    """集計したい期間(since〜現在)に欠けがあれば、その部分だけ履歴から埋める。埋めた部分は記録に残り、次からは取得しない"""
    global _scan_sem, act_dirty
    rec = _act_rec(guild.id)
    lock = act_locks.setdefault(guild.id, asyncio.Lock())
    async with lock:
        if not any(e > since for _, e in rec["gaps"]):
            return
        if _scan_sem is None:
            _scan_sem = asyncio.Semaphore(1)
        async with _scan_sem:
            rest = []
            for s, e in rec["gaps"]:
                if e <= since:
                    rest.append([s, e])
                    continue
                lo = max(s, (since // ACT_BUCKET) * ACT_BUCKET)
                if lo < e:
                    await _backfill_activity(guild, lo, e)
                if lo > s:
                    rest.append([s, lo])
            rec["gaps"] = rest
            act_dirty = True


async def measure_activity(guild: discord.Guild, hours: int = 24):
    since = time.time() - hours * 3600
    await ensure_activity(guild, since)
    rec = _act_rec(guild.id)
    sb = int(since // ACT_BUCKET)
    total, per = 0, {}
    for b, chs in list(rec["b"].items()):
        if b < sb:
            continue
        for cid, n in chs.items():
            per[cid] = per.get(cid, 0) + n
            total += n
    per_ch = {}
    for cid, n in per.items():
        ch = guild.get_channel(cid)
        if ch is not None:
            per_ch[ch] = n
    humans = sum(1 for m in guild.members if not m.bot)
    active = sum(1 for u, t in list(rec["u"].items()) if t >= since and guild.get_member(u) is not None)
    return total, active, humans, per_ch


def prune_activity() -> None:
    now = time.time()
    cut = now - ACT_KEEP
    cb = int(cut // ACT_BUCKET)
    for rec in act.values():
        for b in [b for b in rec["b"] if b < cb]:
            rec["b"].pop(b, None)
        for u in [u for u, t in rec["u"].items() if t < cut]:
            rec["u"].pop(u, None)
        if len(rec["u"]) > ACT_MAX_USERS:
            for u, _ in sorted(rec["u"].items(), key=lambda kv: kv[1])[:len(rec["u"]) - ACT_MAX_USERS]:
                rec["u"].pop(u, None)
        rec["gaps"] = [[max(s, cut), e] for s, e in rec["gaps"] if e > cut]


def _act_dump() -> str:
    global act_dirty
    act_dirty = False
    return json.dumps({"v": 1, "saved": time.time(), "g": {str(g): r for g, r in act.items()}}, separators=(",", ":"))


def _act_write(payload: str) -> None:
    with _act_write_lock:
        tmp = ACT_FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(payload)
        os.replace(tmp, ACT_FILE)


async def act_flush_async() -> None:
    global act_dirty
    if not act_dirty:
        return
    try:
        act_dirty = False
        payload = await json_dump_chunked({"v": 1, "saved": time.time(), "g": {str(g): r for g, r in act.items()}})
        await asyncio.get_running_loop().run_in_executor(None, _act_write, payload)
    except Exception:
        act_dirty = True
        log.exception("過疎診断の記録の保存に失敗しました")


def act_flush_sync() -> None:
    global act_dirty
    if not act_dirty:
        return
    try:
        _act_write(_act_dump())
    except Exception:
        act_dirty = True
        log.exception("過疎診断の記録の保存に失敗しました")


atexit.register(act_flush_sync)


@tasks.loop(minutes=ACT_SAVE_MINUTES)
async def activity_save():
    try:
        prune_activity()
        await act_flush_async()
    except Exception:
        log.exception("アクティビティの保存でエラーが発生しました。次回の実行で続行します")


@activity_save.before_loop
async def _before_activity_save():
    await bot.wait_until_ready()


def kaso_level(total: int, hours: int, ratio: float):
    per_day = total * 24 / hours
    if per_day >= 200 or ratio >= 0.25:
        return "🔥 大盛況", GREEN, "とても活発です。この調子！"
    if per_day >= 50:
        return "😊 活発", GREEN, "健全に動いています。"
    if per_day >= 15:
        return "🙂 ふつう", BLUE, "もう少し話題があるとさらに盛り上がります。"
    if per_day >= 5:
        return "😴 やや過疎", YELLOW, "イベントや雑談チャンネルでテコ入れしましょう。"
    return "💀 過疎", RED, "ほぼ動いていません。企画・告知・ロール通知などで人を呼び戻しましょう。"


@bot.tree.command(name="kaso", description="サーバーの過疎度を診断します")
@app_commands.describe(hours="集計する時間(1〜168、既定24)")
@app_commands.guild_only()
@app_commands.checks.cooldown(1, 60, key=lambda i: i.guild_id)
@one_at_a_time("kaso")
async def kaso(interaction: discord.Interaction, hours: app_commands.Range[int, 1, 168] = 24):
    await interaction.response.defer()
    total, active, humans, per = await measure_activity(interaction.guild, hours)
    ratio = active / humans if humans else 0
    label, color, advice = kaso_level(total, hours, ratio)
    e = make_embed(f"📊 過疎診断: {label}", advice, color)
    e.add_field(name=f"メッセージ数({hours}h)", value=f"{total:,}")
    e.add_field(name="発言者数", value=f"{active:,} / {humans:,}人")
    e.add_field(name="発言率", value=f"{ratio * 100:.1f}%")
    if per:
        top = sorted(per.items(), key=lambda kv: kv[1], reverse=True)[:3]
        e.add_field(name="盛り上がっているチャンネル", value="\n".join(f"{c.mention}: {n:,}" for c, n in top), inline=False)
    e.set_footer(text="※ BOTが閲覧可能なチャンネルのみ・件数の上限なし / BOT発言は除外")
    await interaction.followup.send(embed=e)


@tasks.loop(hours=6)
async def kaso_watch():
    async def one(guild: discord.Guild):
        k = store.get(guild.id)["kaso"]
        if not k["enabled"] or not k["channel"] or time.time() - k["last_alert"] < 86400:
            return
        ch = guild.get_channel(k["channel"])
        if not ch:
            return
        total, active, humans, _ = await measure_activity(guild, 24)
        if total < k["threshold"]:
            k["last_alert"] = time.time()
            store.save()
            e = make_embed("📉 過疎アラート", f"直近24時間のメッセージが **{total}件**(しきい値 {k['threshold']}件)でした。", YELLOW)
            e.add_field(name="発言者数", value=f"{active} / {humans}人")
            try:
                await ch.send(embed=e)
            except discord.HTTPException:
                pass
    # 1サーバーの診断(アクティビティの集計)は重いことがあるため、サーバーごとに隔離・並行実行する
    await run_for_guilds("kaso_watch", one)


@kaso_watch.before_loop
async def _before_kaso_watch():
    await bot.wait_until_ready()
    await asyncio.sleep(60)


async def build_nounai(name: str):
    name = name.strip()[:30]
    url = f"https://maker.usoko.net/nounai/img/{quote(name, safe='')}.gif"
    e = make_embed(f"🧠 {name} の脳内", color=BLUE)
    e.set_footer(text="powered by maker.usoko.net")
    try:
        async with bot.session.get(url, timeout=aiohttp.ClientTimeout(total=10)) as resp:
            if resp.status == 200 and resp.content_length is not None and resp.content_length < 8_000_000:
                data = await resp.read()
                e.set_image(url="attachment://nounai.gif")
                return e, discord.File(io.BytesIO(data), filename="nounai.gif")
    except Exception:
        log.warning("脳内メーカー画像の取得に失敗。URL埋め込みにフォールバックします", exc_info=True)
    e.set_image(url=url)
    return e, None


@bot.tree.command(name="nounai", description="脳内メーカーで脳内を覗きます")
@app_commands.describe(name="診断する名前(省略すると自分)", user="ユーザーを指定する場合")
async def nounai(interaction: discord.Interaction, name: Optional[str] = None, user: Optional[discord.User] = None):
    await interaction.response.defer()
    target = name or (user or interaction.user).display_name
    embed, file = await build_nounai(target)
    if file:
        await interaction.followup.send(embed=embed, file=file)
    else:
        await interaction.followup.send(embed=embed)


@bot.tree.context_menu(name="脳内メーカー")
async def nounai_ctx(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.defer()
    embed, file = await build_nounai(member.display_name)
    if file:
        await interaction.followup.send(embed=embed, file=file)
    else:
        await interaction.followup.send(embed=embed)


FONT_SOURCES = [
    ("MPLUS1p-Regular.ttf", "https://raw.githubusercontent.com/google/fonts/main/ofl/mplus1p/MPLUS1p-Regular.ttf"),
    ("NotoSansJP-Regular.otf", "https://raw.githubusercontent.com/notofonts/noto-cjk/main/Sans/SubsetOTF/JP/NotoSansJP-Regular.otf"),
]
FONT_CANDIDATES = [
    r"C:\Windows\Fonts\YuGothR.ttc", r"C:\Windows\Fonts\meiryo.ttc", r"C:\Windows\Fonts\msgothic.ttc",
    "/System/Library/Fonts/ヒラギノ角ゴシック W3.ttc",
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
    "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
]
KINSOKU = set("、。，．・」』）】〉》〕｝！？!?,.)]}:;…ー々ぁぃぅぇぉっゃゅょゎァィゥェォッャュョヮ")
OPENERS = set("「『（【〈《〔｛([{")

MG_W, MG_H = 1200, 630

try:
    HEAVY_WORKERS = int(os.getenv("HEAVY_WORKERS") or 0)
except ValueError:
    HEAVY_WORKERS = 0
# 低コアのサーバーでも安定するよう、既定は最大3スレッドに抑える(増やしたい場合は HEAVY_WORKERS を設定)
if HEAVY_WORKERS < 1:
    HEAVY_WORKERS = max(2, min(3, os.cpu_count() or 2))
HEAVY_POOL = ThreadPoolExecutor(max_workers=HEAVY_WORKERS, thread_name_prefix="heavy")
CAPTCHA_POOL = ThreadPoolExecutor(max_workers=2, thread_name_prefix="captcha")


_heavy_counts = defaultdict(int)
async def run_heavy(fn, *args, pool=None):
    executor = pool or HEAVY_POOL
    if _heavy_counts[executor] >= (12 if executor is CAPTCHA_POOL else 32):
        raise RuntimeError("処理が混み合っています。")
    result = asyncio.get_running_loop().run_in_executor(executor,fn,*args)
    _heavy_counts[executor] += 1
    def release(future):
        _heavy_counts[executor] -= 1
        if not future.cancelled():
            future.exception()
    result.add_done_callback(release)
    return await asyncio.shield(result)

MG_CX = 855
MG_AREA_W = 590
MG_TITLE_MAX, MG_TITLE_MIN = 60, 20
MG_AUTHOR_SIZE, MG_HANDLE_SIZE = 35, 20
MG_SHEAR = 0.17
MG_AUTHOR_DX = 1.5
MG_TITLE_BASE = 306.0
MG_GAP_AUTHOR = 66.0
MG_GAP_HANDLE = 30.0
MG_TOP_RATIO = 49 / 60
MG_BOTTOM_OFF = 2
MG_LINE_RATIO = 1.35
MG_FADE = (220, 570)
MG_BLOCK_MAX = 520
_font_path: Optional[str] = None


def _font_ok(path: str) -> bool:
    if not os.path.exists(path):
        return False
    try:
        ImageFont.truetype(path, 20)
        return True
    except OSError:
        return False


async def ensure_font() -> str:
    """名言画像用フォントを用意する。無ければ自動ダウンロード、全部失敗ならOS標準の日本語フォントを使う"""
    global _font_path
    if _font_path:
        return _font_path
    for name, url in FONT_SOURCES:
        path = os.path.join(DATA_DIR, name)
        if _font_ok(path):
            _font_path = path
            return path
        try:
            async with bot.session.get(url, timeout=aiohttp.ClientTimeout(total=120)) as resp:
                resp.raise_for_status()
                data = await resp.read()
            if len(data) < 100_000:
                raise RuntimeError("フォントのダウンロードに失敗しました")
            with open(path + ".tmp", "wb") as f:
                f.write(data)
            os.replace(path + ".tmp", path)
            if _font_ok(path):
                _font_path = path
                return path
        except Exception:
            log.warning("フォントの取得に失敗: %s", url, exc_info=True)
    for path in FONT_CANDIDATES:
        if _font_ok(path):
            _font_path = path
            return path
    raise RuntimeError("日本語フォントが見つかりません")


def _wrap(text: str, font, max_w: int) -> list:
    """幅に合わせて自動改行。句読点の行頭/開き括弧の行末を避け、英単語は途中で切らない"""
    lines = []
    for para in text.split("\n"):
        cur = ""
        for tok in re.findall(r"[A-Za-z0-9_'’\-]+|\s+|.", para):
            if not cur and tok.isspace():
                continue
            if font.getlength(cur + tok) <= max_w or (cur and tok in KINSOKU):
                cur += tok
                continue
            tail = ""
            if cur and cur[-1] in OPENERS:
                tail, cur = cur[-1], cur[:-1]
            if cur.strip():
                lines.append(cur.rstrip())
            cur = tail
            if tok.isspace():
                continue
            if font.getlength(cur + tok) > max_w:
                for ch in tok:
                    if cur and font.getlength(cur + ch) > max_w and ch not in KINSOKU:
                        lines.append(cur)
                        cur = ch
                    else:
                        cur += ch
            else:
                cur += tok
        lines.append(cur)
    return lines


def _ellipsize(text: str, font, max_w: int) -> str:
    if font.getlength(text) <= max_w:
        return text
    while text and font.getlength(text + "…") > max_w:
        text = text[:-1]
    return text + "…"


def _draw_oblique(img, text: str, font, cx: float, baseline: float, fill, shear: float) -> None:
    """日本語フォントには斜体が無いので、基準線を軸に傾けて擬似斜体にする"""
    pad = int(font.size * 0.6) + 4
    w, h = int(font.getlength(text)) + pad * 2, font.size * 2
    base = int(font.size * 1.3)
    layer = Image.new("L", (w, h), 0)
    ImageDraw.Draw(layer).text((pad, base), text, font=font, fill=255, anchor="ls")
    layer = layer.transform((w, h), Image.Transform.AFFINE, (1, shear, -shear * base, 0, 1, 0),
                            Image.Resampling.BICUBIC)
    x = round(cx - font.getlength(text) / 2) - pad
    img.paste(Image.new("RGB", (w, h), fill), (x, round(baseline) - base), layer)


def draw_quote_text(img, text: str, author: str, handle: str, fg, sub, font_path: str) -> None:
    draw = ImageDraw.Draw(img)
    for size in range(MG_TITLE_MAX, MG_TITLE_MIN - 1, -2):
        font = ImageFont.truetype(font_path, size)
        lines = _wrap(text, font, MG_AREA_W)
        lh = round(size * MG_LINE_RATIO)
        fixed = MG_TOP_RATIO * size + MG_GAP_AUTHOR + MG_GAP_HANDLE + MG_BOTTOM_OFF
        if fixed + (len(lines) - 1) * lh <= MG_BLOCK_MAX:
            break
    else:
        keep = max(1, int((MG_BLOCK_MAX - fixed) // lh) + 1)
        if len(lines) > keep:
            lines = lines[:keep]
            lines[-1] = _ellipsize(lines[-1].rstrip() + "…", font, MG_AREA_W)
    n = len(lines)
    top_off = MG_TOP_RATIO * size
    block_h = top_off + (n - 1) * lh + MG_GAP_AUTHOR + MG_GAP_HANDLE + MG_BOTTOM_OFF
    center = (MG_TITLE_BASE - MG_TOP_RATIO * MG_TITLE_MAX
              + MG_TITLE_BASE + MG_GAP_AUTHOR + MG_GAP_HANDLE + MG_BOTTOM_OFF) / 2
    base = center - block_h / 2 + top_off
    for i, line in enumerate(lines):
        draw.text((MG_CX - font.getlength(line) / 2, base + i * lh), line, font=font, fill=fg, anchor="ls")
    a_base = base + (n - 1) * lh + MG_GAP_AUTHOR
    h_base = a_base + MG_GAP_HANDLE
    af = ImageFont.truetype(font_path, MG_AUTHOR_SIZE)
    hf = ImageFont.truetype(font_path, MG_HANDLE_SIZE)
    _draw_oblique(img, _ellipsize("- " + author, af, MG_AREA_W), af, MG_CX + MG_AUTHOR_DX, a_base, fg, MG_SHEAR)
    handle = _ellipsize(handle, hf, MG_AREA_W)
    draw.text((MG_CX - hf.getlength(handle) / 2, h_base), handle, font=hf, fill=sub, anchor="ls")


def render_meigen(avatar_bytes: bytes, text: str, author: str, handle: str, style: str, color: bool, font_path: str) -> io.BytesIO:
    dark = style == "black"
    bg = (0, 0, 0) if dark else (245, 245, 245)
    fg = (250, 250, 250) if dark else (10, 10, 10)
    sub = (70, 70, 70) if dark else (185, 185, 185)

    img = Image.new("RGB", (MG_W, MG_H), bg)
    av = Image.open(io.BytesIO(avatar_bytes)).convert("RGBA")
    flat = Image.new("RGBA", av.size, bg + (255,))
    flat.alpha_composite(av)
    av = ImageOps.fit(flat.convert("RGB"), (MG_H, MG_H), Image.Resampling.LANCZOS)
    if not color:
        av = ImageOps.grayscale(av).convert("RGB")
    f0, f1 = MG_FADE
    mask = Image.new("L", (MG_H, MG_H), 0)
    md = ImageDraw.Draw(mask)
    for x in range(MG_H):
        t = min(1.0, max(0.0, (x - f0) / (f1 - f0)))
        md.line([(x, 0), (x, MG_H)], fill=round(255 * (1 - t * t * (3 - 2 * t))))
    img.paste(av, (0, 0), mask)

    draw_quote_text(img, text, author, handle, fg, sub, font_path)

    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


WELCOME_STYLES = {"black": ((18, 20, 28), (40, 44, 66), (245, 246, 250), (160, 166, 190), (88, 101, 242)),
                  "white": ((250, 250, 252), (222, 228, 250), (24, 26, 34), (110, 116, 140), (88, 101, 242)),
                  "blue": ((38, 52, 150), (88, 101, 242), (255, 255, 255), (214, 220, 255), (255, 255, 255))}


def _wl_vars(text: str, name: str, guild_name: str, count: int) -> str:
    return text.replace("{user}", name).replace("{server}", guild_name).replace("{count}", str(count))


def render_welcome(avatar_bytes: bytes, name: str, title: str, subtitle: str, count_text: str, style: str,
                   color: bool, font_path: str, bg_bytes: Optional[bytes] = None) -> io.BytesIO:
    W, H = 1000, 360
    bg1, bg2, fg, sub, accent = WELCOME_STYLES.get(style, WELCOME_STYLES["black"])
    img = Image.new("RGB", (W, H), bg1)
    d = ImageDraw.Draw(img)
    if bg_bytes:
        photo = ImageOps.fit(Image.open(io.BytesIO(bg_bytes)).convert("RGB"), (W, H), Image.Resampling.LANCZOS)
        img = Image.blend(photo, Image.new("RGB", (W, H), bg1), 0.6)
        d = ImageDraw.Draw(img)
    else:
        for x in range(W):
            t = x / (W - 1)
            d.line([(x, 0), (x, H)], fill=tuple(round(bg1[i] + (bg2[i] - bg1[i]) * t) for i in range(3)))
    S, cx, cy = 220, 40 + 110 + 20, H // 2
    av = Image.open(io.BytesIO(avatar_bytes)).convert("RGB")
    av = ImageOps.fit(av, (S, S), Image.Resampling.LANCZOS)
    if not color:
        av = ImageOps.grayscale(av).convert("RGB")
    ring = S + 16
    big = Image.new("L", (ring * 4, ring * 4), 0)
    ImageDraw.Draw(big).ellipse((0, 0, ring * 4 - 1, ring * 4 - 1), fill=255)
    img.paste(Image.new("RGB", (ring, ring), accent), (cx - ring // 2, cy - ring // 2), big.resize((ring, ring), Image.Resampling.LANCZOS))
    m = Image.new("L", (S * 4, S * 4), 0)
    ImageDraw.Draw(m).ellipse((0, 0, S * 4 - 1, S * 4 - 1), fill=255)
    img.paste(av, (cx - S // 2, cy - S // 2), m.resize((S, S), Image.Resampling.LANCZOS))
    left, area = cx + ring // 2 + 44, W - (cx + ring // 2 + 44) - 40
    tf, nf, sf = (ImageFont.truetype(font_path, z) for z in (70, 40, 26))
    title = _ellipsize(title, tf, area)
    name = _ellipsize(name, nf, area)
    lines = _wrap(subtitle, sf, area)[:2]
    if count_text:
        lines.append(count_text)
    block = 70 + 18 + 40 + 16 + len(lines) * 36
    y = (H - block) // 2
    d.text((left, y + 62), title, font=tf, fill=fg, anchor="ls")
    d.rectangle((left, y + 80, left + 80, y + 85), fill=accent)
    d.text((left, y + 138), name, font=nf, fill=fg, anchor="ls")
    for i, ln in enumerate(lines):
        d.text((left, y + 190 + i * 36), ln, font=sf, fill=sub, anchor="ls")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


WELCOME_BG_DIR = os.path.join(DATA_DIR, "welcome_bg")


def welcome_bg_path(guild_id: int) -> str:
    return os.path.join(WELCOME_BG_DIR, f"{int(guild_id)}.jpg")


def save_welcome_bg(guild_id: int, data: bytes) -> None:
    """アップロードされた画像を検証し、1000x360 に整えて保存する(別スレッドで実行)"""
    try:
        im = Image.open(io.BytesIO(data))
        fmt, (w, h) = im.format, im.size
    except Exception:
        raise SettingsError("画像として読み込めませんでした。PNG・JPEG・WebP・GIF を選んでください。")
    if fmt not in ("PNG", "JPEG", "WEBP", "GIF"):
        raise SettingsError("PNG・JPEG・WebP・GIF の画像だけ使えます。")
    if w * h > 40_000_000:
        raise SettingsError("画像が大きすぎます。(4000万画素まで)")
    try:
        im = ImageOps.fit(ImageOps.exif_transpose(im).convert("RGB"), (1000, 360), Image.Resampling.LANCZOS)
    except Exception:
        raise SettingsError("画像を処理できませんでした。別の画像でお試しください。")
    os.makedirs(WELCOME_BG_DIR, exist_ok=True)
    tmp = welcome_bg_path(guild_id) + ".tmp"
    im.save(tmp, "JPEG", quality=88)
    os.replace(tmp, welcome_bg_path(guild_id))


def _read_welcome_bg(guild_id: int) -> Optional[bytes]:
    try:
        with open(welcome_bg_path(guild_id), "rb") as f:
            return f.read()
    except OSError:
        return None


async def make_welcome_file(member: discord.Member, im: dict) -> discord.File:
    font_path = await ensure_font()
    avatar = await member.display_avatar.replace(size=512, format="png").read()
    g, n = member.guild, member.display_name
    bg = await run_heavy(_read_welcome_bg, g.id) if im.get("bg") else None
    buf = await run_heavy(
        render_welcome, avatar, n, _wl_vars(im.get("title") or "WELCOME", n, g.name, g.member_count),
        _wl_vars(im.get("subtitle") or "", n, g.name, g.member_count),
        f"{g.member_count} 人目のメンバー" if im.get("show_count", True) else "",
        im.get("style", "black"), bool(im.get("color", True)), font_path, bg)
    return discord.File(buf, filename="welcome.png")


async def make_meigen_file(user: discord.abc.User, text: str, author: Optional[str], style: str, color: bool) -> discord.File:
    font_path = await ensure_font()
    avatar = await user.display_avatar.replace(size=1024, format="png").read()
    buf = await run_heavy(render_meigen, avatar, text, author or user.display_name,
                          f"@{user.name}", style, color, font_path)
    return discord.File(buf, filename="meigen.png")


MEIGEN_ASK_COOLDOWN = 24 * 3600


def meigen_pref_embed(state: Optional[str]) -> discord.Embed:
    label = {"allow": "✅ 許可している", "deny": "🚫 許可しない"}.get(state, "❓ 未設定(使われそうになったときにDMで確認します)")
    e = make_embed("🖼️ 名言画像への使用設定", color=BLUE)
    e.description = ("他の人が `/meigen` や「名言画像にする」で、**あなたのアイコン・名前**を使った名言画像を作ってよいかを選べます。\n"
                     "自分自身の名言画像を作ることは、この設定に関係なくできます。")
    e.add_field(name="現在の設定", value=label, inline=False)
    e.set_footer(text="このメッセージのボタンから、いつでも変更できます。(/meigenprivacy でも変更できます)")
    return e


class MeigenConsentView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    async def _set(self, interaction: discord.Interaction, value: Optional[str]):
        rec = user_prefs.rec(interaction.user.id)
        if value:
            rec["meigen"] = value
        else:
            rec.pop("meigen", None)
        user_prefs.save()
        await interaction.response.edit_message(embed=meigen_pref_embed(value), view=MeigenConsentView())

    @discord.ui.button(label="許可する", emoji="✅", style=discord.ButtonStyle.success, custom_id="azq:mg:allow")
    async def allow(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "allow")

    @discord.ui.button(label="許可しない", emoji="🚫", style=discord.ButtonStyle.danger, custom_id="azq:mg:deny")
    async def deny(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, "deny")

    @discord.ui.button(label="未設定に戻す", style=discord.ButtonStyle.secondary, custom_id="azq:mg:reset")
    async def reset(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._set(interaction, None)


async def meigen_gate(interaction: discord.Interaction, target: discord.abc.User) -> bool:
    """名言画像を作ってよいか判定する。作れない場合は応答まで済ませて False を返す。"""
    if interaction.guild and not store.get(interaction.guild.id)["meigen"]["enabled"]:
        await interaction.response.send_message("🚫 このサーバーでは、管理者により名言画像が無効になっています。", ephemeral=True)
        return False
    if target.id == interaction.user.id or target.bot:
        return True
    rec = user_prefs.rec(target.id)
    pref = rec.get("meigen")
    if pref == "allow":
        return True
    if pref == "deny":
        await interaction.response.send_message("🚫 このユーザーは、自分のアイコン・名前を名言画像に使うことを許可していません。", ephemeral=True)
        return False
    if time.time() - rec.get("asked", 0) < MEIGEN_ASK_COOLDOWN:
        await interaction.response.send_message("⏳ このユーザーにはすでにDMで確認しています。返答があるまでお待ちください。", ephemeral=True)
        return False
    rec["asked"] = time.time()
    user_prefs.save()
    await interaction.response.send_message("📨 このユーザーにDMで確認しています...", ephemeral=True)
    e = make_embed("🖼️ 名言画像への使用の確認", color=BLUE)
    where = f"サーバー「{interaction.guild.name}」で" if interaction.guild else ""
    e.description = (f"**{interaction.user}** さんが{where}、あなたのアイコン・名前を使った名言画像を作ろうとしました。\n\n"
                     "今後、他の人があなたのアイコン・名前を使って名言画像を作ることを許可しますか?\n"
                     "下のボタンで選んでください。選ぶまでは作成されません。")
    e.set_footer(text="あとから /meigenprivacy でも変更できます。心当たりがなければ「許可しない」を選んでください。")
    try:
        await target.send(embed=e, view=MeigenConsentView())
        await interaction.edit_original_response(content="📨 このユーザーにDMで確認しました。許可されたら、もう一度実行してください。")
    except discord.HTTPException:
        rec["asked"] = 0
        user_prefs.save()
        await interaction.edit_original_response(
            content="⚠️ DMを送れなかったため、本人の許可を確認できません。本人に `/meigenprivacy` で許可してもらってください。")
    return False


@bot.tree.command(name="meigenprivacy", description="他の人があなたのアイコン・名前で名言画像を作ってよいかを設定します")
async def meigen_privacy(interaction: discord.Interaction):
    await interaction.response.send_message(embed=meigen_pref_embed(user_prefs.rec(interaction.user.id).get("meigen")),
                                            view=MeigenConsentView(), ephemeral=True)


@bot.tree.command(name="meigen", description="名言画像を作ります")
@app_commands.describe(
    text="名言の内容(改行は \\n と入力)", user="発言者のアイコンを使うユーザー(省略すると自分。他の人は本人の許可が必要)",
    author="表示する名前(省略するとユーザー名)", style="背景の色", color="アイコンをカラーにする(OFFでモノクロ)",
)
@app_commands.choices(style=[
    app_commands.Choice(name="ブラック", value="black"),
    app_commands.Choice(name="ホワイト", value="white"),
])
@app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
async def meigen(interaction: discord.Interaction, text: app_commands.Range[str, 1, 200],
                 user: Optional[discord.User] = None, author: Optional[app_commands.Range[str, 1, 30]] = None,
                 style: Optional[app_commands.Choice[str]] = None, color: bool = True):
    target = user or interaction.user
    if not await meigen_gate(interaction, target):
        return
    await interaction.response.defer()
    try:
        file = await make_meigen_file(target, text.replace("\\n", "\n"), author,
                                      style.value if style else "black", color)
    except Exception:
        log.exception("名言画像の生成に失敗")
        return await interaction.followup.send("⚠️ 画像の生成に失敗しました。日本語フォントを取得できなかった可能性があります。")
    await interaction.followup.send(file=file)


@bot.tree.context_menu(name="名言画像にする")
async def meigen_ctx(interaction: discord.Interaction, message: discord.Message):
    text = message.clean_content.strip()
    if not text:
        return await interaction.response.send_message("❌ テキストのあるメッセージで使ってください。", ephemeral=True)
    if not await meigen_gate(interaction, message.author):
        return
    await interaction.response.defer()
    try:
        file = await make_meigen_file(message.author, text[:200], None, "black", True)
    except Exception:
        log.exception("名言画像の生成に失敗")
        return await interaction.followup.send("⚠️ 画像の生成に失敗しました。日本語フォントを取得できなかった可能性があります。")
    await interaction.followup.send(file=file)


from yarl import URL

def _public_address(host):
    addr = ipaddress.ip_address(host)
    if addr.version == 6 and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if not addr.is_global or addr.is_multicast or addr.is_reserved or addr.is_loopback or addr.is_link_local:
        raise ValueError("public address required")

class _PublicResolver(aiohttp.resolver.ThreadedResolver):
    async def resolve(self, host, port=0, family=0):
        rows = await super().resolve(host, port, family)
        for row in rows:
            _public_address(row["host"])
        return rows

def _ping_url(text):
    if not text.isprintable() or len(text)>512 or "\\" in text:
        raise ValueError
    u = URL(text if "://" in text else "https://" + text)
    if (u.scheme not in ("http","https") or u.port not in (80,443)
            or not u.raw_host or u.user is not None or u.password is not None or "%" in u.raw_host):
        raise ValueError
    try:
        ipaddress.ip_address(u.raw_host)
    except ValueError:
        if not re.fullmatch(r"[A-Za-z0-9.-]+", u.raw_host) or "." not in u.raw_host:
            raise ValueError
    else:
        _public_address(u.raw_host)
    return u

@bot.tree.command(name="ping", description="BOTの応答速度、またはWebサイトのpingを測定します")
@app_commands.describe(target="Webサイトのドメイン/URL(省略するとBOTの速度)")
@one_at_a_time("ping")
async def ping(interaction: discord.Interaction, target: Optional[str] = None):
    if not target:
        start = time.perf_counter()
        await interaction.response.send_message("🏓 計測中...")
        api_ms = (time.perf_counter() - start) * 1000
        ws = bot.latency * 1000
        up = int(time.time() - bot.started_at)
        d, rem = divmod(up, 86400)
        h, rem = divmod(rem, 3600)
        m, s = divmod(rem, 60)
        e = make_embed("🏓 Pong!", color=GREEN if api_ms < 300 else YELLOW)
        e.add_field(name="WebSocket", value=f"{ws:.0f} ms")
        e.add_field(name="API応答", value=f"{api_ms:.0f} ms")
        e.add_field(name="稼働時間", value=f"{d}日 {h}時間 {m}分 {s}秒")
        e.add_field(name="サーバー数", value=str(len(bot.guilds)))
        await interaction.edit_original_response(content=None, embed=e)
        return

    await interaction.response.defer()
    start = time.perf_counter()
    try:
        url = _ping_url(target)
        async with asyncio.timeout(8), aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=_PublicResolver(), use_dns_cache=False),
            cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
        ) as isolated, isolated.get(url, allow_redirects=False) as resp:
            ms = (time.perf_counter() - start) * 1000
            e = make_embed(f"🌐 ping: {url.host}", color=GREEN if resp.status < 400 else YELLOW)
            e.add_field(name="ステータス", value=f"{resp.status} {resp.reason}")
            e.add_field(name="応答時間", value=f"{ms:.0f} ms")
    except (ValueError, UnicodeError):
        e = make_embed("ping", "公開WebサイトのURLを指定してください。", RED)
    except asyncio.TimeoutError:
        e = make_embed(f"🌐 ping: {url.host}", "⏱️ 8秒以内に応答がありませんでした。", RED)
    except aiohttp.ClientError as err:
        e = make_embed(f"🌐 ping: {url.host}", f"❌ 接続エラー: {type(err).__name__}", RED)
    await interaction.followup.send(embed=e)


# ═════════════════════════ 投票・リマインダー ═════════════════════════
# 誰でも使える便利コマンド。/poll はボタン投票(自動締め切りつき)、/remind は指定時間にDMで通知。
# リマインダーは DATA_DIR/reminders.json に保存され、再起動後も消えません。

POLL_MAX_OPTIONS = 10
POLL_COLORS = ["🇦", "🇧", "🇨", "🇩", "🇪", "🇫", "🇬", "🇭", "🇮", "🇯"]
REMIND_MAX_PER_USER = 20
REMIND_MAX_SECONDS = 60 * 60 * 24 * 30  # 最長30日


def _fmt_seconds(sec: float) -> str:
    d, rem = divmod(int(sec), 86400)
    h, rem = divmod(rem, 3600)
    m, s = divmod(rem, 60)
    parts = []
    if d:
        parts.append(f"{d}日")
    if h:
        parts.append(f"{h}時間")
    if m:
        parts.append(f"{m}分")
    if s and not d:
        parts.append(f"{s}秒")
    return "".join(parts) or "0秒"


class PollView(discord.ui.View):
    """ボタン投票。単一選択は投票先の変更・取り消しが可能。作成者はいつでも締め切れる。"""

    def __init__(self, question: str, options: list, multi: bool, hide: bool, owner_id: int):
        super().__init__(timeout=None)
        self.question = question
        self.options = options
        self.multi = multi
        self.hide = hide
        self.owner_id = owner_id
        self.closed = False
        self.votes: dict = {i: set() for i in range(len(options))}  # {選択肢番号: {user_id,...}}
        for i, label in enumerate(options):
            self.add_item(PollButton(i, label, len(options)))
        close_btn = discord.ui.Button(label="締め切る", emoji="🔒", style=discord.ButtonStyle.secondary)
        close_btn.callback = self.close_poll
        self.add_item(close_btn)

    def _result_text(self, show_counts: bool) -> str:
        lines = []
        for i, label in enumerate(self.options):
            n = len(self.votes[i])
            bar = ""
            if show_counts:
                total = sum(len(v) for v in self.votes.values()) or 1
                filled = round(n * 10 / total)
                bar = "\u2588" * filled + "\u2591" * (10 - filled) + " "
            lines.append(f"{POLL_COLORS[i]} {label[:80]}  {bar}{n if show_counts else '?'}票")
        return "\n".join(lines)

    async def _summary(self, interaction: discord.Interaction, closed: bool = False) -> None:
        total = sum(len(v) for v in self.votes.values())
        voters = len({u for v in self.votes.values() for u in v})
        e = make_embed("📊 投票" + ("(締め切り)" if closed else ""), color=YELLOW if closed else BLUE)
        e.add_field(name=self.question[:200],
                    value=self._result_text(show_counts=not self.hide or closed), inline=False)
        status = f"投票者: {voters}人 / 票数: {total}" if self.multi else f"投票者: {voters}人"
        if closed:
            e.set_footer(text=f"締め切りました。{status}")
        elif self.hide:
            e.set_footer(text=f"結果は締め切りまで非表示です。{status}")
        else:
            e.set_footer(text=status)
        await interaction.response.edit_message(embed=e, view=None if closed else self)
        if closed:
            self.closed = True
            self.stop()

    async def close_poll(self, interaction: discord.Interaction):
        if interaction.user.id != self.owner_id:
            return await eph(interaction, "⚠️ 投票の作成者だけが締め切れます。")
        await self._summary(interaction, closed=True)


class PollButton(discord.ui.Button):
    def __init__(self, index: int, label: str, count: int):
        super().__init__(label=f"{POLL_COLORS[index]} {label[:60]}", style=discord.ButtonStyle.secondary,
                         row=index // 5 if count > 5 else index)
        self.index = index

    async def callback(self, interaction: discord.Interaction):
        view: PollView = self.view
        if view.closed:
            return await eph(interaction, "⚠️ この投票は締め切られました。")
        uid = interaction.user.id
        if view.multi:
            votes = view.votes[self.index]
            if uid in votes:
                votes.discard(uid)
            else:
                votes.add(uid)
        else:
            already = uid in view.votes[self.index]
            for v in view.votes.values():
                v.discard(uid)
            if not already:  # 同じ選択肢をもう一度押したら取り消し
                view.votes[self.index].add(uid)
        await view._summary(interaction)


@bot.tree.command(name="poll", description="投票を作成します(ボタンで投票、自動締め切り)")
@app_commands.describe(
    question="質問",
    options="選択肢(スペース区切りで最大10個)。空白を含む選択肢は ダブルクォートで囲ってください",
    multi="複数選択を許可するか(既定: 1つだけ選択)",
    minutes="投票期間(分)。最大7日。0で無期限(作成者が締め切る)",
    hide="途中経過を隠す(締め切りまで票数を表示しない)",
)
@app_commands.checks.cooldown(2, 300)
async def poll_cmd(interaction: discord.Interaction, question: app_commands.Range[str, 1, 200],
                   options: str, multi: bool = False, minutes: app_commands.Range[int, 0, 10080] = 0,
                   hide: bool = False):
    opts = [o for o in (s.strip() for s in options.split()) if o]
    if len(opts) < 2:
        return await interaction.response.send_message(
            "❌ 選択肢は2つ以上指定してください。例: `/poll question:昼食は? options:\"ラーメン\" \"カレー\"",
            ephemeral=True)
    opts = opts[:POLL_MAX_OPTIONS]
    view = PollView(question, opts, multi, hide, interaction.user.id)
    e = make_embed("📊 投票", color=BLUE)
    e.add_field(name=question[:200], value=view._result_text(show_counts=not hide), inline=False)
    dur = f"約{_fmt_seconds(minutes * 60)}後に自動で締め切ります" if minutes else "作成者が締め切るまで投票できます"
    e.set_footer(text=("複数選択可 / " if multi else "1つだけ選択 / ") + dur + (" / 結果は締め切りまで非表示" if hide else ""))
    await interaction.response.send_message(embed=e, view=view)
    if minutes:
        async def _auto_close():
            await asyncio.sleep(minutes * 60)
            if view.closed:
                return
            view.closed = True
            try:
                msg = await interaction.channel.fetch_message((await interaction.original_response()).id)
                voters = len({u for v in view.votes.values() for u in v})
                e2 = make_embed("📊 投票(締め切り)", color=YELLOW)
                e2.add_field(name=question[:200], value=view._result_text(show_counts=True), inline=False)
                e2.set_footer(text=f"締め切りました。投票者: {voters}人")
                await msg.edit(embed=e2, view=None)
            except discord.HTTPException:
                pass
            view.stop()
        asyncio.create_task(_auto_close())


# ---- リマインダー ----

class Reminders:
    """リマインダーの保存と通知。{id: {user, channel, text, due}} をJSONに保存し、再起動後も届ける。"""

    def __init__(self, directory: str):
        self.path = os.path.join(directory, "reminders.json")
        self.data: dict = {}
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                log.exception("リマインダーの読み込みに失敗しました")
        self._dirty = False
        self._task: Optional[asyncio.Task] = None

    def save(self) -> None:
        self._dirty = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self.flush()
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._later())

    async def _later(self) -> None:
        while self._dirty:
            await asyncio.sleep(1.5)
            await self.flush_async()

    async def flush_async(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            await asyncio.get_running_loop().run_in_executor(None, self._write)
        except Exception:
            self._dirty = True
            log.exception("リマインダーの保存に失敗しました")

    def flush(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            self._write()
        except Exception:
            self._dirty = True
            log.exception("リマインダーの保存に失敗しました")

    def _write(self) -> None:
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, separators=(",", ":"))
        os.replace(tmp, self.path)

    def add(self, user_id: int, channel_id: int, text: str, due: float) -> str:
        rid = secrets.token_urlsafe(4)
        self.data[rid] = {"user": user_id, "channel": channel_id, "text": text, "due": due}
        self.save()
        return rid

    def remove(self, rid: str) -> Optional[dict]:
        rec = self.data.pop(rid, None)
        if rec:
            self.save()
        return rec

    def of_user(self, user_id: int) -> list:
        now = time.time()
        return sorted([(rid, r) for rid, r in self.data.items() if r["user"] == user_id and r["due"] > now],
                      key=lambda x: x[1]["due"])

    def due(self) -> list:
        now = time.time()
        return [(rid, r) for rid, r in self.data.items() if r["due"] <= now]


reminders = Reminders(DATA_DIR)
atexit.register(reminders.flush)


def _parse_remind_time(s: str) -> Optional[int]:
    """"30m" "2h" "1d" "90" "1h30m" を秒に変換。無効なら None。"""
    s = (s or "").strip().lower().replace("分", "m").replace("時間", "h").replace("日", "d").replace(" ", "")
    if not s:
        return None
    if s.isdigit():
        return int(s) * 60
    total, pos = 0, 0
    for m in re.finditer(r"(\d+)([mhd])", s):
        if m.start() != pos:
            return None
        pos = m.end()
        n, unit = int(m.group(1)), m.group(2).lower()
        total += n * (60 if unit == "m" else 3600 if unit == "h" else 86400)
    return total if pos == len(s) and total > 0 else None


async def _deliver_reminder(rid: str, rec: dict, late: bool = False) -> None:
    user = bot.get_user(rec["user"]) or await bot.fetch_user(rec["user"])
    e = make_embed("⏰ リマインダー", color=YELLOW)
    e.add_field(name="内容", value=rec["text"][:1000] or "(内容なし)", inline=False)
    if late:
        e.set_footer(text=f"BOTのオフライン中に予定時刻を過ぎていました(予定: {jst(rec['due'])})")
    if rec.get("channel"):
        e.add_field(name="元のチャンネル", value=f"<#{rec['channel']}>", inline=False)
    await try_dm(user, embed=e)
    reminders.remove(rid)


@tasks.loop(seconds=30)
async def remind_watch():
    for rid, rec in reminders.due():
        try:
            await _deliver_reminder(rid, rec)
        except Exception:
            log.exception("リマインダーの送信に失敗しました(id=%s)", rid)
            rec["due"] = time.time() + 300  # 再送は5分後。失敗が続く場合は本人が /remind cancel で削除
            reminders.save()


@remind_watch.before_loop
async def _before_remind_watch():
    await bot.wait_until_ready()
    # オフライン中に予定を過ぎた分も届ける
    for rid, rec in reminders.due():
        try:
            await _deliver_reminder(rid, rec, late=True)
        except Exception:
            log.exception("遅延リマインダーの送信に失敗しました(id=%s)", rid)
            rec["due"] = time.time() + 300
            reminders.save()


remind_group = app_commands.Group(name="remind", description="リマインダー(指定時間にDMでお知らせ)")


@remind_group.command(name="set", description="リマインダーを設定(指定時間後、DMで通知)")
@app_commands.describe(when="いつまで(例: 30m / 2h / 1d / 1h30m / 分数のみも可。最長30日)",
                       text="リマインドの内容")
async def remind_set(interaction: discord.Interaction, when: str, text: app_commands.Range[str, 1, 1000]):
    sec = _parse_remind_time(when)
    if not sec:
        return await interaction.response.send_message(
            "❌ 時間の指定が正しくありません。`30m` `2h` `1d` `1h30m` のように指定してください(分数だけ `90` も可)。",
            ephemeral=True)
    if sec > REMIND_MAX_SECONDS:
        return await interaction.response.send_message("❌ 最長は30日です。", ephemeral=True)
    if len(reminders.of_user(interaction.user.id)) >= REMIND_MAX_PER_USER:
        return await interaction.response.send_message(
            f"❌ リマインダーは1人あたり{REMIND_MAX_PER_USER}件までです。`/remind list` で確認し、`/remind cancel` で不要なものを消してください。",
            ephemeral=True)
    due = time.time() + sec
    rid = reminders.add(interaction.user.id, interaction.channel.id if interaction.channel else 0, text, due)
    await interaction.response.send_message(
        f"⏰ リマインダーを設定しました(ID: `{rid}`)\n**{_fmt_seconds(sec)}後** にDMでお知らせします。\n内容: {text[:500]}",
        ephemeral=True)


@remind_group.command(name="list", description="自分のリマインダー一覧")
async def remind_list(interaction: discord.Interaction):
    items = reminders.of_user(interaction.user.id)
    if not items:
        return await interaction.response.send_message("📭 設定中のリマインダーはありません。`/remind set` で追加できます。", ephemeral=True)
    lines = [f"`{rid}` — <t:{int(r['due'])}:R> / {r['text'][:60]}" for rid, r in items[:15]]
    if len(items) > 15:
        lines.append(f"ほか {len(items) - 15}件")
    await interaction.response.send_message("⏰ 設定中のリマインダー:\n" + "\n".join(lines), ephemeral=True)


@remind_group.command(name="cancel", description="リマインダーを取り消し")
@app_commands.describe(id="取り消すリマインダーのID(/remind list で確認)")
async def remind_cancel(interaction: discord.Interaction, id: str):
    rec = reminders.data.get(id.strip())
    if not rec or rec["user"] != interaction.user.id:
        return await interaction.response.send_message("❌ そのIDのリマインダーが見つかりません。`/remind list` で確認してください。", ephemeral=True)
    reminders.remove(id.strip())
    await interaction.response.send_message("✅ 取り消しました。", ephemeral=True)


# ═════════════════════════ サーバー運営(役職・申請・応募・ロール・ポイント) ═════════════════════════
# 役職(管理者〜一般スタッフ)ごとの権限管理 / 参加申請・スタッフ応募 / ロール管理 / ポイント・ランキング / 管理ログ。
# データは DATA_DIR/server_admin.json に保存される。/web のサーバー管理ページ(/web/manage)も、ここの処理を共通で使う。

NONE = discord.AllowedMentions.none()

RANK_NAMES = {5: "管理者", 4: "副管理者", 3: "幹部", 2: "モデレーター", 1: "一般スタッフ"}

# key: (既定の必要ランク, 説明)
PERMS = {
    "warn": (2, "警告を与える (/warn)"),
    "warnings": (1, "警告履歴を見る (/warnings)"),
    "unwarn": (3, "警告を1件取り消す (/unwarn)"),
    "clearwarns": (3, "警告を全消去 (/clearwarns)"),
    "timeout": (2, "タイムアウト (/timeout)"),
    "untimeout": (2, "タイムアウト解除 (/untimeout)"),
    "kick": (3, "キック (/kick)"),
    "ban": (4, "BAN (/ban)"),
    "unban": (4, "BAN解除 (/unban)"),
    "purge": (2, "メッセージ一括削除 (/purge)"),
    "slowmode": (2, "低速モード (/slowmode)"),
    "lock": (2, "チャンネルのロック・解除 (/lock /unlock)"),
    "role_add": (3, "ロール付与 (/role_add)"),
    "role_remove": (3, "ロール剥奪 (/role_remove)"),
    "role_grant": (3, "登録ロールの付与・剥奪 (/manage role_grant)"),
    "apply_review": (2, "参加申請の承認・却下"),
    "staff_review": (3, "スタッフ応募の審査(志望役職より上の役職が必要)"),
    "points_add": (2, "ポイント付与 (/points add)"),
    "points_remove": (3, "ポイント減算 (/points remove)"),
    "points_undo": (3, "ポイント履歴の取り消し (/points undo)"),
    "points_peek": (2, "他人のポイント履歴を見る"),
    "mvp": (4, "月間MVPの発表 (/points mvp)"),
    "audit_view": (3, "管理ログ・各種履歴の閲覧"),
    "rank_manage": (5, "役職・各種設定の変更(変更不可)"),
}
HEAVY = {"kick", "ban", "timeout", "purge"}
HEAVY_LIMIT, HEAVY_WINDOW = 5, 600

CAT_CHOICES = [app_commands.Choice(name=n, value=v) for v, n in (
    ("info", "情報共有"), ("article", "記事・投稿"), ("sns", "SNS運用"), ("ops", "運営活動"), ("other", "その他"))]
CAT_NAMES = {"info": "情報共有", "article": "記事・投稿", "sns": "SNS運用", "ops": "運営活動", "other": "その他",
             "auto": "自動", "undo": "取消"}

REGIONS = {
    "北海道": ["北海道"],
    "東北": ["青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県"],
    "関東": ["茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県"],
    "中部": ["新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県", "静岡県", "愛知県"],
    "近畿": ["三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県"],
    "中国": ["鳥取県", "島根県", "岡山県", "広島県", "山口県"],
    "四国": ["徳島県", "香川県", "愛媛県", "高知県"],
    "九州・沖縄": ["福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"],
}
PREF_TO_REGION = {p: r for r, ps in REGIONS.items() for p in ps}


def _norm_pref(s: str) -> str:
    s = re.sub(r"\s+", "", s or "")
    return s if s == "北海道" else (s[:-1] if s and s[-1] in "都府県" else s)


PREF_NORM = {_norm_pref(p): p for p in PREF_TO_REGION}


def match_pref(text: str) -> Optional[str]:
    """回答が都道府県名と完全に一致するときだけ返す(「京都」と「東京都」の部分一致を避ける)"""
    return PREF_NORM.get(_norm_pref((text or "").strip()))


LG_DEFAULTS = {
    "ranks": {"5": None, "4": None, "3": None, "2": None, "1": None},
    "perm": {},
    "slots": {},
    "temp_roles": [],
    "role_hist": [],
    "audit": [],
    "tickets": [],
    "apply": {
        "enabled": False, "panel_channel": None, "panel_message": None, "review_channel": None, "role": None,
        "title": "📝 参加申請",
        "text": "参加を希望される方は、下のボタンから申請してください。\n内容を確認し、スタッフが承認・却下します。結果はDMでお知らせします。",
        "questions": ["参加の動機を教えてください", "お住まいの都道府県(例: 福岡県)", "自己紹介・活動できる時間帯"],
        "cooldown_hours": 24, "counter": 0, "apps": {},
    },
    "staff": {
        "enabled": False, "panel_channel": None, "panel_message": None, "review_channel": None,
        "title": "🧑‍💼 運営スタッフ募集",
        "text": "一緒に運営してくれる仲間を募集しています。\n下のメニューから希望する役職を選んで応募してください。審査結果はDMでお知らせします。",
        "questions": ["志望動機", "これまでの経験・実績", "活動できる時間帯・頻度"],
        "cooldown_hours": 72, "counter": 0, "apps": {},
        "positions": {
            "info": {"label": "情報収集スタッフ", "rank": 1, "role": None, "enabled": True},
            "writer": {"label": "記事・投稿作成スタッフ", "rank": 1, "role": None, "enabled": True},
            "sns": {"label": "SNS運用スタッフ", "rank": 1, "role": None, "enabled": True},
            "discord": {"label": "Discord運営スタッフ", "rank": 1, "role": None, "enabled": True},
            "mod": {"label": "モデレーター", "rank": 2, "role": None, "enabled": True},
            "exec": {"label": "幹部", "rank": 3, "role": None, "enabled": True},
            "vice": {"label": "副管理者", "rank": 4, "role": None, "enabled": True},
        },
    },
    "points": {
        "balance": {}, "daily": {}, "log": [], "counter": 0,
        "max_award": 100, "staff_daily_budget": 300, "user_daily_cap": 200, "alert_threshold": 100,
        "auto_channels": [], "auto_points": 1, "auto_min_len": 30, "auto_cooldown": 120, "auto_daily_cap": 20,
        "min_member_days": 3,
        "used": {"date": "", "give": {}, "get": {}, "auto": {}},
        "mvp_channel": None, "mvp_role": None, "mvp_auto": True, "mvp_last": "", "mvp_hist": [],
    },
    "region": {"pref": {}, "region": {}, "panel_channel": None, "panel_message": None},
}

SEC = {"j": "apply", "s": "staff"}
LABEL = {"j": "参加申請", "s": "スタッフ応募"}


def _merge(base: dict, over: dict) -> dict:
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _merge(base[k], v)
        else:
            base[k] = v
    return base


def cap(lst: list, n: int) -> None:
    if len(lst) > n:
        del lst[:len(lst) - n]


class SrvAdmStore:
    SAVE_DELAY = 5.0

    def __init__(self, directory: str):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, "server_admin.json")
        self.data: dict = {}
        self._dirty = False
        self._task: Optional[asyncio.Task] = None
        self._lock = threading.Lock()
        self._flush_gate = asyncio.Lock()
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    raw = json.load(f)
                for gid, cfg in raw.items():
                    self.data[gid] = _merge(copy.deepcopy(LG_DEFAULTS), cfg)
            except Exception:
                raise RuntimeError("server_admin.json の読み込み失敗。原本は変更していません。") from None

    def get(self, gid: int) -> dict:
        k = str(gid)
        if k not in self.data:
            self.data[k] = copy.deepcopy(LG_DEFAULTS)
        return self.data[k]

    def save(self) -> None:
        self.ver = getattr(self, "ver", 0) + 1      # 変更の版番号(ランキングのキャッシュが「変わったか」の判定に使う)
        self._dirty = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self.flush()
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._later())

    async def _later(self) -> None:
        while self._dirty:
            await asyncio.sleep(self.SAVE_DELAY)
            await self.flush_async()

    def _dump(self) -> str:
        return json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))

    def _write(self, payload: str) -> None:
        with self._lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            _sync_parent(self.path)

    async def flush_async(self):
        return await _flush_store(self)

    def flush(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            self._write(self._dump())
        except Exception:
            self._dirty = True
            log.exception("server_admin.json の保存に失敗しました")


lg = SrvAdmStore(DATA_DIR)
atexit.register(lg.flush)


async def srvadm_flush() -> None:
    await lg.flush_async()


# ───────────────────────── 共通ヘルパー ─────────────────────────

async def eph(interaction: discord.Interaction, text: str) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True, allowed_mentions=NONE)
    else:
        await interaction.response.send_message(text, ephemeral=True, allowed_mentions=NONE)


def rname(r: int) -> str:
    return RANK_NAMES.get(r, "役職なし")


def can_post(ch, me: discord.Member) -> bool:
    p = ch.permissions_for(me)
    return p.view_channel and p.send_messages and p.embed_links


def dangerous(role: discord.Role) -> list:
    return [n for n in DANGEROUS_PERMS if getattr(role.permissions, n)]


def bot_can_grant(g: discord.Guild, role: Optional[discord.Role]) -> bool:
    me = g.me
    return bool(role and not role.is_default() and not role.managed and role < me.top_role
                and me.guild_permissions.manage_roles)


def jst(ts: float, fmt: str = "%m/%d %H:%M") -> str:
    return datetime.fromtimestamp(ts, JST).strftime(fmt)


# ───────────────────────── 共通の処理本体(スラッシュコマンドと /web の両方から使う) ─────────────────────────

class SrvAdmError(Exception):
    """利用者にそのまま見せるエラー(スラッシュコマンドとWebで共通)"""


def lg_guard(fn):
    """コマンドの中で起きた SrvAdmError を、本人にだけ見えるエラーメッセージとして返す"""
    @functools.wraps(fn)
    async def wrapper(interaction, *args, **kwargs):
        try:
            return await fn(interaction, *args, **kwargs)
        except SrvAdmError as e:
            await eph(interaction, f"❌ {e}")
    return wrapper


def need_rank(g: discord.Guild, m, key: str) -> None:
    r, n = rank_of(m), need(g.id, key)
    if r < n:
        raise SrvAdmError(f"この操作には「{rname(n)}」以上の役職が必要です。(あなた: {rname(r)})")


def _lgctx(g: discord.Guild, u):
    """role_problem() に渡すための、interaction の代わり"""
    return SimpleNamespace(guild=g, user=u)


def core_rank_set(g: discord.Guild, rank: int, role: Optional[discord.Role]) -> str:
    if rank not in RANK_NAMES:
        raise SrvAdmError("役職が正しくありません。")
    ranks = lg.get(g.id)["ranks"]
    if role:
        if role.is_default() or role.managed:
            raise SrvAdmError("@everyone やBOT管理のロールは指定できません。")
        for k, rid in ranks.items():
            if rid == role.id and int(k) != rank:
                raise SrvAdmError(f"そのロールはすでに「{rname(int(k))}」に設定されています。")
    ranks[str(rank)] = role.id if role else None
    lg.save()
    extra = "\n⚠️ このロールを持つ人は、BOTの全機能を操作できる管理者になります。ロールの付与権限は慎重に管理してください。" if role and rank == 5 else ""
    return f"✅ {rname(rank)}: {role.name if role else '解除'}{extra}"


async def core_perm_set(g: discord.Guild, actor, key: str, rank: Optional[int]) -> str:
    if key not in PERMS or key == "rank_manage":
        raise SrvAdmError("その機能は変更できません。候補から選んでください。")
    if rank is not None and rank not in RANK_NAMES:
        raise SrvAdmError("役職が正しくありません。")
    ov = lg.get(g.id)["perm"]
    if rank is not None:
        ov[key] = rank
    else:
        ov.pop(key, None)
    lg.save()
    await send_log(g, make_embed("🔑 権限の変更", f"`{key}` → {rname(need(g.id, key))}以上\n実行者: {actor}", YELLOW))
    return f"✅ `{key}` の必要役職: **{rname(need(g.id, key))}以上**"


def core_role_set(g: discord.Guild, user, name: str, role: discord.Role) -> str:
    name = (name or "").strip()
    if not 1 <= len(name) <= 20:
        raise SrvAdmError("登録名は1〜20文字で入力してください。")
    if p := role_problem(_lgctx(g, user), role, True):
        raise SrvAdmError(p)
    slots = lg.get(g.id)["slots"]
    if name not in slots and len(slots) >= 50:
        raise SrvAdmError("登録できるロールは50個までです。")
    slots[name] = role.id
    lg.save()
    return f"✅ 「{name}」= {role.name} を登録しました。`/manage role_grant` か、Webの「ロール」から付与できます。"


def core_role_unset(g: discord.Guild, name: str) -> str:
    if lg.get(g.id)["slots"].pop(name, None) is None:
        raise SrvAdmError("その登録名はありません。")
    lg.save()
    return f"✅ 「{name}」を登録から外しました。(Discord上のロールは消えません)"


async def core_role_grant(g: discord.Guild, actor, member: discord.Member, name: str, days: Optional[int]) -> str:
    c = lg.get(g.id)
    role = g.get_role(c["slots"].get(name) or 0)
    if not role:
        raise SrvAdmError("その登録名のロールがありません。登録ロールの一覧を確認してください。")
    if days is not None and not 1 <= days <= 365:
        raise SrvAdmError("日数は 1〜365 で指定してください。")
    if member.bot:
        raise SrvAdmError("BOTには付与できません。")
    if member.id == actor.id and rank_of(actor) < 5:
        raise SrvAdmError("自分自身には付与できません。")
    if err := role_grant_error(g, actor, role):
        raise SrvAdmError(err)
    async with _lock_for("role",g.id,member.id,role.id):
        existing = lg.get(g.id)["temp_roles"]
        if len(existing)>=5000 and not any(t["r"]==role.id and t["u"]==member.id for t in existing):
            raise SrvAdmError("期限管理の上限です。")
        try:
            await member.add_roles(role, reason=f"AZQ BOT ロール付与 by {actor}")
        except discord.HTTPException:
            raise SrvAdmError("付与に失敗しました。BOTの権限を確認してください。")
        c["temp_roles"] = [t for t in c["temp_roles"] if not (t["u"] == member.id and t["r"] == role.id)]
        if days:
            c["temp_roles"].append({"u": member.id, "r": role.id, "exp": time.time() + days * 86400, "by": actor.id})
        lg.save()
    await send_log(g, make_embed("🏷️ ロール付与", f"{member} (`{member.id}`) ← {role.name}\n実行者: {actor}"
                                 + (f"\n期限: {days}日後" if days else ""), GREEN))
    return f"✅ {member.display_name} に {role.name} を付与しました。" + (f"({days}日後に自動で外れます)" if days else "")


async def core_role_revoke(g: discord.Guild, actor, member: discord.Member, name: str) -> str:
    c = lg.get(g.id)
    role = g.get_role(c["slots"].get(name) or 0)
    if not role:
        raise SrvAdmError("その登録名のロールがありません。")
    if err := role_grant_error(g, actor, role):
        raise SrvAdmError(err)
    async with _lock_for("role",g.id,member.id,role.id):
        try:
            if role in member.roles:
                await member.remove_roles(role, reason=f"AZQ BOT ロール剥奪 by {actor}")
        except discord.HTTPException:
            raise SrvAdmError("剥奪に失敗しました。BOTの権限を確認してください。")
        c["temp_roles"] = [t for t in c["temp_roles"] if not (t["u"] == member.id and t["r"] == role.id)]
        lg.save()
    await send_log(g, make_embed("🏷️ ロール剥奪", f"{member} (`{member.id}`) ← {role.name}\n実行者: {actor}", YELLOW))
    return f"✅ {member.display_name} から {role.name} を外しました。"


def core_set_questions(g: discord.Guild, kind: str, questions) -> str:
    qs = [str(x).strip() for x in questions if str(x).strip()]
    if kind not in SEC or not 1 <= len(qs) <= 5 or any(len(x) > 45 for x in qs):
        raise SrvAdmError("質問は1〜5個、各45文字以内にしてください。")
    lg.get(g.id)[SEC[kind]]["questions"] = qs
    lg.save()
    return "✅ 質問を更新しました。(「都道府県」を含む質問の回答は、地域ロールの自動付与に使われます)"


async def core_apply_setup(g: discord.Guild, user, panel, review, role: discord.Role, cooldown: Optional[int]) -> str:
    if p := role_problem(_lgctx(g, user), role, True):
        raise SrvAdmError(f"承認ロール: {p}")
    if err := _setup_common(g, panel, review):
        raise SrvAdmError(err)
    if cooldown is not None and not 0 <= cooldown <= 720:
        raise SrvAdmError("再申請までの時間は 0〜720 時間で指定してください。")
    sec = lg.get(g.id)["apply"]
    sec.update(enabled=True, review_channel=review.id, role=role.id)
    if cooldown is not None:
        sec["cooldown_hours"] = cooldown
    try:
        await lg_post_panel(g, "j", panel)
    except discord.HTTPException:
        sec["enabled"] = False
        lg.save()
        raise SrvAdmError("パネルを送信できませんでした。BOTの権限を確認してください。")
    lg.save()
    return (f"✅ 参加申請を有効化しました。\nパネル: #{panel.name} / 審査: #{review.name} / 承認ロール: {role.name}\n"
            "質問の変更は `/apply questions` かWebから、履歴は `/apply history` です。" + _privacy_note(g, review))


async def core_apply_disable(g: discord.Guild) -> str:
    lg.get(g.id)["apply"]["enabled"] = False
    await lg_delete_panel(g, "j")
    lg.save()
    return "✅ 参加申請を無効化しました。(審査待ちの申請は、審査チャンネルやWebから処理できます)"


async def core_staff_setup(g: discord.Guild, panel, review, cooldown: Optional[int]) -> str:
    if err := _setup_common(g, panel, review):
        raise SrvAdmError(err)
    if cooldown is not None and not 0 <= cooldown <= 720:
        raise SrvAdmError("再応募までの時間は 0〜720 時間で指定してください。")
    c = lg.get(g.id)
    sec = c["staff"]
    sec.update(enabled=True, review_channel=review.id)
    if cooldown is not None:
        sec["cooldown_hours"] = cooldown
    try:
        await lg_post_panel(g, "s", panel)
    except discord.HTTPException:
        sec["enabled"] = False
        lg.save()
        raise SrvAdmError("パネルを送信できませんでした。BOTの権限を確認してください。")
    lg.save()
    noroles = [p["label"] for p in sec["positions"].values()
               if p["enabled"] and not p["role"] and not (p["rank"] >= 2 and c["ranks"].get(str(p["rank"])))]
    warn = ("\n⚠️ 次の役職は付与ロールが未設定です(合格にできません): " + " / ".join(noroles) + "\n`/staffapp position` かWebの「スタッフ応募」、`/manage rank_set` で設定してください。") if noroles else ""
    return (f"✅ スタッフ応募を有効化しました。\nパネル: #{panel.name} / 審査: #{review.name}\n"
            "審査できる役職: 一般職・モデレーターは幹部以上 / 幹部は副管理者以上 / 副管理者は管理者のみ" + warn + _privacy_note(g, review))


async def core_staff_disable(g: discord.Guild) -> str:
    lg.get(g.id)["staff"]["enabled"] = False
    await lg_delete_panel(g, "s")
    lg.save()
    return "✅ スタッフ応募を無効化しました。"


async def core_staff_position(g: discord.Guild, user, key: str, role: Optional[discord.Role], label: Optional[str],
                              enabled: Optional[bool], clear_role: bool) -> str:
    pos = lg.get(g.id)["staff"]["positions"].get(key)
    if not pos:
        raise SrvAdmError("その役職はありません。候補から選んでください。")
    if label is not None and not 1 <= len(label) <= 40:
        raise SrvAdmError("表示名は1〜40文字で入力してください。")
    warn = ""
    if role:
        if p := role_problem(_lgctx(g, user), role, False):
            raise SrvAdmError(p)
        pos["role"] = role.id
        if bad := dangerous(role):
            warn = "\n⚠️ このロールには強い権限が含まれています: " + ", ".join(bad)
    elif clear_role:
        pos["role"] = None
    if label:
        pos["label"] = label
    if enabled is not None:
        pos["enabled"] = enabled
    lg.save()
    await refresh_staff_panel(g)
    r = g.get_role(pos["role"]) if pos["role"] else None
    return f"✅ {pos['label']} (`{key}`): ロール {r.name if r else '未設定'} / 募集 {'ON' if pos['enabled'] else 'OFF'} / 役職ランク {rname(pos['rank'])}" + warn


async def core_region_create(g: discord.Guild, include_prefectures: bool) -> str:
    if not g.me.guild_permissions.manage_roles:
        raise SrvAdmError("BOTに「ロールの管理」権限がありません。")
    reg = lg.get(g.id)["region"]
    names = list(REGIONS) + (list(PREF_TO_REGION) if include_prefectures else [])
    existing = {r.name: r for r in g.roles if not r.managed and not r.is_default()}
    todo = [n for n in names if n not in existing]
    if len(g.roles) + len(todo) > 245:
        raise SrvAdmError(f"ロール数の上限(250)に近いため作成できません。(現在 {len(g.roles)} + 新規 {len(todo)})")
    created, skipped, failed = 0, [], 0
    for n in names:
        role = existing.get(n)
        if role is not None and dangerous(role):
            skipped.append(n)
            continue
        if role is None:
            try:
                role = await g.create_role(name=n, reason="AZQ BOT 地域ロール作成")
                created += 1
                await asyncio.sleep(0.5)
            except discord.HTTPException:
                failed += 1
                continue
        (reg["region"] if n in REGIONS else reg["pref"])[n] = role.id
    lg.save()
    return (f"✅ 作成 {created}件 / 登録済み {len(reg['region'])}地方・{len(reg['pref'])}都道府県"
            + (f"\n⚠️ 強い権限を持つ同名ロールは使いません: {', '.join(skipped)}" if skipped else "")
            + (f"\n⚠️ 作成に失敗: {failed}件" if failed else "")
            + "\n次に、選択パネルを設置してください。")


async def core_region_panel(g: discord.Guild, channel) -> str:
    if not can_post(channel, g.me):
        raise SrvAdmError(f"BOTが #{channel.name} に送信できません。")
    reg = lg.get(g.id)["region"]
    if not reg["pref"] and not reg["region"]:
        raise SrvAdmError("先に地域ロールを作成してください。")
    await lg_delete_panel(g, "r")
    e = make_embed("📍 地域ロール", "お住まいの地方 → 都道府県の順に選ぶと、地域ロールが付与されます。\n選び直すと自動で付け替わります。", BLUE)
    try:
        msg = await channel.send(embed=e, view=RegionPanelView())
    except discord.HTTPException:
        raise SrvAdmError("パネルを送信できませんでした。")
    reg["panel_channel"], reg["panel_message"] = channel.id, msg.id
    lg.save()
    return f"✅ #{channel.name} に設置しました。"


def core_region_set_role(g: discord.Guild, user, name: str, role: discord.Role) -> str:
    if name not in REGIONS and name not in PREF_TO_REGION:
        raise SrvAdmError("地方・都道府県の名前を候補から選んでください。")
    if p := role_problem(_lgctx(g, user), role, True):
        raise SrvAdmError(p)
    reg = lg.get(g.id)["region"]
    (reg["region"] if name in REGIONS else reg["pref"])[name] = role.id
    lg.save()
    return f"✅ {name} = {role.name}"


async def core_points_add(g: discord.Guild, actor, member: discord.Member, amount: int, reason: str, cat: str):
    if not 1 <= amount <= 100000:
        raise SrvAdmError("ポイントは 1〜100000 で指定してください。")
    reason = (reason or "").strip()
    if not 1 <= len(reason) <= 100:
        raise SrvAdmError("理由は1〜100文字で入力してください。")
    if cat not in CAT_NAMES or cat in ("auto", "undo"):
        cat = "other"
    if err := award_error(g, actor, member, amount, reason):
        raise SrvAdmError(err)
    ent = apply_points(g.id, member.id, amount, reason, actor.id, cat)
    p = lg.get(g.id)["points"]
    used = _used(p)
    used["give"][str(actor.id)] = used["give"].get(str(actor.id), 0) + amount
    used["get"][str(member.id)] = used["get"].get(str(member.id), 0) + amount
    lg.save()
    await send_log(g, make_embed("💰 ポイント付与" + (" (高額)" if amount >= p["alert_threshold"] else ""),
                                 f"{member} (`{member.id}`) +{amount}pt [#{ent['id']}]\n付与: {actor} (`{actor.id}`)\n理由: {reason}",
                                 YELLOW if amount >= p["alert_threshold"] else GREEN))
    return ent, p["balance"].get(str(member.id), 0)


async def core_points_remove(g: discord.Guild, actor, member: discord.Member, amount: int, reason: str):
    if not 1 <= amount <= 100000:
        raise SrvAdmError("ポイントは 1〜100000 で指定してください。")
    reason = (reason or "").strip()
    if not 1 <= len(reason) <= 100:
        raise SrvAdmError("理由は1〜100文字で入力してください。")
    if member.bot:
        raise SrvAdmError("BOTは対象にできません。")
    if err := rank_conflict(actor, member):
        raise SrvAdmError(err)
    ent = apply_points(g.id, member.id, -amount, reason, actor.id, "other")
    if not ent:
        raise SrvAdmError("そのメンバーのポイントは0です。")
    await send_log(g, make_embed("➖ ポイント減算", f"{member} (`{member.id}`) {ent['d']}pt [#{ent['id']}]\n実行者: {actor} (`{actor.id}`)\n理由: {reason}", YELLOW))
    return ent, lg.get(g.id)["points"]["balance"].get(str(member.id), 0)


async def core_points_undo(g: discord.Guild, actor, entry_id: int) -> str:
    p = lg.get(g.id)["points"]
    ent = next((e for e in reversed(p["log"]) if e["id"] == entry_id), None)
    if not ent:
        raise SrvAdmError("その履歴は見つかりません。(古い履歴は削除されます)")
    if ent.get("x") or ent["cat"] == "undo":
        raise SrvAdmError("すでに取り消し済み、または取り消しの履歴です。")
    target = g.get_member(ent["u"])
    if target and (err := rank_conflict(actor, target)):
        raise SrvAdmError(err)
    res = apply_points(g.id, ent["u"], -ent["d"], f"取消 #{entry_id}", actor.id, "undo")
    ent["x"] = True
    lg.save()
    await send_log(g, make_embed("↩️ ポイント取消", f"#{entry_id} <@{ent['u']}> {ent['d']:+d}pt\n実行者: {actor}", YELLOW))
    return f"↩️ #{entry_id} を取り消しました。" + ("" if res else "(残高が足りず、残高は変わりませんでした)")


POINT_RANGES = {"max_award": (1, 100000), "staff_daily_budget": (1, 1000000), "user_daily_cap": (1, 1000000),
                "alert_threshold": (1, 1000000), "auto_points": (0, 100), "auto_min_len": (1, 500), "auto_cooldown": (10, 86400),
                "auto_daily_cap": (1, 10000), "min_member_days": (0, 365)}


async def core_points_config(g: discord.Guild, user, vals: dict, mvp_channel=None, mvp_role=None,
                             ch_add=None, ch_remove=None) -> str:
    p = lg.get(g.id)["points"]
    changed = []
    if mvp_channel and not can_post(mvp_channel, g.me):
        raise SrvAdmError(f"BOTが #{mvp_channel.name} に送信できません。")
    if mvp_role and (pr := role_problem(_lgctx(g, user), mvp_role, True)):
        raise SrvAdmError(f"MVPロール: {pr}")
    for key, (lo, hi) in POINT_RANGES.items():
        v = vals.get(key)
        if v is None:
            continue
        if not isinstance(v, int) or isinstance(v, bool) or not lo <= v <= hi:
            raise SrvAdmError(f"`{key}` は {lo}〜{hi} の数字で指定してください。")
        p[key] = v
        changed.append(f"`{key}` = `{v}`")
    if vals.get("mvp_auto") is not None:
        p["mvp_auto"] = bool(vals["mvp_auto"])
        changed.append(f"`mvp_auto` = `{p['mvp_auto']}`")
    if mvp_channel:
        p["mvp_channel"] = mvp_channel.id
        changed.append(f"`mvp_channel` = #{mvp_channel.name}")
    if mvp_role:
        p["mvp_role"] = mvp_role.id
        changed.append(f"`mvp_role` = {mvp_role.name}")
    if ch_add and ch_add.id not in p["auto_channels"]:
        if len(p["auto_channels"]) >= 50:
            raise SrvAdmError("自動付与のチャンネルは50個までです。")
        p["auto_channels"].append(ch_add.id)
        changed.append(f"自動付与に追加: #{ch_add.name}")
    if ch_remove and ch_remove.id in p["auto_channels"]:
        p["auto_channels"].remove(ch_remove.id)
        changed.append(f"自動付与から除外: #{ch_remove.name}")
    if not changed:
        autos = " ".join(f"#{c.name}" for c in (g.get_channel(i) for i in p["auto_channels"]) if c) or "なし"
        mch = g.get_channel(p["mvp_channel"]) if p["mvp_channel"] else None
        return (f"**現在の設定**\n付与上限 {p['max_award']}pt/回・スタッフ {p['staff_daily_budget']}pt/日・受取 {p['user_daily_cap']}pt/日\n"
                f"自動付与: {p['auto_points']}pt/回(最低{p['auto_min_len']}文字・{p['auto_cooldown']}秒間隔・上限{p['auto_daily_cap']}pt/日・参加{p['min_member_days']}日以上)\n対象: {autos}\n"
                f"MVP: {('#' + mch.name) if mch else '未設定'} / 自動発表 {'ON' if p['mvp_auto'] else 'OFF'}")
    lg.save()
    return "✅ 更新しました:\n" + "\n".join(changed)


async def core_mvp(g: discord.Guild, month: Optional[str], channel) -> str:
    first = datetime.now(JST).replace(day=1)
    ym = (month or (first - timedelta(days=1)).strftime("%Y-%m")).strip()
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", ym) or ym > first.strftime("%Y-%m"):
        raise SrvAdmError("月は `2026-09` の形式で、未来でない月を指定してください。")
    ok, msg = await announce_mvp(g, ym, channel)
    return ("✅ " if ok else "⚠️ ") + msg


# ───────────────────────── 役職(権限)管理 ─────────────────────────

class RankError(app_commands.CheckFailure):
    """役職が足りないときのエラー(メッセージをそのままユーザーに見せる)"""


def rank_of(member) -> int:
    """サーバーオーナーと Discord の管理者権限を持つ人は、常に管理者(5)として扱う(締め出し防止)"""
    if not isinstance(member, discord.Member):
        return 0
    g = member.guild
    if member.id == g.owner_id or member.guild_permissions.administrator:
        return 5
    ids = {r.id for r in member.roles}
    best = 0
    for k, rid in lg.get(g.id)["ranks"].items():
        if rid and rid in ids:
            best = max(best, int(k))
    return best


def need(gid: int, key: str) -> int:
    if key == "rank_manage":
        return 5
    try:
        return int(lg.get(gid)["perm"].get(key, PERMS[key][0]))
    except (KeyError, ValueError):
        return 5


def rank_conflict(actor, target) -> Optional[str]:
    """自分と同位以上の役職の人には、処罰やポイント減算ができない"""
    if not isinstance(actor, discord.Member) or not isinstance(target, discord.Member):
        return None
    if actor.id == actor.guild.owner_id:
        return None
    tr = rank_of(target)
    if tr > 0 and tr >= rank_of(actor):
        return f"あなたと同位以上の役職({rname(tr)})のメンバーには実行できません。"
    return None


_heavy: dict = defaultdict(deque)


def perm_check(key: str):
    async def pred(interaction: discord.Interaction) -> bool:
        if interaction.guild is None:
            raise app_commands.NoPrivateMessage()
        r, n = rank_of(interaction.user), need(interaction.guild.id, key)
        if r < n:
            raise RankError(f"❌ この操作には「{rname(n)}」以上の役職が必要です。(あなた: {rname(r)})")
        if key in HEAVY and r < 5:
            now, k = time.time(), (interaction.guild.id, interaction.user.id)
            dq = _heavy[k]
            while dq and now - dq[0] > HEAVY_WINDOW:
                dq.popleft()
            if len(dq) >= HEAVY_LIMIT:
                e = make_embed("🚨 処罰コマンドの連続実行", f"{interaction.user.mention} (`{interaction.user.id}`) が "
                                 f"{HEAVY_WINDOW // 60}分以内に {HEAVY_LIMIT}回以上 `/{key}` 系を実行しようとしたため制限しました。", RED)
                asyncio.create_task(send_log(interaction.guild, e))
                raise RankError("⏳ 短時間に処罰コマンドを実行しすぎです。しばらく待ってください。(誤操作・乗っ取り対策)")
            dq.append(now)
        return True
    return app_commands.check(pred)


# ───────────────────────── 管理ログ(永続) ─────────────────────────

SKIP_TITLES = ("🗑️ メッセージ削除", "✏️ メッセージ編集")
SKIP_FIELDS = {"内容", "編集前", "編集後"}


def record_log(gid: int, embed: discord.Embed) -> None:
    """send_log に流れた管理ログを、再起動後も見られるよう保存する(メッセージ本文は保存しない)"""
    if lg is None:
        return
    title = embed.title or ""
    if title.startswith(SKIP_TITLES):
        return
    parts = [embed.description] if embed.description else []
    parts += [f"{f.name}: {f.value}" for f in embed.fields if f.name not in SKIP_FIELDS]
    a = lg.get(gid)["audit"]
    a.append({"t": int(time.time()), "title": title[:60], "text": " | ".join(parts).replace("\n", " / ")[:400]})
    cap(a, 2000)
    lg.save()


def record_ticket_close(gid: int, info: dict, closer, reason: Optional[str]) -> None:
    if lg is None:
        return
    h = lg.get(gid)["tickets"]
    h.append({"n": info.get("number"), "owner": info.get("owner"), "subject": info.get("subject", ""),
              "claimed": info.get("claimed_by"), "created": info.get("created"), "closed": int(time.time()),
              "by": closer.id if closer else None, "why": (reason or "")[:200]})
    cap(h, 3000)
    lg.save()


# ───────────────────────── コマンド群の定義 ─────────────────────────

srvadm_group = app_commands.Group(name="manage", description="役職・ロール・履歴の管理(サーバー運営)", guild_only=True)
apply_group = app_commands.Group(name="apply", description="参加申請の設定・履歴", guild_only=True)
staff_group = app_commands.Group(name="staffapp", description="スタッフ応募の設定・履歴", guild_only=True)
points_group = app_commands.Group(name="points", description="ポイントの付与・確認・設定", guild_only=True)
region_group = app_commands.Group(name="region", description="地域(都道府県)ロールの設定", guild_only=True)


# ── 役職 ──

@srvadm_group.command(name="rank_set", description="役職に対応するDiscordロールを設定(roleを省略すると解除)")
@app_commands.describe(rank="役職", role="その役職として扱うロール")
@app_commands.choices(rank=[app_commands.Choice(name=n, value=k) for k, n in RANK_NAMES.items()])
@perm_check("rank_manage")
@lg_guard
async def lg_rank_set(interaction: discord.Interaction, rank: app_commands.Choice[int], role: Optional[discord.Role] = None):
    await eph(interaction, core_rank_set(interaction.guild, rank.value, role))


@srvadm_group.command(name="rank_show", description="役職とロールの対応・あなたの役職を表示")
@perm_check("audit_view")
async def lg_rank_show(interaction: discord.Interaction):
    g = interaction.guild
    ranks = lg.get(g.id)["ranks"]
    e = make_embed("🎖️ 役職一覧", color=BLUE)
    for k in ("5", "4", "3", "2", "1"):
        role = g.get_role(ranks[k]) if ranks[k] else None
        e.add_field(name=rname(int(k)), value=f"{role.mention} ({len(role.members)}人)" if role else "未設定")
    e.add_field(name="あなたの役職", value=rname(rank_of(interaction.user)), inline=False)
    e.set_footer(text="サーバーオーナーとDiscordの管理者権限を持つ人は、常に管理者として扱われます")
    await interaction.response.send_message(embed=e, ephemeral=True, allowed_mentions=NONE)


@srvadm_group.command(name="perm_list", description="機能ごとの必要役職を表示")
@perm_check("audit_view")
async def lg_perm_list(interaction: discord.Interaction):
    ov = lg.get(interaction.guild.id)["perm"]
    lines = [f"`{k}` {desc} → **{rname(need(interaction.guild.id, k))}以上**" + (" *(変更済み)*" if k in ov else "")
             for k, (_, desc) in PERMS.items()]
    e = make_embed("🔑 機能ごとの権限", color=BLUE)
    e.add_field(name="運用", value="\n".join(lines[:12]), inline=False)
    e.add_field(name="運用(続き)", value="\n".join(lines[12:]), inline=False)
    e.set_footer(text="変更は /manage perm_set (管理者のみ)")
    await interaction.response.send_message(embed=e, ephemeral=True)


@srvadm_group.command(name="perm_set", description="機能ごとの必要役職を変更(rankを省略すると既定に戻す)")
@app_commands.describe(key="機能", rank="必要な役職")
@app_commands.choices(rank=[app_commands.Choice(name=f"{n}以上", value=k) for k, n in RANK_NAMES.items()])
@perm_check("rank_manage")
@lg_guard
async def lg_perm_set(interaction: discord.Interaction, key: str, rank: Optional[app_commands.Choice[int]] = None):
    await eph(interaction, await core_perm_set(interaction.guild, interaction.user, key, rank.value if rank else None))


@lg_perm_set.autocomplete("key")
async def _perm_key_ac(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=f"{k} - {d}"[:100], value=k) for k, (_, d) in PERMS.items()
            if k != "rank_manage" and (current.lower() in k or current in d)][:25]


# ── 登録ロール(メンバー・情報提供者・スタッフ など) ──

async def _slot_ac(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=n, value=n) for n in lg.get(interaction.guild.id)["slots"] if current.lower() in n.lower()][:25]


@srvadm_group.command(name="role_set", description="管理するロールに名前を付けて登録(例: メンバー / 情報提供者)")
@app_commands.describe(name="登録名(20文字まで)", role="Discordのロール")
@perm_check("rank_manage")
@lg_guard
async def lg_role_set(interaction: discord.Interaction, name: app_commands.Range[str, 1, 20], role: discord.Role):
    await eph(interaction, core_role_set(interaction.guild, interaction.user, name, role))


@srvadm_group.command(name="role_unset", description="登録したロールを登録から外す(Discord上のロールは消えません)")
@perm_check("rank_manage")
@lg_guard
async def lg_role_unset(interaction: discord.Interaction, name: str):
    await eph(interaction, core_role_unset(interaction.guild, name))


@srvadm_group.command(name="role_list", description="登録ロールと期限つき付与の一覧")
@perm_check("audit_view")
async def lg_role_list(interaction: discord.Interaction):
    g = interaction.guild
    c = lg.get(g.id)
    lines = [f"・**{n}** = " + (g.get_role(r).mention if g.get_role(r) else "(削除済み)") for n, r in c["slots"].items()]
    e = make_embed("🏷️ 登録ロール", "\n".join(lines) or "未登録です。`/manage role_set` で登録してください。", BLUE)
    if c["temp_roles"]:
        now = time.time()
        e.add_field(name=f"期限つき付与 ({len(c['temp_roles'])}件)", value="\n".join(
            f"<@{t['u']}> <@&{t['r']}> <t:{int(t['exp'])}:R>" for t in sorted(c["temp_roles"], key=lambda t: t["exp"])[:15]), inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True, allowed_mentions=NONE)


def role_grant_error(g: discord.Guild, u, role: discord.Role) -> Optional[str]:
    if role.is_default() or role.managed:
        return "そのロールは操作できません。"
    if not bot_can_grant(g, role):
        return "BOTがそのロールを操作できません。(「ロールの管理」権限・ロールの順位を確認してください)"
    if u.id != g.owner_id and role >= u.top_role:
        return "あなたと同位以上のロールは操作できません。"
    if dangerous(role):
        return "危険な権限を含むロールは、この機能では操作できません。"
    ur = rank_of(u)
    for k, rid in lg.get(g.id)["ranks"].items():
        if rid == role.id and int(k) >= ur and u.id != g.owner_id:
            return "自分と同位以上の役職ロールは、付与も剥奪もできません。"
    return None


@srvadm_group.command(name="role_grant", description="登録ロールをメンバーに付与します(期限も指定できます)")
@app_commands.describe(member="対象メンバー", name="登録名", days="この日数が過ぎたら自動で外す(省略=外さない)")
@perm_check("role_grant")
@lg_guard
async def lg_role_grant(interaction: discord.Interaction, member: discord.Member, name: str,
                        days: Optional[app_commands.Range[int, 1, 365]] = None):
    await interaction.response.defer(ephemeral=True)
    msg = await core_role_grant(interaction.guild, interaction.user, member, name, days)
    await interaction.followup.send(msg, ephemeral=True, allowed_mentions=NONE)


@srvadm_group.command(name="role_revoke", description="登録ロールをメンバーから外します")
@perm_check("role_grant")
@lg_guard
async def lg_role_revoke(interaction: discord.Interaction, member: discord.Member, name: str):
    await interaction.response.defer(ephemeral=True)
    msg = await core_role_revoke(interaction.guild, interaction.user, member, name)
    await interaction.followup.send(msg, ephemeral=True, allowed_mentions=NONE)


lg_role_unset.autocomplete("name")(_slot_ac)
lg_role_grant.autocomplete("name")(_slot_ac)
lg_role_revoke.autocomplete("name")(_slot_ac)


# ── 履歴の閲覧 ──

def _lines_embed(title: str, lines: list, color: int = BLUE) -> discord.Embed:
    out, size = [], 0
    for ln in lines:
        if size + len(ln) + 1 > 3900:
            out.append("…(以降省略)")
            break
        out.append(ln)
        size += len(ln) + 1
    return make_embed(title, "\n".join(out) or "記録はありません。", color)


@srvadm_group.command(name="role_history", description="ロール変更の履歴を表示します")
@app_commands.describe(member="このメンバーのみ", count="表示件数(1〜30)")
@perm_check("audit_view")
async def lg_role_history(interaction: discord.Interaction, member: Optional[discord.User] = None,
                          count: app_commands.Range[int, 1, 30] = 15):
    h = [x for x in lg.get(interaction.guild.id)["role_hist"] if not member or x["u"] == member.id]
    lines = []
    for x in reversed(h[-count:]):
        ch = " ".join([f"➕<@&{r}>" for r in x["add"]] + [f"➖<@&{r}>" for r in x["rem"]])
        by = f"<@{x['by']}>" if x.get("by") else "不明"
        lines.append(f"<t:{x['t']}:f> <@{x['u']}> {ch}\n　実行: {by}" + (f" / {x['why'][:60]}" if x.get("why") else ""))
    await interaction.response.send_message(embed=_lines_embed("🏷️ ロール変更履歴", lines), ephemeral=True, allowed_mentions=NONE)


@srvadm_group.command(name="ticket_history", description="チケットの対応履歴を表示します")
@app_commands.describe(member="このメンバーが作成したチケットのみ", count="表示件数(1〜30)")
@perm_check("audit_view")
async def lg_ticket_history(interaction: discord.Interaction, member: Optional[discord.User] = None,
                            count: app_commands.Range[int, 1, 30] = 15):
    h = [x for x in lg.get(interaction.guild.id)["tickets"] if not member or x["owner"] == member.id]
    lines = []
    for x in reversed(h[-count:]):
        claim = f" 担当<@{x['claimed']}>" if x.get("claimed") else ""
        by = f"<@{x['by']}>" if x.get("by") else "自動"
        lines.append(f"**#{(x.get('n') or 0):04d}** <@{x['owner']}>{claim} / {x.get('subject', '')[:40]}\n　<t:{x['closed']}:f> クローズ {by}"
                     + (f" / {x['why'][:50]}" if x.get("why") else ""))
    await interaction.response.send_message(embed=_lines_embed("🎫 チケット対応履歴", lines), ephemeral=True, allowed_mentions=NONE)


@srvadm_group.command(name="log", description="保存されている管理ログ(処罰・認証・参加退出など)を表示します")
@app_commands.describe(count="表示件数(1〜30)", keyword="この文字を含むものだけ(例: Ban / Timeout / 参加)", export="全件(最大2000件)をテキストで出力")
@perm_check("audit_view")
async def lg_log(interaction: discord.Interaction, count: app_commands.Range[int, 1, 30] = 15,
                 keyword: Optional[str] = None, export: bool = False):
    h = lg.get(interaction.guild.id)["audit"]
    if keyword:
        k = keyword.lower()
        h = [x for x in h if k in x["title"].lower() or k in x["text"].lower()]
    if export:
        txt = "\n".join(f"[{jst(x['t'], '%Y-%m-%d %H:%M:%S')} JST] {x['title']} {x['text']}" for x in h) or "(記録なし)"
        return await interaction.response.send_message(file=discord.File(io.BytesIO(txt.encode("utf-8")), filename="admin_log.txt"),
                                                       ephemeral=True)
    lines = [f"<t:{x['t']}:f> **{x['title']}** {x['text'][:160]}" for x in reversed(h[-count:])]
    await interaction.response.send_message(embed=_lines_embed("📜 管理ログ", lines, GRAY), ephemeral=True, allowed_mentions=NONE)


# ───────────────────────── 申請・応募(共通) ─────────────────────────

def _find_pending(sec: dict, uid: int) -> bool:
    return any(a["u"] == uid and a["st"] in ("pending", "processing") for a in sec["apps"].values())


def _cooldown_left(sec: dict, uid: int) -> float:
    last = max((a.get("rt") or 0 for a in sec["apps"].values() if a["u"] == uid and a["st"] == "rejected"), default=0)
    return last + sec["cooldown_hours"] * 3600 - time.time() if last else 0


def _trim_apps(sec: dict) -> None:
    apps = sec["apps"]
    if len(apps) > 5000:
        for k in list(apps)[:len(apps) - 5000]:
            if apps[k]["st"] not in ("pending", "processing"):
                apps.pop(k, None)


def review_need(gid: int, kind: str, rec: dict) -> int:
    base = need(gid, "apply_review" if kind == "j" else "staff_review")
    if kind == "s":
        pos = lg.get(gid)["staff"]["positions"].get(rec.get("pos") or "")
        base = max(base, min(5, (pos["rank"] if pos else 1) + 1))
    return base


def review_embed(g: discord.Guild, kind: str, rec: dict) -> discord.Embed:
    st = rec["st"]
    color = {"pending": BLUE, "processing": YELLOW, "approved": GREEN, "rejected": RED}.get(st, GRAY)
    e = make_embed(f"📝 {LABEL[kind]} #{rec['id']:04d}", color=color)
    e.add_field(name="申請者", value=f"<@{rec['u']}> (`{rec['u']}`)")
    if kind == "s":
        pos = lg.get(g.id)["staff"]["positions"].get(rec.get("pos") or "")
        e.add_field(name="志望役職", value=pos["label"] if pos else str(rec.get("pos")))
    mem = g.get_member(rec["u"])
    if mem:
        e.add_field(name="アカウント作成", value=discord.utils.format_dt(mem.created_at, "R"))
        if mem.joined_at:
            e.add_field(name="サーバー参加", value=discord.utils.format_dt(mem.joined_at, "R"))
    for q, a in rec["ans"]:
        e.add_field(name=q[:250], value=(a or "(未入力)")[:700], inline=False)
    if st == "approved":
        s = f"✅ 承認 by <@{rec['by']}> <t:{rec['rt']}:R>"
    elif st == "rejected":
        s = f"❌ 却下 by <@{rec['by']}> <t:{rec['rt']}:R>\n理由: {rec.get('why') or 'なし'}"
    elif st == "processing":
        s = "⌛ 処理中…"
    else:
        s = f"⏳ 審査待ち(審査できる役職: {rname(review_need(g.id, kind, rec))}以上)"
    e.add_field(name="状態", value=s, inline=False)
    return e


class ReviewButton(discord.ui.DynamicItem[discord.ui.Button],
                   template=r"azq:lg:rv:(?P<kind>[js]):(?P<act>ok|ng):(?P<id>[0-9]+)"):
    def __init__(self, kind: str, act: str, aid: int):
        super().__init__(discord.ui.Button(
            label="承認" if act == "ok" else "却下", emoji="✅" if act == "ok" else "❌",
            style=discord.ButtonStyle.success if act == "ok" else discord.ButtonStyle.danger,
            custom_id=f"azq:lg:rv:{kind}:{act}:{aid}"))
        self.kind, self.act, self.aid = kind, act, aid

    @classmethod
    async def from_custom_id(cls, interaction: discord.Interaction, item: discord.ui.Button, match, /):
        return cls(match["kind"], match["act"], int(match["id"]))

    async def callback(self, interaction: discord.Interaction):
        await review_click(interaction, self.kind, self.act, self.aid)


def review_view(kind: str, aid: int) -> discord.ui.View:
    v = discord.ui.View(timeout=None)
    v.add_item(ReviewButton(kind, "ok", aid))
    v.add_item(ReviewButton(kind, "ng", aid))
    return v


def review_perm_error(g: discord.Guild, kind: str, rec: dict, m) -> Optional[str]:
    n = review_need(g.id, kind, rec)
    if rank_of(m) < n:
        return f"この審査には「{rname(n)}」以上の役職が必要です。(あなた: {rname(rank_of(m))})"
    if rec["u"] == m.id:
        return "自分自身の申請は審査できません。"
    return None


async def review_click(interaction: discord.Interaction, kind: str, act: str, aid: int) -> None:
    g, m = interaction.guild, interaction.user
    if g is None or not isinstance(m, discord.Member):
        return await eph(interaction, "❌ サーバー内で使ってください。")
    rec = lg.get(g.id)[SEC[kind]]["apps"].get(str(aid))
    if not rec:
        return await eph(interaction, "❌ 申請の記録が見つかりません。")
    if rec["st"] != "pending":
        return await eph(interaction, "⚠️ この申請はすでに処理されています。")
    if err := review_perm_error(g, kind, rec, m):
        return await eph(interaction, f"❌ {err}")
    if act == "ng":
        return await interaction.response.send_modal(RejectModal(kind, aid))
    await finish_app(interaction, kind, aid, True, "")


class RejectModal(discord.ui.Modal, title="却下の理由"):
    def __init__(self, kind: str, aid: int):
        super().__init__(timeout=600)
        self.kind, self.aid = kind, aid
        self.reason = discord.ui.TextInput(label="理由(申請者にDMで伝わります・空でも可)", style=discord.TextStyle.paragraph,
                                           required=False, max_length=300)
        self.add_item(self.reason)

    async def on_submit(self, interaction: discord.Interaction):
        await finish_app(interaction, self.kind, self.aid, False, self.reason.value.strip())

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("却下モーダルでエラー", exc_info=error)
        await eph(interaction, "⚠️ エラーが発生しました。もう一度お試しください。")


def roles_for(g: discord.Guild, kind: str, rec: dict) -> tuple:
    """承認時に付与するロールの一覧 (roles, エラー文)"""
    c = lg.get(g.id)
    if kind == "j":
        r = g.get_role(c["apply"]["role"]) if c["apply"]["role"] else None
        return ([r], None) if r else ([], "承認時に付与するロールが見つかりません。`/apply setup` で設定してください。")
    pos = c["staff"]["positions"].get(rec.get("pos") or "")
    if not pos:
        return [], "その役職は存在しません。"
    roles = []
    for rid in (pos["role"], c["ranks"].get(str(pos["rank"]))):
        r = g.get_role(rid) if rid else None
        if r and r not in roles:
            roles.append(r)
    return (roles, None) if roles else ([], "この役職に付与するロールが未設定です。`/staffapp position` か `/manage rank_set` で設定してください。")


async def process_app(g: discord.Guild, m: discord.Member, kind: str, aid: int, approve: bool, reason: str) -> str:
    """申請・応募を承認/却下する(ボタンとWebの共通処理)。失敗したら SrvAdmError"""
    sec = lg.get(g.id)[SEC[kind]]
    rec = sec["apps"].get(str(aid))
    if not rec:
        raise SrvAdmError("申請の記録が見つかりません。")
    if rec["st"] != "pending":
        raise SrvAdmError("この申請はすでに処理されています。")
    if err := review_perm_error(g, kind, rec, m):
        raise SrvAdmError(err)
    member = g.get_member(rec["u"])
    roles: list = []
    if approve:
        if member is None:
            raise SrvAdmError("申請者がサーバーにいません。却下して整理してください。")
        roles, err = roles_for(g, kind, rec)
        if err:
            raise SrvAdmError(err)
        bad = [r.name for r in roles if not bot_can_grant(g, r)]
        if bad:
            raise SrvAdmError("BOTが次のロールを付与できません(ロール順位・「ロールの管理」権限を確認): " + ", ".join(bad))
    rec["st"] = "processing"
    note = ""
    if approve:
        try:
            await member.add_roles(*roles, reason=f"AZQ BOT {LABEL[kind]}承認 #{aid} by {m}")
        except discord.HTTPException:
            rec["st"] = "pending"
            log.warning("申請承認のロール付与に失敗 guild=%s app=%s", g.id, aid, exc_info=True)
            raise SrvAdmError("ロールの付与に失敗しました。BOTの権限を確認してください。")
        if kind == "j":
            try:
                for q, a in rec["ans"]:
                    pref = match_pref(a) if "都道府県" in q else None
                    if pref and await assign_region(g, member, pref):
                        note = f"\n📍 地域ロール({pref})も付与しました。"
                        break
            except Exception:
                log.exception("地域ロールの自動付与で想定外のエラー guild=%s app=%s", g.id, aid)
    rec.update(st="approved" if approve else "rejected", by=m.id, rt=int(time.time()), why=reason)
    lg.save()
    ch = g.get_channel(rec.get("ch") or 0)
    if ch and rec.get("msg"):
        try:
            await ch.get_partial_message(rec["msg"]).edit(embed=review_embed(g, kind, rec), view=None)
        except discord.HTTPException:
            pass
    pos = lg.get(g.id)["staff"]["positions"].get(rec.get("pos") or "") if kind == "s" else None
    what = f"{LABEL[kind]}" + (f"({pos['label']})" if pos else "")
    if member:
        if approve:
            await try_dm(member, f"🎉 **{g.name}** への{what}が **承認** されました。\n付与されたロール: " + " / ".join(r.name for r in roles))
        else:
            await try_dm(member, f"**{g.name}** への{what}は、残念ながら **却下** となりました。\n理由: {reason or '特になし'}\n"
                         + (f"{sec['cooldown_hours']}時間後に再度申請できます。" if sec["cooldown_hours"] else ""))
    await send_log(g, make_embed(f"{'✅' if approve else '❌'} {what} {'承認' if approve else '却下'} #{aid:04d}",
                                 f"申請者: <@{rec['u']}> (`{rec['u']}`)\n審査: {m} (`{m.id}`)"
                                 + (f"\n付与: {' / '.join(r.name for r in roles)}" if approve else f"\n理由: {reason or 'なし'}"),
                                 GREEN if approve else RED))
    return f"{'✅ 承認' if approve else '❌ 却下'}しました。{note}"


async def finish_app(interaction: discord.Interaction, kind: str, aid: int, approve: bool, reason: str) -> None:
    if not interaction.response.is_done():
        await interaction.response.defer(ephemeral=True)
    try:
        msg = await process_app(interaction.guild, interaction.user, kind, aid, approve, reason)
    except SrvAdmError as e:
        return await interaction.followup.send(f"❌ {e}", ephemeral=True)
    await interaction.followup.send(msg, ephemeral=True)


class ApplyModal(discord.ui.Modal):
    def __init__(self, kind: str, questions: list, pos: Optional[str] = None, title: str = "参加申請"):
        super().__init__(title=title[:45], timeout=900)
        self.kind, self.pos, self.questions, self.inputs = kind, pos, questions[:5], []
        for q in self.questions:
            short = "都道府県" in q
            ti = discord.ui.TextInput(label=q[:45], style=discord.TextStyle.short if short else discord.TextStyle.paragraph,
                                      max_length=20 if short else 500, required=True)
            self.add_item(ti)
            self.inputs.append(ti)

    async def on_submit(self, interaction: discord.Interaction):
        await submit_app(interaction, self.kind, self.pos, [(q, i.value.strip()) for q, i in zip(self.questions, self.inputs)])

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("申請モーダルでエラー", exc_info=error)
        await eph(interaction, "⚠️ エラーが発生しました。もう一度お試しください。")


async def submit_app(interaction: discord.Interaction, kind: str, pos: Optional[str], answers: list) -> None:
    await interaction.response.defer(ephemeral=True)
    g, m = interaction.guild, interaction.user
    sec = lg.get(g.id)[SEC[kind]]
    rch = g.get_channel(sec["review_channel"]) if sec["review_channel"] else None
    if not sec["enabled"] or rch is None:
        return await interaction.followup.send("⚠️ 現在は受け付けていません。", ephemeral=True)
    if _find_pending(sec, m.id):
        return await interaction.followup.send("❌ すでに審査待ちの申請があります。結果をお待ちください。", ephemeral=True)
    sec["counter"] += 1
    aid = sec["counter"]
    rec = {"id": aid, "u": m.id, "ans": answers, "st": "pending", "t": int(time.time()), "by": None, "rt": None,
           "why": "", "msg": None, "ch": rch.id, "pos": pos}
    sec["apps"][str(aid)] = rec
    try:
        msg = await rch.send(embed=review_embed(g, kind, rec), view=review_view(kind, aid), allowed_mentions=NONE)
    except discord.HTTPException:
        sec["apps"].pop(str(aid), None)
        log.warning("審査チャンネルへの送信に失敗 guild=%s", g.id, exc_info=True)
        return await interaction.followup.send("⚠️ 申請を送信できませんでした。管理者に連絡してください。", ephemeral=True)
    rec["msg"] = msg.id
    _trim_apps(sec)
    lg.save()
    await send_log(g, make_embed(f"📝 {LABEL[kind]}を受付 #{aid:04d}", f"{m.mention} (`{m.id}`)", BLUE))
    await interaction.followup.send("✅ 送信しました。結果はDMでお知らせします。(DMを受け取れる設定にしてください)", ephemeral=True)


def _verify_pending(g: discord.Guild, uid: int) -> bool:
    cfg = store.get(g.id)
    return bool(cfg["verify"]["enabled"] and cfg["verify"]["role"] and str(uid) in cfg["verify"]["pending"])


def _gate(interaction: discord.Interaction, kind: str) -> Optional[str]:
    """申請ボタンを押せる状態か。押せないなら理由を返す"""
    g, m = interaction.guild, interaction.user
    if g is None or not isinstance(m, discord.Member):
        return "❌ サーバー内で使ってください。"
    sec = lg.get(g.id)[SEC[kind]]
    if not sec["enabled"] or not sec["review_channel"] or not g.get_channel(sec["review_channel"]):
        return "⚠️ 現在は受け付けていません。"
    if _verify_pending(g, m.id):
        return "🔐 先にメンバー認証を完了してください。"
    if _find_pending(sec, m.id):
        return "❌ すでに審査待ちの申請があります。結果をお待ちください。"
    left = _cooldown_left(sec, m.id)
    if left > 0:
        return f"⏳ 却下後の再申請は <t:{int(time.time() + left)}:R> 以降にできます。"
    return None


class ApplyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="参加を申請する", emoji="📝", style=discord.ButtonStyle.primary, custom_id="azq:lg:apply")
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        if err := _gate(interaction, "j"):
            return await eph(interaction, err)
        sec = lg.get(interaction.guild.id)["apply"]
        role = interaction.guild.get_role(sec["role"]) if sec["role"] else None
        if role and role in interaction.user.roles:
            return await eph(interaction, "✅ すでに参加が承認されています。")
        await interaction.response.send_modal(ApplyModal("j", sec["questions"], title="参加申請"))


def staff_panel_view(g: Optional[discord.Guild] = None) -> discord.ui.View:
    pos = lg.get(g.id)["staff"]["positions"] if g else {}
    opts = [discord.SelectOption(label=p["label"][:100], value=k, description=f"審査: {rname(min(5, max(3, p['rank'] + 1)))}以上"[:100])
            for k, p in pos.items() if p["enabled"]]
    return StaffPanelView(opts or [discord.SelectOption(label="募集中の役職はありません", value="_none")])


class StaffPanelView(discord.ui.View):
    def __init__(self, options: Optional[list] = None):
        super().__init__(timeout=None)
        sel = discord.ui.Select(custom_id="azq:lg:staff", placeholder="応募する役職を選んでください",
                                options=options or [discord.SelectOption(label="役職", value="_none")])
        sel.callback = self._cb
        self.add_item(sel)

    async def _cb(self, interaction: discord.Interaction):
        await staff_click(interaction, interaction.data["values"][0])


async def staff_click(interaction: discord.Interaction, key: str) -> None:
    if err := _gate(interaction, "s"):
        return await eph(interaction, err)
    g, m = interaction.guild, interaction.user
    c = lg.get(g.id)
    pos = c["staff"]["positions"].get(key)
    if not pos or not pos["enabled"]:
        return await eph(interaction, "⚠️ その役職は現在募集していません。")
    held = {pos["role"], c["ranks"].get(str(pos["rank"])) if pos["rank"] >= 2 else None} - {None}
    if held & {r.id for r in m.roles}:
        return await eph(interaction, "✅ すでにその役職(または同等のロール)を持っています。")
    if rank_of(m) > pos["rank"]:
        return await eph(interaction, "✅ すでにそれ以上の役職です。")
    await interaction.response.send_modal(ApplyModal("s", c["staff"]["questions"], key, title=f"応募: {pos['label']}"))


# ── パネル設置 ──

async def lg_delete_panel(g: discord.Guild, kind: str) -> None:
    sec = lg.get(g.id)[SEC[kind]] if kind in SEC else lg.get(g.id)["region"]
    ch = g.get_channel(sec["panel_channel"]) if sec["panel_channel"] else None
    if ch and sec["panel_message"]:
        try:
            await ch.get_partial_message(sec["panel_message"]).delete()
        except discord.HTTPException:
            pass
    sec["panel_channel"] = sec["panel_message"] = None


async def lg_post_panel(g: discord.Guild, kind: str, channel: discord.TextChannel) -> None:
    await lg_delete_panel(g, kind)
    sec = lg.get(g.id)[SEC[kind]]
    e = make_embed(sec["title"], sec["text"], BLUE if kind == "j" else GREEN)
    msg = await channel.send(embed=e, view=ApplyPanelView() if kind == "j" else staff_panel_view(g))
    sec["panel_channel"], sec["panel_message"] = channel.id, msg.id
    lg.save()


async def refresh_staff_panel(g: discord.Guild) -> None:
    sec = lg.get(g.id)["staff"]
    ch = g.get_channel(sec["panel_channel"]) if sec["panel_channel"] else None
    if ch and sec["panel_message"]:
        try:
            await ch.get_partial_message(sec["panel_message"]).edit(view=staff_panel_view(g))
        except discord.HTTPException:
            pass


def _setup_common(g: discord.Guild, panel: discord.TextChannel, review: discord.TextChannel) -> Optional[str]:
    me = g.me
    if not can_post(panel, me):
        return f"BOTが #{panel.name} に送信できません。"
    if not can_post(review, me):
        return f"BOTが #{review.name} に送信できません。"
    return None


def _privacy_note(g: discord.Guild, review: discord.TextChannel) -> str:
    return (f"\n⚠️ {review.mention} は @everyone から見えます。申請内容が全員に見えてしまうため、スタッフ専用にしてください。"
            if review.permissions_for(g.default_role).view_channel else "")


@apply_group.command(name="setup", description="参加申請パネルを設置して有効化します")
@app_commands.describe(panel_channel="申請ボタンを置くチャンネル", review_channel="申請が届く審査チャンネル(スタッフ専用に)",
                       role="承認時に付与するロール", cooldown_hours="却下後に再申請できるまでの時間(0〜720)")
@perm_check("rank_manage")
@lg_guard
async def ap_setup(interaction: discord.Interaction, panel_channel: discord.TextChannel, review_channel: discord.TextChannel,
                   role: discord.Role, cooldown_hours: Optional[app_commands.Range[int, 0, 720]] = None):
    await interaction.response.defer(ephemeral=True)
    msg = await core_apply_setup(interaction.guild, interaction.user, panel_channel, review_channel, role, cooldown_hours)
    await interaction.followup.send(msg, ephemeral=True, allowed_mentions=NONE)


@apply_group.command(name="disable", description="参加申請を無効化し、パネルを削除します")
@perm_check("rank_manage")
@lg_guard
async def ap_disable(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await core_apply_disable(interaction.guild), ephemeral=True)


class QuestionsModal(discord.ui.Modal, title="質問の編集"):
    def __init__(self, kind: str, current: list):
        super().__init__(timeout=600)
        self.kind = kind
        self.t = discord.ui.TextInput(label="質問(1行に1つ・最大5つ・各45文字まで)", style=discord.TextStyle.paragraph,
                                      default="\n".join(current)[:1000], max_length=1000)
        self.add_item(self.t)

    async def on_submit(self, interaction: discord.Interaction):
        qs = [x.strip() for x in self.t.value.splitlines() if x.strip()]
        if not 1 <= len(qs) <= 5 or any(len(x) > 45 for x in qs):
            return await interaction.response.send_message("❌ 質問は1〜5個、各45文字以内にしてください。", ephemeral=True)
        lg.get(interaction.guild.id)[SEC[self.kind]]["questions"] = qs
        lg.save()
        await interaction.response.send_message("✅ 質問を更新しました。(「都道府県」を含む質問の回答は、地域ロールの自動付与に使われます)", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("質問編集でエラー", exc_info=error)
        await eph(interaction, "⚠️ エラーが発生しました。")


@apply_group.command(name="questions", description="申請フォームの質問を編集します")
@perm_check("rank_manage")
async def ap_questions(interaction: discord.Interaction):
    await interaction.response.send_modal(QuestionsModal("j", lg.get(interaction.guild.id)["apply"]["questions"]))


def history_embed(g: discord.Guild, kind: str, member, status: Optional[str], count: int) -> discord.Embed:
    apps = [a for a in lg.get(g.id)[SEC[kind]]["apps"].values()
            if (not member or a["u"] == member.id) and (not status or a["st"] == status)]
    icon = {"pending": "⏳", "processing": "⌛", "approved": "✅", "rejected": "❌"}
    pos = lg.get(g.id)["staff"]["positions"]
    lines = []
    for a in reversed(apps[-count:]):
        extra = f" [{pos.get(a.get('pos'), {}).get('label', a.get('pos'))}]" if kind == "s" else ""
        who = f" by <@{a['by']}>" if a.get("by") else ""
        why = f" 理由: {a['why'][:40]}" if a.get("why") else ""
        lines.append(f"{icon.get(a['st'], '・')} **#{a['id']:04d}** <@{a['u']}>{extra}{who} <t:{a['t']}:d>{why}")
    return _lines_embed(f"📚 {LABEL[kind]}の履歴", lines)


STATUS_CHOICES = [app_commands.Choice(name=n, value=v) for v, n in (("pending", "審査待ち"), ("approved", "承認"), ("rejected", "却下"))]


@apply_group.command(name="history", description="参加申請の履歴を表示します")
@app_commands.describe(member="このメンバーのみ", status="状態で絞り込み", count="表示件数(1〜30)")
@app_commands.choices(status=STATUS_CHOICES)
@perm_check("audit_view")
async def ap_history(interaction: discord.Interaction, member: Optional[discord.User] = None,
                     status: Optional[app_commands.Choice[str]] = None, count: app_commands.Range[int, 1, 30] = 15):
    await interaction.response.send_message(embed=history_embed(interaction.guild, "j", member, status.value if status else None, count),
                                            ephemeral=True, allowed_mentions=NONE)


@staff_group.command(name="setup", description="スタッフ応募パネルを設置して有効化します")
@app_commands.describe(panel_channel="応募メニューを置くチャンネル", review_channel="応募が届く審査チャンネル(幹部以上専用に)",
                       cooldown_hours="不合格後に再応募できるまでの時間(0〜720)")
@perm_check("rank_manage")
@lg_guard
async def sf_setup(interaction: discord.Interaction, panel_channel: discord.TextChannel, review_channel: discord.TextChannel,
                   cooldown_hours: Optional[app_commands.Range[int, 0, 720]] = None):
    await interaction.response.defer(ephemeral=True)
    msg = await core_staff_setup(interaction.guild, panel_channel, review_channel, cooldown_hours)
    await interaction.followup.send(msg, ephemeral=True, allowed_mentions=NONE)


@staff_group.command(name="position", description="応募できる役職のロール・表示名・受付を設定します")
@app_commands.describe(key="役職", role="合格時に付与するロール", label="表示名(40文字まで)", enabled="この役職の募集を受け付ける",
                       clear_role="付与ロールの設定を解除する")
@perm_check("rank_manage")
@lg_guard
async def sf_position(interaction: discord.Interaction, key: str, role: Optional[discord.Role] = None,
                      label: Optional[app_commands.Range[str, 1, 40]] = None, enabled: Optional[bool] = None, clear_role: bool = False):
    await eph(interaction, await core_staff_position(interaction.guild, interaction.user, key, role, label, enabled, clear_role))


@sf_position.autocomplete("key")
async def _pos_ac(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=f"{p['label']} ({k})"[:100], value=k)
            for k, p in lg.get(interaction.guild.id)["staff"]["positions"].items() if current.lower() in k or current in p["label"]][:25]


@staff_group.command(name="questions", description="応募フォームの質問を編集します")
@perm_check("rank_manage")
async def sf_questions(interaction: discord.Interaction):
    await interaction.response.send_modal(QuestionsModal("s", lg.get(interaction.guild.id)["staff"]["questions"]))


@staff_group.command(name="history", description="スタッフ応募の履歴を表示します")
@app_commands.describe(member="このメンバーのみ", status="状態で絞り込み", count="表示件数(1〜30)")
@app_commands.choices(status=STATUS_CHOICES)
@perm_check("audit_view")
async def sf_history(interaction: discord.Interaction, member: Optional[discord.User] = None,
                     status: Optional[app_commands.Choice[str]] = None, count: app_commands.Range[int, 1, 30] = 15):
    await interaction.response.send_message(embed=history_embed(interaction.guild, "s", member, status.value if status else None, count),
                                            ephemeral=True, allowed_mentions=NONE)


@staff_group.command(name="disable", description="スタッフ応募を無効化し、パネルを削除します")
@perm_check("rank_manage")
@lg_guard
async def sf_disable(interaction: discord.Interaction):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await core_staff_disable(interaction.guild), ephemeral=True)


# ───────────────────────── 地域(都道府県)ロール ─────────────────────────

async def assign_region(g: discord.Guild, member: discord.Member, pref: str) -> bool:
    reg = lg.get(g.id)["region"]
    role = g.get_role(reg["pref"].get(pref) or 0)
    rrole = g.get_role(reg["region"].get(PREF_TO_REGION.get(pref, "")) or 0)
    want = [r for r in (role, rrole) if r and bot_can_grant(g, r)]
    if not want:
        return False
    mapped = {g.get_role(i) for i in list(reg["pref"].values()) + list(reg["region"].values())} - {None}
    remove = [r for r in member.roles if r in mapped and r not in want and bot_can_grant(g, r)]
    add = [r for r in want if r not in member.roles]
    try:
        if remove:
            await member.remove_roles(*remove, reason="AZQ BOT 地域ロールの変更")
        if add:
            await member.add_roles(*add, reason="AZQ BOT 地域ロール")
    except discord.HTTPException:
        log.warning("地域ロールの付与に失敗 guild=%s", g.id, exc_info=True)
        return False
    return True


_region_last: dict = {}


async def region_pick(interaction: discord.Interaction, value: str) -> None:
    g, m = interaction.guild, interaction.user
    if g is None or not isinstance(m, discord.Member):
        return
    await interaction.response.defer()
    now = time.time()
    if now - _region_last.get((g.id, m.id), 0) < 5:
        return await interaction.edit_original_response(content="⏳ 少し待ってからもう一度選んでください。", view=None)
    _region_last[(g.id, m.id)] = now
    reg = lg.get(g.id)["region"]
    if value == "__clear":
        mapped = {g.get_role(i) for i in list(reg["pref"].values()) + list(reg["region"].values())} - {None}
        rm = [r for r in m.roles if r in mapped and bot_can_grant(g, r)]
        try:
            if rm:
                await m.remove_roles(*rm, reason="AZQ BOT 地域ロールの解除")
        except discord.HTTPException:
            return await interaction.edit_original_response(content="⚠️ 解除に失敗しました。", view=None)
        return await interaction.edit_original_response(content="✅ 地域ロールを外しました。", view=None)
    ok = value in PREF_TO_REGION and await assign_region(g, m, value)
    await interaction.edit_original_response(
        content=f"✅ **{value}** に設定しました。" if ok else "⚠️ ロールを付与できませんでした。管理者に連絡してください。", view=None)


class PrefPickView(discord.ui.View):
    def __init__(self, region: str):
        super().__init__(timeout=120)
        opts = [discord.SelectOption(label=p, value=p) for p in REGIONS[region]]
        opts.append(discord.SelectOption(label="地域ロールを外す", value="__clear", emoji="🧹"))
        sel = discord.ui.Select(placeholder="都道府県を選んでください", options=opts)
        sel.callback = lambda i: region_pick(i, i.data["values"][0])
        self.add_item(sel)


class RegionPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        sel = discord.ui.Select(custom_id="azq:lg:region", placeholder="お住まいの地方を選んでください",
                                options=[discord.SelectOption(label=n, value=n) for n in REGIONS])
        sel.callback = self._cb
        self.add_item(sel)

    async def _cb(self, interaction: discord.Interaction):
        name = interaction.data["values"][0]
        if name not in REGIONS:
            return
        await interaction.response.send_message(f"**{name}** の都道府県を選んでください。", view=PrefPickView(name), ephemeral=True)


@region_group.command(name="create", description="地方・都道府県のロールを作成(同名の既存ロールは再利用)して登録します")
@app_commands.describe(include_prefectures="Falseにすると地方(8個)だけ作成")
@perm_check("rank_manage")
@lg_guard
async def rg_create(interaction: discord.Interaction, include_prefectures: bool = True):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await core_region_create(interaction.guild, include_prefectures), ephemeral=True)


@region_group.command(name="panel", description="地域ロールの選択パネルを設置します")
@perm_check("rank_manage")
@lg_guard
async def rg_panel(interaction: discord.Interaction, channel: discord.TextChannel):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await core_region_panel(interaction.guild, channel), ephemeral=True)


@region_group.command(name="set_role", description="既存のロールを地方・都道府県として登録します")
@app_commands.describe(name="地方または都道府県の名前", role="登録するロール")
@perm_check("rank_manage")
@lg_guard
async def rg_set_role(interaction: discord.Interaction, name: str, role: discord.Role):
    await eph(interaction, core_region_set_role(interaction.guild, interaction.user, name, role))


@rg_set_role.autocomplete("name")
async def _region_ac(interaction: discord.Interaction, current: str):
    return [app_commands.Choice(name=n, value=n) for n in list(REGIONS) + list(PREF_TO_REGION) if current in n][:25]


@region_group.command(name="status", description="地域ロールの登録状況を表示します")
@perm_check("audit_view")
async def rg_status(interaction: discord.Interaction):
    reg = lg.get(interaction.guild.id)["region"]
    miss = [p for p in PREF_TO_REGION if p not in reg["pref"]]
    await interaction.response.send_message(
        f"地方ロール {len(reg['region'])}/8 / 都道府県ロール {len(reg['pref'])}/47\nパネル: "
        + (f"<#{reg['panel_channel']}>" if reg["panel_channel"] else "未設置")
        + (f"\n未登録: {', '.join(miss[:47])}" if miss and reg["pref"] else ""), ephemeral=True)


# ───────────────────────── ポイント・ランキング ─────────────────────────

def _today() -> str:
    return datetime.now(JST).strftime("%Y-%m-%d")


def _used(p: dict) -> dict:
    d = _today()
    if p["used"].get("date") != d:
        p["used"] = {"date": d, "give": {}, "get": {}, "auto": {}}
    return p["used"]


def apply_points(gid: int, uid: int, delta: int, why: str, by: int, cat: str) -> Optional[dict]:
    """残高を増減して履歴に残す。残高は0未満にならない。実際に変わった量が0なら None"""
    p = lg.get(gid)["points"]
    k = str(uid)
    cur = p["balance"].get(k, 0)
    new = max(0, cur + delta)
    applied = new - cur
    if applied == 0:
        return None
    p["balance"][k] = new
    day = p["daily"].setdefault(_today(), {})
    day[k] = day.get(k, 0) + applied
    if len(p["daily"]) > 400:
        for old in sorted(p["daily"])[:len(p["daily"]) - 400]:
            p["daily"].pop(old, None)
    p["counter"] += 1
    ent = {"id": p["counter"], "t": int(time.time()), "u": uid, "d": applied, "why": why[:100], "by": by, "cat": cat}
    p["log"].append(ent)
    cap(p["log"], 5000)
    lg.save()
    return ent


def award_error(g: discord.Guild, actor: discord.Member, target: discord.Member, amount: int, reason: str) -> Optional[str]:
    p = lg.get(g.id)["points"]
    ar = rank_of(actor)
    if target.bot:
        return "BOTにはポイントを付与できません。"
    if target.id == actor.id:
        return "自分自身にはポイントを付与できません。"
    used, now, k = _used(p), time.time(), str(actor.id)
    if ar < 5:
        if amount > p["max_award"]:
            return f"1回に付与できるのは {p['max_award']}pt までです。"
        left = p["staff_daily_budget"] - used["give"].get(k, 0)
        if amount > left:
            return f"あなたの本日の付与上限に達しています。(残り {max(0, left)}pt)"
        room = p["user_daily_cap"] - used["get"].get(str(target.id), 0)
        if amount > room:
            return f"このメンバーが本日スタッフから受け取れる上限に達しています。(残り {max(0, room)}pt)"
    for e in reversed(p["log"][-200:]):
        if e.get("x") or e["d"] <= 0 or e["cat"] in ("auto", "undo"):
            continue
        if now - e["t"] < 600 and e["by"] == actor.id and e["u"] == target.id and e["why"] == reason[:100]:
            return "同じ内容の付与を短時間に繰り返せません。(二重付与の防止)"
        if now - e["t"] < 86400 and e["by"] == target.id and e["u"] == actor.id:
            asyncio.create_task(send_log(g, make_embed(
                "🚨 ポイントの相互付与を拒否", f"{actor.mention} ⇄ {target.mention}\n24時間以内にお互いへ付与しようとしました。(不正の疑い)", RED)))
            return "24時間以内に、そのメンバーから付与を受けているため付与できません。(相互付与の防止)"
    return None


@points_group.command(name="add", description="メンバーにポイントを付与します")
@app_commands.describe(member="付与するメンバー", amount="ポイント数", reason="理由(必須)", category="カテゴリ")
@app_commands.choices(category=CAT_CHOICES)
@perm_check("points_add")
@app_commands.checks.cooldown(1, 3, key=lambda i: i.user.id)
@lg_guard
async def pt_add(interaction: discord.Interaction, member: discord.Member, amount: app_commands.Range[int, 1, 100000],
                 reason: app_commands.Range[str, 1, 100], category: Optional[app_commands.Choice[str]] = None):
    ent, bal = await core_points_add(interaction.guild, interaction.user, member, amount, reason, category.value if category else "other")
    await interaction.response.send_message(f"💰 {member.mention} に **+{amount}pt** を付与しました。(合計 {bal:,}pt)\n理由: {reason}",
                                            allowed_mentions=NONE)


@points_group.command(name="remove", description="メンバーのポイントを減らします")
@app_commands.describe(member="対象メンバー", amount="減らすポイント数", reason="理由(必須)")
@perm_check("points_remove")
@app_commands.checks.cooldown(1, 3, key=lambda i: i.user.id)
@lg_guard
async def pt_remove(interaction: discord.Interaction, member: discord.Member, amount: app_commands.Range[int, 1, 100000],
                    reason: app_commands.Range[str, 1, 100]):
    ent, bal = await core_points_remove(interaction.guild, interaction.user, member, amount, reason)
    await interaction.response.send_message(f"➖ {member.mention} から **{-ent['d']}pt** を減らしました。(合計 {bal:,}pt)\n理由: {reason}",
                                            allowed_mentions=NONE)


@points_group.command(name="undo", description="ポイント履歴を1件取り消します(履歴番号は /points history で確認)")
@app_commands.describe(entry_id="履歴番号")
@perm_check("points_undo")
@lg_guard
async def pt_undo(interaction: discord.Interaction, entry_id: app_commands.Range[int, 1, 10_000_000]):
    await eph(interaction, await core_points_undo(interaction.guild, interaction.user, entry_id))


def _period_start(period: str) -> str:
    now = datetime.now(JST)
    return (now - timedelta(days=now.weekday())).strftime("%Y-%m-%d") if period == "week" else now.strftime("%Y-%m-01")


def period_totals(gid: int, period: str) -> dict:
    p = lg.get(gid)["points"]
    if period == "total":
        return dict(p["balance"])
    start, out = _period_start(period), {}
    for d, m in p["daily"].items():
        if d >= start:
            for u, n in m.items():
                out[u] = out.get(u, 0) + n
    return out


def month_totals(gid: int, ym: str) -> dict:
    out = {}
    for d, m in lg.get(gid)["points"]["daily"].items():
        if d.startswith(ym):
            for u, n in m.items():
                out[u] = out.get(u, 0) + n
    return out


def ranked(g: discord.Guild, totals: dict) -> list:
    rows = sorted(((int(u), n) for u, n in totals.items() if n > 0), key=lambda x: (-x[1], x[0]))
    out = []
    for u, n in rows:
        m = g.get_member(u)
        if m and not m.bot:
            out.append((m, n))
    return out


MEDALS = {1: "🥇", 2: "🥈", 3: "🥉"}


@points_group.command(name="show", description="ポイントと順位を表示します")
async def pt_show(interaction: discord.Interaction, member: Optional[discord.Member] = None):
    g, m = interaction.guild, member or interaction.user
    e = make_embed(f"💰 {m.display_name} のポイント", color=BLUE)
    for key, name in (("total", "累計"), ("month", "今月"), ("week", "今週")):
        tot = period_totals(g.id, key)
        rows = ranked(g, tot)
        pos = next((i for i, (x, _) in enumerate(rows, 1) if x.id == m.id), None)
        e.add_field(name=name, value=f"**{tot.get(str(m.id), 0):,}** pt" + (f" ({pos}位)" if pos else ""))
    await interaction.response.send_message(embed=e, ephemeral=True)


@points_group.command(name="history", description="ポイントの履歴を表示します(他人の履歴はスタッフのみ)")
@app_commands.describe(member="省略すると自分", count="表示件数(1〜20)")
async def pt_history(interaction: discord.Interaction, member: Optional[discord.Member] = None, count: app_commands.Range[int, 1, 20] = 10):
    g, m = interaction.guild, member or interaction.user
    if m.id != interaction.user.id and rank_of(interaction.user) < need(g.id, "points_peek"):
        return await eph(interaction, f"❌ 他の人の履歴は「{rname(need(g.id, 'points_peek'))}」以上のみ見られます。")
    ents = [e for e in lg.get(g.id)["points"]["log"] if e["u"] == m.id][-count:]
    lines = [f"`#{e['id']}` <t:{e['t']}:d> **{e['d']:+d}pt** [{CAT_NAMES.get(e['cat'], e['cat'])}] {e['why']}"
             + (f" (by <@{e['by']}>)" if e["by"] else "") + (" ~~取消済~~" if e.get("x") else "") for e in reversed(ents)]
    await interaction.response.send_message(embed=_lines_embed(f"📜 {m.display_name} のポイント履歴", lines), ephemeral=True, allowed_mentions=NONE)


@points_group.command(name="config", description="ポイントの上限・自動付与・MVPの設定(指定した項目のみ変更)")
@app_commands.describe(
    max_award="スタッフ1回あたりの付与上限", staff_daily_budget="スタッフ1人の1日の付与上限", user_daily_cap="1人が1日にスタッフから受け取れる上限",
    alert_threshold="この値以上の付与はログで警告", auto_channel_add="自動付与の対象に追加するチャンネル", auto_channel_remove="自動付与の対象から外すチャンネル",
    auto_points="自動付与:1回あたり(0で停止)", auto_min_len="自動付与:最低文字数", auto_cooldown="自動付与:同じ人の間隔(秒)",
    auto_daily_cap="自動付与:1人の1日の上限", min_member_days="自動付与:参加から何日以上の人だけ",
    mvp_channel="MVP発表のチャンネル", mvp_role="MVPに付与するロール", mvp_auto="毎月1日に自動発表する")
@perm_check("rank_manage")
@lg_guard
async def pt_config(interaction: discord.Interaction,
                    max_award: Optional[app_commands.Range[int, 1, 100000]] = None, staff_daily_budget: Optional[app_commands.Range[int, 1, 1000000]] = None,
                    user_daily_cap: Optional[app_commands.Range[int, 1, 1000000]] = None, alert_threshold: Optional[app_commands.Range[int, 1, 1000000]] = None,
                    auto_channel_add: Optional[discord.TextChannel] = None, auto_channel_remove: Optional[discord.TextChannel] = None,
                    auto_points: Optional[app_commands.Range[int, 0, 100]] = None, auto_min_len: Optional[app_commands.Range[int, 1, 500]] = None,
                    auto_cooldown: Optional[app_commands.Range[int, 10, 86400]] = None, auto_daily_cap: Optional[app_commands.Range[int, 1, 10000]] = None,
                    min_member_days: Optional[app_commands.Range[int, 0, 365]] = None, mvp_channel: Optional[discord.TextChannel] = None,
                    mvp_role: Optional[discord.Role] = None, mvp_auto: Optional[bool] = None):
    vals = dict(max_award=max_award, staff_daily_budget=staff_daily_budget, user_daily_cap=user_daily_cap, alert_threshold=alert_threshold,
                auto_points=auto_points, auto_min_len=auto_min_len, auto_cooldown=auto_cooldown, auto_daily_cap=auto_daily_cap,
                min_member_days=min_member_days, mvp_auto=mvp_auto)
    await eph(interaction, await core_points_config(interaction.guild, interaction.user, vals, mvp_channel, mvp_role,
                                                    auto_channel_add, auto_channel_remove))


async def announce_mvp(g: discord.Guild, ym: str, channel=None) -> tuple:
    p = lg.get(g.id)["points"]
    ch = channel or (g.get_channel(p["mvp_channel"]) if p["mvp_channel"] else None)
    if not ch or not can_post(ch, g.me):
        return False, "発表先チャンネルが未設定、またはBOTが送信できません。(`/points config mvp_channel`)"
    p["mvp_last"] = ym
    lg.save()
    rows = ranked(g, month_totals(g.id, ym))
    label = f"{ym[:4]}年{int(ym[5:])}月"
    if not rows:
        return False, f"{label}のポイントがありません。"
    win, pts = rows[0]
    e = make_embed(f"👑 {label} 月間MVP", f"{win.mention} さんが **{pts:,}pt** で月間MVPです!おめでとうございます🎉", YELLOW)
    e.set_thumbnail(url=win.display_avatar.url)
    e.add_field(name="トップ5", value="\n".join(f"{MEDALS.get(i, f'{i}.')} {m.mention} — {n:,}pt" for i, (m, n) in enumerate(rows[:5], 1)), inline=False)
    try:
        await ch.send(embed=e, allowed_mentions=discord.AllowedMentions(users=[win]))
    except discord.HTTPException:
        return False, "発表の送信に失敗しました。"
    note = ""
    role = g.get_role(p["mvp_role"]) if p["mvp_role"] else None
    if role and bot_can_grant(g, role):
        try:
            for m in list(role.members):
                if m.id != win.id:
                    await m.remove_roles(role, reason="AZQ BOT MVP交代")
            if role not in win.roles:
                await win.add_roles(role, reason=f"AZQ BOT {label} MVP")
            note = f" MVPロール({role.name})を付与しました。"
        except discord.HTTPException:
            note = " ⚠️ MVPロールの付与に失敗しました。"
    p["mvp_hist"].append({"ym": ym, "u": win.id, "pts": pts, "t": int(time.time())})
    cap(p["mvp_hist"], 120)
    lg.save()
    await send_log(g, make_embed("👑 月間MVP発表", f"{label}: {win} (`{win.id}`) {pts:,}pt", GREEN))
    return True, f"{label}のMVP: {win.mention} ({pts:,}pt)を発表しました。" + note


@points_group.command(name="mvp", description="月間MVPを発表します(省略すると先月分)")
@app_commands.describe(month="対象月(例: 2026-09)", channel="発表先(省略すると設定済みのチャンネル)")
@perm_check("mvp")
@lg_guard
async def pt_mvp(interaction: discord.Interaction, month: Optional[str] = None, channel: Optional[discord.TextChannel] = None):
    await interaction.response.defer(ephemeral=True)
    await interaction.followup.send(await core_mvp(interaction.guild, month, channel), ephemeral=True, allowed_mentions=NONE)


# ───────────────────────── イベント・定期処理 ─────────────────────────

_auto_last: dict = {}


async def on_message_points(message: discord.Message) -> None:
    g, m = message.guild, message.author
    if g is None or m.bot or not isinstance(m, discord.Member) or lg is None:
        return
    cfg = lg.data.get(str(g.id))
    if not cfg or message.channel.id not in cfg["points"]["auto_channels"]:
        return
    p = cfg["points"]
    text = message.content.strip()
    if p["auto_points"] <= 0 or len(text) < p["auto_min_len"]:
        return
    if m.joined_at and (discord.utils.utcnow() - m.joined_at).days < p["min_member_days"]:
        return
    key, now, h = (g.id, m.id), time.time(), hash(text)
    last = _auto_last.get(key)
    if last and (now - last[0] < p["auto_cooldown"] or last[1] == h):
        return
    used = _used(p)
    got = used["auto"].get(str(m.id), 0)
    if got + p["auto_points"] > p["auto_daily_cap"]:
        return
    _auto_last[key] = (now, h)
    used["auto"][str(m.id)] = got + p["auto_points"]
    apply_points(g.id, m.id, p["auto_points"], "情報共有(自動)", 0, "auto")


async def on_member_update_roles(before: discord.Member, after: discord.Member) -> None:
    if lg is None or before.roles == after.roles:
        return
    b, a = {r.id for r in before.roles}, {r.id for r in after.roles}
    add, rem = a - b, b - a
    if not add and not rem:
        return
    g = after.guild
    by, why = None, ""
    await asyncio.sleep(1.5)
    try:
        if g.me.guild_permissions.view_audit_log:
            async for en in g.audit_logs(limit=8, action=discord.AuditLogAction.member_role_update):
                if en.target and en.target.id == after.id and (discord.utils.utcnow() - en.created_at).total_seconds() < 20:
                    by, why = en.user.id if en.user else None, en.reason or ""
                    break
    except discord.HTTPException:
        pass
    c = lg.get(g.id)
    c["role_hist"].append({"t": int(time.time()), "u": after.id, "add": sorted(add), "rem": sorted(rem), "by": by, "why": why[:100]})
    cap(c["role_hist"], 3000)
    lg.save()
    # 役職ロールが、権限のない人によって付与された(BOTを通さずに直接付けられた)ときは警告する
    if by and by != g.me.id and add:
        actor = g.get_member(by)
        for k, rid in c["ranks"].items():
            if rid in add and actor and actor.id != g.owner_id and rank_of(actor) <= int(k):
                await send_log(g, make_embed("🚨 役職ロールの不審な付与",
                                                 f"{after.mention} に「{rname(int(k))}」のロールが、**{rname(rank_of(actor))}** の {actor.mention} によって直接付与されました。\n"
                                                 "BOTの審査を通っていない可能性があります。確認してください。", RED))
                break


async def on_raw_delete(payload: discord.RawMessageDeleteEvent) -> None:
    if lg is None or not payload.guild_id:
        return
    cfg = lg.data.get(str(payload.guild_id))
    if not cfg:
        return
    changed = False
    for sec in (cfg["apply"], cfg["staff"], cfg["region"]):
        if sec["panel_message"] == payload.message_id:
            sec["panel_message"] = None
            changed = True
    if changed:
        lg.save()


@tasks.loop(minutes=1)
async def temp_role_watch():
    now = time.time()
    async def one(g: discord.Guild):
        await _reconcile_jobs(g)
        c = lg.data.get(str(g.id))
        if not c:
            return
        for t in list(c["temp_roles"]):
            if t["exp"]>time.time():
                continue
            async with _lock_for("role",g.id,t["u"],t["r"]):
                if not any(row is t for row in c["temp_roles"]) or t["exp"]>time.time():
                    continue
                if eco.data.get(str(g.id),{}).get("users",{}).get(str(t["u"]),{}).get("_role_job"):
                    continue
                try:
                    member = await g.fetch_member(t["u"])
                    role = g.get_role(t["r"])
                    if not role:
                        if any(r.id==t["r"] for r in await g.fetch_roles()):
                            continue
                    elif role in member.roles:
                        await member.remove_roles(role,reason="AZQ BOT 期限切れ")
                except discord.NotFound:
                    pass
                except discord.HTTPException:
                    log.warning("期限付きロール削除を再試行 guild=%s",g.id)
                    continue
                c["temp_roles"] = [r for r in c["temp_roles"] if r is not t]
                lg.save()
    await run_for_guilds("temp_role_watch", one)
    for k in [k for k, (t, _) in _auto_last.items() if now - t > 3600]:
        _auto_last.pop(k, None)
    for k in [k for k, dq in _heavy.items() if not dq or now - dq[-1] > HEAVY_WINDOW]:
        _heavy.pop(k, None)


@tasks.loop(minutes=30)
async def mvp_watch():
    first = datetime.now(JST).replace(day=1)
    ym = (first - timedelta(days=1)).strftime("%Y-%m")
    async def one(g: discord.Guild):
        c = lg.data.get(str(g.id))
        if not c:
            return
        p = c["points"]
        if not p["mvp_auto"] or not p["mvp_channel"] or p["mvp_last"] == ym:
            return
        try:
            await announce_mvp(g, ym)
        except Exception:
            log.exception("月間MVPの自動発表に失敗 guild=%s", g.id)
    await run_for_guilds("mvp_watch", one)


@temp_role_watch.before_loop
async def _b1():
    await bot.wait_until_ready()


@mvp_watch.before_loop
async def _b2():
    await bot.wait_until_ready()
    await asyncio.sleep(90)


def srvadm_install() -> None:
    for cmd in (srvadm_group, apply_group, staff_group, points_group, region_group):
        bot.tree.add_command(cmd)
    bot.add_view(ApplyPanelView())
    bot.add_view(StaffPanelView())
    bot.add_view(RegionPanelView())
    bot.add_dynamic_items(ReviewButton)
    bot.add_listener(on_message_points, "on_message")
    bot.add_listener(on_member_update_roles, "on_member_update")
    bot.add_listener(on_raw_delete, "on_raw_message_delete")
    temp_role_watch.start()
    mvp_watch.start()


@bot.tree.command(name="kick", description="メンバーをキックします")
@perm_check("kick")
@app_commands.checks.bot_has_permissions(kick_members=True)
@app_commands.guild_only()
async def kick(interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None):
    if err := hierarchy_error(interaction, member):
        return await interaction.response.send_message(f"❌ {err}", ephemeral=True)
    await try_dm(member, f"**{interaction.guild.name}** からキックされました。\n理由: {reason or 'なし'}")
    await member.kick(reason=f"{interaction.user}: {reason}")
    await interaction.response.send_message(f"👢 {member} をキックしました。")
    await send_log(interaction.guild, make_embed("👢 Kick", f"{member} (`{member.id}`)\n実行者: {interaction.user}\n理由: {reason or 'なし'}", YELLOW))


@bot.tree.command(name="ban", description="メンバーをBANします")
@perm_check("ban")
@app_commands.describe(delete_days="過去何日分のメッセージを削除するか(0〜7)")
@app_commands.checks.bot_has_permissions(ban_members=True)
@app_commands.guild_only()
async def ban(interaction: discord.Interaction, member: discord.Member, reason: Optional[str] = None,
              delete_days: app_commands.Range[int, 0, 7] = 0):
    if err := hierarchy_error(interaction, member):
        return await interaction.response.send_message(f"❌ {err}", ephemeral=True)
    await try_dm(member, f"**{interaction.guild.name}** からBANされました。\n理由: {reason or 'なし'}")
    await member.ban(reason=f"{interaction.user}: {reason}", delete_message_seconds=delete_days * 86400)
    await interaction.response.send_message(f"🔨 {member} をBANしました。")
    await send_log(interaction.guild, make_embed("🔨 Ban", f"{member} (`{member.id}`)\n実行者: {interaction.user}\n理由: {reason or 'なし'}", RED))


@bot.tree.command(name="unban", description="ユーザーIDでBANを解除します")
@perm_check("unban")
@app_commands.checks.bot_has_permissions(ban_members=True)
@app_commands.guild_only()
async def unban(interaction: discord.Interaction, user_id: str):
    try:
        user = await bot.fetch_user(int(user_id))
        await interaction.guild.unban(user, reason=f"{interaction.user}")
    except (ValueError, discord.NotFound):
        return await interaction.response.send_message("❌ そのユーザーはBANされていません(IDを確認してください)。", ephemeral=True)
    await interaction.response.send_message(f"✅ {user} のBANを解除しました。")
    await send_log(interaction.guild, make_embed("✅ Unban", f"{user} (`{user.id}`)\n実行者: {interaction.user}", GREEN))


@bot.tree.command(name="timeout", description="メンバーをタイムアウト(発言禁止)します")
@perm_check("timeout")
@app_commands.describe(minutes="分(1〜40320 = 28日)")
@app_commands.checks.bot_has_permissions(moderate_members=True)
@app_commands.guild_only()
async def timeout_cmd(interaction: discord.Interaction, member: discord.Member,
                      minutes: app_commands.Range[int, 1, 40320], reason: Optional[str] = None):
    if err := hierarchy_error(interaction, member):
        return await interaction.response.send_message(f"❌ {err}", ephemeral=True)
    await member.timeout(timedelta(minutes=minutes), reason=f"{interaction.user}: {reason}")
    await interaction.response.send_message(f"🔇 {member.mention} を {minutes}分 タイムアウトしました。")
    await send_log(interaction.guild, make_embed("🔇 Timeout", f"{member} (`{member.id}`) {minutes}分\n実行者: {interaction.user}\n理由: {reason or 'なし'}", YELLOW))


@bot.tree.command(name="untimeout", description="タイムアウトを解除します")
@perm_check("untimeout")
@app_commands.checks.bot_has_permissions(moderate_members=True)
@app_commands.guild_only()
async def untimeout(interaction: discord.Interaction, member: discord.Member):
    await member.timeout(None, reason=f"{interaction.user}")
    await interaction.response.send_message(f"🔊 {member.mention} のタイムアウトを解除しました。")


@bot.tree.command(name="warn", description="メンバーに警告を与えます(規定回数で自動タイムアウト)")
@perm_check("warn")
@app_commands.guild_only()
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str):
    if err := hierarchy_error(interaction, member):
        return await interaction.response.send_message(f"❌ {err}", ephemeral=True)
    cfg = store.get(interaction.guild.id)
    lst = cfg["warns"].setdefault(str(member.id), [])
    lst.append({"reason": reason, "mod": interaction.user.id, "time": int(time.time())})
    store.save()
    msg = f"⚠️ {member.mention} に警告を与えました ({len(lst)}/{cfg['warn_limit']})\n理由: {reason}"
    if len(lst) >= cfg["warn_limit"]:
        try:
            await member.timeout(timedelta(minutes=cfg["warn_timeout_minutes"]), reason="警告上限到達")
            msg += f"\n🔇 警告が上限に達したため {cfg['warn_timeout_minutes']}分 タイムアウトしました。"
        except discord.HTTPException:
            msg += "\n(自動タイムアウトに失敗しました。BOTの権限を確認してください)"
    await try_dm(member, f"**{interaction.guild.name}** で警告を受けました。\n理由: {reason}")
    await interaction.response.send_message(msg)
    await send_log(interaction.guild, make_embed("⚠️ Warn", f"{member} (`{member.id}`)\n実行者: {interaction.user}\n理由: {reason}", YELLOW))


@bot.tree.command(name="warnings", description="メンバーの警告履歴を表示します")
@perm_check("warnings")
@app_commands.guild_only()
async def warnings(interaction: discord.Interaction, member: discord.Member):
    lst = store.get(interaction.guild.id)["warns"].get(str(member.id), [])
    if not lst:
        return await interaction.response.send_message(f"{member} に警告はありません。", ephemeral=True)
    start = max(0, len(lst) - 15)
    lines = [f"`{i}.` <t:{w['time']}:d> {w['reason']} (by <@{w['mod']}>)" for i, w in enumerate(lst[start:], start + 1)]
    await interaction.response.send_message(embed=make_embed(f"⚠️ {member} の警告 ({len(lst)}件)", "\n".join(lines), YELLOW), ephemeral=True)


@bot.tree.command(name="clearwarns", description="メンバーの警告をすべて消去します")
@perm_check("clearwarns")
@app_commands.guild_only()
async def clearwarns(interaction: discord.Interaction, member: discord.Member):
    store.get(interaction.guild.id)["warns"].pop(str(member.id), None)
    store.save()
    await interaction.response.send_message(f"🧹 {member} の警告を消去しました。")


@bot.tree.command(name="unwarn", description="警告を1件取り消します(番号は /warnings で確認)")
@perm_check("unwarn")
@app_commands.guild_only()
async def unwarn(interaction: discord.Interaction, member: discord.Member, number: app_commands.Range[int, 1, 10000]):
    lst = store.get(interaction.guild.id)["warns"].get(str(member.id), [])
    if number > len(lst):
        return await interaction.response.send_message("❌ その番号の警告はありません。`/warnings` で確認してください。", ephemeral=True)
    removed = lst.pop(number - 1)
    if not lst:
        store.get(interaction.guild.id)["warns"].pop(str(member.id), None)
    store.save()
    await interaction.response.send_message(f"✅ {member.mention} の警告 #{number} を取り消しました。(残り {len(lst)}件)",
                                            allowed_mentions=discord.AllowedMentions.none())
    await send_log(interaction.guild, make_embed("↩️ Unwarn", f"{member} (`{member.id}`)\n実行者: {interaction.user}\n取消した警告: {removed['reason']}", GREEN))


@bot.tree.command(name="purge", description="メッセージを一括削除します")
@perm_check("purge")
@app_commands.describe(amount="削除件数(1〜100)", member="このメンバーのメッセージのみ削除")
@app_commands.checks.bot_has_permissions(manage_messages=True, read_message_history=True)
@app_commands.guild_only()
async def purge(interaction: discord.Interaction, amount: app_commands.Range[int, 1, 100], member: Optional[discord.Member] = None):
    await interaction.response.defer(ephemeral=True)
    check = (lambda m: m.author.id == member.id) if member else None
    deleted = await interaction.channel.purge(limit=amount, check=check)
    await interaction.followup.send(f"🧹 {len(deleted)}件削除しました。", ephemeral=True)
    await send_log(interaction.guild, make_embed("🧹 Purge", f"{interaction.channel.mention} で {len(deleted)}件削除\n実行者: {interaction.user}", GRAY))


@bot.tree.command(name="slowmode", description="チャンネルの低速モードを設定します(0で解除)")
@perm_check("slowmode")
@app_commands.checks.bot_has_permissions(manage_channels=True)
@app_commands.guild_only()
async def slowmode(interaction: discord.Interaction, seconds: app_commands.Range[int, 0, 21600]):
    await interaction.channel.edit(slowmode_delay=seconds)
    await interaction.response.send_message("🐢 低速モードを解除しました。" if seconds == 0 else f"🐢 低速モードを {seconds}秒 に設定しました。")


@bot.tree.command(name="lock", description="このチャンネルを@everyoneの発言禁止にします")
@perm_check("lock")
@app_commands.checks.bot_has_permissions(manage_roles=True, manage_channels=True)
@app_commands.guild_only()
async def lock(interaction: discord.Interaction):
    ch, role = interaction.channel, interaction.guild.default_role
    ow = ch.overwrites_for(role)
    ow.send_messages = False
    await ch.set_permissions(role, overwrite=ow, reason=f"lock by {interaction.user}")
    await interaction.response.send_message("🔒 チャンネルをロックしました。")


@bot.tree.command(name="unlock", description="チャンネルのロックを解除します")
@perm_check("lock")
@app_commands.checks.bot_has_permissions(manage_roles=True, manage_channels=True)
@app_commands.guild_only()
async def unlock(interaction: discord.Interaction):
    ch, role = interaction.channel, interaction.guild.default_role
    ow = ch.overwrites_for(role)
    ow.send_messages = None
    await ch.set_permissions(role, overwrite=ow, reason=f"unlock by {interaction.user}")
    await interaction.response.send_message("🔓 ロックを解除しました。")


async def _role_change(interaction: discord.Interaction, member: discord.Member, role: discord.Role, add: bool):
    g = interaction.guild
    if role >= g.me.top_role or role.managed or role.is_default():
        return await interaction.response.send_message("❌ BOTがそのロールを操作できません(ロール順位を確認してください)。", ephemeral=True)
    if interaction.user.id != g.owner_id and role >= interaction.user.top_role:
        return await interaction.response.send_message("❌ あなたと同位以上のロールは操作できません。", ephemeral=True)
    if (role.guild.id != g.id or member.guild.id != g.id or role_grant_error(g,interaction.user,role)):
        return await _eph(interaction,"操作できないロールです。")
    if add:
        await member.add_roles(role, reason=f"{interaction.user}")
    else:
        await member.remove_roles(role, reason=f"{interaction.user}")
    await interaction.response.send_message(f"{'➕' if add else '➖'} {member.mention} に {role.mention} を{'付与' if add else '剥奪'}しました。",
                                            allowed_mentions=discord.AllowedMentions.none())


@bot.tree.command(name="role_add", description="メンバーにロールを付与します")
@perm_check("role_add")
@app_commands.checks.bot_has_permissions(manage_roles=True)
@app_commands.guild_only()
async def role_add(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    await _role_change(interaction, member, role, True)


@bot.tree.command(name="role_remove", description="メンバーからロールを剥奪します")
@perm_check("role_remove")
@app_commands.checks.bot_has_permissions(manage_roles=True)
@app_commands.guild_only()
async def role_remove(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    await _role_change(interaction, member, role, False)


@bot.tree.command(name="userinfo", description="ユーザー情報を表示します")
@app_commands.guild_only()
async def userinfo(interaction: discord.Interaction, member: Optional[discord.Member] = None):
    m = member or interaction.user
    e = make_embed(f"👤 {m}", color=m.color.value or BLUE)
    e.set_thumbnail(url=m.display_avatar.url)
    e.add_field(name="ID", value=str(m.id))
    e.add_field(name="アカウント作成", value=discord.utils.format_dt(m.created_at, "R"))
    e.add_field(name="サーバー参加", value=discord.utils.format_dt(m.joined_at, "R") if m.joined_at else "不明")
    roles = [r.mention for r in reversed(m.roles) if not r.is_default()]
    e.add_field(name=f"ロール ({len(roles)})", value=" ".join(roles[:15]) or "なし", inline=False)
    e.add_field(name="警告回数", value=str(len(store.get(interaction.guild.id)["warns"].get(str(m.id), []))))
    await interaction.response.send_message(embed=e)


@bot.tree.command(name="serverinfo", description="サーバー情報を表示します")
@app_commands.guild_only()
async def serverinfo(interaction: discord.Interaction):
    g = interaction.guild
    humans = sum(1 for m in g.members if not m.bot)
    e = make_embed(f"🏠 {g.name}")
    if g.icon:
        e.set_thumbnail(url=g.icon.url)
    e.add_field(name="オーナー", value=f"<@{g.owner_id}>")
    e.add_field(name="メンバー", value=f"{g.member_count:,} (人間 {humans:,} / BOT {g.member_count - humans:,})")
    e.add_field(name="作成日", value=discord.utils.format_dt(g.created_at, "D"))
    e.add_field(name="チャンネル", value=f"テキスト {len(g.text_channels)} / ボイス {len(g.voice_channels)}")
    e.add_field(name="ロール数", value=str(len(g.roles)))
    e.add_field(name="ブースト", value=f"Lv{g.premium_tier} ({g.premium_subscription_count}件)")
    await interaction.response.send_message(embed=e)


@bot.tree.command(name="bot_users", description="BOT全体の利用ユーザー数を集計します（指定ユーザー専用）")
async def bot_users(interaction: discord.Interaction):
    if str(interaction.user.id) != os.getenv("AZQ_OPERATOR_ID",""):
        await interaction.response.send_message(
            "❌ このコマンドを利用できるのは指定されたユーザーのみです。",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True, thinking=True)

    unique_users = set()
    total_memberships = 0
    incomplete_guilds = 0

    for guild in bot.guilds:
        try:
            members = guild.members if guild.chunked else await guild.chunk(cache=True)
        except Exception:
            log.warning("利用ユーザー数の集計でメンバー取得に失敗 guild=%s (%s)", guild.id, guild.name, exc_info=True)
            members = guild.members
            incomplete_guilds += 1

        humans = [member for member in members if not member.bot]
        total_memberships += len(humans)
        unique_users.update(member.id for member in humans)

    e = make_embed("📊 AZQ BOT 利用ユーザー数", color=BLUE)
    e.add_field(name="利用ユーザー数（重複除外）", value=f"**{len(unique_users):,} 人**", inline=False)
    e.add_field(name="サーバー内の人間メンバー合計（重複あり）", value=f"{total_memberships:,} 人分", inline=False)
    e.add_field(name="導入サーバー数", value=f"{len(bot.guilds):,} サーバー", inline=False)
    e.set_footer(text="BOTアカウントは除外しています。")
    if incomplete_guilds:
        e.description = (
            f"⚠️ {incomplete_guilds} サーバーでメンバー一覧を完全取得できなかったため、\n"
            "利用ユーザー数はキャッシュ済みメンバーのみの集計を含みます。"
        )
    await interaction.followup.send(embed=e, ephemeral=True)


@bot.tree.command(name="avatar", description="アイコン画像を表示します")
async def avatar(interaction: discord.Interaction, user: Optional[discord.User] = None):
    u = user or interaction.user
    e = make_embed(f"🖼️ {u} のアイコン")
    e.set_image(url=u.display_avatar.replace(size=1024).url)
    await interaction.response.send_message(embed=e)


KING_MIN, KING_MAX = 3, 20
KING_LOBBY_SEC = 900
KING_GAMES: dict = {}
_king_rng = random.SystemRandom()


class KingGame:
    def __init__(self, channel_id: int, host_id: int, max_players: int):
        self.channel_id = channel_id
        self.host_id = host_id
        self.max_players = max_players
        self.players: list = [host_id]
        self.started = False
        self.message_id: Optional[int] = None


def _king_is_host(interaction: discord.Interaction, game: KingGame) -> bool:
    perms = getattr(interaction.user, "guild_permissions", None)
    return interaction.user.id == game.host_id or bool(perms and perms.manage_guild)


def _king_release(game: KingGame) -> None:
    if KING_GAMES.get(game.channel_id) is game:
        del KING_GAMES[game.channel_id]


def king_lobby_embed(game: KingGame) -> discord.Embed:
    e = make_embed("👑 王様ゲーム 参加者募集中",
                   f"ホスト: <@{game.host_id}>\n「参加する」を押して参加してください。\n"
                   f"{KING_MIN}人以上({game.max_players}人まで)集まったら、ホストが「開始」を押します。", YELLOW)
    e.add_field(name=f"参加者 ({len(game.players)}/{game.max_players})",
                value="\n".join(f"{i}. <@{u}>" for i, u in enumerate(game.players, 1)), inline=False)
    e.set_footer(text="開始すると王様と番号が自動で決まり、番号はDMで届きます(DMを受け取れる設定にしてください)")
    return e


class KingLobbyView(discord.ui.View):
    def __init__(self, game: KingGame):
        super().__init__(timeout=KING_LOBBY_SEC)
        self.game = game

    @discord.ui.button(label="参加する", emoji="🙋", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.game
        if interaction.user.id in g.players:
            return await interaction.response.send_message("すでに参加しています。", ephemeral=True)
        if len(g.players) >= g.max_players:
            return await interaction.response.send_message("❌ 満員です。", ephemeral=True)
        g.players.append(interaction.user.id)
        await interaction.response.edit_message(embed=king_lobby_embed(g))

    @discord.ui.button(label="退出", style=discord.ButtonStyle.secondary)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.game
        if interaction.user.id not in g.players:
            return await interaction.response.send_message("参加していません。", ephemeral=True)
        if interaction.user.id == g.host_id:
            return await interaction.response.send_message("ホストは退出できません。やめる場合は「中止」を押してください。", ephemeral=True)
        g.players.remove(interaction.user.id)
        await interaction.response.edit_message(embed=king_lobby_embed(g))

    @discord.ui.button(label="開始", emoji="▶️", style=discord.ButtonStyle.primary)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.game
        if not _king_is_host(interaction, g):
            return await interaction.response.send_message("❌ 開始できるのはホストだけです。", ephemeral=True)
        if len(g.players) < KING_MIN:
            return await interaction.response.send_message(f"❌ {KING_MIN}人以上必要です(現在 {len(g.players)}人)。", ephemeral=True)
        g.started = True
        _king_release(g)
        self.stop()

        order = g.players[:]
        _king_rng.shuffle(order)
        king = order[0]
        numbers = {uid: i for i, uid in enumerate(order[1:], start=1)}

        e = make_embed("👑 王様ゲーム スタート!",
                       f"王様は <@{king}> さんです!\n"
                       "各自の番号はDMで送りました。王様の命令を待ちましょう。\n"
                       "(命令は自由に、チャンネルで「○番が△番に…」のように出してください)", YELLOW)
        e.add_field(name=f"参加者 ({len(g.players)}人)", value=" ".join(f"<@{u}>" for u in g.players), inline=False)
        e.add_field(name="番号", value=f"1〜{len(g.players) - 1}番", inline=True)
        await interaction.response.edit_message(
            embed=e, view=None, allowed_mentions=discord.AllowedMentions.none())

        failed = []
        for uid in g.players:
            if uid == king:
                de = make_embed("👑 あなたは王様です!", f"**{interaction.guild.name}** の王様ゲームで王様に選ばれました。\n"
                                "チャンネルで好きな命令を出してください。(番号は 1〜%d番)" % (len(g.players) - 1), YELLOW)
            else:
                de = make_embed(f"🔢 あなたは {numbers[uid]}番 です", f"**{interaction.guild.name}** の王様ゲームの番号です。\n"
                                "王様の命令を待ちましょう。(他の人に見せないでね)", BLUE)
            try:
                user = interaction.guild.get_member(uid) or await bot.fetch_user(uid)
                await user.send(embed=de)
            except (discord.Forbidden, discord.HTTPException):
                failed.append(uid)
        if failed:
            await interaction.followup.send(
                "⚠️ " + " ".join(f"<@{u}>" for u in failed)
                + " にDMを送れませんでした。DMを許可してから、もう一度 `/ousama` でやり直してください。",
                allowed_mentions=discord.AllowedMentions(users=[discord.Object(id=u) for u in failed]))

    @discord.ui.button(label="中止", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        g = self.game
        if not _king_is_host(interaction, g):
            return await interaction.response.send_message("❌ 中止できるのはホストだけです。", ephemeral=True)
        _king_release(g)
        self.stop()
        await interaction.response.edit_message(embed=make_embed("👑 王様ゲーム", "募集を中止しました。", GRAY), view=None)

    async def on_timeout(self):
        g = self.game
        if g.started:
            return
        _king_release(g)
        ch = bot.get_channel(g.channel_id)
        if ch and g.message_id:
            try:
                await ch.get_partial_message(g.message_id).edit(
                    embed=make_embed("👑 王様ゲーム", "募集がタイムアウトしました。", GRAY), view=None)
            except discord.HTTPException:
                pass


@bot.tree.command(name="ousama", description="王様ゲームを始めます(王様と番号を自動で決めてDMで通知)")
@app_commands.describe(max_players=f"最大参加人数({KING_MIN}〜{KING_MAX}、既定10)")
@app_commands.guild_only()
async def ousama(interaction: discord.Interaction, max_players: app_commands.Range[int, KING_MIN, KING_MAX] = 10):
    if interaction.channel_id in KING_GAMES:
        return await interaction.response.send_message("❌ このチャンネルでは、すでに王様ゲームを募集中です。", ephemeral=True)
    game = KingGame(interaction.channel_id, interaction.user.id, max_players)
    KING_GAMES[interaction.channel_id] = game
    await interaction.response.send_message(embed=king_lobby_embed(game), view=KingLobbyView(game))
    try:
        game.message_id = (await interaction.original_response()).id
    except discord.HTTPException:
        pass


VERIFY_MODES = {"button": "ボタン認証", "math": "計算認証", "image": "画像認証(CAPTCHA)", "web": "Web認証(ブラウザで確認)"}
VIOLATION_MODES = {"deny": "拒否のみ(一時ロック)", "kick": "キック"}
CAPTCHA_CHARS = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CHALLENGE_TTL = 180
RAID_VERIFY_SECONDS = 600
RAID_MIN_ACCOUNT_DAYS = 7
DANGEROUS_PERMS = (
    "administrator", "manage_guild", "manage_roles", "manage_channels", "manage_messages",
    "manage_webhooks", "kick_members", "ban_members", "moderate_members", "mention_everyone",
    "manage_nicknames", "view_audit_log",
)
MODE_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in VERIFY_MODES.items()]
VIOLATION_CHOICES = [app_commands.Choice(name=n, value=k) for k, n in VIOLATION_MODES.items()]

def _safe_auto(g, r, actor=None):
    return bool(r and g.me and r.guild.id == g.id and bot_can_grant(g, r)
                and not dangerous(r) and r.id not in lg.get(g.id)["ranks"].values()
                and (actor is None or (actor.guild.id == g.id and actor.guild_permissions.administrator
                     and (actor.id == g.owner_id or r < actor.top_role))))

def _proof_context(member):
    g = member.guild
    v = store.get(g.id)["verify"]
    return (member.joined_at, verify_effective(g.id), v["role"], v["unverified_role"],
            v["enabled"], v["bot_check"], v["block_alt_ip"], v["block_vpn"],
            v.get("revision", 0), v["pending"].get(str(member.id)))

def _can_finish(member, context):
    v = store.get(member.guild.id)["verify"]
    return (member.joined_at is not None and context == _proof_context(member)
            and v["enabled"] and not suspect_reasons(member, v)
            and verify_lock.get((member.guild.id,member.id),0) <= time.time()
            and (discord.utils.utcnow()-member.created_at).days >= context[1][1])

def _invalidate(key, reset_notice=True):
    verify_challenges.pop(key,None)
    verify_issued.pop(key,None)
    if reset_notice:
        suspect_notified.discard(key)
    for token,rec in list(web_nonces.items()):
        if (rec["g"],rec["u"]) == key:
            del web_nonces[token]

def _save_attempts(key):
    count, start = verify_fails.get(key,(0,0))
    until = verify_lock.get(key,0)
    with _db:
        if until or count:
            _db.execute("INSERT OR REPLACE INTO attempts VALUES(?,?,?,?,?)", (*key,count,start,until))
        else:
            _db.execute("DELETE FROM attempts WHERE gid=? AND uid=?",key)

def _reset_attempts(key):
    _invalidate(key)
    verify_lock.pop(key,None)
    verify_fails.pop(key,None)
    _save_attempts(key)

async def _bulk_grant(g, actor, member, role):
    async with _lock_for("member",g.id,member.id):
        v = store.get(g.id)["verify"]
        current = await g.fetch_member(member.id)
        actor = g.get_member(actor.id)
        if (not actor or not _safe_auto(g,g.get_role(role.id),actor) or not v["enabled"]
                or role.id != v["role"] or current.bot or role in current.roles
                or str(current.id) in v["pending"] or current.joined_at != member.joined_at
                or verify_lock.get((g.id,member.id),0) > time.time()
                or suspect_reasons(current,v) or any(r.id == v["unverified_role"] for r in current.roles)):
            return False
        await current.add_roles(role,reason="AZQ BOT 一括認証")
        _reset_attempts((g.id,member.id))
        return True

async def _kick_current(member, reason, pending=None):
    g = member.guild
    v = store.get(g.id)["verify"]
    try:
        fresh = await g.fetch_member(member.id)
        r = g.get_role(v["role"] or 0)
        if (not v["enabled"] or not r or r in fresh.roles or fresh.guild_permissions.administrator
                or fresh.id == g.owner_id or fresh.top_role >= g.me.top_role or not g.me.guild_permissions.kick_members
                or fresh.joined_at is None or fresh.joined_at != member.joined_at):
            return False
        if pending is not None and (v["pending"].get(str(fresh.id)) != pending
                or not v["kick_minutes"] or fresh.joined_at.timestamp() >= pending+1
                or time.time()-pending < v["kick_minutes"]*60):
            return False
        await fresh.kick(reason="[AZQ BOT 認証] "+reason)
    except discord.HTTPException:
        log.warning("認証キック未完了 guild=%s",g.id)
        return False
    v["stats"]["kicked"] += 1
    v["pending"].pop(str(member.id),None)
    _invalidate((g.id,member.id))
    flag_member(v,member.id)
    store.save()
    await try_dm(member, f"{g.name} の認証キック。理由: {reason}")
    return True


verify_challenges: dict = {}
verify_fails: dict = {}
verify_lock: dict = {}
verify_last: dict = {}
raid_until: dict = {}
verify_issued: dict = {}
recent_joins: dict = defaultdict(lambda: deque(maxlen=50))
suspect_notified: set = set()
SOLVE_MIN_SECONDS = {"math": 2.0, "image": 3.0}
SUSPECT_CHOICES = [app_commands.Choice(name="管理者の承認待ちにする(/verify approve で承認)", value="hold"),
                   app_commands.Choice(name="キックする", value="kick")]


class IPRanges:
    """IPv4/IPv6のCIDR一覧を、結合・ソートして保持する(IPv4は array なので省メモリ)。判定は二分探索。"""

    def __init__(self):
        self.starts, self.ends = array("L"), array("L")
        self.starts6, self.ends6 = [], []       # 128bitなので array に入らない

    @staticmethod
    def _merge_spans(spans: list) -> list:
        spans.sort()
        merged = []
        for a, b in spans:
            if merged and a <= merged[-1][1] + 1:
                merged[-1][1] = max(merged[-1][1], b)
            else:
                merged.append([a, b])
        return merged

    def load(self, lines) -> int:
        spans = {4: [], 6: []}
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            try:
                net = ipaddress.ip_network(line, strict=False)
            except ValueError:
                continue
            spans[net.version].append((int(net.network_address), int(net.broadcast_address)))
        v4, v6 = self._merge_spans(spans[4]), self._merge_spans(spans[6])
        self.starts, self.ends = array("L", (a for a, _ in v4)), array("L", (b for _, b in v4))
        self.starts6, self.ends6 = [a for a, _ in v6], [b for _, b in v6]
        return len(v4) + len(v6)

    def contains(self, ip: str) -> bool:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        if addr.version == 6 and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        starts, ends = (self.starts, self.ends) if addr.version == 4 else (self.starts6, self.ends6)
        n = int(addr)
        i = bisect.bisect_right(starts, n) - 1
        return i >= 0 and n <= ends[i]


vpn_ranges = IPRanges()
VPN_LIST_FILE = os.path.join(DATA_DIR, "vpn_ranges.txt")


def _load_vpn_file() -> int:
    if not os.path.exists(VPN_LIST_FILE):
        return 0
    with open(VPN_LIST_FILE, encoding="utf-8", errors="replace") as f:
        return vpn_ranges.load(f)


async def vpn_list_loop() -> None:
    """VPN/データセンターのIPレンジを読み込み、24時間ごとに更新する"""
    await bot.wait_until_ready()
    loop = asyncio.get_running_loop()
    while True:
        try:
            old = os.path.exists(VPN_LIST_FILE) and (time.time() - os.path.getmtime(VPN_LIST_FILE)) < 86400
            if VPN_LIST_AUTO and not old:
                parts = []
                for url in VPN_LIST_URLS:
                    async with bot.session.get(url, timeout=aiohttp.ClientTimeout(total=60)) as r:
                        if r.status == 200:
                            parts.append(await r.text())
                        else:
                            log.warning("VPNリストの取得に失敗 HTTP %s: %s", r.status, url)
                text = "\n".join(parts)
                if text.count("\n") > 1000:
                    tmp = VPN_LIST_FILE + ".part"
                    with open(tmp, "w", encoding="utf-8") as f:
                        f.write(text)
                    os.replace(tmp, VPN_LIST_FILE)
            n = await loop.run_in_executor(None, _load_vpn_file)
            log.info("VPN・データセンターのIPレンジ: %s件を読み込みました", n) if n else log.warning(
                "VPNリストがありません。VPN判定(block_vpn)は動作しません。(%s)", VPN_LIST_FILE)
        except Exception:
            log.exception("VPNリストの更新に失敗しました")
        await asyncio.sleep(6 * 3600)


def _ip_salt() -> bytes:
    path = os.path.join(DATA_DIR, "ip_salt.key")
    if not os.path.exists(path):
        with open(path, "wb") as f:
            f.write(secrets.token_bytes(32))
        os.chmod(path, 0o600)
    with open(path, "rb") as f:
        return f.read()


def ip_hash(ip: str, gid: int = 0) -> str:
    """サブ垢検出用に、IPを一方向のハッシュにして保存する(IPv6は同じ家庭を同一視するため /64 でまとめる)"""
    addr = ipaddress.ip_address(ip)
    key = str(ipaddress.ip_network(f"{ip}/64", strict=False)) if addr.version == 6 else ip
    if gid:
        key = f"v2|{gid}|{key}"
    return hmac.new(_ip_salt(), key.encode(), hashlib.sha256).hexdigest()[:20]


WEB_TTL = 600
web_nonces: dict = {}


def make_web_link(guild_id: int, user_id: int, interaction: Optional[discord.Interaction] = None) -> str:
    now = time.time()
    for k in [k for k, r in web_nonces.items() if r["exp"] < now]:
        web_nonces.pop(k, None)
    if len(web_nonces) >= 10000:
        raise RuntimeError("一時的に混雑しています")
    n = secrets.token_urlsafe(18)
    web_nonces[n] = {"g": guild_id, "u": user_id, "cookie": secrets.token_urlsafe(16), "exp": now + WEB_TTL,
                     "i": interaction, "context": _proof_context(interaction.user)}
    return f"{WEB_URL}/v?t={n}"


async def notify_web_verified(interaction: Optional[discord.Interaction], member: discord.Member,
                              text: str = "✅ 認証が完了しました!ようこそ!") -> None:
    """Web認証の結果をDiscord側に知らせる。元の(自分だけに見える)メッセージを書き換え、できなければDMで送る"""
    if interaction is not None:
        try:
            await interaction.edit_original_response(content=text, view=None)
            return
        except discord.HTTPException:
            pass
    await try_dm(member, text)


CF_PROXY = (os.getenv("CF_PROXY") or "").strip() == "1"
CF_NETS = [ipaddress.ip_network(n) for n in (
    "173.245.48.0/20", "103.21.244.0/22", "103.22.200.0/22", "103.31.4.0/22", "141.101.64.0/18",
    "108.162.192.0/18", "190.93.240.0/20", "188.114.96.0/20", "197.234.240.0/22", "198.41.128.0/17",
    "162.158.0.0/15", "104.16.0.0/13", "104.24.0.0/14", "172.64.0.0/13", "131.0.72.0/22",
    "2400:cb00::/32", "2606:4700::/32", "2803:f800::/32", "2405:b500::/32",
    "2405:8100::/32", "2a06:98c0::/29", "2c0f:f248::/32")]


def _is_cf_peer(remote: str) -> bool:
    try:
        ip = ipaddress.ip_address(remote)
    except ValueError:
        return False
    return any(ip in n for n in CF_NETS if n.version == ip.version)


def client_ip(request) -> str:
    """接続元が Cloudflare のときだけ CF-Connecting-IP を信用する(偽装対策)"""
    remote = request.remote or ""
    if CF_PROXY and _is_cf_peer(remote):
        v = request.headers.get("CF-Connecting-IP", "").strip()
        try:
            ipaddress.ip_address(v)
            return v
        except ValueError:
            pass
    return remote


def _ip_key(ip) -> str:
    """回数制限用のキー。IPv6は1回線で大量のアドレスを使えるため /64 でまとめる"""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return str(ip)
    if addr.version == 4:
        return str(addr)
    if addr.ipv4_mapped:
        return str(addr.ipv4_mapped)
    return str(ipaddress.IPv6Network((int(addr), 64), strict=False))


def _rate_ok(ip):
    return _admit("ip", _ip_key(ip), 20)


def _esc(x) -> str:
    return str(x).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;").replace("'", "&#39;")


WEB_PAGE_CSS = """:root {
  --bg: #edf0ec;
  --text: #14201c;
  --accent: #0a6a58;
  --line: color-mix(in srgb, var(--text) 22%, var(--bg));
  --panel: color-mix(in srgb, var(--text) 5%, var(--bg));
  --mute: color-mix(in srgb, var(--text) 74%, var(--bg));
}
* { box-sizing: border-box; }
body {
  display: grid;
  place-items: center;
  min-height: 100%;
  margin: 0;
  padding: 16px;
  font: 14px/1.6 "Hiragino Sans", "Yu Gothic UI", "Noto Sans JP", Meiryo, sans-serif;
  color: var(--text);
  background: var(--bg);
}
.card {
  width: 100%;
  max-width: 480px;
  padding: 24px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 4px;
}
h1 { margin: 0 0 16px; font-size: 20px; font-weight: 700; }
p { margin: 0 0 16px; }
a { text-decoration: underline; color: var(--accent); }
code {
  padding: 0 8px;
  font-size: 12px;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.sub { font-size: 12px; color: var(--mute); }
.err {
  padding: 8px 16px;
  font-weight: 700;
  border: 1px solid var(--text);
  border-radius: 4px;
}
.g-recaptcha { min-height: 78px; margin: 16px 0 8px; }
button {
  height: 40px;
  padding: 0 24px;
  font: inherit;
  font-weight: 700;
  color: var(--bg);
  background: var(--accent);
  border: 1px solid var(--accent);
  border-radius: 4px;
  transition: background-color 150ms ease-out, opacity 150ms ease-out;
  cursor: pointer;
}
button:hover { background: var(--text); border-color: var(--text); }
button:disabled { opacity: 0.4; cursor: not-allowed; }
button:disabled:hover { background: var(--accent); border-color: var(--accent); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
"""


# ---- IPの地域 と ブラウザのタイムゾーン の照合(食い違い = VPN扱い) ----
_TZ_ALIAS = {
    "Asia/Calcutta": "Asia/Kolkata", "Asia/Saigon": "Asia/Ho_Chi_Minh", "Asia/Katmandu": "Asia/Kathmandu",
    "Asia/Rangoon": "Asia/Yangon", "Asia/Dacca": "Asia/Dhaka", "Europe/Kiev": "Europe/Kyiv",
    "Atlantic/Faeroe": "Atlantic/Faroe", "America/Buenos_Aires": "America/Argentina/Buenos_Aires",
    "America/Indianapolis": "America/Indiana/Indianapolis", "Pacific/Truk": "Pacific/Chuuk",
    "Pacific/Ponape": "Pacific/Pohnpei", "Asia/Thimbu": "Asia/Thimphu", "Asia/Ujung_Pandang": "Asia/Makassar",
}
_TZ_ALIAS.update({v: k for k, v in list(_TZ_ALIAS.items())})
_TZ_CC: Optional[dict] = None


def _tz_country_map() -> dict:
    """タイムゾーン名 → 属する国コードの集合(zone.tab / zone1970.tab から1回だけ作る)"""
    global _TZ_CC
    if _TZ_CC is not None:
        return _TZ_CC
    texts = []
    dirs = []
    try:
        import zoneinfo
        dirs += list(zoneinfo.TZPATH)
    except Exception:
        pass
    dirs += ["/usr/share/zoneinfo", "/usr/share/lib/zoneinfo", "/usr/lib/zoneinfo"]
    for d in dirs:
        for fn in ("zone.tab", "zone1970.tab"):
            try:
                with open(os.path.join(d, fn), encoding="utf-8") as f:
                    texts.append(f.read())
            except OSError:
                pass
    try:
        import importlib.resources as ir
        base = ir.files("tzdata").joinpath("zoneinfo")
        for fn in ("zone.tab", "zone1970.tab"):
            f = base.joinpath(fn)
            if f.is_file():
                texts.append(f.read_text(encoding="utf-8"))
    except Exception:
        pass
    m: dict = {}
    for text in texts:
        for line in text.splitlines():
            if not line.strip() or line.startswith("#"):
                continue
            cols = line.split("\t")
            if len(cols) >= 3:
                m.setdefault(cols[2].strip(), set()).update(c for c in cols[0].split(",") if c)
    _TZ_CC = m
    if not m:
        log.warning("zone.tab が見つかりません。タイムゾーンの照合はできません(pip install tzdata を推奨)")
    return m


def _tz_countries(tz: str) -> set:
    m = _tz_country_map()
    return m.get(tz) or m.get(_TZ_ALIAS.get(tz, "")) or set()


def _tz_offset(name: str) -> Optional[timedelta]:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo(name)).utcoffset()
    except Exception:
        return None


def cf_country(request) -> Optional[str]:
    """Cloudflare経由のときだけ CF-IPCountry を信用する(T1 = Tor)"""
    if CF_PROXY and _is_cf_peer(request.remote or ""):
        v = request.headers.get("CF-IPCountry", "").strip().upper()
        if v != "XX" and re.fullmatch(r"[A-Z]{2}", v):
            return v
    return None


def _country_offsets(cc: str) -> set:
    """国コードに属するタイムゾーンの、現在のUTCオフセットの集合"""
    offs = {_tz_offset(name) for name, ccs in _tz_country_map().items() if cc in ccs}
    offs.discard(None)
    return offs


def geo_tz_check(request, tz: str) -> tuple:
    """Cloudflareが付ける国コードと、ブラウザのタイムゾーンを照合する。
    利用者のIPは外部に送らない。国コードが無い(Cloudflare経由でない)ときは照合しない。
    戻り値: (判定, 詳細)  判定 = ok / mismatch(食い違い) / no_tz(ブラウザのTZが取れない) / tor / unknown(調べられず → 通す)"""
    if not GEO_TZ_CHECK:
        return "ok", ""
    tz = (tz or "").strip()
    if len(tz) > 64 or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}", tz):
        return "no_tz", ""
    cc = cf_country(request)
    if cc == "T1":
        return "tor", "Tor"
    if not cc:
        return "unknown", ""
    ccs = _tz_countries(tz)
    if ccs:
        ok = cc in ccs
    else:  # UTC などの国を持たないTZは、UTCオフセットで比べる
        off, offs = _tz_offset(tz), _country_offsets(cc)
        if off is None or not offs:
            return "unknown", ""
        ok = off in offs
    return ("ok", "") if ok else ("mismatch", f"IPの国: {cc} / ブラウザのTZ: {tz}")


def web_page(body: str, status: int = 200, script: str = "") -> web.Response:
    html = ('<!DOCTYPE html><html lang="ja"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>認証</title><style>\n" + WEB_PAGE_CSS + "</style></head>"
            f'<body><div class="card">{body}</div>{script}</body></html>')
    return web.Response(text=html, status=status, content_type="text/html",
                        headers={"Cache-Control": "no-store", "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer"})


def _web_expired() -> web.Response:
    return web_page("<h1>リンクが無効です</h1><p>有効期限が切れたか、すでに使用されています。Discordの認証パネルから、もう一度ボタンを押してください。</p>", 400)


def web_disclosure(v: dict) -> str:
    """IPアドレスを使う確認がある時だけ、ボタンの下に1行で出す"""
    if not (v["block_vpn"] or v["block_alt_ip"]):
        return ""
    return '<p class="sub">IPアドレスとブラウザのタイムゾーンは不正対策の確認だけに使い、IPアドレスはそのままは保存しません。</p>'


def web_verify_form(guild: discord.Guild, v: dict, t: str, notice: str = "", status: int = 200) -> web.Response:
    """認証ページ(チェック + 「認証する」ボタン)を作る。notice があればエラー表示を付ける"""
    widget, btn_attr, script = "", "", ""
    if RECAPTCHA_READY:
        widget = (f'<div class="g-recaptcha" data-sitekey="{_esc(RECAPTCHA_SITE_KEY)}" data-callback="recaptchaOk" '
                  'data-expired-callback="recaptchaNg" data-error-callback="recaptchaNg"></div>')
        btn_attr = " disabled"
        script = ('<script>\nconst confirmButton = document.getElementById("azqBtn");\n'
                  'function recaptchaOk() { confirmButton.disabled = false; }\n'
                  'function recaptchaNg() { confirmButton.disabled = true; }\n</script>'
                  '<script src="https://www.google.com/recaptcha/api.js" async defer></script>')
    tz_field = ""
    if v["block_vpn"] and GEO_TZ_CHECK:
        tz_field = '<input type="hidden" name="tz" id="azqTz" value="">'
        script += ('<script>try{document.getElementById("azqTz").value='
                   'Intl.DateTimeFormat().resolvedOptions().timeZone||"";}catch(e){}</script>')
    err = f'<p class="err">エラー: {_esc(notice)}</p>' if notice else ""
    lead = "チェックを入れて「認証する」を押してください。" if RECAPTCHA_READY else "「認証する」を押してください。"
    return web_page(f"<h1>{_esc(guild.name)} の認証</h1><p>{lead}</p>{err}"
                    f'<form method="POST" action="/v"><input type="hidden" name="t" value="{_esc(t)}">{tz_field}{widget}'
                    f'<button id="azqBtn" type="submit"{btn_attr}>認証する</button></form>{web_disclosure(v)}', status, script)


async def verify_recaptcha(token: str) -> tuple:
    """reCAPTCHAのトークンをGoogleのサーバーで検証する。戻り値: (成功したか, 失敗時にユーザーへ見せる文)"""
    if not token:
        return False, "「私はロボットではありません」にチェックを入れてください。"
    try:
        async with bot.session.post(RECAPTCHA_VERIFY_URL, data={"secret": RECAPTCHA_SECRET_KEY, "response": token},
                                    timeout=aiohttp.ClientTimeout(total=10)) as r:
            j = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as e:
        log.warning("reCAPTCHAの検証サーバーに接続できませんでした: %s", e)
        return False, "reCAPTCHAの確認サーバーに接続できませんでした。少し待ってからもう一度お試しください。"
    if not isinstance(j, dict) or not j.get("success"):
        codes = (j.get("error-codes") if isinstance(j, dict) else None) or []
        if "missing-input-secret" in codes or "invalid-input-secret" in codes:
            log.error("reCAPTCHAのシークレットキーが正しくありません(RECAPTCHA_SECRET_KEY を確認してください): %s", codes)
            return False, "設定エラーです。サーバー管理者に連絡してください。"
        log.info("reCAPTCHA検証に失敗: %s", codes)
        return False, "確認に失敗しました(期限切れの可能性があります)。もう一度チェックを入れてください。"
    host, got = (urlparse(WEB_URL).hostname or "").lower(), str(j.get("hostname") or "").lower()
    if host and got and got != host:
        log.warning("reCAPTCHAのホスト名が一致しません: %s != %s", got, host)
        return False, "確認に失敗しました。もう一度お試しください。"
    return True, ""


async def web_verify_get(request):
    if not _rate_ok(client_ip(request)):
        return web_page("<h1>アクセスが多すぎます</h1><p>しばらく待ってからやり直してください。</p>", 429)
    t = request.query.get("t", "")
    rec = web_nonces.get(t)
    if not rec or rec["exp"] < time.time():
        return _web_expired()
    guild = bot.get_guild(rec["g"])
    if not guild:
        return _web_expired()
    v = store.get(guild.id)["verify"]
    resp = web_verify_form(guild, v, t)
    resp.set_cookie("azq_v", rec["cookie"], max_age=WEB_TTL, httponly=True, samesite="Lax",
                    secure=WEB_URL.startswith("https"))
    return resp


async def web_verify_post(request):
    ip_s = client_ip(request)
    if not _rate_ok(ip_s):
        return web_page("<h1>アクセスが多すぎます</h1><p>しばらく待ってからやり直してください。</p>", 429)
    form = await request.post()
    t = str(form.get("t", ""))
    rec = web_nonces.get(t)
    if not rec or rec["exp"] < time.time() or request.cookies.get("azq_v") != rec["cookie"]:
        web_nonces.pop(t, None)
        return _web_expired()
    if RECAPTCHA_READY:
        ok, why = await verify_recaptcha(str(form.get("g-recaptcha-response", "")))
        if not ok:
            rec["tries"] = rec.get("tries", 0) + 1
            g = bot.get_guild(rec["g"])
            if rec["tries"] >= 5 or not g:
                web_nonces.pop(t, None)
                return _web_expired()
            return web_verify_form(g, store.get(g.id)["verify"], t, why, 400)
    async with _lock_for("member",rec["g"],rec["u"]):
        if web_nonces.pop(t,None) is not rec or rec["exp"] <= time.time():
            return _web_expired()
        async with _lock_for("ip",rec["g"],ip_hash(ip_s,rec["g"]) if _valid_ip(ip_s) else "unknown"):
            return await _finish_web(request, form, rec, ip_s)

def _valid_ip(value):
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False

async def _finish_web(request,form,rec,ip_s):
    guild = bot.get_guild(rec["g"])
    member = guild.get_member(rec["u"]) if guild else None
    if not guild or not member:
        return web_page("<h1>確認できません</h1><p>サーバーに参加しているか確認してください。</p>", 400)
    cfg = store.get(guild.id)
    v = cfg["verify"]
    if not verify_active(cfg):
        return web_page("<h1>認証は現在利用できません</h1>", 400)
    if rec["exp"]<=time.time() or not _can_finish(member,rec["context"]):
        return _web_expired()
    vrole = guild.get_role(v["role"]) if v["role"] else None
    if vrole and vrole in member.roles:
        return web_page("<h1>すでに認証済みです</h1><p>Discordに戻ってください。</p>")

    if v["block_vpn"] or v["block_alt_ip"]:
        try:
            ip = ipaddress.ip_address(ip_s)
        except ValueError:
            ip = None
        if ip is None or ip.is_private or ip.is_loopback or ip.is_link_local:
            log.warning("Web認証: 接続元IPを確認できません。リバースプロキシ等を挟んでいないか確認してください")
            return web_page("<h1>設定エラー</h1><p>接続元を確認できませんでした。管理者に連絡してください。</p>", 500)
        vpn_hit = v["block_vpn"] and vpn_ranges.contains(ip_s)
        tz_state, tz_info = "ok", ""
        if v["block_vpn"] and not vpn_hit:
            tz_state, tz_info = geo_tz_check(request, str(form.get("tz", "")))
        if vpn_hit or tz_state in ("mismatch", "no_tz", "tor"):
            v["stats"]["denied"] += 1
            store.save()
            why_log = ("VPN・データセンターのIPレンジに該当" if vpn_hit else
                       "IPの地域とブラウザのタイムゾーンが一致しない\n" + tz_info if tz_state == "mismatch" else
                       "Tor経由の接続" if tz_state == "tor" else "ブラウザのタイムゾーンを取得できない")
            await send_log(guild, make_embed("🛡️ VPN・プロキシの可能性(Web認証を拒否)",
                                             f"{member.mention} (`{member.id}`)\n理由: {why_log}\n問題なければ `/verify approve` で承認できます。", YELLOW))
            if tz_state == "no_tz":
                return web_page("<h1>認証できませんでした</h1><p>ブラウザのタイムゾーンを確認できませんでした。<br>JavaScriptを有効にして、Discordの認証ボタンからやり直してください。</p>", 403)
            extra = ("<br>VPNを使っていなくても、端末のタイムゾーンが実際の地域と違う設定だとこの表示になります。"
                     if tz_state == "mismatch" else "")
            return web_page("<h1>認証できませんでした</h1><p>VPN・プロキシ・データセンターの回線の可能性があります。<br>VPNなどを切ってから、Discordの認証ボタンでやり直してください。"
                            + extra + "</p>", 403)
        if v["block_alt_ip"]:
            h, uid = ip_hash(ip_s,guild.id), str(member.id)
            old = ip_hash(ip_s)
            users = list(dict.fromkeys(v["ip_hashes"].get(h,[]) + v["ip_hashes"].get(old,[])))
            others = [u for u in users if u != uid]
            log.info("Web認証(同一回線チェック): guild=%s user=%s 同じ回線の別アカウント=%d件 / 記録済みの回線=%d件",
                     guild.id, uid, len(others), len(v["ip_hashes"]))
            if others:
                reason = "同じ回線から別のアカウントが認証済み(サブ垢の疑い)"
                v["stats"]["denied"] += 1
                store.save()
                kick = v["suspect_action"] == "kick"
                await send_log(guild, make_embed("🛡️ " + ("サブ垢の疑いでキック" if kick else "サブ垢の疑い(認証を拒否)"),
                                                 f"{member.mention} (`{member.id}`)\n同じ回線で認証済み: " + " ".join(f"<@{u}>" for u in others[:5])
                                                 + ("" if kick else "\n家族・学校など同じ回線の別人の場合は `/verify approve` で承認できます。"), YELLOW))
                if kick:
                    await kick_for_verify(member, reason)
                    return web_page("<h1>認証できませんでした</h1>", 403)
                await notify_web_verified(rec.get("i"), member,
                                          "🚫 認証を拒否しました。同じ回線から別のアカウントがすでに認証しています。")
                return web_page("<h1>認証を拒否しました</h1><p>同じ回線から別のアカウントがすでに認証しているため、認証できません。<br>"
                                "心当たりがない場合は、サーバー管理者に連絡してください。</p>", 403)
    err = await grant_verification(guild, member, "Web認証", proof=rec["context"])
    if not err and "h" in locals() and v["block_alt_ip"]:
        v["ip_hashes"].pop(old,None)
        v["ip_hashes"][h] = list(dict.fromkeys(users+[uid]))
        _cap(v["ip_hashes"],5000)
        store.save()
    if err:
        return web_page(f"<h1>認証できませんでした</h1><p>{_esc(err)}</p>", 500)
    await notify_web_verified(rec.get("i"), member)
    return web_page("<h1>認証が完了しました</h1><p>Discordに戻ってください。</p>")


def is_default_avatar(member: discord.abc.User) -> bool:
    return "/embed/avatars/" in member.display_avatar.url


def _cap(d: dict, n: int) -> None:
    while len(d) > n:
        d.pop(next(iter(d)))


def flag_member(v: dict, user_id: int) -> None:
    v["flagged"][str(user_id)] = int(time.time())
    _cap(v["flagged"], 1000)


def suspect_reasons(member: discord.Member, v: dict) -> list:
    """認証ボタンを押した時点の、疑わしい理由(参加時に記録した理由 + デフォルトアイコン)"""
    reasons = []
    if v["block_default_avatar"] and is_default_avatar(member):
        reasons.append("デフォルトアイコンのまま")
    if r := v["suspects"].get(str(member.id)):
        reasons.append(r)
    return reasons


def detect_join_suspects(member: discord.Member, v: dict) -> list:
    """参加時の判定: 再参加 / 作成時刻が近いアカウントの集団参加。疑わしければ理由を記録して返す。"""
    now, created, uid = time.time(), member.created_at.timestamp(), str(member.id)
    reasons = []
    if v["block_rejoin"] and uid in v["flagged"]:
        reasons.append("認証失敗・未認証でキックされた後の再参加")
    rj = recent_joins[member.guild.id]
    if v["block_cluster"]:
        near = [u for (u, c, j) in rj if now - j < 3600 and abs(c - created) < 600 and u != member.id]
        if len(near) >= 2:
            reasons.append(f"作成時刻が近いアカウントが1時間以内に{len(near) + 1}件参加(サブ垢の疑い)")
            for u in near:
                v["suspects"].setdefault(str(u), "作成時刻が近いアカウントの集団参加(サブ垢の疑い)")
    rj.append((member.id, created, now))
    if reasons:
        v["suspects"][uid] = " / ".join(reasons)
        _cap(v["suspects"], 500)
    return reasons

verify_group = app_commands.Group(
    name="verify", description="メンバー認証の設定・管理",
    default_permissions=discord.Permissions(administrator=True), guild_only=True,
)


def verify_active(cfg: dict) -> bool:
    v = cfg["verify"]
    return bool(v["enabled"] and v["role"])


def verify_effective(guild_id: int):
    v = store.get(guild_id)["verify"]
    raid = raid_until.get(guild_id, 0) > time.time()
    if raid:
        return ("web" if v["mode"] == "web" else "image"), max(v["min_account_days"], RAID_MIN_ACCOUNT_DAYS), True
    return v["mode"], v["min_account_days"], False


def role_problem(interaction: discord.Interaction, role: discord.Role, check_dangerous: bool = False) -> Optional[str]:
    g = interaction.guild
    if role.guild.id != g.id:
        return "サーバーが一致しません。"
    if check_dangerous and role.id in lg.get(g.id)["ranks"].values():
        return "管理用の役職は使用できません。"
    if role.is_default():
        return "@everyone は指定できません。"
    if role.managed:
        return "BOT/連携が管理しているロールは指定できません。"
    if role >= g.me.top_role:
        return "BOTのロールより上位(または同位)のロールです。サーバー設定でBOTのロールを上に移動してください。"
    if interaction.user.id != g.owner_id and role >= interaction.user.top_role:
        return "あなたと同位以上のロールは指定できません。"
    if check_dangerous:
        bad = [n for n in DANGEROUS_PERMS if getattr(role.permissions, n)]
        if bad:
            return "認証ロールに危険な権限が含まれています(誰でも認証すれば取得できるため): " + ", ".join(bad)
    return None


async def _eph(interaction: discord.Interaction, text: str) -> None:
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


def gen_math():
    op = secrets.choice(("+", "-", "×"))
    if op == "×":
        a, b = secrets.randbelow(8) + 2, secrets.randbelow(8) + 2
        return f"{a} × {b} = ?", str(a * b)
    a, b = secrets.randbelow(40) + 10, secrets.randbelow(9) + 1
    if op == "-":
        return f"{a} - {b} = ?", str(a - b)
    return f"{a} + {b} = ?", str(a + b)


def render_captcha(code: str, font_path: Optional[str]) -> io.BytesIO:
    rnd = random.SystemRandom()
    W, H = 340, 120
    img = Image.new("RGB", (W, H), (rnd.randint(215, 245), rnd.randint(215, 245), rnd.randint(215, 245)))
    try:
        font = ImageFont.truetype(font_path, 64) if font_path else ImageFont.load_default(size=64)
    except Exception:
        font = ImageFont.load_default()

    def noise_lines(n: int):
        d = ImageDraw.Draw(img)
        for _ in range(n):
            d.line([(rnd.randint(0, W), rnd.randint(0, H)), (rnd.randint(0, W), rnd.randint(0, H))],
                   fill=(rnd.randint(60, 190), rnd.randint(60, 190), rnd.randint(60, 190)), width=rnd.randint(1, 3))

    noise_lines(5)
    step = (W - 40) / len(code)
    for i, ch in enumerate(code):
        layer = Image.new("RGBA", (96, 96), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        color = (rnd.randint(0, 110), rnd.randint(0, 110), rnd.randint(0, 110), 255)
        try:
            d.text((48, 48), ch, font=font, fill=color, anchor="mm")
        except ValueError:
            d.text((24, 24), ch, font=font, fill=color)
        layer = layer.rotate(rnd.uniform(-30, 30), resample=Image.Resampling.BICUBIC)
        x = int(20 + step * i + step / 2 - 48 + rnd.randint(-4, 4))
        y = int(H / 2 - 48 + rnd.randint(-8, 8))
        img.paste(layer, (x, y), layer)
    noise_lines(4)
    d = ImageDraw.Draw(img)
    for _ in range(260):
        d.point((rnd.randint(0, W - 1), rnd.randint(0, H - 1)), fill=(rnd.randint(0, 160),) * 3)
    img = img.filter(ImageFilter.SMOOTH)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


def register_fail(key) -> int:
    now = time.time()
    rec = verify_fails.get(key)
    if not rec or now - rec[1] > 900:
        rec = [0, now]
    rec[0] += 1
    verify_fails[key] = rec
    return rec[0]


async def kick_for_verify(member, reason):
    return await _kick_current(member,reason)


async def grant_verification(guild: discord.Guild, member: discord.Member, method: str, *, proof=None, admin=None) -> Optional[str]:
    v = store.get(guild.id)["verify"]
    role = guild.get_role(v["role"]) if v["role"] else None
    try:
        fresh = await guild.fetch_member(member.id)
        role = guild.get_role(v["role"] or 0)
        ur = guild.get_role(v["unverified_role"] or 0)
        if fresh.joined_at != member.joined_at or not _safe_auto(guild,role,admin):
            return "⚠️ 認証ロールと参加状態を管理者に確認してください。"
        if admin is None and not _can_finish(fresh,proof):
            return "認証条件が変わりました。パネルから再度お試しください。"
        member = fresh
        if role not in member.roles:
            await member.add_roles(role, reason="AZQ BOT 認証")
        if ur and ur in member.roles:
            await member.remove_roles(ur, reason="AZQ BOT 認証完了")
    except discord.HTTPException:
        log.warning("認証ロールの付与に失敗 guild=%s member=%s", guild.id, member.id, exc_info=True)
        return "⚠️ ロールの付与に失敗しました。BOTの権限・ロール順位の確認を管理者に依頼してください。"
    key = (guild.id, member.id)
    _reset_attempts(key)
    v["suspects"].pop(str(member.id), None)
    v["pending"].pop(str(member.id), None)
    v["stats"]["verified"] += 1
    store.save()
    await apply_autorole(member)
    await send_log(guild, make_embed("✅ 認証完了", f"{member.mention} (`{member.id}`)\n方式: {method}", GREEN))
    return None

@_member_guard
async def check_answer(interaction: discord.Interaction, given: str, proof_id: str) -> None:
    await interaction.response.defer(ephemeral=True)
    guild, member = interaction.guild, interaction.user
    if guild is None or not isinstance(member, discord.Member):
        return
    v = store.get(guild.id)["verify"]
    role = guild.get_role(v["role"]) if v["role"] else None
    if not v["enabled"] or not role:
        return await interaction.followup.send("⚠️ 認証は現在無効です。", ephemeral=True)
    if role in member.roles:
        return await interaction.followup.send("✅ すでに認証済みです。", ephemeral=True)
    key, now = (guild.id, member.id), time.time()
    if verify_lock.get(key, 0) > now:
        return await interaction.followup.send(f"🚫 制限中です。<t:{int(verify_lock[key])}:R> に再試行できます。", ephemeral=True)
    current = verify_challenges.get(key)
    if not current or current[2] != proof_id or not _can_finish(member,current[3]):
        return await interaction.followup.send("新しい問題を発行してください。", ephemeral=True)
    chall = verify_challenges.pop(key, None)
    if not chall or chall[1] < now:
        return await interaction.followup.send("⌛ 問題の有効期限が切れました。パネルのボタンをもう一度押してください。", ephemeral=True)
    answer = re.sub(r"\s+", "", given).upper()
    issued = verify_issued.pop(key, None)
    too_fast = bool(v["bot_check"] and issued is not None
                    and now - issued < SOLVE_MIN_SECONDS["math" if chall[0].isdigit() else "image"])
    if too_fast:
        log.info("認証の回答が早すぎるため失敗扱い guild=%s member=%s (%.1f秒)", guild.id, member.id, now - issued)
    if not too_fast and secrets.compare_digest(answer.encode(), chall[0].encode()):
        err = await grant_verification(guild, member, "CAPTCHA", proof=chall[3])
        return await interaction.followup.send(err or "✅ 認証が完了しました!ようこそ!", ephemeral=True)

    count = register_fail(key)
    left = v["max_attempts"] - count
    v["stats"]["failed"] += 1
    if left > 0:
        _save_attempts(key)
        store.save()
        return await interaction.followup.send(f"❌ 答えが違います。(あと {left} 回)\nパネルのボタンを押すと新しい問題が出ます。", ephemeral=True)
    verify_fails.pop(key, None)
    verify_lock[key] = now + v["lockout_minutes"] * 60
    _save_attempts(key)
    store.save()
    await send_log(guild, make_embed("🚫 認証失敗(上限到達)",
                                     f"{member.mention} (`{member.id}`)\n{v['max_attempts']}回失敗 → {v['lockout_minutes']}分ロック"
                                     + ("+キック" if v["violation"] == "kick" else ""), RED))
    if v["violation"] == "kick":
        await interaction.followup.send("🚫 失敗が上限に達したためキックします。", ephemeral=True)
        await kick_for_verify(member, f"認証に{v['max_attempts']}回失敗")
    else:
        await interaction.followup.send(f"🚫 失敗が上限に達しました。{v['lockout_minutes']}分後に再試行できます。", ephemeral=True)


class AnswerModal(discord.ui.Modal):
    def __init__(self, label: str, proof_id):
        super().__init__(title="メンバー認証", timeout=CHALLENGE_TTL)
        self.proof_id = proof_id
        self.answer = discord.ui.TextInput(label=label[:45], placeholder="答えを入力", min_length=1, max_length=12)
        self.add_item(self.answer)

    async def on_submit(self, interaction: discord.Interaction):
        await check_answer(interaction, self.answer.value, self.proof_id)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("認証モーダルでエラー", exc_info=error)
        await _eph(interaction, "⚠️ エラーが発生しました。もう一度お試しください。")


class CaptchaEntryView(discord.ui.View):
    def __init__(self, proof_id):
        super().__init__(timeout=CHALLENGE_TTL)
        self.proof_id = proof_id

    @discord.ui.button(label="コードを入力", emoji="⌨️", style=discord.ButtonStyle.primary)
    async def enter(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(AnswerModal("画像の文字を入力", self.proof_id))


@_member_guard
async def verify_click(interaction: discord.Interaction) -> None:
    guild, member = interaction.guild, interaction.user
    if guild is None or not isinstance(member, discord.Member):
        return await _eph(interaction, "❌ サーバー内で使ってください。")
    v = store.get(guild.id)["verify"]
    role = guild.get_role(v["role"]) if v["role"] else None
    if not v["enabled"] or not role:
        return await _eph(interaction, "⚠️ 認証は現在無効です。管理者に連絡してください。")
    if role in member.roles:
        return await _eph(interaction, "✅ すでに認証済みです。")
    key, now = (guild.id, member.id), time.time()
    if verify_lock.get(key, 0) > now:
        return await _eph(interaction, f"🚫 失敗が続いたため制限中です。<t:{int(verify_lock[key])}:R> に再試行できます。")
    if now - verify_last.get(key, 0) < 3:
        return await _eph(interaction, "⏳ 少し待ってからもう一度押してください。")
    verify_last[key] = now

    _invalidate(key, False)
    proof_id = secrets.token_urlsafe(16)
    proof = _proof_context(member)
    mode, min_days, raid = verify_effective(guild.id)
    age_days = (discord.utils.utcnow() - member.created_at).total_seconds() / 86400
    if age_days < min_days:
        v["stats"]["denied"] += 1
        store.save()
        await _eph(interaction, f"🚫 アカウント作成から **{min_days}日以上** 経過していないと認証できません。(現在 {age_days:.1f}日)"
                   + ("\n※レイド警戒中のため一時的に強化されています。" if raid else ""))
        await send_log(guild, make_embed("🚫 認証拒否(新規アカウント)",
                                         f"{member.mention} (`{member.id}`)\nアカウント作成から {age_days:.1f}日 (必要: {min_days}日)", YELLOW))
        if v["violation"] == "kick":
            await kick_for_verify(member, f"アカウント作成から{min_days}日未満")
        return

    reasons = suspect_reasons(member, v)
    if reasons:
        v["stats"]["denied"] += 1
        store.save()
        txt, kick = " / ".join(reasons), v["suspect_action"] == "kick"
        if key not in suspect_notified:
            suspect_notified.add(key)
            await send_log(guild, make_embed("🛡️ 疑わしいアカウントをキック" if kick else "🛡️ 疑わしいアカウントの認証を保留",
                                             f"{member.mention} (`{member.id}`)\n理由: {txt}"
                                             + ("" if kick else "\n問題なければ `/verify approve` で承認できます。"), YELLOW))
        if kick:
            await _eph(interaction, "🚫 このアカウントは疑わしいと判断されたため、認証できません。")
            await kick_for_verify(member, f"疑わしいアカウント: {txt}")
        else:
            await _eph(interaction, "🛡️ アカウントの確認が必要なため、サーバー管理者の承認待ちです。しばらくお待ちください。")
        return

    if mode == "web":
        if not WEB_READY:
            return await _eph(interaction, "⚠️ Web認証の準備ができていません。管理者に連絡してください。")
        try:
            view = discord.ui.View(timeout=WEB_TTL)
            view.add_item(discord.ui.Button(label="Webで認証する", emoji="🌐", style=discord.ButtonStyle.link,
                                            url=make_web_link(guild.id, member.id, interaction)))
            return await interaction.response.send_message(
                "🌐 下のボタンを開いて、ページの指示に従ってください。\n(10分間有効・あなた専用のリンクです。他の人に共有しないでください)",
                view=view, ephemeral=True)
        except discord.HTTPException:
            log.exception("Web認証リンクの送信に失敗しました (WEB_URL=%s)", WEB_URL)
            return await _eph(interaction, "⚠️ 認証リンクを作れませんでした。管理者に連絡してください。")

    note = ""
    if v["bot_check"] and mode != "image":
        if age_days < 7 or is_default_avatar(member):
            mode, note = "image", "\n🛡️ アカウントの確認のため、画像認証になりました。"
        elif mode == "button":
            mode = "math"

    if mode == "button":
        await interaction.response.defer(ephemeral=True)
        err = await grant_verification(guild, member, "ボタン", proof=proof)
        return await interaction.followup.send(err or "✅ 認証が完了しました!ようこそ!", ephemeral=True)
    if mode == "math":
        question, answer = gen_math()
        verify_challenges[key] = (answer, now + CHALLENGE_TTL, proof_id, proof)
        verify_issued[key] = now
        return await interaction.response.send_modal(AnswerModal(question, proof_id))

    await interaction.response.defer(ephemeral=True)
    code = "".join(secrets.choice(CAPTCHA_CHARS) for _ in range(5))
    try:
        font_path = await ensure_font()
    except Exception:
        font_path = None
    buf = await run_heavy(render_captcha, code, font_path, pool=CAPTCHA_POOL)
    verify_challenges[key] = (code, now + CHALLENGE_TTL, proof_id, proof)
    verify_issued[key] = now
    await interaction.followup.send(
        "🔐 画像の文字を入力してください。(大文字小文字は区別しません / 3分以内)" + ("\n⚠️ レイド警戒中のため画像認証です。" if raid else "") + note,
        file=discord.File(buf, filename="captcha.png"), view=CaptchaEntryView(proof_id), ephemeral=True)


class VerifyPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="認証する", emoji="✅", style=discord.ButtonStyle.success, custom_id="azq:verify:start")
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        await verify_click(interaction)


def panel_embed(v: dict) -> discord.Embed:
    e = make_embed(v["panel_title"], v["panel_text"], GREEN)
    e.set_footer(text=f"認証方式: {VERIFY_MODES.get(v['mode'], v['mode'])}")
    return e


async def delete_panel(guild: discord.Guild) -> None:
    v = store.get(guild.id)["verify"]
    ch = guild.get_channel(v["panel_channel"]) if v["panel_channel"] else None
    if ch and v["panel_message"]:
        try:
            await (await ch.fetch_message(v["panel_message"])).delete()
        except discord.HTTPException:
            pass
    v["panel_channel"] = v["panel_message"] = None


def verify_view(v: dict) -> "VerifyPanelView":
    view = VerifyPanelView()
    view.start.label = (v.get("panel_button") or "認証する")[:80]
    return view


async def post_panel(guild: discord.Guild, channel: discord.TextChannel) -> discord.Message:
    await delete_panel(guild)
    v = store.get(guild.id)["verify"]
    msg = await channel.send(embed=panel_embed(v), view=verify_view(v))
    v["panel_channel"], v["panel_message"] = channel.id, msg.id
    store.save()
    return msg


async def refresh_panel(guild: discord.Guild) -> bool:
    """設置済みの認証パネルを現在の設定で更新する。更新できたら True"""
    v = store.get(guild.id)["verify"]
    ch = guild.get_channel(v["panel_channel"]) if v["panel_channel"] else None
    if ch and v["panel_message"]:
        try:
            await (await ch.fetch_message(v["panel_message"])).edit(embed=panel_embed(v), view=verify_view(v))
            return True
        except discord.HTTPException:
            pass
    return False


class VerifyTextModal(discord.ui.Modal, title="認証パネルの文面を編集"):
    def __init__(self, v: dict):
        super().__init__()
        self.t = discord.ui.TextInput(label="タイトル", default=v["panel_title"][:100], max_length=100)
        self.d = discord.ui.TextInput(label="説明文", style=discord.TextStyle.paragraph, default=v["panel_text"][:1500], max_length=1500)
        self.b = discord.ui.TextInput(label="ボタンの名前", default=(v.get("panel_button") or "認証する")[:30], max_length=30)
        for item in (self.t, self.d, self.b):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        v = store.get(interaction.guild.id)["verify"]
        v["panel_title"], v["panel_text"], v["panel_button"] = self.t.value.strip(), self.d.value.strip(), self.b.value.strip()
        store.save()
        await interaction.response.defer(ephemeral=True)
        ok = await refresh_panel(interaction.guild)
        await interaction.followup.send("✅ 認証パネルの文面を更新しました。" if ok else
                                        "✅ 保存しました。パネルを設置する(`/verify setup` / `/verify panel`)と反映されます。", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("認証パネルの文面編集でエラー", exc_info=error)
        await _eph(interaction, "⚠️ 更新に失敗しました。もう一度お試しください。")


@tasks.loop(minutes=1)
async def verify_watch():
    now = time.time()
    for k in [k for k, t in verify_issued.items() if now - t > CHALLENGE_TTL * 2]:
        verify_issued.pop(k, None)

    async def one(guild: discord.Guild):
        v = store.get(guild.id)["verify"]
        if not v["pending"]:
            return
        role = guild.get_role(v["role"]) if v["role"] else None
        changed = False
        for uid, ts in list(v["pending"].items()):
            try:
                async with _lock_for("member",guild.id,int(uid)):
                    if v["pending"].get(uid) != ts:
                        continue
                    if not v["enabled"]:
                        v["pending"].pop(uid,None)
                        changed = True
                        continue
                    role = guild.get_role(v["role"] or 0)
                    if not role:
                        continue
                    try:
                        member = guild.get_member(int(uid)) or await guild.fetch_member(int(uid))
                    except discord.NotFound:
                        v["pending"].pop(uid,None)
                        changed = True
                        continue
                    if role in member.roles:
                        ur = guild.get_role(v["unverified_role"] or 0)
                        if ur and ur in member.roles:
                            await member.remove_roles(ur,reason="認証状態の修復")
                        v["pending"].pop(uid,None)
                        changed = True
                    elif v["kick_minutes"] and time.time()-ts >= v["kick_minutes"]*60:
                        await _kick_current(member,"認証期限切れ",ts)
            except Exception:
                # 1人の処理が失敗しても、同じサーバーの他の人・他サーバーの処理は続ける
                log.exception("認証待ちメンバーの処理に失敗 guild=%s member=%s", guild.id, uid)
        if changed:
            store.save()
    # DM・キックなどの待ち時間が長い処理のため、サーバーごとに隔離・並行実行する
    await run_for_guilds("verify_watch", one)


@verify_watch.before_loop
async def _before_verify_watch():
    await bot.wait_until_ready()
    await asyncio.sleep(20)


@verify_group.command(name="setup", description="認証パネルを設置して認証機能を有効化します")
@app_commands.describe(
    channel="認証パネルを置くチャンネル", role="認証後に付与するロール",
    mode="認証方式(省略時は現在の設定 / 初期はボタン)",
    unverified_role="参加直後に付与し、認証後に外すロール(任意)",
    min_account_days="アカウント作成からの最低日数(0=制限なし)",
)
@app_commands.choices(mode=MODE_CHOICES)
@app_commands.checks.has_permissions(administrator=True)
async def verify_setup(interaction: discord.Interaction, channel: discord.TextChannel, role: discord.Role,
                       mode: Optional[app_commands.Choice[str]] = None, unverified_role: Optional[discord.Role] = None,
                       min_account_days: Optional[app_commands.Range[int, 0, 365]] = None):
    if p := role_problem(interaction, role, check_dangerous=True):
        return await interaction.response.send_message(f"❌ 認証ロール: {p}", ephemeral=True)
    if unverified_role:
        if unverified_role.id == role.id:
            return await interaction.response.send_message("❌ 認証ロールと未認証ロールは別のロールにしてください。", ephemeral=True)
        if p := role_problem(interaction, unverified_role, True):
            return await interaction.response.send_message(f"❌ 未認証ロール: {p}", ephemeral=True)
    perms = channel.permissions_for(interaction.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        return await interaction.response.send_message(f"❌ BOTが {channel.mention} で「チャンネルを見る・メッセージを送信・埋め込みリンク」を行えません。", ephemeral=True)
    if mode and mode.value == "web" and not WEB_READY:
        return await interaction.response.send_message("❌ Web認証は、まだ準備ができていません。BOTの環境変数 `WEB_URL` を設定してください。(手順は README を参照)", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    v = store.get(interaction.guild.id)["verify"]
    v["revision"] = v.get("revision",0)+1
    v.update(enabled=True, role=role.id, unverified_role=unverified_role.id if unverified_role else None)
    if mode:
        v["mode"] = mode.value
    if min_account_days is not None:
        v["min_account_days"] = min_account_days
    try:
        await post_panel(interaction.guild, channel)
    except discord.HTTPException:
        v["enabled"] = False
        store.save()
        return await interaction.followup.send("❌ パネルを送信できませんでした。BOTの権限を確認してください。", ephemeral=True)
    store.save()
    me = interaction.guild.me.guild_permissions
    notes = []
    if not me.manage_roles:
        notes.append("⚠️ BOTに「ロールの管理」権限がありません。このままでは認証ロールを付与できません。")
    if v["kick_minutes"] and not me.kick_members:
        notes.append("⚠️ BOTに「メンバーをキック」権限がありません。未認証キックは動作しません。")
    await interaction.followup.send(
        f"✅ 認証を有効化しました。\n方式: **{VERIFY_MODES[v['mode']]}** / 認証ロール: {role.mention}"
        f"{' / 未認証ロール: ' + unverified_role.mention if unverified_role else ''} / 最低アカウント年齢: {v['min_account_days']}日\n\n"
        "**最後にチャンネル権限を設定してください:**\n"
        f"1. `@everyone` は {channel.mention} 以外を「チャンネルを見る」不可にする\n"
        f"2. {role.mention} に通常チャンネルの閲覧・発言権限を付ける\n"
        "3. 既存メンバーを認証済みにするには `/verify bulk_approve` を使います\n"
        + ("\n".join(notes)),
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@verify_group.command(name="set", description="認証の詳細設定を変更します(指定した項目のみ変更)")
@app_commands.describe(
    mode="認証方式", min_account_days="アカウント作成からの最低日数(0=制限なし)",
    kick_minutes="この分数以内に認証しないとキック(0=キックしない)",
    max_attempts="連続で間違えてよい回数", lockout_minutes="上限到達後のロック時間(分)",
    violation="新規アカウント/失敗上限に達した人への処置",
    bot_check="ロボット確認を強化(早すぎる回答は失敗/ボタン方式は計算に/疑わしい新規アカウントは画像認証に)",
    block_default_avatar="デフォルトアイコンのままのアカウントを自動では通さない",
    block_rejoin="認証失敗・未認証でキックされた人の再参加を自動では通さない",
    block_cluster="作成時刻が近いアカウントが短時間に複数参加(サブ垢の疑い)したら自動では通さない",
    suspect_action="疑わしいアカウントへの処置",
    block_vpn="Web認証で、VPN・プロキシ・データセンター回線(Cloudflare経由ではIPの国とTZの食い違いも)から認証させない",
    block_alt_ip="Web認証で、同じ回線から別アカウントが認証済みなら承認待ちにする(サブ垢対策)",
)
@app_commands.choices(mode=MODE_CHOICES, violation=VIOLATION_CHOICES, suspect_action=SUSPECT_CHOICES)
@app_commands.checks.has_permissions(administrator=True)
async def verify_set(interaction: discord.Interaction, mode: Optional[app_commands.Choice[str]] = None,
                     min_account_days: Optional[app_commands.Range[int, 0, 365]] = None,
                     kick_minutes: Optional[app_commands.Range[int, 0, 1440]] = None,
                     max_attempts: Optional[app_commands.Range[int, 1, 10]] = None,
                     lockout_minutes: Optional[app_commands.Range[int, 1, 1440]] = None,
                     violation: Optional[app_commands.Choice[str]] = None, bot_check: Optional[bool] = None,
                     block_default_avatar: Optional[bool] = None, block_rejoin: Optional[bool] = None,
                     block_cluster: Optional[bool] = None, suspect_action: Optional[app_commands.Choice[str]] = None,
                     block_vpn: Optional[bool] = None, block_alt_ip: Optional[bool] = None):
    v = store.get(interaction.guild.id)["verify"]
    changed = []
    if not WEB_READY and ((mode and mode.value == "web") or block_vpn or block_alt_ip):
        return await interaction.response.send_message("❌ Web認証は、まだ準備ができていません。BOTの環境変数 `WEB_URL` を設定してください。(手順は README を参照)", ephemeral=True)
    for key, val in (("mode", mode.value if mode else None), ("min_account_days", min_account_days),
                     ("kick_minutes", kick_minutes), ("max_attempts", max_attempts),
                     ("lockout_minutes", lockout_minutes), ("violation", violation.value if violation else None),
                     ("bot_check", bot_check), ("block_default_avatar", block_default_avatar), ("block_rejoin", block_rejoin),
                     ("block_cluster", block_cluster), ("suspect_action", suspect_action.value if suspect_action else None),
                     ("block_vpn", block_vpn), ("block_alt_ip", block_alt_ip)):
        if val is not None:
            v[key] = val
            changed.append(f"`{key}` = `{val}`")
    if not changed:
        return await interaction.response.send_message("変更する項目を指定してください。", ephemeral=True)
    v["revision"] = v.get("revision",0)+1
    store.save()
    note = "\n⚠️ VPN・同一回線の判定は、認証方式が「Web認証」のときに働きます。(`mode:Web認証`)" if (block_vpn or block_alt_ip) and v["mode"] != "web" else ""
    await interaction.response.send_message("✅ 更新しました:\n" + "\n".join(changed) + note, ephemeral=True)
    if mode:
        await refresh_panel(interaction.guild)


@verify_group.command(name="clearips", description="サブ垢検出のために保存している、IPのハッシュをすべて削除します")
@app_commands.checks.has_permissions(administrator=True)
async def verify_clearips(interaction: discord.Interaction):
    v = store.get(interaction.guild.id)["verify"]
    n = len(v["ip_hashes"])
    v["ip_hashes"] = {}
    store.save()
    await interaction.response.send_message(f"✅ 保存していたIPのハッシュ({n}件)を削除しました。", ephemeral=True)


@verify_group.command(name="panel", description="認証パネルを再設置/文面を変更します")
@app_commands.describe(channel="省略すると現在のパネルのチャンネル", title="パネルのタイトル", text="パネルの説明文(改行は \\n)")
@app_commands.checks.has_permissions(administrator=True)
async def verify_panel(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None,
                       title: Optional[app_commands.Range[str, 1, 100]] = None, text: Optional[app_commands.Range[str, 1, 1500]] = None):
    v = store.get(interaction.guild.id)["verify"]
    target = channel or (interaction.guild.get_channel(v["panel_channel"]) if v["panel_channel"] else None)
    if not target:
        return await interaction.response.send_message("❌ channel を指定してください(まず /verify setup を実行してください)。", ephemeral=True)
    perms = target.permissions_for(interaction.guild.me)
    if not (perms.view_channel and perms.send_messages and perms.embed_links):
        return await interaction.response.send_message("❌ BOTがそのチャンネルに送信できません。", ephemeral=True)
    if title:
        v["panel_title"] = title
    if text:
        v["panel_text"] = text.replace("\\n", "\n")
    await interaction.response.defer(ephemeral=True)
    try:
        await post_panel(interaction.guild, target)
    except discord.HTTPException:
        return await interaction.followup.send("❌ パネルを送信できませんでした。", ephemeral=True)
    await interaction.followup.send(f"✅ {target.mention} にパネルを設置しました。", ephemeral=True)


@verify_group.command(name="text", description="認証パネルの文面(タイトル・説明・ボタン名)を入力フォームで編集します")
@app_commands.checks.has_permissions(administrator=True)
async def verify_text(interaction: discord.Interaction):
    await interaction.response.send_modal(VerifyTextModal(store.get(interaction.guild.id)["verify"]))


@verify_group.command(name="status", description="認証機能の状態を表示します")
@app_commands.checks.has_permissions(administrator=True)
async def verify_status(interaction: discord.Interaction):
    g = interaction.guild
    v = store.get(g.id)["verify"]
    mode, days, raid = verify_effective(g.id)
    e = make_embed("🔐 認証の状態", color=GREEN if verify_active(store.get(g.id)) else GRAY)
    e.add_field(name="状態", value="ON" if v["enabled"] else "OFF")
    e.add_field(name="方式", value=VERIFY_MODES[v["mode"]])
    e.add_field(name="認証ロール", value=f"<@&{v['role']}>" if v["role"] else "未設定")
    e.add_field(name="未認証ロール", value=f"<@&{v['unverified_role']}>" if v["unverified_role"] else "なし")
    e.add_field(name="最低アカウント年齢", value=f"{v['min_account_days']}日")
    e.add_field(name="未認証キック", value=f"{v['kick_minutes']}分" if v["kick_minutes"] else "なし")
    e.add_field(name="失敗上限", value=f"{v['max_attempts']}回 → {v['lockout_minutes']}分ロック / {VIOLATION_MODES[v['violation']]}")
    onoff = lambda b: "ON" if b else "OFF"
    e.add_field(name="Web認証", value=("準備OK" if WEB_READY else "未設定(WEB_URL)") + f" / reCAPTCHA {'ON' if RECAPTCHA_READY else 'OFF(RECAPTCHA_SITE_KEY / RECAPTCHA_SECRET_KEY 未設定)'} / VPN判定 {onoff(v['block_vpn'])}(リスト{len(vpn_ranges.starts)}件) / 同一回線の判定 {onoff(v['block_alt_ip'])}", inline=False)
    e.add_field(name="ロボット確認の強化", value=onoff(v["bot_check"]))
    e.add_field(name="疑わしいアカウント対策", value=(f"デフォルトアイコン {onoff(v['block_default_avatar'])} / 再参加 {onoff(v['block_rejoin'])} / 集団参加 {onoff(v['block_cluster'])}\n"
                                                      f"処置: {'キック' if v['suspect_action'] == 'kick' else '管理者の承認待ち'}"), inline=False)
    e.add_field(name="レイド警戒", value=f"🚨 発動中 (<t:{int(raid_until[g.id])}:R> まで: {VERIFY_MODES[mode]}/{days}日以上)" if raid else "なし")
    s = v["stats"]
    e.add_field(name="累計", value=f"認証 {s['verified']} / 失敗 {s['failed']} / 拒否 {s['denied']} / キック {s['kicked']}", inline=False)
    if v["pending"]:
        now = time.time()
        lines = [f"<@{uid}> ({int((now - ts) // 60)}分前)" for uid, ts in sorted(v["pending"].items(), key=lambda kv: kv[1])[:15]]
        e.add_field(name=f"認証待ち ({len(v['pending'])}人)", value="\n".join(lines), inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@verify_group.command(name="approve", description="メンバーを手動で認証済みにします")
@app_commands.checks.has_permissions(administrator=True)
async def verify_approve(interaction: discord.Interaction, member: discord.Member):
    v = store.get(interaction.guild.id)["verify"]
    if not v["role"]:
        return await interaction.response.send_message("❌ 認証が未設定です(/verify setup)。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    async with _lock_for("member", member.guild.id, member.id):
        err = await grant_verification(interaction.guild, member, f"手動承認 by {interaction.user}", admin=interaction.user)
    await interaction.followup.send(err or f"✅ {member.mention} を認証済みにしました。", ephemeral=True,
                                    allowed_mentions=discord.AllowedMentions.none())


@verify_group.command(name="revoke", description="メンバーの認証を取り消して未認証に戻します")
@app_commands.checks.has_permissions(administrator=True)
async def verify_revoke(interaction: discord.Interaction, member: discord.Member):
    if err := hierarchy_error(interaction, member):
        return await interaction.response.send_message(f"❌ {err}", ephemeral=True)
    g = interaction.guild
    v = store.get(g.id)["verify"]
    role = g.get_role(v["role"]) if v["role"] else None
    if not role:
        return await interaction.response.send_message("❌ 認証が未設定です。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    async with _lock_for("member",g.id,member.id):
        try:
            if role in member.roles:
                await member.remove_roles(role, reason=f"認証取り消し by {interaction.user}")
            ur = g.get_role(v["unverified_role"]) if v["unverified_role"] else None
            if _safe_auto(g,ur):
                await member.add_roles(ur, reason="認証取り消し")
        except discord.HTTPException:
            return await interaction.followup.send("❌ ロールの操作に失敗しました。BOTの権限/ロール順位を確認してください。", ephemeral=True)
        _invalidate((g.id, member.id))
        v["pending"][str(member.id)] = int(time.time())
        store.save()
    await send_log(g, make_embed("↩️ 認証取り消し", f"{member} (`{member.id}`)\n実行者: {interaction.user}", YELLOW))
    await interaction.followup.send(f"↩️ {member.mention} の認証を取り消しました。", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@verify_group.command(name="bulk_approve", description="既存メンバー全員(認証待ちの人を除く)を認証済みにします")
@app_commands.describe(confirm="実行する場合は True")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.checks.cooldown(1, 300, key=lambda i: i.guild_id)
async def verify_bulk(interaction: discord.Interaction, confirm: bool):
    g = interaction.guild
    v = store.get(g.id)["verify"]
    role = g.get_role(v["role"]) if v["role"] else None
    if not role:
        return await interaction.response.send_message("❌ 認証が未設定です(/verify setup)。", ephemeral=True)
    if not confirm:
        return await interaction.response.send_message("⚠️ 認証待ち以外の全メンバーに認証ロールを付与します。実行するなら `confirm: True` にしてください。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    targets = [m for m in g.members if not m.bot and role not in m.roles
               and str(m.id) not in v["pending"] and not (v["unverified_role"] and any(r.id == v["unverified_role"] for r in m.roles))]
    cap, done, failed = 1500, 0, 0
    for m in targets[:cap]:
        try:
            if not await _bulk_grant(g, interaction.user, m, role):
                failed += 1
                continue
            done += 1
        except discord.HTTPException:
            failed += 1
    await send_log(g, make_embed("✅ 一括認証", f"{done}人に付与 / 失敗 {failed}人\n実行者: {interaction.user}", GREEN))
    await interaction.followup.send(f"✅ {done}人に {role.mention} を付与しました(失敗 {failed}人)。"
                                    + (f"\n対象が多いため先頭{cap}人までです。もう一度実行してください。" if len(targets) > cap else ""),
                                    ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@verify_group.command(name="raid", description="レイド警戒モード(画像認証+アカウント年齢制限)を手動で切り替えます")
@app_commands.describe(enabled="ON/OFF", minutes="ONの場合の持続時間(分)")
@app_commands.checks.has_permissions(administrator=True)
async def verify_raid(interaction: discord.Interaction, enabled: bool, minutes: app_commands.Range[int, 1, 1440] = 30):
    if enabled:
        raid_until[interaction.guild.id] = time.time() + minutes * 60
        msg = f"🚨 レイド警戒モードを {minutes}分間 ON にしました。(画像認証 + アカウント作成{RAID_MIN_ACCOUNT_DAYS}日以上)"
    else:
        raid_until.pop(interaction.guild.id, None)
        msg = "✅ レイド警戒モードを OFF にしました。"
    await interaction.response.send_message(msg, ephemeral=True)
    await send_log(interaction.guild, make_embed("🚨 レイド警戒モード", f"{'ON' if enabled else 'OFF'} / 実行者: {interaction.user}", YELLOW if enabled else GREEN))


@verify_group.command(name="disable", description="認証機能を無効化し、パネルを削除します")
@app_commands.checks.has_permissions(administrator=True)
async def verify_disable(interaction: discord.Interaction):
    g = interaction.guild
    v = store.get(g.id)["verify"]
    await interaction.response.defer(ephemeral=True)
    v["revision"] = v.get("revision",0)+1
    v["enabled"] = False
    v["pending"] = {}
    await delete_panel(g)
    store.save()
    await interaction.followup.send("✅ 認証を無効化しました。\n※未認証ロールを使っていた場合、付与済みの人のロールは手動で外してください。", ephemeral=True)


JST = timezone(timedelta(hours=9))
TICKET_COOLDOWN = 30
ticket_last: dict = {}

ticket_group = app_commands.Group(
    name="ticket", description="チケットの操作(チケットチャンネル内で使います)", guild_only=True,
)
ticketconfig_group = app_commands.Group(
    name="ticketconfig", description="チケット機能の設定",
    default_permissions=discord.Permissions(administrator=True), guild_only=True,
)

TICKET_MEMBER_PERMS = dict(view_channel=True, send_messages=True, read_message_history=True,
                           attach_files=True, embed_links=True)


def ticket_is_staff(member: discord.Member, tc: dict) -> bool:
    return member.guild_permissions.administrator or any(r.id in tc["staff_roles"] for r in member.roles)


def ticket_open_of(guild: discord.Guild, tc: dict, uid: int) -> list:
    res = []
    for cid, info in list(tc["open"].items()):
        ch = guild.get_channel(int(cid))
        if ch is None:
            tc["open"].pop(cid, None)
        elif info["owner"] == uid and not info.get("closed"):
            res.append(ch)
    return res


async def build_transcript(channel: discord.TextChannel, info: dict) -> bytes:
    lines = [
        f"# チケット #{info['number']:04d} / {channel.guild.name}",
        f"# 件名: {info.get('subject', '')}",
        f"# 作成者ID: {info['owner']}",
        f"# 作成: {datetime.fromtimestamp(info['created'], JST):%Y-%m-%d %H:%M:%S} JST",
        "",
    ]
    async for m in channel.history(limit=2000, oldest_first=True):
        ts = m.created_at.astimezone(JST).strftime("%Y-%m-%d %H:%M:%S")
        lines.append(f"[{ts}] {m.author} ({m.author.id}): " + m.clean_content.replace("\n", "\n    "))
        for a in m.attachments:
            lines.append(f"    [添付] {a.filename} {a.url}")
        for em in m.embeds:
            t = " ".join(x for x in (em.title, em.description) if x)
            if t:
                lines.append(f"    [埋め込み] {t[:300]}")
    return "\n".join(lines).encode("utf-8")[:7_000_000]


async def lock_ticket_channel(channel: discord.TextChannel) -> None:
    guild = channel.guild
    for target, ow in list(channel.overwrites.items()):
        if target.id in (guild.id, guild.me.id):
            continue
        ow.send_messages = False
        ow.attach_files = False
        try:
            await channel.set_permissions(target, overwrite=ow, reason="チケットクローズ")
        except discord.HTTPException:
            log.warning("チケットのロックに失敗 guild=%s channel=%s", guild.id, channel.id)


async def close_ticket(channel: discord.TextChannel, closer: Optional[discord.Member], reason: Optional[str]) -> bool:
    guild = channel.guild
    cfg = store.get(guild.id)
    tc = cfg["ticket"]
    info = tc["open"].get(str(channel.id))
    if not info or info.get("closed"):
        return False
    info["closed"] = True
    info["closed_by"] = closer.id if closer else None
    info["closed_at"] = int(time.time())
    tc["stats"]["closed"] += 1
    store.save()
    record_ticket_close(guild.id, info, closer, reason)
    await lock_ticket_channel(channel)
    data = None
    try:
        data = await build_transcript(channel, info)
    except discord.HTTPException:
        log.warning("トランスクリプト作成に失敗 guild=%s channel=%s", guild.id, channel.id)
    name = f"ticket-{info['number']:04d}"
    owner = guild.get_member(info["owner"])
    e = make_embed(f"🔒 チケット #{info['number']:04d} クローズ", color=GRAY)
    e.add_field(name="作成者", value=f"<@{info['owner']}>")
    e.add_field(name="件名", value=info.get("subject") or "なし")
    e.add_field(name="担当", value=f"<@{info['claimed_by']}>" if info["claimed_by"] else "なし")
    e.add_field(name="クローズ", value=str(closer) if closer else "自動")
    e.add_field(name="理由", value=reason or "なし", inline=False)
    dest_id = tc["transcript_channel"] or cfg["log_channel"]
    dest = guild.get_channel(dest_id) if dest_id else None
    if dest:
        try:
            if data:
                await dest.send(embed=e, file=discord.File(io.BytesIO(data), filename=f"{name}.txt"))
            else:
                await dest.send(embed=e)
        except discord.HTTPException:
            log.warning("トランスクリプトの送信に失敗 guild=%s", guild.id)
    if data and tc["dm_transcript"] and owner:
        try:
            await owner.send(f"**{guild.name}** のチケット #{info['number']:04d} の記録です。",
                             file=discord.File(io.BytesIO(data), filename=f"{name}.txt"))
        except discord.HTTPException:
            pass
    ce = make_embed(f"🔒 チケット #{info['number']:04d} はクローズされました", color=GRAY)
    ce.description = (f"{closer.mention if closer else '自動処理'} がチケットを閉じました。\n理由: {reason or 'なし'}\n\n"
                      "このチャンネルは閲覧のみになりました。**削除できるのは管理者のみ**です。")
    try:
        await channel.send(embed=ce, view=TicketClosedView(), allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass
    return True


async def delete_ticket(channel: discord.TextChannel, deleter: discord.Member) -> bool:
    guild = channel.guild
    tc = store.get(guild.id)["ticket"]
    info = tc["open"].pop(str(channel.id), None)
    if not info:
        return False
    store.save()
    await send_log(guild, make_embed("🗑️ チケット削除",
                                    f"#{info['number']:04d} / 作成者 <@{info['owner']}> / 削除 {deleter} (`{deleter.id}`)", RED))
    try:
        await channel.delete(reason=f"チケット削除: {deleter}")
    except discord.HTTPException:
        log.warning("チケットチャンネルの削除に失敗 guild=%s channel=%s", guild.id, channel.id)
        tc["open"][str(channel.id)] = info
        store.save()
        return False
    return True


async def create_ticket(interaction: discord.Interaction, subject: str, detail: str) -> None:
    await interaction.response.defer(ephemeral=True)
    guild, member = interaction.guild, interaction.user
    cfg = store.get(guild.id)
    tc = cfg["ticket"]
    category = guild.get_channel(tc["category"]) if tc["category"] else None
    if not tc["enabled"] or not isinstance(category, discord.CategoryChannel):
        return await interaction.followup.send("⚠️ チケットは現在利用できません。管理者に連絡してください。", ephemeral=True)
    if member.id in tc["blocked"]:
        return await interaction.followup.send("🚫 あなたはチケットを作成できません。", ephemeral=True)
    mine = ticket_open_of(guild, tc, member.id)
    if len(mine) >= tc["max_open"]:
        return await interaction.followup.send("❌ すでに開いているチケットがあります: " + " ".join(c.mention for c in mine), ephemeral=True)

    staff_roles = [r for r in (guild.get_role(i) for i in tc["staff_roles"]) if r]
    overwrites = {
        guild.default_role: discord.PermissionOverwrite(view_channel=False),
        member: discord.PermissionOverwrite(**TICKET_MEMBER_PERMS),
        guild.me: discord.PermissionOverwrite(**TICKET_MEMBER_PERMS),
    }
    for r in staff_roles:
        overwrites[r] = discord.PermissionOverwrite(**TICKET_MEMBER_PERMS)
    tc["counter"] += 1
    n = tc["counter"]
    try:
        ch = await guild.create_text_channel(
            name=f"ticket-{n:04d}", category=category, overwrites=overwrites,
            topic=f"owner:{member.id} | {subject}"[:1000], reason=f"AZQ BOT チケット作成: {member}")
    except discord.HTTPException:
        log.warning("チケットチャンネル作成に失敗 guild=%s", guild.id, exc_info=True)
        store.save()
        return await interaction.followup.send("❌ チャンネルを作成できませんでした。(カテゴリの上限50個、またはBOTの権限不足の可能性があります)", ephemeral=True)

    tc["open"][str(ch.id)] = {"owner": member.id, "number": n, "created": int(time.time()),
                              "claimed_by": None, "subject": subject[:80]}
    tc["stats"]["created"] += 1
    ticket_last[(guild.id, member.id)] = time.time()
    store.save()

    e = make_embed(f"🎫 チケット #{n:04d}", color=BLUE)
    e.add_field(name="作成者", value=member.mention)
    e.add_field(name="件名", value=subject[:200])
    e.add_field(name="内容", value=detail[:1000] or "(未入力)", inline=False)
    e.set_footer(text="スタッフが対応するまでお待ちください。解決したら「クローズ」を押してください。")
    ping_roles = staff_roles if tc["ping_staff"] else []
    text = member.mention + ("".join(" " + r.mention for r in ping_roles))
    await ch.send(text, embed=e, view=TicketControlView(),
                  allowed_mentions=discord.AllowedMentions(users=[member], roles=ping_roles))
    await send_log(guild, make_embed("🎫 チケット作成", f"{ch.mention} / {member} (`{member.id}`)\n件名: {subject[:100]}", GREEN))
    await interaction.followup.send(f"✅ チケットを作成しました: {ch.mention}", ephemeral=True)


class TicketModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="チケットを作成", timeout=600)
        self.subject = discord.ui.TextInput(label="件名", placeholder="例: 購入について質問 / 違反の報告", min_length=1, max_length=80)
        self.detail = discord.ui.TextInput(label="内容(わかる範囲で詳しく)", style=discord.TextStyle.paragraph,
                                           min_length=1, max_length=1000)
        self.add_item(self.subject)
        self.add_item(self.detail)

    async def on_submit(self, interaction: discord.Interaction):
        await create_ticket(interaction, self.subject.value.strip(), self.detail.value.strip())

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("チケットモーダルでエラー", exc_info=error)
        await _eph(interaction, "⚠️ エラーが発生しました。もう一度お試しください。")


async def ticket_click(interaction: discord.Interaction) -> None:
    guild, member = interaction.guild, interaction.user
    if guild is None or not isinstance(member, discord.Member):
        return await _eph(interaction, "❌ サーバー内で使ってください。")
    cfg = store.get(guild.id)
    tc = cfg["ticket"]
    if not tc["enabled"] or not (tc["category"] and guild.get_channel(tc["category"])):
        return await _eph(interaction, "⚠️ チケットは現在利用できません。管理者に連絡してください。")
    if member.id in tc["blocked"]:
        return await _eph(interaction, "🚫 あなたはチケットを作成できません。")
    if verify_active(cfg):
        vrole = guild.get_role(cfg["verify"]["role"])
        if vrole and vrole not in member.roles:
            return await _eph(interaction, "🔐 先にメンバー認証を完了してください。")
    wait = TICKET_COOLDOWN - (time.time() - ticket_last.get((guild.id, member.id), 0))
    if wait > 0:
        return await _eph(interaction, f"⏳ {wait:.0f}秒後にもう一度お試しください。")
    mine = ticket_open_of(guild, tc, member.id)
    if len(mine) >= tc["max_open"]:
        return await _eph(interaction, "❌ すでに開いているチケットがあります: " + " ".join(c.mention for c in mine))
    await interaction.response.send_modal(TicketModal())


class TicketPanelView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="チケットを作成", emoji="🎫", style=discord.ButtonStyle.primary, custom_id="azq:ticket:create")
    async def create(self, interaction: discord.Interaction, button: discord.ui.Button):
        await ticket_click(interaction)


class ConfirmCloseView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=30)

    @discord.ui.button(label="閉じる", emoji="🔒", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="🔒 チケットを閉じています...", view=None)
        if not await close_ticket(interaction.channel, interaction.user, None):
            await interaction.edit_original_response(content="⚠️ すでにクローズされています。")

    @discord.ui.button(label="キャンセル", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="キャンセルしました。", view=None)


class ConfirmDeleteView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=30)

    @discord.ui.button(label="削除する", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def yes(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        if not (isinstance(interaction.user, discord.Member) and interaction.user.guild_permissions.administrator):
            return await interaction.response.edit_message(content="❌ チケットを削除できるのは管理者のみです。", view=None)
        await interaction.response.edit_message(content="🗑️ チケットを削除しています...", view=None)
        await delete_ticket(interaction.channel, interaction.user)

    @discord.ui.button(label="キャンセル", style=discord.ButtonStyle.secondary)
    async def no(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="キャンセルしました。", view=None)


class TicketClosedView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    @discord.ui.button(label="チケットを削除(管理者のみ)", emoji="🗑️", style=discord.ButtonStyle.danger, custom_id="azq:ticket:delete")
    async def delete_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        tc = store.get(interaction.guild.id)["ticket"]
        info = tc["open"].get(str(interaction.channel_id))
        if not info:
            return await _eph(interaction, "⚠️ このチケットは管理対象ではありません。")
        if not interaction.user.guild_permissions.administrator:
            return await _eph(interaction, "❌ チケットを削除できるのは管理者のみです。")
        if not info.get("closed"):
            return await _eph(interaction, "⚠️ 先にチケットをクローズしてください。")
        await interaction.response.send_message("このチケットのチャンネルを削除しますか?(元に戻せません)",
                                                view=ConfirmDeleteView(), ephemeral=True)


class TicketControlView(discord.ui.View):
    def __init__(self, claimed: bool = False):
        super().__init__(timeout=None)
        if claimed:
            self.claim.disabled = True

    @discord.ui.button(label="クローズ", emoji="🔒", style=discord.ButtonStyle.danger, custom_id="azq:ticket:close")
    async def close_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        tc = store.get(interaction.guild.id)["ticket"]
        info = tc["open"].get(str(interaction.channel_id))
        if not info:
            return await _eph(interaction, "⚠️ このチケットは管理対象ではありません。")
        if info.get("closed"):
            return await _eph(interaction, "⚠️ このチケットはすでにクローズされています。")
        if not (info["owner"] == interaction.user.id or ticket_is_staff(interaction.user, tc)):
            return await _eph(interaction, "❌ 作成者かスタッフのみ閉じられます。")
        await interaction.response.send_message("このチケットを閉じますか?(記録を保存してチャンネルを閲覧のみにします。削除は管理者のみ可能です)",
                                                view=ConfirmCloseView(), ephemeral=True)

    @discord.ui.button(label="担当する", emoji="🙋", style=discord.ButtonStyle.success, custom_id="azq:ticket:claim")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        tc = store.get(interaction.guild.id)["ticket"]
        info = tc["open"].get(str(interaction.channel_id))
        if not info:
            return await _eph(interaction, "⚠️ このチケットは管理対象ではありません。")
        if info.get("closed"):
            return await _eph(interaction, "⚠️ このチケットはすでにクローズされています。")
        if not ticket_is_staff(interaction.user, tc):
            return await _eph(interaction, "❌ スタッフのみ担当できます。")
        if info["claimed_by"]:
            return await _eph(interaction, f"すでに <@{info['claimed_by']}> が担当しています。")
        info["claimed_by"] = interaction.user.id
        store.save()
        await interaction.response.edit_message(view=TicketControlView(claimed=True))
        await interaction.channel.send(f"🙋 {interaction.user.mention} が担当します。",
                                       allowed_mentions=discord.AllowedMentions(users=True))


def ticket_panel_embed(tc: dict) -> discord.Embed:
    return make_embed(tc["panel_title"], tc["panel_text"], BLUE)


async def delete_ticket_panel(guild: discord.Guild) -> None:
    tc = store.get(guild.id)["ticket"]
    ch = guild.get_channel(tc["panel_channel"]) if tc["panel_channel"] else None
    if ch and tc["panel_message"]:
        try:
            await (await ch.fetch_message(tc["panel_message"])).delete()
        except discord.HTTPException:
            pass
    tc["panel_channel"] = tc["panel_message"] = None


async def post_ticket_panel(guild: discord.Guild, channel: discord.TextChannel) -> discord.Message:
    await delete_ticket_panel(guild)
    tc = store.get(guild.id)["ticket"]
    msg = await channel.send(embed=ticket_panel_embed(tc), view=TicketPanelView())
    tc["panel_channel"], tc["panel_message"] = channel.id, msg.id
    store.save()
    return msg


@tasks.loop(minutes=15)
async def ticket_watch():
    now = discord.utils.utcnow()
    async def one(guild: discord.Guild):
        tc = store.get(guild.id)["ticket"]
        if not tc["enabled"] or not tc["auto_close_hours"]:
            return
        for cid, info in list(tc["open"].items()):
            ch = guild.get_channel(int(cid))
            if ch is None:
                tc["open"].pop(cid, None)
                store.save()
                continue
            if info.get("closed"):
                continue
            last = (discord.utils.snowflake_time(ch.last_message_id) if ch.last_message_id
                    else datetime.fromtimestamp(info["created"], timezone.utc))
            if (now - last).total_seconds() >= tc["auto_close_hours"] * 3600:
                try:
                    await close_ticket(ch, None, f"{tc['auto_close_hours']}時間操作がなかったため自動クローズ")
                except Exception:
                    # 1チケットのクローズに失敗しても、他のチケット・他サーバーの処理は続ける
                    log.exception("チケットの自動クローズに失敗 guild=%s channel=%s", guild.id, cid)
    await run_for_guilds("ticket_watch", one)


@ticket_watch.before_loop
async def _before_ticket_watch():
    await bot.wait_until_ready()
    await asyncio.sleep(40)


@bot.event
async def on_guild_channel_delete(channel):
    tc = store.get(channel.guild.id)["ticket"]
    if tc["open"].pop(str(channel.id), None) is not None:
        store.save()


def _ticket_here(interaction: discord.Interaction):
    tc = store.get(interaction.guild.id)["ticket"]
    return tc, tc["open"].get(str(interaction.channel_id))


@ticket_group.command(name="close", description="このチケットを閉じます")
@app_commands.describe(reason="閉じる理由")
async def ticket_close_cmd(interaction: discord.Interaction, reason: Optional[app_commands.Range[str, 1, 200]] = None):
    tc, info = _ticket_here(interaction)
    if not info:
        return await interaction.response.send_message("❌ ここはチケットチャンネルではありません。", ephemeral=True)
    if info.get("closed"):
        return await interaction.response.send_message("⚠️ このチケットはすでにクローズされています。", ephemeral=True)
    if not (info["owner"] == interaction.user.id or ticket_is_staff(interaction.user, tc)):
        return await interaction.response.send_message("❌ 作成者かスタッフのみ実行できます。", ephemeral=True)
    await interaction.response.send_message("🔒 チケットを閉じます...", ephemeral=True)
    await close_ticket(interaction.channel, interaction.user, reason)


@ticket_group.command(name="delete", description="クローズ済みのチケットを削除します(管理者のみ)")
async def ticket_delete_cmd(interaction: discord.Interaction):
    tc, info = _ticket_here(interaction)
    if not info:
        return await interaction.response.send_message("❌ ここはチケットチャンネルではありません。", ephemeral=True)
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message("❌ チケットを削除できるのは管理者のみです。", ephemeral=True)
    if not info.get("closed"):
        return await interaction.response.send_message("⚠️ 先に `/ticket close` でクローズしてください。", ephemeral=True)
    await interaction.response.send_message("このチケットのチャンネルを削除しますか?(元に戻せません)",
                                            view=ConfirmDeleteView(), ephemeral=True)


@ticket_group.command(name="add", description="メンバーをこのチケットに追加します(スタッフ用)")
async def ticket_add(interaction: discord.Interaction, member: discord.Member):
    tc, info = _ticket_here(interaction)
    if not info:
        return await interaction.response.send_message("❌ ここはチケットチャンネルではありません。", ephemeral=True)
    if not ticket_is_staff(interaction.user, tc):
        return await interaction.response.send_message("❌ スタッフのみ実行できます。", ephemeral=True)
    if info.get("closed"):
        return await interaction.response.send_message("⚠️ クローズ済みのチケットには追加できません。", ephemeral=True)
    await interaction.channel.set_permissions(member, overwrite=discord.PermissionOverwrite(**TICKET_MEMBER_PERMS),
                                              reason=f"ticket add by {interaction.user}")
    await interaction.response.send_message(f"➕ {member.mention} を追加しました。", allowed_mentions=discord.AllowedMentions(users=[member]))


@ticket_group.command(name="remove", description="メンバーをこのチケットから外します(スタッフ用)")
async def ticket_remove(interaction: discord.Interaction, member: discord.Member):
    tc, info = _ticket_here(interaction)
    if not info:
        return await interaction.response.send_message("❌ ここはチケットチャンネルではありません。", ephemeral=True)
    if not ticket_is_staff(interaction.user, tc):
        return await interaction.response.send_message("❌ スタッフのみ実行できます。", ephemeral=True)
    if member.id == info["owner"] or ticket_is_staff(member, tc):
        return await interaction.response.send_message("❌ 作成者とスタッフは外せません。", ephemeral=True)
    await interaction.channel.set_permissions(member, overwrite=None, reason=f"ticket remove by {interaction.user}")
    await interaction.response.send_message(f"➖ {member.mention} を外しました。", allowed_mentions=discord.AllowedMentions.none())


@ticket_group.command(name="rename", description="チケットの名前を変更します(スタッフ用)")
async def ticket_rename(interaction: discord.Interaction, name: app_commands.Range[str, 1, 80]):
    tc, info = _ticket_here(interaction)
    if not info:
        return await interaction.response.send_message("❌ ここはチケットチャンネルではありません。", ephemeral=True)
    if not ticket_is_staff(interaction.user, tc):
        return await interaction.response.send_message("❌ スタッフのみ実行できます。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    try:
        await asyncio.wait_for(interaction.channel.edit(name=name, reason=f"ticket rename by {interaction.user}"), timeout=8)
    except asyncio.TimeoutError:
        return await interaction.followup.send("⏳ 名前変更の回数制限中です。しばらくしてからお試しください。", ephemeral=True)
    await interaction.followup.send("✅ 名前を変更しました。", ephemeral=True)


def _can_post(ch: discord.abc.GuildChannel, me: discord.Member, files: bool = False) -> bool:
    p = ch.permissions_for(me)
    return p.view_channel and p.send_messages and p.embed_links and (p.attach_files if files else True)


@ticketconfig_group.command(name="setup", description="チケットパネルを設置して機能を有効化します")
@app_commands.describe(
    panel_channel="チケット作成パネルを置くチャンネル", category="チケットチャンネルを作るカテゴリ",
    staff_role="チケットに対応するスタッフのロール", transcript_channel="クローズ時の記録の送信先(省略時はログチャンネル)",
    max_open="1人が同時に開けるチケット数(既定1)",
)
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_setup(interaction: discord.Interaction, panel_channel: discord.TextChannel,
                     category: discord.CategoryChannel, staff_role: discord.Role,
                     transcript_channel: Optional[discord.TextChannel] = None,
                     max_open: Optional[app_commands.Range[int, 1, 5]] = None):
    g = interaction.guild
    me = g.me
    if staff_role.is_default():
        return await interaction.response.send_message("❌ @everyone はスタッフロールにできません。", ephemeral=True)
    cp = category.permissions_for(me)
    if not (cp.view_channel and cp.manage_channels):
        return await interaction.response.send_message(f"❌ BOTが「{category.name}」でチャンネルを管理できません。BOTに「チャンネルの管理」権限を付けてください。", ephemeral=True)
    if not _can_post(panel_channel, me):
        return await interaction.response.send_message(f"❌ BOTが {panel_channel.mention} に送信できません。", ephemeral=True)
    if transcript_channel and not _can_post(transcript_channel, me, files=True):
        return await interaction.response.send_message(f"❌ BOTが {transcript_channel.mention} に送信・ファイル添付できません。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    tc = store.get(g.id)["ticket"]
    tc.update(enabled=True, category=category.id)
    if staff_role.id not in tc["staff_roles"]:
        tc["staff_roles"].append(staff_role.id)
    if transcript_channel:
        tc["transcript_channel"] = transcript_channel.id
    if max_open:
        tc["max_open"] = max_open
    try:
        await post_ticket_panel(g, panel_channel)
    except discord.HTTPException:
        tc["enabled"] = False
        store.save()
        return await interaction.followup.send("❌ パネルを送信できませんでした。BOTの権限を確認してください。", ephemeral=True)
    store.save()
    gp = g.me.guild_permissions
    missing = [n for n, ok in (("チャンネルの管理", gp.manage_channels), ("ロールの管理", gp.manage_roles),
                               ("ファイルを添付", gp.attach_files), ("メッセージ履歴を読む", gp.read_message_history)) if not ok]
    warn = ("\n⚠️ BOTに次の権限がないと、チケット作成や記録の保存に失敗することがあります: " + " / ".join(missing)) if missing else ""
    await interaction.followup.send(
        f"✅ チケット機能を有効化しました。\nパネル: {panel_channel.mention} / カテゴリ: **{category.name}** / スタッフ: {staff_role.mention}\n"
        "スタッフの追加は `/ticketconfig staff`、自動クローズなどは `/ticketconfig set` で設定できます。\n"
        "※ カテゴリには1つあたり最大50チャンネルの上限があります。" + warn,
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@ticketconfig_group.command(name="set", description="チケットの詳細設定を変更します(指定した項目のみ変更)")
@app_commands.describe(
    max_open="1人が同時に開けるチケット数", auto_close_hours="この時間操作がないと自動クローズ(0=しない)",
    ping_staff="作成時にスタッフロールへメンションする", dm_transcript="クローズ時に作成者へ記録をDMする",
    transcript_channel="記録の送信先チャンネル", category="チケットを作るカテゴリ",
)
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_set(interaction: discord.Interaction, max_open: Optional[app_commands.Range[int, 1, 5]] = None,
                   auto_close_hours: Optional[app_commands.Range[int, 0, 720]] = None,
                   ping_staff: Optional[bool] = None, dm_transcript: Optional[bool] = None,
                   transcript_channel: Optional[discord.TextChannel] = None,
                   category: Optional[discord.CategoryChannel] = None):
    tc = store.get(interaction.guild.id)["ticket"]
    me = interaction.guild.me
    if transcript_channel and not _can_post(transcript_channel, me, files=True):
        return await interaction.response.send_message("❌ BOTがそのチャンネルに送信・ファイル添付できません。", ephemeral=True)
    if category:
        cp = category.permissions_for(me)
        if not (cp.view_channel and cp.manage_channels):
            return await interaction.response.send_message("❌ BOTがそのカテゴリでチャンネルを管理できません。", ephemeral=True)
    changed = []
    for key, val in (("max_open", max_open), ("auto_close_hours", auto_close_hours), ("ping_staff", ping_staff),
                     ("dm_transcript", dm_transcript),
                     ("transcript_channel", transcript_channel.id if transcript_channel else None),
                     ("category", category.id if category else None)):
        if val is not None:
            tc[key] = val
            changed.append(f"`{key}` = `{val}`")
    if not changed:
        return await interaction.response.send_message("変更する項目を指定してください。", ephemeral=True)
    store.save()
    await interaction.response.send_message("✅ 更新しました:\n" + "\n".join(changed), ephemeral=True)


@ticketconfig_group.command(name="staff", description="スタッフロールの追加・削除・一覧")
@app_commands.choices(action=[
    app_commands.Choice(name="add", value="add"),
    app_commands.Choice(name="remove", value="remove"),
    app_commands.Choice(name="list", value="list"),
])
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_staff(interaction: discord.Interaction, action: app_commands.Choice[str], role: Optional[discord.Role] = None):
    tc = store.get(interaction.guild.id)["ticket"]
    none = discord.AllowedMentions.none()
    if action.value == "list":
        return await interaction.response.send_message(
            "スタッフロール: " + (" ".join(f"<@&{i}>" for i in tc["staff_roles"]) or "なし"), ephemeral=True, allowed_mentions=none)
    if not role:
        return await interaction.response.send_message("❌ role を指定してください。", ephemeral=True)
    if action.value == "add":
        if role.is_default():
            return await interaction.response.send_message("❌ @everyone は指定できません。", ephemeral=True)
        if len(tc["staff_roles"]) >= 10:
            return await interaction.response.send_message("❌ スタッフロールは10個までです。", ephemeral=True)
        if role.id not in tc["staff_roles"]:
            tc["staff_roles"].append(role.id)
    elif role.id in tc["staff_roles"]:
        tc["staff_roles"].remove(role.id)
    store.save()
    await interaction.response.send_message(
        f"✅ {action.value}: {role.mention}\n※ すでに開いているチケットの閲覧権限には反映されません。", ephemeral=True, allowed_mentions=none)


@ticketconfig_group.command(name="panel", description="チケットパネルの再設置/文面を変更します")
@app_commands.describe(channel="省略すると現在のパネルのチャンネル", title="パネルのタイトル", text="パネルの説明文(改行は \\n)")
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_panel(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None,
                     title: Optional[app_commands.Range[str, 1, 100]] = None,
                     text: Optional[app_commands.Range[str, 1, 1500]] = None):
    g = interaction.guild
    tc = store.get(g.id)["ticket"]
    target = channel or (g.get_channel(tc["panel_channel"]) if tc["panel_channel"] else None)
    if not target:
        return await interaction.response.send_message("❌ channel を指定してください(まず /ticketconfig setup を実行してください)。", ephemeral=True)
    if not _can_post(target, g.me):
        return await interaction.response.send_message("❌ BOTがそのチャンネルに送信できません。", ephemeral=True)
    if title:
        tc["panel_title"] = title
    if text:
        tc["panel_text"] = text.replace("\\n", "\n")
    await interaction.response.defer(ephemeral=True)
    try:
        await post_ticket_panel(g, target)
    except discord.HTTPException:
        return await interaction.followup.send("❌ パネルを送信できませんでした。", ephemeral=True)
    await interaction.followup.send(f"✅ {target.mention} にパネルを設置しました。", ephemeral=True)


@ticketconfig_group.command(name="block", description="ユーザーのチケット作成を禁止します")
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_block(interaction: discord.Interaction, user: discord.User):
    tc = store.get(interaction.guild.id)["ticket"]
    if user.id not in tc["blocked"]:
        tc["blocked"].append(user.id)
        store.save()
    await interaction.response.send_message(f"🚫 {user} のチケット作成を禁止しました。", ephemeral=True)


@ticketconfig_group.command(name="unblock", description="チケット作成の禁止を解除します")
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_unblock(interaction: discord.Interaction, user: discord.User):
    tc = store.get(interaction.guild.id)["ticket"]
    if user.id in tc["blocked"]:
        tc["blocked"].remove(user.id)
        store.save()
    await interaction.response.send_message(f"✅ {user} の禁止を解除しました。", ephemeral=True)


@ticketconfig_group.command(name="status", description="チケット機能の状態と開いているチケットを表示します")
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_status(interaction: discord.Interaction):
    g = interaction.guild
    tc = store.get(g.id)["ticket"]
    e = make_embed("🎫 チケットの状態", color=GREEN if tc["enabled"] else GRAY)
    e.add_field(name="状態", value="ON" if tc["enabled"] else "OFF")
    e.add_field(name="カテゴリ", value=f"<#{tc['category']}>" if tc["category"] else "未設定")
    e.add_field(name="スタッフ", value=" ".join(f"<@&{i}>" for i in tc["staff_roles"]) or "なし")
    e.add_field(name="記録の送信先", value=f"<#{tc['transcript_channel']}>" if tc["transcript_channel"] else "ログチャンネル")
    e.add_field(name="同時作成数", value=f"{tc['max_open']}件/人")
    e.add_field(name="自動クローズ", value=f"{tc['auto_close_hours']}時間" if tc["auto_close_hours"] else "なし")
    e.add_field(name="スタッフ通知 / DM記録", value=f"{'ON' if tc['ping_staff'] else 'OFF'} / {'ON' if tc['dm_transcript'] else 'OFF'}")
    e.add_field(name="禁止ユーザー", value=f"{len(tc['blocked'])}人")
    e.add_field(name="累計", value=f"作成 {tc['stats']['created']} / クローズ {tc['stats']['closed']}")
    opened = {c: i for c, i in tc["open"].items() if not i.get("closed")}
    closed = {c: i for c, i in tc["open"].items() if i.get("closed")}
    if opened:
        lines = []
        for cid, info in list(opened.items())[:15]:
            claim = f" 担当<@{info['claimed_by']}>" if info["claimed_by"] else ""
            lines.append(f"<#{cid}> <@{info['owner']}>{claim}")
        e.add_field(name=f"開いているチケット ({len(opened)})", value="\n".join(lines), inline=False)
    if closed:
        e.add_field(name=f"クローズ済み・削除待ち ({len(closed)})",
                    value="\n".join(f"<#{cid}> <@{i['owner']}>" for cid, i in list(closed.items())[:15]), inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@ticketconfig_group.command(name="disable", description="チケット機能を無効化し、パネルを削除します")
@app_commands.checks.has_permissions(administrator=True)
async def tcfg_disable(interaction: discord.Interaction):
    tc = store.get(interaction.guild.id)["ticket"]
    await interaction.response.defer(ephemeral=True)
    tc["enabled"] = False
    await delete_ticket_panel(interaction.guild)
    store.save()
    await interaction.followup.send("✅ チケット機能を無効化しました。\n※ すでに開いているチケットは、クローズするまでそのまま残ります。", ephemeral=True)


RP_MAX_ROLES = 25
rolepanel_group = app_commands.Group(
    name="rolepanel", description="ロールパネル(ボタンでロールを付与/解除)の管理",
    default_permissions=discord.Permissions(administrator=True), guild_only=True,
)


def rp_dangerous(role: discord.Role) -> list:
    return [n for n in DANGEROUS_PERMS if getattr(role.permissions, n)]


def rp_role_problem(interaction: discord.Interaction, role: discord.Role) -> Optional[str]:
    if p := role_problem(interaction, role):
        return p
    if bad := rp_dangerous(role):
        return "危険な権限が含まれています(誰でも取得できてしまうため): " + ", ".join(bad)
    return None


def rp_embed(p: dict) -> discord.Embed:
    e = make_embed(p["title"], p["text"], BLUE)
    e.add_field(name="選べるロール" + (" (1つだけ選択)" if p["exclusive"] else ""),
                value="\n".join(f"・<@&{r['id']}>" for r in p["roles"]) or "なし", inline=False)
    e.set_footer(text="ボタンを押すとロールを付与、もう一度押すと解除します")
    return e


class RoleButton(discord.ui.Button):
    def __init__(self, rid: int, label: str):
        super().__init__(label=(label or "ロール")[:80], style=discord.ButtonStyle.primary, custom_id=f"azq:rp:{rid}")
        self.rid = rid

    async def callback(self, interaction: discord.Interaction):
        await role_panel_click(interaction, self.rid)


class RolePanelView(discord.ui.View):
    def __init__(self, roles: list):
        super().__init__(timeout=None)
        for r in roles:
            self.add_item(RoleButton(r["id"], r["label"]))


async def role_panel_click(interaction: discord.Interaction, rid: int) -> None:
    guild, member = interaction.guild, interaction.user
    if guild is None or not isinstance(member, discord.Member):
        return await _eph(interaction, "❌ サーバー内で使ってください。")
    cfg = store.get(guild.id)
    p = cfg["rolepanel"]["panels"].get(str(interaction.message.id))
    if not p or not any(r["id"] == rid for r in p["roles"]):
        return await _eph(interaction, "⚠️ このロールパネルは無効です。管理者に連絡してください。")
    if verify_active(cfg) and str(member.id) in cfg["verify"]["pending"]:
        return await _eph(interaction, "🔐 先にメンバー認証を完了してください。")
    role = guild.get_role(rid)
    me = guild.me
    if role is None:
        return await _eph(interaction, "⚠️ このロールは削除されています。管理者に連絡してください。")
    if (not me.guild_permissions.manage_roles or role >= me.top_role or role.managed
            or role.is_default() or rp_dangerous(role) or not _safe_auto(guild, role)):
        return await _eph(interaction, "⚠️ このロールは付与できません。管理者にBOTの権限・ロール順位の確認を依頼してください。")
    await interaction.response.defer(ephemeral=True)
    try:
        if role in member.roles:
            await member.remove_roles(role, reason="AZQ BOT ロールパネル")
            msg = f"➖ {role.mention} を外しました。"
        else:
            if p["exclusive"]:
                others = [guild.get_role(r["id"]) for r in p["roles"] if r["id"] != rid]
                others = [o for o in others if o and o in member.roles and o < me.top_role and not o.managed]
                if others:
                    await member.remove_roles(*others, reason="AZQ BOT ロールパネル(1つだけ選択)")
            await member.add_roles(role, reason="AZQ BOT ロールパネル")
            msg = f"➕ {role.mention} を付与しました。"
    except discord.HTTPException:
        log.warning("ロールパネルでの付与に失敗 guild=%s role=%s", guild.id, rid, exc_info=True)
        msg = "⚠️ ロールの付与に失敗しました。BOTの権限・ロール順位の確認を管理者に依頼してください。"
    await interaction.followup.send(msg, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


async def refresh_role_panel(guild: discord.Guild, mid: str) -> bool:
    p = store.get(guild.id)["rolepanel"]["panels"].get(mid)
    ch = guild.get_channel(p["channel"]) if p else None
    if not ch:
        return False
    view = RolePanelView(p["roles"])
    try:
        msg = await ch.fetch_message(int(mid))
        await msg.edit(embed=rp_embed(p), view=view)
    except discord.HTTPException:
        return False
    bot.add_view(view, message_id=int(mid))
    return True


def _rp_find(interaction: discord.Interaction, message_id: str):
    panels = store.get(interaction.guild.id)["rolepanel"]["panels"]
    mid = message_id.strip()
    return mid, panels.get(mid)


@rolepanel_group.command(name="create", description="ロールパネルを作成します(ボタンでロールを付与/解除)")
@app_commands.describe(
    channel="パネルを置くチャンネル", role1="1つ目のロール", role2="2つ目以降は任意(最大10個。11個目以降は /rolepanel add)",
    title="パネルのタイトル", text="パネルの説明文(改行は \\n)", exclusive="Trueにすると1つだけ選択(押すと他のロールが外れる)",
)
@app_commands.checks.has_permissions(administrator=True)
async def rp_create(interaction: discord.Interaction, channel: discord.TextChannel, role1: discord.Role,
                    role2: Optional[discord.Role] = None, role3: Optional[discord.Role] = None,
                    role4: Optional[discord.Role] = None, role5: Optional[discord.Role] = None,
                    role6: Optional[discord.Role] = None, role7: Optional[discord.Role] = None,
                    role8: Optional[discord.Role] = None, role9: Optional[discord.Role] = None,
                    role10: Optional[discord.Role] = None,
                    title: Optional[app_commands.Range[str, 1, 100]] = None,
                    text: Optional[app_commands.Range[str, 1, 1500]] = None, exclusive: bool = False):
    roles = []
    for r in (role1, role2, role3, role4, role5, role6, role7, role8, role9, role10):
        if r and r not in roles:
            roles.append(r)
    for r in roles:
        if p := rp_role_problem(interaction, r):
            return await interaction.response.send_message(f"❌ {r.mention}: {p}", ephemeral=True,
                                                           allowed_mentions=discord.AllowedMentions.none())
    if not _can_post(channel, interaction.guild.me):
        return await interaction.response.send_message(f"❌ BOTが {channel.mention} に送信できません。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    p = {"channel": channel.id, "title": title or "🎭 ロールパネル",
         "text": (text or "ボタンを押して、好きなロールを受け取りましょう。").replace("\\n", "\n"),
         "exclusive": exclusive, "roles": [{"id": r.id, "label": r.name} for r in roles]}
    try:
        msg = await channel.send(embed=rp_embed(p), view=RolePanelView(p["roles"]))
    except discord.HTTPException:
        return await interaction.followup.send("❌ パネルを送信できませんでした。BOTの権限を確認してください。", ephemeral=True)
    store.get(interaction.guild.id)["rolepanel"]["panels"][str(msg.id)] = p
    store.save()
    warn = "" if interaction.guild.me.guild_permissions.manage_roles else "\n⚠️ BOTに「ロールの管理」権限がありません。このままではロールを付与できません。"
    await interaction.followup.send(
        f"✅ {channel.mention} にロールパネルを設置しました。(メッセージID: `{msg.id}`)\n"
        "ロールの追加・削除は `/rolepanel add` `/rolepanel remove` で行えます。\n"
        "※ BOTのロールを、付与するロールより**上**に配置してください。" + warn, ephemeral=True)


@rolepanel_group.command(name="add", description="既存のロールパネルにロールを追加します")
@app_commands.describe(message_id="パネルのメッセージID(/rolepanel list で確認)", role="追加するロール")
@app_commands.checks.has_permissions(administrator=True)
async def rp_add(interaction: discord.Interaction, message_id: str, role: discord.Role):
    mid, p = _rp_find(interaction, message_id)
    if not p:
        return await interaction.response.send_message("❌ そのIDのロールパネルが見つかりません。`/rolepanel list` で確認してください。", ephemeral=True)
    if any(r["id"] == role.id for r in p["roles"]):
        return await interaction.response.send_message("❌ すでにこのパネルにあるロールです。", ephemeral=True)
    if len(p["roles"]) >= RP_MAX_ROLES:
        return await interaction.response.send_message(f"❌ 1つのパネルに置けるロールは{RP_MAX_ROLES}個までです。", ephemeral=True)
    if prob := rp_role_problem(interaction, role):
        return await interaction.response.send_message(f"❌ {prob}", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    p["roles"].append({"id": role.id, "label": role.name})
    if not await refresh_role_panel(interaction.guild, mid):
        p["roles"].pop()
        return await interaction.followup.send("❌ パネルを更新できませんでした。(メッセージが削除されている可能性があります)", ephemeral=True)
    store.save()
    await interaction.followup.send(f"✅ {role.mention} を追加しました。", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@rolepanel_group.command(name="remove", description="ロールパネルからロールを外します")
@app_commands.describe(message_id="パネルのメッセージID(/rolepanel list で確認)", role="外すロール")
@app_commands.checks.has_permissions(administrator=True)
async def rp_remove(interaction: discord.Interaction, message_id: str, role: discord.Role):
    mid, p = _rp_find(interaction, message_id)
    if not p:
        return await interaction.response.send_message("❌ そのIDのロールパネルが見つかりません。`/rolepanel list` で確認してください。", ephemeral=True)
    target = next((r for r in p["roles"] if r["id"] == role.id), None)
    if not target:
        return await interaction.response.send_message("❌ そのロールはこのパネルにありません。", ephemeral=True)
    if len(p["roles"]) <= 1:
        return await interaction.response.send_message("❌ 最後のロールは外せません。パネルごと消すには `/rolepanel delete` を使ってください。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    p["roles"].remove(target)
    if not await refresh_role_panel(interaction.guild, mid):
        p["roles"].append(target)
        return await interaction.followup.send("❌ パネルを更新できませんでした。(メッセージが削除されている可能性があります)", ephemeral=True)
    store.save()
    await interaction.followup.send(f"✅ {role.mention} を外しました。", ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@rolepanel_group.command(name="delete", description="ロールパネルを削除します")
@app_commands.describe(message_id="パネルのメッセージID(/rolepanel list で確認)")
@app_commands.checks.has_permissions(administrator=True)
async def rp_delete(interaction: discord.Interaction, message_id: str):
    mid, p = _rp_find(interaction, message_id)
    if not p:
        return await interaction.response.send_message("❌ そのIDのロールパネルが見つかりません。", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    ch = interaction.guild.get_channel(p["channel"])
    if ch:
        try:
            await (await ch.fetch_message(int(mid))).delete()
        except discord.HTTPException:
            pass
    store.get(interaction.guild.id)["rolepanel"]["panels"].pop(mid, None)
    store.save()
    await interaction.followup.send("✅ ロールパネルを削除しました。(付与済みのロールはそのままです)", ephemeral=True)


class RolePanelTextModal(discord.ui.Modal, title="ロールパネルの文面を編集"):
    def __init__(self, mid: str, p: dict):
        super().__init__()
        self.mid = mid
        self.t = discord.ui.TextInput(label="タイトル", default=p["title"][:100], max_length=100)
        self.d = discord.ui.TextInput(label="説明文", style=discord.TextStyle.paragraph, default=p["text"][:1500], max_length=1500)
        self.b = discord.ui.TextInput(label="ボタンの名前(1行に1つ・上のロールから順)", style=discord.TextStyle.paragraph,
                                      default="\n".join(r["label"] for r in p["roles"])[:2500], max_length=2500)
        for item in (self.t, self.d, self.b):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        p = store.get(interaction.guild.id)["rolepanel"]["panels"].get(self.mid)
        if not p:
            return await interaction.response.send_message("❌ このロールパネルは見つかりません。", ephemeral=True)
        labels = [l.strip()[:80] for l in self.b.value.splitlines() if l.strip()]
        if len(labels) != len(p["roles"]):
            return await interaction.response.send_message(
                f"❌ ボタンの名前の行数({len(labels)})が、ボタンの数({len(p['roles'])})と合いません。1行に1つずつ入力してください。", ephemeral=True)
        p["title"], p["text"] = self.t.value.strip(), self.d.value.strip()
        for r, label in zip(p["roles"], labels):
            r["label"] = label
        await interaction.response.defer(ephemeral=True)
        if not await refresh_role_panel(interaction.guild, self.mid):
            return await interaction.followup.send("❌ パネルを更新できませんでした。(メッセージが削除されている可能性があります)", ephemeral=True)
        store.save()
        await interaction.followup.send("✅ ロールパネルの文面を更新しました。", ephemeral=True)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("ロールパネルの文面編集でエラー", exc_info=error)
        await _eph(interaction, "⚠️ 更新に失敗しました。もう一度お試しください。")


@rolepanel_group.command(name="text", description="ロールパネルの文面(タイトル・説明・ボタン名)を入力フォームで編集します")
@app_commands.describe(message_id="編集するパネル(候補から選べます)")
@app_commands.checks.has_permissions(administrator=True)
async def rp_text(interaction: discord.Interaction, message_id: str):
    mid, p = _rp_find(interaction, message_id)
    if not p:
        return await interaction.response.send_message("❌ そのIDのロールパネルが見つかりません。候補から選んでください。", ephemeral=True)
    await interaction.response.send_modal(RolePanelTextModal(mid, p))


async def rp_panel_choices(interaction: discord.Interaction, current: str):
    out = []
    for mid, p in store.get(interaction.guild.id)["rolepanel"]["panels"].items():
        ch = interaction.guild.get_channel(p["channel"])
        name = f"{p['title'][:55]} (#{ch.name if ch else '不明'})"
        if not current or current.lower() in name.lower() or current in mid:
            out.append(app_commands.Choice(name=name[:100], value=mid))
    return out[:25]


for _cmd in (rp_add, rp_remove, rp_delete, rp_text):
    _cmd.autocomplete("message_id")(rp_panel_choices)


@rolepanel_group.command(name="list", description="設置中のロールパネルを一覧表示します")
@app_commands.checks.has_permissions(administrator=True)
async def rp_list(interaction: discord.Interaction):
    panels = store.get(interaction.guild.id)["rolepanel"]["panels"]
    if not panels:
        return await interaction.response.send_message("ロールパネルはありません。`/rolepanel create` で作成できます。", ephemeral=True)
    e = make_embed("🎭 ロールパネル一覧", color=BLUE)
    for mid, p in list(panels.items())[:20]:
        link = f"https://discord.com/channels/{interaction.guild.id}/{p['channel']}/{mid}"
        e.add_field(name=f"{p['title'][:60]}", value=f"[メッセージへ]({link}) / ID: `{mid}`\n"
                    + " ".join(f"<@&{r['id']}>" for r in p["roles"])[:900]
                    + ("\n(1つだけ選択)" if p["exclusive"] else ""), inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


DASH_TTL = 30 * 24 * 3600
WEB_HINT_ROOTS = {"config", "verify", "ticketconfig", "rolepanel"}


class DashSessions:
    """ログイン状態。再起動やブラウザを閉じてもログインが続くよう、ファイルに保存する。
    ブラウザに渡すクッキーの値そのものは保存せず、ハッシュだけを保存する(ファイルが漏れてもなりすませない)。"""

    def __init__(self, directory: str):
        self.path = os.path.join(directory, "dash_sessions.json")
        self.data: dict = {}
        self._saved = 0.0
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        except (OSError, ValueError):
            pass
        self._prune()

    @staticmethod
    def _key(sid: str) -> str:
        return hashlib.sha256(sid.encode()).hexdigest()

    def _prune(self) -> None:
        now = time.time()
        for k in [k for k, v in self.data.items() if v.get("exp", 0) < now]:
            self.data.pop(k, None)

    def _write(self) -> None:
        self._saved = time.time()
        try:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.data, f, ensure_ascii=False, separators=(",", ":"))
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, self.path)
        except OSError:
            log.exception("ダッシュボードのログイン情報を保存できませんでした")

    def create(self, user: dict) -> str:
        sid = secrets.token_urlsafe(32)
        self._prune()
        self.data[self._key(sid)] = {"exp": time.time() + DASH_TTL, "user": user}
        self._write()
        return sid

    def get(self, sid: str):
        rec = self.data.get(self._key(sid)) if sid else None
        return rec if rec and rec["exp"] > time.time() else None

    def touch(self, sid: str) -> None:
        rec = self.get(sid)
        if rec:
            rec["exp"] = time.time() + DASH_TTL
            if time.time() - self._saved > 3600:
                self._write()

    def delete(self, sid: str) -> None:
        if self.data.pop(self._key(sid), None) is not None:
            self._write()


dash_sessions = DashSessions(DATA_DIR)
dash_states: dict = {}


def _dash_sid(request) -> str:
    return request.cookies.get("azq_sid", "")


def _dash_session(request):
    return dash_sessions.get(_dash_sid(request))


def _is_https() -> bool:
    return DASH_BASE.startswith("https")


def _set_sid_cookie(resp, sid: str) -> None:
    resp.set_cookie("azq_sid", sid, max_age=DASH_TTL, httponly=True, samesite="Lax", secure=_is_https(), path="/")


def _valid_gid(v) -> str:
    v = str(v or "")
    return v if v.isdigit() and len(v) <= 20 else ""


def _login_dest(request) -> str:
    """ログイン前に開こうとしたページ(サーバー管理 / 経済タブ)を、ログイン後に開き直すための引数"""
    q = ""
    gid = _valid_gid(request.query.get("g"))
    if gid:
        q += f"&g={gid}"
    if request.path == "/web/manage" or request.query.get("to") == "manage":
        q += "&to=manage"
    tab = request.query.get("tab", "")
    if tab.isalnum() and len(tab) <= 16:
        q += f"&tab={tab}"
    return q


def dash_url(guild_id=None) -> str:
    """ダッシュボードのURL。サーバーIDを付けると、そのサーバーの画面から開く(ログインしていなければ、ログイン後に開く)"""
    return DASH_BASE + (f"/?g={guild_id}" if guild_id else "/")


def _can_manage(m: discord.Member) -> bool:
    p = m.guild_permissions
    return bool(p.administrator or p.manage_guild)


async def _dash_member(g: discord.Guild, uid: int) -> Optional[discord.Member]:
    m = g.get_member(uid)
    if m is None:
        try:
            m = await g.fetch_member(uid)
        except discord.HTTPException:
            return None
    return m


async def _dash_guild(request, manage: bool = True):
    """ログイン中のユーザーが、このサーバーを使えるかを、Discordの今の権限で毎回確認する(権限が変わればすぐ反映される)。
    manage=False のときは「サーバーのメンバー」でよく(経済の閲覧専用ページ用)"""
    sess = _dash_session(request)
    if not sess:
        raise web.HTTPUnauthorized()
    try:
        gid = int(request.match_info["gid"])
        uid = int(sess["user"]["id"])
    except (ValueError, KeyError):
        raise web.HTTPNotFound()
    guild = bot.get_guild(gid)
    m = await _dash_member(guild, uid) if guild else None
    if not m or (manage and not _can_manage(m)):
        raise web.HTTPForbidden()
    request["dash_member"] = m
    return guild


def _oauth_setup_page() -> web.Response:
    return web_page("<h1>ダッシュボードの準備ができていません</h1><p>BOTの管理者が、環境変数 <code>DISCORD_CLIENT_SECRET</code> を設定し、Developer Portal の OAuth2 > Redirects に "
                    f"<code>{_esc(DASH_BASE or 'https://(公開URL)')}/callback</code> を登録すると使えます。</p>", 503)


async def dash_index(request):
    if not OAUTH_READY:
        return _oauth_setup_page()
    if not _dash_session(request):
        raise web.HTTPFound("/login?" + _login_dest(request).lstrip("&"))
    try:
        with open(os.path.join(BASE_DIR, "dashboard.html"), encoding="utf-8") as f:
            page = f.read()
        if 'href="/web/manage"' not in page:
            link = ('<a href="/web/manage" style="position:fixed;right:16px;top:8px;z-index:9999;padding:8px 16px;border-radius:4px;'
                    'background:#0a6a58;color:#edf0ec;text-decoration:none;font:700 14px sans-serif">サーバー管理</a>')
            page = page.replace("</body>", link + "</body>", 1) if "</body>" in page else page + link
        return web.Response(text=page, content_type="text/html",
                            headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})
    except OSError:
        return web.Response(text="dashboard.html が bot.py と同じフォルダにありません。", status=404)


async def dash_login(request):
    if not OAUTH_READY:
        return _oauth_setup_page()
    if not _rate_ok(client_ip(request)):
        return web_page("<h1>アクセスが多すぎます</h1><p>しばらく待ってからやり直してください。</p>", 429)
    gid = _valid_gid(request.query.get("g"))
    dest = _login_dest(request)
    if _dash_session(request):
        raise web.HTTPFound(("/web/manage?" if request.query.get("to") == "manage" else "/?") + dest.lstrip("&"))
    none = not request.query.get("consent")
    now = time.time()
    for k in [k for k, v in dash_states.items() if v["exp"] < now]:
        dash_states.pop(k, None)
    state = secrets.token_urlsafe(24)
    dash_states[state] = {"exp": now + 600, "g": gid, "none": none, "dest": dest}
    q = (f"client_id={bot.application_id}&response_type=code&scope=identify&state={state}&prompt={'none' if none else 'consent'}"
         f"&redirect_uri={quote(DASH_BASE + '/callback', safe='')}")
    resp = web.HTTPFound("https://discord.com/oauth2/authorize?" + q)
    resp.set_cookie("azq_state", state, max_age=600, httponly=True, samesite="Lax", secure=_is_https(), path="/")
    raise resp


async def dash_callback(request):
    if not _rate_ok(client_ip(request)):
        return web_page("<h1>アクセスが多すぎます</h1><p>しばらく待ってからやり直してください。</p>", 429)
    state = request.query.get("state", "")
    rec = dash_states.pop(state, None)
    if not rec or rec["exp"] < time.time() or not hmac.compare_digest(request.cookies.get("azq_state", ""), state):
        return web_page("<h1>ログインの有効期限が切れました</h1><p><a href=\"/login\">もう一度ログインする</a></p>", 400)
    gq = rec["dest"]
    if request.query.get("error"):
        if rec["none"]:
            raise web.HTTPFound("/login?consent=1" + gq)
        return web_page("<h1>ログインが取り消されました</h1><p><a href=\"/login?consent=1\">もう一度ログインする</a></p>", 400)
    code = request.query.get("code", "")
    if not code:
        return web_page("<h1>ログインできませんでした</h1><p><a href=\"/login\">もう一度ログインする</a></p>", 400)
    try:
        async with bot.session.post("https://discord.com/api/oauth2/token", data={
                "client_id": str(bot.application_id), "client_secret": CLIENT_SECRET, "grant_type": "authorization_code",
                "code": code, "redirect_uri": DASH_BASE + "/callback"}) as r:
            tok = (await r.json())["access_token"]
        async with bot.session.get("https://discord.com/api/users/@me", headers={"Authorization": f"Bearer {tok}"}) as r:
            user = await r.json()
        uid = str(int(user["id"]))
    except Exception:
        log.exception("ダッシュボードのログインに失敗(DISCORD_CLIENT_SECRET と、Redirects に登録したURLを確認してください: %s/callback)", DASH_BASE)
        return web_page("<h1>ログインに失敗しました</h1><p>BOTの管理者に連絡してください。</p>", 502)
    sid = dash_sessions.create({"id": uid, "name": user.get("global_name") or user.get("username") or uid})
    resp = web.HTTPFound(("/web/manage?" if "&to=manage" in rec["dest"] else "/?") + rec["dest"].replace("&to=manage", "").lstrip("&"))
    _set_sid_cookie(resp, sid)
    resp.del_cookie("azq_state", path="/")
    raise resp


async def dash_logout(request):
    if request.method == "POST" and request.headers.get("X-Requested-With") != "azq-dashboard":
        raise web.HTTPForbidden()
    dash_sessions.delete(_dash_sid(request))
    if request.method == "POST":
        resp = web.json_response({"ok": True})
    else:
        resp = web.HTTPFound("/bye")
    resp.del_cookie("azq_sid", path="/")
    if request.method == "POST":
        return resp
    raise resp


async def dash_bye(request):
    return web_page("<h1>ログアウトしました</h1><p><a href=\"/login?consent=1\">もう一度ログインする</a></p>")


async def dash_me(request):
    sid = _dash_sid(request)
    sess = dash_sessions.get(sid)
    if not sess:
        return web.json_response({"user": None}, headers={"Cache-Control": "no-store"})
    dash_sessions.touch(sid)
    uid = int(sess["user"]["id"])
    gs = []
    for g in bot.guilds:
        m = g.get_member(uid)
        if m and _can_manage(m):
            gs.append({"id": str(g.id), "name": g.name, "icon": g.icon.url if g.icon else None})
    gs.sort(key=lambda x: x["name"].lower())
    resp = web.json_response({"user": sess["user"], "guilds": gs}, headers={"Cache-Control": "no-store"})
    _set_sid_cookie(resp, sid)
    return resp


def _s(x):
    """DiscordのIDは大きすぎてブラウザ(JavaScript)では桁が丸められるので、必ず文字列で渡す"""
    return None if x in (None, "", 0) else str(x)


def _who(g: discord.Guild, uid) -> str:
    m = g.get_member(int(uid))
    return f"{m.display_name} ({m.name})" if m else f"(退出済み) {uid}"


def _warned_list(g: discord.Guild) -> list:
    ws = store.get(g.id)["warns"]
    top = sorted(((u, len(l)) for u, l in ws.items() if l), key=lambda x: -x[1])[:50]
    return [{"id": str(u), "name": _who(g, u), "count": n} for u, n in top]


def _pending_list(g: discord.Guild) -> list:
    v, now = store.get(g.id)["verify"], time.time()
    rows = sorted(v["pending"].items(), key=lambda kv: kv[1])[:50]
    return [{"id": str(u), "name": _who(g, u), "minutes": int((now - t) // 60), "suspect": v["suspects"].get(str(u))} for u, t in rows]


def _eco_snapshot(g: discord.Guild) -> dict:
    """ダッシュボード「経済」タブ用のデータ(設定・アイテム・株市場・所持金上位10)"""
    holders = eco_stock_holders(g.id)
    rows = sorted([{"sym": s, "name": st.get("name", ""), "price": round(float(st.get("price", 0)), 4),
                    "chg": round(eco_stock_chg(st), 2), "holders": holders.get(s, 0),
                    "fast": 1 if st.get("fast") else 0, "soldout": 1 if st.get("soldout") else 0,
                    "hist": [x for x in st.get("hist", [])][-60:]} for s, st in eco_market(g.id).items()],
                  key=lambda r: (-r["holders"], r["sym"]))
    return {"cfg": eco.cfg(g.id),
            "items": [{"id": iid, "name": it.get("name", ""), "emoji": it.get("emoji", "📦"), "price": it.get("price", 0),
                       "sell": it.get("sell", 0), "kind": it.get("kind", "normal"), "stock": it.get("stock", -1)}
                      for iid, it in eco.guild(g.id)["items"].items()],
            "stocks": rows[:30], "stocks_total": len(rows),
            "top": [{"name": m.display_name, "bal": int(v)} for m, v in eco_board(g)[:10]]}


def eco_view_snapshot(g: discord.Guild) -> dict:
    """サーバー管理者以外のメンバー向け(経済の閲覧のみ・設定は変更できない)"""
    return {"v": 2, "gid": str(g.id), "name": g.name, "web_ready": WEB_READY, "eco_only": True, "eco": _eco_snapshot(g)}


def dash_snapshot(g: discord.Guild) -> dict:
    c = store.get(g.id)
    am, v, tc, kk = c["automod"], c["verify"], c["ticket"], c["kaso"]
    left = int(max(0, raid_until.get(g.id, 0) - time.time()) // 60)
    return {
        "v": 2, "gid": str(g.id), "web_ready": WEB_READY,
        "channels": [{"id": str(x.id), "name": x.name} for x in g.text_channels],
        "categories": [{"id": str(x.id), "name": x.name} for x in g.categories],
        "roles": [{"id": str(r.id), "name": r.name} for r in g.roles if not r.is_default() and not r.managed],
        "cfg": {"log_channel": _s(c["log_channel"]), "welcome_channel": _s(c["welcome"]["channel"]), "welcome_message": c["welcome"]["message"], "welcome_style": c["welcome"].get("style", "join"),
                "leave_enabled": c["leave"].get("enabled", True), "leave_channel": _s(c["leave"]["channel"]), "leave_message": c["leave"]["message"],
                **{"welcome_image_" + k: v for k, v in {**DEFAULTS["welcome"]["image"], **c["welcome"].get("image", {})}.items()
                   if k in ("enabled", "title", "subtitle", "style", "color")},
                "welcome_image_count": c["welcome"].get("image", {}).get("show_count", True),
                "welcome_image_bg": bool(c["welcome"].get("image", {}).get("bg")),
                "autorole": _s(c["autorole"]), "meigen_enabled": c["meigen"]["enabled"],
                "warn_limit": c["warn_limit"], "warn_timeout_minutes": c["warn_timeout_minutes"],
                "automod_enabled": am["enabled"], "block_invites": am["block_invites"], "ng_words": am["ng_words"],
                **{k: am[k] for k in AM_NUM}, "ignore_channels": [str(i) for i in am["ignore_channels"]],
                "ignore_roles": [str(i) for i in am["ignore_roles"]],
                "kaso_enabled": kk["enabled"], "kaso_channel": _s(kk["channel"]), "kaso_threshold": kk["threshold"]},
        "verify": {**{k: v[k] for k in ("enabled", "mode", "panel_title", "panel_text", "panel_button", "min_account_days", "kick_minutes",
                                         "max_attempts", "lockout_minutes", "violation", "bot_check", "block_default_avatar", "block_rejoin",
                                         "block_cluster", "block_vpn", "block_alt_ip", "suspect_action")},
                   "role": _s(v["role"]), "unverified_role": _s(v["unverified_role"]), "panel_channel": _s(v["panel_channel"]),
                   "stats": v["stats"], "pending": len(v["pending"]), "ips": len(v["ip_hashes"]), "raid_left": left},
        "ticket": {**{k: tc[k] for k in ("enabled", "panel_title", "panel_text", "max_open", "auto_close_hours", "ping_staff", "dm_transcript", "stats")},
                   "category": _s(tc["category"]), "transcript_channel": _s(tc["transcript_channel"]), "panel_channel": _s(tc["panel_channel"]),
                   "staff_roles": [str(i) for i in tc["staff_roles"]], "blocked": [str(i) for i in tc["blocked"]],
                   "open": sum(1 for i in tc["open"].values() if not i.get("closed"))},
        "warned": _warned_list(g), "pending_list": _pending_list(g),
        "eco": _eco_snapshot(g),
        "rolepanels": [{"id": mid, "channel": str(p["channel"]), "title": p["title"], "text": p["text"], "exclusive": p["exclusive"],
                        "roles": [{"id": str(r["id"]), "label": r["label"]} for r in p["roles"]],
                        "url": f"https://discord.com/channels/{g.id}/{p['channel']}/{mid}"}
                       for mid, p in c["rolepanel"]["panels"].items()],
    }


class SettingsError(Exception):
    pass


AM_NUM = {"spam_count": (1, 100000), "spam_seconds": (1, 100000), "dup_count": (1, 100000), "mention_limit": (1, 100000),
          "strikes_to_timeout": (1, 100000), "punish_minutes": (1, 100000), "raid_joins": (1, 100000), "raid_seconds": (1, 100000)}


AM_LABEL = {"spam_count": "連投とみなす件数", "spam_seconds": "連投の判定秒数", "dup_count": "同一投稿の件数", "mention_limit": "メンション上限",
            "strikes_to_timeout": "タイムアウトまでの違反数", "punish_minutes": "タイムアウトの分数", "raid_joins": "レイド判定の参加人数", "raid_seconds": "レイド判定の秒数"}


def _num(d: dict, key: str, lo: int, hi: int, label: str, default=None) -> int:
    try:
        n = int(d[key]) if d.get(key) not in (None, "") else default
        if n is None:
            raise ValueError
    except (ValueError, TypeError, OverflowError):
        raise SettingsError(f"{label}は数字で入力してください")
    if not lo <= n <= hi:
        raise SettingsError(f"{label}は {lo}〜{hi} の範囲で入力してください")
    return n


def _chan(g: discord.Guild, v, kinds=(discord.TextChannel,), label="チャンネル"):
    if v in (None, "", 0, "0"):
        return None
    try:
        ch = g.get_channel(int(v))
    except (ValueError, TypeError):
        ch = None
    if not isinstance(ch, kinds):
        raise SettingsError(f"{label}が見つかりません")
    return ch


def _role(g: discord.Guild, v, label="ロール"):
    if v in (None, "", 0, "0"):
        return None
    try:
        r = g.get_role(int(v))
    except (ValueError, TypeError):
        r = None
    if r is None:
        raise SettingsError(f"{label}が見つかりません")
    return r


def apply_settings(g: discord.Guild, d: dict, actor) -> None:
    """ダッシュボードの基本設定をサーバーに反映する(入力は必ず検証する)。不正なら SettingsError。"""
    orig = store.get(g.id)
    c = copy.deepcopy(orig)
    try:
        rid = c["autorole"]
        if "autorole" in d:
            rid = int(d["autorole"] or 0) or None
            if rid != c["autorole"] and (not actor.guild_permissions.administrator or
                                       (rid and not _safe_auto(g, g.get_role(rid), actor))):
                raise SettingsError("自動ロールの権限と順位を確認してください。")
        new = {
            "log": _chan(g, d.get("log_channel")), "wch": _chan(g, d.get("welcome_channel")), "kch": _chan(g, d.get("kaso_channel")),
            "wmsg": str(d.get("welcome_message", c["welcome"]["message"]))[:1500],
            "ng": [str(w).strip()[:50] for w in d.get("ng_words", []) if str(w).strip()][:100],
            "th": _num(d, "kaso_threshold", 1, 100000, "過疎アラートのしきい値", c["kaso"]["threshold"]),
            "wl": _num(d, "warn_limit", 1, 20, "警告の上限回数", c["warn_limit"]),
            "wt": _num(d, "warn_timeout_minutes", 1, 40320, "警告到達時のタイムアウト(分)", c["warn_timeout_minutes"]),
            "am": {k: _num(d, k, lo, hi, AM_LABEL[k], c["automod"][k]) for k, (lo, hi) in AM_NUM.items()},
            "ich": [ch.id for ch in (_chan(g, x, (discord.abc.GuildChannel,), "除外チャンネル") for x in d.get("ignore_channels", [])[:100]) if ch],
            "irl": [r.id for r in (_role(g, x, "除外ロール") for x in d.get("ignore_roles", [])[:100]) if r],
        }
        wi_style = str(d.get("welcome_image_style", "black"))
        if wi_style not in WELCOME_STYLES:
            raise SettingsError("ウェルカム画像のデザインが正しくありません")
        wi_title = str(d.get("welcome_image_title", "")).strip()
        if not 1 <= len(wi_title) <= 24:
            raise SettingsError("ウェルカム画像のタイトルは 1〜24 文字で入力してください")
        wi_sub = str(d.get("welcome_image_subtitle", "")).replace("\n", " ").strip()
        if len(wi_sub) > 60:
            raise SettingsError("ウェルカム画像のサブタイトルは 60 文字以内で入力してください")
        new["wi"] = {"enabled": bool(d.get("welcome_image_enabled")), "title": wi_title, "subtitle": wi_sub, "style": wi_style,
                     "color": bool(d.get("welcome_image_color")), "show_count": bool(d.get("welcome_image_count")),
                     "bg": bool(c["welcome"].get("image", {}).get("bg"))}
    except (ValueError, TypeError, AttributeError):
        raise SettingsError("入力が正しくありません")
    if new["wi"]["enabled"] and not new["wch"]:
        raise SettingsError("ウェルカム画像を使うには、ウェルカムメッセージの送信先チャンネルを選んでください")
    c["welcome"]["image"] = new["wi"]
    if "leave_enabled" in d:
        c["leave"]["enabled"] = bool(d["leave_enabled"])
    if "leave_channel" in d:
        lch = _chan(g, d.get("leave_channel"), label="退出メッセージの送信先")
        c["leave"]["channel"] = lch.id if lch else None
        c["leave"]["message"] = str(d.get("leave_message") or "").strip()[:500]
    if d.get("welcome_style") is not None:
        if d["welcome_style"] not in ("join", "classic"):
            raise SettingsError("ウェルカムの表示形式が正しくありません")
        c["welcome"]["style"] = d["welcome_style"]
    c["log_channel"] = new["log"].id if new["log"] else None
    c["welcome"]["channel"], c["welcome"]["message"] = (new["wch"].id if new["wch"] else None), new["wmsg"]
    c["autorole"] = rid
    am = c["automod"]
    am["enabled"], am["block_invites"] = bool(d.get("automod_enabled")), bool(d.get("block_invites"))
    am["ng_words"] = new["ng"]
    am.update(new["am"])
    am["ignore_channels"], am["ignore_roles"] = list(dict.fromkeys(new["ich"])), list(dict.fromkeys(new["irl"]))
    c["warn_limit"], c["warn_timeout_minutes"] = new["wl"], new["wt"]
    c["kaso"]["enabled"], c["kaso"]["channel"], c["kaso"]["threshold"] = bool(d.get("kaso_enabled")), (new["kch"].id if new["kch"] else None), new["th"]
    c["meigen"]["enabled"] = bool(d.get("meigen_enabled"))
    for k in ("welcome", "leave", "automod", "kaso", "meigen", "log_channel", "autorole", "warn_limit", "warn_timeout_minutes"):
        orig[k] = c[k]
    store.save()


async def dash_get(request):
    g = await _dash_guild(request, manage=False)
    m = request.get("dash_member")
    try:
        if m and _can_manage(m):
            return web.json_response(dash_snapshot(g))
        return web.json_response(eco_view_snapshot(g))   # メンバーは経済の閲覧のみ(/economyweb)
    except Exception as e:
        log.exception("ダッシュボード: 設定データの生成に失敗 guild=%s(%s)", g.name, g.id)
        raise web.HTTPInternalServerError(text=f"設定データの生成に失敗しました: {type(e).__name__}: {e}")


async def dash_save(request):
    g = await _dash_guild(request)
    if request.headers.get("X-Requested-With") != "azq-dashboard":
        raise web.HTTPForbidden()
    try:
        apply_settings(g, await request.json(), request["dash_member"])
    except SettingsError as e:
        raise web.HTTPBadRequest(text=str(e))
    return web.json_response({"ok": True})


def _is_dash_admin(member) -> bool:
    return isinstance(member, discord.Member) and (member.guild_permissions.administrator or member.guild_permissions.manage_guild)


def _dash_admin_member(request, g: discord.Guild) -> discord.Member:
    m = request.get("dash_member")
    if not m or not m.guild_permissions.administrator:
        raise SettingsError("この操作はサーバーの管理者(Administrator)だけが行えます。")
    return m


def _shim(g, m):
    return SimpleNamespace(guild=g, user=m)


def _text(d: dict, key: str, label: str, lo: int, hi: int) -> str:
    t = str(d.get(key, "")).replace("\\n", "\n").strip()
    if not lo <= len(t) <= hi:
        raise SettingsError(f"{label}は {lo}〜{hi} 文字で入力してください")
    return t


async def refresh_ticket_panel(guild: discord.Guild) -> bool:
    tc = store.get(guild.id)["ticket"]
    ch = guild.get_channel(tc["panel_channel"]) if tc["panel_channel"] else None
    if ch and tc["panel_message"]:
        try:
            await (await ch.fetch_message(tc["panel_message"])).edit(embed=ticket_panel_embed(tc))
            return True
        except discord.HTTPException:
            pass
    return False


async def act_verify_save(g, m, d):
    v, me, sh = store.get(g.id)["verify"], g.me, _shim(g, m)
    mode = str(d.get("mode", "button"))
    if mode not in VERIFY_MODES:
        raise SettingsError("認証方式が正しくありません")
    if mode == "web" and not WEB_READY:
        raise SettingsError("Web認証は、BOTの環境変数 WEB_URL を設定すると使えます。")
    enabled = bool(d.get("enabled"))
    role, ur = _role(g, d.get("role"), "認証ロール"), _role(g, d.get("unverified_role"), "未認証ロール")
    if enabled and not role:
        raise SettingsError("認証ロールを選んでください。")
    if role and (p := role_problem(sh, role, check_dangerous=True)):
        raise SettingsError(f"認証ロール: {p}")
    if ur:
        if role and ur.id == role.id:
            raise SettingsError("認証ロールと未認証ロールは別のロールにしてください。")
        if p := role_problem(sh, ur, True):
            raise SettingsError(f"未認証ロール: {p}")
    nums = {"min_account_days": _num(d, "min_account_days", 0, 365, "最低アカウント年齢"), "kick_minutes": _num(d, "kick_minutes", 0, 1440, "未認証キックの時間"),
            "max_attempts": _num(d, "max_attempts", 1, 10, "失敗の上限回数"), "lockout_minutes": _num(d, "lockout_minutes", 1, 1440, "ロック時間")}
    if d.get("violation") not in VIOLATION_MODES or d.get("suspect_action") not in ("hold", "kick"):
        raise SettingsError("処置の選択が正しくありません")
    title, text, btn = _text(d, "panel_title", "パネルのタイトル", 1, 100), _text(d, "panel_text", "パネルの説明文", 1, 1500), _text(d, "panel_button", "ボタンの名前", 1, 30)
    ch = _chan(g, d.get("panel_channel"), label="パネルのチャンネル")
    if enabled:
        if not ch:
            raise SettingsError("認証パネルを置くチャンネルを選んでください。")
        if not _can_post(ch, me):
            raise SettingsError(f"BOTが #{ch.name} で「チャンネルを見る・メッセージを送信・埋め込みリンク」を行えません。")
    was = v["enabled"]
    v["revision"] = v.get("revision",0)+1
    v.update(nums, mode=mode, role=role.id if role else None, unverified_role=ur.id if ur else None, panel_title=title, panel_text=text,
             panel_button=btn, violation=d["violation"], suspect_action=d["suspect_action"],
             **{k: bool(d.get(k)) for k in ("bot_check", "block_default_avatar", "block_rejoin", "block_cluster", "block_vpn", "block_alt_ip")})
    notes = []
    if enabled:
        v["enabled"] = True
        try:
            if v["panel_message"] and v["panel_channel"] == ch.id and not d.get("repost") and await refresh_panel(g):
                pass
            else:
                await post_panel(g, ch)
        except discord.HTTPException:
            v["enabled"] = False
            store.save()
            raise SettingsError("パネルを送信できませんでした。BOTの権限を確認してください。")
        gp = me.guild_permissions
        if not gp.manage_roles:
            notes.append("⚠️ BOTに「ロールの管理」権限がありません。認証ロールを付与できません。")
        if v["kick_minutes"] and not gp.kick_members:
            notes.append("⚠️ BOTに「メンバーをキック」権限がありません。未認証キックは動作しません。")
        if not was:
            notes.append("最後に、@everyone は認証パネル以外を見られないようにし、認証ロールに通常チャンネルの権限を付けてください。")
    else:
        v["enabled"] = False
        if was:
            v["pending"] = {}
            await delete_panel(g)
    store.save()
    return ("✅ 認証を有効にしました。" if enabled else "✅ 認証設定を保存しました。(無効です)") + (" " + " ".join(notes) if notes else "")


async def act_verify_raid(g, m, d):
    if d.get("enabled"):
        mins = _num(d, "minutes", 1, 1440, "時間(分)", 30)
        raid_until[g.id] = time.time() + mins * 60
    else:
        raid_until.pop(g.id, None)
    await send_log(g, make_embed("🚨 レイド警戒モード", f"{'ON' if d.get('enabled') else 'OFF'} / 実行者: {m} (ダッシュボード)", YELLOW if d.get("enabled") else GREEN))
    return "✅ レイド警戒モードを " + ("ON" if d.get("enabled") else "OFF") + " にしました。"


async def act_verify_clearips(g, m, d):
    v = store.get(g.id)["verify"]
    n = len(v["ip_hashes"])
    v["ip_hashes"] = {}
    store.save()
    return f"✅ 保存していたIPのハッシュ({n}件)を削除しました。"


async def act_ticket_save(g, m, d):
    tc, me = store.get(g.id)["ticket"], g.me
    enabled = bool(d.get("enabled"))
    cat = _chan(g, d.get("category"), (discord.CategoryChannel,), "カテゴリ")
    tr = _chan(g, d.get("transcript_channel"), label="記録の送信先")
    ch = _chan(g, d.get("panel_channel"), label="パネルのチャンネル")
    staff = []
    for x in (d.get("staff_roles") or [])[:10]:
        r = _role(g, x, "スタッフロール")
        if r.is_default():
            raise SettingsError("@everyone はスタッフロールにできません。")
        staff.append(r.id)
    staff = list(dict.fromkeys(staff))
    mo, ac = _num(d, "max_open", 1, 5, "同時に開けるチケット数"), _num(d, "auto_close_hours", 0, 720, "自動クローズ(時間)")
    title, text = _text(d, "panel_title", "パネルのタイトル", 1, 100), _text(d, "panel_text", "パネルの説明文", 1, 1500)
    blocked = []
    for x in (d.get("blocked") or [])[:500]:
        try:
            blocked.append(int(str(x).strip()))
        except ValueError:
            raise SettingsError(f"禁止ユーザーのIDが数字ではありません: {str(x)[:30]}")
    if tr and not _can_post(tr, me, files=True):
        raise SettingsError(f"BOTが #{tr.name} に送信・ファイル添付できません。")
    if enabled:
        if not cat or not staff or not ch:
            raise SettingsError("有効にするには、カテゴリ・スタッフロール・パネルのチャンネルを選んでください。")
        cp = cat.permissions_for(me)
        if not (cp.view_channel and cp.manage_channels):
            raise SettingsError(f"BOTが「{cat.name}」でチャンネルを管理できません。BOTに「チャンネルの管理」権限を付けてください。")
        if not _can_post(ch, me):
            raise SettingsError(f"BOTが #{ch.name} に送信できません。")
    was = tc["enabled"]
    tc.update(category=cat.id if cat else None, staff_roles=staff, transcript_channel=tr.id if tr else None, max_open=mo, auto_close_hours=ac,
              ping_staff=bool(d.get("ping_staff")), dm_transcript=bool(d.get("dm_transcript")), panel_title=title, panel_text=text,
              blocked=list(dict.fromkeys(blocked)))
    notes = []
    if enabled:
        tc["enabled"] = True
        try:
            if tc["panel_message"] and tc["panel_channel"] == ch.id and not d.get("repost") and await refresh_ticket_panel(g):
                pass
            else:
                await post_ticket_panel(g, ch)
        except discord.HTTPException:
            tc["enabled"] = False
            store.save()
            raise SettingsError("パネルを送信できませんでした。BOTの権限を確認してください。")
        gp = me.guild_permissions
        miss = [n for n, ok in (("チャンネルの管理", gp.manage_channels), ("ロールの管理", gp.manage_roles), ("ファイルを添付", gp.attach_files),
                                ("メッセージ履歴を読む", gp.read_message_history)) if not ok]
        if miss:
            notes.append("⚠️ BOTに次の権限がないと、チケット作成や記録の保存に失敗することがあります: " + " / ".join(miss))
    else:
        tc["enabled"] = False
        if was:
            await delete_ticket_panel(g)
    store.save()
    return ("✅ チケット機能を有効にしました。" if enabled else "✅ チケット設定を保存しました。(無効です)") + (" " + " ".join(notes) if notes else "")


async def act_rp_save(g, m, d):
    sh, panels = _shim(g, m), store.get(g.id)["rolepanel"]["panels"]
    mid = str(d.get("id") or "")
    old = panels.get(mid) if mid else None
    if mid and not old:
        raise SettingsError("ロールパネルが見つかりません。(削除された可能性があります)")
    title = _text({"t": d.get("title") or "🎭 ロールパネル"}, "t", "タイトル", 1, 100)
    text = _text({"t": d.get("text") or "ボタンを押して、好きなロールを受け取りましょう。"}, "t", "説明文", 1, 1500)
    roles, seen = [], set()
    for x in (d.get("roles") or [])[:RP_MAX_ROLES]:
        r = _role(g, x.get("id") if isinstance(x, dict) else None, "ロール")
        if r.id in seen:
            continue
        seen.add(r.id)
        if not (old and any(o["id"] == r.id for o in old["roles"])) and (prob := rp_role_problem(sh, r)):
            raise SettingsError(f"{r.name}: {prob}")
        roles.append({"id": r.id, "label": (str(x.get("label") or "").strip() or r.name)[:80]})
    if not roles:
        raise SettingsError("ロールを1つ以上選んでください。")
    excl = bool(d.get("exclusive"))
    if old:
        backup = copy.deepcopy(old)
        old.update(title=title, text=text, exclusive=excl, roles=roles)
        if not await refresh_role_panel(g, mid):
            old.clear()
            old.update(backup)
            raise SettingsError("パネルを更新できませんでした。(メッセージが削除されている可能性があります)")
        store.save()
        return "✅ ロールパネルを更新しました。"
    ch = _chan(g, d.get("channel"), label="パネルを置くチャンネル")
    if not ch:
        raise SettingsError("パネルを置くチャンネルを選んでください。")
    if not _can_post(ch, g.me):
        raise SettingsError(f"BOTが #{ch.name} に送信できません。")
    p = {"channel": ch.id, "title": title, "text": text, "exclusive": excl, "roles": roles}
    try:
        msg = await ch.send(embed=rp_embed(p), view=RolePanelView(roles))
    except discord.HTTPException:
        raise SettingsError("パネルを送信できませんでした。BOTの権限を確認してください。")
    panels[str(msg.id)] = p
    store.save()
    return "✅ ロールパネルを設置しました。" + ("" if g.me.guild_permissions.manage_roles else " ⚠️ BOTに「ロールの管理」権限がありません。")


async def act_rp_delete(g, m, d):
    panels = store.get(g.id)["rolepanel"]["panels"]
    mid = str(d.get("id") or "")
    p = panels.get(mid)
    if not p:
        raise SettingsError("ロールパネルが見つかりません。")
    ch = g.get_channel(p["channel"])
    if ch:
        try:
            await (await ch.fetch_message(int(mid))).delete()
        except discord.HTTPException:
            pass
    panels.pop(mid, None)
    store.save()
    return "✅ ロールパネルを削除しました。(付与済みのロールはそのままです)"


def _uid(d: dict) -> int:
    try:
        return int(str(d.get("uid", "")).strip())
    except ValueError:
        raise SettingsError("メンバーのIDが正しくありません")


def _member_view(g: discord.Guild, uid: int) -> dict:
    c = store.get(g.id)
    v, mem = c["verify"], g.get_member(uid)
    role = g.get_role(v["role"]) if v["role"] else None
    ws = c["warns"].get(str(uid), [])
    shown = [{"n": i, "reason": w["reason"], "mod": _who(g, w["mod"]), "time": w["time"]} for i, w in enumerate(ws, 1)][-30:]
    state = None
    if role:
        state = "done" if mem and role in mem.roles else ("pending" if str(uid) in v["pending"] else "none")
    return {"id": str(uid), "name": _who(g, uid), "in_guild": bool(mem), "bot": bool(mem and mem.bot), "warn_total": len(ws), "warns": shown,
            "verify": state, "suspect": v["suspects"].get(str(uid))}


async def act_member_search(g, m, d):
    q = str(d.get("q", "")).strip()[:100]
    if not q:
        raise SettingsError("名前かユーザーIDを入力してください。")
    if q.isdigit():
        found = [int(q)] if (g.get_member(int(q)) or str(int(q)) in store.get(g.id)["warns"]) else []
    else:
        ql = q.lower()
        found = [x.id for x in g.members if ql in x.name.lower() or ql in x.display_name.lower() or (x.global_name and ql in x.global_name.lower())][:20]
    if not found:
        raise SettingsError("該当するメンバーが見つかりませんでした。")
    return f"{len(found)}人見つかりました。", [_member_view(g, u) for u in found]


async def act_warn_remove(g, m, d):
    uid, n = _uid(d), _num(d, "number", 1, 10000, "警告の番号")
    ws = store.get(g.id)["warns"]
    lst = ws.get(str(uid), [])
    if n > len(lst):
        raise SettingsError("その番号の警告はありません。(すでに取り消された可能性があります)")
    removed = lst.pop(n - 1)
    if not lst:
        ws.pop(str(uid), None)
    store.save()
    await send_log(g, make_embed("↩️ Unwarn", f"{_who(g, uid)} (`{uid}`)\n実行者: {m} (ダッシュボード)\n取消した警告: {removed['reason']}", GREEN))
    return f"✅ 警告 #{n} を取り消しました。(残り {len(lst)}件)", _member_view(g, uid)


async def act_warn_clear(g, m, d):
    uid = _uid(d)
    store.get(g.id)["warns"].pop(str(uid), None)
    store.save()
    await send_log(g, make_embed("🧹 警告を消去", f"{_who(g, uid)} (`{uid}`)\n実行者: {m} (ダッシュボード)", GREEN))
    return "🧹 警告をすべて消去しました。", _member_view(g, uid)


async def act_verify_approve(g, m, d):
    uid, v = _uid(d), store.get(g.id)["verify"]
    if not v["role"]:
        raise SettingsError("認証が未設定です。(認証タブで認証ロールを選んでください)")
    mem = g.get_member(uid)
    if not mem:
        raise SettingsError("そのメンバーはサーバーにいません。")
    async with _lock_for("member", mem.guild.id, mem.id):
        err = await grant_verification(g, mem, f"手動承認 by {m}(ダッシュボード)", admin=m)
    if err:
        raise SettingsError(err.replace("⚠️ ", ""))
    return "✅ 認証済みにしました。", _member_view(g, uid)


async def act_verify_revoke(g, m, d):
    uid, v = _uid(d), store.get(g.id)["verify"]
    mem = g.get_member(uid)
    role = g.get_role(v["role"]) if v["role"] else None
    if not mem or not role:
        raise SettingsError("メンバーまたは認証ロールが見つかりません。")
    if err := hierarchy_error(_shim(g, m), mem):
        raise SettingsError(err)
    async with _lock_for("member",g.id,mem.id):
        try:
            if role in mem.roles:
                await mem.remove_roles(role, reason=f"認証取り消し by {m}(ダッシュボード)")
            ur = g.get_role(v["unverified_role"]) if v["unverified_role"] else None
            if _safe_auto(g,ur):
                await mem.add_roles(ur, reason="認証取り消し")
        except discord.HTTPException:
            raise SettingsError("ロールの操作に失敗しました。BOTの権限・ロール順位を確認してください。")
        _invalidate((g.id, mem.id))
        v["pending"][str(uid)] = int(time.time())
        store.save()
    await send_log(g, make_embed("↩️ 認証取り消し", f"{mem} (`{uid}`)\n実行者: {m} (ダッシュボード)", YELLOW))
    return "↩️ 認証を取り消しました。", _member_view(g, uid)


dash_bulk_last: dict = {}


async def act_verify_bulk(g, m, d):
    v = store.get(g.id)["verify"]
    role = g.get_role(v["role"]) if v["role"] else None
    if not role:
        raise SettingsError("認証が未設定です。(認証タブで認証ロールを選んでください)")
    now = time.time()
    if now - dash_bulk_last.get(g.id, 0) < 300:
        raise SettingsError("一括承認は5分に1回までです。しばらくしてからやり直してください。")
    dash_bulk_last[g.id] = now
    targets = [x for x in g.members if not x.bot and role not in x.roles and str(x.id) not in v["pending"]
               and not (v["unverified_role"] and any(r.id == v["unverified_role"] for r in x.roles))]
    cap, done, failed = 1500, 0, 0
    for x in targets[:cap]:
        try:
            if not await _bulk_grant(g, m, x, role):
                failed += 1
                continue
            done += 1
        except discord.HTTPException:
            failed += 1
    await send_log(g, make_embed("✅ 一括認証", f"{done}人に付与 / 失敗 {failed}人\n実行者: {m} (ダッシュボード)", GREEN))
    return f"✅ {done}人に認証ロールを付与しました(失敗 {failed}人)。" + (f" 対象が多いため先頭{cap}人までです。もう一度実行してください。" if len(targets) > cap else ""), None


async def act_welcome_bg_delete(g, m, d):
    store.get(g.id)["welcome"]["image"]["bg"] = False
    store.save()
    try:
        os.remove(welcome_bg_path(g.id))
    except OSError:
        pass
    return "✅ 背景画像を削除しました。(元のグラデーションに戻ります)"


dash_wtest_last: dict = {}


async def act_welcome_test(g, m, d):
    now = time.time()
    if now - dash_wtest_last.get(g.id, 0) < 10:
        raise SettingsError("テスト送信は10秒に1回までです。")
    dash_wtest_last[g.id] = now
    ok, why = await send_welcome(m, test=True)
    if not ok:
        raise SettingsError(why)
    ch = welcome_channel(g)
    return f"✅ テストを #{ch.name} に送信しました。" + (f" ⚠️ {why}" if why else "")


# ───────────────────────── ダッシュボード: 経済(/economyweb) ─────────────────────────

ECO_WEB_NUM = {"start_balance": (0, 10 ** 9, "初期所持金"), "debt_max": (0, 10 ** 9, "借金の上限"),
               "daily_amount": (0, 10 ** 9, "デイリーの基本報酬"), "daily_streak_bonus": (0, 10 ** 9, "連続ボーナス(1日あたり)"),
               "daily_streak_cap": (0, 3650, "ボーナスが増える最大日数"), "work_min": (0, 10 ** 9, "/work の最小報酬"),
               "work_max": (0, 10 ** 9, "/work の最大報酬"), "work_cooldown": (0, 604800, "/work の間隔(秒)"),
               "pay_fee": (0, 100, "送金手数料(%)"), "max_bet": (0, 10 ** 15, "1回の賭け金の上限"),
               "drop_rate": (0, 1000, "コインドロップの確率(‰)"), "drop_min": (0, 10 ** 9, "ドロップの最小額"),
               "drop_max": (0, 10 ** 9, "ドロップの最大額"), "drop_cooldown": (0, 86400, "ドロップの最短間隔(秒)")}  # 10 ** 15 = ECO_MAX(経済セクションで定義。ここではまだ参照できないため直値)


async def act_eco_save(g, m, d):
    c = eco.cfg(g.id)
    sym = str(d.get("symbol", c["symbol"]) or "").strip()[:10]
    name = str(d.get("name", c["name"]) or "").strip()[:10]
    if not sym or not name:
        raise SettingsError("通貨の記号と名前は1文字以上で入力してください")
    nums = {k: _num(d, k, lo, hi, label, c[k]) for k, (lo, hi, label) in ECO_WEB_NUM.items()}
    if nums["work_min"] > nums["work_max"]:
        raise SettingsError("/work の最小報酬が最大報酬を超えています")
    c.update(nums, symbol=sym, name=name, pay_enabled=bool(d.get("pay_enabled")),
             gamble_enabled=bool(d.get("gamble_enabled")), stock_enabled=bool(d.get("stock_enabled")),
             drop_enabled=bool(d.get("drop_enabled")), rank_include_stocks=bool(d.get("rank_include_stocks")),
             **{k: bool(d.get(k, c.get(k, True))) for k in ("eco_enabled", "market_enabled", "auction_enabled", "company_enabled")})
    if "eco_channel_mode" in d:
        mode = str(d["eco_channel_mode"])
        if mode not in ECO_CHANNEL_MODES:
            raise SettingsError("経済を使えるチャンネルの設定が正しくありません")
        chans = [str(_chan(g, x, label="チャンネル").id) for x in list(d.get("eco_channels") or [])[:100]]
        if mode == "allow" and not chans:
            raise SettingsError("「選んだチャンネルだけ」にするには、チャンネルを1つ以上選んでください")
        c["eco_channel_mode"], c["eco_channels"] = mode, list(dict.fromkeys(chans))
    eco.save()
    await send_log(g, make_embed("💰 経済の設定を変更", f"実行者: {m} (`{m.id}` / ダッシュボード)", GRAY))
    return "✅ 経済の設定を保存しました。"


async def dash_welcome_bg(request):
    g = await _dash_guild(request)
    if request.headers.get("X-Requested-With") != "azq-dashboard":
        raise web.HTTPForbidden()
    try:
        _dash_admin_member(request, g)
        data = await request.read()
        if not data:
            raise SettingsError("画像が空です。")
        await run_heavy(save_welcome_bg, g.id, data)
    except SettingsError as e:
        raise web.HTTPBadRequest(text=str(e))
    store.get(g.id)["welcome"]["image"]["bg"] = True
    store.save()
    return web.json_response({"ok": True, "msg": "✅ 背景画像を設定しました。"})


async def act_eco_search(g, m, d):
    """Web経済タブ: 所持金を操作するメンバーを検索(管理者のみ)"""
    q = str(d.get("q", "")).strip()[:100]
    if not q:
        raise SettingsError("名前かユーザーIDを入力してください。")
    if q.isdigit():
        found = [int(q)] if g.get_member(int(q)) else []
    else:
        ql = q.lower()
        found = [x.id for x in g.members if not x.bot and (ql in x.name.lower() or ql in x.display_name.lower()
                                                           or (x.global_name and ql in x.global_name.lower()))][:20]
    if not found:
        raise SettingsError("該当するメンバーが見つかりませんでした。")
    rows = []
    for u in found[:10]:
        rec = eco.peek(g.id, u)
        rows.append({"id": str(u), "name": _who(g, u), "bal": int(rec["bal"]), "debt": int(rec.get("debt", 0) or 0)})
    return f"{len(rows)}人見つかりました。", rows


async def act_eco_money(g, m, d):
    """Web経済タブ: 所持金の付与・減額・設定(/money plus|minus|set と同じ。ログに記録)"""
    uid = _wid(d.get("uid"))
    mem = g.get_member(uid) if uid else None
    if mem is None:
        raise SettingsError("メンバーが見つかりません。もう一度検索してください。")
    if mem.bot:
        raise SettingsError("BOTの所持金は操作できません。")
    mode = str(d.get("mode", ""))
    if mode not in ("plus", "minus", "set"):
        raise SettingsError("操作が正しくありません。")
    amount = _num(d, "amount", 0 if mode == "set" else 1, 10 ** 15, "金額")
    gid, uid = g.id, mem.id
    if mode == "plus":
        got = eco_change(gid, uid, amount)
        eco_tx(gid, uid, got, "付与(ダッシュボード)", m.id)
        await send_log(g, make_embed("💰 所持金の付与", f"{_who(g, uid)} に +{eco_fmt(gid, got)}\n実行者: {m} (ダッシュボード)", GREEN))
        msg = f"✅ {_who(g, uid)} に {eco_fmt(gid, got)} を付与しました。"
    elif mode == "minus":
        got = -eco_change(gid, uid, -amount)
        eco_tx(gid, uid, -got, "減額(ダッシュボード)", m.id)
        await send_log(g, make_embed("💰 所持金の減額", f"{_who(g, uid)} から -{eco_fmt(gid, got)}\n実行者: {m} (ダッシュボード)", YELLOW))
        msg = f"✅ {_who(g, uid)} から {eco_fmt(gid, got)} を減らしました。"
    else:
        delta = amount - eco.peek(gid, uid)["bal"]
        eco_change(gid, uid, delta)
        eco_tx(gid, uid, delta, "残高設定(ダッシュボード)", m.id)
        await send_log(g, make_embed("💰 残高の設定", f"{_who(g, uid)} を {eco_fmt(gid, amount)} に設定\n実行者: {m} (ダッシュボード)", GRAY))
        msg = f"✅ {_who(g, uid)} の所持金を {eco_fmt(gid, amount)} に設定しました。"
    rec = eco.peek(gid, uid)
    return msg + f"(現在 {eco_fmt(gid, rec['bal'])})", {"id": str(uid), "name": _who(g, uid), "bal": int(rec["bal"]), "debt": int(rec.get("debt", 0) or 0)}


DASH_ACTIONS = {"welcome_test": act_welcome_test, "welcome_bg_delete": act_welcome_bg_delete, "member_search": act_member_search, "warn_remove": act_warn_remove, "warn_clear": act_warn_clear,
                "verify_approve": act_verify_approve, "verify_revoke": act_verify_revoke, "verify_bulk": act_verify_bulk,
                "verify_save": act_verify_save, "verify_raid": act_verify_raid, "verify_clearips": act_verify_clearips,
                "ticket_save": act_ticket_save, "rp_save": act_rp_save, "rp_delete": act_rp_delete,
                "eco_save": act_eco_save, "eco_money_search": act_eco_search, "eco_money": act_eco_money}   # eco_me / eco_stock_* / eco_*ゲームは、定義後に下で登録する


async def dash_do(request):
    g = await _dash_guild(request, manage=False)
    if request.headers.get("X-Requested-With") != "azq-dashboard":
        raise web.HTTPForbidden()
    d = None
    try:
        d = await request.json()
        action = str(d.get("action"))
        fn = DASH_ACTIONS.get(action)
        if not fn:
            raise SettingsError("不明な操作です")
        m = request.get("dash_member")
        if action in WEB_ECO_ACTIONS:
            # 経済のセルフ操作(株の売買・ギャンブルなど)は、サーバーのメンバーならだれでも可(自分のアカウントに対してのみ)
            if m is None:
                raise web.HTTPForbidden()
            if action != "eco_me" and not eco.cfg(g.id).get("eco_enabled", True):
                raise SettingsError("このサーバーでは経済機能がオフになっています。")
        else:
            m = _dash_admin_member(request, g)
        if action in WEB_ECO_ACTIONS:
            _web_budget(g.id, m.id, action)
        res = await fn(g, m, d)
        msg, data = res if isinstance(res, tuple) else (res, None)
    except (SettingsError, SrvAdmError) as e:
        raise web.HTTPBadRequest(text=str(e))
    except (ValueError, TypeError, KeyError, AttributeError):
        log.exception("ダッシュボードの操作で想定外のエラー(入力が不正、または不具合): %s", (d.get("action") if isinstance(d, dict) else None))
        raise web.HTTPBadRequest(text="入力が正しくありません")
    except discord.HTTPException:
        log.exception("ダッシュボードの操作でDiscordのエラー")
        raise web.HTTPBadGateway(text="Discordとの通信に失敗しました。BOTの権限を確認してください。")
    snap = dash_snapshot(g) if (request.get("dash_member") and _can_manage(request["dash_member"])) else eco_view_snapshot(g)
    return web.json_response({"ok": True, "msg": msg, "snap": snap, "data": data})


# ───────────────────────── /web:サーバー管理ページ(/web/manage) ─────────────────────────
# ログインは既存のダッシュボードと共通(Discordでログイン)。操作できる範囲は、Discordの管理権限ではなく
# スラッシュコマンドと同じ「役職」で毎回判定する。(サーバーの管理者でなくても、役職があれば自分の権限の範囲で使える)

SRVADM_HTML = r'''<!doctype html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover"><meta name="color-scheme" content="dark light">
<title>サーバー管理 | AZQ BOT</title>
<style>
:root {
  --bg: #edf0ec;
  --text: #14201c;
  --accent: #0a6a58;
  --line: color-mix(in srgb, var(--text) 22%, var(--bg));
  --panel: color-mix(in srgb, var(--text) 5%, var(--bg));
  --mute: color-mix(in srgb, var(--text) 74%, var(--bg));
  --soft: color-mix(in srgb, var(--accent) 14%, var(--bg));
  --up: var(--accent);
  --down: var(--text);
  --gold: var(--accent);
  --mono: var(--font);
  --float: 0 1px 3px rgba(0, 0, 0, 0.2);
  --lift: 0 4px 8px rgba(0, 0, 0, 0.2);
  --font: "Hiragino Sans", "Yu Gothic UI", "Noto Sans JP", Meiryo, sans-serif;
}
* { box-sizing: border-box; }
body {
  margin: 0;
  padding-bottom: 24px;
  font: 14px/1.6 var(--font);
  color: var(--text);
  background: var(--bg);
}
a { text-decoration: underline; color: var(--accent); }
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
::selection { background: var(--soft); }
h1 { margin: 0 0 16px; font-size: 24px; font-weight: 700; }
h2 {
  display: flex;
  margin: 0 0 8px;
  font-size: 16px;
  font-weight: 700;
}
.hidden { display: none !important; }
.card {
  margin: 0 0 16px;
  padding: 16px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 4px;
}
.l {
  display: block;
  margin: 0 0 8px;
  font-size: 12px;
  font-weight: 700;
  color: var(--mute);
}
.hint { margin: 8px 0 0; font-size: 12px; color: var(--mute); }
footer {
  max-width: 1080px;
  margin: 24px auto 0;
  padding: 0 16px;
  font-size: 12px;
  color: var(--mute);
}
input, select, textarea {
  width: 100%;
  height: 40px;
  padding: 8px 16px;
  font: 14px var(--font);
  color: var(--text);
  background: var(--bg);
  border: 1px solid var(--text);
  border-radius: 4px;
  transition: background-color 150ms ease-out, opacity 150ms ease-out;
}
textarea { height: auto; min-height: 88px; resize: vertical; }
input:hover, select:hover, textarea:hover { background: var(--soft); }
input:focus, select:focus, textarea:focus { background: var(--bg); outline: 2px solid var(--accent); outline-offset: 0; }
input:disabled, select:disabled, textarea:disabled { opacity: 0.4; }
select {
  padding-right: 32px;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='8' viewBox='0 0 12 8'%3E%3Cpath d='M1 1.5l5 5 5-5' fill='none' stroke='%2314201c' stroke-width='2'/%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: right 12px center;
  appearance: none;
}
input[type=checkbox] {
  width: 16px;
  height: 16px;
  padding: 0;
  accent-color: var(--accent);
}
input[type=file] {
  height: auto;
  padding: 0;
  border: 0;
  background: none;
}
.btn, .b, .symbtn, .tf {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  height: 40px;
  padding: 0 16px;
  font: 700 14px var(--font);
  text-decoration: none;
  color: var(--accent);
  background: var(--bg);
  border: 1px solid var(--accent);
  border-radius: 4px;
  transition: background-color 150ms ease-out, opacity 150ms ease-out;
  cursor: pointer;
}
.btn:hover, .b:hover, .symbtn:hover, .tf:hover { background: var(--soft); }
.btn:active, .b:active, .symbtn:active, .tf:active { background: var(--line); }
.btn.buy, .btn.gold, .b.pri, .b.ok, .tf.on { color: var(--bg); background: var(--accent); }
.btn.buy:hover, .btn.gold:hover, .b.pri:hover, .b.ok:hover, .tf.on:hover { background: var(--text); }
.btn.sell, .btn.red, .b.ng { color: var(--text); border-color: var(--text); }
.btn.sub, .symbtn, .tf { height: 40px; padding: 0 16px; font-size: 12px; }
.btn:disabled, .b:disabled { opacity: 0.4; cursor: not-allowed; }
.btn.buy, .btn.sell { width: 100%; }
.msg {
  margin: 0 0 16px;
  padding: 8px 16px;
  font-size: 14px;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.msg.ok { color: var(--accent); border-color: var(--accent); }
.msg.ng, .msg.err { font-weight: 700; border-color: var(--text); }
.acts {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 16px 0 0;
}
.chip {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  height: 40px;
  padding: 0 16px;
  font-size: 12px;
  font-weight: 700;
  white-space: nowrap;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.who {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
  color: var(--mute);
}
code {
  padding: 0 8px;
  font-size: 12px;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.top {
  position: sticky;
  top: 0;
  z-index: 20;
  background: var(--bg);
  border-bottom: 1px solid var(--line);
  box-shadow: var(--float);
}
.bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  max-width: 1080px;
  margin: 0 auto;
  padding: 8px 24px;
}
.brand {
  display: flex;
  align-items: baseline;
  gap: 8px;
  white-space: nowrap;
}
.bn { font-size: 16px; font-weight: 700; }
.bs { font-size: 12px; color: var(--mute); }
.who { flex-wrap: wrap; justify-content: flex-end; min-width: 0; }
.who > span {
  overflow: hidden;
  max-width: 200px;
  padding: 8px 16px;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-weight: 700;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.who > span:empty { display: none; }
.shell {
  display: grid;
  grid-template-columns: 192px minmax(0, 1fr);
  gap: 32px;
  align-items: start;
  max-width: 1080px;
  margin: 0 auto;
  padding: 24px;
}
.shell:has(#tabs.hidden) { grid-template-columns: minmax(0, 784px); }
.side { position: sticky; top: 80px; }
.side:has(#tabs.hidden) { display: none; }
.tabs { display: flex; flex-direction: column; gap: 8px; }
.tabs button {
  width: 100%;
  height: 40px;
  padding: 0 16px;
  font: 700 14px var(--font);
  text-align: left;
  white-space: nowrap;
  color: var(--mute);
  background: none;
  border: 0;
  border-left: 2px solid transparent;
  transition: background-color 150ms ease-out;
  cursor: pointer;
}
.tabs button:hover { background: var(--soft); }
.tabs button[aria-selected=true], .tabs button.on { color: var(--accent); background: var(--soft); border-left-color: var(--accent); }
main { min-width: 0; max-width: 784px; }
.card h2 { margin: 0 0 8px; }
.desc { margin: 0 0 16px; font-size: 14px; color: var(--mute); }
.row { margin: 16px 0 0; }
.grid { display: grid; grid-template-columns: 1fr 1fr; gap: 0 16px; }
.check {
  display: flex;
  align-items: flex-start;
  gap: 16px;
  padding: 8px 0;
}
.check input {
  flex: none;
  position: relative;
  width: 40px;
  height: 24px;
  padding: 0;
  background: var(--bg);
  border: 1px solid var(--text);
  border-radius: 4px;
  appearance: none;
}
.check input::after {
  content: "";
  position: absolute;
  top: 4px;
  left: 4px;
  width: 16px;
  height: 16px;
  background: var(--text);
  border-radius: 4px;
}
.check input:checked { background: var(--accent); border-color: var(--accent); }
.check input:checked::after { left: 20px; background: var(--bg); }
.check small { display: block; font-size: 12px; color: var(--mute); }
.chips {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  margin: 0 0 8px;
}
.chip { background: var(--bg); transition: background-color 150ms ease-out; cursor: pointer; }
.chip:hover { background: var(--soft); }
.savebar {
  position: fixed;
  left: 0;
  right: 0;
  bottom: 0;
  z-index: 20;
  padding: 0 16px 16px;
  pointer-events: none;
}
.savebar .bar2 {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  max-width: 784px;
  margin: 0 auto;
  padding: 8px 8px 8px 16px;
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 4px;
  box-shadow: var(--float);
  pointer-events: auto;
}
.savebar:has(#saveBtn.hidden):has(#status:empty) { display: none; }
#status { min-width: 0; font-size: 14px; }
#status.err { font-weight: 700; }
#status.ok, #status.dirty { color: var(--accent); }
#status a { margin: 0 8px; }
.srv-list { display: grid; grid-template-columns: repeat(auto-fill, minmax(232px, 1fr)); gap: 16px; }
.srv {
  display: flex;
  align-items: center;
  gap: 16px;
  width: 100%;
  padding: 16px;
  font: 700 16px var(--font);
  text-align: left;
  color: var(--text);
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 4px;
  transition: background-color 150ms ease-out, box-shadow 150ms ease-out;
  cursor: pointer;
}
.srv:hover { background: var(--soft); box-shadow: var(--lift); }
.srv span {
  overflow: hidden;
  min-width: 0;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.srv img, .srv i {
  display: grid;
  place-items: center;
  flex: none;
  width: 40px;
  height: 40px;
  font-style: normal;
  font-weight: 700;
  color: var(--bg);
  background: var(--accent);
  border-radius: 4px;
}
details {
  margin: 0 0 16px;
  padding: 0 16px;
  background: var(--panel);
  border: 1px solid var(--line);
  border-radius: 4px;
}
summary {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  padding: 16px 0;
  font-weight: 700;
  list-style: none;
  cursor: pointer;
}
summary::-webkit-details-marker { display: none; }
summary::after { content: "+"; font-weight: 700; color: var(--accent); }
details[open] > summary::after { content: "-"; }
details > *:last-child { margin-bottom: 16px; }
.rr {
  display: grid;
  grid-template-columns: 1fr 1fr auto;
  gap: 8px;
  margin: 8px 0;
}
.rr2 {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  margin: 0;
  padding: 8px 0;
  border-top: 1px solid var(--line);
}
.rr2:first-of-type { border-top: 0; }
.rr2 span { min-width: 0; overflow-wrap: anywhere; }
.acts input[type=text] { flex: 1 1 232px; width: auto; }
@media (max-width: 860px) {
  .shell { grid-template-columns: minmax(0, 1fr); gap: 16px; padding: 16px; }
  .side {
    position: sticky;
    top: 56px;
    z-index: 15;
    margin: 0 -16px;
    padding: 8px 16px;
    background: var(--bg);
    border-bottom: 1px solid var(--line);
  }
  .tabs { flex-direction: row; overflow-x: auto; }
  .tabs button {
    flex: none;
    width: auto;
    border-left: 0;
    border-bottom: 2px solid transparent;
  }
  .tabs button[aria-selected=true], .tabs button.on { border-bottom-color: var(--accent); }
  .bs { display: none; }
  .who > span { display: none; }
}
@media (max-width: 600px) {
  .grid { grid-template-columns: 1fr; }
  .rr { grid-template-columns: 1fr 1fr; }
  .rr button { grid-column: span 2; }
}
.mut { font-size: 12px; color: var(--mute); }
.tag {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 8px;
  font-size: 12px;
  font-weight: 700;
  border: 1px solid var(--line);
  border-radius: 4px;
}
.tag.ok { color: var(--accent); border-color: var(--accent); }
.tag.ng { color: var(--bg); background: var(--text); border-color: var(--text); }
.tag.wa { border-color: var(--text); }
form .wide { grid-column: 1 / -1; }
.qa { margin: 8px 0; }
.qa .q { margin-bottom: 8px; font-size: 12px; color: var(--mute); }
.qa .a {
  padding: 8px 16px;
  font-size: 14px;
  white-space: pre-wrap;
  word-break: break-word;
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 4px;
}
.mp {
  position: relative;
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}
.mp .mq { flex: 1 1 152px; width: auto; }
.mr {
  display: flex;
  flex: 1 0 100%;
  flex-wrap: wrap;
  gap: 8px;
}
.mr button {
  height: 40px;
  padding: 0 16px;
  font: 700 12px var(--font);
  color: var(--text);
  background: var(--bg);
  border: 1px solid var(--line);
  border-radius: 4px;
  transition: background-color 150ms ease-out;
  cursor: pointer;
}
.mr button:hover { background: var(--soft); }
.empty { padding: 8px 0; font-size: 14px; color: var(--mute); }
.log {
  padding: 8px 0;
  font-size: 14px;
  word-break: break-word;
  border-bottom: 1px solid var(--line);
}
.log:last-child { border-bottom: 0; }
.plus { font-weight: 700; color: var(--accent); }
.minus { font-weight: 700; }
.lock {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 0;
  font-size: 12px;
  color: var(--mute);
}
</style>
</head>
<body>
<header class="top"><div class="bar"><div class="brand"><span class="bn">AZQ BOT</span><span class="bs">サーバー管理</span></div>
<div class="who"><select id="gsel" aria-label="サーバー" style="width:auto;max-width:46vw"></select><span id="who"></span><a class="btn sub" href="/">設定ダッシュボード</a><a href="#" id="logout" class="btn sub">ログアウト</a></div></div></header>
<div class="shell">
<aside class="side"><nav class="tabs" id="tabs" aria-label="項目"></nav></aside>
<main id="main"><div class="empty">読み込み中…</div></main>
</div>
<div id="toast"></div>
<script>
const H = {'Content-Type': 'application/json', 'X-Requested-With': 'azq-dashboard'};
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmt = t => t ? new Date(t * 1000).toLocaleString('ja-JP', {month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit'}) : '';
let S = null, GID = null, TAB = 'home', PER = 'week', busy = false;
const TABS = [['home', '概要'], ['apply', '参加申請'], ['staff', 'スタッフ応募'], ['roles', 'ロール'], ['points', 'ポイント'], ['level', 'レベル'], ['logs', '履歴・ログ'], ['admin', '役職・権限']];

function toast(msg, err) {
  const t = $('#toast');
  t.textContent = msg; t.className = err ? 'err' : ''; t.style.display = 'block';
  clearTimeout(toast.h); toast.h = setTimeout(() => t.style.display = 'none', err ? 7000 : 4000);
}
async function api(url, opt) {
  const r = await fetch(url, opt);
  if (r.status === 401) { location.href = '/login' + (GID ? '?g=' + GID : ''); throw new Error('ログインが必要です'); }
  if (!r.ok) throw new Error((await r.text()) || (r.status === 403 ? 'この操作の権限がありません。' : 'エラーが発生しました (' + r.status + ')'));
  return r.json();
}
async function load() {
  S = await api(`/api/guild/${GID}/manage`);
  render();
}
async function act(action, data) {
  if (busy) return;
  busy = true; document.body.style.cursor = 'wait';
  try {
    const r = await api(`/api/guild/${GID}/manage`, {method: 'POST', headers: H, body: JSON.stringify({action, ...data})});
    S = r.snap; render(); toast(r.msg);
  } catch (e) { toast(e.message, true); }
  finally { busy = false; document.body.style.cursor = ''; }
}

const sel = (name, list, cur, blank) => `<select name="${name}">${blank !== undefined ? `<option value="">${esc(blank)}</option>` : ''}${list.map(x => `<option value="${esc(x.id)}"${String(x.id) === String(cur) ? ' selected' : ''}>${esc(x.name)}</option>`).join('')}</select>`;
const field = (label, inner, cls) => `<label class="${cls || ''}">${esc(label)}${inner}</label>`;
const num = (name, v, ph) => `<input type="number" name="${name}" value="${esc(v ?? '')}" placeholder="${esc(ph || '')}">`;
const mp = (name = 'member') => `<div class="mp"><input type="hidden" name="${name}"><input class="mq" placeholder="名前またはIDで検索"><button type="button" class="b" data-search>検索</button><div class="mr"></div></div>`;
const form = (act, body, btn, cls) => `<form data-act="${act}" class="${cls || ''}">${body}<div class="wide"><button class="b pri">${esc(btn || '実行')}</button></div></form>`;
const rankOpts = (blank) => Object.entries(S.rank_names).sort((a, b) => b[0] - a[0]).map(([k, v]) => ({id: k, name: v + '以上'}));
const empty = t => `<div class="empty">${esc(t)}</div>`;
const lock = (k, inner) => S.can[k] ? inner : `<div class="lock">この操作は「${esc(S.rank_names[S.perms.find(p => p.key === k).need])}」以上の役職が必要です。</div>`;

function appCard(kind, a) {
  const btn = a.can
    ? `<button class="b ok" data-do="review" data-args='${esc(JSON.stringify({kind, id: a.id, approve: true}))}' data-confirm="承認して、ロールを付与します。よろしいですか?">承認</button>
       <button class="b ng" data-do="review" data-prompt="却下の理由(申請者にDMで伝わります・空でも可)" data-args='${esc(JSON.stringify({kind, id: a.id, approve: false}))}'>却下</button>`
    : `<span class="mut">審査には「${esc(a.need)}」以上の役職が必要です(自分の申請は審査できません)</span>`;
  return `<div class="card"><div class="row"><b>#${a.id}</b><span>${esc(a.name)}</span>${a.pos ? `<span class="tag">${esc(a.pos)}</span>` : ''}<span class="mut">${fmt(a.t)}</span></div>
    ${a.ans.map(([q, x]) => `<div class="qa"><div class="q">${esc(q)}</div><div class="a">${esc(x || '(未入力)')}</div></div>`).join('')}
    <div class="row" style="margin-top:8px">${btn}</div></div>`;
}
function histTable(list) {
  if (!list.length) return empty('履歴はありません。');
  return `<table><tr><th>#</th><th>申請者</th><th>結果</th><th>審査</th><th>日時</th></tr>${list.map(a =>
    `<tr><td>${a.id}</td><td>${esc(a.name)}${a.pos ? ` <span class="tag">${esc(a.pos)}</span>` : ''}</td><td><span class="tag ${a.st === 'approved' ? 'ok' : 'ng'}">${a.st === 'approved' ? '承認' : '却下'}</span>${a.why ? `<div class="mut">${esc(a.why)}</div>` : ''}</td><td>${esc(a.by || '')}</td><td>${fmt(a.rt || a.t)}</td></tr>`).join('')}</table>`;
}
const qForm = (kind, qs) => lock('rank_manage', `<form data-act="questions"><input type="hidden" name="kind" value="${kind}"><label class="wide">質問(1行に1つ・最大5つ・各45文字まで)<textarea name="questions">${esc(qs.join('\n'))}</textarea></label><div class="wide"><button class="b">質問を保存</button></div></form>`);

const VIEWS = {
  home() {
    const pj = S.apply.pending.filter(a => a.can).length, ps = S.staff.pending.filter(a => a.can).length;
    return `<div class="card"><h2>${esc(S.gname)}</h2><div class="row"><span>あなた: <b>${esc(S.me.name)}</b></span><span class="tag">${esc(S.me.rank_name)}</span></div>
      <div class="row" style="margin-top:8px"><span>審査待ちの参加申請: <b>${pj}</b>件</span><span>スタッフ応募: <b>${ps}</b>件</span></div></div>
      <div class="card"><h2>あなたができる操作</h2><table>${S.perms.map(p => `<tr><td>${esc(p.desc)}</td><td>${S.can[p.key] ? '<span class="tag ok">できる</span>' : `<span class="tag">${esc(S.rank_names[p.need])}以上</span>`}</td></tr>`).join('')}</table></div>`;
  },
  apply() {
    const a = S.apply;
    return `<div class="card"><h2>審査待ち (${a.pending.length})</h2>${a.pending.length ? '' : empty('審査待ちの申請はありません。')}</div>${a.pending.map(x => appCard('j', x)).join('')}
      <div class="card"><h2>設定 ${a.enabled ? '<span class="tag ok">受付中</span>' : '<span class="tag">停止中</span>'}</h2>${lock('rank_manage', `
        ${form('apply_setup', field('申請ボタンを置くチャンネル', sel('panel_channel', S.channels, a.panel_channel, '選択')) + field('審査チャンネル(スタッフ専用に)', sel('review_channel', S.channels, a.review_channel, '選択')) + field('承認時に付与するロール', sel('role', S.roles, a.role, '選択')) + field('却下後の再申請まで(時間)', num('cooldown_hours', a.cooldown)), a.enabled ? 'パネルを再設置して更新' : '有効化してパネルを設置')}
        ${a.enabled ? `<div class="row" style="margin-top:10px"><button class="b ng" data-do="apply_disable" data-confirm="参加申請を停止し、パネルを削除します。">受付を停止</button></div>` : ''}
        <h3>質問</h3>${qForm('j', a.questions)}`)}</div>
      <div class="card"><h2>履歴</h2>${histTable(a.history)}</div>`;
  },
  staff() {
    const a = S.staff;
    return `<div class="card"><h2>審査待ち (${a.pending.length})</h2>${a.pending.length ? '' : empty('審査待ちの応募はありません。')}</div>${a.pending.map(x => appCard('s', x)).join('')}
      <div class="card"><h2>設定 ${a.enabled ? '<span class="tag ok">募集中</span>' : '<span class="tag">停止中</span>'}</h2>${lock('rank_manage', `
        ${form('staff_setup', field('応募メニューを置くチャンネル', sel('panel_channel', S.channels, a.panel_channel, '選択')) + field('審査チャンネル(幹部以上専用に)', sel('review_channel', S.channels, a.review_channel, '選択')) + field('不合格後の再応募まで(時間)', num('cooldown_hours', a.cooldown)), a.enabled ? 'パネルを再設置して更新' : '有効化してパネルを設置')}
        ${a.enabled ? `<div class="row" style="margin-top:10px"><button class="b ng" data-do="staff_disable" data-confirm="スタッフ応募を停止し、パネルを削除します。">募集を停止</button></div>` : ''}
        <h3>募集する役職と、合格時に付与するロール</h3>
        ${a.positions.map(p => `<form data-act="staff_position" style="margin-bottom:6px"><input type="hidden" name="key" value="${esc(p.key)}">
          ${field('表示名', `<input name="label" value="${esc(p.label)}" maxlength="40">`)}${field('付与ロール', sel('role', S.roles, p.role, p.role ? '(変更しない)' : '未設定'))}
          ${field('受付', `<select name="enabled"><option value="1"${p.enabled ? ' selected' : ''}>受付する</option><option value="0"${p.enabled ? '' : ' selected'}>停止</option></select>`)}
          <div><button class="b">保存</button> <span class="mut">役職ランク: ${esc(p.rank_name)}</span></div></form>`).join('')}
        <h3>質問</h3>${qForm('s', a.questions)}`)}</div>
      <div class="card"><h2>履歴</h2>${histTable(a.history)}</div>`;
  },
  roles() {
    const slotOpts = S.slots.map(s => ({id: s.name, name: s.name}));
    return `<div class="card"><h2>登録ロール</h2>${S.slots.length ? `<table>${S.slots.map(s => `<tr><td><b>${esc(s.name)}</b></td><td>${esc(s.role_name)}</td><td>${S.can.rank_manage ? `<button class="b" data-do="role_unset" data-args='${esc(JSON.stringify({name: s.name}))}' data-confirm="登録から外します。(Discord上のロールは消えません)">外す</button>` : ''}</td></tr>`).join('')}</table>` : empty('登録されたロールはありません。')}
      ${lock('rank_manage', form('role_set', field('登録名(メンバー・情報提供者 など)', '<input name="name" maxlength="20">') + field('ロール', sel('role', S.roles, '', '選択')), '登録'))}</div>
      <div class="card"><h2>ロールの付与・剥奪</h2>${lock('role_grant', S.slots.length ? `<form data-act="role_grant">${field('メンバー', mp())}${field('ロール', sel('name', slotOpts))}${field('自動で外すまでの日数(空=外さない)', num('days', ''))}
        <div class="wide row"><button class="b pri">付与</button><button class="b ng" type="button" data-form-act="role_revoke">剥奪</button></div></form>` : empty('先にロールを登録してください。'))}
        ${S.temp_roles && S.temp_roles.length ? `<h3>期限つきの付与</h3><table>${S.temp_roles.map(t => `<tr><td>${esc(t.name)}</td><td>${esc(t.role)}</td><td>${fmt(t.exp)} まで</td></tr>`).join('')}</table>` : ''}</div>
      <div class="card"><h2>地域(都道府県)ロール</h2><div class="mut">地方 ${S.region.regions}/8・都道府県 ${S.region.prefs}/47 を登録済み ${S.region.panel ? '/ パネル設置済み' : '/ パネル未設置'}</div>
        ${lock('rank_manage', `<div class="row" style="margin:8px 0"><button class="b" data-do="region_create" data-args='{"include_prefectures":true}' data-confirm="地方8個・都道府県47個のロールを作成します(同名があれば再利用)。数十秒かかります。">ロールを作成</button></div>
        ${form('region_panel', field('選択パネルを置くチャンネル', sel('channel', S.channels, S.region.panel, '選択')), 'パネルを設置')}
        ${form('region_set_role', field('地方・都道府県', sel('name', S.region.names.map(n => ({id: n, name: n})))) + field('ロール', sel('role', S.roles, '', '選択')), '既存のロールを登録')}`)}</div>
      ${S.role_hist ? `<div class="card"><h2>ロール変更履歴</h2>${S.role_hist.length ? S.role_hist.map(h => `<div class="log"><span class="mut">${fmt(h.t)}</span> <b>${esc(h.name)}</b> ${h.add.map(x => `<span class="plus">+ ${esc(x)}</span>`).join(' ')} ${h.rem.map(x => `<span class="minus">− ${esc(x)}</span>`).join(' ')} <span class="mut">実行: ${esc(h.by)}${h.why ? ' / ' + esc(h.why) : ''}</span></div>`).join('') : empty('履歴はありません。')}</div>` : ''}`;
  },
  points() {
    const p = S.points, c = p.cfg;
    const per = [['week', '週間'], ['month', '月間'], ['total', '累計(貢献度)']];
    const rows = p.top[PER];
    return `<div class="card"><h2>ランキング</h2><div class="row">${per.map(([k, n]) => `<button class="b${PER === k ? ' pri' : ''}" data-per="${k}">${n}</button>`).join('')}
        <span class="mut">あなた: 今週 ${p.mine.week}pt / 今月 ${p.mine.month}pt / 累計 ${p.mine.total}pt</span></div>
      ${rows.length ? `<table>${rows.map((r, i) => `<tr><td><span class="rank-n${i < 3 ? ' t' + (i + 1) : ''}">${i + 1}</span></td><td>${esc(r.name)}</td><td><b>${r.pts.toLocaleString()}</b> pt</td></tr>`).join('')}</table>` : empty('まだポイントがありません。')}</div>
      <div class="card"><h2>ポイントの付与</h2>${lock('points_add', form('points_add', field('メンバー', mp()) + field('ポイント', num('amount', '', '1〜' + c.max_award)) + field('カテゴリ', sel('cat', p.cats)) + field('理由(必須)', '<input name="reason" maxlength="100">'), '付与'))}</div>
      <div class="card"><h2>ポイントの減算</h2>${lock('points_remove', form('points_remove', field('メンバー', mp()) + field('ポイント', num('amount', '')) + field('理由(必須)', '<input name="reason" maxlength="100">'), '減算'))}</div>
      <div class="card"><h2>履歴</h2>${p.log.length ? `<table><tr><th>#</th><th>日時</th><th>対象</th><th>増減</th><th>内容</th><th></th></tr>${p.log.map(e => `<tr><td>${e.id}</td><td>${fmt(e.t)}</td><td>${esc(e.name)}</td><td><b class="${e.d > 0 ? 'plus' : 'minus'}">${e.d > 0 ? '+' : ''}${e.d}</b></td><td>${esc(e.cat)} ${esc(e.why)}<div class="mut">${esc(e.by)}</div></td><td>${e.x ? '<span class="tag">取消済</span>' : (S.can.points_undo && e.cat !== '取消' ? `<button class="b" data-do="points_undo" data-args='${esc(JSON.stringify({id: e.id}))}' data-confirm="この履歴を取り消します。">取消</button>` : '')}</td></tr>`).join('')}</table>` : empty('履歴はありません。')}</div>
      <div class="card"><h2>月間MVP</h2>${p.mvp_hist.length ? p.mvp_hist.map(h => `<div class="log">${esc(h.ym)}: <b>${esc(h.name)}</b> ${h.pts.toLocaleString()}pt</div>`).join('') : empty('まだ発表されていません。')}
        ${lock('mvp', form('mvp', field('対象月(空=先月・例 2026-09)', '<input name="month" placeholder="2026-09">') + field('発表先(空=設定済み)', sel('channel', S.channels, '', '設定済みのチャンネル')), '発表する'))}</div>
      ${lock('rank_manage', `<div class="card"><h2>ポイントの設定</h2><form data-act="points_config">
        ${field('1回の付与上限', num('max_award', c.max_award))}${field('スタッフ1人の1日の付与上限', num('staff_daily_budget', c.staff_daily_budget))}${field('1人が1日に受け取れる上限', num('user_daily_cap', c.user_daily_cap))}${field('高額アラートのしきい値', num('alert_threshold', c.alert_threshold))}
        ${field('自動付与:1回(0で停止)', num('auto_points', c.auto_points))}${field('自動付与:最低文字数', num('auto_min_len', c.auto_min_len))}${field('自動付与:間隔(秒)', num('auto_cooldown', c.auto_cooldown))}${field('自動付与:1日の上限', num('auto_daily_cap', c.auto_daily_cap))}${field('自動付与:参加から(日)', num('min_member_days', c.min_member_days))}
        ${field('自動付与の対象に追加', sel('auto_channel_add', S.channels, '', '(なし)'))}${field('自動付与の対象から外す', sel('auto_channel_remove', S.channels.filter(x => p.auto_channels.includes(x.id)), '', '(なし)'))}
        ${field('MVP発表チャンネル', sel('mvp_channel', S.channels, p.mvp_channel, '(変更しない)'))}${field('MVPロール', sel('mvp_role', S.roles, p.mvp_role, '(変更しない)'))}
        ${field('毎月1日に自動発表', `<select name="mvp_auto"><option value="1"${c.mvp_auto ? ' selected' : ''}>ON</option><option value="0"${c.mvp_auto ? '' : ' selected'}>OFF</option></select>`)}
        <div class="wide"><button class="b pri">保存</button></div></form></div>`)}`;
  },
  level() {
    const L = S.level, c = L.cfg;
    const onoff = (name, v) => `<select name="${name}"><option value="1"${v ? ' selected' : ''}>ON</option><option value="0"${v ? '' : ' selected'}>OFF</option></select>`;
    const rows = L.top;
    return `<div class="card"><h2>レベル設定 ${c.enabled ? '<span class="tag ok">XP獲得 ON</span>' : '<span class="tag ng">XP獲得 OFF</span>'}</h2>
      <div class="desc">XPはサーバー全体(すべてのチャンネル)で数えます。テキストは「1回の獲得XP」の範囲からランダムに、VCは滞在1分ごとに「VC 1分あたり」の範囲からランダムに入ります。最小と最大を同じ数にすると、固定のXPになります。</div>
      ${lock('rank_manage', `<form data-act="level_config">
        ${field('XPの獲得(テキスト・VC全体)', onoff('enabled', c.enabled))}${field('レベルアップの通知', onoff('announce', c.announce))}
        ${field('1回の獲得XP(最小)', num('xp_min', c.xp_min))}${field('1回の獲得XP(最大)', num('xp_max', c.xp_max))}
        ${field('XP獲得の間隔(秒)', num('cooldown', c.cooldown))}
        ${field('VCでのXP獲得', onoff('vc_enabled', c.vc_enabled))}
        ${field('VC 1分あたりの獲得XP(最小)', num('vc_xp_min', c.vc_xp_min))}${field('VC 1分あたりの獲得XP(最大)', num('vc_xp_max', c.vc_xp_max))}
        ${field('VCに2人以上いるときだけXPを付ける', onoff('vc_need_others', c.vc_need_others))}
        ${field('通知先のチャンネル(空=発言したチャンネル)', sel('channel', S.channels, L.channel, '発言したチャンネル'))}
        ${field('通知のコピー先(空=コピーしない)', sel('copy_channel', S.channels, L.copy_channel, 'コピーしない'))}
        ${field('通知をコピー先のみに出す', onoff('copy_only', c.copy_only))}
        <label class="wide">通知文({user} {level} {server} が使えます)<textarea name="message" maxlength="300">${esc(c.message)}</textarea></label>
        <div class="wide"><button class="b pri">保存</button></div></form>`)}</div>
      <div class="card"><h2>XPランキング(上位10)</h2>${rows.length ? `<table><tr><th>#</th><th>名前</th><th>レベル</th><th>XP</th><th>発言数</th><th>VC滞在</th></tr>${rows.map((r, i) => `<tr><td><span class="rank-n${i < 3 ? ' t' + (i + 1) : ''}">${i + 1}</span></td><td>${esc(r.name)}</td><td><b>${r.lv}</b></td><td>${r.xp.toLocaleString()}</td><td>${r.msg.toLocaleString()}</td><td>${r.vc.toLocaleString()}分</td></tr>`).join('')}</table>` : empty('まだXPのデータがありません。')}</div>`;
  },
  logs() {
    if (!S.audit) return `<div class="card">${empty('履歴・ログの閲覧には「' + S.rank_names[S.perms.find(p => p.key === 'audit_view').need] + '」以上の役職が必要です。')}</div>`;
    return `<div class="card"><h2>管理ログ(直近100件)</h2>${S.audit.length ? S.audit.map(x => `<div class="log"><span class="mut">${fmt(x.t)}</span> <b>${esc(x.title)}</b> ${esc(x.text)}</div>`).join('') : empty('ログはありません。')}</div>
      <div class="card"><h2>チケット対応履歴</h2>${S.tickets.length ? S.tickets.map(x => `<div class="log"><b>#${String(x.n).padStart(4, '0')}</b> ${esc(x.owner)}${x.claimed ? ' / 担当 ' + esc(x.claimed) : ''} — ${esc(x.subject)} <span class="mut">${fmt(x.closed)} クローズ(${esc(x.by)})${x.why ? ' ' + esc(x.why) : ''}</span></div>`).join('') : empty('履歴はありません。')}</div>`;
  },
  admin() {
    const ranks = [5, 4, 3, 2, 1];
    return `<div class="card"><h2>役職とDiscordロールの対応</h2><div class="mut" style="margin-bottom:8px">サーバーオーナーとDiscordの管理者権限を持つ人は、常に管理者として扱われます。</div>
      ${lock('rank_manage', ranks.map(r => form('rank_set', `<input type="hidden" name="rank" value="${r}">` + field(S.rank_names[r], sel('role', S.roles, S.ranks[r], '未設定')), '保存')).join(''))}</div>
      <div class="card"><h2>ようこそメッセージの形式</h2><div class="mut" style="margin-bottom:8px">チャンネルや画像の設定は、設定ダッシュボードで行います。</div>
      ${lock('rank_manage', form('welcome_style', field('形式', sel('style', [{id: 'join', name: '参加通知カード(既定)'}, {id: 'classic', name: 'カスタムメッセージ(埋め込み)'}], S.welcome.style)) + `<label class="wide">カスタムの文章({user} {server} {count} が使えます)<textarea name="message" maxlength="500">${esc(S.welcome.message)}</textarea></label>`, '保存'))}</div>
      <div class="card"><h2>機能ごとの必要役職</h2><table>${S.perms.map(p => `<tr><td>${esc(p.desc)}${p.changed ? ' <span class="tag wa">変更済み</span>' : ''}</td><td>${p.fixed || !S.can.rank_manage ? `<span class="tag">${esc(S.rank_names[p.need])}以上</span>` : `<form data-act="perm_set" style="display:flex;gap:6px"><input type="hidden" name="key" value="${esc(p.key)}">${sel('rank', rankOpts(), p.need)}<button class="b">変更</button></form>`}</td></tr>`).join('')}</table></div>`;
  },
};

function render() {
  if (!S) return;
  $('#who').textContent = `${S.me.name}(${S.me.rank_name})`;
  $('#tabs').innerHTML = TABS.map(([k, n]) => `<button data-tab="${k}" class="${k === TAB ? 'on' : ''}">${n}</button>`).join('');
  $('#main').innerHTML = VIEWS[TAB]();
}

function collect(f) {
  const o = {};
  for (const [k, v] of new FormData(f)) o[k] = v;
  return o;
}
document.addEventListener('submit', e => {
  const f = e.target.closest('form[data-act]');
  if (!f) return;
  e.preventDefault();
  act(f.dataset.act, collect(f));
});
document.addEventListener('click', async e => {
  const t = e.target.closest('button,a');
  if (!t) return;
  if (t.dataset.tab) { TAB = t.dataset.tab; render(); window.scrollTo(0, 0); }
  else if (t.dataset.per) { PER = t.dataset.per; render(); }
  else if (t.dataset.do) {
    if (t.dataset.confirm && !confirm(t.dataset.confirm)) return;
    const data = t.dataset.args ? JSON.parse(t.dataset.args) : {};
    if (t.dataset.prompt) { const r = prompt(t.dataset.prompt, ''); if (r === null) return; data.reason = r; }
    act(t.dataset.do, data);
  }
  else if (t.dataset.formAct) { const f = t.closest('form'); if (confirm('剥奪します。よろしいですか?')) act(t.dataset.formAct, collect(f)); }
  else if ('search' in t.dataset) {
    const box = t.closest('.mp'), q = box.querySelector('.mq').value.trim();
    if (!q) return;
    try {
      const list = await api(`/api/guild/${GID}/manage/members?q=${encodeURIComponent(q)}`);
      box.querySelector('.mr').innerHTML = list.length ? list.map(x => `<button type="button" data-pick="${esc(x.id)}" data-label="${esc(x.name)}">${esc(x.name)} · ${esc(x.rank)}</button>`).join('') : '<span class="mut">見つかりません</span>';
    } catch (err) { toast(err.message, true); }
  }
  else if (t.dataset.pick) {
    const box = t.closest('.mp');
    box.querySelector('input[type=hidden]').value = t.dataset.pick;
    box.querySelector('.mq').value = t.dataset.label;
    box.querySelector('.mr').innerHTML = `<span class="tag ok">選択: ${esc(t.dataset.label)}</span>`;
  }
  else if (t.id === 'logout') {
    e.preventDefault();
    try { await fetch('/api/logout', {method: 'POST', headers: H}); } catch (_) {}
    location.href = '/bye';
  }
});
document.addEventListener('keydown', e => {
  if (e.key === 'Enter' && e.target.classList.contains('mq')) { e.preventDefault(); e.target.closest('.mp').querySelector('[data-search]').click(); }
});
$('#gsel').addEventListener('change', async e => { GID = e.target.value; history.replaceState(null, '', '?g=' + GID); try { await load(); } catch (err) { toast(err.message, true); } });

(async () => {
  try {
    const me = await api('/api/manage/guilds');
    if (!me.user) { location.href = '/login'; return; }
    if (!me.guilds.length) { $('#main').innerHTML = '<div class="card">役職を持っているサーバーがありません。管理者に、役職ロールの付与を依頼してください。</div>'; return; }
    const want = new URLSearchParams(location.search).get('g');
    GID = (me.guilds.find(g => g.id === want) || me.guilds[0]).id;
    $('#gsel').innerHTML = me.guilds.map(g => `<option value="${esc(g.id)}"${g.id === GID ? ' selected' : ''}>${esc(g.name)}</option>`).join('');
    await load();
  } catch (err) { $('#main').innerHTML = `<div class="card">${esc(err.message)}</div>`; }
})();
</script>
</body>
</html>'''


async def _srvadm_guild(request):
    """ログイン中のユーザーが、このサーバーで役職(一般スタッフ以上)を持っているかを毎回確認する"""
    sess = _dash_session(request)
    if not sess:
        raise web.HTTPUnauthorized()
    try:
        gid = int(request.match_info["gid"])
        uid = int(sess["user"]["id"])
    except (ValueError, KeyError):
        raise web.HTTPNotFound()
    guild = bot.get_guild(gid)
    m = await _dash_member(guild, uid) if guild else None
    if not m or rank_of(m) < 1:
        raise web.HTTPForbidden()
    return guild, m


def _wid(v) -> Optional[int]:
    v = str(v or "").strip()
    return int(v) if v.isdigit() and len(v) <= 20 else None


def _wint(d: dict, key: str, lo: int, hi: int, label: str, optional: bool = False) -> Optional[int]:
    v = d.get(key)
    if v is None or str(v).strip() == "":
        if optional:
            return None
        raise SrvAdmError(f"{label}を入力してください。")
    try:
        n = int(str(v).strip())
    except ValueError:
        raise SrvAdmError(f"{label}は数字で入力してください。")
    if not lo <= n <= hi:
        raise SrvAdmError(f"{label}は {lo}〜{hi} の範囲で入力してください。")
    return n


def _wbool(d: dict, key: str) -> Optional[bool]:
    v = d.get(key)
    if v in (None, ""):
        return None
    return v in (True, 1, "1", "true", "on")


def _wchannel(g: discord.Guild, d: dict, key: str, required: bool = True):
    ch = g.get_channel(_wid(d.get(key)) or 0)
    if not isinstance(ch, discord.TextChannel):
        if required:
            raise SrvAdmError("チャンネルを選んでください。")
        return None
    return ch


def _wrole(g: discord.Guild, d: dict, key: str, required: bool = True):
    r = g.get_role(_wid(d.get(key)) or 0)
    if r is None and required:
        raise SrvAdmError("ロールを選んでください。")
    return r


async def _wmember(g: discord.Guild, d: dict, key: str = "member") -> discord.Member:
    uid = _wid(d.get(key))
    m = (g.get_member(uid) or await _dash_member(g, uid)) if uid else None
    if not m:
        raise SrvAdmError("メンバーが見つかりません。検索して候補から選んでください。")
    return m


async def wa_review(g, m, d):
    kind = d.get("kind")
    if kind not in SEC:
        raise SrvAdmError("種類が正しくありません。")
    return await process_app(g, m, kind, _wint(d, "id", 1, 10 ** 9, "申請番号"), bool(d.get("approve")),
                             str(d.get("reason") or "").strip()[:300])


async def wa_rank_set(g, m, d):
    return core_rank_set(g, _wint(d, "rank", 1, 5, "役職"), _wrole(g, d, "role", False))


async def wa_perm_set(g, m, d):
    return await core_perm_set(g, m, str(d.get("key") or ""), _wint(d, "rank", 1, 5, "役職", optional=True))


async def wa_role_set(g, m, d):
    return core_role_set(g, m, str(d.get("name") or ""), _wrole(g, d, "role"))


async def wa_role_unset(g, m, d):
    return core_role_unset(g, str(d.get("name") or ""))


async def wa_role_grant(g, m, d):
    return await core_role_grant(g, m, await _wmember(g, d), str(d.get("name") or ""), _wint(d, "days", 1, 365, "日数", optional=True))


async def wa_role_revoke(g, m, d):
    return await core_role_revoke(g, m, await _wmember(g, d), str(d.get("name") or ""))


async def wa_points_add(g, m, d):
    member = await _wmember(g, d)
    ent, bal = await core_points_add(g, m, member, _wint(d, "amount", 1, 100000, "ポイント"), str(d.get("reason") or ""), str(d.get("cat") or "other"))
    return f"💰 {member.display_name} に +{ent['d']}pt を付与しました。(合計 {bal:,}pt)"


async def wa_points_remove(g, m, d):
    member = await _wmember(g, d)
    ent, bal = await core_points_remove(g, m, member, _wint(d, "amount", 1, 100000, "ポイント"), str(d.get("reason") or ""))
    return f"➖ {member.display_name} から {-ent['d']}pt を減らしました。(合計 {bal:,}pt)"


async def wa_points_undo(g, m, d):
    return await core_points_undo(g, m, _wint(d, "id", 1, 10_000_000, "履歴番号"))


async def wa_points_config(g, m, d):
    vals = {k: _wint(d, k, lo, hi, k, optional=True) for k, (lo, hi) in POINT_RANGES.items()}
    vals["mvp_auto"] = _wbool(d, "mvp_auto")
    return await core_points_config(g, m, vals, _wchannel(g, d, "mvp_channel", False), _wrole(g, d, "mvp_role", False),
                                    _wchannel(g, d, "auto_channel_add", False), _wchannel(g, d, "auto_channel_remove", False))


async def wa_mvp(g, m, d):
    return await core_mvp(g, str(d.get("month") or "").strip() or None, _wchannel(g, d, "channel", False))


async def wa_apply_setup(g, m, d):
    return await core_apply_setup(g, m, _wchannel(g, d, "panel_channel"), _wchannel(g, d, "review_channel"), _wrole(g, d, "role"),
                                  _wint(d, "cooldown_hours", 0, 720, "再申請までの時間", optional=True))


async def wa_apply_disable(g, m, d):
    return await core_apply_disable(g)


async def wa_staff_setup(g, m, d):
    return await core_staff_setup(g, _wchannel(g, d, "panel_channel"), _wchannel(g, d, "review_channel"),
                                  _wint(d, "cooldown_hours", 0, 720, "再応募までの時間", optional=True))


async def wa_staff_disable(g, m, d):
    return await core_staff_disable(g)


async def wa_staff_position(g, m, d):
    label = str(d.get("label") or "").strip()
    return await core_staff_position(g, m, str(d.get("key") or ""), _wrole(g, d, "role", False), label or None,
                                     _wbool(d, "enabled"), bool(d.get("clear_role")))


async def wa_questions(g, m, d):
    kind = d.get("kind")
    qs = d.get("questions")
    if not isinstance(qs, list):
        qs = str(qs or "").splitlines()
    return core_set_questions(g, kind, qs)


async def wa_welcome_style(g, m, d):
    style = str(d.get("style") or "")
    if style not in ("join", "classic"):
        raise SrvAdmError("表示形式が正しくありません。")
    wc = lg_welcome(g)
    wc["style"] = style
    msg = str(d.get("message") or "").strip()
    if msg:
        wc["message"] = msg[:500]
    store.save()
    return "✅ ウェルカムの形式を「" + ("参加通知カード" if style == "join" else "カスタムメッセージ(埋め込み)") + "」にしました。"


def lg_welcome(g: discord.Guild) -> dict:
    return store.get(g.id)["welcome"]


async def wa_region_create(g, m, d):
    return await core_region_create(g, bool(d.get("include_prefectures", True)))


async def wa_region_panel(g, m, d):
    return await core_region_panel(g, _wchannel(g, d, "channel"))


async def wa_region_set_role(g, m, d):
    return core_region_set_role(g, m, str(d.get("name") or ""), _wrole(g, d, "role"))


async def wa_level_config(g, m, d):
    nums = {"xp_min": (0, 1000, "テキストXPの最小"), "xp_max": (0, 1000, "テキストXPの最大"), "cooldown": (0, 3600, "XP獲得の間隔"),
            "vc_xp_min": (0, 1000, "VC XPの最小"), "vc_xp_max": (0, 1000, "VC XPの最大")}
    new = {k: _wint(d, k, lo, hi, label) for k, (lo, hi, label) in nums.items()}
    if new["xp_min"] > new["xp_max"]:
        raise SrvAdmError("テキストXPの最小値が最大値を超えています。")
    if new["vc_xp_min"] > new["vc_xp_max"]:
        raise SrvAdmError("VCのXP最小値が最大値を超えています。")
    msg = str(d.get("message") or "").strip()
    if not 1 <= len(msg) <= 300:
        raise SrvAdmError("通知文は1〜300文字で入力してください。")
    ch = _wchannel(g, d, "channel", False)
    cp = _wchannel(g, d, "copy_channel", False)
    if cp and not cp.permissions_for(g.me).send_messages:
        raise SrvAdmError(f"BOTが #{cp.name} に送信できません。チャンネル権限を確認してください。")
    copy_only = bool(_wbool(d, "copy_only"))
    if copy_only and not cp:
        raise SrvAdmError("コピー先のみに通知するには、コピー先のチャンネルを選んでください。")
    c = levels.cfg(g.id)
    for k in ("enabled", "announce", "vc_enabled", "vc_need_others"):
        c[k] = bool(_wbool(d, k))
    c.update(new)
    c.update({"message": msg, "channel": ch.id if ch else None, "copy_channel": cp.id if cp else None, "copy_only": copy_only})
    levels.save()
    return "✅ レベル設定を保存しました。"


# 操作 → (処理, 必要な権限キー)。review は申請ごとに必要な役職が違うので、処理の中で確認する。
SRVADM_ACTIONS = {
    "review": (wa_review, None),
    "rank_set": (wa_rank_set, "rank_manage"), "perm_set": (wa_perm_set, "rank_manage"),
    "role_set": (wa_role_set, "rank_manage"), "role_unset": (wa_role_unset, "rank_manage"),
    "role_grant": (wa_role_grant, "role_grant"), "role_revoke": (wa_role_revoke, "role_grant"),
    "points_add": (wa_points_add, "points_add"), "points_remove": (wa_points_remove, "points_remove"),
    "points_undo": (wa_points_undo, "points_undo"), "points_config": (wa_points_config, "rank_manage"),
    "mvp": (wa_mvp, "mvp"),
    "apply_setup": (wa_apply_setup, "rank_manage"), "apply_disable": (wa_apply_disable, "rank_manage"),
    "staff_setup": (wa_staff_setup, "rank_manage"), "staff_disable": (wa_staff_disable, "rank_manage"),
    "staff_position": (wa_staff_position, "rank_manage"), "questions": (wa_questions, "rank_manage"),
    "region_create": (wa_region_create, "rank_manage"), "region_panel": (wa_region_panel, "rank_manage"),
    "region_set_role": (wa_region_set_role, "rank_manage"),
    "welcome_style": (wa_welcome_style, "rank_manage"), "level_config": (wa_level_config, "rank_manage"),
}


def _level_snap(g: discord.Guild) -> dict:
    c = levels.cfg(g.id)
    users = levels.guild(g.id)["users"]
    top = sorted(users.items(), key=lambda kv: -int(kv[1].get("xp", 0)))[:10]
    return {"cfg": {k: c[k] for k in ("enabled", "announce", "xp_min", "xp_max", "cooldown", "vc_enabled", "vc_xp_min", "vc_xp_max",
                                      "vc_need_others", "copy_only", "message")},
            "channel": _s(c["channel"]), "copy_channel": _s(c["copy_channel"]),
            "top": [{"name": _who(g, int(uid)), "xp": int(r.get("xp", 0)), "lv": lv_from_xp(int(r.get("xp", 0))),
                     "msg": int(r.get("msg", 0)), "vc": int(r.get("vc", 0))} for uid, r in top]}


def srvadm_snapshot(g: discord.Guild, m: discord.Member) -> dict:
    c = lg.get(g.id)
    r = rank_of(m)
    can = {k: r >= need(g.id, k) for k in PERMS}
    pos_all = c["staff"]["positions"]

    def app_row(kind: str, a: dict, pending: bool) -> dict:
        row = {"id": a["id"], "u": str(a["u"]), "name": _who(g, a["u"]), "t": a["t"], "st": a["st"],
               "pos": pos_all.get(a.get("pos") or "", {}).get("label") if kind == "s" else None}
        if pending:
            n = review_need(g.id, kind, a)
            row.update(ans=a["ans"], need=rname(n), can=bool(r >= n and a["u"] != m.id))
        else:
            row.update(by=_who(g, a["by"]) if a.get("by") else None, rt=a.get("rt"), why=a.get("why") or "")
        return row

    def sec_snap(kind: str) -> dict:
        sec = c[SEC[kind]]
        apps = list(sec["apps"].values())
        out = {"enabled": sec["enabled"], "panel_channel": _s(sec["panel_channel"]), "review_channel": _s(sec["review_channel"]),
               "cooldown": sec["cooldown_hours"], "questions": sec["questions"],
               "pending": [app_row(kind, a, True) for a in apps if a["st"] == "pending"][:50],
               "history": [app_row(kind, a, False) for a in reversed(apps) if a["st"] in ("approved", "rejected")][:40]}
        if kind == "j":
            out["role"] = _s(sec["role"])
        else:
            out["positions"] = [{"key": k, "label": p["label"], "rank": p["rank"], "rank_name": rname(p["rank"]),
                                 "role": _s(p["role"]), "enabled": p["enabled"]} for k, p in sec["positions"].items()]
        return out

    p = c["points"]

    def top(per: str) -> list:
        return [{"id": str(x.id), "name": x.display_name, "pts": n} for x, n in ranked(g, period_totals(g.id, per))[:10]]

    mine = {per: period_totals(g.id, per).get(str(m.id), 0) for per in ("week", "month", "total")}
    entries = [e for e in p["log"] if can["points_peek"] or e["u"] == m.id][-40:]
    snap = {
        "gid": str(g.id), "gname": g.name,
        "me": {"name": m.display_name, "rank": r, "rank_name": rname(r)},
        "can": can,
        "rank_names": {str(k): v for k, v in RANK_NAMES.items()},
        "perms": [{"key": k, "desc": desc, "need": need(g.id, k), "changed": k in c["perm"], "fixed": k == "rank_manage"} for k, (_, desc) in PERMS.items()],
        "channels": [{"id": str(x.id), "name": "#" + x.name} for x in g.text_channels],
        "roles": [{"id": str(x.id), "name": x.name} for x in reversed(g.roles) if not x.is_default() and not x.managed],
        "ranks": {k: _s(v) for k, v in c["ranks"].items()},
        "slots": [{"name": n, "role": _s(rid), "role_name": (g.get_role(rid).name if g.get_role(rid) else "(削除済み)")} for n, rid in c["slots"].items()],
        "apply": sec_snap("j"), "staff": sec_snap("s"),
        "points": {"cfg": {k: p[k] for k in list(POINT_RANGES) + ["mvp_auto"]}, "mvp_channel": _s(p["mvp_channel"]), "mvp_role": _s(p["mvp_role"]),
                   "auto_channels": [str(i) for i in p["auto_channels"]],
                   "top": {per: top(per) for per in ("week", "month", "total")}, "mine": mine,
                   "log": [{"id": e["id"], "t": e["t"], "name": _who(g, e["u"]), "d": e["d"], "why": e["why"], "cat": CAT_NAMES.get(e["cat"], e["cat"]),
                            "by": _who(g, e["by"]) if e["by"] else "自動", "x": bool(e.get("x"))} for e in reversed(entries)],
                   "mvp_hist": [{"ym": h["ym"], "name": _who(g, h["u"]), "pts": h["pts"]} for h in reversed(p["mvp_hist"][-12:])],
                   "cats": [{"id": k, "name": n} for k, n in CAT_NAMES.items() if k not in ("auto", "undo")]},
        "welcome": {"style": lg_welcome(g).get("style", "join"), "message": lg_welcome(g)["message"]},
        "region": {"prefs": len(c["region"]["pref"]), "regions": len(c["region"]["region"]), "panel": _s(c["region"]["panel_channel"]),
                   "names": list(REGIONS) + list(PREF_TO_REGION)},
        "level": _level_snap(g),
    }
    if can["audit_view"]:
        now = time.time()
        snap["temp_roles"] = [{"name": _who(g, t["u"]), "role": (g.get_role(t["r"]).name if g.get_role(t["r"]) else "?"), "exp": int(t["exp"])}
                              for t in sorted(c["temp_roles"], key=lambda t: t["exp"])[:30] if t["exp"] > now]
        snap["role_hist"] = [{"t": x["t"], "name": _who(g, x["u"]), "by": _who(g, x["by"]) if x.get("by") else "不明", "why": x.get("why", ""),
                              "add": [(g.get_role(i).name if g.get_role(i) else str(i)) for i in x["add"]],
                              "rem": [(g.get_role(i).name if g.get_role(i) else str(i)) for i in x["rem"]]} for x in reversed(c["role_hist"][-60:])]
        snap["audit"] = [{"t": x["t"], "title": x["title"], "text": x["text"][:300]} for x in reversed(c["audit"][-100:])]
        snap["tickets"] = [{"n": x.get("n") or 0, "owner": _who(g, x["owner"]), "claimed": _who(g, x["claimed"]) if x.get("claimed") else None,
                            "subject": x.get("subject", ""), "closed": x["closed"], "by": _who(g, x["by"]) if x.get("by") else "自動", "why": x.get("why", "")}
                           for x in reversed(c["tickets"][-40:])]
    return snap


async def srvadm_index(request):
    if not OAUTH_READY:
        return _oauth_setup_page()
    if not _dash_session(request):
        raise web.HTTPFound("/login?" + _login_dest(request).lstrip("&"))
    return web.Response(text=SRVADM_HTML, content_type="text/html",
                        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer", "X-Robots-Tag": "noindex"})


async def srvadm_guilds(request):
    sess = _dash_session(request)
    if not sess:
        return web.json_response({"user": None}, headers={"Cache-Control": "no-store"})
    uid = int(sess["user"]["id"])
    gs = []
    for g in bot.guilds:
        m = g.get_member(uid)
        if m and rank_of(m) >= 1:
            gs.append({"id": str(g.id), "name": g.name, "rank": rname(rank_of(m))})
    gs.sort(key=lambda x: x["name"].lower())
    return web.json_response({"user": sess["user"], "guilds": gs}, headers={"Cache-Control": "no-store"})


async def srvadm_get(request):
    g, m = await _srvadm_guild(request)
    return web.json_response(srvadm_snapshot(g, m), headers={"Cache-Control": "no-store"})


async def srvadm_members(request):
    g, m = await _srvadm_guild(request)
    q = request.query.get("q", "").strip()[:100]
    found = []
    if q.isdigit():
        x = g.get_member(int(q)) or await _dash_member(g, int(q))
        found = [x] if x else []
    elif q:
        ql = q.lower()
        found = [x for x in g.members if not x.bot and (ql in x.name.lower() or ql in x.display_name.lower()
                                                         or (x.global_name and ql in x.global_name.lower()))][:15]
    return web.json_response([{"id": str(x.id), "name": f"{x.display_name} ({x.name})", "rank": rname(rank_of(x))} for x in found],
                             headers={"Cache-Control": "no-store"})


async def srvadm_do(request):
    g, m = await _srvadm_guild(request)
    if request.headers.get("X-Requested-With") != "azq-dashboard":
        raise web.HTTPForbidden()
    d = None
    try:
        d = await request.json()
        act = str(d.get("action"))
        fn, key = SRVADM_ACTIONS.get(act, (None, None))
        if not fn:
            raise SrvAdmError("不明な操作です。")
        if key:
            need_rank(g, m, key)
        msg = await fn(g, m, d)
        if act != "review":
            await send_log(g, make_embed("🌐 Webからの操作", f"{m} (`{m.id}`) が `{act}` を実行しました。", GRAY))
    except SrvAdmError as e:
        raise web.HTTPBadRequest(text=str(e))
    except (ValueError, TypeError, KeyError, AttributeError):
        log.exception("サーバー管理ページの操作で想定外のエラー(入力が不正、または不具合): %s", (d.get("action") if isinstance(d, dict) else None))
        raise web.HTTPBadRequest(text="入力が正しくありません。")
    except discord.HTTPException:
        log.exception("サーバー管理ページの操作でDiscordのエラー")
        raise web.HTTPBadGateway(text="Discordとの通信に失敗しました。BOTの権限を確認してください。")
    return web.json_response({"ok": True, "msg": msg, "snap": srvadm_snapshot(g, m)}, headers={"Cache-Control": "no-store"})


# ═════════════════════════ レベル・XP・統計 ═════════════════════════
# MEE6 と同じ計算式(次のレベルに必要なXP = 5×L² + 50×L + 100)なので、MEE6 / Arcane / Lurkr などから
# XPをそのまま移行しても、レベルが一致します。データは DATA_DIR/levels.json に保存されます。
# 「ステータス(stats)」は、サーバーでの累計メッセージ数です。

LV_MAX = 1000
LV_CFG = {"enabled": True, "announce": True, "channel": None, "copy_channel": None, "copy_only": False, "xp_min": 15, "xp_max": 25, "cooldown": 60,
          "vc_enabled": True, "vc_xp_min": 5, "vc_xp_max": 10, "vc_need_others": True,
          "message": "🎉 {user} さんが **レベル {level}** になりました!"}


def lv_total(level: int) -> int:
    """そのレベルに到達するために必要な累計XP"""
    return 5 * level * (2 * level * level + 27 * level + 91) // 6


LV_XP_CAP = lv_total(LV_MAX)


def lv_from_xp(xp: int) -> int:
    lo, hi = 0, LV_MAX
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if lv_total(mid) <= xp:
            lo = mid
        else:
            hi = mid - 1
    return lo


def lv_progress(xp: int) -> tuple:
    lvl = lv_from_xp(xp)
    return lvl, xp - lv_total(lvl), lv_total(lvl + 1) - lv_total(lvl)


class LevelStore:
    SAVE_DELAY = 15.0

    def __init__(self, directory: str):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, "levels.json")
        self.data: dict = {}
        self._dirty = False
        self._task: Optional[asyncio.Task] = None
        self._lock = threading.Lock()
        self._flush_gate = asyncio.Lock()
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                raise RuntimeError("levels.json の読み込み失敗。原本は変更していません。") from None

    def guild(self, gid: int) -> dict:
        g = self.data.setdefault(str(gid), {})
        g.setdefault("cfg", {})
        g.setdefault("users", {})
        return g

    def cfg(self, gid: int) -> dict:
        c = self.guild(gid)["cfg"]
        for k, v in LV_CFG.items():
            c.setdefault(k, copy.deepcopy(v))
        return c

    def user(self, gid: int, uid: int) -> dict:
        return self.guild(gid)["users"].setdefault(str(uid), {"xp": 0, "msg": 0})

    def save(self) -> None:
        self.ver = getattr(self, "ver", 0) + 1      # 変更の版番号(ランキングのキャッシュが「変わったか」の判定に使う)
        self._dirty = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self.flush()
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._later())

    async def _later(self) -> None:
        while self._dirty:
            await asyncio.sleep(self.SAVE_DELAY)
            await self.flush_async()

    def _dump(self) -> str:
        return json.dumps(self.data, ensure_ascii=False, separators=(",", ":"))

    def _write(self, payload: str) -> None:
        with self._lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            _sync_parent(self.path)

    async def flush_async(self):
        return await _flush_store(self)

    def flush(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            self._write(self._dump())
        except Exception:
            self._dirty = True
            log.exception("levels.json の保存に失敗しました")


levels = LevelStore(DATA_DIR)
atexit.register(levels.flush)
_lv_last: dict = {}


_board_cache: dict = {}


def _board_cached(g: discord.Guild, key: str, sig, build) -> list:
    """順位表のキャッシュ。元データが変わった(sig が変わった)か、メンバー数が変わったときだけ作り直す。
    返すリストは読み取り専用(呼び出し側は並べ替え・書き換えをしないこと)。"""
    full = (sig, g.member_count)
    hit = _board_cache.get((g.id, key))
    if hit and hit[0] == full:
        return hit[1]
    rows = build()
    _board_cache[(g.id, key)] = (full, rows)
    return rows


def lv_board(g: discord.Guild, key: str) -> list:
    return _board_cached(g, "lv:" + key, getattr(levels, "ver", 0), lambda: _lv_board_calc(g, key))


def _lv_board_calc(g: discord.Guild, key: str) -> list:
    rows = []
    for uid, r in levels.guild(g.id)["users"].items():
        v = r.get(key, 0)
        if v <= 0:
            continue
        m = g.get_member(int(uid))
        if m and not m.bot:
            rows.append((m, v))
    rows.sort(key=lambda x: (-x[1], x[0].id))
    return rows


async def lv_send_levelup(g: discord.Guild, m: discord.Member, here, cfg: dict, text: str) -> None:
    """レベルアップ通知を送る。コピー先(copy_channel)があれば同じ内容を送り、copy_only なら元のチャンネルには出さない。"""
    cc = g.get_channel(cfg["copy_channel"]) if cfg.get("copy_channel") else None
    cc_ok = bool(cc and cc.permissions_for(g.me).send_messages)
    # コピー先のみにするのは、コピー先に送れるときだけ(送れないときは、通知が消えないよう通常どおり元のチャンネルに出す)
    skip_main = bool(cfg.get("copy_only")) and cc_ok
    main_id, main_sent = None, False
    if cfg["announce"] and not skip_main:
        ch = g.get_channel(cfg["channel"]) if cfg["channel"] else here
        if ch:
            main_id = ch.id
        if ch and ch.permissions_for(g.me).send_messages:
            try:
                await ch.send(text[:2000], allowed_mentions=discord.AllowedMentions(users=[m]))
                main_sent = True
            except discord.HTTPException:
                pass
    if cc_ok and cc.id != main_id:
        # 元のチャンネルに通知を出したときは二重に通知しない。出していないときは、コピー先の通知でメンションも飛ばす
        mentions = discord.AllowedMentions.none() if main_sent else discord.AllowedMentions(users=[m])
        try:
            await cc.send(text[:2000], allowed_mentions=mentions)
        except discord.HTTPException:
            pass


async def on_message_levels(message: discord.Message) -> None:
    g, m = message.guild, message.author
    if g is None or m.bot or not isinstance(m, discord.Member):
        return
    cfg = levels.cfg(g.id)
    if not cfg["enabled"] or not _eligible_xp(g,m,message.channel):
        return
    rec = levels.user(g.id, m.id)
    rec["msg"] += 1
    now, key = time.time(), (g.id, m.id)
    if now - _lv_last.get(key, 0) >= cfg["cooldown"]:
        if len(_lv_last) > 20000:
            for k in [k for k, t in _lv_last.items() if now - t > 3600]:
                _lv_last.pop(k, None)
        _lv_last[key] = now
        before = lv_from_xp(rec["xp"])
        rec["xp"] = min(LV_XP_CAP, rec["xp"] + random.randint(cfg["xp_min"], cfg["xp_max"]))
        after = lv_from_xp(rec["xp"])
        if after > before:
            text = cfg["message"].replace("{user}", m.mention).replace("{level}", str(after)).replace("{server}", g.name)
            await lv_send_levelup(g, m, message.channel, cfg, text)
    levels.save()


# ── ボイスチャンネル(VC)の滞在時間でもXPが貯まる ──
# 1分ごとにVCを見回り、条件を満たしている人に1分ぶんのXP(vc_xp_min〜vc_xp_max)と、VC滞在時間(rec["vc"]=分)を加える。
# 対象外: BOT / AFKチャンネル / スピーカーミュート(聞こえない状態)の人 / (vc_need_others が ON のとき)対象者が1人しかいないVC
VC_TICK_SECONDS = 60


def vc_fmt(minutes: int) -> str:
    h, mi = divmod(int(minutes), 60)
    return f"{h:,}時間{mi}分" if h else f"{mi}分"


def vc_eligible(m: discord.Member) -> bool:
    vs = m.voice
    if m.bot or vs is None or vs.channel is None:
        return False
    return not (vs.deaf or vs.self_deaf or vs.afk)


@tasks.loop(seconds=VC_TICK_SECONDS)
async def vc_xp_watch():
    async def one(g: discord.Guild):
        cfg = levels.cfg(g.id)
        if not (cfg["enabled"] and cfg["vc_enabled"]):
            return
        changed = False
        afk_id = g.afk_channel.id if g.afk_channel else None
        for ch in list(g.voice_channels):
            if ch.id == afk_id:
                continue
            members = [m for m in ch.members if vc_eligible(m) and _eligible_xp(g,m,ch)]
            if not members or (cfg["vc_need_others"] and len(members) < 2):
                continue
            for m in members:
                rec = levels.user(g.id, m.id)
                rec["vc"] = rec.get("vc", 0) + 1
                before = lv_from_xp(rec["xp"])
                rec["xp"] = min(LV_XP_CAP, rec["xp"] + random.randint(cfg["vc_xp_min"], cfg["vc_xp_max"]))
                after = lv_from_xp(rec["xp"])
                changed = True
                if after > before:
                    text = cfg["message"].replace("{user}", m.mention).replace("{level}", str(after)).replace("{server}", g.name)
                    # 通知先を指定していないときは、そのVCのチャット欄へ(送れなければサーバーのシステムチャンネルへ)
                    here = ch if ch.permissions_for(g.me).send_messages else g.system_channel
                    await lv_send_levelup(g, m, here, cfg, text)
        if changed:
            levels.save()
    await run_for_guilds("vc_xp_watch", one)


@vc_xp_watch.before_loop
async def _vc_xp_before():
    await bot.wait_until_ready()


def lv_apply(rec: dict, kind: str, op: str, n: int) -> None:
    """kind: level / xp / msg、op: add / remove / set(レベルは、レベル内の進捗を保ったまま増減する)"""
    if kind == "level":
        lvl = lv_from_xp(rec["xp"])
        prog = rec["xp"] - lv_total(lvl)
        if op == "add":
            new = min(LV_MAX, lvl + n)
        elif op == "remove":
            new = max(0, lvl - n)
        else:
            new, prog = min(LV_MAX, n), 0
        size = lv_total(new + 1) - lv_total(new)
        rec["xp"] = min(LV_XP_CAP, lv_total(new) + min(prog, size - 1))
        return
    cap_ = LV_XP_CAP if kind == "xp" else 10 ** 9
    cur = rec[kind]
    rec[kind] = min(cap_, cur + n) if op == "add" else max(0, cur - n) if op == "remove" else min(cap_, n)


def lv_have(rec: dict, kind: str) -> int:
    return lv_from_xp(rec["xp"]) if kind == "level" else rec[kind]


def lv_state_text(rec: dict) -> str:
    lvl, cur, need_ = lv_progress(rec["xp"])
    return f"レベル **{lvl}** / XP **{rec['xp']:,}** ({cur:,}/{need_:,}) / メッセージ **{rec['msg']:,}**" + (f" / VC **{vc_fmt(rec['vc'])}**" if rec.get("vc") else "")


# コマンド名 → (保存キー, 表示名, 上限)
LV_KINDS = {
    "level": ("level", "レベル", LV_MAX),
    "xp": ("xp", "XP", LV_XP_CAP),
    "stats": ("msg", "ステータス(メッセージ数)", 10 ** 9),
}


def _lv_make_group(name: str):
    kind, short, vmax = LV_KINDS[name]
    g = app_commands.Group(name=name, description=f"{short}の管理(サーバー管理者向け)",
                           default_permissions=discord.Permissions(manage_guild=True), guild_only=True)

    async def done(interaction, title: str, targets: list, note: str):
        levels.save()
        lines = "\n".join(f"{m.mention}: {lv_state_text(levels.user(interaction.guild.id, m.id))}" for m in targets)
        await interaction.response.send_message(f"{title}\n{lines}", allowed_mentions=NONE)
        await send_log(interaction.guild, make_embed(f"📈 {short}の変更", f"{note}\n実行者: {interaction.user} (`{interaction.user.id}`)", GRAY))

    @g.command(name="add", description=f"ユーザーに{short}を追加します")
    @app_commands.describe(user="対象ユーザー", amount=f"追加する量")
    @app_commands.checks.has_permissions(manage_guild=True)
    @lg_guard
    async def _add(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, vmax]):
        if user.bot:
            raise SrvAdmError("BOTは対象にできません。")
        lv_apply(levels.user(interaction.guild.id, user.id), kind, "add", amount)
        await done(interaction, f"➕ {short}を {amount:,} 追加しました。", [user], f"{user} (`{user.id}`) +{amount:,} {short}")

    @g.command(name="remove", description=f"ユーザーから{short}を削除します")
    @app_commands.describe(user="対象ユーザー", amount="削除する量")
    @app_commands.checks.has_permissions(manage_guild=True)
    @lg_guard
    async def _remove(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, vmax]):
        if user.bot:
            raise SrvAdmError("BOTは対象にできません。")
        lv_apply(levels.user(interaction.guild.id, user.id), kind, "remove", amount)
        await done(interaction, f"➖ {short}を {amount:,} 削除しました。", [user], f"{user} (`{user.id}`) -{amount:,} {short}")

    @g.command(name="set", description=f"ユーザーの{short}を設定します")
    @app_commands.describe(user="対象ユーザー", value="設定する値")
    @app_commands.checks.has_permissions(manage_guild=True)
    @lg_guard
    async def _set(interaction: discord.Interaction, user: discord.Member, value: app_commands.Range[int, 0, vmax]):
        if user.bot:
            raise SrvAdmError("BOTは対象にできません。")
        lv_apply(levels.user(interaction.guild.id, user.id), kind, "set", value)
        await done(interaction, f"✏️ {short}を {value:,} に設定しました。", [user], f"{user} (`{user.id}`) = {value:,} {short}")

    @g.command(name="transfer", description=f"ユーザー間で{short}を移行します")
    @app_commands.describe(from_user="移行元", to_user="移行先", amount="移す量")
    @app_commands.checks.has_permissions(manage_guild=True)
    @lg_guard
    async def _transfer(interaction: discord.Interaction, from_user: discord.Member, to_user: discord.Member,
                        amount: app_commands.Range[int, 1, vmax]):
        if from_user.bot or to_user.bot:
            raise SrvAdmError("BOTは対象にできません。")
        if from_user.id == to_user.id:
            raise SrvAdmError("同じユーザーには移行できません。")
        a, b = levels.user(interaction.guild.id, from_user.id), levels.user(interaction.guild.id, to_user.id)
        if lv_have(a, kind) < amount:
            raise SrvAdmError(f"移行元の{short}が足りません。(現在 {lv_have(a, kind):,})")
        lv_apply(a, kind, "remove", amount)
        lv_apply(b, kind, "add", amount)
        await done(interaction, f"🔁 {from_user.mention} → {to_user.mention} へ {short}を {amount:,} 移行しました。", [from_user, to_user],
                   f"{from_user} (`{from_user.id}`) → {to_user} (`{to_user.id}`) {amount:,} {short}")

    return g


level_group = _lv_make_group("level")
stats_group = _lv_make_group("stats")
xp_group = _lv_make_group("xp")
def _eligible_xp(g, member, channel):
    if member.guild.id != g.id or channel.guild.id != g.id:
        return False
    cfg = levels.cfg(g.id)
    channels = cfg.get("xp_ignore_channels",[])
    roles = cfg.get("xp_ignore_roles",[])
    return (channel.id not in channels and getattr(channel,"parent_id",None) not in channels
            and not any(r.id in roles for r in member.roles))

@level_group.command(name="ignore",description="XP・メッセージ数・VC集計の除外設定 (AutoModとは別)")
@app_commands.guild_only()
@app_commands.checks.has_permissions(manage_guild=True)
@app_commands.choices(action=[app_commands.Choice(name=s,value=v) for s,v in
                             (("一覧","list"),("追加","add"),("削除","remove"))])
async def xp_ignore(interaction:discord.Interaction,action:app_commands.Choice[str],
                    channel:Optional[discord.abc.GuildChannel]=None,role:Optional[discord.Role]=None):
    g=interaction.guild
    cfg=levels.cfg(g.id)
    if action.value!="list":
        if (channel is None)==(role is None):
            return await _eph(interaction,"チャンネルまたはロールを1つ指定してください。")
        target=channel or role
        if target.guild.id!=g.id:
            return await _eph(interaction,"所属先が一致しません。")
        ids=cfg.setdefault("xp_ignore_channels" if channel else "xp_ignore_roles",[])
        if action.value=="add" and target.id not in ids:
            if len(ids)>=100:
                return await _eph(interaction,"登録上限は100件です。")
            ids.append(target.id)
        elif action.value=="remove" and target.id in ids:
            ids.remove(target.id)
        levels.save()
    lines=[f"<#{c}>" for c in cfg.get("xp_ignore_channels",[])]+[f"<@&{r}>" for r in cfg.get("xp_ignore_roles",[])]
    text="集計の除外対象 " + (" ".join(lines) or "なし")
    for start in range(0,len(text),1900):
        send=interaction.followup.send if start else interaction.response.send_message
        await send(text[start:start+1900],ephemeral=True,allowed_mentions=discord.AllowedMentions.none())

def _import_state(st,gid):
    return json.dumps(st.guild(gid)["users"],separators=(",",":"))

def _import_mark(st,gid):
    return hashlib.sha256(_import_state(st,gid).encode()).digest()

def _can_import(st,gid):
    if st is not eco:
        return True
    return not ep(gid)["listings"] and not any(r.get("_role_job") or r.get("_market_hold") or r.get("_cash_hold")
                                            for r in st.guild(gid)["users"].values())

def _stage_import(path, data):
    os.makedirs(os.path.dirname(path),exist_ok=True)
    with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=os.path.dirname(path),delete=False) as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
        return f.name

async def _confirm_import(view,it,st,path,use_max):
    g=view.guild
    async with _lock_for("import",g.id,st):
        payload=_import_state(st,g.id)
        tmp=await run_heavy(_stage_import,path,payload)
        try:
            actor=await g.fetch_member(it.user.id)
            if (it.guild_id!=g.id or actor.id!=view.owner_id or not actor.guild_permissions.manage_guild
                    or not _can_import(st,g.id) or hashlib.sha256(payload.encode()).digest()!=view.mark
                    or _import_state(st,g.id)!=payload):
                raise SrvAdmError("権限・取引・データを再確認してプレビューを作り直してください。")
            os.replace(tmp,path)
            if st is eco:
                return eco_commit_import(g,view.data,use_max)
            return lv_commit_import(g,view.data,use_max)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


# ── /level config ──

@level_group.command(name="config", description="レベル機能の設定(指定した項目のみ変更・省略で現在の設定を表示)")
@app_commands.describe(enabled="XPの獲得をON/OFF", announce="レベルアップを通知する", channel="通知先(省略=発言したチャンネル)",
                       copy_channel="レベルアップ通知のコピーを送るチャンネル", copy_off="コピー送信をやめる(Trueで解除)",
                       copy_only="通知をコピー先のみに出す(Trueで元のチャンネルには出さない / Falseで通常に戻す)",
                       xp_min="1回の獲得XP(最小)", xp_max="1回の獲得XP(最大)", cooldown="XP獲得の間隔(秒)",
                       vc_enabled="VC滞在でXPを獲得する(ON/OFF)", vc_xp_min="VC 1分あたりの獲得XP(最小)", vc_xp_max="VC 1分あたりの獲得XP(最大)",
                       vc_need_others="VCに2人以上いるときだけXPを付ける(ひとりVCでの放置対策)",
                       message="通知文({user} {level} {server})")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def lv_config(interaction: discord.Interaction, enabled: Optional[bool] = None, announce: Optional[bool] = None,
                    channel: Optional[discord.TextChannel] = None, copy_channel: Optional[discord.TextChannel] = None,
                    copy_off: Optional[bool] = None, copy_only: Optional[bool] = None, xp_min: Optional[app_commands.Range[int, 0, 1000]] = None,
                    xp_max: Optional[app_commands.Range[int, 0, 1000]] = None, cooldown: Optional[app_commands.Range[int, 0, 3600]] = None,
                    vc_enabled: Optional[bool] = None, vc_xp_min: Optional[app_commands.Range[int, 0, 1000]] = None,
                    vc_xp_max: Optional[app_commands.Range[int, 0, 1000]] = None, vc_need_others: Optional[bool] = None,
                    message: Optional[app_commands.Range[str, 1, 300]] = None):
    c = levels.cfg(interaction.guild.id)
    if copy_channel and not copy_channel.permissions_for(interaction.guild.me).send_messages:
        raise SrvAdmError(f"BOTが {copy_channel.mention} に送信できません。チャンネル権限を確認してください。")
    new = {"enabled": enabled, "announce": announce, "xp_min": xp_min, "xp_max": xp_max, "cooldown": cooldown, "message": message,
           "vc_enabled": vc_enabled, "vc_xp_min": vc_xp_min, "vc_xp_max": vc_xp_max, "vc_need_others": vc_need_others,
           "channel": channel.id if channel else None, "copy_channel": copy_channel.id if copy_channel else None, "copy_only": copy_only}
    eff_copy = copy_channel.id if copy_channel else (None if copy_off else c.get("copy_channel"))
    if copy_only and not eff_copy:
        raise SrvAdmError("先に copy_channel でコピー先のチャンネルを指定してください。")
    lo = new["xp_min"] if new["xp_min"] is not None else c["xp_min"]
    hi = new["xp_max"] if new["xp_max"] is not None else c["xp_max"]
    if lo > hi:
        raise SrvAdmError("XPの最小値が最大値を超えています。")
    vlo = new["vc_xp_min"] if new["vc_xp_min"] is not None else c["vc_xp_min"]
    vhi = new["vc_xp_max"] if new["vc_xp_max"] is not None else c["vc_xp_max"]
    if vlo > vhi:
        raise SrvAdmError("VCのXP最小値が最大値を超えています。")
    changed = []
    for k, v in new.items():
        if v is not None:
            c[k] = v
            changed.append(f"`{k}` = `{v}`")
    if copy_off and not copy_channel:
        c["copy_channel"] = None
        c["copy_only"] = False
        changed.append("`copy_channel` = 解除")
    if not changed:
        ch = f"<#{c['channel']}>" if c["channel"] else "発言したチャンネル"
        cp = (f"<#{c['copy_channel']}>" + ("(コピー先のみに通知)" if c.get("copy_only") else "")) if c.get("copy_channel") else "なし"
        return await eph(interaction, f"**現在の設定**\nXP獲得: {'ON' if c['enabled'] else 'OFF'} / 通知: {'ON' if c['announce'] else 'OFF'} ({ch})\n"
                                      f"通知のコピー先: {cp}\n"
                                      f"獲得XP: {c['xp_min']}〜{c['xp_max']} / 間隔 {c['cooldown']}秒\n"
                                      f"VC: {'ON' if c['vc_enabled'] else 'OFF'} / 1分あたり {c['vc_xp_min']}〜{c['vc_xp_max']} XP / 2人以上のときのみ: {'ON' if c['vc_need_others'] else 'OFF'}\n通知文: {c['message']}")
    levels.save()
    await eph(interaction, "✅ 更新しました:\n" + "\n".join(changed))


# ── /level import ──

_lv_import_last: dict = {}
LV_ID_KEYS = ("id", "user_id", "userid", "discord_id")
LV_XP_KEYS = ("xp", "exp", "total_xp", "totalxp")
LV_LV_KEYS = ("level", "lvl")
LV_MSG_KEYS = ("message_count", "messages", "msgs", "msg", "message")


def _pick(row: dict, keys: tuple):
    low = {str(k).strip().lower(): v for k, v in row.items()}
    for k in keys:
        if low.get(k) not in (None, ""):
            return low[k]
    return None


def parse_level_rows(rows: list) -> dict:
    out = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = _pick(row, LV_ID_KEYS)
        if raw is None and isinstance(row.get("user"), dict):
            raw = row["user"].get("id")
        if raw is None:
            raw = row.get("user")
        try:
            uid = int(str(raw).strip())
            xp, lvl, msg = _pick(row, LV_XP_KEYS), _pick(row, LV_LV_KEYS), _pick(row, LV_MSG_KEYS)
            if xp is not None:
                xp = int(float(xp))
            elif lvl is not None:
                xp = lv_total(max(0, min(LV_MAX, int(float(lvl)))))
            msg = int(float(msg)) if msg is not None else None
        except (ValueError, TypeError):
            continue
        if xp is None and msg is None:
            continue
        out[uid] = {"xp": max(0, min(LV_XP_CAP, xp)) if xp is not None else None,
                    "msg": max(0, msg) if msg is not None else None}
    return out


def parse_level_file(name: str, data: bytes) -> dict:
    """CSV / JSON(MEE6形式の {"players": [...]}・{ユーザーID: {...}} 形式にも対応)を {ユーザーID: {xp, msg}} にする"""
    import csv
    text = data.decode("utf-8-sig", errors="replace")
    if name.lower().endswith(".json") or text.lstrip()[:1] in ("[", "{"):
        j = json.loads(text)
        if isinstance(j, dict):
            for k in ("players", "users", "leaderboard", "data", "members"):
                if isinstance(j.get(k), list):
                    j = j[k]
                    break
            else:
                j = [{"id": k, **(v if isinstance(v, dict) else {"xp": v})} for k, v in j.items()]
        return parse_level_rows(j)
    return parse_level_rows(list(csv.DictReader(io.StringIO(text))))


async def fetch_mee6(gid: int) -> dict:
    out = {}
    for page in range(300):
        url = f"https://mee6.xyz/api/plugins/levels/leaderboard/{gid}?limit=1000&page={page}"
        try:
            async with bot.session.get(url, timeout=aiohttp.ClientTimeout(total=30)) as r:
                if r.status == 401:
                    raise SrvAdmError("MEE6のリーダーボードが非公開です。MEE6のダッシュボードでリーダーボードを公開にしてから、もう一度実行してください。")
                if r.status == 404:
                    raise SrvAdmError("MEE6がこのサーバーに導入されていないか、レベル機能が無効です。")
                if r.status == 429:
                    raise SrvAdmError("MEE6側のアクセス制限中です。しばらく待ってから、もう一度実行してください。")
                if r.status != 200:
                    raise SrvAdmError(f"MEE6から取得できませんでした。(HTTP {r.status})")
                j = await r.json(content_type=None)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            raise SrvAdmError("MEE6に接続できませんでした。しばらくしてからもう一度お試しください。")
        players = j.get("players") or []
        for p in players:
            try:
                out[int(p["id"])] = {"xp": min(LV_XP_CAP, int(p.get("xp", 0))), "msg": int(p.get("message_count", 0))}
            except (KeyError, ValueError, TypeError):
                continue
        if len(players) < 1000:
            break
        await asyncio.sleep(1)
    return out


LV_BACKUP_DIR = os.path.join(DATA_DIR, "level_backup")


def _lv_backup_path(gid: int) -> str:
    return os.path.join(LV_BACKUP_DIR, f"{int(gid)}.json")


def _lv_backup_write(gid: int, payload: str) -> None:
    os.makedirs(LV_BACKUP_DIR, exist_ok=True)
    tmp = _lv_backup_path(gid) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp, _lv_backup_path(gid))


def _lv_backup_read(gid: int) -> Optional[dict]:
    try:
        with open(_lv_backup_path(gid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


async def fetch_amari(gid: int, key: str) -> dict:
    """Amari の公式API(開発者向けAPIキーが必要)から、サーバーのレベル全件を取得する"""
    url = f"https://amaribot.com/api/v1/guild/raw/leaderboard/{gid}"
    try:
        async with bot.session.get(url, headers={"Authorization": key}, allow_redirects=False, timeout=aiohttp.ClientTimeout(total=60)) as r:
            if r.status in (401, 403):
                raise SrvAdmError("Amariに拒否されました。APIキーが正しいか確認してください。")
            if r.status == 404:
                raise SrvAdmError("Amariにこのサーバーのデータがありません。")
            if r.status == 429:
                raise SrvAdmError("Amari側のアクセス制限中です。しばらく待ってからやり直してください。")
            if r.status != 200:
                raise SrvAdmError(f"Amariから取得できませんでした。(HTTP {r.status})")
            j = await r.json(content_type=None)
    except (aiohttp.ClientError, asyncio.TimeoutError):
        raise SrvAdmError("Amariに接続できませんでした。しばらくしてからもう一度お試しください。")
    return parse_level_rows(next((j[k] for k in ("data", "members", "leaderboard") if isinstance(j, dict) and isinstance(j.get(k), list)),
                                 j if isinstance(j, list) else []))


def lv_commit_import(g: discord.Guild, data: dict, use_max: bool) -> None:
    for uid, v in data.items():
        rec = levels.user(g.id, uid)
        for k in ("xp", "msg"):
            if v[k] is None:
                continue
            rec[k] = max(rec[k], v[k]) if use_max else v[k]
    levels.save()


def lv_preview_embed(g: discord.Guild, name: str, data: dict) -> discord.Embed:
    here = [(g.get_member(u), v) for u, v in data.items()]
    here = [(m, v) for m, v in here if m and not m.bot]
    users = levels.guild(g.id)["users"]
    changed = sum(1 for u in data if str(u) in users and users[str(u)]["xp"] > 0)
    top = sorted(here, key=lambda x: -(x[1]["xp"] or 0))[:5]
    e = make_embed("📥 インポートの確認", f"**{name}** から **{len(data):,}人分** を読み込みました。\nまだ何も変更していません。内容を確認して、下のボタンを押してください。", YELLOW)
    e.add_field(name="このサーバーにいる人", value=f"{len(here):,}人")
    e.add_field(name="すでにXPがある人", value=f"{changed:,}人(「上書き」だとその値が置き換わります)")
    if top:
        e.add_field(name="上位5人(プレビュー)", value="\n".join(
            f"{i}. {m.mention} — Lv.{lv_from_xp(v['xp'] or 0)} ({(v['xp'] or 0):,} XP)" for i, (m, v) in enumerate(top, 1)), inline=False)
    e.set_footer(text="取り込み前の状態は自動でバックアップされ、/level undo_import で元に戻せます")
    return e


class ImportConfirmView(discord.ui.View):
    def __init__(self, owner_id: int, guild: discord.Guild, name: str, data: dict):
        super().__init__(timeout=300)
        self.owner_id, self.guild, self.name, self.data, self.used = owner_id, guild, name, data, False
        self.mark = _import_mark(levels, guild.id)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or interaction.guild_id != self.guild.id or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("コマンドを実行した本人だけ操作できます。", ephemeral=True)
            return False
        return True

    async def _go(self, interaction: discord.Interaction, use_max: bool):
        if self.used:
            return await interaction.response.send_message("すでに実行済みです。", ephemeral=True)
        self.used = True
        self.stop()
        await interaction.response.edit_message(content="⏳ 取り込んでいます…", embed=None, view=None)
        g = self.guild
        try:
            unmatched = await _confirm_import(self,interaction,levels,_lv_backup_path(g.id),use_max)
        except (OSError,discord.HTTPException,SrvAdmError):
            return await interaction.edit_original_response(content="データ・取引・権限の変更、または保存エラーのため中止しました。プレビューを再作成してください。")
        await send_log(g, make_embed("📥 レベルのインポート", f"{self.name}: {len(self.data):,}人分({'高い方を採用' if use_max else '上書き'})\n"
                                     f"実行者: {interaction.user} (`{interaction.user.id}`)", GREEN))
        await interaction.edit_original_response(
            content=f"✅ {len(self.data):,}人分を取り込みました。`/ranking` で確認できます。\n"
                    "・元のBOTは、XPが二重に入らないよう停止または無効化してください。\n"
                    "・やり直す場合は `/level undo_import`(取り込み後に増えたXPも元に戻ります)")

    @discord.ui.button(label="上書きして取り込む", emoji="📥", style=discord.ButtonStyle.primary)
    async def overwrite(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._go(interaction, False)

    @discord.ui.button(label="高い方を採用して取り込む", emoji="⬆️", style=discord.ButtonStyle.success)
    async def keep_max(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._go(interaction, True)

    @discord.ui.button(label="キャンセル", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.used = True
        self.stop()
        await interaction.response.edit_message(content="キャンセルしました。(何も変更していません)", embed=None, view=None)


@level_group.command(name="import", description="別のBOT(MEE6・Amari・Lurkr など)からレベルを移行します(確認してから取り込み)")
@app_commands.describe(source="MEE6・AmariはAPIから自動取得 / それ以外はCSV・JSONを添付", file="CSVまたはJSON(列: id, xp または level, messages)",
                       api_key="Amariの場合のみ: AmariのAPIキー(本人にしか見えません)")
@app_commands.choices(source=[app_commands.Choice(name="MEE6(自動取得)", value="mee6"),
                              app_commands.Choice(name="Amari(APIキーで自動取得)", value="amari"),
                              app_commands.Choice(name="ファイル(Lurkrなど・CSV/JSON)", value="file")])
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def lv_import(interaction: discord.Interaction, source: app_commands.Choice[str],
                    file: Optional[discord.Attachment] = None, api_key: Optional[str] = None):
    g = interaction.guild
    now = time.time()
    if now - _lv_import_last.get(g.id, 0) < 30:
        raise SrvAdmError("インポートは30秒に1回までです。")
    if source.value == "file":
        if not file:
            raise SrvAdmError("`file` にCSVまたはJSONを添付してください。やり方は `/level migrate` で確認できます。")
        if file.size > 5 * 1024 * 1024:
            raise SrvAdmError("ファイルが大きすぎます。(5MBまで)")
    if source.value == "amari" and not api_key:
        raise SrvAdmError("`api_key` にAmariのAPIキーを入力してください。やり方は `/level migrate` で確認できます。")
    _lv_import_last[g.id] = now
    await interaction.response.defer(ephemeral=True)
    try:
        if source.value == "mee6":
            data = await fetch_mee6(g.id)
        elif source.value == "amari":
            data = await fetch_amari(g.id, api_key.strip())
        else:
            raw = await file.read()
            try:
                data = await run_heavy(parse_level_file, file.filename, raw)
            except (ValueError, UnicodeError, csv.Error):
                raise SrvAdmError("ファイルを読み取れませんでした。CSV(1行目に列名)またはJSONで、id と xp(または level)の列が必要です。")
    except SrvAdmError as e:
        _lv_import_last.pop(g.id, None)
        return await interaction.followup.send(f"❌ {e}", ephemeral=True)
    if not data:
        _lv_import_last.pop(g.id, None)
        return await interaction.followup.send("❌ 取り込めるデータがありませんでした。列名(`id`, `xp` または `level`)を確認してください。", ephemeral=True)
    await interaction.followup.send(embed=lv_preview_embed(g, source.name, data), view=ImportConfirmView(interaction.user.id, g, source.name, data),
                                    ephemeral=True, allowed_mentions=NONE)


@level_group.command(name="undo_import", description="直前のインポートを取り消し、取り込み前の状態に戻します")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def lv_undo_import(interaction: discord.Interaction):
    g = interaction.guild
    async with _lock_for("import",g.id,levels):
        mark=_import_mark(levels,g.id)
        users=await run_heavy(_lv_backup_read,g.id)
        actor=await g.fetch_member(interaction.user.id)
        if (not actor.guild_permissions.manage_guild or not _can_import(levels,g.id) or
                mark!=_import_mark(levels,g.id) or not isinstance(users,dict)):
            raise SrvAdmError("権限、取引、状態の変更、またはバックアップを確認してください。")
        levels.guild(g.id)["users"] = users
        levels.save()
        try:
            os.remove(_lv_backup_path(g.id))
        except OSError:
            pass
    await send_log(g, make_embed("↩️ レベルのインポートを取り消し", f"実行者: {interaction.user} (`{interaction.user.id}`)", YELLOW))
    await eph(interaction, f"✅ 取り込み前の状態({len(users):,}人分)に戻しました。")


@level_group.command(name="migrate", description="別のBOTからレベルを移行する手順を表示します")
@app_commands.checks.has_permissions(manage_guild=True)
async def lv_migrate(interaction: discord.Interaction):
    e = make_embed("🚚 レベルの移行ガイド", "移行元のBOTに合わせて、いちばん簡単な方法を選んでください。\n"
                   "どの方法でも、**取り込む前にプレビューが出て**、取り込み後も `/level undo_import` で元に戻せます。", BLUE)
    e.add_field(name="① MEE6(いちばん簡単)", value="1. MEE6のダッシュボードで、レベルのリーダーボードを**公開**にする\n"
                "2. `/level import source:MEE6`\n3. プレビューを確認して「取り込む」\n計算式が同じなので、レベルはそのまま一致します。", inline=False)
    e.add_field(name="② Amari", value="1. Amariの開発者向けAPIキーを用意する\n2. `/level import source:Amari api_key:(キー)`\n"
                "※ キーはあなたにしか見えません。取り込み後に再発行することをおすすめします。", inline=False)
    e.add_field(name="③ Lurkr・その他(ファイル)", value="1. 移行元のBOTがデータのエクスポートに対応していれば、ダッシュボードからダウンロード\n"
                "(Lurkrは、ダッシュボードの「Danger Zone」→「Download Leveling Data」)\n"
                "2. `/level import source:ファイル file:(ダウンロードしたファイル)`\n"
                "CSV・JSONに対応。列名は `id`(ユーザーID)と `xp`(または `level`)、任意で `messages`。ほかの列は無視します。", inline=False)
    e.add_field(name="④ エクスポートできないBOT", value="`id,xp` の2列だけのCSVを自作して、③の方法で取り込めます。\n"
                "例:\n```\nid,level\n123456789012345678,12\n```", inline=False)
    e.add_field(name="取り込んだあと", value="・元のBOTは、XPが二重に入らないよう**停止または無効化**\n・`/ranking` で順位を確認\n"
                "・獲得XPや通知は `/level config` で調整", inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True)


# ── /rank ──

def render_rank(avatar_bytes: bytes, name: str, rank: Optional[int], level: int, cur: int, need_: int, total: int, msgs: int,
                font_path: str, vc: int = 0) -> io.BytesIO:
    W, H = 934, 282
    accent, fg, sub = (88, 101, 242), (245, 246, 250), (160, 166, 190)
    img = Image.new("RGB", (W, H), (24, 26, 34))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((12, 12, W - 12, H - 12), radius=24, fill=(34, 37, 48))
    S = 170
    ax, ay = 44, (H - S) // 2
    av = ImageOps.fit(Image.open(io.BytesIO(avatar_bytes)).convert("RGB"), (S, S), Image.Resampling.LANCZOS)
    m = Image.new("L", (S * 4, S * 4), 0)
    ImageDraw.Draw(m).ellipse((0, 0, S * 4 - 1, S * 4 - 1), fill=255)
    img.paste(av, (ax, ay), m.resize((S, S), Image.Resampling.LANCZOS))
    left, right = ax + S + 40, W - 48
    nf, lf, sf = (ImageFont.truetype(font_path, z) for z in (38, 52, 24))
    d.text((left, 76), f"RANK {('#' + str(rank)) if rank else '-'}", font=sf, fill=sub, anchor="ls")
    d.text((right, 80), f"LEVEL {level}", font=lf, fill=accent, anchor="rs")
    d.text((left, 135), _ellipsize(name, nf, right - left), font=nf, fill=fg, anchor="ls")
    d.text((right, 168), f"{cur:,} / {need_:,} XP", font=sf, fill=sub, anchor="rs")
    by, bh = 180, 30
    d.rounded_rectangle((left, by, right, by + bh), radius=bh // 2, fill=(54, 58, 74))
    ratio = max(0.0, min(1.0, cur / need_ if need_ else 0))
    if ratio > 0:
        d.rounded_rectangle((left, by, left + max(bh, int((right - left) * ratio)), by + bh), radius=bh // 2, fill=accent)
    d.text((left, 248), f"累計 {total:,} XP  ・  メッセージ {msgs:,}" + (f"  ・  VC {vc_fmt(vc)}" if vc else ""), font=sf, fill=sub, anchor="ls")
    buf = io.BytesIO()
    img.save(buf, "PNG")
    buf.seek(0)
    return buf


@bot.tree.command(name="rank", description="ランクカードを表示します")
@app_commands.describe(user="対象ユーザー(省略すると自分)")
@app_commands.guild_only()
@app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
@one_at_a_time("rank")
async def rank_cmd(interaction: discord.Interaction, user: Optional[discord.Member] = None):
    g, m = interaction.guild, user or interaction.user
    if m.bot:
        return await interaction.response.send_message("❌ BOTにはランクがありません。", ephemeral=True)
    await interaction.response.defer()
    rec = levels.user(g.id, m.id)
    rows = lv_board(g, "xp")
    pos = next((i for i, (x, _) in enumerate(rows, 1) if x.id == m.id), None)
    lvl, cur, need_ = lv_progress(rec["xp"])
    try:
        font_path = await ensure_font()
        avatar = await m.display_avatar.replace(size=512, format="png").read()
        buf = await run_heavy(render_rank, avatar, m.display_name, pos, lvl, cur, need_, rec["xp"], rec["msg"], font_path, rec.get("vc", 0))
    except Exception:
        log.exception("ランクカードの生成に失敗")
        e = make_embed(f"🏅 {m.display_name} のランク", lv_state_text(rec) + (f"\n順位: **{pos}位**" if pos else ""), BLUE)
        return await interaction.followup.send(embed=e)
    await interaction.followup.send(file=discord.File(buf, filename="rank.png"))


# ── /ranking(レベル・メッセージ数・ポイントを1つにまとめたランキング) ──

LB_PER = 10
RK_LABELS = {"xp": "🏆 レベル(XP)", "msg": "📊 メッセージ数", "vc": "🎙️ VC滞在時間", "week": "🗓️ ポイント 週間(月曜〜)",
             "month": "📅 ポイント 月間", "total": "💎 ポイント 累計(貢献度)", "money": "💰 所持金"}
RK_TITLES = {"xp": "🏆 レベルランキング", "msg": "📊 メッセージ数ランキング", "vc": "🎙️ VC滞在時間ランキング", "week": "🏆 週間ポイントランキング",
             "month": "🏆 月間ポイントランキング", "total": "🏆 累計(貢献度)ポイントランキング", "money": "💰 所持金ランキング"}


def rk_rows(g: discord.Guild, key: str) -> list:
    """key: xp / msg(レベル機能) か、week / month / total(ポイント機能)。どれも [(メンバー, 数値)] の順位表にそろえる"""
    if key in ("xp", "msg", "vc"):
        return lv_board(g, key)
    if key == "money":
        return eco_board(g)
    # 週間・月間は期間の開始日が変わったときも作り直す
    return _board_cached(g, "pt:" + key, (getattr(lg, "ver", 0), _period_start(key) if key != "total" else ""),
                         lambda: ranked(g, period_totals(g.id, key)))


class RankingView(discord.ui.View):
    def __init__(self, owner_id: int, guild: discord.Guild, key: str, page: int = 0):
        super().__init__(timeout=180)
        self.owner_id, self.guild, self.key, self.page = owner_id, guild, key, page
        self.rows: list = []
        self.pages = 1
        self.pick.options = [discord.SelectOption(label=RK_LABELS[k], value=k) for k in RK_LABELS]
        self.reload_rows()

    def reload_rows(self) -> None:
        """操作のたびに最新の順位を取り直す(開いた時点の古い順位のままにしない)"""
        self.rows = rk_rows(self.guild, self.key)
        self.pages = max(1, (len(self.rows) + LB_PER - 1) // LB_PER)
        self.page = max(0, min(self.page, self.pages - 1))
        self._sync()

    def _sync(self) -> None:
        self.prev.disabled = self.page <= 0
        self.next.disabled = self.page >= self.pages - 1
        for o in self.pick.options:
            o.default = (o.value == self.key)

    def embed(self) -> discord.Embed:
        start = self.page * LB_PER
        lines = []
        for i, (m, v) in enumerate(self.rows[start:start + LB_PER], start + 1):
            medal = MEDALS.get(i, f"`{i}.`")
            if self.key == "xp":
                tail = f"Lv.**{lv_from_xp(v)}** ({v:,} XP)"
            elif self.key == "msg":
                tail = f"**{v:,}** 件"
            elif self.key == "vc":
                tail = f"**{vc_fmt(v)}**"
            elif self.key == "money":
                tail = f"**{eco_fmt(self.guild.id, v)}**"
            else:
                tail = f"**{v:,}** pt"
            lines.append(f"{medal} {m.mention} — {tail}")
        title = RK_TITLES[self.key]
        if self.key == "money" and eco.cfg(self.guild.id).get("rank_include_stocks", True):
            title = "💰 総資産ランキング(所持金+株)"
        e = make_embed(f"{title} - {self.guild.name}", "\n".join(lines) or "まだデータがありません。", BLUE)
        mine = next((i for i, (m, _) in enumerate(self.rows, 1) if m.id == self.owner_id), None)
        foot = f"{self.page + 1}/{self.pages} ページ / {len(self.rows):,}人"
        if mine:
            foot += f" ・ あなた: {mine}位"
        e.set_footer(text=foot + " ・ 最終更新")
        e.timestamp = discord.utils.utcnow()
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("コマンドを実行した本人だけ操作できます。`/ranking` で自分用に開いてください。", ephemeral=True)
            return False
        return True

    @discord.ui.select(placeholder="ランキングの種類を選ぶ", row=0,
                       options=[discord.SelectOption(label=RK_LABELS[k], value=k) for k in RK_LABELS])
    async def pick(self, interaction: discord.Interaction, select: discord.ui.Select):
        self.key = select.values[0]
        self.page = 0
        self.reload_rows()
        await interaction.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NONE)

    @discord.ui.button(label="前へ", emoji="◀️", style=discord.ButtonStyle.secondary, row=1)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self.reload_rows()
        await interaction.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NONE)

    @discord.ui.button(label="更新", emoji="🔄", style=discord.ButtonStyle.primary, row=1)
    async def reload_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.reload_rows()
        await interaction.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NONE)

    @discord.ui.button(label="次へ", emoji="▶️", style=discord.ButtonStyle.secondary, row=1)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self.reload_rows()
        await interaction.response.edit_message(embed=self.embed(), view=self, allowed_mentions=NONE)


@bot.tree.command(name="ranking", description="サーバーのランキングを表示します(レベル・メッセージ数・ポイント)")
@app_commands.describe(type="ランキングの種類(省略=レベル)", page="開始ページ")
@app_commands.choices(type=[app_commands.Choice(name=RK_LABELS[k], value=k) for k in RK_LABELS])
@app_commands.guild_only()
@app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
@one_at_a_time("ranking")
async def ranking_cmd(interaction: discord.Interaction, type: Optional[app_commands.Choice[str]] = None,
                      page: app_commands.Range[int, 1, 10000] = 1):
    view = RankingView(interaction.user.id, interaction.guild, type.value if type else "xp", page - 1)
    await interaction.response.send_message(embed=view.embed(), view=view, allowed_mentions=NONE)


# ═════════════════════════ 経済(所持金・ショップ・アイテム・ミニゲーム・株) ═════════════════════════
# /balance /daily /work /loan /stock /moneytop /pay /profile /shop /economyinfo /economyweb
# /coinflip /blackjack /roulette /rps / /item ... / /money /economy
# データは DATA_DIR/economy.json に保存されます(直前の正常な内容は economy.json.bak に残ります)。
# 「ポイント(/points)」はスタッフの貢献度、こちらの「コイン」はメンバーが遊んで貯める通貨で、別のものです。
# 借金: /loan borrow で借りられる(上限は cfg の debt_max)。収入(/daily /work など)は自動で返済に回る。
# 他の経済BOT(Noctaly など)からの移行は /money migrate で手順を確認できます。

ECO_MAX = 10 ** 15
ECO_ITEM_MAX = 100          # 1サーバーに登録できるアイテム数
ECO_HAVE_MAX = 10 ** 6      # 1人が1種類を持てる上限
ECO_CFG = {
    "symbol": "🪙", "name": "コイン", "start_balance": 100, "debt_max": 2000,
    "daily_amount": 700, "daily_streak_bonus": 70, "daily_streak_cap": 60,
    "eco_enabled": True, "market_enabled": True, "auction_enabled": True, "company_enabled": True,
    "work_min": 100, "work_max": 300, "work_cooldown": 180,
    "pay_enabled": True, "pay_fee": 0,
    "gamble_enabled": True, "max_bet": 100000, "stock_enabled": True,
    "drop_enabled": True, "drop_rate": 5, "drop_min": 250, "drop_max": 350, "drop_cooldown": 300,
    "rank_include_stocks": True, "eco_channel_mode": "all", "eco_channels": [],
}
ECO_KINDS = {"normal": "通常(使えない・コレクション/売買用)", "money": "コイン袋(使うとコインがもらえる)",
             "chest": "チェスト(使うと景品がランダムに出る)", "boost": "ブースト(一定時間 /daily /work の収入と株売却の利益アップ)",
             "role": "ロール(使うとロールが付く)"}
ECO_KIND_SHORT = {"normal": "通常", "money": "コイン袋", "chest": "チェスト", "boost": "ブースト", "role": "ロール"}
ECO_ITEM_DEFAULT = {"name": "", "emoji": "📦", "desc": "", "price": 0, "sell": 0, "kind": "normal", "stock": -1,
                    "cooldown": 0, "duration": 0, "value": 0, "role": None, "loot": []}
ECO_JOBS = ("コンビニでレジ打ちをした", "配達のバイトをした", "畑仕事を手伝った", "プログラムのバグを直した", "街でチラシを配った",
            "釣りをして魚を売った", "皿洗いをした", "イラストを描いて納品した", "引っ越しの荷物を運んだ", "工事現場で働いた")
ECO_ID_RE = re.compile(r"[a-z0-9_-]{1,20}")
_eco_rng = random.SystemRandom()
# 経済のうち「プレイヤーが使う」スラッシュコマンド(経済全体をオフにすると止まる。/economy・/money などの管理者用は止まらない)
ECO_PLAYER_CMDS = frozenset({"balance", "daily", "work", "moneytop", "pay", "economyinfo", "shop", "coinflip", "roulette", "blackjack", "rps",
                             "roles", "coindrop", "loan", "stock", "item", "market", "lend", "company"})


ECO_CHANNEL_MODES = {"all": "すべてのチャンネルで使える", "allow": "選んだチャンネルだけで使える", "deny": "選んだチャンネルでは使えない"}


def eco_channel_ok(channel, gid: int) -> bool:
    """経済コマンド・コインドロップを、このチャンネルで使えるか(スレッドは親チャンネルで判定)"""
    c = eco.cfg(gid)
    mode = c.get("eco_channel_mode", "all")
    if mode == "all" or channel is None:
        return True
    ids = {str(channel.id)}
    if getattr(channel, "parent_id", None):
        ids.add(str(channel.parent_id))
    listed = bool(ids & {str(x) for x in c.get("eco_channels", [])})
    return listed if mode == "allow" else not listed


def eco_channel_text(c: dict) -> str:
    mode = c.get("eco_channel_mode", "all")
    chans = " ".join(f"<#{x}>" for x in c.get("eco_channels", [])[:30]) or "(なし)"
    return ECO_CHANNEL_MODES.get(mode, ECO_CHANNEL_MODES["all"]) + ("" if mode == "all" else f"\n対象チャンネル: {chans}")


def eco_feature(gid: int, key: str, label: str) -> None:
    """経済全体、または個別の機能(フリマ・オークション・会社)がオフなら SrvAdmError を出す"""
    c = eco.cfg(gid)
    if not c.get("eco_enabled", True):
        raise SrvAdmError("このサーバーでは経済機能がオフになっています。")
    if key and not c.get(key, True):
        raise SrvAdmError(f"このサーバーでは{label}がオフになっています。")


class EcoStore:
    SAVE_DELAY = 10.0

    def __init__(self, directory: str):
        os.makedirs(directory, exist_ok=True)
        self.path = os.path.join(directory, "economy.json")
        self.data: dict = {}
        self._dirty = False
        self._task: Optional[asyncio.Task] = None
        self._lock = threading.Lock()
        self._flush_gate = asyncio.Lock()
        if os.path.exists(self.path):
            try:
                with open(self.path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                raise RuntimeError("economy.json を読み込めません。バックアップと照合後に再起動してください") from None

    def guild(self, gid: int) -> dict:
        g = self.data.setdefault(str(gid), {})
        g.setdefault("cfg", {})
        g.setdefault("users", {})
        g.setdefault("items", {})
        g.setdefault("log", [])
        return g

    def cfg(self, gid: int) -> dict:
        c = self.guild(gid)["cfg"]
        for k, v in ECO_CFG.items():
            c.setdefault(k, list(v) if isinstance(v, list) else v)
        if c.get("work_cooldown") == 3600:
            # v2.2以前の既定(1時間)を、v2.3の既定(3分)に移行する
            c["work_cooldown"] = 180
            self.save()
        if c.get("drop_min", 0) == 10 and c.get("drop_max", 0) == 50:
            # v2.3初期の既定(10〜50)を、300コイン台に移行する
            c["drop_min"], c["drop_max"] = 250, 350
            self.save()
        return c

    @staticmethod
    def _fill(rec: dict, start: int) -> dict:
        rec.setdefault("bal", start)
        rec.setdefault("debt", 0)
        rec.setdefault("daily", "")
        rec.setdefault("streak", 0)
        rec.setdefault("work", 0)
        rec.setdefault("items", {})
        rec.setdefault("cd", {})
        rec.setdefault("buffs", {})
        rec.setdefault("stocks", {})   # 仮想株 {銘柄ID: {"n": 株数, "cost": 平均取得単価}}
        rec.setdefault("stat", {"win": 0, "lose": 0, "net": 0})
        return rec

    def user(self, gid: int, uid: int) -> dict:
        """書き込み用。無ければ作る"""
        users = self.guild(gid)["users"]
        rec = users.get(str(uid))
        if rec is None:
            rec = users[str(uid)] = {}
        return self._fill(rec, self.cfg(gid)["start_balance"])

    def peek(self, gid: int, uid: int) -> dict:
        """読み取り用。無い人は(保存せずに)初期状態を返す"""
        rec = self.guild(gid)["users"].get(str(uid))
        if rec is None:
            return self._fill({}, self.cfg(gid)["start_balance"])
        return self._fill(rec, self.cfg(gid)["start_balance"])

    def save(self) -> None:
        self.ver = getattr(self, "ver", 0) + 1      # 変更の版番号(ランキングのキャッシュが「変わったか」の判定に使う)
        self._dirty = True
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return self.flush()
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._later())

    async def _later(self) -> None:
        while self._dirty:
            await asyncio.sleep(self.SAVE_DELAY)
            await self.flush_async()

    def _dump(self) -> str:
        return json.dumps({k: _eco_slim(v) for k, v in self.data.items()}, ensure_ascii=False, separators=(",", ":"))

    def _write(self, payload: str) -> None:
        with self._lock:
            tmp = self.path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            try:
                if os.path.exists(self.path) and os.path.getsize(self.path) > 0:
                    shutil.copyfile(self.path, self.path + ".bak")
            except OSError:
                log.warning("economy.json のバックアップを作成できませんでした")
            os.replace(tmp, self.path)
            _sync_parent(self.path)

    async def flush_async(self):
        return await _flush_store(self)

    def flush(self) -> None:
        if not self._dirty:
            return
        self._dirty = False
        try:
            self._write(self._dump())
        except Exception:
            self._dirty = True
            log.exception("economy.json の保存に失敗しました")


eco = EcoStore(DATA_DIR)
atexit.register(eco.flush)
def eco_lock(gid: int, uid: int) -> asyncio.Lock:
    return _lock_for("eco",gid,uid)


# ───────────────────────── 残高の増減(awaitを挟まないので、同時に呼ばれても二重にならない) ─────────────────────────

def eco_fmt(gid: int, n: int) -> str:
    return f"{eco.cfg(gid)['symbol']} {int(n):,}"


def _eco_int(v: str, label: str) -> int:
    try:
        return int(str(v).strip().replace(",", "").replace(" ", ""))
    except ValueError:
        raise SrvAdmError(f"{label}は数字で入力してください。(`all` が使える場合はそちらもOK)")


def eco_change(gid: int, uid: int, delta: int) -> int:
    """残高を増減する(0〜ECO_MAX に収める)。実際に変わった量を返す。
    借金がある間は、入ってきたコインから自動で返済する(返済分も返り値に含む)"""
    rec = eco.user(gid, uid)
    delta = int(delta)
    gained = 0
    debt = int(rec.get("debt", 0) or 0)
    if delta > 0 and debt > 0:
        rep = min(debt, delta)
        rec["debt"] = debt - rep
        delta -= rep
        gained += rep
    new = max(0, min(ECO_MAX, rec["bal"] + delta))
    gained += new - rec["bal"]
    rec["bal"] = new
    eco.save()
    return gained


def eco_take(gid: int, uid: int, n: int) -> bool:
    """n を引く。足りなければ何もせず False"""
    rec = eco.user(gid, uid)
    if n < 0 or rec["bal"] < n:
        return False
    rec["bal"] -= n
    eco.save()
    return True


def eco_record(gid: int, uid: int, net: int) -> None:
    """ミニゲームの勝敗を記録する"""
    st = eco.user(gid, uid)["stat"]
    if net > 0:
        st["win"] = st.get("win", 0) + 1
    elif net < 0:
        st["lose"] = st.get("lose", 0) + 1
    st["net"] = st.get("net", 0) + net
    eco.save()


def eco_tx(gid: int, uid: int, delta: int, why: str, by: int = 0) -> None:
    """管理者の操作・送金の記録(最新3000件)"""
    lst = eco.guild(gid)["log"]
    lst.append({"t": int(time.time()), "u": uid, "d": delta, "why": why[:80], "by": by})
    log.info("経済: guild=%s user=%s 増減=%+d 残高=%s 理由=%s 実行者=%s", gid, uid, delta, eco.user(gid, uid).get("bal"), why[:80], by or "-")
    cap(lst, 3000)


def eco_board(g: discord.Guild) -> list:
    """所持金ランキング(キャッシュ付き)。経済データが変わったときだけ作り直す"""
    include = eco.cfg(g.id).get("rank_include_stocks", True)
    if include:
        eco_market(g.id)          # 株価を最新にする(動いたら版番号が上がり、下で作り直される)
    return _board_cached(g, "eco", (getattr(eco, "ver", 0), include), lambda: _eco_board_calc(g))


def _eco_board_calc(g: discord.Guild) -> list:
    """所持金ランキング。(メンバー, 値) のリスト。
    cfg の rank_include_stocks(既定ON)が有効なら、株の評価額を含めた「総資産」で比較する"""
    c = eco.cfg(g.id)
    include = c.get("rank_include_stocks", True)
    mk = eco_market(g.id) if include else None
    rows = []
    for uid, r in eco.guild(g.id)["users"].items():
        v = int(r.get("bal", 0))
        if include:
            for sym, h in (r.get("stocks") or {}).items():
                st = mk.get(sym)
                if st and isinstance(h, dict) and int(h.get("n", 0)) > 0:
                    v += int(float(st.get("price", 0)) * int(h["n"]))
        if v <= 0:
            continue
        m = g.get_member(int(uid))
        if m and not m.bot:
            rows.append((m, v))
    rows.sort(key=lambda x: (-x[1], x[0].id))
    return rows


def eco_mult(rec: dict) -> float:
    """有効なブーストの合計(/daily /work の収入と株売却の利益にかかる倍率)。期限切れは消す"""
    now, pct = time.time(), 0
    for iid, b in list(rec["buffs"].items()):
        if b.get("exp", 0) <= now:
            rec["buffs"].pop(iid, None)
        else:
            pct += int(b.get("pct", 0))
    return 1 + min(pct, 400) / 100


def eco_stock_boost_bonus(rec: dict, profit: float) -> int:
    """ブースト中は株を売ったときの利益が eco_mult 倍になる。利益の超過分(ボーナス)を返す(損失時は0)"""
    if profit <= 0:
        return 0
    return int(profit * (eco_mult(rec) - 1))


def eco_kind_label(it: dict) -> str:
    """ショップ・一覧に出す短い説明。説明文が空のブーストには、効果(上がる%と対象)を出す"""
    if it.get("desc"):
        return it["desc"]
    if it.get("kind") == "boost":
        return f"ブースト +{it.get('value', 0)}%(/daily /work の収入・株売却の利益)"
    return ECO_KIND_SHORT.get(it.get("kind"), "")


def eco_boost_line(rec: dict) -> str:
    """有効中のブーストの表示用の1行(なければ空文字)。株の売却益にも倍率がかかることを必ず添える"""
    mult = eco_mult(rec)
    return f"×{mult:.2f}(/daily /work の収入・株売却の利益)" if mult > 1 else ""


def eco_next_jst_midnight() -> int:
    now = datetime.now(JST)
    return int((now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def eco_bet_check(g: discord.Guild, uid: int, bet: int) -> None:
    c = eco.cfg(g.id)
    if not c["gamble_enabled"]:
        raise SrvAdmError("このサーバーでは、ギャンブル(賭け事)が無効になっています。")
    if c["max_bet"] and bet > c["max_bet"]:
        raise SrvAdmError(f"1回に賭けられるのは {eco_fmt(g.id, c['max_bet'])} までです。")
    have = eco.peek(g.id, uid)["bal"]
    if have < bet:
        tip = "" if have else " 所持金が0のときは `/loan borrow` で借金することもできます。"
        raise SrvAdmError(f"所持金が足りません。(賭け金 {eco_fmt(g.id, bet)} / 所持金 {eco_fmt(g.id, have)})" + tip)


def eco_debt_text(gid: int, rec: dict) -> Optional[str]:
    """借金があれば表示用の文字列を返す"""
    debt = int(rec.get("debt", 0) or 0)
    if debt <= 0:
        return None
    return f"⚠️ 借金 **{eco_fmt(gid, debt)}**(上限 {eco_fmt(gid, eco.cfg(gid)['debt_max'])})\n返済: `/loan repay` / 収入(/daily /work など)で自動返済"


# ───────────────────────── 仮想株市場(サーバーごとの擬似ランダムウォーク) ─────────────────────────
# 実際の株ではなく、このBOT内だけの仮想株。1分ごとに価格が変動する(アクセス時に経過分だけ一気に進める)。

ECO_STOCK_STEP = 5                   # 1ステップ = 5秒(株は5秒ごとに変動)
ECO_STOCK_MAX_STEPS = 360            # 一度に進める最大ステップ(オフライン中の補正上限。30分分。大きいと起動直後に数秒BOTが止まる)
ECO_STOCK_HIST = 300                 # 通常: 5秒足300本(25分) / 1秒株: 1秒足300本(5分)
ECO_STOCK_HH_MAX = 120               # 通常: 5分足(10時間) / 1秒株: 1分足(2時間)・60ステップごとに記録
ECO_STOCK_DAYS = 60                  # 日足として残す数(60日分)
ECO_STOCK_MAX_HOLD = 10 ** 6         # 1銘柄の保有上限
ECO_HR_MAX_HOLD = 1000               # ハイリスク株(HRK)の1銘柄あたり保有上限


def _stock_hold_cap(st: dict) -> int:
    return ECO_HR_MAX_HOLD if st.get("hr") else ECO_STOCK_MAX_HOLD
ECO_STOCK_DEFAULT = [("AZQR", "AZQテック", 1000), ("BOLT", "ボルトゲームズ", 500), ("MARQ", "マルシェ食品", 300),
                     ("WATT", "ワットエネルギー", 250), ("GLDB", "ゴールド銀行", 800), ("COSM", "コスモ宇宙開発", 150),
                     ("YOLO", "YOLO急騰ファンド", 1000), ("MOON", "ムーン急騰株", 800)]
# 廃止した銘柄: 各サーバーで最初に市場を読み込んだときに1回だけ、市場と全員の保有分から削除する(/economy stock_remove と同じ・返金なし)
# 削除後に管理者が /economy stock_add で同じコードを作り直した場合は、消されない
ECO_STOCK_RETIRED = ("RISE",)
# ハイリスク・ハイリターン株(大量に追加): 「本当に暴落する」。急騰 → 暴落 → 戻り(フェイント) → また暴落、を繰り返し、
# フェイントのあとに本当に持ち直すこともある。1ステップ(5秒)の値動きが大きい。保証された復帰は無く、1まで落ちることもある
# 暴落の大きさはすべて「%」で決まる(1回の暴落で 40〜80% 下がる)
ECO_STOCK_HR_A = ("ロケット", "ジェット", "ドラゴン", "ブレイズ", "ストーム", "ヴォルト", "ファントム", "クラッシュ", "ジョーカー", "バンカー")
ECO_STOCK_HR_B = ("ギャンブル", "マイニング", "ラボ", "ファンド", "キャピタル", "エクスプレス")   # 10×6 = 60銘柄
# 状態: 0=横ばい 1=急騰 2=暴落 3=フェイント(暴落中の見せかけの戻り)
# 各状態の (継続ステップの範囲, 1回の変化率の範囲(%を小数で), 1ステップのブレ)。急騰・暴落・フェイントは「合計でこの%動く」ように決まる
ECO_HR_MODES = {0: ((20, 60), (0.0, 0.0), 0.010),
                1: ((12, 48), (0.10, 0.50), 0.008),      # 急騰: 合計 +10%〜+50%(弱め・短め)
                2: ((30, 120), (0.40, 0.90), 0.004),     # 暴落: 合計 -50%〜-97%(深く・長め。繰り返すと0.001まで落ちる)
                3: ((6, 16), (0.05, 0.20), 0.006)}       # フェイント: 合計 +5%〜+20%(見せかけの戻り)
# 次の状態の重み: 暴落が最も多く、暴落のあとはまた暴落しやすい。急騰・本当の持ち直しは少ない
ECO_HR_NEXT = {0: ((1, 12), (2, 45), (0, 43)), 1: ((2, 55), (0, 35), (1, 10)),
               2: ((3, 30), (2, 15), (0, 55)), 3: ((2, 65), (1, 15), (0, 20))}
ECO_STOCK_WEAK = 0.5                                     # 株の値動きの強さ(1.0=従来 / 小さいほど穏やか。全銘柄のブレ・急騰・暴落の大きさにかかる)
ECO_HR_JACKPOT = 0.07                                    # 急騰が起きたとき、大化けになる確率
ECO_HR_JACKPOT_PCT = (1.5, 4.0)
ECO_HR_JACKPOT_LEN = (10, 40)                            # 大化けは短い(=乗るのも降りるのも難しい)
ECO_PRICE_MAX = 1e300                                    # 株価の上限(実質無限。floatのオーバーフローを避けるためだけの値)
ECO_HR_FLOOR = 0.001                                     # ハイリスク株の最低価格


def _eco_hr_defaults() -> list:
    """ハイリスク株の既定一覧(コード HRK01〜HRK60)"""
    out, n = [], 0
    for a in ECO_STOCK_HR_A:
        for b in ECO_STOCK_HR_B:
            n += 1
            out.append((f"HRK{n:02d}", f"{a}{b}", _eco_rng.randint(100, 5000)))
    return out


def _hr_drift(st: dict, price: float) -> float:
    """ハイリスク株の1ステップ分の変化率。暴落・急騰・フェイントは、決めた%(合計)になるように毎ステップ少しずつ動かす"""
    ratio = max(1e-9, price / max(1.0, float(st.get("base", price))))
    if int(st.get("hr_left", 0)) <= 0:
        mode = int(st.get("hr_mode", 0))
        if ratio < 0.05 and _eco_rng.random() < 0.12:      # 落ちきった株が生き返るのはまれ
            nxt = 1
        elif ratio > 3 and _eco_rng.random() < 0.85:       # 上がった株はすぐ崩れる
            nxt = 2
        else:
            modes, weights = zip(*ECO_HR_NEXT[mode])
            nxt = _eco_rng.choices(modes, weights)[0]
        if price < 0.3 and _eco_rng.random() < 0.8:         # 底値帯(0.3〜0.9)より下に落ちたら、小さく反発しやすい
            nxt = 1
        elif price < 0.9 and nxt == 2 and _eco_rng.random() < 0.75:   # 底値帯では暴落しにくい(下に抜けるのはまれ)
            nxt = 0
        ln, pct, _ = ECO_HR_MODES[nxt]
        left = _eco_rng.randint(*ln)
        p = _eco_rng.uniform(*pct) * ECO_STOCK_WEAK
        if nxt == 1 and _eco_rng.random() < ECO_HR_JACKPOT:  # まれに大化け(短時間で+150%〜+400%。そのあとは崩れやすい)
            left = _eco_rng.randint(*ECO_HR_JACKPOT_LEN)
            p = _eco_rng.uniform(*ECO_HR_JACKPOT_PCT) * ECO_STOCK_WEAK
        if nxt == 2:                                        # 暴落: 合計で p(40〜80%)下がる
            mu = (1 - p) ** (1 / left) - 1
        elif nxt in (1, 3):                                 # 急騰・フェイント: 合計で p 上がる
            mu = (1 + p) ** (1 / left) - 1
        else:
            mu = 0.0
        st["hr_mode"], st["hr_left"], st["hr_mu"] = nxt, left, mu
    st["hr_left"] = int(st["hr_left"]) - 1
    mode = int(st.get("hr_mode", 0))
    drift = float(st.get("hr_mu", 0)) + _eco_rng.gauss(0, ECO_HR_MODES[mode][2] * ECO_STOCK_WEAK)
    if mode == 0:
        drift -= 0.001 + (0.004 * math.log(ratio) if ratio > 1 else 0.0)   # 横ばいでも少しずつ下がる(初期価格より上なら強く引き戻す)
    if mode == 2 and price < 0.3 and drift < 0:             # 暴落中でも0.3を割ったら止める
        st["hr_left"] = 0
        drift = 0.0
    if mode == 0 and price < 0.9:                           # 底値帯では横ばい時に0.3〜0.9へ戻す
        drift += 0.002 if price >= 0.3 else 0.008
    if mode in (0, 1) and _eco_rng.random() < 0.004:        # ときどき突発的な急落(上振れは少ない)
        drift += _eco_rng.choice((-1, -1, -1, 1)) * _eco_rng.uniform(0.15, 0.35) * ECO_STOCK_WEAK
    return max(-0.6, drift)


ECO_STOCK_FAST = {"YOLO", "MOON"}    # 1秒株: 1秒ごとに大きく動く(基準価格へ強く回帰する)
ECO_STOCK_GEN_CODES_A = ("AZS", "BLT", "CMR", "DVN", "EAS", "FUJ", "GRN", "HRT", "IRS", "JPT", "KGA", "LUN", "MIR", "NEO", "ORA",
                         "PLS", "QRT", "RGN", "SGM", "TPZ", "ULT", "VRD", "WNG", "EXI", "YTB")
ECO_STOCK_GEN_CODES_B = ("TK", "GM", "FD", "EN", "BK", "SP", "TR", "MD", "CN", "AG", "ST", "CH", "MM", "IN", "RT",
                         "NS", "ES", "VL", "TC", "RB")
ECO_STOCK_GEN_NAMES_A = ("アルファ", "ブルーノ", "コスモ", "ディーン", "エース", "フジミ", "グリーン", "ハート", "アイリス", "ジュピター",
                         "キング", "ルナ", "ミラージュ", "ネオ", "オーロラ", "パルス", "クォーツ", "レジン", "シグマ", "トパーズ",
                         "ウルトラ", "ヴェルデ", "ウィング", "エクシア", "ヨツバ")
ECO_STOCK_GEN_NAMES_B = ("テック", "ゲームズ", "フーズ", "エナジー", "銀行", "スペース", "トランスポート", "メディカル", "建設", "ネットワーク",
                         "リテール", "ファーム", "スチール", "ケミカル", "メディア", "保険", "不動産", "トラベル", "アパレル", "ロボティクス")


def _eco_stock_defaults() -> list:
    """既定の銘柄一覧(6+494=500銘柄)。初回アクセス時に市場を作るときだけ使う"""
    out = list(ECO_STOCK_DEFAULT)
    seen = {s for s, _, _ in out}
    for i, a in enumerate(ECO_STOCK_GEN_NAMES_A):
        for j, b in enumerate(ECO_STOCK_GEN_NAMES_B):
            sym = ECO_STOCK_GEN_CODES_A[i] + ECO_STOCK_GEN_CODES_B[j]
            if sym in seen:
                continue
            seen.add(sym)
            out.append((sym, f"{a}{b}", _eco_rng.randint(80, 3000)))
    return out


def _stock_step(sym: str, st: dict) -> None:
    """銘柄1ステップ進める(通常: 5秒 / 1秒株: 1秒)。激しく上がったり下がったりする"""
    floor = ECO_HR_FLOOR if st.get("hr") else 1.0
    price = max(floor, float(st.get("price", 100)))
    if st.get("fast"):
        # 1秒株: 大きく動き、基準価格へ強く回帰する(暴落・暴騰を繰り返す)
        base = float(st.get("base", 0)) or price
        drift = _eco_rng.gauss(0, 0.07 * ECO_STOCK_WEAK) + (base - price) / base * 0.6
        if _eco_rng.random() < 0.03:
            drift += _eco_rng.choice((-1, 1)) * _eco_rng.uniform(0.15, 0.4) * ECO_STOCK_WEAK
    elif st.get("hr"):
        drift = _hr_drift(st, price)                 # ハイリスク株: 暴落・フェイント・急騰を繰り返す
    else:
        # トレンド成分: たまに方向が切り替わり、数分間同じ方向に流れる(上昇/下落の波を作る)
        tr = float(st.get("tr", 0))
        if _eco_rng.random() < 0.05:                 # トレンドの方向転換(約100秒ごと)
            tr = _eco_rng.choice((-1, 1)) * _eco_rng.uniform(0.0008, 0.004) * ECO_STOCK_WEAK
        tr *= 0.94
        st["tr"] = tr
        drift = tr + _eco_rng.gauss(0, 0.006 * ECO_STOCK_WEAK)
        if _eco_rng.random() < 0.004:                # ときどき急騰/急落(6〜20%)
            drift += _eco_rng.choice((-1, 1)) * _eco_rng.uniform(0.06, 0.20) * ECO_STOCK_WEAK
    price = min(ECO_PRICE_MAX, max(floor, price * (1 + drift)))
    st["price"] = price
    hist = st.setdefault("hist", [])
    hist.append(round(price, 4))
    del hist[:-ECO_STOCK_HIST]
    st["steps"] = int(st.get("steps", 0)) + 1
    if st["steps"] % 60 == 0:            # 60ステップ(5分)ごとに5分足を記録
        hh = st.setdefault("hh", [])
        hh.append(round(price, 4))
        del hh[:-ECO_STOCK_HH_MAX]


def eco_market(gid: int) -> dict:
    """サーバーの株市場を取得し、最新の状態まで進める。無ければ既定の銘柄を作る"""
    g = eco.guild(gid)
    mk = g.setdefault("stocks", {})
    if not mk:
        for sym, name, p in _eco_stock_defaults():
            mk[sym] = {"name": name, "price": p, "open": p, "day": _today(), "t": time.time(), "hist": [], "hh": [], "dd": [], "steps": 0,
                       "base": p, "fast": 1 if sym in ECO_STOCK_FAST else 0}
    elif len(mk) < 400:
        # v2.2以前の小さな市場を、約500銘柄へ拡張する(既存銘柄の価格はそのまま)
        for sym, name, p in _eco_stock_defaults():
            if sym not in mk:
                mk[sym] = {"name": name, "price": p, "open": p, "day": _today(), "t": time.time(), "hist": [], "hh": [], "dd": [], "steps": 0,
                       "base": p, "fast": 1 if sym in ECO_STOCK_FAST else 0}
    # 廃止した銘柄(ECO_STOCK_RETIRED)を、サーバーごとに1回だけ取り除く
    purged = g.setdefault("stock_purged", [])
    for sym in ECO_STOCK_RETIRED:
        if sym in purged:
            continue
        mk.pop(sym, None)
        for rec in g.get("users", {}).values():
            if isinstance(rec.get("stocks"), dict):
                rec["stocks"].pop(sym, None)
        purged.append(sym)
        eco.save()
    # ハイリスク株を、サーバーごとに最初の1回だけ追加する(管理者が削除した銘柄は復活しない)
    hr_done = g.setdefault("hr_init", [])
    for sym, name, p in _eco_hr_defaults():
        if sym not in mk and sym not in hr_done:
            mk[sym] = {"name": name, "price": float(p), "open": float(p), "day": _today(), "t": time.time(), "hist": [], "hh": [], "dd": [], "steps": 0,
                       "base": float(p), "fast": 0, "hr": 1}
            hr_done.append(sym)
            eco.save()
    now, moved = time.time(), False
    today = _today()      # 銘柄ごとに何度も計算しない(500銘柄×数回の日付整形が地味に重い)
    for sym, st in mk.items():
        if "rise" in st:      # 廃止した上昇株機能: 保存済みの旧データ(RTAZ)を、現在の価格のまま通常株へ変換する
            for k in ("rise", "trend", "cr_left", "cr_depth", "cr_rec", "cr_f", "cr_tgt", "cr_tl", "cr_gap", "cr_count", "wob"):
                st.pop(k, None)
            st["base"] = float(st.get("price", 100)) or 100.0
            st["t"] = now
            moved = True
        st.setdefault("open", st.get("price", 100))
        st.setdefault("day", today)
        st.setdefault("hist", [])
        st.setdefault("hh", [])
        st.setdefault("dd", [])
        st.setdefault("steps", 0)
        if st["day"] != today:
            dd = st.setdefault("dd", [])
            base_px = st.get("price", 0)
            dd.append(round(float(base_px), 2))   # 前日の終値を日足に記録
            del dd[:-ECO_STOCK_DAYS]
            st["day"], st["open"] = today, base_px
            moved = True
        t = float(st.get("t") or now)
        steps = min(int((now - t) // ECO_STOCK_STEP), ECO_STOCK_MAX_STEPS)
        if steps > 0:
            for _ in range(steps * (5 if st.get("fast") else 1)):
                _stock_step(sym, st)
            st["t"] = now
            moved = True
    if moved:
        eco.save()
    return mk


def eco_stock_chg(st: dict) -> float:
    """本日の始値からの変化率(%)"""
    op = float(st.get("open") or st.get("price") or 1)
    return (float(st.get("price", op)) - op) / op * 100


def eco_stock_chg5(st: dict) -> float:
    """直近5分の変化率(%)。「最もホット」の並び替えに使う。履歴が5分に足りない銘柄は、ある分だけで計算する"""
    h = st.get("hist") or []
    price = float(st.get("price", 0) or 0)
    if len(h) < 2 or price <= 0:
        return 0.0
    n = 300 if st.get("fast") else 60                  # 5分 = 通常は5秒足×60本 / 1秒株は1秒足×300本
    ref = float(h[-n - 1] if len(h) > n else h[0])
    return (price - ref) / ref * 100 if ref > 0 else 0.0


_holders_cache: dict = {}


def eco_stock_holders(gid: int) -> dict:
    """各銘柄の保有者数(人気順の指標)。全ユーザーを走査するので、5秒間は結果を使い回す(表示用なので多少古くてよい)"""
    c = _holders_cache.get(gid)
    if c and time.monotonic() - c[0] < 5:
        return c[1]
    res = _eco_stock_holders_calc(gid)
    _holders_cache[gid] = (time.monotonic(), res)
    return res


def _eco_stock_holders_calc(gid: int) -> dict:
    holders: dict = {}
    for rec in eco.guild(gid)["users"].values():
        for sym, h in (rec.get("stocks") or {}).items():
            if isinstance(h, dict) and int(h.get("n", 0)) > 0:
                holders[sym] = holders.get(sym, 0) + 1
    return holders


def eco_market_rows(gid: int, q: str = "", sort: str = "popular") -> list:
    """市場一覧を検索・並び替えする。sort: popular(人気)/hot(直近5分の変動大)/gainer/loser/high/low/name"""
    mk = eco_market(gid)
    holders = eco_stock_holders(gid)
    q = (q or "").strip().lower()
    rows = []
    for sym, st in mk.items():
        if q and q not in sym.lower() and q not in st.get("name", "").lower():
            continue
        rows.append({"sym": sym, "name": st.get("name", ""), "price": round(float(st["price"]), 4),
                     "chg": round(eco_stock_chg(st), 2), "chg5": round(eco_stock_chg5(st), 2), "holders": holders.get(sym, 0),
                     "fast": 1 if st.get("fast") else 0, "soldout": 1 if st.get("soldout") else 0,
                     "hist": [x for x in st.get("hist", [])][-60:]})
    if sort == "hot":                                  # 最もホット = 直近5分の変動(上がっても下がっても大きい順)
        rows.sort(key=lambda r: (-abs(r["chg5"]), r["sym"]))
    elif sort == "gainer":
        rows.sort(key=lambda r: (-r["chg"], r["sym"]))
    elif sort == "loser":
        rows.sort(key=lambda r: (r["chg"], r["sym"]))
    elif sort == "high":
        rows.sort(key=lambda r: (-r["price"], r["sym"]))
    elif sort == "low":
        rows.sort(key=lambda r: (r["price"], r["sym"]))
    elif sort == "name":
        rows.sort(key=lambda r: r["sym"])
    else:  # popular
        rows.sort(key=lambda r: (-r["holders"], -abs(r["chg"]), r["sym"]))
    return rows


def eco_stock_line(sym: str, st: dict) -> str:
    ch = eco_stock_chg(st)
    arrow = "🔴" if ch < -0.05 else ("🟢" if ch > 0.05 else "⚪")
    return f"{arrow} `{sym}` {st.get('name', '')} — **{float(st['price']):,.2f}** ({ch:+.2f}%)"


def eco_portfolio(gid: int, rec: dict) -> tuple:
    """((銘柄, 株数, 平均単価, 現在価値, 含み損益), ...) のリストと合計評価額を返す"""
    mk = eco_market(gid)
    rows, total = [], 0
    for sym, h in rec.get("stocks", {}).items():
        st = mk.get(sym)
        if not st or not isinstance(h, dict) or h.get("n", 0) <= 0:
            continue
        n, cost = int(h["n"]), float(h.get("cost", 0))
        price, value = float(st["price"]), float(st["price"]) * n
        rows.append((sym, st.get("name", sym), n, cost, value, value - cost * n))
        total += value
    return rows, total


# ───────────────────────── アイテム ─────────────────────────

def eco_iname(it: dict) -> str:
    return f"{it.get('emoji') or '📦'} {it['name']}"


def eco_item(gid: int, iid: str) -> dict:
    it = eco.guild(gid)["items"].get(iid)
    if not it:
        raise SrvAdmError("そのアイテムはありません。候補から選ぶか、ショップで名前を確認してください。")
    for k, v in ECO_ITEM_DEFAULT.items():
        it.setdefault(k, copy.deepcopy(v))
    return it


def eco_find_item(gid: int, text: str, strict: bool = False) -> str:
    """ID・名前(完全一致 → 部分一致が1件だけのとき)からアイテムIDを探す。strict=True は完全一致のみ(移行時の取り違え防止)"""
    items = eco.guild(gid)["items"]
    t = (text or "").strip()
    if t in items:
        return t
    low = t.lower()
    for iid, it in items.items():
        if it["name"].lower() == low:
            return iid
    if strict:
        raise SrvAdmError("一致するアイテムがありません。")
    hits = [iid for iid, it in items.items() if low and (low in it["name"].lower() or low in iid)]
    if len(hits) == 1:
        return hits[0]
    raise SrvAdmError("そのアイテムが見つからないか、候補が複数あります。入力欄の候補から選んでください。")


def eco_give_item(rec: dict, iid: str, n: int) -> None:
    rec["items"][iid] = min(ECO_HAVE_MAX, rec["items"].get(iid, 0) + n)


def eco_remove_item(rec: dict, iid: str, n: int) -> None:
    if n <= 0 or rec["items"].get(iid,0)<n:
        raise SrvAdmError("所持数が不足しています。")
    left = rec["items"].get(iid, 0) - n
    if left > 0:
        rec["items"][iid] = left
    else:
        rec["items"].pop(iid, None)


def eco_roll_loot(loot: list) -> dict:
    """チェストの景品を重み付きで1つ選ぶ"""
    weights = [max(1, int(x.get("w", 1))) for x in loot]
    return _eco_rng.choices(loot, weights=weights, k=1)[0]


def eco_buy(g: discord.Guild, m: discord.Member, iid: str, n: int) -> str:
    it = eco_item(g.id, iid)
    if it["price"] <= 0:
        raise SrvAdmError("このアイテムは購入できません。")
    if it["stock"] == 0:
        raise SrvAdmError("このアイテムは売り切れです。")
    if it["stock"] > 0 and n > it["stock"]:
        raise SrvAdmError(f"在庫が足りません。(残り {it['stock']}個)")
    rec = eco.user(g.id, m.id)
    if rec["items"].get(iid, 0) + n > ECO_HAVE_MAX:
        raise SrvAdmError("持てる上限を超えます。")
    cost = it["price"] * n
    with _trade(g.id,[m.id],item=iid):
        if not eco_take(g.id, m.id, cost):
            raise SrvAdmError(f"所持金が足りません。(必要 {eco_fmt(g.id, cost)} / 所持金 {eco_fmt(g.id, rec['bal'])})")
        if it["stock"] > 0:
            it["stock"] -= n
        eco_give_item(rec, iid, n)
        eco.save()
        return f"🛒 {eco_iname(it)} を **{n}個** 購入しました。(-{eco_fmt(g.id, cost)} / 残高 {eco_fmt(g.id, rec['bal'])})"

def eco_sell(g: discord.Guild, m: discord.Member, iid: str, n: int) -> str:
    it = eco_item(g.id, iid)
    if it["sell"] <= 0:
        raise SrvAdmError("このアイテムは売却できません。")
    rec = eco.user(g.id, m.id)
    if rec["items"].get(iid, 0) < n:
        raise SrvAdmError(f"持っている数が足りません。(所持 {rec['items'].get(iid, 0)}個)")
    with _trade(g.id,[m.id]):
        eco_remove_item(rec, iid, n)
        got = eco_change(g.id, m.id, it["sell"] * n)
        return f"💱 {eco_iname(it)} を **{n}個** 売却しました。(+{eco_fmt(g.id, got)} / 残高 {eco_fmt(g.id, rec['bal'])})"


# ───────────────────────── ブラックジャック・ルーレット・じゃんけんの計算 ─────────────────────────

BJ_SUITS = "♠♥♦♣"
BJ_RANKS = ("A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K")

# ── ブラックジャックの難易度(ナーフ設定) ──
BJ_DECKS = 6                 # 1ゲームで使うデッキ数(1だと残りカードが読みやすくプレイヤー有利)
BJ_NATURAL_NUM = 11          # 天然ブラックジャックの配当 = 賭け金 × NUM/DEN (11/10 = 1.1倍。元は 3/2 = 1.5倍 → 6/5)
BJ_NATURAL_DEN = 10
BJ_DEALER_HITS_SOFT_17 = True  # True: ディーラーはソフト17(Aを11と数えた17)でもヒットする
BJ_NATURAL_TEXT = f"{BJ_NATURAL_NUM / BJ_NATURAL_DEN:g}倍"


# ── 連続プレイすると運が悪くなる仕組み(ブラックジャック・コインフリップ。画面には表示しない) ──
LUCK_RESET_SEC = 300         # 最後にプレイしてからこの秒数あくと、連続カウントがリセットされる
_luck_streak: dict = {}      # {(ゲーム名, サーバーID, ユーザーID): [連続ゲーム数, 最後にプレイした時刻]}


def luck_register(kind: str, gid: int, uid: int, window: float = LUCK_RESET_SEC) -> int:
    """ゲーム開始を記録して、連続ゲーム数(1=連続ではない)を返す"""
    now = time.time()
    rec = _luck_streak.get((kind, gid, uid))
    if rec is None or now - rec[1] > window:
        rec = [0, now]
    rec[0] += 1
    rec[1] = now
    _luck_streak[(kind, gid, uid)] = rec
    if len(_luck_streak) > 8000:
        for k in [k for k, v in _luck_streak.items() if now - v[1] > LUCK_RESET_SEC + 3600]:
            _luck_streak.pop(k, None)
    return rec[0]


# ブラックジャック: 2連続目から必ず発動(確率ではない)。連続回数ごとの強さ = (引き直す下限の合計, 引き直し回数, ディーラーがバストするときの引き直し回数, 最初の2枚目だけに効かせるか)
#   2連続目: 最初から21(ブラックジャック)になる手だけ避ける / 3連続目: 21になる好カードを引き直し / 4連続目: 20以上を引き直し / 5連続目以降(上限): 20以上を最大2回
#   勝率は通常(約43%)に対して約 41% / 38% / 33% / 31%、期待値は約 -7% / -15% / -27% / -33%(通常は約 -2〜-3%)
BJ_LUCK_LEVELS = ((21, 1, 1, True), (21, 1, 1, False), (20, 1, 1, False), (20, 2, 2, False))
BJ_BASE_LUCK = (22, 0, 1, False)   # 連続でない1戦目: プレイヤーの引き直しなし。ディーラーはバストするカードを1回だけ引き直す
# ソロはクールタイムが5分あるので、クールタイムが明けてからさらに LUCK_RESET_SEC 以内に遊べば連続とみなす
BJ_SOLO_WINDOW = lambda: ECO_BJ_CD + LUCK_RESET_SEC


def bj_register_game(gid: int, uid: int, solo: bool) -> tuple:
    """ゲーム開始を記録して (連続ゲーム数, 不運設定 or None) を返す"""
    n = luck_register("bj", gid, uid, BJ_SOLO_WINDOW() if solo else LUCK_RESET_SEC)
    if n < 2:
        return n, BJ_BASE_LUCK
    return n, BJ_LUCK_LEVELS[min(n - 2, len(BJ_LUCK_LEVELS) - 1)]


def bj_draw_player(deck: list, hand: list, luck: Optional[tuple]) -> str:
    """プレイヤーのカードを1枚引く。不運設定があると、好カード(合計が下限〜21になるカード)は引き直しになる"""
    c = deck.pop()
    if luck:
        lo, k, _, first_only = luck
        if first_only and len(hand) != 1:   # 最初の2枚目だけに効く設定(=最初から21になる手だけ避ける)
            return c
        for _ in range(k):
            if not deck or not (lo <= bj_value(hand + [c]) <= 21):
                break
            deck.insert(_eco_rng.randrange(len(deck)), c)
            c = deck.pop()
    return c


def bj_draw_dealer(deck: list, dealer: list, bust_redraws: int = 0) -> str:
    c = deck.pop()
    for _ in range(bust_redraws):
        if not deck or bj_value(dealer + [c]) <= 21:
            break
        deck.insert(_eco_rng.randrange(len(deck)), c)
        c = deck.pop()
    return c


# コインフリップ(ルーレットも同じ割合を使う): 連続回数ごとの勝率(1回目, 2連続目, 3連続目以降=下限)
CF_LUCK_WIN = (0.50, 0.45, 0.35)


def cf_win_chance(gid: int, uid: int) -> float:
    n = luck_register("cf", gid, uid)
    return CF_LUCK_WIN[min(n - 1, len(CF_LUCK_WIN) - 1)]


def bj_new_deck() -> list:
    deck = [r + s for _ in range(BJ_DECKS) for s in BJ_SUITS for r in BJ_RANKS]
    _eco_rng.shuffle(deck)
    return deck


def bj_dealer_must_hit(hand: list) -> bool:
    """ディーラーがもう1枚引くべきか"""
    v = bj_value(hand)
    if v < 17:
        return True
    return v == 17 and BJ_DEALER_HITS_SOFT_17 and _bj_is_soft(hand)


def _bj_is_soft(hand: list) -> bool:
    total, aces = 0, 0
    for c in hand:
        r = c[:-1]
        if r == "A":
            aces += 1
            total += 11
        elif r in ("J", "Q", "K"):
            total += 10
        else:
            total += int(r)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return aces > 0 and total <= 21


def bj_value(hand: list) -> int:
    total, aces = 0, 0
    for c in hand:
        r = c[:-1]
        if r == "A":
            aces += 1
            total += 11
        elif r in ("J", "Q", "K"):
            total += 10
        else:
            total += int(r)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def bj_is_natural(hand: list) -> bool:
    return len(hand) == 2 and bj_value(hand) == 21


def bj_payout(bet: int, hand: list, dealer: list) -> int:
    """戻ってくる金額(賭け金を含む)。0なら負け"""
    pv, dv = bj_value(hand), bj_value(dealer)
    if pv > 21:
        return 0
    pn, dn = bj_is_natural(hand), bj_is_natural(dealer)
    if pn and dn:
        return bet
    if pn:
        return bet + max(1, bet * BJ_NATURAL_NUM // BJ_NATURAL_DEN)
    if dn:
        return 0
    if dv > 21 or pv > dv:
        return bet * 2
    if pv == dv:
        return bet
    return 0


ROULETTE_RED = frozenset({1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36})
ROULETTE_CHOICES = {"red": "🔴 赤 (2倍)", "black": "⚫ 黒 (2倍)", "odd": "奇数 (2倍)", "even": "偶数 (2倍)",
                    "low": "1〜18 (2倍)", "high": "19〜36 (2倍)", "d1": "1〜12 (3倍)", "d2": "13〜24 (3倍)", "d3": "25〜36 (3倍)"}


def roulette_color(n: int) -> str:
    return "🟢" if n == 0 else ("🔴" if n in ROULETTE_RED else "⚫")


def roulette_mult(spin: int, choice: Optional[str], number: Optional[int]) -> int:
    """賭け金に対する戻りの倍率(賭け金を含む)。0なら負け。数字ぴったりは36倍"""
    if number is not None:
        return 36 if spin == number else 0
    if spin == 0:
        return 0
    if choice == "red":
        return 2 if spin in ROULETTE_RED else 0
    if choice == "black":
        return 2 if spin not in ROULETTE_RED else 0
    if choice == "odd":
        return 2 if spin % 2 == 1 else 0
    if choice == "even":
        return 2 if spin % 2 == 0 else 0
    if choice == "low":
        return 2 if 1 <= spin <= 18 else 0
    if choice == "high":
        return 2 if 19 <= spin <= 36 else 0
    if choice in ("d1", "d2", "d3"):
        k = int(choice[1])
        return 3 if (k - 1) * 12 < spin <= k * 12 else 0
    return 0


ROULETTE_EVEN_MONEY = frozenset({"red", "black", "odd", "even", "low", "high"})


def roulette_return(bet: int, spin: int, choice: Optional[str], number: Optional[int]) -> int:
    """戻ってくる金額(賭け金を含む)。0が出たとき、2倍の賭け(赤黒・奇偶・前半後半)は賭け金の半分が戻ってくる"""
    mult = roulette_mult(spin, choice, number)
    if mult:
        return bet * mult
    if spin == 0 and number is None and choice in ROULETTE_EVEN_MONEY:
        return bet // 2
    return 0


# ルーレット: 連続回数ごとの「当たりやすさ」(通常に対する倍率)。1回目は通常、2連続目は約9割、3連続目以降は
# 2倍の賭け(赤・黒など)の勝率が30%になる倍率で下げ止まる。数字ぴったり・3倍の賭けも同じ倍率で下がる(=マッピング)
RT_LUCK_FACTOR = (1.0, 0.9, 0.30 / (18 / 37))


def roulette_spin(gid: int, uid: int, choice: Optional[str], number: Optional[int]) -> int:
    """出目を決める。1回目は通常どおり。連続プレイ(5分以内)だと当たりにくくなり、3連続目以降は赤・黒などの勝率が30%で下げ止まる"""
    n = luck_register("rt", gid, uid)
    f = RT_LUCK_FACTOR[min(n - 1, len(RT_LUCK_FACTOR) - 1)]
    spin = _eco_rng.randint(0, 36)
    if f < 1 and roulette_mult(spin, choice, number) > 0 and _eco_rng.random() > f:
        losing = [x for x in range(37) if roulette_mult(x, choice, number) == 0]
        if losing:
            spin = _eco_rng.choice(losing)
    return spin


RPS_HANDS = ("✊ グー", "✌️ チョキ", "✋ パー")


def rps_cmp(a: int, b: int) -> int:
    """a が勝てば 1、負ければ -1、あいこは 0"""
    d = (a - b) % 3
    return 0 if d == 0 else (1 if d == 2 else -1)


# ───────────────────────── 移行(インポート)用の読み取り ─────────────────────────

ECO_MONEY_KEYS = ("balance", "money", "coins", "coin", "cash", "wallet", "gold", "amount", "points", "total")
ECO_ITEMS_KEYS = ("items", "inventory", "inv")


def _eco_items_from(raw) -> dict:
    """{名前orID: 個数} / [{id|name, amount|count}] / "sword:2;potion:1" を {名前orID: 個数} にそろえる"""
    out: dict = {}
    if isinstance(raw, dict):
        pairs = list(raw.items())
    elif isinstance(raw, list):
        pairs = []
        for x in raw:
            if isinstance(x, dict):
                k = _pick(x, ("id", "item", "name", "item_id"))
                n = _pick(x, ("amount", "count", "quantity", "qty", "n"))
                pairs.append((k, 1 if n is None else n))
            elif isinstance(x, str):
                pairs.append((x, 1))
    elif isinstance(raw, str) and raw.strip():
        pairs = []
        for part in re.split(r"[;|]", raw):
            if ":" in part:
                k, _, n = part.rpartition(":")
                pairs.append((k, n))
            elif part.strip():
                pairs.append((part, 1))
    else:
        return out
    for k, n in pairs:
        try:
            n = int(float(n))
        except (ValueError, TypeError):
            continue
        k = str(k).strip() if k is not None else ""
        if k and n > 0:
            out[k] = out.get(k, 0) + n
    return out


def parse_eco_rows(rows: list) -> dict:
    """行の一覧を {ユーザーID: {"bal": 所持金 or None, "items": {名前orID: 個数}}} にする(列名はゆるく解釈)"""
    out = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        raw = _pick(row, LV_ID_KEYS)
        if raw is None and isinstance(row.get("user"), dict):
            raw = row["user"].get("id")
        if raw is None:
            raw = row.get("user")
        try:
            uid = int(str(raw).strip())
        except (ValueError, TypeError):
            continue
        bal = _pick(row, ECO_MONEY_KEYS)
        try:
            bal = max(0, min(ECO_MAX, int(float(bal)))) if bal is not None else None
        except (ValueError, TypeError):
            bal = None
        items = {}
        for k in ECO_ITEMS_KEYS:
            if row.get(k) not in (None, ""):
                items = _eco_items_from(row[k])
                break
        if bal is None and not items:
            continue
        out[uid] = {"bal": bal, "items": items}
    return out


def _eco_load_rows(name: str, data: bytes):
    text = data.decode("utf-8-sig", errors="replace")
    if name.lower().endswith(".json") or text.lstrip()[:1] in ("[", "{"):
        j = json.loads(text)
        if isinstance(j, dict):
            for k in ("players", "users", "members", "data", "balances", "economy", "leaderboard"):
                if isinstance(j.get(k), list):
                    return j[k]
                if isinstance(j.get(k), dict):
                    j = j[k]
                    break
            return [{"id": k, **(v if isinstance(v, dict) else {"balance": v})} for k, v in j.items()]
        return j
    return list(csv.DictReader(io.StringIO(text)))


def parse_eco_file(name: str, data: bytes) -> dict:
    return parse_eco_rows(_eco_load_rows(name, data))


def parse_eco_item_file(name: str, data: bytes) -> dict:
    """ショップのアイテム一覧(CSV/JSON)を {ID: アイテム設定} にする"""
    rows = _eco_load_rows(name, data)
    if isinstance(rows, dict):
        rows = [{"id": k, **v} for k, v in rows.items() if isinstance(v, dict)]
    out, seq = {}, 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        nm = _pick(row, ("name", "title", "item"))
        if not nm:
            continue
        iid = str(_pick(row, ("id", "item_id", "key")) or "").strip().lower()
        if not ECO_ID_RE.fullmatch(iid or ""):
            seq += 1
            iid = f"imp{seq}"
            while iid in out:
                seq += 1
                iid = f"imp{seq}"

        def num(keys, default=0):
            v = _pick(row, keys)
            try:
                return max(0, min(ECO_MAX, int(float(v)))) if v is not None else default
            except (ValueError, TypeError):
                return default
        kind = str(_pick(row, ("kind", "type")) or "normal").strip().lower()
        it = copy.deepcopy(ECO_ITEM_DEFAULT)
        it.update(name=str(nm).strip()[:30], emoji=str(_pick(row, ("emoji", "icon")) or "📦").strip()[:8] or "📦",
                  desc=str(_pick(row, ("desc", "description")) or "")[:200],
                  price=num(("price", "cost", "buy", "buy_price")), sell=num(("sell", "sell_price")),
                  kind=kind if kind in ECO_KINDS else "normal", stock=num(("stock",), -1) if _pick(row, ("stock",)) is not None else -1,
                  cooldown=num(("cooldown",)), duration=num(("duration",)), value=num(("value",)))
        out[iid] = it
    return out

# ───────────────────────── メンバー用コマンド ─────────────────────────

def eco_rank_of(g: discord.Guild, uid: int) -> Optional[int]:
    return next((i for i, (m, _) in enumerate(eco_board(g), 1) if m.id == uid), None)


def _eco_not_bot(m) -> None:
    if m.bot:
        raise SrvAdmError("BOTは対象にできません。")


@bot.tree.command(name="balance", description="所持金の残高を表示します")
@app_commands.describe(user="対象ユーザー(省略すると自分)")
@app_commands.guild_only()
@lg_guard
async def balance_cmd(interaction: discord.Interaction, user: Optional[discord.Member] = None):
    g, m = interaction.guild, user or interaction.user
    _eco_not_bot(m)
    rec = eco.peek(g.id, m.id)
    pos = eco_rank_of(g, m.id)
    e = make_embed(f"💰 {m.display_name} の所持金", f"**{eco_fmt(g.id, rec['bal'])}**", YELLOW)
    e.set_thumbnail(url=m.display_avatar.url)
    if eco.cfg(g.id).get("rank_include_stocks", True):
        _, total = eco_portfolio(g.id, rec)
        e.add_field(name="📈 総資産(株込み)", value=eco_fmt(g.id, int(rec['bal']) + int(total)) + f"(株評価 {eco_fmt(g.id, int(total))})", inline=False)
    if debt := eco_debt_text(g.id, rec):
        e.add_field(name="🏦 借金", value=debt.split("\n")[0], inline=False)
        e.set_footer(text="`/loan repay` で返済・収入(/daily /work など)で自動返済されます。")
    else:
        e.set_footer(text=f"サーバー内 {pos}位" if pos else "ランキング圏外")
    await interaction.response.send_message(embed=e, allowed_mentions=NONE)


@bot.tree.command(name="daily", description="1日1回のデイリー報酬を受け取ります")
@app_commands.guild_only()
@lg_guard
async def daily_cmd(interaction: discord.Interaction):
    g, m = interaction.guild, interaction.user
    c, rec = eco.cfg(g.id), eco.user(g.id, m.id)
    today = _today()
    if rec["daily"] == today:
        raise SrvAdmError(f"今日のデイリーは受け取り済みです。次は <t:{eco_next_jst_midnight()}:R>(日本時間0時)に受け取れます。")
    now_jst = datetime.now(JST)
    yesterday = (now_jst - timedelta(days=1)).strftime("%Y-%m-%d")
    saved = False
    if rec["daily"] == yesterday:
        streak = rec["streak"] + 1
    elif (rec["daily"] == (now_jst - timedelta(days=2)).strftime("%Y-%m-%d") and rec["streak"] >= 3
          and rec.get("grace", "") < (now_jst - timedelta(days=14)).strftime("%Y-%m-%d")):
        streak, saved, rec["grace"] = rec["streak"] + 1, True, today   # 1日抜けても連続は切れない(14日に1回)
    else:
        streak = 1
    weekly = c["daily_amount"] * min(streak // 7, 5) if streak % 7 == 0 else 0   # 7日ごと: 基本報酬×(週数・最大5倍)
    base = c["daily_amount"] + min(streak - 1, c["daily_streak_cap"]) * c["daily_streak_bonus"] + weekly
    mult = eco_mult(rec)
    rec["daily"], rec["streak"] = today, streak
    got = eco_change(g.id, m.id, int(base * mult))
    e = make_embed("🎁 デイリー報酬", f"**+{eco_fmt(g.id, got)}** を受け取りました!", GREEN)
    e.add_field(name="連続受け取り", value=f"{streak}日" + (f"(ボーナス +{eco_fmt(g.id, min(streak - 1, c['daily_streak_cap']) * c['daily_streak_bonus'])})" if streak > 1 else ""))
    if weekly:
        e.add_field(name="週間ボーナス", value=f"+{eco_fmt(g.id, weekly)}({streak}日達成)")
    if saved:
        e.add_field(name="連続キープ", value="昨日を抜けましたが、連続は切れませんでした。(次の救済は14日後)")
    if mult > 1:
        e.add_field(name="ブースト", value=f"×{mult:.2f}(収入)")
    e.add_field(name="残高", value=eco_fmt(g.id, rec["bal"]))
    e.set_footer(text=f"次の週間ボーナスまであと {7 - streak % 7} 日 / 日本時間0時以降に受け取れます。")
    await interaction.response.send_message(embed=e)


@bot.tree.command(name="work", description="お仕事クイズに正答して、お金を稼ぎます(3分ごと。失敗すると半額)")
@app_commands.guild_only()
@lg_guard
async def work_cmd(interaction: discord.Interaction):
    g, m = interaction.guild, interaction.user
    c, rec = eco.cfg(g.id), eco.user(g.id, m.id)
    now = time.time()
    ready = rec["work"] + c["work_cooldown"]
    if ready > now:
        raise SrvAdmError(f"まだ休憩中です。<t:{int(ready)}:R> にまた働けます。")
    rec["work"] = now
    eco.save()
    task = _work_task()
    view = WorkView(g, m, task)
    e = make_embed(f"💼 お仕事: {_eco_rng.choice(ECO_JOBS)}", task["text"] + "\n\n**15秒以内に正しいボタンを押してください!**\n成功でフル報酬・失敗(誤り/時間切れ)は半額です。", YELLOW)
    await interaction.response.send_message(embed=e, view=view)
    try:
        view.message = await interaction.original_response()
    except discord.HTTPException:
        pass


WORK_EMOJIS = ("🔧", "📦", "🧹", "📌", "✏️", "🪣", "🔨", "🧽", "🛒", "🧲")


def _work_task() -> dict:
    """/work のミニクイズ(計算か、絵文字の数え)を1つ作る"""
    if _eco_rng.random() < 0.5:
        a, b = _eco_rng.randint(3, 19), _eco_rng.randint(2, 19)
        if _eco_rng.random() < 0.5:
            ans, text = a + b, f"**{a} + {b}** の答えは?"
        else:
            a, b = max(a, b), min(a, b)
            ans, text = a - b, f"**{a} − {b}** の答えは?"
    else:
        target = _eco_rng.choice(WORK_EMOJIS)
        others = [e for e in WORK_EMOJIS if e != target]
        ans = _eco_rng.randint(3, 9)
        parts = [target] * ans + [_eco_rng.choice(others) for _ in range(_eco_rng.randint(8, 16))]
        _eco_rng.shuffle(parts)
        text = f"次の中に **{target}** はいくつありますか?\n\n{''.join(parts)}"
    opts = {ans}
    while len(opts) < 4:
        opts.add(max(0, ans + _eco_rng.choice((-1, 1, -2, 2, -3, 3, 10, -10))))
    opts = list(opts)
    _eco_rng.shuffle(opts)
    return {"text": text, "answer": str(ans), "options": [str(o) for o in opts]}


class WorkButton(discord.ui.Button):
    def __init__(self, label: str):
        super().__init__(label=label, style=discord.ButtonStyle.secondary)

    async def callback(self, interaction: discord.Interaction):
        view: WorkView = self.view
        if interaction.user.id != view.m.id:
            return await interaction.response.send_message("これはあなたの仕事ではありません。", ephemeral=True)
        if view.done:
            return await interaction.response.defer()
        view.done = True
        view.stop()
        await view.finish(interaction, self.label == view.task["answer"], clicked=self)


class WorkView(discord.ui.View):
    def __init__(self, g: discord.Guild, m: discord.Member, task: dict):
        super().__init__(timeout=15)
        self.g, self.m, self.task = g, m, task
        self.message: Optional[discord.Message] = None
        self.done = False
        for label in task["options"]:
            self.add_item(WorkButton(label))

    async def finish(self, interaction: Optional[discord.Interaction], ok: bool, clicked: Optional[WorkButton] = None, timeout: bool = False):
        g, m, c = self.g, self.m, eco.cfg(self.g.id)
        lo, hi = c["work_min"], max(c["work_min"], c["work_max"])
        mult = eco_mult(eco.user(g.id, m.id))
        pay = int(_eco_rng.randint(lo, hi) * mult)
        if not ok:
            pay //= 2
        got = eco_change(g.id, m.id, pay)
        for child in self.children:
            child.disabled = True
        for child in self.children:
            if isinstance(child, WorkButton):
                if child.label == self.task["answer"]:
                    child.style = discord.ButtonStyle.success
                elif child is clicked:
                    child.style = discord.ButtonStyle.danger
        e = make_embed("💼 お仕事", f"{_eco_rng.choice(ECO_JOBS)}。\n"
                       + (f"**+{eco_fmt(g.id, got)}** を稼ぎました!" if ok else f"ミスしてしまいました… **+{eco_fmt(g.id, got)}**(半額)です。"),
                       GREEN if ok else RED)
        if mult > 1:
            e.add_field(name="ブースト", value=f"×{mult:.2f}(収入)")
        e.add_field(name="残高", value=eco_fmt(g.id, eco.peek(g.id, m.id)["bal"]))
        e.set_footer(text=f"次の仕事は {_fmt_seconds(c['work_cooldown'])} 後から。" + ("" if ok else "次は正しいボタンを押すとフル報酬です。"))
        try:
            if interaction is not None:
                await interaction.response.edit_message(embed=e, view=self)
            elif self.message:
                await self.message.edit(embed=e, view=None)
        except discord.HTTPException:
            pass

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        await self.finish(None, False, timeout=True)


@bot.tree.command(name="moneytop", description="サーバー内の所持金ランキングを表示します")
@app_commands.describe(page="開始ページ")
@app_commands.guild_only()
@app_commands.checks.cooldown(1, 5, key=lambda i: i.user.id)
@one_at_a_time("moneytop")
async def moneytop_cmd(interaction: discord.Interaction, page: app_commands.Range[int, 1, 10000] = 1):
    view = RankingView(interaction.user.id, interaction.guild, "money", page - 1)
    await interaction.response.send_message(embed=view.embed(), view=view, allowed_mentions=NONE)


@bot.tree.command(name="pay", description="他のユーザーに所持金を送金します")
@app_commands.describe(user="送る相手", amount="送る金額", fee_on_me="Trueにすると手数料を自分が上乗せで払い、相手には送った金額がそのまま届きます")
@app_commands.guild_only()
@lg_guard
async def pay_cmd(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, ECO_MAX], fee_on_me: bool = False):
    g, m = interaction.guild, interaction.user
    if user.guild.id != g.id:
        raise SrvAdmError("サーバーが一致しません。")
    c = eco.cfg(g.id)
    if not c["pay_enabled"]:
        raise SrvAdmError("このサーバーでは、送金が無効になっています。")
    _eco_not_bot(user)
    if user.id == m.id:
        raise SrvAdmError("自分自身には送金できません。")
    fee = amount * c["pay_fee"] // 100
    if fee_on_me:
        net, total = amount, amount + fee     # 手数料は自分が上乗せで払う。相手には金額がそのまま届く
    else:
        net, total = amount - fee, amount     # 手数料は送る金額から引かれる
    if eco.peek(g.id, user.id)["bal"] + net > ECO_MAX:
        raise SrvAdmError("相手の所持金が上限を超えてしまうため、送金できません。")
    with _trade(g.id,[user.id,m.id]):
        if not eco_take(g.id, m.id, total):
            raise SrvAdmError(f"所持金が足りません。(必要 {eco_fmt(g.id, total)} / 所持金 {eco_fmt(g.id, eco.peek(g.id, m.id)['bal'])})")
        eco_change(g.id, user.id, net)
        eco_tx(g.id, user.id, net, f"送金 from {m.id}", m.id)
        eco_tx(g.id, m.id, -total, f"送金 to {user.id}", m.id)
    text = f"💸 {user.mention} に **{eco_fmt(g.id, amount)}** を送金しました。"
    if fee and fee_on_me:
        text += f"\n(手数料 {c['pay_fee']}% = {eco_fmt(g.id, fee)} はあなたが負担。相手には {eco_fmt(g.id, net)} がそのまま届き、あなたは合計 {eco_fmt(g.id, total)} を支払いました)"
    elif fee:
        text += f"\n(手数料 {c['pay_fee']}% = {eco_fmt(g.id, fee)} が引かれ、相手には {eco_fmt(g.id, net)} が届きます)"
    text += f"\nあなたの残高: {eco_fmt(g.id, eco.peek(g.id, m.id)['bal'])}"
    await interaction.response.send_message(text, allowed_mentions=discord.AllowedMentions(users=[user]))


@bot.tree.command(name="profile", description="所持金・アイテム・チェストなどのプロフィールを表示します")
@app_commands.describe(user="対象ユーザー(省略すると自分)")
@app_commands.guild_only()
@lg_guard
async def profile_cmd(interaction: discord.Interaction, user: Optional[discord.Member] = None):
    g, m = interaction.guild, user or interaction.user
    _eco_not_bot(m)
    rec = eco.peek(g.id, m.id)
    items = eco.guild(g.id)["items"]
    mine = [(iid, n) for iid, n in rec["items"].items() if iid in items and n > 0]
    chests = sum(n for iid, n in mine if items[iid].get("kind") == "chest")
    pos = eco_rank_of(g, m.id)
    e = make_embed(f"👤 {m.display_name} のプロフィール", color=YELLOW)
    e.set_thumbnail(url=m.display_avatar.url)
    extra = ""
    if eco.cfg(g.id).get("rank_include_stocks", True):
        _, total = eco_portfolio(g.id, rec)
        extra = f"\n総資産(株込み) {eco_fmt(g.id, int(rec['bal']) + int(total))}"
    e.add_field(name="💰 所持金", value=f"**{eco_fmt(g.id, rec['bal'])}**" + (f"\n({pos}位)" if pos else "") + extra)
    e.add_field(name="🎁 デイリー連続", value=f"{rec['streak']}日" if rec["streak"] else "なし")
    e.add_field(name="🧰 チェスト", value=f"{chests:,}個")
    e.add_field(name="🎒 アイテム", value=f"{len(mine)}種類 / {sum(n for _, n in mine):,}個")
    if int(rec.get("debt", 0) or 0) > 0:
        e.add_field(name="🏦 借金", value=eco_fmt(g.id, rec["debt"]))
    st = rec["stat"]
    e.add_field(name="🎲 ミニゲーム", value=f"{st.get('win', 0):,}勝 {st.get('lose', 0):,}敗\n収支 {st.get('net', 0):+,}")
    mult = eco_mult(rec)
    e.add_field(name="⚡ ブースト", value=eco_boost_line(rec) or "なし")
    rows, total = eco_portfolio(g.id, rec)
    if rows:
        e.add_field(name="📈 株(評価額 " + eco_fmt(g.id, int(total)) + ")",
                    value="\n".join(f"`{sym}` {name} ×{n:,}股 → {eco_fmt(g.id, int(value))}({pnl:+,})" for sym, name, n, _, value, pnl in rows[:6]), inline=False)
    if mine:
        top = sorted(mine, key=lambda x: -x[1])[:6]
        e.add_field(name="持ち物(多い順)", value="\n".join(f"{eco_iname(items[iid])} ×{n:,}" for iid, n in top), inline=False)
    await interaction.response.send_message(embed=e, allowed_mentions=NONE)


@bot.tree.command(name="economyinfo", description="経済機能(コイン・仕事・株・ギャンブルなど)のすべてを表示します")
@app_commands.guild_only()
@lg_guard
async def economyinfo_cmd(interaction: discord.Interaction):
    g = interaction.guild
    c = eco.cfg(g.id)
    onoff = lambda b: "ON" if b else "OFF"
    e = make_embed(f"💰 経済ガイド - {g.name}",
                   f"通貨: {c['symbol']} **{c['name']}** / 初期所持金 {eco_fmt(g.id, c['start_balance'])} / 借金上限 {eco_fmt(g.id, c['debt_max'])}(0=禁止)", BLUE)
    e.add_field(name="💵 お金を稼ぐ", value=(f"`/daily` 1日1回 {eco_fmt(g.id, c['daily_amount'])} + 連続ボーナス {eco_fmt(g.id, c['daily_streak_bonus'])}×最大{c['daily_streak_cap']}日\n"
                                           f"`/work` お仕事クイズに正答で {eco_fmt(g.id, c['work_min'])}〜{eco_fmt(g.id, c['work_max'])}(間隔 {_fmt_seconds(c['work_cooldown'])}・失敗は半額)\n"
                                           f"`/loan borrow` 借金する(上限 {eco_fmt(g.id, c['debt_max'])}) → 収入で自動返済、`/loan repay` でも返せる\n"
                                           f"💰 発言すると一定確率でコインがドロップ! 先着1人がゲット(確率 {c['drop_rate']}‰・{'ON' if c.get('drop_enabled', True) else 'OFF'})\n"
                                           f"📊 ランキング(/moneytop)は、株込みの総資産で比較({'ON' if c.get('rank_include_stocks', True) else 'OFF・コインのみ'})"), inline=False)
    e.add_field(name="🛍️ 使う・増やす", value=("`/balance` 残高 / `/profile` プロフィール / `/moneytop` ランキング\n"
                                              "`/shop` ショップ / `/roles` ロールショップ(コインでロールを購入)\n`/item buy|sell|use|inventory|give|info` アイテム\n"
                                              f"`/pay` 送金({onoff(c['pay_enabled'])}・手数料{c['pay_fee']}%)"), inline=False)
    stocks = eco_market(g.id)
    if c.get("stock_enabled", True) and stocks:
        lines = [eco_stock_line(s, st) for s, st in list(stocks.items())[:6]]
        e.add_field(name="📈 仮想株", value="\n".join(lines) + f"\n`/stock buy|sell|portfolio` で売買(時価は1分ごとに変動・`/stock` で一覧)", inline=False)
    games = "`/coinflip` コイン投げ / `/blackjack` ブラックジャック / `/roulette` ルーレット / `/rps` じゃんけん対戦"
    if not c["gamble_enabled"]:
        games += "\n※ このサーバーではギャンブルは無効です"
    e.add_field(name="🎲 ミニゲーム", value=games + f"(賭け金上限 {eco_fmt(g.id, c['max_bet']) if c['max_bet'] else '無制限'})", inline=False)
    e.add_field(name="🛠️ 管理者向け", value=("`/money plus|minus|set|history` 残高の操作と履歴 / `/coindrop` コインをその場に落とす\n"
                                             "`/economy config` 各種設定 / `/economy item_set|item_remove|item_list|item_import|loot_add|loot_clear` アイテム\n"
                                             f"`/economy role_add` ロールをコインで売る(ロールショップに追加)\n`/economy stock_add|stock_remove` 銘柄の追加・削除\n"
                                             "`/money migrate` 他の経済BOTからの移行ガイド / `/money import` 取り込み"), inline=False)
    e.add_field(name="🌐 Web", value="`/economyweb` 経済専用の画面(タブ式・取引所風)を開く。設定不要・誰でも株の売買・ギャンブル・借金の返済・ショップ購入が可能。設定変更と所持金の操作はサーバー管理者(ダッシュボード)", inline=False)
    await interaction.response.send_message(embed=e, allowed_mentions=NONE, ephemeral=True)


# ───────────────────────── 借金(/loan) ─────────────────────────

loan_group = app_commands.Group(name="loan", description="借金(所持金が0になっても、上限まで借りられます)", guild_only=True)


@loan_group.command(name="borrow", description="お金を借ります(借金上限まで。返すまで収入が自動で返済に回ります)")
@app_commands.describe(amount="借りる金額")
@lg_guard
async def loan_borrow(interaction: discord.Interaction, amount: app_commands.Range[int, 1, ECO_MAX]):
    g, m = interaction.guild, interaction.user
    c, rec = eco.cfg(g.id), eco.user(g.id, m.id)
    if c["debt_max"] <= 0:
        raise SrvAdmError("このサーバーでは借金が禁止されています。")
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        room = c["debt_max"] - int(rec.get("debt", 0) or 0)
        if room <= 0:
            raise SrvAdmError(f"借金の上限({eco_fmt(g.id, c['debt_max'])})に達しています。先に `/loan repay` で返してください。")
        got = min(amount, room)
        rec["debt"] = int(rec.get("debt", 0) or 0) + got
        rec["bal"] = min(ECO_MAX, rec["bal"] + got)
        eco_tx(g.id, m.id, got, f"借金(残り返済 {rec['debt']})")
        eco.save()
    e = make_embed("🏦 借金", f"**{eco_fmt(g.id, got)}** を借りました。", YELLOW)
    e.add_field(name="借金残高", value=f"{eco_fmt(g.id, rec['debt'])} / 上限 {eco_fmt(g.id, c['debt_max'])}")
    e.add_field(name="返し方", value="`/loan repay` で返済、または `/daily` `/work` などの収入が自動で返済に回ります。", inline=False)
    e.add_field(name="残高", value=eco_fmt(g.id, rec["bal"]))
    await interaction.response.send_message(embed=e)


@loan_group.command(name="repay", description="借金を返します")
@app_commands.describe(amount="返す金額(all で全額)")
@lg_guard
async def loan_repay(interaction: discord.Interaction, amount: str):
    g, m = interaction.guild, interaction.user
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        debt = int(rec.get("debt", 0) or 0)
        if debt <= 0:
            raise SrvAdmError("借金はありません。")
        a = debt if amount.strip().lower() in ("all", "full", "ぜんぶ", "全額") else _eco_int(amount, "返す金額")
        if a <= 0:
            raise SrvAdmError("返す金額は1以上にしてください。")
        pay = min(a, debt, rec["bal"])
        if pay <= 0:
            raise SrvAdmError(f"所持金が足りません。(所持金 {eco_fmt(g.id, rec['bal'])} / 借金 {eco_fmt(g.id, debt)})")
        rec["bal"], rec["debt"] = rec["bal"] - pay, debt - pay
        eco_tx(g.id, m.id, -pay, f"借金の返済(残り返済 {rec['debt']})")
        eco.save()
    left = f"残りの借金は **{eco_fmt(g.id, rec['debt'])}** です。" if rec["debt"] else "🎉 借金を完済しました!"
    await interaction.response.send_message(f"✅ **{eco_fmt(g.id, pay)}** を返済しました。{left}\n残高: {eco_fmt(g.id, rec['bal'])}")


@loan_group.command(name="status", description="自分の借金の状態を確認します")
@lg_guard
async def loan_status(interaction: discord.Interaction):
    g, m = interaction.guild, interaction.user
    c, rec = eco.cfg(g.id), eco.peek(g.id, m.id)
    debt = int(rec.get("debt", 0) or 0)
    e = make_embed("🏦 借金の状態", color=YELLOW)
    e.add_field(name="借金残高", value=eco_fmt(g.id, debt))
    e.add_field(name="借金上限", value=eco_fmt(g.id, c["debt_max"]))
    e.add_field(name="残高", value=eco_fmt(g.id, rec["bal"]))
    e.set_footer(text="/loan borrow で借りる・/loan repay で返す。収入(/daily /work など)は自動で返済に回ります。")
    await interaction.response.send_message(embed=e, ephemeral=True)


# ───────────────────────── 仮想株(/stock) ─────────────────────────

stock_group = app_commands.Group(name="stock", description="仮想株の売買(実際のお金は関わりません。価格は1分ごとに変動します)", guild_only=True)


def _stock_market_enabled(g: discord.Guild) -> dict:
    if not eco.cfg(g.id).get("stock_enabled", True):
        raise SrvAdmError("このサーバーでは株取引が無効になっています。(`/economy config`)")
    return eco_market(g.id)


def _stock_sym(mk: dict, sym: str) -> str:
    s = sym.strip().upper()
    if s not in mk:
        raise SrvAdmError(f"銘柄 `{s}` はありません。`/stock` で一覧を確認してください。")
    return s


STOCK_SORTS = {"popular": "人気順(保有者数)", "hot": "最もホット(直近5分の変動が大きい)", "gainer": "値上がり率", "loser": "値下がり率",
               "high": "最も高い", "low": "最も安い", "name": "銘柄コード順"}


@stock_group.command(name="list", description="仮想株の市場一覧を表示します(検索・並び替え・ページング対応・約500銘柄)")
@app_commands.describe(q="銘柄コード・名前の検索", sort="並び順", page="ページ(20銘柄ごと)")
@app_commands.choices(sort=[app_commands.Choice(name=v, value=k) for k, v in STOCK_SORTS.items()])
@lg_guard
async def stock_list(interaction: discord.Interaction, q: Optional[str] = None,
                     sort: Optional[app_commands.Choice[str]] = None, page: app_commands.Range[int, 1, 1000] = 1):
    await StockListPager(interaction.guild, q or "", sort.value if sort else "popular", page).start(interaction)


class StockListPager(discord.ui.View):
    """/stock list のページ切り替えボタン(前へ/次へ)"""

    def __init__(self, g: discord.Guild, q: str, sort: str, page: int):
        super().__init__(timeout=180)
        self.g, self.q, self.sort, self.page = g, q, sort, page

    async def start(self, interaction: discord.Interaction):
        e = self.render()
        if e is None:
            raise SrvAdmError("該当する銘柄がありません。検索語を変えてみてください。")
        await interaction.response.send_message(embed=e, view=self)

    def render(self) -> Optional[discord.Embed]:
        rows = eco_market_rows(self.g.id, self.q, self.sort)
        per = 20
        pages = max(1, -(-len(rows) // per))
        self.page = min(max(1, self.page), pages)
        chunk = rows[(self.page - 1) * per:self.page * per]
        if not chunk:
            return None
        mk = eco_market(self.g.id)
        lines = []
        for r in chunk:
            st = mk[r["sym"]]
            lines.append(("⚡" if st.get("fast") else "") + eco_stock_line(r["sym"], st) + f"(人気 {r['holders']}人)")
        head = f"検索 `{self.q}`" if self.q else "全銘柄"
        e = make_embed(f"📈 仮想株 市場 - {head}", "\n".join(lines), BLUE)
        e.set_footer(text=f"{len(rows)}銘柄中 {self.page}/{pages}ページ / 並び順: {STOCK_SORTS.get(self.sort, '人気順')} / "
                          "価格は5秒ごとに変動(⚡は1秒株) / 詳細は /economyweb")
        for c in self.children:
            if getattr(c, "custom_id", None) == "sl_prev":
                c.disabled = self.page <= 1
            if getattr(c, "custom_id", None) == "sl_next":
                c.disabled = self.page >= pages
        return e

    @discord.ui.button(label="前のページ", emoji="⬅️", custom_id="sl_prev")
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        e = self.render()
        if e is None:
            self.page += 1
            e = self.render()
        await interaction.response.edit_message(embed=e, view=self)

    @discord.ui.button(label="次のページ", emoji="➡️", custom_id="sl_next")
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        e = self.render()
        if e is None:
            self.page -= 1
            e = self.render()
        await interaction.response.edit_message(embed=e, view=self)


@stock_group.command(name="buy", description="仮想株を買います")
@app_commands.describe(symbol="銘柄(/stock で一覧)", shares="買う株数")
@lg_guard
async def stock_buy(interaction: discord.Interaction, symbol: str, shares: app_commands.Range[int, 1, ECO_STOCK_MAX_HOLD]):
    g, m = interaction.guild, interaction.user
    mk = _stock_market_enabled(g)
    sym = _stock_sym(mk, symbol)
    price = float(mk[sym]["price"])
    cost = max(1, math.ceil(price * shares))
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        if mk[sym].get("soldout") and int((rec["stocks"].get(sym) or {}).get("n", 0)) <= 0:
            raise SrvAdmError(f"`{sym}` は「ストップ高比例配分」中のため、新規の購入はできません。(すでに持っている人だけ売買できます)")
        h = rec["stocks"].setdefault(sym, {"n": 0, "cost": 0.0})
        n = int(h.get("n", 0))
        cap = _stock_hold_cap(mk[sym])
        if n + shares > cap:
            raise SrvAdmError(f"1銘柄で持てるのは {cap:,}株までです。(現在 {n:,}株)")
        if rec["bal"] < cost:
            raise SrvAdmError(f"所持金が足りません。(必要 {eco_fmt(g.id, cost)} / 所持金 {eco_fmt(g.id, rec['bal'])})\n足りない分は `/loan borrow` で借りられます。")
        if not eco_take(g.id, m.id, cost):
            raise SrvAdmError("所持金が足りません。")
        h["n"] = n + shares
        h["cost"] = (float(h.get("cost", 0.0)) * n + cost) / h["n"]
        eco_tx(g.id, m.id, -cost, f"株購入 {sym}×{shares}")
        eco.save()
    st = mk[sym]
    await interaction.response.send_message(f"✅ `{sym}` {st['name']} を **{shares:,}株** 購入しました。(単価 {price:,.2f} / 合計 {eco_fmt(g.id, cost)})\n"
                                            f"残高: {eco_fmt(g.id, eco.peek(g.id, m.id)['bal'])} / `/stock portfolio` で確認できます")


@stock_group.command(name="sell", description="保有している仮想株を売ります")
@app_commands.describe(symbol="銘柄", shares="売る株数(all で全株式)")
@lg_guard
async def stock_sell(interaction: discord.Interaction, symbol: str, shares: str):
    g, m = interaction.guild, interaction.user
    mk = _stock_market_enabled(g)
    sym = _stock_sym(mk, symbol)
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        h = rec.get("stocks", {}).get(sym)
        if not h or int(h.get("n", 0)) <= 0:
            raise SrvAdmError(f"`{sym}` は保有していません。`/stock portfolio` で確認してください。")
        have = int(h["n"])
        n = have if str(shares).strip().lower() in ("all", "full", "すべて", "全て") else _eco_int(shares, "売る株数")
        if not 1 <= n <= have:
            raise SrvAdmError(f"売る株数は 1〜{have:,} で指定してください。(`all` で全株式)")
        price = float(mk[sym]["price"])
        gain = int(price * n)
        cost = float(h.get("cost", 0)) * n
        h["n"] = have - n
        if h["n"] <= 0:
            rec["stocks"].pop(sym, None)
        boosted = eco_mult(rec) > 1
        bonus = eco_stock_boost_bonus(rec, gain - cost)
        got = eco_change(g.id, m.id, gain + bonus)
        eco_tx(g.id, m.id, gain + bonus, f"株売却 {sym}×{n}" + (f"(ブーストボーナス+{bonus:,})" if bonus else ""))
        eco.save()
    pnl = gain + bonus - cost
    btxt = f"(⚡ブーストボーナス +{eco_fmt(g.id, bonus)})" if bonus else ("(⚡ブースト中ですが、利益が出ていないため対象外です)" if boosted and gain - cost <= 0 else "")
    await interaction.response.send_message(f"✅ `{sym}` {mk[sym]['name']} を **{n:,}株** 売却しました。(単価 {price:,.2f} / 受け取り {eco_fmt(g.id, got)})\n"
                                            f"損益: {'🟢 +' if pnl >= 0 else '🔴 '}{eco_fmt(g.id, int(pnl))}"
                                            + btxt + f"\n残高: {eco_fmt(g.id, eco.peek(g.id, m.id)['bal'])}")


@stock_group.command(name="portfolio", description="自分の株の保有状況と損益を表示します")
@app_commands.describe(user="対象ユーザー(省略すると自分)")
@lg_guard
async def stock_portfolio(interaction: discord.Interaction, user: Optional[discord.Member] = None):
    g, m = interaction.guild, user or interaction.user
    _eco_not_bot(m)
    rec = eco.peek(g.id, m.id)
    rows, total = eco_portfolio(g.id, rec)
    e = make_embed(f"📊 {m.display_name} の株ポートフォリオ", color=YELLOW)
    e.set_thumbnail(url=m.display_avatar.url)
    if rows:
        for sym, name, n, cost, value, pnl in rows[:10]:
            e.add_field(name=f"{sym} {name}", value=f"{n:,}株 / 平均取得 {cost:,.2f}\n評価 {eco_fmt(g.id, int(value))}(含み損益 {pnl:+,.0f})")
        e.add_field(name="合計評価額", value=eco_fmt(g.id, int(total)), inline=False)
        bl = eco_boost_line(rec)
        if bl:
            e.add_field(name="⚡ ブースト中", value=bl + "\n売却したとき、利益が出ていれば利益に倍率がかかります。", inline=False)
    else:
        e.description = "まだ株を持っていません。`/stock` で一覧を確認して、`/stock buy` で買えます。"
    await interaction.response.send_message(embed=e, allowed_mentions=NONE)


# ───────────── Webダッシュボード: 経済の操作(/economyweb。ログイン中の本人が自分のアカウントで操作) ─────────────
# ・株の売買・ギャンブル・残高・保有株は、サーバーのメンバーならだれでも(自分のアカウントに対して)Webから行える
# ・設定の変更・他人の所持金の操作は、従来どおりサーバー管理者だけ

ECO_STOCK_ADMIN_ID = int(os.getenv("AZQ_OPERATOR_ID") or 0)

WEB_ECO_ACTIONS = frozenset({"eco_me", "eco_stock_buy", "eco_stock_sell", "eco_coinflip", "eco_roulette",
                             "eco_bj", "eco_bj_hit", "eco_bj_stand", "eco_loan_repay", "eco_item_buy",
                             "eco_market_list", "eco_stock_detail", "eco_stock_admin", "eco_stock_soldout"})
_web_bj: dict = {}          # {(サーバーID, ユーザーID): 進行中のブラックジャック}


def _web_srv_adm(fn, *args):
    """Discordコマンド向けのエラー(SrvAdmError)を、ダッシュボード用のエラーに付け替える"""
    try:
        return fn(*args)
    except SrvAdmError as e:
        raise SettingsError(str(e))


def _web_me(g: discord.Guild, uid: int) -> dict:
    rec = eco.peek(g.id, uid)
    rows, total = eco_portfolio(g.id, rec)
    me = {"bal": int(rec["bal"]), "debt": int(rec.get("debt", 0) or 0), "stock_admin": uid == ECO_STOCK_ADMIN_ID,
          "holdings": [{"sym": s, "name": nm, "n": n, "cost": round(c, 2), "value": int(v), "pnl": int(p)}
                       for s, nm, n, c, v, p in rows],
          "total": int(total), "rank": eco_rank_of(g, uid)}
    if "buffs" in rec:
        mult = eco_mult(rec)
        if mult > 1:
            me["boost"] = {"mult": round(mult, 2), "exp": max((int(b.get("exp", 0)) for b in rec["buffs"].values()), default=0)}
    st = _web_bj.get((g.id, uid))
    if st and not st.get("done"):
        me["bj"] = {"p": st["p"], "dl": [st["dl"][0]], "pv": bj_value(st["p"]), "bet": st["bet"], "status": "playing"}
    return me


def _web_data(g: discord.Guild, uid: int) -> dict:
    return {"me": _web_me(g, uid), "eco": _eco_snapshot(g)}


async def act_eco_me(g, m, d):
    return "読み込みました。", _web_data(g, m.id)


async def act_eco_market_list(g, m, d):
    """経済ターミナル: 市場の一覧を検索・並び替え・ページングして返す(約500銘柄対応)"""
    rows = eco_market_rows(g.id, str(d.get("q", "")), str(d.get("sort", "popular")))
    per = 50
    pages = max(1, -(-len(rows) // per))
    page = min(max(1, int(d.get("page") or 1)), pages)
    return f"{len(rows)}銘柄({page}/{pages}ページ)", {"rows": rows[(page - 1) * per:page * per], "total": len(rows), "page": page, "pages": pages}


async def act_eco_stock_detail(g, m, d):
    """経済ターミナル: 銘柄の詳細(1分足・1時間足・四値)を返す"""
    mk = eco_market(g.id)
    sym = _stock_sym(mk, str(d.get("symbol", "")))
    st = mk[sym]
    return ("詳細を読み込みました。", {"detail": {"sym": sym, "name": st.get("name", ""), "price": round(float(st["price"]), 4),
                                                  "fast": 1 if st.get("fast") else 0, "soldout": 1 if st.get("soldout") else 0,
                                                  "chg": round(eco_stock_chg(st), 2), "open": round(float(st.get("open", st["price"])), 2),
                                                  "hist": [x for x in st.get("hist", [])][-ECO_STOCK_HIST:], "hh": [x for x in st.get("hh", [])][-ECO_STOCK_HH_MAX:],
                                                  "dd": [x for x in st.get("dd", [])][-ECO_STOCK_DAYS:]}})


async def act_eco_stock_buy(g, m, d):
    mk = _web_srv_adm(_stock_market_enabled, g)
    sym = _web_srv_adm(_stock_sym, mk, str(d.get("symbol", "")))
    shares = _num(d, "shares", 1, ECO_STOCK_MAX_HOLD, "株数")
    price = float(mk[sym]["price"])
    cost = max(1, math.ceil(price * shares))
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        if mk[sym].get("soldout") and int((rec["stocks"].get(sym) or {}).get("n", 0)) <= 0:
            raise SettingsError(f"`{sym}` は「ストップ高比例配分」中のため、新規の購入はできません。(すでに持っている人だけ売買できます)")
        h = rec["stocks"].setdefault(sym, {"n": 0, "cost": 0.0})
        n = int(h.get("n", 0))
        cap = _stock_hold_cap(mk[sym])
        if n + shares > cap:
            raise SettingsError(f"1銘柄で持てるのは {cap:,}株までです。")
        if rec["bal"] < cost:
            raise SettingsError(f"所持金が足りません。(必要 {eco_fmt(g.id, cost)} / 所持金 {eco_fmt(g.id, rec['bal'])})")
        if not eco_take(g.id, m.id, cost):
            raise SettingsError("所持金が足りません。")
        h["n"], h["cost"] = n + shares, (float(h.get("cost", 0.0)) * n + cost) / (n + shares)
        eco_tx(g.id, m.id, -cost, f"株購入 {sym}×{shares}(Web)")
        eco.save()
    return f"✅ `{sym}` {mk[sym]['name']} を {shares:,}株 購入しました。(合計 {eco_fmt(g.id, cost)})", _web_data(g, m.id)


async def act_eco_stock_sell(g, m, d):
    mk = _web_srv_adm(_stock_market_enabled, g)
    sym = _web_srv_adm(_stock_sym, mk, str(d.get("symbol", "")))
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        h = rec.get("stocks", {}).get(sym)
        if not h or int(h.get("n", 0)) <= 0:
            raise SettingsError(f"`{sym}` は保有していません。")
        have = int(h["n"])
        raw = str(d.get("shares", "all")).strip().lower()
        n = have if raw in ("all", "", "full", "すべて") else _num(d, "shares", 1, have, "株数")
        price = float(mk[sym]["price"])
        gain = int(price * n)
        cost = float(h.get("cost", 0.0)) * n
        h["n"] = have - n
        if h["n"] <= 0:
            rec["stocks"].pop(sym, None)
        bonus = eco_stock_boost_bonus(rec, gain - cost)
        got = eco_change(g.id, m.id, gain + bonus)
        eco_tx(g.id, m.id, gain + bonus, f"株売却 {sym}×{n}(Web)" + (f"(ブーストボーナス+{bonus:,})" if bonus else ""))
        eco.save()
    pnl = gain + bonus - cost
    btxt = f" / ⚡ブーストボーナス +{eco_fmt(g.id, bonus)}" if bonus else ""
    return (f"✅ `{sym}` {mk[sym]['name']} を {n:,}株 売却しました。(受け取り {eco_fmt(g.id, got)}{btxt} / 損益 {'+' if pnl >= 0 else ''}{int(pnl):,})",
            _web_data(g, m.id))


async def act_eco_coinflip(g, m, d):
    bet = _num(d, "amount", 1, ECO_MAX, "賭け金")
    side = str(d.get("side", ""))
    if side not in ("heads", "tails"):
        raise SettingsError("表か裏を選んでください。")
    _web_srv_adm(eco_bet_check, g, m.id, bet)
    if not eco_take(g.id, m.id, bet):
        raise SettingsError("所持金が足りません。")
    want = side
    win = _eco_rng.random() < cf_win_chance(g.id, m.id)
    result = want if win else ("tails" if want == "heads" else "heads")
    if win:
        eco_change(g.id, m.id, bet * 2)
    eco_record(g.id, m.id, bet if win else -bet)
    names = {"heads": "表", "tails": "裏"}
    msg = f"🪙 コインは **{names[result]}**!(予想: {names[side]}) → " + (f"🎉 **+{eco_fmt(g.id, bet)}**" if win else f"💸 **-{eco_fmt(g.id, bet)}**")
    data = _web_data(g, m.id)
    data["res"] = {"game": "coinflip", "win": win, "draw": False, "net": bet if win else -bet, "out": names[result]}
    return msg, data


async def act_eco_roulette(g, m, d):
    bet = _num(d, "amount", 1, ECO_MAX, "賭け金")
    choice = str(d.get("choice", ""))
    number = None
    if choice == "number":
        number = _num(d, "number", 0, 36, "数字")
    elif choice not in ("red", "black"):
        raise SettingsError("赤・黒・数字のどれかに賭けてください。")
    _web_srv_adm(eco_bet_check, g, m.id, bet)
    if not eco_take(g.id, m.id, bet):
        raise SettingsError("所持金が足りません。")
    spin = roulette_spin(g.id, m.id, None if number is not None else choice, number)
    win = roulette_return(bet, spin, None if number is not None else choice, number)
    if win:
        eco_change(g.id, m.id, win)
    eco_record(g.id, m.id, win - bet)
    net = win - bet
    head = f"🎯 出目 {roulette_color(spin)} **{spin}**"
    if number is not None:
        head += f"(あなたの予想: {number})"
    msg = head + " → " + (f"🎉 **+{eco_fmt(g.id, net)}**" if net > 0 else ("🤝 引き分け(賭け金が戻りました)" if net == 0 else (f"💸 **-{eco_fmt(g.id, -net)}**(0なので半額が戻りました)" if win else f"💸 **-{eco_fmt(g.id, bet)}**")))
    col = "green" if spin == 0 else ("red" if spin in ROULETTE_RED else "black")
    data = _web_data(g, m.id)
    data["res"] = {"game": "roulette", "win": net > 0, "draw": net == 0, "net": net, "spin": spin, "color": col}
    return msg, data


def _web_bj_view(st: dict, done: bool) -> dict:
    return {"status": "done" if done else "playing", "p": st["p"], "dl": st["dl"] if done else [st["dl"][0]],
            "pv": bj_value(st["p"]), "dv": bj_value(st["dl"]) if done else None, "bet": st["bet"]}


def _web_bj_finish(g: discord.Guild, m: discord.Member, st: dict) -> tuple:
    """ディーラーが引いて、精算する。状態は削除される"""
    dk = (st.get("luck") or (0, 0, 0, False))[2]
    while bj_dealer_must_hit(st["dl"]):
        st["dl"].append(bj_draw_dealer(st["deck"], st["dl"], dk))
    pay = bj_payout(st["bet"], st["p"], st["dl"])
    net = pay - st["bet"]
    if pay:
        eco_change(g.id, m.id, pay)
    eco_record(g.id, m.id, net)
    pv, dv = bj_value(st["p"]), bj_value(st["dl"])
    if net > 0:
        res = f"🎉 あなたの勝ち! **+{eco_fmt(g.id, net)}**"
    elif net == 0:
        res = "🤝 引き分け(賭け金が戻りました)"
    else:
        res = f"💸 負け… **-{eco_fmt(g.id, st['bet'])}**"
    msg = (f"🃏 あなた: {' '.join(st['p'])} (**{pv}**) / ディーラー: {' '.join(st['dl'])} (**{dv}**)\n{res}")
    _web_bj.pop((g.id, m.id), None)
    data = {"me": _web_me(g, m.id), "bj": _web_bj_view(st, True), "eco": _eco_snapshot(g)}
    data["res"] = {"game": "blackjack", "win": net > 0, "draw": net == 0, "net": net, "pv": pv, "dv": dv}
    return msg, data


async def act_eco_bj(g, m, d):
    bet = _num(d, "bet", 1, ECO_MAX, "賭け金")
    _web_srv_adm(eco_bet_check, g, m.id, bet)
    now = time.time()
    ready = _bj_cd.get((g.id, m.id), 0)
    if ready > now:
        raise SettingsError(f"ソロのブラックジャックはクールタイム中です。あと{_fmt_seconds(ready - now)}で遊べます。\n待ち時間なしで遊ぶなら、ルーレット・コインフリップをどうぞ。")
    async with eco_lock(g.id, m.id):
        ready = _bj_cd.get((g.id, m.id), 0)            # 同時に送られた場合に備えて、ロック内でも確認する
        if ready > time.time():
            raise SettingsError(f"ソロのブラックジャックはクールタイム中です。あと{_fmt_seconds(ready - time.time())}で遊べます。")
        st = _web_bj.get((g.id, m.id))
        if st and not st.get("done"):
            raise SettingsError("進行中のゲームがあります。hit か stand で決めてください。")
        if not eco_take(g.id, m.id, bet):
            raise SettingsError("所持金が足りません。")
        _bj_cd[(g.id, m.id)] = time.time() + ECO_BJ_CD    # ゲームが実際に始まったときだけクールタイム開始
        deck = bj_new_deck()
        streak, luck = bj_register_game(g.id, m.id, True)
        p_hand = [deck.pop()]
        p_hand.append(bj_draw_player(deck, p_hand, luck))
        st = {"deck": deck, "p": p_hand, "dl": [deck.pop(), deck.pop()], "bet": bet,
              "luck": luck, "streak": streak}
        if bj_is_natural(st["p"]) or bj_is_natural(st["dl"]):
            return _web_bj_finish(g, m, st)   # 天然BJは即決着
        _web_bj[(g.id, m.id)] = st
        if len(_web_bj) > 3000:
            for k in list(_web_bj)[:1000]:
                _web_bj.pop(k, None)
    msg = (f"🃏 ブラックジャック開始!(賭け金 {eco_fmt(g.id, bet)})\n"
           f"あなた: {' '.join(st['p'])} ({bj_value(st['p'])}) / ディーラー: {st['dl'][0]} 🂠\n"
           "hit(カードを引く)か stand(ここで勝負)を選んでください。")
    return msg, {"me": _web_me(g, m.id), "bj": _web_bj_view(st, False), "eco": _eco_snapshot(g)}


async def act_eco_bj_hit(g, m, d):
    async with eco_lock(g.id, m.id):
        st = _web_bj.get((g.id, m.id))
        if not st or st.get("done"):
            raise SettingsError("進行中のゲームがありません。賭け金を指定して「開始」を押してください。")
        st["p"].append(bj_draw_player(st["deck"], st["p"], st.get("luck")))
        pv = bj_value(st["p"])
        if pv >= 21:      # バストまたは21: ここで決着
            return _web_bj_finish(g, m, st)
    return f"🃏 引きました: {' '.join(st['p'])} (**{pv}**)", {"me": _web_me(g, m.id), "bj": _web_bj_view(st, False), "eco": _eco_snapshot(g)}


async def act_eco_bj_stand(g, m, d):
    async with eco_lock(g.id, m.id):
        st = _web_bj.get((g.id, m.id))
        if not st or st.get("done"):
            raise SettingsError("進行中のゲームがありません。")
        return _web_bj_finish(g, m, st)


async def act_eco_loan_repay(g, m, d):
    """経済専用画面(/eco): 借金の返済(/loan repay と同じ)"""
    raw = str(d.get("amount", "all")).strip().lower()
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        debt = int(rec.get("debt", 0) or 0)
        if debt <= 0:
            raise SettingsError("借金はありません。")
        a = debt if raw in ("all", "", "full", "全額") else _num(d, "amount", 1, 10 ** 15, "返す金額")
        pay = min(a, debt, rec["bal"])
        if pay <= 0:
            raise SettingsError(f"所持金が足りません。(所持金 {eco_fmt(g.id, rec['bal'])} / 借金 {eco_fmt(g.id, debt)})")
        rec["bal"], rec["debt"] = rec["bal"] - pay, debt - pay
        eco_tx(g.id, m.id, -pay, f"借金の返済(残り返済 {rec['debt']})")
        eco.save()
    left = f"残りの借金は **{eco_fmt(g.id, rec['debt'])}** です。" if rec["debt"] else "🎉 借金を完済しました!"
    return f"✅ **{eco_fmt(g.id, pay)}** を返済しました。{left}", _web_data(g, m.id)


async def act_eco_item_buy(g, m, d):
    """経済専用画面(/eco): ショップでアイテムを購入(持ち物に追加。使用はDiscordの /item use)"""
    iid = str(d.get("item", "")).strip().lower()
    n = _num(d, "amount", 1, 1000, "個数")
    try:
        eco_item(g.id, iid)
        msg = eco_buy(g, m, iid, n)
    except SrvAdmError as e:
        raise SettingsError(str(e))
    eco_tx(g.id, m.id, 0, f"ショップ購入 {iid}×{n}(Web)")
    return f"✅ {msg}\n使用はDiscordの `/item use` から。", _web_data(g, m.id)


DASH_ACTIONS.update({"eco_me": act_eco_me, "eco_stock_buy": act_eco_stock_buy, "eco_stock_sell": act_eco_stock_sell,
                     "eco_coinflip": act_eco_coinflip, "eco_roulette": act_eco_roulette,
                     "eco_bj": act_eco_bj, "eco_bj_hit": act_eco_bj_hit, "eco_bj_stand": act_eco_bj_stand,
                     "eco_loan_repay": act_eco_loan_repay, "eco_item_buy": act_eco_item_buy,
                     "eco_market_list": act_eco_market_list, "eco_stock_detail": act_eco_stock_detail})


async def act_eco_stock_admin(g, m, d):
    """経済ターミナル: 株価の操作(暴落・暴騰)。専用ユーザーのみ(WEB側でもIDで見た目を消しているが、ここで必ず二重チェック)。
    d["all_hr"] が真なら、銘柄コードは使わずHRK株すべて(HRK01〜HRK60)をまとめて操作する"""
    if m.id != ECO_STOCK_ADMIN_ID:
        raise SettingsError("この操作は許可されていません。")
    mk = eco_market(g.id)
    all_hr = bool(d.get("all_hr"))
    if all_hr:
        syms = [k for k, v in mk.items() if v.get("hr")]
        if not syms:
            raise SettingsError("HRK株が見つかりません。")
    else:
        syms = [_stock_sym(mk, str(d.get("symbol", "")))]
    mode = str(d.get("mode", "crash"))
    if mode not in ("crash", "boost", "set"):
        raise SettingsError("モードは crash(暴落) / boost(暴騰) / set(指定価格) のどれかにしてください。")
    try:
        val = float(d.get("value"))
    except (TypeError, ValueError):
        raise SettingsError("数値を入力してください。(暴落・暴騰は% / 指定価格は価格)")
    word = {"crash": "暴落", "boost": "暴騰", "set": "価格指定"}[mode]
    try:
        secs = float(d.get("seconds") or 18)                    # かける時間(秒)。省略時18秒、最長30日
    except (TypeError, ValueError):
        raise SettingsError("所要時間は数値で入力してください。")
    secs = max(1.0, min(30 * 86400.0, secs))
    try:
        vol = max(0.0, min(3.0, float(d.get("vol", 1.0))))      # 値動きの激しさ(0=直線 / 1=ふつう)
    except (TypeError, ValueError):
        vol = 1.0
    dur = _dur_txt(secs)
    last = None
    for sym in syms:
        st = mk[sym]
        floor = ECO_HR_FLOOR if st.get("hr") else 1.0           # HRK株は0.001まで指定・暴落できる
        old = float(st.get("price", 0)) or floor
        if mode == "set":
            target = min(ECO_PRICE_MAX, max(floor, val))
        elif mode == "boost":
            target = min(ECO_PRICE_MAX, max(floor, old * (1 + max(0.1, min(1000.0, val)) / 100)))
        else:
            target = max(floor, old * (1 - max(0.1, min(99.0, val)) / 100))
        _start_admin_move(g.id, sym, old, target, secs, vol)
        last = (sym, st, old, target)
    if all_hr:
        return (f"🛠️ HRK株 {len(syms)}銘柄すべてを{dur}かけて{word}させています。", _web_data(g, m.id))
    sym, st, old, target = last
    return (f"🛠️ `{sym}` {st.get('name', '')} の株価を{dur}かけて{word}させています。({_px_txt(g.id, old)} → {_px_txt(g.id, target)})",
            _web_data(g, m.id))


async def act_eco_stock_soldout(g, m, d):
    """経済ターミナル: 指定した株を「ストップ高比例配分」にする/解除する(専用ユーザーのみ)。
    ストップ高比例配分の株は、まだ持っていない人は買えない。すでに持っている人は今までどおり売買できる。d["all_hr"] でHRK全体"""
    if m.id != ECO_STOCK_ADMIN_ID:
        raise SettingsError("この操作は許可されていません。")
    mk = eco_market(g.id)
    if d.get("all_hr"):
        syms = [k for k, v in mk.items() if v.get("hr")]
        if not syms:
            raise SettingsError("HRK株が見つかりません。")
    else:
        syms = [_stock_sym(mk, str(d.get("symbol", "")))]
    on = bool(d.get("on", True))
    for sym in syms:
        if on:
            mk[sym]["soldout"] = 1
        else:
            mk[sym].pop("soldout", None)
    eco.save()
    what = "HRK株すべて" if d.get("all_hr") else f"`{syms[0]}` {mk[syms[0]].get('name', '')}"
    return (f"🛠️ {what} を{'ストップ高比例配分にしました。(新規の購入は不可・保有者は売買できます)' if on else '販売再開しました。'}", _web_data(g, m.id))


def _dur_txt(sec: float) -> str:
    sec = int(round(sec))
    if sec < 60:
        return f"{sec}秒"
    d, r = divmod(sec, 86400); h, r = divmod(r, 3600); m, r = divmod(r, 60)
    return "".join(f"{v}{u}" for v, u in ((d, "日"), (h, "時間"), (m, "分"), (r, "秒")) if v)


def _px_txt(gid: int, v: float) -> str:
    """株価の表示用: 1未満は小数4桁まで(0に見えないように)"""
    return eco_fmt(gid, int(v)) if v >= 1 else f"{v:.4g}"


_ad_move_tasks: dict = {}   # {(サーバーID, 銘柄コード): 実行中の株価操作タスク}
_ad_move_origin: dict = {}  # {(サーバーID, 銘柄コード): 連続操作の最初の開始価格(base/trendの倍率計算用)}


def _start_admin_move(gid: int, sym: str, old: float, target: float, seconds: float = 18.0, vol: float = 1.0) -> None:
    """専用ユーザーによる株価操作: seconds 秒(既定18秒)かけて目標価格へ段階的に動かす。
    対数空間で大きな波(行き過ぎ→戻り)と細かいゆらぎを重ね、実際の株のように上下しながら最終的に目標価格へ着地させる。
    同じ銘柄で再実行したら前の操作を打ち切って新しい目標へ"""
    key = (gid, sym)
    prev = _ad_move_tasks.get(key)
    origin = old
    if prev and not prev.done():
        origin = _ad_move_origin.get(key, old)   # 前の操作が途中なら、その開始時の価格を基準にする(base/trendは未調整のため)
        prev.cancel()
    _ad_move_origin[key] = origin

    async def _run():
        start, ticks, noise = time.time(), 0, 0.0
        finished = False
        # --- 本物の株のように: 対数空間で「大きな波(行き過ぎ→戻り)+細かいゆらぎ」を重ね、最後は必ず目標に着地 ---
        L0 = math.log(max(old, 1e-9))
        L1 = math.log(max(target, 1e-9))
        D = L1 - L0
        up = D >= 0
        amp = max(abs(D) * 0.30, 0.025) * vol                   # 波の大きさ(動く幅に比例)
        nwave = 3 + int(min(12, seconds / 25))            # 長い操作ほど波の数を増やす
        waves = []
        for _i in range(nwave):
            k = _eco_rng.randint(1, 3 + nwave)            # 整数周期の sin は始点・終点で0 → 着地がずれない
            waves.append((k, _eco_rng.uniform(0.25, 1.0) * amp / (1 + 0.35 * k), _eco_rng.uniform(-1, 1)))
        # 最初の大波: 動き始めは勢いよく行き過ぎ、途中で押し戻される(上げ→一旦下げ→最終到達 / 下げ→反発→最終到達)
        swing = (1 if up else -1) * amp * _eco_rng.uniform(0.6, 1.1)
        try:
            while True:
                await asyncio.sleep(0.5)
                st2 = (eco.guild(gid).get("stocks") or {}).get(sym)
                if not st2:
                    return
                el = min(time.time() - start, seconds)
                f = el / seconds
                sm = f * f * (3 - 2 * f)                  # なめらかな基準ライン
                env = math.sin(math.pi * f)               # 両端で0になる包絡線
                w = sum(a_ * math.sin(k_ * math.pi * f) for k_, a_, _ph in waves)
                w += swing * math.sin(math.pi * min(1.0, f * 1.6)) ** 2 * (1 - f) * 1.6
                noise = noise * 0.8 + _eco_rng.gauss(0, 0.0035 * vol)
                lp = L0 + D * sm + w + noise * env
                if f >= 1.0:
                    lp = L1
                fl = ECO_HR_FLOOR if st2.get("hr") else 1.0
                st2["price"] = min(ECO_PRICE_MAX, max(fl, math.exp(lp)))
                st2["t"] = time.time()      # 操作中は通常の価格変動を止める(チャートのギザギザ防止)
                ticks += 1
                if ticks % 10 == 0:         # 5秒ごとにだけチャートに記録(足の間隔を保つ)
                    hist = st2.setdefault("hist", [])
                    hist.append(round(st2["price"], 4))
                    del hist[:-ECO_STOCK_HIST]
                if el >= seconds:
                    st2["price"] = min(ECO_PRICE_MAX, max(fl, target))
                    hist = st2.setdefault("hist", [])
                    if hist:
                        hist[-1] = round(st2["price"], 4)
                    finished = True
                    break
        except asyncio.CancelledError:
            return      # 打ち切り: 後始末は新しい操作に任せる(ここで触ると新しい操作とぶつかる)
        finally:
            # 自分が最新のタスクのときだけ登録を外す(打ち切られた古いタスクが新しいタスクの登録を消さないように)
            if _ad_move_tasks.get(key) is asyncio.current_task():
                _ad_move_tasks.pop(key, None)
                _ad_move_origin.pop(key, None)
            st2 = (eco.guild(gid).get("stocks") or {}).get(sym) if finished else None
            if st2:
                # 最後まで動かし切ったときだけ、trend・base を最終価格に合わせて操作後の価格が維持されるようにする
                fl = ECO_HR_FLOOR if st2.get("hr") else 1.0
                ratio = target / origin if origin > 0 else 1.0
                if st2.get("base"):
                    st2["base"] = min(ECO_PRICE_MAX, max(fl, float(st2["base"]) * ratio))
                st2["t"] = time.time()
                eco.save()

    _ad_move_tasks[key] = asyncio.create_task(_run())


# 経済専用画面(/eco)から使える操作(すべて「ログイン中の本人自身」に対する操作)
ECO_WEB_HANDLERS = {"eco_me": act_eco_me, "eco_stock_buy": act_eco_stock_buy, "eco_stock_sell": act_eco_stock_sell,
                    "eco_coinflip": act_eco_coinflip, "eco_roulette": act_eco_roulette,
                    "eco_bj": act_eco_bj, "eco_bj_hit": act_eco_bj_hit, "eco_bj_stand": act_eco_bj_stand,
                    "eco_loan_repay": act_eco_loan_repay, "eco_item_buy": act_eco_item_buy,
                    "eco_market_list": act_eco_market_list, "eco_stock_detail": act_eco_stock_detail,
                    "eco_stock_admin": act_eco_stock_admin, "eco_stock_soldout": act_eco_stock_soldout}


# ───────────────────────── ショップ ─────────────────────────

SHOP_PER = 8


class BuyModal(discord.ui.Modal):
    def __init__(self, iid: str, name: str):
        super().__init__(title=f"購入: {name}"[:45], timeout=300)
        self.iid = iid
        self.amount = discord.ui.TextInput(label="個数(1〜1000)", default="1", min_length=1, max_length=4)
        self.add_item(self.amount)

    async def on_submit(self, interaction: discord.Interaction):
        try:
            n = int(self.amount.value.strip())
            if not 1 <= n <= 1000:
                raise ValueError
        except ValueError:
            return await eph(interaction, "❌ 個数は 1〜1000 の数字で入力してください。")
        try:
            msg = eco_buy(interaction.guild, interaction.user, self.iid, n)
        except SrvAdmError as e:
            return await eph(interaction, f"❌ {e}")
        await eph(interaction, msg)

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("購入モーダルでエラー", exc_info=error)
        await eph(interaction, "⚠️ エラーが発生しました。もう一度お試しください。")


class ShopView(discord.ui.View):
    def __init__(self, owner_id: int, guild: discord.Guild, page: int = 0):
        super().__init__(timeout=180)
        self.owner_id, self.guild, self.page = owner_id, guild, page
        self.show_sold = False   # 売り切れ商品は、ボタンを押したときだけ表示する
        self.rows: list = []
        self.pages = 1
        self.reload()

    def reload(self) -> None:
        self.rows = [(iid, it) for iid, it in eco.guild(self.guild.id)["items"].items()
                     if it.get("price", 0) > 0 and (self.show_sold or it.get("stock", -1) != 0)]
        self.sold_btn.label = "売り切れを隠す" if self.show_sold else "売り切れを表示"
        self.pages = max(1, (len(self.rows) + SHOP_PER - 1) // SHOP_PER)
        self.page = max(0, min(self.page, self.pages - 1))
        self.prev.disabled = self.page <= 0
        self.next.disabled = self.page >= self.pages - 1
        chunk = self.rows[self.page * SHOP_PER:(self.page + 1) * SHOP_PER]
        if chunk:
            self.pick.disabled = False
            # 絵文字は自由入力のため、SelectOption の emoji には渡さず、文字としてラベルに含める(不正な絵文字で表示が壊れないように)
            self.pick.options = [discord.SelectOption(label=eco_iname(it)[:100], value=iid,
                                                      description=(f"{it['price']:,} / " + ("売り切れ" if it["stock"] == 0 else eco_kind_label(it))[:60])[:100])
                                 for iid, it in chunk]
        else:
            self.pick.disabled = True
            self.pick.options = [discord.SelectOption(label="商品がありません", value="_none")]

    def embed(self) -> discord.Embed:
        gid = self.guild.id
        chunk = self.rows[self.page * SHOP_PER:(self.page + 1) * SHOP_PER]
        lines = []
        for iid, it in chunk:
            stock = "**売り切れ**" if it["stock"] == 0 else (f"在庫 {it['stock']}" if it["stock"] > 0 else "")
            lines.append(f"{eco_iname(it)} — **{eco_fmt(gid, it['price'])}** {stock}\n　{eco_kind_label(it)}")
        e = make_embed(f"🏪 ショップ - {self.guild.name}", "\n".join(lines) or "まだ商品がありません。(管理者は `/economy item_set` で追加できます)", BLUE)
        e.set_footer(text=f"{self.page + 1}/{self.pages}ページ ・ 下のメニューで商品を選ぶと購入できます ・ 所持金 {eco.peek(gid, self.owner_id)['bal']:,}")
        return e

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id:
            await interaction.response.send_message("コマンドを実行した本人だけ操作できます。`/shop` で自分用に開いてください。", ephemeral=True)
            return False
        return True

    @discord.ui.select(placeholder="買いたい商品を選ぶ", row=0, options=[discord.SelectOption(label="読み込み中", value="_none")])
    async def pick(self, interaction: discord.Interaction, select: discord.ui.Select):
        iid = select.values[0]
        it = eco.guild(self.guild.id)["items"].get(iid)
        if iid == "_none" or not it:
            return await interaction.response.edit_message(embed=self.embed(), view=self)
        await interaction.response.send_modal(BuyModal(iid, it["name"]))

    @discord.ui.button(label="前へ", emoji="◀️", style=discord.ButtonStyle.secondary, row=1)
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self.reload()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="更新", emoji="🔄", style=discord.ButtonStyle.primary, row=1)
    async def refresh(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.reload()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="次へ", emoji="▶️", style=discord.ButtonStyle.secondary, row=1)
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self.reload()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="売り切れを表示", emoji="🈵", style=discord.ButtonStyle.secondary, row=1)
    async def sold_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.show_sold = not self.show_sold
        self.page = 0
        self.reload()
        await interaction.response.edit_message(embed=self.embed(), view=self)


@bot.tree.command(name="shop", description="アイテムの売買ができるショップを表示します")
@app_commands.guild_only()
async def shop_cmd(interaction: discord.Interaction):
    view = ShopView(interaction.user.id, interaction.guild)
    await interaction.response.send_message(embed=view.embed(), view=view)


# ───────────────────────── /item ─────────────────────────

item_group = app_commands.Group(name="item", description="アイテムの購入・売却・使用・譲渡", guild_only=True)


def _eco_ac_list(pairs, current: str) -> list:
    cur = (current or "").lower()
    out = []
    for iid, it in pairs:
        if cur and cur not in iid and cur not in it["name"].lower():
            continue
        out.append(app_commands.Choice(name=f"{eco_iname(it)} ({iid})"[:100], value=iid))
        if len(out) >= 25:
            break
    return out


async def ac_item_shop(interaction: discord.Interaction, current: str):
    return _eco_ac_list([(i, it) for i, it in eco.guild(interaction.guild_id)["items"].items() if it.get("price", 0) > 0 and it.get("stock", -1) != 0], current)


async def ac_item_inv(interaction: discord.Interaction, current: str):
    items = eco.guild(interaction.guild_id)["items"]
    rec = eco.peek(interaction.guild_id, interaction.user.id)
    return _eco_ac_list([(i, items[i]) for i, n in rec["items"].items() if i in items and n > 0], current)


async def ac_item_all(interaction: discord.Interaction, current: str):
    return _eco_ac_list(list(eco.guild(interaction.guild_id)["items"].items()), current)


@item_group.command(name="buy", description="ショップを介さずにアイテムを購入します")
@app_commands.describe(item="購入するアイテム", amount="個数(既定1)")
@lg_guard
async def item_buy(interaction: discord.Interaction, item: str, amount: app_commands.Range[int, 1, 1000] = 1):
    iid = eco_find_item(interaction.guild.id, item)
    await eph(interaction, eco_buy(interaction.guild, interaction.user, iid, amount))


@item_group.command(name="sell", description="ショップを介さずにアイテムを売却します")
@app_commands.describe(item="売却するアイテム", amount="個数(既定1)")
@lg_guard
async def item_sell(interaction: discord.Interaction, item: str, amount: app_commands.Range[int, 1, 1000] = 1):
    iid = eco_find_item(interaction.guild.id, item)
    await eph(interaction, eco_sell(interaction.guild, interaction.user, iid, amount))


async def eco_use(g: discord.Guild, m: discord.Member, iid: str, n: int) -> str:
    it = eco_item(g.id, iid)
    async with eco_lock(g.id, m.id):
        rec = eco.user(g.id, m.id)
        if m.guild.id != g.id or rec.get("_role_job"):
            raise SrvAdmError("前回の処理結果を確認しています。")
        kind = it["kind"]
        if kind == "normal":
            raise SrvAdmError("このアイテムは使用できません。(コレクション・売買用です)")
        if kind in ("boost", "role"):
            n = 1
        have = rec["items"].get(iid, 0)
        if have < n:
            raise SrvAdmError(f"持っている数が足りません。(所持 {have}個)")
        now = time.time()
        ready = rec["cd"].get(iid, 0)
        if ready > now:
            raise SrvAdmError(f"クールダウン中です。<t:{int(ready)}:R> に使えます。")
        name = eco_iname(it)
        if kind == "money":
            got = eco_change(g.id, m.id, it["value"] * n)
            text = f"{name} を **{n}個** 使いました。\n**+{eco_fmt(g.id, got)}**"
        elif kind == "chest":
            if not it["loot"]:
                raise SrvAdmError("このチェストにはまだ景品が設定されていません。管理者に連絡してください。")
            coins, got_items = 0, {}
            items = eco.guild(g.id)["items"]
            for _ in range(n):
                ent = eco_roll_loot(it["loot"])
                if ent.get("t") == "money":
                    coins += _eco_rng.randint(int(ent["min"]), max(int(ent["min"]), int(ent["max"])))
                elif ent.get("id") in items:
                    got_items[ent["id"]] = got_items.get(ent["id"], 0) + int(ent.get("n", 1))
            if coins:
                coins = eco_change(g.id, m.id, coins)
            for k, v in got_items.items():
                eco_give_item(rec, k, v)
            lines = ([f"{eco_fmt(g.id, coins)}"] if coins else []) + [f"{eco_iname(items[k])} ×{v}" for k, v in got_items.items()]
            text = f"{name} を **{n}個** 開けました!\n🎉 **中身**\n" + ("\n".join(f"・{x}" for x in lines) or "・(空でした…)")
        elif kind == "boost":
            dur = it["duration"] or 3600
            rec["buffs"][iid] = {"exp": now + dur, "pct": int(it["value"])}
            text = f"{name} を使いました。\n⚡ **{_fmt_seconds(dur)}** の間、`/daily` `/work` の収入と、株を売ったときの**利益**が **+{it['value']}%** になります。(株は利益が出たときだけ。損失には倍率はかかりません)"
        else:  # role
            return await _use_role(g,m,iid,copy.deepcopy(it))
        eco_remove_item(rec, iid, n)
        if it["cooldown"] > 0:
            rec["cd"][iid] = now + it["cooldown"]
        eco.save()
        return text


@item_group.command(name="use", description="所持しているアイテムを使用します")
@app_commands.describe(item="使用するアイテム", amount="個数(チェスト・コイン袋のみ複数可)")
@lg_guard
async def item_use(interaction: discord.Interaction, item: str, amount: app_commands.Range[int, 1, 20] = 1):
    iid = eco_find_item(interaction.guild.id, item)
    if eco_item(interaction.guild.id, iid)["kind"] == "role":
        # ロール付与はDiscordへの通信で3秒を超えることがあるので、先に応答を保留にする(失敗時のメッセージも本人にだけ見える)
        await interaction.response.defer(ephemeral=True)
        text = await eco_use(interaction.guild, interaction.user, iid, amount)
        return await interaction.followup.send(text, ephemeral=True, allowed_mentions=NONE)
    text = await eco_use(interaction.guild, interaction.user, iid, amount)
    await interaction.response.send_message(text, allowed_mentions=NONE)


@item_group.command(name="inventory", description="自分のインベントリ(所持アイテム一覧)を確認します")
async def item_inventory(interaction: discord.Interaction):
    g, m = interaction.guild, interaction.user
    items = eco.guild(g.id)["items"]
    rec = eco.peek(g.id, m.id)
    mine = sorted(((iid, n) for iid, n in rec["items"].items() if iid in items and n > 0), key=lambda x: (items[x[0]]["name"], x[0]))
    lines = [f"{eco_iname(items[iid])} ×**{n:,}** 〔{ECO_KIND_SHORT.get(items[iid]['kind'], '')}〕" for iid, n in mine]
    e = _lines_embed(f"🎒 {m.display_name} のインベントリ", lines or ["まだアイテムを持っていません。`/shop` で買えます。"], BLUE)
    e.add_field(name="所持金", value=eco_fmt(g.id, rec["bal"]))
    await interaction.response.send_message(embed=e, ephemeral=True)


@item_group.command(name="give", description="所持しているアイテムを他のメンバーに譲渡します")
@app_commands.describe(user="渡す相手", item="渡すアイテム", amount="個数(既定1)")
@lg_guard
async def item_give(interaction: discord.Interaction, user: discord.Member, item: str, amount: app_commands.Range[int, 1, 1000] = 1):
    if user.guild.id != interaction.guild_id:
        raise SrvAdmError("サーバーが一致しません。")
    g, m = interaction.guild, interaction.user
    _eco_not_bot(user)
    if user.id == m.id:
        raise SrvAdmError("自分自身には渡せません。")
    iid = eco_find_item(g.id, item)
    it = eco_item(g.id, iid)
    src = eco.user(g.id, m.id)
    if src["items"].get(iid, 0) < amount:
        raise SrvAdmError(f"持っている数が足りません。(所持 {src['items'].get(iid, 0)}個)")
    dst = eco.user(g.id, user.id)
    if dst["items"].get(iid, 0) + amount > ECO_HAVE_MAX:
        raise SrvAdmError("相手が持てる上限を超えます。")
    with _trade(g.id,[user.id,m.id]):
        eco_remove_item(src, iid, amount)
        eco_give_item(dst, iid, amount)
        eco.save()
    await interaction.response.send_message(f"🎁 {user.mention} に {eco_iname(it)} を **{amount}個** 渡しました。", allowed_mentions=discord.AllowedMentions(users=[user]))


@item_group.command(name="cooldowns", description="使用したアイテムなどのクールダウン(再使用までの時間)を確認します")
async def item_cooldowns(interaction: discord.Interaction):
    g, m = interaction.guild, interaction.user
    c, rec, items, now = eco.cfg(g.id), eco.peek(g.id, m.id), eco.guild(g.id)["items"], time.time()
    lines = []
    ready = rec["work"] + c["work_cooldown"]
    lines.append("💼 `/work` — " + (f"<t:{int(ready)}:R> に可能" if ready > now else "✅ いまできます"))
    lines.append("🎁 `/daily` — " + ("✅ いま受け取れます" if rec["daily"] != _today() else f"<t:{eco_next_jst_midnight()}:R> に可能"))
    for iid, t in sorted(rec["cd"].items(), key=lambda x: x[1]):
        if t > now and iid in items:
            lines.append(f"{eco_iname(items[iid])} — <t:{int(t)}:R> に使えます")
    await interaction.response.send_message(embed=_lines_embed("⏳ クールダウン", lines, BLUE), ephemeral=True)


@item_group.command(name="duration", description="有効期限があるアクティブなアイテム(ブースト・期限付きロール)の残り時間を確認します")
async def item_duration(interaction: discord.Interaction):
    g, m = interaction.guild, interaction.user
    rec, items, now = eco.user(g.id, m.id), eco.guild(g.id)["items"], time.time()
    lines = []
    for iid, b in list(rec["buffs"].items()):
        if b.get("exp", 0) <= now:
            rec["buffs"].pop(iid, None)
        elif iid in items:
            lines.append(f"⚡ {eco_iname(items[iid])} — 収入・株売却利益 +{b.get('pct', 0)}% / <t:{int(b['exp'])}:R> まで")
    for t in lg.get(g.id)["temp_roles"]:
        if t["u"] == m.id and t["exp"] > now:
            lines.append(f"🏷️ <@&{t['r']}> — <t:{int(t['exp'])}:R> まで")
    await interaction.response.send_message(embed=_lines_embed("⌛ 有効期限つきの効果", lines or ["いま有効な効果はありません。"], BLUE), ephemeral=True, allowed_mentions=NONE)


def eco_effect_text(g: discord.Guild, it: dict) -> str:
    k = it["kind"]
    if k == "money":
        return f"使うと {eco_fmt(g.id, it['value'])} もらえます"
    if k == "boost":
        return f"使うと {_fmt_seconds(it['duration'] or 3600)} の間、/daily /work の収入と株を売ったときの利益が +{it['value']}%"
    if k == "role":
        role = g.get_role(it["role"] or 0)
        return f"使うと {role.mention if role else '(ロール未設定)'} が付与されます" + (f"({_fmt_seconds(it['duration'])}後に解除)" if it["duration"] else "")
    if k == "chest":
        loot = it["loot"]
        if not loot:
            return "景品が未設定です"
        total = sum(max(1, int(x.get("w", 1))) for x in loot)
        items = eco.guild(g.id)["items"]
        out = []
        for x in loot[:12]:
            pct = max(1, int(x.get("w", 1))) * 100 / total
            if x.get("t") == "money":
                out.append(f"・{eco_fmt(g.id, x['min'])}〜{eco_fmt(g.id, x['max'])} ({pct:.1f}%)")
            else:
                out.append(f"・{eco_iname(items[x['id']]) if x.get('id') in items else '(削除済み)'} ×{x.get('n', 1)} ({pct:.1f}%)")
        return "使うと次のどれかが出ます:\n" + "\n".join(out)
    return "使用できません(コレクション・売買用)"


@item_group.command(name="info", description="アイテムの詳細情報を表示します")
@app_commands.describe(item="アイテム")
@lg_guard
async def item_info(interaction: discord.Interaction, item: str):
    g = interaction.guild
    iid = eco_find_item(g.id, item)
    it = eco_item(g.id, iid)
    have = eco.peek(g.id, interaction.user.id)["items"].get(iid, 0)
    e = make_embed(f"{eco_iname(it)}", it.get("desc") or "(説明なし)", BLUE)
    e.add_field(name="種類", value=ECO_KIND_SHORT.get(it["kind"], it["kind"]))
    e.add_field(name="購入価格", value=eco_fmt(g.id, it["price"]) if it["price"] > 0 else "購入不可")
    e.add_field(name="売却価格", value=eco_fmt(g.id, it["sell"]) if it["sell"] > 0 else "売却不可")
    e.add_field(name="在庫", value="無制限" if it["stock"] < 0 else ("—" if it["stock"] == 0 else f"{it['stock']}個"))
    e.add_field(name="クールダウン", value=_fmt_seconds(it["cooldown"]) if it["cooldown"] else "なし")
    e.add_field(name="所持数", value=f"{have:,}個")
    e.add_field(name="効果", value=eco_effect_text(g, it)[:1000], inline=False)
    e.set_footer(text=f"ID: {iid}")
    await interaction.response.send_message(embed=e, allowed_mentions=NONE)


item_buy.autocomplete("item")(ac_item_shop)
item_sell.autocomplete("item")(ac_item_inv)
item_use.autocomplete("item")(ac_item_inv)
item_give.autocomplete("item")(ac_item_inv)
item_info.autocomplete("item")(ac_item_all)

# ───────────────────────── 賭け事・ミニゲーム ─────────────────────────
# 賭け金はゲームを始めた時点で先に引き、結果に応じて払い戻します(どれだけ同時に遊んでも二重に使われません)。
# ※ 進行中にBOTが再起動すると、そのゲームの賭け金は戻りません。

@bot.tree.command(name="coinflip", description="コインを投げて、裏表に所持金を賭けます")
@app_commands.describe(amount="賭け金", side="表か裏か")
@app_commands.choices(side=[app_commands.Choice(name="表", value="heads"), app_commands.Choice(name="裏", value="tails")])
@app_commands.guild_only()
@lg_guard
async def coinflip_cmd(interaction: discord.Interaction, amount: app_commands.Range[int, 1, ECO_MAX], side: app_commands.Choice[str]):
    g, m = interaction.guild, interaction.user
    eco_bet_check(g, m.id, amount)
    if not eco_take(g.id, m.id, amount):
        raise SrvAdmError("所持金が足りません。")
    want = side.value
    win = _eco_rng.random() < cf_win_chance(g.id, m.id)
    result = want if win else ("tails" if want == "heads" else "heads")
    if win:
        eco_change(g.id, m.id, amount * 2)
    eco_record(g.id, m.id, amount if win else -amount)
    names = {"heads": "表", "tails": "裏"}
    e = make_embed("🪙 コインフリップ", f"コインは **{names[result]}** でした!\nあなたの予想: {names[side.value]}", GREEN if win else RED)
    e.add_field(name="結果", value=(f"🎉 **+{eco_fmt(g.id, amount)}**" if win else f"💸 **-{eco_fmt(g.id, amount)}**"))
    e.add_field(name="残高", value=eco_fmt(g.id, eco.peek(g.id, m.id)["bal"]))
    await interaction.response.send_message(embed=e)


@bot.tree.command(name="roulette", description="ルーレットを回して出目に賭けます")
@app_commands.describe(bet="賭け金", choice="賭ける対象(色・奇偶・範囲)", number="数字(0〜36)にぴったり賭ける場合(36倍。choiceより優先)")
@app_commands.choices(choice=[app_commands.Choice(name=v, value=k) for k, v in ROULETTE_CHOICES.items()])
@app_commands.guild_only()
@lg_guard
async def roulette_cmd(interaction: discord.Interaction, bet: app_commands.Range[int, 1, ECO_MAX],
                       choice: Optional[app_commands.Choice[str]] = None, number: Optional[app_commands.Range[int, 0, 36]] = None):
    g, m = interaction.guild, interaction.user
    if choice is None and number is None:
        raise SrvAdmError("`choice`(色・奇偶など)か `number`(数字)のどちらかを指定してください。")
    eco_bet_check(g, m.id, bet)
    if not eco_take(g.id, m.id, bet):
        raise SrvAdmError("所持金が足りません。")
    spin = roulette_spin(g.id, m.id, choice.value if choice else None, number)
    ret = roulette_return(bet, spin, choice.value if choice else None, number)
    mult = ret / bet
    if ret:
        eco_change(g.id, m.id, ret)
    eco_record(g.id, m.id, ret - bet)
    target = f"数字 **{number}**" if number is not None else f"**{ROULETTE_CHOICES[choice.value]}**"
    await interaction.response.send_message(embed=make_embed("🎡 ルーレット", f"{target} に **{eco_fmt(g.id, bet)}** を賭けました。\nホイールを回しています…", BLUE))
    await asyncio.sleep(2)
    e = make_embed("🎡 ルーレット", f"出目は {roulette_color(spin)} **{spin}** !\nあなたの賭け: {target}", GREEN if ret > bet else (YELLOW if ret else RED))
    if ret > bet:
        res_text = f"🎉 **+{eco_fmt(g.id, ret - bet)}**(×{ret // bet})"
    elif ret:
        res_text = f"💸 **-{eco_fmt(g.id, bet - ret)}**(0が出たので賭け金の半分が戻りました)"
    else:
        res_text = f"💸 **-{eco_fmt(g.id, bet)}**"
    e.add_field(name="結果", value=res_text)
    e.add_field(name="残高", value=eco_fmt(g.id, eco.peek(g.id, m.id)["bal"]))
    try:
        await interaction.edit_original_response(embed=e)
    except discord.HTTPException:
        log.warning("ルーレットの結果表示に失敗(支払いは済んでいます) guild=%s user=%s", g.id, m.id)


# ───────────────────────── ブラックジャック(1人 / マルチプレイ) ─────────────────────────

BJ_MAX_PLAYERS = 5
BJ_LOBBY_SEC = 60
BJ_TURN_SEC = 45


class BJGame:
    def __init__(self, g: discord.Guild, host: discord.Member, bet: int, multi: bool):
        self.g, self.bet, self.multi, self.host_id = g, bet, multi, host.id
        self.players = [self._new_player(host)]
        self.deck: list = []
        self.dealer: list = []
        self.turn = -1
        self.state = "lobby" if multi else "play"
        self.message = None

    def _new_player(self, m: discord.Member) -> dict:
        return {"m": m, "hand": [], "bet": self.bet, "done": False, "payout": None}

    def deal(self) -> None:
        self.deck = bj_new_deck()
        self.dealer = [self.deck.pop(), self.deck.pop()]
        for p in self.players:
            p["streak"], p["luck"] = bj_register_game(self.g.id, p["m"].id, not self.multi)
            p["hand"] = [self.deck.pop()]
            p["hand"].append(bj_draw_player(self.deck, p["hand"], p["luck"]))
            p["done"] = bj_is_natural(p["hand"])
        self.state, self.turn = "play", -1

    def cur(self) -> dict:
        return self.players[self.turn]

    def advance_turn(self) -> bool:
        for i in range(self.turn + 1, len(self.players)):
            if not self.players[i]["done"]:
                self.turn = i
                return True
        return False

    def hit(self, p: dict) -> None:
        p["hand"].append(bj_draw_player(self.deck, p["hand"], p.get("luck")))
        if bj_value(p["hand"]) >= 21:
            p["done"] = True

    def double(self, p: dict) -> bool:
        if len(p["hand"]) != 2 or not eco_take(self.g.id, p["m"].id, p["bet"]):
            return False
        p["bet"] *= 2
        p["hand"].append(bj_draw_player(self.deck, p["hand"], p.get("luck")))
        p["done"] = True
        return True

    def settle(self) -> None:
        if any(not bj_is_natural(p["hand"]) and bj_value(p["hand"]) <= 21 for p in self.players):
            dk = max([(p.get("luck") or (0, 0, 0, False))[2] for p in self.players] + [0])
            while bj_dealer_must_hit(self.dealer):
                self.dealer.append(bj_draw_dealer(self.deck, self.dealer, dk))
        for p in self.players:
            pay = bj_payout(p["bet"], p["hand"], self.dealer)
            if pay:
                eco_change(self.g.id, p["m"].id, pay)
            eco_record(self.g.id, p["m"].id, pay - p["bet"])
            p["payout"] = pay
        self.state = "done"

    def lobby_embed(self) -> discord.Embed:
        e = make_embed("🃏 ブラックジャック 参加者募集中",
                       f"ホスト: {self.players[0]['m'].mention}\n参加費(賭け金): **{eco_fmt(self.g.id, self.bet)}**\n"
                       f"「参加する」を押すと賭け金が引かれます。{BJ_LOBBY_SEC}秒後、またはホストが「開始」を押すと始まります。", YELLOW)
        e.add_field(name=f"参加者 ({len(self.players)}/{BJ_MAX_PLAYERS})", value="\n".join(f"{i}. {p['m'].mention}" for i, p in enumerate(self.players, 1)), inline=False)
        return e

    def embed(self) -> discord.Embed:
        done = self.state == "done"
        dv = bj_value(self.dealer)
        dealer = " ".join(self.dealer) + f"  (**{dv}**{' BUST' if dv > 21 else ''})" if done else f"{self.dealer[0]} 🂠"
        e = make_embed("🃏 ブラックジャック", color=BLUE if not done else YELLOW)
        e.add_field(name="ディーラー", value=dealer, inline=False)
        for i, p in enumerate(self.players):
            v = bj_value(p["hand"])
            tag = ""
            if bj_is_natural(p["hand"]):
                tag = " 🌟BLACKJACK"
            elif v > 21:
                tag = " 💥BUST"
            elif p["done"] and not done:
                tag = " ✋STAND"
            line = " ".join(p["hand"]) + f"  (**{v}**){tag}\n賭け金 {eco_fmt(self.g.id, p['bet'])}"
            if done:
                net = p["payout"] - p["bet"]
                line += "\n" + (f"🎉 **+{eco_fmt(self.g.id, net)}**" if net > 0 else (f"🤝 引き分け(返却)" if net == 0 else f"💸 **-{eco_fmt(self.g.id, -net)}**"))
            marker = "▶ " if (not done and i == self.turn) else ""
            e.add_field(name=f"{marker}{p['m'].display_name}", value=line, inline=False)
        if done:
            e.set_footer(text=f"ゲーム終了 / ブラックジャックは{BJ_NATURAL_TEXT}、ディーラーは{'ソフト17でもヒットし、ハード17以上' if BJ_DEALER_HITS_SOFT_17 else '17以上'}で止まります / {BJ_DECKS}デッキ使用")
        else:
            e.set_footer(text=f"{self.players[self.turn]['m'].display_name} さんの番です({BJ_TURN_SEC}秒以内に選ばないと自動でスタンド)")
        return e

    async def next_step(self, interaction: Optional[discord.Interaction]) -> None:
        """今の人が終わっていれば次の人へ。全員終わればディーラーが引いて精算し、画面を更新する"""
        view: Optional[discord.ui.View] = None
        if self.cur()["done"] and not self.advance_turn():
            self.settle()
        else:
            view = BJPlayView(self)
        embed = self.embed()
        if interaction is not None and not interaction.response.is_done():
            await interaction.response.edit_message(embed=embed, view=view)
        elif self.message is not None:
            await self.message.edit(embed=embed, view=view)


class BJPlayView(discord.ui.View):
    def __init__(self, game: BJGame):
        super().__init__(timeout=BJ_TURN_SEC)
        self.game, self.used = game, False
        p = game.cur()
        self.double_btn.disabled = len(p["hand"]) != 2 or eco.peek(game.g.id, p["m"].id)["bal"] < p["bet"]

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.game.cur()["m"].id:
            await interaction.response.send_message("あなたの番ではありません。", ephemeral=True)
            return False
        return True

    async def _act(self, interaction: discord.Interaction, action: str) -> None:
        if self.used:
            return await interaction.response.defer()
        game, p = self.game, self.game.cur()
        if action == "double":
            if not game.double(p):
                return await eph(interaction, "❌ ダブルダウンできません。(最初の2枚のときだけ・賭け金と同額の所持金が必要です)")
        elif action == "hit":
            game.hit(p)
        else:
            p["done"] = True
        self.used = True
        self.stop()
        await game.next_step(interaction)

    @discord.ui.button(label="ヒット", emoji="🃏", style=discord.ButtonStyle.primary)
    async def hit_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._act(interaction, "hit")

    @discord.ui.button(label="スタンド", emoji="✋", style=discord.ButtonStyle.success)
    async def stand_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._act(interaction, "stand")

    @discord.ui.button(label="ダブル", emoji="✖️", style=discord.ButtonStyle.secondary)
    async def double_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._act(interaction, "double")

    async def on_timeout(self) -> None:
        if self.used or self.game.state != "play":
            return
        self.used = True
        try:
            self.game.cur()["done"] = True
            await self.game.next_step(None)
        except Exception:
            log.exception("ブラックジャックの自動スタンドでエラー guild=%s", self.game.g.id)


class BJLobbyView(discord.ui.View):
    def __init__(self, game: BJGame):
        super().__init__(timeout=BJ_LOBBY_SEC)
        self.game = game

    async def _start(self, interaction: Optional[discord.Interaction]) -> None:
        game = self.game
        if game.state != "lobby":
            return
        self.stop()
        game.deal()
        view = None
        if game.advance_turn():
            view = BJPlayView(game)
        else:
            game.settle()
        embed = game.embed()
        if interaction is not None:
            await interaction.response.edit_message(embed=embed, view=view)
        elif game.message is not None:
            await game.message.edit(embed=embed, view=view)

    @discord.ui.button(label="参加する", emoji="🙋", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button):
        game, m = self.game, interaction.user
        if game.state != "lobby":
            return await eph(interaction, "⚠️ すでに始まっています。")
        if any(p["m"].id == m.id for p in game.players):
            return await eph(interaction, "すでに参加しています。")
        if len(game.players) >= BJ_MAX_PLAYERS:
            return await eph(interaction, "❌ 満員です。")
        try:
            eco_bet_check(game.g, m.id, game.bet)
        except SrvAdmError as e:
            return await eph(interaction, f"❌ {e}")
        if not eco_take(game.g.id, m.id, game.bet):
            return await eph(interaction, "❌ 所持金が足りません。")
        game.players.append(game._new_player(m))
        await interaction.response.edit_message(embed=game.lobby_embed(), view=self)

    @discord.ui.button(label="開始", emoji="▶️", style=discord.ButtonStyle.primary)
    async def start(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.game.host_id:
            return await eph(interaction, "❌ 開始できるのはホストだけです。")
        await self._start(interaction)

    @discord.ui.button(label="中止", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        game = self.game
        if interaction.user.id != game.host_id:
            return await eph(interaction, "❌ 中止できるのはホストだけです。")
        if game.state != "lobby":
            return await eph(interaction, "⚠️ すでに始まっています。")
        game.state = "cancelled"
        self.stop()
        for p in game.players:
            eco_change(game.g.id, p["m"].id, p["bet"])
        await interaction.response.edit_message(embed=make_embed("🃏 ブラックジャック", "募集を中止しました。賭け金は全員に返却しました。", GRAY), view=None)

    async def on_timeout(self) -> None:
        try:
            await self._start(None)
        except Exception:
            log.exception("ブラックジャックの自動開始でエラー guild=%s", self.game.g.id)


ECO_BJ_CD = 300          # ソロのブラックジャックのクールタイム(秒)
_bj_cd: dict = {}        # {(サーバーID, ユーザーID): 次に遊べる時刻}


@bot.tree.command(name="blackjack", description="ディーラー相手にブラックジャック(1人またはマルチプレイ)をプレイします")
@app_commands.describe(bet="賭け金", multi="Trueにすると参加者を募集してみんなで遊びます(参加者も同じ賭け金)")
@app_commands.guild_only()
@lg_guard
async def blackjack_cmd(interaction: discord.Interaction, bet: app_commands.Range[int, 1, ECO_MAX], multi: bool = False):
    g, m = interaction.guild, interaction.user
    if not multi:
        # ソロプレイは連射防止のため5分のクールタイム(マルチは自由)
        now = time.time()
        ready = _bj_cd.get((g.id, m.id), 0)
        if ready > now:
            raise SrvAdmError(f"ソロのブラックジャックはクールタイム中です。<t:{int(ready)}:R>(約{_fmt_seconds(ready - now)})にまた遊べます。\n待ち時間なしで遊ぶなら、マルチ(multi:True)か /economyweb のルーレット・コインフリップをどうぞ。")
    eco_bet_check(g, m.id, bet)
    if not eco_take(g.id, m.id, bet):
        raise SrvAdmError("所持金が足りません。")
    if not multi:
        # クールタイムは、ゲームが実際に始まったときだけ開始する(クールタイム中の再挑戦や、賭け金不足などで始まらなかった挑戦では動かない)
        now = time.time()
        _bj_cd[(g.id, m.id)] = now + ECO_BJ_CD
        if len(_bj_cd) > 5000:
            for k in [k for k, v in _bj_cd.items() if v < now]:
                _bj_cd.pop(k, None)
    game = BJGame(g, m, bet, multi)
    if multi:
        await interaction.response.send_message(embed=game.lobby_embed(), view=BJLobbyView(game))
    else:
        game.deal()
        if game.advance_turn():
            await interaction.response.send_message(embed=game.embed(), view=BJPlayView(game))
        else:
            game.settle()
            await interaction.response.send_message(embed=game.embed())
    try:
        game.message = await interaction.original_response()
    except discord.HTTPException:
        log.warning("ブラックジャックのメッセージを取得できませんでした guild=%s", g.id)


# ───────────────────────── じゃんけん(ユーザー対戦) ─────────────────────────

RPS_ACCEPT_SEC = 60
RPS_ROUND_SEC = 60


class RPSGame:
    def __init__(self, g: discord.Guild, a: discord.Member, b: discord.Member, rounds: int, bet: int):
        self.g, self.a, self.b, self.rounds, self.bet = g, a, b, rounds, bet
        self.need = rounds // 2 + 1
        self.score = {a.id: 0, b.id: 0}
        self.picks: dict = {}
        self.history: list = []
        self.round_no = 1
        self.over = False
        self.message = None

    def embed(self, note: str = "") -> discord.Embed:
        e = make_embed("✊ じゃんけん対決", f"{self.a.mention} vs {self.b.mention}\n賭け金 **{eco_fmt(self.g.id, self.bet)}** ずつ / 先に **{self.need}勝** した方が総取り", YELLOW if self.over else BLUE)
        e.add_field(name="スコア", value=f"{self.a.display_name} **{self.score[self.a.id]}** - **{self.score[self.b.id]}** {self.b.display_name}", inline=False)
        if self.history:
            e.add_field(name="経過", value="\n".join(self.history[-6:])[:1000], inline=False)
        if note:
            e.add_field(name="結果", value=note, inline=False)
        elif not self.over:
            e.set_footer(text=f"第{self.round_no}ラウンド: 下のボタンで手を選んでください(相手には見えません / {RPS_ROUND_SEC}秒以内)")
        return e

    def finish(self, winner: Optional[discord.Member]) -> str:
        """精算して、結果の文章を返す。winner が None なら両者に返却"""
        self.over = True
        gid = self.g.id
        if winner is None:
            eco_change(gid, self.a.id, self.bet)
            eco_change(gid, self.b.id, self.bet)
            return "🤝 引き分けのため、賭け金を返却しました。"
        loser = self.b if winner.id == self.a.id else self.a
        eco_change(gid, winner.id, self.bet * 2)
        eco_record(gid, winner.id, self.bet)
        eco_record(gid, loser.id, -self.bet)
        return f"🏆 {winner.mention} の勝ち! **+{eco_fmt(gid, self.bet)}**(相手から獲得)"

    def resolve_round(self) -> Optional[str]:
        """2人の手がそろったときに勝敗を決める。決着したら結果の文章、続くなら None"""
        ha, hb = self.picks[self.a.id], self.picks[self.b.id]
        r = rps_cmp(ha, hb)
        line = f"第{self.round_no}R: {self.a.display_name} {RPS_HANDS[ha]} vs {RPS_HANDS[hb]} {self.b.display_name} → "
        self.picks = {}
        if r == 0:
            self.history.append(line + "あいこ(やり直し)")
            return None
        win = self.a if r > 0 else self.b
        self.score[win.id] += 1
        self.history.append(line + f"{win.display_name} の勝ち")
        self.round_no += 1
        if self.score[win.id] >= self.need:
            return self.finish(win)
        return None


class RPSRoundView(discord.ui.View):
    def __init__(self, game: RPSGame):
        super().__init__(timeout=RPS_ROUND_SEC)
        self.game, self.done = game, False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.game.a.id, self.game.b.id):
            await interaction.response.send_message("この勝負の参加者だけが操作できます。", ephemeral=True)
            return False
        return True

    async def _pick(self, interaction: discord.Interaction, hand: int) -> None:
        game, uid = self.game, interaction.user.id
        if self.done or game.over:
            return await eph(interaction, "⚠️ この勝負はすでに終わっています。")
        if uid in game.picks:
            return await eph(interaction, "すでに選択済みです。相手を待っています。")
        game.picks[uid] = hand
        if len(game.picks) < 2:
            return await eph(interaction, f"あなたは **{RPS_HANDS[hand]}** を選びました。相手の選択を待っています…")
        self.done = True
        self.stop()
        result = game.resolve_round()
        if result is not None:
            return await interaction.response.edit_message(embed=game.embed(result), view=None)
        await interaction.response.edit_message(embed=game.embed(), view=RPSRoundView(game))

    @discord.ui.button(label="グー", emoji="✊", style=discord.ButtonStyle.secondary)
    async def rock(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, 0)

    @discord.ui.button(label="チョキ", emoji="✌️", style=discord.ButtonStyle.secondary)
    async def scissors(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, 1)

    @discord.ui.button(label="パー", emoji="✋", style=discord.ButtonStyle.secondary)
    async def paper(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, 2)

    async def on_timeout(self) -> None:
        game = self.game
        if self.done or game.over:
            return
        self.done = True
        try:
            a_in, b_in = game.a.id in game.picks, game.b.id in game.picks
            if a_in and not b_in:
                note = "⏱️ 時間切れ(" + game.b.display_name + " が選ばなかったため不戦勝)\n" + game.finish(game.a)
            elif b_in and not a_in:
                note = "⏱️ 時間切れ(" + game.a.display_name + " が選ばなかったため不戦勝)\n" + game.finish(game.b)
            else:
                note = "⏱️ 時間切れ(どちらも選ばなかったため中止)\n" + game.finish(None)
            if game.message is not None:
                await game.message.edit(embed=game.embed(note), view=None)
        except Exception:
            log.exception("じゃんけんの時間切れ処理でエラー guild=%s", game.g.id)


class RPSChallengeView(discord.ui.View):
    def __init__(self, game: RPSGame):
        super().__init__(timeout=RPS_ACCEPT_SEC)
        self.game, self.used = game, False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id not in (self.game.a.id, self.game.b.id):
            await interaction.response.send_message("この勝負の参加者だけが操作できます。", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="受けて立つ", emoji="⚔️", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        game = self.game
        if interaction.user.id != game.b.id:
            return await eph(interaction, "❌ 受けられるのは挑戦された人だけです。")
        if self.used:
            return await eph(interaction, "⚠️ すでに処理されています。")
        try:
            eco_bet_check(game.g, game.a.id, game.bet)
            eco_bet_check(game.g, game.b.id, game.bet)
        except SrvAdmError as e:
            return await eph(interaction, f"❌ 開始できません: {e}")
        if not eco_take(game.g.id, game.a.id, game.bet):
            return await eph(interaction, "❌ 挑戦者の所持金が足りません。")
        if not eco_take(game.g.id, game.b.id, game.bet):
            eco_change(game.g.id, game.a.id, game.bet)
            return await eph(interaction, "❌ 所持金が足りません。")
        self.used = True
        self.stop()
        game.message = interaction.message
        await interaction.response.edit_message(content=None, embed=game.embed(), view=RPSRoundView(game))

    @discord.ui.button(label="断る / 取り消す", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.used:
            return await eph(interaction, "⚠️ すでに処理されています。")
        self.used = True
        self.stop()
        who = "挑戦を取り消しました" if interaction.user.id == self.game.a.id else "挑戦を断りました"
        await interaction.response.edit_message(content=None, embed=make_embed("✊ じゃんけん対決", f"{interaction.user.mention} が{who}。(賭け金は引かれていません)", GRAY), view=None)

    async def on_timeout(self) -> None:
        if self.used:
            return
        self.used = True
        try:
            if self.game.message is not None:
                await self.game.message.edit(content=None, embed=make_embed("✊ じゃんけん対決", "時間切れで、挑戦は無効になりました。(賭け金は引かれていません)", GRAY), view=None)
        except discord.HTTPException:
            pass


@bot.tree.command(name="rps", description="他のユーザーとじゃんけん勝負をして賭けます")
@app_commands.describe(user="対戦相手", rounds="勝負の回数(先に過半数を取った方が総取り)", bet="1人あたりの賭け金")
@app_commands.choices(rounds=[app_commands.Choice(name="1回勝負", value=1), app_commands.Choice(name="3回勝負(先に2勝)", value=3),
                              app_commands.Choice(name="5回勝負(先に3勝)", value=5)])
@app_commands.guild_only()
@lg_guard
async def rps_cmd(interaction: discord.Interaction, user: discord.Member, rounds: app_commands.Choice[int], bet: app_commands.Range[int, 1, ECO_MAX]):
    g, m = interaction.guild, interaction.user
    _eco_not_bot(user)
    if user.id == m.id:
        raise SrvAdmError("自分自身とは対戦できません。")
    eco_bet_check(g, m.id, bet)
    game = RPSGame(g, m, user, rounds.value, bet)
    e = make_embed("✊ じゃんけん対決 申し込み", f"{m.mention} が {user.mention} にじゃんけんを挑みました!\n**{rounds.name}** / 賭け金 **{eco_fmt(g.id, bet)}** ずつ(勝った方が総取り)\n"
                   f"{user.mention} は {RPS_ACCEPT_SEC}秒以内に「受けて立つ」を押してください。(押すまで賭け金は引かれません)", YELLOW)
    view = RPSChallengeView(game)
    await interaction.response.send_message(f"{user.mention}", embed=e, view=view, allowed_mentions=discord.AllowedMentions(users=[user]))
    try:
        game.message = await interaction.original_response()
    except discord.HTTPException:
        log.warning("じゃんけんのメッセージを取得できませんでした guild=%s", g.id)

# ───────────────────────── 管理者用: /money(所持金の増減・移行) ─────────────────────────

money_group = app_commands.Group(name="money", description="所持金の管理(サーバー管理者向け)",
                                 default_permissions=discord.Permissions(manage_guild=True), guild_only=True)


async def _eco_admin_done(interaction: discord.Interaction, head: str, user: discord.Member, note: str) -> None:
    g = interaction.guild
    await interaction.response.send_message(f"{head}\n{user.mention} の残高: **{eco_fmt(g.id, eco.peek(g.id, user.id)['bal'])}**", allowed_mentions=NONE)
    await send_log(g, make_embed("💰 所持金の変更", f"{note}\n実行者: {interaction.user} (`{interaction.user.id}`)", GRAY))


@money_group.command(name="plus", description="ユーザーの所持金を増やします")
@app_commands.describe(user="対象ユーザー", amount="増やす金額")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def money_plus(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, ECO_MAX]):
    g = interaction.guild
    _eco_not_bot(user)
    got = eco_change(g.id, user.id, amount)
    eco_tx(g.id, user.id, got, "管理者: plus", interaction.user.id)
    await _eco_admin_done(interaction, f"➕ **{eco_fmt(g.id, got)}** 追加しました。" + ("(上限に達したため一部のみ)" if got < amount else ""),
                          user, f"{user} (`{user.id}`) +{got:,}")


@money_group.command(name="minus", description="ユーザーの所持金を減らします")
@app_commands.describe(user="対象ユーザー", amount="減らす金額")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def money_minus(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, ECO_MAX]):
    g = interaction.guild
    _eco_not_bot(user)
    got = -eco_change(g.id, user.id, -amount)
    eco_tx(g.id, user.id, -got, "管理者: minus", interaction.user.id)
    await _eco_admin_done(interaction, f"➖ **{eco_fmt(g.id, got)}** 減らしました。" + ("(所持金が足りなかったため0まで)" if got < amount else ""),
                          user, f"{user} (`{user.id}`) -{got:,}")


@money_group.command(name="set", description="ユーザーの所持金を指定した金額にします")
@app_commands.describe(user="対象ユーザー", amount="設定する金額")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def money_set(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 0, ECO_MAX]):
    g = interaction.guild
    _eco_not_bot(user)
    delta = eco_change(g.id, user.id, amount - eco.peek(g.id, user.id)["bal"])
    eco_tx(g.id, user.id, delta, f"管理者: set {amount}", interaction.user.id)
    await _eco_admin_done(interaction, f"✏️ 所持金を **{eco_fmt(g.id, amount)}** にしました。", user, f"{user} (`{user.id}`) = {amount:,}")


@money_group.command(name="history", description="管理者の操作・送金の履歴を表示します")
@app_commands.describe(user="このユーザーのみ", count="表示件数(1〜30)")
@app_commands.checks.has_permissions(manage_guild=True)
async def money_history(interaction: discord.Interaction, user: Optional[discord.User] = None, count: app_commands.Range[int, 1, 30] = 15):
    g = interaction.guild
    h = [x for x in eco.guild(g.id)["log"] if not user or x["u"] == user.id]
    lines = [f"<t:{x['t']}:f> <@{x['u']}> **{x['d']:+,}** {x['why']}" + (f" (by <@{x['by']}>)" if x.get("by") else "") for x in reversed(h[-count:])]
    await interaction.response.send_message(embed=_lines_embed("📜 所持金の履歴", lines, GRAY), ephemeral=True, allowed_mentions=NONE)


# ── 移行(インポート) ──

ECO_BACKUP_DIR = os.path.join(DATA_DIR, "economy_backup")
_eco_import_last: dict = {}


def _eco_backup_path(gid: int) -> str:
    return os.path.join(ECO_BACKUP_DIR, f"{int(gid)}.json")


def _eco_backup_write(gid: int, payload: str) -> None:
    os.makedirs(ECO_BACKUP_DIR, exist_ok=True)
    tmp = _eco_backup_path(gid) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(payload)
    os.replace(tmp, _eco_backup_path(gid))


def _eco_backup_read(gid: int) -> Optional[dict]:
    try:
        with open(_eco_backup_path(gid), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def eco_commit_import(g: discord.Guild, data: dict, use_max: bool) -> dict:
    """取り込む。ショップに無いアイテム名は取り込まず、{名前: 個数} で返す"""
    unmatched: dict = {}
    for uid, v in data.items():
        rec = eco.user(g.id, uid)
        if v["bal"] is not None:
            rec["bal"] = max(rec["bal"], v["bal"]) if use_max else v["bal"]
        for key, n in v["items"].items():
            try:
                iid = eco_find_item(g.id, key, strict=True)
            except SrvAdmError:
                unmatched[key] = unmatched.get(key, 0) + n
                continue
            cur = rec["items"].get(iid, 0)
            rec["items"][iid] = min(ECO_HAVE_MAX, max(cur, n) if use_max else n)
    eco.save()
    return unmatched


def eco_preview_embed(g: discord.Guild, name: str, data: dict) -> discord.Embed:
    here = [(g.get_member(u), v) for u, v in data.items()]
    here = [(m, v) for m, v in here if m and not m.bot]
    users = eco.guild(g.id)["users"]
    changed = sum(1 for u in data if users.get(str(u), {}).get("bal", 0) > 0)
    total = sum(v["bal"] or 0 for v in data.values())
    names = {n for v in data.values() for n in v["items"]}
    unknown = [n for n in names if not _eco_has_item(g.id, n)]
    e = make_embed("📥 インポートの確認", f"**{name}** から **{len(data):,}人分**(合計 {eco_fmt(g.id, total)})を読み込みました。\nまだ何も変更していません。内容を確認して、下のボタンを押してください。", YELLOW)
    e.add_field(name="このサーバーにいる人", value=f"{len(here):,}人")
    e.add_field(name="すでに所持金がある人", value=f"{changed:,}人(「上書き」だとその値が置き換わります)")
    top = sorted(here, key=lambda x: -(x[1]["bal"] or 0))[:5]
    if top:
        e.add_field(name="上位5人(プレビュー)", value="\n".join(f"{i}. {m.mention} — {eco_fmt(g.id, v['bal'] or 0)}" for i, (m, v) in enumerate(top, 1)), inline=False)
    if names:
        e.add_field(name="アイテム", value=f"{len(names)}種類を検出 / ショップと一致しない: {len(unknown)}種類"
                    + (("\n" + "、".join(sorted(unknown)[:10]) + "\n→ 先に `/economy item_set` か `/economy item_import` でアイテムを登録すると取り込まれます") if unknown else ""), inline=False)
    e.set_footer(text="取り込み前の状態は自動でバックアップされ、/money undo_import で元に戻せます")
    return e


def _eco_has_item(gid: int, key: str) -> bool:
    try:
        eco_find_item(gid, key, strict=True)
        return True
    except SrvAdmError:
        return False


class EcoImportView(discord.ui.View):
    def __init__(self, owner_id: int, guild: discord.Guild, name: str, data: dict):
        super().__init__(timeout=300)
        self.owner_id, self.guild, self.name, self.data, self.used = owner_id, guild, name, data, False
        self.mark = _import_mark(eco, guild.id)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.owner_id or interaction.guild_id != self.guild.id or not interaction.user.guild_permissions.manage_guild:
            await interaction.response.send_message("コマンドを実行した本人だけ操作できます。", ephemeral=True)
            return False
        return True

    async def _go(self, interaction: discord.Interaction, use_max: bool):
        if self.used:
            return await interaction.response.send_message("すでに実行済みです。", ephemeral=True)
        self.used = True
        self.stop()
        await interaction.response.edit_message(content="⏳ 取り込んでいます…", embed=None, view=None)
        g = self.guild
        try:
            unmatched = await _confirm_import(self,interaction,eco,_eco_backup_path(g.id),use_max)
        except (OSError,discord.HTTPException,SrvAdmError):
            return await interaction.edit_original_response(content="データ・取引・権限の変更、または保存エラーのため中止しました。プレビューを再作成してください。")
        await send_log(g, make_embed("📥 所持金のインポート", f"{self.name}: {len(self.data):,}人分({'高い方を採用' if use_max else '上書き'})\n実行者: {interaction.user} (`{interaction.user.id}`)", GREEN))
        note = (f"\n⚠️ ショップに無いアイテムは取り込んでいません: " + "、".join(f"{k}×{v}" for k, v in list(unmatched.items())[:10])) if unmatched else ""
        await interaction.edit_original_response(
            content=f"✅ {len(self.data):,}人分を取り込みました。`/moneytop` で確認できます。{note}\n"
                    "・元のBOTは、二重に使われないよう停止または無効化してください。\n"
                    "・やり直す場合は `/money undo_import`(取り込み後に増減した分も元に戻ります)")

    @discord.ui.button(label="上書きして取り込む", emoji="📥", style=discord.ButtonStyle.primary)
    async def overwrite(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._go(interaction, False)

    @discord.ui.button(label="高い方を採用して取り込む", emoji="⬆️", style=discord.ButtonStyle.success)
    async def keep_max(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._go(interaction, True)

    @discord.ui.button(label="キャンセル", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.used = True
        self.stop()
        await interaction.response.edit_message(content="キャンセルしました。(何も変更していません)", embed=None, view=None)


async def _eco_read_attachment(file: discord.Attachment) -> bytes:
    if file.size > 5 * 1024 * 1024:
        raise SrvAdmError("ファイルが大きすぎます。(5MBまで)")
    return await file.read()


@money_group.command(name="import", description="他の経済BOT(Noctalyなど)から所持金・アイテムを移行します(確認してから取り込み)")
@app_commands.describe(file="CSVまたはJSON(列: id, balance(またはmoney/coins/cash), 任意で items)")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def money_import(interaction: discord.Interaction, file: discord.Attachment):
    g = interaction.guild
    now = time.time()
    if now - _eco_import_last.get(g.id, 0) < 30:
        raise SrvAdmError("インポートは30秒に1回までです。")
    raw = await _eco_read_attachment(file)
    _eco_import_last[g.id] = now
    await interaction.response.defer(ephemeral=True)
    try:
        data = await run_heavy(parse_eco_file, file.filename, raw)
    except (ValueError, UnicodeError, csv.Error):
        _eco_import_last.pop(g.id, None)
        return await interaction.followup.send("❌ ファイルを読み取れませんでした。CSV(1行目に列名)またはJSONで、`id` と `balance`(または money / coins / cash)の列が必要です。`/money migrate` を確認してください。", ephemeral=True)
    if not data:
        _eco_import_last.pop(g.id, None)
        return await interaction.followup.send("❌ 取り込めるデータがありませんでした。列名(`id`, `balance`)を確認してください。", ephemeral=True)
    await interaction.followup.send(embed=eco_preview_embed(g, file.filename, data), view=EcoImportView(interaction.user.id, g, file.filename, data),
                                    ephemeral=True, allowed_mentions=NONE)


@money_group.command(name="undo_import", description="直前のインポートを取り消し、取り込み前の状態に戻します")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def money_undo_import(interaction: discord.Interaction):
    g = interaction.guild
    async with _lock_for("import",g.id,eco):
        mark=_import_mark(eco,g.id)
        users=await run_heavy(_eco_backup_read,g.id)
        actor=await g.fetch_member(interaction.user.id)
        if (not actor.guild_permissions.manage_guild or not _can_import(eco,g.id) or
                mark!=_import_mark(eco,g.id) or not isinstance(users,dict)):
            raise SrvAdmError("権限、取引、状態の変更、またはバックアップを確認してください。")
        eco.guild(g.id)["users"] = users
        eco.save()
        try:
            os.remove(_eco_backup_path(g.id))
        except OSError:
            pass
    await send_log(g, make_embed("↩️ 所持金のインポートを取り消し", f"実行者: {interaction.user} (`{interaction.user.id}`)", YELLOW))
    await eph(interaction, f"✅ 取り込み前の状態({len(users):,}人分)に戻しました。")


@money_group.command(name="migrate", description="Noctalyなど他の経済BOTから移行する手順を表示します")
@app_commands.checks.has_permissions(manage_guild=True)
async def money_migrate(interaction: discord.Interaction):
    e = make_embed("🚚 経済データの移行ガイド", "Noctaly など、他の経済BOTから乗り換える手順です。\n"
                   "**取り込む前にプレビューが出て**、取り込み後も `/money undo_import` で元に戻せます。", BLUE)
    e.add_field(name="コマンドは同じ名前です", value="`/balance` `/daily` `/work` `/moneytop` `/pay` `/profile` `/shop` `/coinflip` `/blackjack` `/roulette` `/rps` `/item ...` `/money plus|minus`\n"
                "メンバーは今までと同じコマンドで遊べます。", inline=False)
    e.add_field(name="① ショップのアイテムを用意する(アイテムを移す場合)", value="・移行元から出力したアイテム一覧(CSV/JSON)があれば `/economy item_import file:(ファイル)`\n"
                "　列: `id`(半角英数) `name` `price` `sell` `desc` `emoji` `kind` `stock` `cooldown` `duration` `value`\n"
                "・無ければ `/economy item_set` で1つずつ登録(チェストは `/economy loot_add` で景品を設定)", inline=False)
    e.add_field(name="② 所持金・持ち物を取り込む", value="1. 移行元のBOTで、ユーザーごとの所持金データをCSV/JSONで出力\n2. `/money import file:(ファイル)`\n3. プレビューを確認して「取り込む」\n"
                "列名は `id`(ユーザーID)と `balance`(`money` `coins` `cash` `wallet` なども可)。持ち物は `items` 列(`sword:2;potion:1` 形式、またはJSONの {名前: 個数})。\n"
                "ショップのアイテムと **ID または名前が完全一致** したものだけ取り込みます。", inline=False)
    e.add_field(name="③ エクスポートできないBOT", value="`id,balance` の2列だけのCSVを自作して②の方法で取り込めます。\n```\nid,balance\n123456789012345678,15000\n```", inline=False)
    e.add_field(name="④ 取り込んだあと", value="・元のBOTは、二重に使われないよう**停止または無効化**\n・`/moneytop` で順位を確認\n・金額やクールダウンは `/economy config` で調整", inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True)


# ───────────────────────── 管理者用: /economy(設定・ショップ・チェスト) ─────────────────────────

economy_group = app_commands.Group(name="economy", description="経済機能の設定・ショップの管理(サーバー管理者向け)",
                                   default_permissions=discord.Permissions(manage_guild=True), guild_only=True)


@economy_group.command(name="config", description="経済機能の設定(指定した項目のみ変更・省略で現在の設定を表示)")
@app_commands.describe(symbol="通貨の記号(絵文字など)", name="通貨の名前", start_balance="初めての人の所持金", debt_max="借金の上限(0=借金禁止)",
                       daily_amount="/daily の基本報酬", daily_streak_bonus="連続1日あたりの追加ボーナス", daily_streak_cap="ボーナスが増える最大日数",
                       work_min="/work の最小報酬", work_max="/work の最大報酬", work_cooldown="/work の間隔(秒)",
                       pay_enabled="/pay(送金)を許可する", pay_fee="送金手数料(%)", gamble_enabled="ギャンブルを許可する", max_bet="1回の賭け金の上限(0=無制限)",
                       eco_enabled="経済機能全体を有効にする(オフで全コマンドが止まる)", market_enabled="フリマを有効にする", auction_enabled="オークションを有効にする", company_enabled="会社を有効にする",
                       stock_enabled="仮想株(/stock)を許可する", drop_enabled="コインドロップを有効にする", drop_rate="コインが落ちる確率(‰・1000分の1)",
                       drop_min="ドロップの最小額", drop_max="ドロップの最大額", drop_cooldown="次に落ちるまでの最短間隔(秒)", rank_include_stocks="ランキングに株の評価額を含める(総資産)")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_config(interaction: discord.Interaction, symbol: Optional[app_commands.Range[str, 1, 10]] = None, name: Optional[app_commands.Range[str, 1, 10]] = None,
                     start_balance: Optional[app_commands.Range[int, 0, 10 ** 9]] = None, debt_max: Optional[app_commands.Range[int, 0, 10 ** 9]] = None,
                     daily_amount: Optional[app_commands.Range[int, 0, 10 ** 9]] = None, daily_streak_bonus: Optional[app_commands.Range[int, 0, 10 ** 9]] = None,
                     daily_streak_cap: Optional[app_commands.Range[int, 0, 3650]] = None,
                     work_min: Optional[app_commands.Range[int, 0, 10 ** 9]] = None, work_max: Optional[app_commands.Range[int, 0, 10 ** 9]] = None,
                     work_cooldown: Optional[app_commands.Range[int, 0, 604800]] = None, pay_enabled: Optional[bool] = None,
                     pay_fee: Optional[app_commands.Range[int, 0, 100]] = None, gamble_enabled: Optional[bool] = None,
                     max_bet: Optional[app_commands.Range[int, 0, ECO_MAX]] = None, stock_enabled: Optional[bool] = None,
                     drop_enabled: Optional[bool] = None, drop_rate: Optional[app_commands.Range[int, 0, 1000]] = None,
                     drop_min: Optional[app_commands.Range[int, 0, 10 ** 9]] = None, drop_max: Optional[app_commands.Range[int, 0, 10 ** 9]] = None,
                     drop_cooldown: Optional[app_commands.Range[int, 0, 86400]] = None, rank_include_stocks: Optional[bool] = None,
                     eco_enabled: Optional[bool] = None, market_enabled: Optional[bool] = None, auction_enabled: Optional[bool] = None,
                     company_enabled: Optional[bool] = None):
    g = interaction.guild
    c = eco.cfg(g.id)
    new = dict(eco_enabled=eco_enabled, market_enabled=market_enabled, auction_enabled=auction_enabled, company_enabled=company_enabled, symbol=symbol, name=name, start_balance=start_balance, debt_max=debt_max, daily_amount=daily_amount, daily_streak_bonus=daily_streak_bonus,
               daily_streak_cap=daily_streak_cap, work_min=work_min, work_max=work_max, work_cooldown=work_cooldown,
               pay_enabled=pay_enabled, pay_fee=pay_fee, gamble_enabled=gamble_enabled, max_bet=max_bet, stock_enabled=stock_enabled, drop_enabled=drop_enabled, drop_rate=drop_rate,
               drop_min=drop_min, drop_max=drop_max, drop_cooldown=drop_cooldown, rank_include_stocks=rank_include_stocks)
    lo = new["work_min"] if new["work_min"] is not None else c["work_min"]
    hi = new["work_max"] if new["work_max"] is not None else c["work_max"]
    if lo > hi:
        raise SrvAdmError("/work の最小報酬が最大報酬を超えています。")
    changed = []
    for k, v in new.items():
        if v is not None:
            c[k] = v
            changed.append(f"`{k}` = `{v}`")
    if not changed:
        onoff = lambda b: "ON" if b else "OFF"
        return await eph(interaction, f"**現在の設定**\n通貨: {c['symbol']} {c['name']} / 初期所持金 {c['start_balance']:,} / 借金上限 {c['debt_max']:,}(0=禁止)\n"
                                      f"/daily: {c['daily_amount']:,} + 連続ボーナス {c['daily_streak_bonus']:,}×最大{c['daily_streak_cap']}日\n"
                                      f"/work: {c['work_min']:,}〜{c['work_max']:,} / 間隔 {_fmt_seconds(c['work_cooldown'])}\n"
                                      f"送金: {onoff(c['pay_enabled'])}(手数料 {c['pay_fee']}%) / ギャンブル: {onoff(c['gamble_enabled'])}(上限 {c['max_bet']:,}・0=無制限)\n"
                                      f"仮想株: {onoff(c.get('stock_enabled', True))} / アイテム: {len(eco.guild(g.id)['items'])}/{ECO_ITEM_MAX}種類\n"
                                      f"コインドロップ: {onoff(c.get('drop_enabled', True))}(確率 {c['drop_rate']}‰ = {c['drop_rate'] / 100:.1f}% / {c['drop_min']:,}〜{c['drop_max']:,} / 間隔 {_fmt_seconds(c['drop_cooldown'])})\n"
                                      f"ランキング: 株込み(総資産) {onoff(c.get('rank_include_stocks', True))}\n"
                                      f"経済全体: {onoff(c.get('eco_enabled', True))} / フリマ: {onoff(c.get('market_enabled', True))} / "
                                      f"オークション: {onoff(c.get('auction_enabled', True))} / 会社: {onoff(c.get('company_enabled', True))}")
    eco.save()
    await eph(interaction, "✅ 更新しました:\n" + "\n".join(changed))


CHANNEL_MODE_CHOICES = [app_commands.Choice(name=v, value=k) for k, v in ECO_CHANNEL_MODES.items()]


@economy_group.command(name="channel", description="経済を使えるチャンネル/使えないチャンネルを設定(何も指定しないと現在の設定を表示)")
@app_commands.describe(mode="使える範囲", add="一覧に追加するチャンネル", remove="一覧から外すチャンネル", clear="一覧を空にする")
@app_commands.choices(mode=CHANNEL_MODE_CHOICES)
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_channel(interaction: discord.Interaction, mode: Optional[app_commands.Choice[str]] = None, add: Optional[discord.TextChannel] = None,
                      remove: Optional[discord.TextChannel] = None, clear: Optional[bool] = None):
    c = eco.cfg(interaction.guild.id)
    ids = [str(x) for x in c.get("eco_channels", [])]
    if clear:
        ids = []
    if add and str(add.id) not in ids:
        ids.append(str(add.id))
    if remove:
        ids = [x for x in ids if x != str(remove.id)]
    if len(ids) > 100:
        raise SrvAdmError("チャンネルは100個までです。")
    new_mode = mode.value if mode else c.get("eco_channel_mode", "all")
    if new_mode == "allow" and not ids and (mode or add or remove or clear):
        raise SrvAdmError("「選んだチャンネルだけ」にするには、`add` でチャンネルを1つ以上追加してください。")
    if mode or add or remove or clear:
        c["eco_channel_mode"], c["eco_channels"] = new_mode, ids
        eco.save()
        return await eph(interaction, "✅ 更新しました\n" + eco_channel_text(c))
    await eph(interaction, "**経済を使えるチャンネル**\n" + eco_channel_text(c))


ITEM_KIND_CHOICES = [app_commands.Choice(name=v[:100], value=k) for k, v in ECO_KINDS.items()]


@economy_group.command(name="item_set", description="アイテムを追加・編集します(IDが新しければ追加、既存なら指定した項目だけ変更)")
@app_commands.describe(id="アイテムID(半角英小文字・数字・_-、20文字まで)", name="表示名(30文字まで)", emoji="絵文字", desc="説明(200文字まで)",
                       price="購入価格(0=ショップで買えない)", sell="売却価格(0=売れない)", kind="種類", stock="在庫(-1=無制限、0=売り切れ)",
                       cooldown="使用後のクールダウン(秒)", duration="効果の持続時間(秒)。ブースト/ロールで使用", value="コイン袋=もらえる額 / ブースト=上がる%(1〜400)",
                       role="ロール種類のときに付与するロール")
@app_commands.choices(kind=ITEM_KIND_CHOICES)
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_item_set(interaction: discord.Interaction, id: str, name: Optional[app_commands.Range[str, 1, 30]] = None, emoji: Optional[app_commands.Range[str, 1, 8]] = None,
                       desc: Optional[app_commands.Range[str, 1, 200]] = None, price: Optional[app_commands.Range[int, 0, ECO_MAX]] = None,
                       sell: Optional[app_commands.Range[int, 0, ECO_MAX]] = None, kind: Optional[app_commands.Choice[str]] = None,
                       stock: Optional[app_commands.Range[int, -1, 10 ** 6]] = None, cooldown: Optional[app_commands.Range[int, 0, 31536000]] = None,
                       duration: Optional[app_commands.Range[int, 0, 31536000]] = None, value: Optional[app_commands.Range[int, 0, ECO_MAX]] = None,
                       role: Optional[discord.Role] = None):
    g = interaction.guild
    iid = id.strip().lower()
    if not ECO_ID_RE.fullmatch(iid):
        raise SrvAdmError("IDは半角英小文字・数字・`_` `-` の1〜20文字にしてください。(例: potion)")
    items = eco.guild(g.id)["items"]
    new = iid not in items
    if new:
        if not name:
            raise SrvAdmError("新しいアイテムには `name`(表示名)が必要です。")
        if len(items) >= ECO_ITEM_MAX:
            raise SrvAdmError(f"アイテムは{ECO_ITEM_MAX}種類までです。")
    it = copy.deepcopy(items[iid]) if not new else copy.deepcopy(ECO_ITEM_DEFAULT)
    for k, v in (("name", name), ("emoji", emoji), ("desc", desc), ("price", price), ("sell", sell), ("kind", kind.value if kind else None),
                 ("stock", stock), ("cooldown", cooldown), ("duration", duration), ("value", value)):
        if v is not None:
            it[k] = v
    if role is not None:
        if p := role_problem(interaction, role, True):
            raise SrvAdmError(f"ロール: {p}")
        it["role"] = role.id
    if it["kind"] == "money" and it["value"] <= 0:
        raise SrvAdmError("コイン袋には `value`(もらえる金額)を1以上で指定してください。")
    if it["kind"] == "boost" and not 1 <= it["value"] <= 400:
        raise SrvAdmError("ブーストには `value`(上がる%)を 1〜400 で指定してください。`duration`(秒)も指定できます。(省略時は1時間)")
    if it["kind"] == "role" and not it["role"]:
        raise SrvAdmError("ロール種類には `role` を指定してください。")
    items[iid] = it
    eco.save()
    await send_log(g, make_embed("🏪 アイテムの" + ("追加" if new else "編集"), f"`{iid}` {eco_iname(it)}\n実行者: {interaction.user} (`{interaction.user.id}`)", GRAY))
    extra = "\n⚠️ チェストは `/economy loot_add` で景品を設定してください。" if it["kind"] == "chest" and not it["loot"] else ""
    await eph(interaction, f"✅ アイテムを{'追加' if new else '更新'}しました: {eco_iname(it)} (`{iid}`) / 種類 {ECO_KIND_SHORT[it['kind']]} / "
                           f"購入 {eco_fmt(g.id, it['price']) if it['price'] else '不可'} / 売却 {eco_fmt(g.id, it['sell']) if it['sell'] else '不可'}{extra}")


@economy_group.command(name="item_remove", description="アイテムを削除します(全員の持ち物からも消えます)")
@app_commands.describe(item="削除するアイテム")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_item_remove(interaction: discord.Interaction, item: str):
    g = interaction.guild
    iid = eco_find_item(g.id, item, strict=True)
    it = eco.guild(g.id)["items"].pop(iid)
    holders = 0
    for rec in eco.guild(g.id)["users"].values():
        if rec.get("items", {}).pop(iid, None) is not None:
            holders += 1
        rec.get("cd", {}).pop(iid, None)
        rec.get("buffs", {}).pop(iid, None)
    for other in eco.guild(g.id)["items"].values():  # 他のチェストの景品に入っていたら外す
        other["loot"] = [x for x in other.get("loot", []) if x.get("id") != iid]
    eco.save()
    await send_log(g, make_embed("🏪 アイテムの削除", f"`{iid}` {eco_iname(it)}(持っていた人 {holders}人)\n実行者: {interaction.user} (`{interaction.user.id}`)", YELLOW))
    await eph(interaction, f"🗑️ {eco_iname(it)} を削除しました。(持っていた {holders}人の持ち物からも消えました)")


@economy_group.command(name="item_list", description="登録されている全アイテム(買えないものも含む)を表示します")
@app_commands.checks.has_permissions(manage_guild=True)
async def eco_item_list(interaction: discord.Interaction):
    g = interaction.guild
    lines = [f"`{iid}` {eco_iname(it)} 〔{ECO_KIND_SHORT.get(it['kind'], '')}〕 購入 {it['price']:,} / 売却 {it['sell']:,}"
             + (f" / 在庫 {it['stock']}" if it["stock"] >= 0 else "") for iid, it in eco.guild(g.id)["items"].items()]
    await interaction.response.send_message(embed=_lines_embed(f"🏪 アイテム一覧 ({len(lines)}/{ECO_ITEM_MAX})", lines or ["まだありません。`/economy item_set` で追加できます。"], BLUE), ephemeral=True)


@economy_group.command(name="item_import", description="アイテム一覧のファイル(CSV/JSON)をまとめて登録します(移行用)")
@app_commands.describe(file="CSVまたはJSON(列: id, name, price, sell, desc, emoji, kind, stock, cooldown, duration, value)", overwrite="同じIDのアイテムを上書きする")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_item_import(interaction: discord.Interaction, file: discord.Attachment, overwrite: bool = False):
    g = interaction.guild
    raw = await _eco_read_attachment(file)
    await interaction.response.defer(ephemeral=True)
    try:
        data = await run_heavy(parse_eco_item_file, file.filename, raw)
    except (ValueError, UnicodeError, csv.Error):
        return await interaction.followup.send("❌ ファイルを読み取れませんでした。CSV(1行目に列名)またはJSONで、`name` の列が必要です。", ephemeral=True)
    items = eco.guild(g.id)["items"]
    added = updated = skipped = 0
    for iid, it in data.items():
        if iid in items:
            if overwrite:
                keep = items[iid]
                it["loot"], it["role"] = keep.get("loot", []), keep.get("role")
                items[iid] = it
                updated += 1
            else:
                skipped += 1
        elif len(items) < ECO_ITEM_MAX:
            items[iid] = it
            added += 1
        else:
            skipped += 1
    eco.save()
    await send_log(g, make_embed("🏪 アイテムのインポート", f"追加 {added} / 更新 {updated} / スキップ {skipped}\n実行者: {interaction.user} (`{interaction.user.id}`)", GREEN))
    note = "\n※ ロール種類・チェストの景品は、ファイルでは設定できません。`/economy item_set role:` と `/economy loot_add` で設定してください。"
    await interaction.followup.send(f"✅ 追加 **{added}** / 更新 **{updated}** / スキップ **{skipped}**(同じID・上限超過)\n`/economy item_list` で確認できます。{note}", ephemeral=True)


async def ac_item_chest(interaction: discord.Interaction, current: str):
    return _eco_ac_list([(i, it) for i, it in eco.guild(interaction.guild_id)["items"].items() if it.get("kind") == "chest"], current)


@economy_group.command(name="loot_add", description="チェストの景品を追加します(コインの範囲か、アイテムのどちらか)")
@app_commands.describe(chest="チェストのアイテム", weight="出やすさ(大きいほど出やすい)", coins_min="景品がコインのとき: 最小額", coins_max="景品がコインのとき: 最大額(省略=最小額と同じ)",
                       item="景品がアイテムのとき: そのアイテム", item_amount="景品がアイテムのとき: 個数")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_loot_add(interaction: discord.Interaction, chest: str, weight: app_commands.Range[int, 1, 10000],
                       coins_min: Optional[app_commands.Range[int, 0, ECO_MAX]] = None, coins_max: Optional[app_commands.Range[int, 0, ECO_MAX]] = None,
                       item: Optional[str] = None, item_amount: app_commands.Range[int, 1, 1000] = 1):
    g = interaction.guild
    cid = eco_find_item(g.id, chest, strict=True)
    ch = eco_item(g.id, cid)
    if ch["kind"] != "chest":
        raise SrvAdmError("そのアイテムはチェストではありません。(`/economy item_set kind:チェスト` で種類を変えられます)")
    if (coins_min is None) == (item is None):
        raise SrvAdmError("景品は、コイン(`coins_min`)かアイテム(`item`)の **どちらか1つ** を指定してください。")
    if len(ch["loot"]) >= 25:
        raise SrvAdmError("景品は1つのチェストにつき25個までです。")
    if item is not None:
        iid = eco_find_item(g.id, item, strict=True)
        if iid == cid:
            raise SrvAdmError("チェスト自身は景品にできません。")
        ent = {"t": "item", "id": iid, "n": item_amount, "w": weight}
        label = f"{eco_iname(eco_item(g.id, iid))} ×{item_amount}"
    else:
        hi = coins_max if coins_max is not None else coins_min
        if hi < coins_min:
            raise SrvAdmError("最大額が最小額より小さいです。")
        ent = {"t": "money", "min": coins_min, "max": hi, "w": weight}
        label = f"{eco_fmt(g.id, coins_min)}〜{eco_fmt(g.id, hi)}"
    ch["loot"].append(ent)
    eco.save()
    await eph(interaction, f"✅ {eco_iname(ch)} の景品に {label}(重み {weight})を追加しました。(現在 {len(ch['loot'])}個)\n`/item info` で確率を確認できます。")


@economy_group.command(name="loot_clear", description="チェストの景品をすべて消します")
@app_commands.describe(chest="チェストのアイテム")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_loot_clear(interaction: discord.Interaction, chest: str):
    g = interaction.guild
    cid = eco_find_item(g.id, chest, strict=True)
    ch = eco_item(g.id, cid)
    n = len(ch["loot"])
    ch["loot"] = []
    eco.save()
    await eph(interaction, f"🧹 {eco_iname(ch)} の景品({n}個)を消しました。")


eco_item_remove.autocomplete("item")(ac_item_all)
eco_loot_add.autocomplete("chest")(ac_item_chest)
eco_loot_add.autocomplete("item")(ac_item_all)
eco_loot_clear.autocomplete("chest")(ac_item_chest)


@economy_group.command(name="stock_add", description="仮想株の銘柄を追加・変更します")
@app_commands.describe(symbol="銘柄コード(半角英字2〜6文字。例: AZQR)", name="銘柄名(20文字まで)", price="初期価格(1以上)")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_stock_add(interaction: discord.Interaction, symbol: app_commands.Range[str, 2, 6], name: app_commands.Range[str, 1, 20],
                        price: app_commands.Range[int, 1, 10 ** 9]):
    g = interaction.guild
    sym = symbol.strip().upper()
    if not re.fullmatch(r"[A-Z0-9]{2,6}", sym):
        raise SrvAdmError("銘柄コードは半角英数字2〜6文字にしてください。(例: AZQR)")
    mk = eco_market(g.id)
    new = sym not in mk
    if not new and len(mk) >= 1000 and sym not in mk:
        raise SrvAdmError("銘柄は1000種類までです。")
    mk[sym] = {"name": name.strip(), "price": float(price), "open": float(price), "day": _today(), "t": time.time(), "hist": [], "hh": [], "dd": [], "steps": 0,
               "base": float(price), "fast": 1 if sym in ECO_STOCK_FAST else 0}
    eco.save()
    await eph(interaction, f"✅ 銘柄を{'追加' if new else '更新'}しました: `{sym}` {name.strip()}(初期価格 {eco_fmt(g.id, price)})")


@economy_group.command(name="stock_remove", description="仮想株の銘柄を削除します(保有者の株も消え、買い戻し分は返金されません)")
@app_commands.describe(symbol="削除する銘柄コード")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_stock_remove(interaction: discord.Interaction, symbol: str):
    g = interaction.guild
    mk = eco_market(g.id)
    sym = _stock_sym(mk, symbol)
    st = mk.pop(sym)
    holders = 0
    for rec in eco.guild(g.id)["users"].values():
        if rec.get("stocks", {}).pop(sym, None) is not None:
            holders += 1
    eco.save()
    await eph(interaction, f"🗑️ 銘柄 `{sym}` {st.get('name', '')} を削除しました。(保有していた {holders}人の株も消えました)")


@economy_group.command(name="role_add", description="ロールをコインで買えるようにします(/roles のロールショップに追加)")
@app_commands.describe(role="売るロール", price="価格(コイン)", duration="期限(秒・0=永久。指定すると期限が来ると自動で外れます)",
                       emoji="絵文字(省略で🏷️)", desc="説明(200文字まで)", stock="在庫(-1=無制限)")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def eco_role_add(interaction: discord.Interaction, role: discord.Role, price: app_commands.Range[int, 1, ECO_MAX],
                       duration: Optional[app_commands.Range[int, 0, 31536000]] = None,
                       emoji: Optional[app_commands.Range[str, 1, 8]] = None,
                       desc: Optional[app_commands.Range[str, 1, 200]] = None,
                       stock: Optional[app_commands.Range[int, -1, 10 ** 6]] = None):
    g = interaction.guild
    if p := role_problem(interaction, role, True):
        raise SrvAdmError(f"ロール: {p}")
    items = eco.guild(g.id)["items"]
    iid = next((k for k, it in items.items() if it.get("kind") == "role" and it.get("role") == role.id), None)
    new = iid is None
    if new:
        if len(items) >= ECO_ITEM_MAX:
            raise SrvAdmError(f"アイテムは{ECO_ITEM_MAX}種類までです。(/economy item_remove で不要なものを削除できます)")
        iid = f"r{role.id}"          # ロールIDから必ず一意なIDを作る
        it = copy.deepcopy(ECO_ITEM_DEFAULT)
    else:
        it = items[iid]
    it["name"] = role.name[:30]
    it["emoji"] = ((emoji or it.get("emoji") or "🏷️") or "🏷️")[:8]
    it["desc"] = (desc if desc is not None else it.get("desc", ""))[:200]
    it["price"], it["kind"], it["role"] = price, "role", role.id
    it["duration"] = int(duration or 0)
    if stock is not None:
        it["stock"] = stock
    items[iid] = it
    eco.save()
    await send_log(g, make_embed("🏷️ ロールショップに" + ("追加" if new else "変更"),
                                 f"{eco_iname(it)} → {role.mention}\n価格 {eco_fmt(g.id, price)}"
                                 + (f" / 期限 {_fmt_seconds(it['duration'])}" if it["duration"] else "")
                                 + f"\n実行者: {interaction.user} (`{interaction.user.id}`)", GRAY))
    await eph(interaction, f"✅ {eco_iname(it)} をロールショップに{'追加' if new else '更新'}しました。\n"
                           f"価格 {eco_fmt(g.id, price)} / {role.mention}"
                           + (f" / 期限 {_fmt_seconds(it['duration'])}(期限が来ると自動で外れます)" if it["duration"] else "")
                           + "\nメンバーは `/roles` で購入できます。")


def _eco_role_items(g: discord.Guild) -> list:
    """ロールショップに出す商品(kind=role で価格1以上)を安い順で"""
    rows = [(iid, it) for iid, it in eco.guild(g.id)["items"].items()
            if it.get("kind") == "role" and it.get("price", 0) > 0]
    rows.sort(key=lambda x: (x[1]["price"], x[0]))
    return rows


class RoleShopSelect(discord.ui.Select):
    def __init__(self, view_items: list):
        self.map = dict(view_items)
        opts = []
        for iid, it in view_items[:25]:
            d = (f"{it['price']:,}コイン" + (" / 期限つき" if it.get("duration") else ""))[:100]
            em = it.get("emoji") or "🏷️"
            opts.append(discord.SelectOption(value=iid, label=(it["name"] or iid)[:100], description=d,
                                             emoji=em if 1 <= len(em) <= 4 else None))
        super().__init__(placeholder="購入するロールを選んでください", options=opts)

    async def callback(self, interaction: discord.Interaction):
        self.view.chosen = self.values[0]
        it = self.map[self.values[0]]
        self.view.buy_btn.label = f"購入({it['price']:,}コイン)"
        self.view.buy_btn.disabled = False
        await interaction.response.edit_message(view=self.view)


class RoleShopView(discord.ui.View):
    def __init__(self, g: discord.Guild, view_items: list):
        super().__init__(timeout=180)
        self.g = g
        self.map = dict(view_items)
        self.chosen: Optional[str] = None
        self.add_item(RoleShopSelect(view_items))
        self.buy_btn = discord.ui.Button(label="↑ ロールを選んでください", style=discord.ButtonStyle.primary, disabled=True)
        self.buy_btn.callback = self.buy
        self.add_item(self.buy_btn)

    async def buy(self, interaction: discord.Interaction):
        if interaction.guild_id != self.g.id:
            return await _eph(interaction,"サーバーが違います。")
        iid = self.chosen
        it = self.map.get(iid) if iid else None
        role = self.g.get_role(it.get("role") or 0) if it else None
        if it is None or role is None:
            return await interaction.response.send_message("このロールは現在販売されていません。もう一度 `/roles` を実行してください。", ephemeral=True)
        if it.get("duration", 0) <= 0 and role in interaction.user.roles:
            return await interaction.response.send_message(f"あなたはすでに {role.mention} を持っています。", ephemeral=True)
        if not _safe_auto(self.g,role) or interaction.guild_id!=self.g.id:
            return await interaction.response.send_message("このロールは付与できません。",ephemeral=True)
        await interaction.response.defer(ephemeral=True)
        try:
            if not _admit("shop",(self.g.id,interaction.user.id),1,3):
                raise SrvAdmError("少し待ってからもう一度お試しください。")
            async with _lock_for("shop",self.g.id,interaction.user.id):
                latest=eco_item(self.g.id,iid)
                if latest.get("role")!=role.id or latest.get("kind")!="role":
                    raise SrvAdmError("商品が変わりました。ショップを開き直してください。")
                bought = eco_buy(self.g, interaction.user, iid, 1)
                used = await eco_use(self.g, interaction.user, iid, 1)
        except SrvAdmError as e:
            return await interaction.followup.send(f"❌ {e}", ephemeral=True)
        await interaction.followup.send(f"✅ {bought}\n{used}", ephemeral=True)


@bot.tree.command(name="roles", description="コインで買えるロールの一覧を表示し、その場で購入できます")
@app_commands.guild_only()
@lg_guard
async def roles_cmd(interaction: discord.Interaction):
    g = interaction.guild
    items = _eco_role_items(g)
    if not items:
        raise SrvAdmError("このサーバーには、まだ買えるロールがありません。サーバー管理者が `/economy role_add` で登録できます。")
    lines = []
    for iid, it in items[:25]:
        lines.append(f"{eco_iname(it)} — **{eco_fmt(g.id, it['price'])}**"
                     + (f"({_fmt_seconds(it['duration'])}の期限つき)" if it.get("duration") else ""))
    e = make_embed("🏷️ ロールショップ", "\n".join(lines), BLUE)
    e.set_footer(text="下のメニューでロールを選び、「購入」を押すと、その場でロールが付きます。所持金は /balance で確認できます。" if len(items) <= 25
                  else f"全{len(items)}種類のうち上位25種類を表示しています。")
    await interaction.response.send_message(embed=e, view=RoleShopView(g, items), ephemeral=True)


# ───────────── コインドロップ(発言 → 一定確率でコインが落ちる → 先着1人がゲット。過疎対策も兼ねる) ─────────────

_last_drop: dict = {}          # {サーバーID: 次に落ちてもよい時刻(monotonicでなくunix時刻)}


class CoinDropView(discord.ui.View):
    def __init__(self, g: discord.Guild, dropper: discord.Member, amount: int):
        super().__init__(timeout=60)
        self.g, self.dropper, self.amount = g, dropper, amount
        self.claimed = False
        self.message: Optional[discord.Message] = None

    @discord.ui.button(label="コインを拾う", emoji="💰", style=discord.ButtonStyle.primary)
    async def grab(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.claimed:
            return await interaction.response.send_message("残念! 先を越されました…", ephemeral=True)
        if interaction.user.bot or not isinstance(interaction.user, discord.Member):
            return await interaction.response.defer()
        self.claimed = True
        self.stop()
        got = eco_change(self.g.id, interaction.user.id, self.amount)
        eco_tx(self.g.id, interaction.user.id, got, f"コインドロップ(先着 / 落とした人 {self.dropper.id})")
        bonus = eco_change(self.g.id, self.dropper.id, self.amount * DROP_DROPPER_PCT // 100)
        if bonus:
            eco_tx(self.g.id, self.dropper.id, bonus, "コインドロップ(落とした人へのボーナス)")
        for c in self.children:
            c.disabled = True
        e = make_embed("💰 コインを拾った!", f"**{interaction.user.mention}** が先着で **{eco_fmt(self.g.id, self.amount)}** をゲット!", GREEN)
        await interaction.response.edit_message(embed=e, view=self)

    async def on_timeout(self):
        if self.claimed:
            return
        for c in self.children:
            c.disabled = True
        try:
            await self.message.edit(embed=make_embed("💰 コイン", "誰も拾わないまま、コインは消えてしまいました…", GRAY), view=None)
        except discord.HTTPException:
            pass


_drop_pity: dict = {}      # {サーバーID: 前回ドロップから数えた発言数}。増えるほどドロップしやすくなる
DROP_PITY_STEP, DROP_PITY_CAP = 100, 200   # 100発言ごとに確率+100%(200発言で上限=3倍)
DROP_JACKPOT, DROP_JACKPOT_MULT = 0.05, 3  # 5%で大当たり(金額3倍)
DROP_DROPPER_PCT = 20                     # 落とした人にも、拾われたとき金額の20%が入る


async def on_message_coin_drop(message: discord.Message) -> None:
    g, m = message.guild, message.author
    if g is None or m.bot or not isinstance(m, discord.Member):
        return
    if not isinstance(message.channel, (discord.TextChannel, discord.Thread)):
        return
    c = eco.cfg(g.id)
    if not c.get("eco_enabled", True) or not c.get("drop_enabled", True) or c.get("drop_rate", 0) <= 0:
        return
    if not eco_channel_ok(message.channel, g.id):
        return
    now = time.time()
    if _last_drop.get(g.id, 0) > now:
        return
    if not can_post(message.channel, g.me):
        return
    pity = _drop_pity[g.id] = _drop_pity.get(g.id, 0) + 1
    if _eco_rng.random() * 1000 >= min(1000, c["drop_rate"] * (1 + min(pity, DROP_PITY_CAP) / DROP_PITY_STEP)):
        return
    _drop_pity[g.id] = 0
    amount = _eco_rng.randint(min(c["drop_min"], c["drop_max"]), max(c["drop_min"], c["drop_max"]))
    jackpot = _eco_rng.random() < DROP_JACKPOT
    if jackpot:
        amount *= DROP_JACKPOT_MULT
    log.info("コインドロップ: guild=%s user=%s 額=%s 大当たり=%s 発言数=%s", g.id, m.id, amount, jackpot, pity)
    _last_drop[g.id] = now + max(0, c["drop_cooldown"])
    view = CoinDropView(g, m, amount)
    e = make_embed("🎰 大当たり! コインが大量に落ちた!" if jackpot else "💰 コインが落ちた!", f"{m.mention} が **{eco_fmt(g.id, amount)}** を落とした!\n**先着1人** がゲット!(60秒で消えます)\n落とした人にも拾われると +{DROP_DROPPER_PCT}% が入ります。", YELLOW)
    try:
        view.message = await message.channel.send(embed=e, view=view)
    except discord.HTTPException:
        _last_drop[g.id] = 0


@bot.tree.command(name="coindrop", description="コインをその場に落とします(先着1人がゲット。管理者向け)")
@app_commands.guild_only()
@app_commands.describe(amount="落とす金額(省略で設定値の範囲からランダム)", channel="落とすチャンネル(省略でこのチャンネル)")
@app_commands.checks.has_permissions(manage_guild=True)
@lg_guard
async def coindrop_cmd(interaction: discord.Interaction, amount: Optional[app_commands.Range[int, 1, ECO_MAX]] = None,
                       channel: Optional[discord.TextChannel] = None):
    g = interaction.guild
    ch = channel or interaction.channel
    if not isinstance(ch, (discord.TextChannel, discord.Thread)):
        raise SrvAdmError("テキストチャンネルに落としてください。")
    if not can_post(ch, g.me):
        raise SrvAdmError(f"BOTが #{ch.name} で発言できません。権限を確認してください。")
    c = eco.cfg(g.id)
    if amount is None:
        amount = _eco_rng.randint(min(c["drop_min"], c["drop_max"]), max(c["drop_min"], c["drop_max"]))
    view = CoinDropView(g, interaction.user, amount)
    e = make_embed("💰 コインが落ちた!", f"{interaction.user.mention} が **{eco_fmt(g.id, amount)}** を落とした!\n**先着1人** がゲット!(60秒で消えます)", YELLOW)
    try:
        view.message = await ch.send(embed=e, view=view)
    except discord.HTTPException:
        raise SrvAdmError("コインを落とせませんでした。BOTの権限を確認してください。")
    await eph(interaction, f"✅ {ch.mention} に {eco_fmt(g.id, amount)} を落としました。\n先着1人がゲットできます。")


# ═════════════════════════ 経済プラス: フリマ・オークション / 個人間の貸し借り / 会社 / 順位抜かれ通知 ═════════════════════════
# データは economy.json の各サーバー内 "ep" に保存。残高の増減は await を挟まないので二重処理にならない。
# スラッシュコマンド(/market /lend /company /ranknotify)と、/economyweb(フリマ・貸借・会社タブ)で共通の処理を使う。

EP_FEE = 5                  # フリマ・オークションの手数料(%)
EP_LIST_MAX = 5             # 1人が同時に出品できる数
EP_LOAN_MAX_DAYS, EP_LOAN_MAX_RATE, EP_LOAN_LIMIT = 30, 50, 3   # 最長日数 / 最大利息(%) / 1人が同時に借りられる件数
EP_OFFER_SEC = 3600         # 貸付の申し込みの有効時間
EP_CO_COST, EP_CO_BASE, EP_CO_MAXLV, EP_CO_MAX = 10000, 300, 10, 3   # 設立費 / レベル1あたりの時給 / 最大Lv / 1人の会社数
EP_CO_INV_RATE, EP_CO_INV_CAP, EP_CO_SCANDAL = 0.002, 30000, 0.01    # 出資の時間あたり配当率 / Lvごとの出資上限 / 1時間あたりの不祥事確率
_rk_prev: dict = {}
_rk_last: dict = {}


def ep(gid: int) -> dict:
    g = eco.guild(gid)
    e = g.setdefault("ep", {})
    for k, v in (("seq", 0), ("listings", {}), ("loans", {}), ("cos", {})):
        e.setdefault(k, v)
    return e


def ep_next(gid: int) -> str:
    e = ep(gid)
    e["seq"] += 1
    return str(e["seq"])


def ep_credit(gid: int, uid: int, n: int) -> None:
    """借金の自動返済を通さず、そのまま残高に戻す(預かっていたお金の返却用)"""
    rec = eco.user(gid, uid)
    _credit_cash(rec,int(n))
    eco.save()


def ep_dm(uid: int, text: str) -> None:
    if _notices is not None:
        _notices.append((uid,text))
        return
    if len(_hint_tasks)>=100:
        log.warning("DM通知枠が上限に達しました")
        return
    u = bot.get_user(uid)
    if u:
        t = asyncio.create_task(try_dm(u, text))
        _hint_tasks.add(t)
        t.add_done_callback(_hint_tasks.discard)


def ep_iname(gid: int, iid: str) -> str:
    it = eco.guild(gid)["items"].get(iid)
    return eco_iname(it) if it else iid


def ep_find_member(g: discord.Guild, text: str) -> discord.Member:
    t = str(text or "").strip()
    if t.isdigit():
        m = g.get_member(int(t))
    else:
        low = t.lower()
        pool = [x for x in g.members if not x.bot]
        hit = [x for x in pool if low in (x.name.lower(), x.display_name.lower(), (x.global_name or "").lower())]
        hit = hit or [x for x in pool if low and (low in x.name.lower() or low in x.display_name.lower())]
        m = hit[0] if len(hit) == 1 else None
    if m is None or m.bot:
        raise SrvAdmError("相手が見つからないか、候補が複数あります。ユーザーIDで指定してください。")
    return m


# ───────────── フリマ(固定価格)とオークション ─────────────
market_group = app_commands.Group(name="market", description="アイテムの個人間売買(フリマ)とオークション", guild_only=True)
# Journal protects the market and role reservations. Existing JSON remains the main store.
_db = sqlite3.connect(os.path.join(DATA_DIR,"azq-guard.sqlite3"),timeout=1)
_db.execute("PRAGMA synchronous=FULL")
_db.executescript("""
CREATE TABLE IF NOT EXISTS attempts(gid INTEGER,uid INTEGER,n INTEGER,start REAL,until REAL,PRIMARY KEY(gid,uid));
CREATE TABLE IF NOT EXISTS changes(id INTEGER PRIMARY KEY AUTOINCREMENT,gid INTEGER,payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS snapshots(gid INTEGER PRIMARY KEY, rev INTEGER NOT NULL);
""")
for _g,_u,_n,_ts,_until in _db.execute("SELECT * FROM attempts"):
    if _ts > time.time()-900 and _n:
        verify_fails[(_g,_u)] = [_n,_ts]
    if _until > time.time():
        verify_lock[(_g,_u)] = _until

def _journal_watermark():
    return _db.execute("SELECT max(id) FROM changes").fetchone()[0]

def _prune_journal(mark):
    with _db:
        for gid,rev in _db.execute("SELECT gid,max(id) FROM changes WHERE id<=? GROUP BY gid",(mark,)).fetchall():
            _db.execute("INSERT OR REPLACE INTO snapshots VALUES (?,?)",(gid,rev))
        _db.execute("DELETE FROM changes WHERE id<=?",(mark,))

def _restore_market():
    known = dict(_db.execute("SELECT gid,max(rev) FROM (SELECT gid,rev FROM snapshots UNION ALL SELECT gid,id AS rev FROM changes) GROUP BY gid"))
    for gid, data in eco.data.items():
        if data.get("_guard_rev",0)>known.get(int(gid),0):
            raise RuntimeError("取引記録が不足しています。対応するSQLiteファイルが必要です。")
    for gid,rev in _db.execute("SELECT * FROM snapshots"):
        if eco.data.get(str(gid),{}).get("_guard_rev",0)<rev:
            raise RuntimeError("経済ファイルと取引記録の世代が一致しません。同じバックアップを使用してください。")
    for seq,gid,payload in _db.execute("SELECT id,gid,payload FROM changes ORDER BY id"):
        g = eco.guild(gid)
        if g.get("_guard_rev",0)>=seq:
            continue
        state = json.loads(payload)
        _apply_market(gid,state)
        g["_guard_rev"] = seq
        eco._dirty = True

def _market_state(gid,uids,lid=None,item=None):
    g = eco.guild(gid)
    e = ep(gid)
    return dict(users={str(u):g["users"].get(str(u)) for u in uids if u is not None},
                lid=lid, listing=e["listings"].get(lid), number=e["seq"],
                item=item, product=g["items"].get(item))

def _apply_market(gid, state):
    g = eco.guild(gid)
    e = ep(gid)
    e["seq"] = state["number"]
    def set_value(table,k,v):
        if k is None:
            return
        if v is None:
            table.pop(k,None)
        elif k in table:
            table[k].clear()
            table[k].update(v)
        else:
            table[k] = v
    for uid,rec in state["users"].items():
        set_value(g["users"],uid,rec)
    set_value(e["listings"],state["lid"],state["listing"])
    set_value(g["items"],state["item"],state["product"])
    for entry in state.get("entries",[]):
        g["log"].append(entry)
        cap(g["log"],3000)

_notices = None
@contextmanager
def _trade(gid, users, lid=None, item=None):
    global _notices
    if _notices is not None:
        raise RuntimeError("nested transaction")
    snapshot = copy.deepcopy(_market_state(gid,users,lid,item))
    g = eco.guild(gid)
    log_before = list(g["log"])
    _notices = []
    try:
        yield
        state = _market_state(gid,users,lid,item)
        if g["log"] and (not log_before or g["log"][-1] is not log_before[-1]):
            previous = {id(r) for r in log_before}
            state["entries"] = [r for r in g["log"] if id(r) not in previous]
        payload = json.dumps(state,ensure_ascii=False,separators=(",",":"))
        with _db:
            rev = _db.execute("INSERT INTO changes(gid,payload) VALUES (?,?)",(gid,payload)).lastrowid
    except BaseException:
        _apply_market(gid,snapshot)
        g["log"][:] = log_before
        raise
    finally:
        notices, _notices = _notices,None
    g["_guard_rev"] = rev
    eco.save()
    for uid,msg in notices:
        try:
            ep_dm(uid,msg)
        except Exception:
            log.warning("取引通知を送信できませんでした guild=%s",gid)

def _market_op(fn):
    @functools.wraps(fn)
    def commit(g,m,*args,**kwargs):
        if m.guild.id != g.id:
            raise SrvAdmError("サーバーが一致しません")
        e = ep(g.id)
        if fn.__name__=="mk_create":
            lid = str(e["seq"]+1)
            item = args[0] if args else kwargs["iid"]
        else:
            lid = str(args[0] if args else kwargs["lid"])
            item = e["listings"].get(lid,{}).get("item")
        listing = e["listings"].get(lid,{})
        with _trade(g.id,[m.id,listing.get("bidder"),listing.get("seller")],lid,item):
            return fn(g,m,*args,**kwargs)
    return commit

def _credit_item(rec,iid,n):
    accepted = min(n, max(0,ECO_HAVE_MAX-rec["items"].get(iid,0)))
    if accepted:
        eco_give_item(rec,iid,accepted)
    if accepted < n:
        hold = rec.setdefault("_market_hold",{})
        hold[iid] = hold.get(iid,0)+n-accepted
    return n-accepted

def _credit_cash(rec,n):
    accepted = min(n,max(0,ECO_MAX-rec["bal"]))
    rec["bal"] += accepted
    if accepted < n:
        rec["_cash_hold"] = rec.get("_cash_hold",0)+n-accepted
    return n-accepted

@market_group.command(name="claim",description="上限を超えた取引の預かり金・アイテムを受け取ります")
@lg_guard
async def market_claim(interaction:discord.Interaction):
    gid, uid = interaction.guild_id, interaction.user.id
    rec = eco.user(gid,uid)
    with _trade(gid,[uid]):
        cash = rec.pop("_cash_hold",0)
        left = _credit_cash(rec,cash)
        items = rec.pop("_market_hold",{})
        remaining = sum(_credit_item(rec,i,n) for i,n in items.items())
    await interaction.response.send_message(
        f"受取額 {cash-left:,} / 個数 {sum(items.values())-remaining:,}。残りの預かり金 {left:,} / 個数 {remaining:,}",
        ephemeral=True)

async def _finish_reservation(g,uid,rec,job,success):
    if rec.get("_role_job") != job:
        return
    if success and job["exp"]:
        c = lg.get(g.id)
        rows = c["temp_roles"]
        row = next((t for t in rows if (t["u"],t["r"])==(uid,job["rid"])),None)
        if row is None:
            rows.append({"u":uid,"r":job["rid"],"exp":job["exp"],"by":0})
        else:
            row["exp"] = max(row["exp"],job["exp"])
        lg.save()
        if not await lg.flush_async():
            raise SrvAdmError("期限記録の保存を再試行します。")
    with _trade(g.id,[uid]):
        if not success:
            _credit_item(rec,job["iid"],1)
        elif job["cd"]:
            rec["cd"][job["iid"]] = job["cd"]
        rec.pop("_role_job",None)

async def _use_role(g,m,iid,it):
    rid = it["role"]
    async with _lock_for("role",g.id,m.id,rid):
        role = g.get_role(rid or 0)
        current = await g.fetch_member(m.id)
        rec = eco.user(g.id,m.id)
        if (not _safe_auto(g,role) or current.joined_at!=m.joined_at or rec.get("_role_job")
                or eco.guild(g.id)["items"].get(iid) != it or rec["items"].get(iid,0)<1):
            raise SrvAdmError("権限・所持数または処理中のロールを確認してください。")
        rows = lg.get(g.id)["temp_roles"]
        prior = next((r for r in rows if (r["u"],r["r"])==(m.id,rid)),None)
        if role in current.roles and (not prior or not it["duration"]):
            raise SrvAdmError("既に取得済みです。アイテムは所持品に残ります。")
        if it["duration"] and not prior and len(rows)>=5000:
            raise SrvAdmError("期限付きロールが上限です。")
        now = time.time()
        job = dict(iid=iid,rid=rid,created=now,cd=now+it["cooldown"] if it["cooldown"] else 0,
                   exp=(max(now,prior["exp"] if prior else now)+it["duration"]) if it["duration"] else 0)
        with _trade(g.id,[m.id],item=iid):
            eco_remove_item(rec,iid,1)
            rec["_role_job"] = job
        try:
            await current.add_roles(role,reason="AZQ BOT ロール商品")
        except (discord.HTTPException,TimeoutError):
            raise SrvAdmError("付与結果を確認中です。未付与ならアイテムを戻します。") from None
        await _finish_reservation(g,m.id,rec,job,True)
        return f"ロール {role.mention} を付与しました。"+(f"期限 <t:{int(job['exp'])}:R>" if job["exp"] else "")

async def _reconcile_jobs(g):
    for uid,rec in list(eco.data.get(str(g.id),{}).get("users",{}).items()):
        job = rec.get("_role_job")
        if not job or time.time()-job["created"] < 60:
            continue
        try:
            async with eco_lock(g.id,int(uid)), _lock_for("role",g.id,int(uid),job["rid"]):
                if rec.get("_role_job") != job:
                    continue
                try:
                    member = await g.fetch_member(int(uid))
                    ok = any(r.id==job["rid"] for r in member.roles)
                except discord.NotFound:
                    ok = False
                await _finish_reservation(g,int(uid),rec,job,ok)
        except (discord.HTTPException,SrvAdmError):
            log.warning("ロール付与の照合保留 guild=%s",g.id)

_restore_market()

@_market_op
def mk_create(g, m, iid: str, n: int, price: int, kind: str, minutes: int, buyout: int = 0) -> str:
    eco_feature(g.id, "auction_enabled" if kind == "auction" else "market_enabled", "オークション" if kind == "auction" else "フリマ")
    e, it = ep(g.id), eco_item(g.id, iid)
    if kind not in ("sale", "auction"):
        raise SrvAdmError("出品の種類が正しくありません。")
    if not 1 <= n <= 1000 or not 1 <= price <= ECO_MAX:
        raise SrvAdmError("個数は1〜1000、価格は1以上で指定してください。")
    if not 5 <= minutes <= 4320:
        raise SrvAdmError("期間は5分〜72時間(4320分)で指定してください。")
    if kind == "auction" and buyout and buyout <= price:
        raise SrvAdmError("即決価格は開始価格より高くしてください。")
    if sum(1 for l in e["listings"].values() if l["seller"] == m.id) >= EP_LIST_MAX:
        raise SrvAdmError(f"同時に出品できるのは{EP_LIST_MAX}件までです。")
    rec = eco.user(g.id, m.id)
    if rec["items"].get(iid, 0) < n:
        raise SrvAdmError(f"持っている数が足りません。(所持 {rec['items'].get(iid, 0)}個)")
    eco_remove_item(rec, iid, n)       # 出品中は預かり(キャンセル・終了で戻る)
    lid, now = ep_next(g.id), time.time()
    e["listings"][lid] = {"id": lid, "seller": m.id, "item": iid, "n": n, "kind": kind, "price": price, "cur": 0,
                          "bidder": None, "buyout": buyout if kind == "auction" else 0, "end": now + minutes * 60, "t": now}
    eco.save()
    return f"✅ #{lid} {eco_iname(it)} ×{n} を{'フリマ' if kind == 'sale' else 'オークション'}に出品しました。(手数料 {EP_FEE}%・預かり中)"


def _mk_deliver(g, l: dict, buyer: int, pay: int) -> None:
    if ep(g.id)["listings"].get(l["id"]) is not l:
        raise SrvAdmError("精算済みです")
    del ep(g.id)["listings"][l["id"]]
    held = _credit_item(eco.user(g.id,buyer),l["item"],l["n"])
    fee = pay * EP_FEE // 100
    actual = eco_change(g.id,l["seller"],pay-fee)
    rest = pay-fee-actual
    if rest:
        _credit_cash(eco.user(g.id,l["seller"]),rest)
    eco_tx(g.id,l["seller"],actual,f"出品売却 #{l['id']} 手数料{fee} 預かり{rest}")
    if held:
        ep_dm(buyer,"所持上限の超過分は /market claim で受け取れます。")
    ep_dm(l["seller"],f"{g.name}: #{l['id']} 売上(返済含む) {actual:,}、手数料 {fee:,}、預かり {rest:,}。超過分は /market claim で受取。")
    ep_dm(buyer, f"🎁 {g.name}: #{l['id']} {ep_iname(g.id, l['item'])} ×{l['n']} を落札/購入しました。")


def _mk_get(g, lid) -> dict:
    l = ep(g.id)["listings"].get(str(lid))
    if not l or l["end"] <= time.time():
        raise SrvAdmError("その出品は見つからないか、すでに終了しています。")
    return l


@_market_op
def mk_buy(g, m, lid) -> str:
    l = _mk_get(g, lid)
    eco_feature(g.id, "auction_enabled" if l["kind"] == "auction" else "market_enabled", "オークション" if l["kind"] == "auction" else "フリマ")
    price = l["price"] if l["kind"] == "sale" else l["buyout"]
    if not price:
        raise SrvAdmError("この出品は即決できません。`/market bid` で入札してください。")
    if l["seller"] == m.id:
        raise SrvAdmError("自分の出品は買えません。")
    if not eco_take(g.id, m.id, price):
        raise SrvAdmError(f"所持金が足りません。(必要 {eco_fmt(g.id, price)})")
    if l["bidder"]:
        ep_credit(g.id, l["bidder"], l["cur"])
        ep_dm(l["bidder"], f"{g.name}: #{l['id']} は即決で売れたため、入札額 {l['cur']:,} が返却されました。")
    _mk_deliver(g, l, m.id, price)
    return f"🛒 #{l['id']} {ep_iname(g.id, l['item'])} ×{l['n']} を {eco_fmt(g.id, price)} で購入しました。"


@_market_op
def mk_bid(g, m, lid, amount: int) -> str:
    eco_feature(g.id, "auction_enabled", "オークション")
    l = _mk_get(g, lid)
    if l["kind"] != "auction":
        raise SrvAdmError("オークションではありません。`/market buy` で購入できます。")
    if l["seller"] == m.id:
        raise SrvAdmError("自分の出品には入札できません。")
    if l["bidder"] == m.id:
        raise SrvAdmError("すでに最高額で入札しています。")
    low = l["price"] if not l["bidder"] else l["cur"] + max(1, l["cur"] * 5 // 100)
    if amount < low:
        raise SrvAdmError(f"入札額は {low:,} 以上にしてください。(現在の最高額に5%以上の上乗せが必要)")
    if l["buyout"] and amount >= l["buyout"]:
        return mk_buy.__wrapped__(g, m, lid)
    if not eco_take(g.id, m.id, amount):
        raise SrvAdmError(f"所持金が足りません。(入札額 {eco_fmt(g.id, amount)})")
    if l["bidder"]:
        ep_credit(g.id, l["bidder"], l["cur"])
        ep_dm(l["bidder"], f"📉 {g.name}: #{l['id']} {ep_iname(g.id, l['item'])} で上回る入札がありました。(あなた {l['cur']:,} → 返却済み)")
    l["bidder"], l["cur"] = m.id, amount
    if l["end"] - time.time() < 60:
        l["end"] += 60            # 終了間際の入札は60秒延長
    eco.save()
    ep_dm(l["seller"], f"🔔 {g.name}: #{l['id']} に {amount:,} の入札がありました。")
    return f"✅ #{l['id']} に {eco_fmt(g.id, amount)} で入札しました。(上回られると自動で返却されます)"


@_market_op
def mk_cancel(g, m, lid) -> str:
    l = ep(g.id)["listings"].get(str(lid))
    if not l or l["seller"] != m.id:
        raise SrvAdmError("自分の出品が見つかりません。")
    if l["bidder"]:
        raise SrvAdmError("入札があるため取り消せません。終了を待ってください。")
    ep(g.id)["listings"].pop(l["id"])
    _credit_item(eco.user(g.id, m.id), l["item"], l["n"])
    eco.save()
    return f"✅ #{l['id']} を取り消し、アイテムを戻しました。"


def mk_settle(g) -> None:
    now = time.time()
    due = [l for l in ep(g.id)["listings"].values() if l["end"] <= now]
    for l in due[:32]:
        with _trade(g.id,[l["seller"],l["bidder"]],l["id"],l["item"]):
            if l["bidder"]:
                _mk_deliver(g, l, l["bidder"], l["cur"])
            else:
                ep(g.id)["listings"].pop(l["id"], None)
                _credit_item(eco.user(g.id, l["seller"]), l["item"], l["n"])
                eco.save()
                ep_dm(l["seller"], f"⌛ {g.name}: #{l['id']} {ep_iname(g.id, l['item'])} ×{l['n']} は売れずに終了しました。アイテムを返却しました。")


# ───────────── ユーザー同士の貸し借り ─────────────

def loan_offer(g, m, borrower, amt: int, rate: int, days: int) -> str:
    e = ep(g.id)
    if borrower.id == m.id or borrower.bot:
        raise SrvAdmError("その相手には貸せません。")
    if not 1 <= amt <= ECO_MAX or not 0 <= rate <= EP_LOAN_MAX_RATE or not 1 <= days <= EP_LOAN_MAX_DAYS:
        raise SrvAdmError(f"利息は0〜{EP_LOAN_MAX_RATE}%、期間は1〜{EP_LOAN_MAX_DAYS}日、金額は1以上で指定してください。")
    if eco.peek(g.id, m.id)["bal"] < amt:
        raise SrvAdmError("あなたの所持金が足りません。")
    mine = [l for l in e["loans"].values() if l["lender"] == m.id]
    if len(mine) >= 10:
        raise SrvAdmError("同時に貸し出せるのは10件までです。")
    if sum(1 for l in e["loans"].values() if l["borrower"] == borrower.id and l["st"] == "active") >= EP_LOAN_LIMIT:
        raise SrvAdmError(f"相手はすでに{EP_LOAN_LIMIT}件借りています。")
    if not _admit("loan-offer", (g.id, m.id, borrower.id), 3, 3600):    # 申し込みと取り消しの繰り返しによるDM連投を防ぐ
        raise SrvAdmError("同じ相手への申し込みは1時間に3回までです。しばらくしてからお試しください。")
    lid = ep_next(g.id)
    owed = amt + amt * rate // 100
    e["loans"][lid] = {"id": lid, "lender": m.id, "borrower": borrower.id, "amt": amt, "rate": rate, "days": days, "owed": owed,
                       "st": "offer", "t": time.time(), "due": 0}
    eco.save()
    ep_dm(borrower.id, f"🤝 {g.name}: {m.display_name} さんから **{amt:,}** の貸付の申し込み(利息 {rate}% → 返済 {owed:,} / {days}日以内)。\n"
                       f"受けるなら `/lend accept id:{lid}` か /economyweb の「貸借」タブから。({EP_OFFER_SEC // 60}分以内)")
    return f"✅ 貸付の申し込み #{lid} を送りました。{borrower.display_name} さんが承諾すると貸付が成立します。(承諾時に {amt:,} が預けられます)"


def loan_accept(g, m, lid) -> str:
    l = ep(g.id)["loans"].get(str(lid))
    if not l or l["borrower"] != m.id or l["st"] != "offer":
        raise SrvAdmError("あなた宛ての申し込みが見つかりません。")
    if time.time() - l["t"] > EP_OFFER_SEC:
        ep(g.id)["loans"].pop(l["id"], None)
        raise SrvAdmError("申し込みの有効期限が切れています。")
    if sum(1 for x in ep(g.id)["loans"].values() if x["borrower"] == m.id and x["st"] == "active") >= EP_LOAN_LIMIT:
        raise SrvAdmError(f"同時に借りられるのは{EP_LOAN_LIMIT}件までです。")
    if not eco_take(g.id, l["lender"], l["amt"]):
        ep(g.id)["loans"].pop(l["id"], None)
        raise SrvAdmError("貸し手の所持金が足りなくなったため、申し込みは無効になりました。")
    ep_credit(g.id, m.id, l["amt"])
    l.update(st="active", due=time.time() + l["days"] * 86400)
    eco_tx(g.id, m.id, l["amt"], f"借入 #{l['id']}", l["lender"])
    eco.save()
    ep_dm(l["lender"], f"✅ {g.name}: 貸付 #{l['id']} が成立。{l['amt']:,} を貸しました。返済期限 <t:{int(l['due'])}:R>(返済額 {l['owed']:,})")
    return f"✅ {l['amt']:,} を借りました。返済額 **{l['owed']:,}**(期限 <t:{int(l['due'])}:R>)。期限を過ぎると、所持金から自動で回収されます。"


def loan_decline(g, m, lid) -> str:
    e = ep(g.id)
    l = e["loans"].get(str(lid))
    if not l or l["st"] != "offer" or m.id not in (l["lender"], l["borrower"]):
        raise SrvAdmError("該当する申し込みがありません。")
    e["loans"].pop(l["id"])
    eco.save()
    return "✅ 申し込みを取り消しました。"


def loan_repay(g, m, lid, amount) -> str:
    l = ep(g.id)["loans"].get(str(lid))
    if not l or l["borrower"] != m.id or l["st"] != "active":
        raise SrvAdmError("あなたが借りている該当の貸付がありません。")
    pay = min(l["owed"] if amount in (None, "all") else int(amount), l["owed"], eco.peek(g.id, m.id)["bal"])
    if pay <= 0 or not eco_take(g.id, m.id, pay):
        raise SrvAdmError(f"所持金が足りません。(返済額 残り {eco_fmt(g.id, l['owed'])})")
    _loan_pay(g, l, pay)
    return f"✅ {eco_fmt(g.id, pay)} 返済しました。" + (f"残り {eco_fmt(g.id, l['owed'])}" if l["st"] == "active" else "🎉 完済です!")


def _loan_pay(g, l: dict, pay: int) -> None:
    eco_change(g.id, l["lender"], pay)
    eco_tx(g.id, l["lender"], pay, f"貸付の返済 #{l['id']}", l["borrower"])
    l["owed"] -= pay
    if l["owed"] <= 0:
        ep(g.id)["loans"].pop(l["id"], None)
    eco.save()
    ep_dm(l["lender"], f"💵 {g.name}: 貸付 #{l['id']} の返済 {pay:,} がありました。" + ("完済です。" if l["owed"] <= 0 else f"残り {l['owed']:,}"))


def loan_watch(g) -> None:
    e, now = ep(g.id), time.time()
    for l in list(e["loans"].values()):
        if l["st"] == "offer" and now - l["t"] > EP_OFFER_SEC:
            e["loans"].pop(l["id"], None)
        elif l["st"] == "active" and l["due"] <= now:
            pay = min(l["owed"], eco.peek(g.id, l["borrower"])["bal"])    # 期限後は、所持金が入るたびに回収
            if not l.get("late"):
                l["late"] = True
                ep_dm(l["borrower"], f"⚠️ {g.name}: 貸付 #{l['id']} の返済期限が過ぎました。所持金から自動回収されます。(残り {l['owed']:,})")
                ep_dm(l["lender"], f"⚠️ {g.name}: 貸付 #{l['id']} が期限を過ぎました。回収を開始します。")
            if pay > 0 and eco_take(g.id, l["borrower"], pay):
                _loan_pay(g, l, pay)


# ───────────── 会社(放置収入 + 出資) ─────────────

def co_hourly(co: dict) -> int:
    return EP_CO_BASE * co["lv"]


def co_cap(co: dict) -> int:
    return EP_CO_INV_CAP * co["lv"]


def co_up_cost(co: dict) -> int:
    return 3000 * co["lv"] ** 2


def co_accrue(g, co: dict, min_sec: float = 60) -> bool:
    """経過時間ぶんの収益を計算する。オーナー分は最大24時間分まで溜まり、出資者の配当は残高に直接入る"""
    now = time.time()
    el = now - co["last"]
    if el < min_sec:
        return False
    h = min(el, 7 * 86400) / 3600
    co["last"] = now
    f = _eco_rng.uniform(0.8, 1.25)       # 景気の良し悪し
    co["pend"] = min(co["pend"] + co_hourly(co) * h * f, co_hourly(co) * 24)
    if co["inv"] and _eco_rng.random() < 1 - (1 - EP_CO_SCANDAL) ** h:     # 不祥事: 出資額が3割減る
        for u in co["inv"]:
            co["inv"][u] = int(co["inv"][u] * 0.7)
            ep_dm(int(u), f"📉 {g.name}: 会社「{co['name']}」で不祥事が発生し、あなたの出資額が3割減りました。")
    fr = co.setdefault("frac", {})
    for u, a in co["inv"].items():
        fr[u] = fr.get(u, 0.0) + a * EP_CO_INV_RATE * h * f
        whole = int(fr[u])
        if whole > 0:
            fr[u] -= whole
            eco_change(g.id, int(u), whole)
    eco.save()
    return True


def co_get(g, cid) -> dict:
    co = ep(g.id)["cos"].get(str(cid))
    if not co:
        raise SrvAdmError("その会社は見つかりません。")
    co_accrue(g, co)
    return co


def co_create(g, m, name: str) -> str:
    eco_feature(g.id, "company_enabled", "会社")
    name = (name or "").strip()
    e = ep(g.id)
    if not 2 <= len(name) <= 16:
        raise SrvAdmError("会社名は2〜16文字にしてください。")
    if any(c["name"].lower() == name.lower() for c in e["cos"].values()):
        raise SrvAdmError("その会社名はすでに使われています。")
    if sum(1 for c in e["cos"].values() if c["owner"] == m.id) >= EP_CO_MAX:
        raise SrvAdmError(f"1人が持てる会社は{EP_CO_MAX}社までです。")
    if not eco_take(g.id, m.id, EP_CO_COST):
        raise SrvAdmError(f"設立費 {eco_fmt(g.id, EP_CO_COST)} が足りません。")
    cid = ep_next(g.id)
    e["cos"][cid] = {"id": cid, "name": name, "owner": m.id, "lv": 1, "pend": 0.0, "last": time.time(), "inv": {}, "frac": {}}
    eco.save()
    return f"🏢 会社「{name}」(#{cid})を設立しました! 時給 {eco_fmt(g.id, EP_CO_BASE)}。`/company collect` で収益を受け取り、`/company upgrade` で成長させましょう。"


def co_upgrade(g, m, cid) -> str:
    eco_feature(g.id, "company_enabled", "会社")
    co = co_get(g, cid)
    if co["owner"] != m.id:
        raise SrvAdmError("オーナーだけが操作できます。")
    if co["lv"] >= EP_CO_MAXLV:
        raise SrvAdmError("すでに最大レベルです。")
    cost = co_up_cost(co)
    if not eco_take(g.id, m.id, cost):
        raise SrvAdmError(f"強化費 {eco_fmt(g.id, cost)} が足りません。")
    co["lv"] += 1
    eco.save()
    return f"⬆️ 「{co['name']}」が Lv.{co['lv']} になりました。(時給 {eco_fmt(g.id, co_hourly(co))} / 出資上限 {eco_fmt(g.id, co_cap(co))})"


def co_collect(g, m, cid=None) -> str:
    eco_feature(g.id, "company_enabled", "会社")
    cos = [c for c in ep(g.id)["cos"].values() if c["owner"] == m.id and (cid is None or c["id"] == str(cid))]
    if not cos:
        raise SrvAdmError("収益を受け取れる自分の会社がありません。")
    tot = 0
    for co in cos:
        co_accrue(g, co, 0)
        got = int(co["pend"])
        co["pend"] -= got
        tot += got
    if tot <= 0:
        raise SrvAdmError("まだ受け取れる収益がありません。(最大24時間分まで溜まります)")
    got = eco_change(g.id, m.id, tot)
    eco_tx(g.id, m.id, got, "会社の収益")
    return f"💰 会社の収益 **{eco_fmt(g.id, got)}** を受け取りました。"


def co_invest(g, m, cid, amount: int) -> str:
    eco_feature(g.id, "company_enabled", "会社")
    co = co_get(g, cid)
    if co["owner"] == m.id:
        raise SrvAdmError("自分の会社には出資できません。")
    if amount < 1 or sum(co["inv"].values()) + amount > co_cap(co):
        raise SrvAdmError(f"出資の上限に達しています。(この会社の上限 {eco_fmt(g.id, co_cap(co))}・オーナーのレベルで増えます)")
    if not eco_take(g.id, m.id, amount):
        raise SrvAdmError("所持金が足りません。")
    co["inv"][str(m.id)] = co["inv"].get(str(m.id), 0) + amount
    eco.save()
    if _admit("invest-dm", (g.id, m.id, co["owner"]), 3, 3600):    # 少額出資の繰り返しによるDM連投を防ぐ
        ep_dm(co["owner"], f"🏢 {g.name}: 「{co['name']}」に {m.display_name} さんが {amount:,} 出資しました。")
    return f"✅ 「{co['name']}」に {eco_fmt(g.id, amount)} 出資しました。配当は時間あたり約{EP_CO_INV_RATE * 100:.1f}%(景気で上下・不祥事で出資額が3割減るリスクあり)"


def co_withdraw(g, m, cid, amount) -> str:
    eco_feature(g.id, "company_enabled", "会社")
    co = co_get(g, cid)
    have = co["inv"].get(str(m.id), 0)
    n = have if amount in (None, "all") else min(int(amount), have)
    if n <= 0:
        raise SrvAdmError("引き出せる出資がありません。")
    co["inv"][str(m.id)] = have - n
    if co["inv"][str(m.id)] <= 0:
        co["inv"].pop(str(m.id), None)
    ep_credit(g.id, m.id, n)
    return f"✅ {eco_fmt(g.id, n)} を引き出しました。"


def co_close(g, m, cid) -> str:
    eco_feature(g.id, "company_enabled", "会社")
    co = co_get(g, cid)
    if co["owner"] != m.id:
        raise SrvAdmError("オーナーだけが操作できます。")
    for u, a in co["inv"].items():
        ep_credit(g.id, int(u), a)
        ep_dm(int(u), f"{g.name}: 会社「{co['name']}」が廃業しました。出資 {a:,} を返却しました。")
    ep(g.id)["cos"].pop(co["id"])
    eco.save()
    return f"🏚️ 「{co['name']}」を廃業しました。(出資者には全額返却。設立費・強化費は戻りません)"


# ───────────── 定期処理(出品の終了・貸付の期限・会社の収益・順位通知) ─────────────

@tasks.loop(seconds=30)
async def ep_watch():
    async def one(g: discord.Guild):
        mk_settle(g)
        loan_watch(g)
        for co in list(ep(g.id)["cos"].values()):
            co_accrue(g, co, 300)
    await run_for_guilds("ep_watch", one)


@tasks.loop(minutes=2)
async def ep_rank_watch():
    async def one(g: discord.Guild):
        rows = eco_board(g)
        new = {m.id: i for i, (m, _) in enumerate(rows, 1)}
        old = _rk_prev.get(g.id)
        _rk_prev[g.id] = new
        if not old:
            return
        now = time.time()
        for uid, r in new.items():
            if r > 30 or uid not in old or old[uid] >= r:
                continue
            passers = [u for u, nr in new.items() if nr < r and old.get(u, 9999) > old[uid]]
            if not passers or now - _rk_last.get((g.id, uid), 0) < 1800:
                continue
            if not user_prefs.rec(uid).get("rank_notify", True):
                continue
            who = min(passers, key=lambda u: -new[u])
            _rk_last[(g.id, uid)] = now
            pm = g.get_member(who)
            ep_dm(uid, f"📉 {g.name}: {pm.display_name if pm else '誰か'} さんに抜かれました!(順位 {old[uid]}位 → {r}位)\n"
                       "通知を止めるには `/ranknotify enabled:False`")
    await run_for_guilds("ep_rank_watch", one)


for _t in (ep_watch, ep_rank_watch):
    pass

async def _eco_catchup_async(gid: int) -> None:
    """再起動直後などで1分以上遅れている銘柄を、10銘柄ごとにイベントループへ制御を返しながら進める。
    銘柄ごとに「いまの時刻」で計算し直すので、途中でコマンドが eco_market() を呼んでも二重には進まない。"""
    mk = eco.guild(gid).get("stocks") or {}
    moved = False
    for i, (sym, st) in enumerate(list(mk.items())):
        now = time.time()
        steps = min(int((now - float(st.get("t") or now)) // ECO_STOCK_STEP), ECO_STOCK_MAX_STEPS)
        if steps > 12 and "rise" not in st:
            for _ in range(steps * (5 if st.get("fast") else 1)):
                _stock_step(sym, st)
            st["t"] = now
            moved = True
        if i % 10 == 9:
            await asyncio.sleep(0)
    if moved:
        eco.save()


@tasks.loop(seconds=5)
async def eco_market_tick():
    """株価を5秒ごとに少しずつ進める。アクセス時にまとめて計算すると、数秒間BOT全体が止まって「応答しない」になるため"""
    for g in bot.guilds:
        if not eco.guild(g.id).get("stocks"):      # 経済を使っていないサーバーには市場を作らない
            continue
        try:
            await _eco_catchup_async(g.id)         # 大きく遅れた銘柄だけ、少しずつ追いつく
            eco_market(g.id)                       # 残りの小さな遅れ・日付更新など
        except Exception:
            log.exception("株価の更新に失敗: %s", g.id)
        await asyncio.sleep(0)                     # サーバーごとにイベントループへ制御を返す


@eco_market_tick.before_loop
async def _eco_tick_before():
    await bot.wait_until_ready()




@ep_watch.before_loop
async def _ep_b1():
    await bot.wait_until_ready()


@ep_rank_watch.before_loop
async def _ep_b2():
    await bot.wait_until_ready()
    await asyncio.sleep(30)


# ───────────── スラッシュコマンド ─────────────

lend_group = app_commands.Group(name="lend", description="ユーザー同士の貸し借り", guild_only=True)
company_group = app_commands.Group(name="company", description="会社を作って収益を得る・出資する", guild_only=True)


def _tleft(ts: float) -> str:
    return f"<t:{int(ts)}:R>"


async def _say(interaction, msg: str, ephemeral: bool = True) -> None:
    await interaction.response.send_message(msg, ephemeral=ephemeral, allowed_mentions=NONE)


@market_group.command(name="sell", description="アイテムを固定価格で出品します(手数料5%)")
@app_commands.describe(item="出品するアイテム", price="1個ではなく全体の価格", amount="個数", minutes="掲載時間(分・5〜4320)")
@lg_guard
async def mk_sell_cmd(interaction: discord.Interaction, item: str, price: app_commands.Range[int, 1, ECO_MAX],
                      amount: app_commands.Range[int, 1, 1000] = 1, minutes: app_commands.Range[int, 5, 4320] = 4320):
    g = interaction.guild
    await _say(interaction, mk_create(g, interaction.user, eco_find_item(g.id, item), amount, price, "sale", minutes), False)


@market_group.command(name="auction", description="アイテムをオークションに出品します(手数料5%・終了間際の入札は60秒延長)")
@app_commands.describe(item="出品するアイテム", start_price="開始価格", amount="個数", minutes="期間(分・5〜4320)", buyout="即決価格(任意)")
@lg_guard
async def mk_auction_cmd(interaction: discord.Interaction, item: str, start_price: app_commands.Range[int, 1, ECO_MAX],
                         amount: app_commands.Range[int, 1, 1000] = 1, minutes: app_commands.Range[int, 5, 4320] = 60,
                         buyout: app_commands.Range[int, 0, ECO_MAX] = 0):
    g = interaction.guild
    await _say(interaction, mk_create(g, interaction.user, eco_find_item(g.id, item), amount, start_price, "auction", minutes, buyout), False)


@market_group.command(name="list", description="出品中の一覧")
@lg_guard
async def mk_list_cmd(interaction: discord.Interaction):
    g = interaction.guild
    lines = []
    for l in sorted(ep(g.id)["listings"].values(), key=lambda x: x["end"])[:20]:
        if l["kind"] == "sale":
            p = f"**{l['price']:,}**"
        else:
            p = f"入札 **{l['cur'] or l['price']:,}**" + (f" / 即決 {l['buyout']:,}" if l["buyout"] else "")
        lines.append(f"`#{l['id']}` {ep_iname(g.id, l['item'])} ×{l['n']} — {p} 〔{'固定' if l['kind'] == 'sale' else 'オークション'}〕 <@{l['seller']}> {_tleft(l['end'])}")
    await interaction.response.send_message(embed=_lines_embed("🏷️ フリマ・オークション", lines or ["出品はありません。"], BLUE), allowed_mentions=NONE)


@market_group.command(name="buy", description="出品を購入します(オークションは即決価格があるときのみ)")
@lg_guard
async def mk_buy_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9]):
    await _say(interaction, mk_buy(interaction.guild, interaction.user, id), False)


@market_group.command(name="bid", description="オークションに入札します(上回られると自動で返却)")
@lg_guard
async def mk_bid_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9], amount: app_commands.Range[int, 1, ECO_MAX]):
    await _say(interaction, mk_bid(interaction.guild, interaction.user, id, amount))


@market_group.command(name="cancel", description="自分の出品を取り消します(入札がない場合のみ)")
@lg_guard
async def mk_cancel_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9]):
    await _say(interaction, mk_cancel(interaction.guild, interaction.user, id))


@lend_group.command(name="offer", description="相手に貸付を申し込みます(承諾されるとお金が移ります)")
@app_commands.describe(user="貸す相手", amount="貸す金額", rate="利息(%・総額に対して1回・最大50)", days="返済期限(日・最大30)")
@lg_guard
async def lend_offer_cmd(interaction: discord.Interaction, user: discord.Member, amount: app_commands.Range[int, 1, ECO_MAX],
                         rate: app_commands.Range[int, 0, EP_LOAN_MAX_RATE] = 10, days: app_commands.Range[int, 1, EP_LOAN_MAX_DAYS] = 7):
    await _say(interaction, loan_offer(interaction.guild, interaction.user, user, amount, rate, days), False)


@lend_group.command(name="accept", description="自分宛ての貸付の申し込みを受けます")
@lg_guard
async def lend_accept_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9]):
    await _say(interaction, loan_accept(interaction.guild, interaction.user, id))


@lend_group.command(name="decline", description="貸付の申し込みを断る・取り消す")
@lg_guard
async def lend_decline_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9]):
    await _say(interaction, loan_decline(interaction.guild, interaction.user, id))


@lend_group.command(name="repay", description="借りたお金を返します")
@app_commands.describe(amount="返す金額(省略=全額)")
@lg_guard
async def lend_repay_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9], amount: Optional[app_commands.Range[int, 1, ECO_MAX]] = None):
    await _say(interaction, loan_repay(interaction.guild, interaction.user, id, amount))


@lend_group.command(name="list", description="自分に関係する貸し借りの一覧")
@lg_guard
async def lend_list_cmd(interaction: discord.Interaction):
    g, uid = interaction.guild, interaction.user.id
    st = {"offer": "申込中", "active": "貸付中"}
    lines = [f"`#{l['id']}` {st[l['st']]} 貸 <@{l['lender']}> → 借 <@{l['borrower']}> / 元本 {l['amt']:,} 返済 {l['owed']:,}"
             + (f" 期限 {_tleft(l['due'])}" if l["st"] == "active" else "") for l in ep(g.id)["loans"].values() if uid in (l["lender"], l["borrower"])]
    await interaction.response.send_message(embed=_lines_embed("🤝 貸し借り", lines or ["ありません。"], BLUE), ephemeral=True, allowed_mentions=NONE)


@company_group.command(name="create", description=f"会社を設立します(設立費 {EP_CO_COST:,})")
@lg_guard
async def co_create_cmd(interaction: discord.Interaction, name: app_commands.Range[str, 2, 16]):
    await _say(interaction, co_create(interaction.guild, interaction.user, name), False)


@company_group.command(name="upgrade", description="会社を強化して時給と出資上限を上げます")
@lg_guard
async def co_up_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9]):
    await _say(interaction, co_upgrade(interaction.guild, interaction.user, id))


@company_group.command(name="collect", description="自分の会社の収益(最大24時間分)を受け取ります")
@lg_guard
async def co_collect_cmd(interaction: discord.Interaction):
    await _say(interaction, co_collect(interaction.guild, interaction.user), False)


@company_group.command(name="invest", description="他人の会社に出資して配当を得ます(不祥事で3割減るリスクあり)")
@lg_guard
async def co_invest_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9], amount: app_commands.Range[int, 1, ECO_MAX]):
    await _say(interaction, co_invest(interaction.guild, interaction.user, id, amount))


@company_group.command(name="withdraw", description="出資を引き出します")
@lg_guard
async def co_withdraw_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9], amount: Optional[app_commands.Range[int, 1, ECO_MAX]] = None):
    await _say(interaction, co_withdraw(interaction.guild, interaction.user, id, amount))


@company_group.command(name="close", description="自分の会社を廃業します(出資者には全額返却)")
@lg_guard
async def co_close_cmd(interaction: discord.Interaction, id: app_commands.Range[int, 1, 10 ** 9]):
    await _say(interaction, co_close(interaction.guild, interaction.user, id))


class CompanyListPager(discord.ui.View):
    """/company list のページ切り替えボタン(前へ/次へ)。押せるのはコマンドを実行した本人だけ(上に本人の会社を出すため)"""
    PER = 15

    def __init__(self, g: discord.Guild, user_id: int, page: int):
        super().__init__(timeout=180)
        self.g, self.uid, self.page = g, str(user_id), page
        self.message: Optional[discord.Message] = None

    def _line(self, co: dict) -> str:
        co_accrue(self.g, co)
        return f"`#{co['id']}` **{co['name']}** Lv.{co['lv']} / 時給 {co_hourly(co):,} / 出資 {sum(co['inv'].values()):,}/{co_cap(co):,} / <@{co['owner']}>"

    def _sorted(self) -> list:
        return sorted(ep(self.g.id)["cos"].values(), key=lambda c: (-c["lv"], int(c["id"]) if str(c["id"]).isdigit() else 0))

    def head(self, cos: list) -> list:
        own = [c for c in cos if str(c["owner"]) == self.uid]
        invested = [c for c in cos if str(c["owner"]) != self.uid and any(str(k) == self.uid for k in c["inv"])]
        out = []
        if own:
            out += ["**👑 あなたの会社**"] + [self._line(c) for c in own]
        if invested:
            out += ["**💰 出資中**"] + [f"`#{c['id']}` {c['name']}" for c in invested]
        return out

    def render(self) -> discord.Embed:
        cos = self._sorted()
        pages = max(1, -(-len(cos) // self.PER))
        self.page = min(max(1, self.page), pages)
        head = self.head(cos)
        body = [self._line(c) for c in cos[(self.page - 1) * self.PER: self.page * self.PER]]
        lines = (head + ["**🏢 すべての会社**"] if head else []) + (body or ["まだ会社がありません。`/company create` で設立できます。"])
        e = _lines_embed(f"🏢 会社一覧 ({self.page}/{pages}ページ・全{len(cos)}社)", lines, BLUE)
        for c in self.children:
            if getattr(c, "custom_id", None) == "col_prev":
                c.disabled = self.page <= 1
            if getattr(c, "custom_id", None) == "col_next":
                c.disabled = self.page >= pages
        if pages <= 1:
            self.stop()
            self.clear_items()
        return e

    async def start(self, interaction: discord.Interaction):
        e = self.render()
        await interaction.response.send_message(embed=e, view=self if self.children else discord.utils.MISSING, allowed_mentions=NONE)
        if self.children:
            self.message = await interaction.original_response()

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if str(interaction.user.id) != self.uid:
            await interaction.response.send_message("このボタンは、コマンドを実行した本人だけが使えます。自分で `/company list` を実行してください。", ephemeral=True)
            return False
        return True

    async def on_timeout(self) -> None:
        for c in self.children:
            c.disabled = True
        if self.message:
            try:
                await self.message.edit(view=self)
            except discord.HTTPException:
                pass

    @discord.ui.button(label="前のページ", emoji="⬅️", custom_id="col_prev")
    async def prev(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        await interaction.response.edit_message(embed=self.render(), view=self, allowed_mentions=NONE)

    @discord.ui.button(label="次のページ", emoji="➡️", custom_id="col_next")
    async def next(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await interaction.response.edit_message(embed=self.render(), view=self, allowed_mentions=NONE)


@company_group.command(name="list", description="会社の一覧(ボタンでページ移動・自分の会社は常に上に表示)")
@app_commands.describe(page="開始ページ(1〜)", mine="自分の会社だけ表示する")
@lg_guard
async def co_list_cmd(interaction: discord.Interaction, page: app_commands.Range[int, 1, 1000] = 1, mine: Optional[bool] = None):
    pager = CompanyListPager(interaction.guild, interaction.user.id, page)
    if mine:
        head = pager.head(pager._sorted())
        return await interaction.response.send_message(embed=_lines_embed("🏢 あなたの会社", head or ["あなたの会社・出資先はありません。"], BLUE), allowed_mentions=NONE)
    await pager.start(interaction)


@bot.tree.command(name="ranknotify", description="所持金ランキングで抜かれたときのDM通知をON/OFFします")
@app_commands.guild_only()
async def ranknotify_cmd(interaction: discord.Interaction, enabled: bool):
    user_prefs.rec(interaction.user.id)["rank_notify"] = enabled
    user_prefs.save()
    await interaction.response.send_message("✅ 抜かれたらDMで通知します。" if enabled else "✅ 通知をOFFにしました。", ephemeral=True)


for _c, _f in ((mk_sell_cmd, "item"), (mk_auction_cmd, "item")):
    _c.autocomplete(_f)(ac_item_inv)


# ───────────── /economyweb 用 ─────────────

def _plus_state(g, uid: int) -> dict:
    e, items, now = ep(g.id), eco.guild(g.id)["items"], time.time()
    rec = eco.peek(g.id, uid)
    for co in e["cos"].values():
        co_accrue(g, co)
    ls = [{"id": l["id"], "mine": l["seller"] == uid, "top": l["bidder"] == uid, "seller": _who(g, l["seller"]), "kind": l["kind"],
           "item": items.get(l["item"], {}).get("name", l["item"]), "n": l["n"], "price": l["price"], "cur": l["cur"],
           "bidder": _who(g, l["bidder"]) if l["bidder"] else None, "buyout": l["buyout"], "end": int(l["end"])}
          for l in sorted(e["listings"].values(), key=lambda x: x["end"])]
    loans = [{"id": l["id"], "st": l["st"], "role": "lender" if l["lender"] == uid else "borrower", "lender": _who(g, l["lender"]),
              "borrower": _who(g, l["borrower"]), "amt": l["amt"], "rate": l["rate"], "days": l["days"], "owed": l["owed"], "due": int(l["due"])}
             for l in e["loans"].values() if uid in (l["lender"], l["borrower"])]
    cos = [{"id": c["id"], "name": c["name"], "owner": _who(g, c["owner"]), "mine": c["owner"] == uid, "lv": c["lv"],
            "hourly": co_hourly(c), "inv": sum(c["inv"].values()), "cap": co_cap(c), "my_inv": c["inv"].get(str(uid), 0),
            "pend": int(c["pend"]) if c["owner"] == uid else None, "up": co_up_cost(c) if c["lv"] < EP_CO_MAXLV else 0}
           for c in sorted(e["cos"].values(), key=lambda c: -c["lv"])]
    return {"listings": ls, "loans": loans, "cos": cos, "notify": bool(user_prefs.rec(uid).get("rank_notify", True)),
            "my_items": [{"id": i, "name": items[i]["name"], "n": n} for i, n in rec["items"].items() if i in items and n > 0],
            "cfg": {"fee": EP_FEE, "co_cost": EP_CO_COST, "co_max": EP_CO_MAX, "max_rate": EP_LOAN_MAX_RATE, "max_days": EP_LOAN_MAX_DAYS}}


def _ep_web(fn):
    """共通処理の SrvAdmError をダッシュボード用の SettingsError に付け替え、画面更新用のデータを付けて返す"""
    async def wrapper(g, m, d):
        try:
            msg = fn(g, m, d)
        except SrvAdmError as e:
            raise SettingsError(str(e))
        data = _web_data(g, m.id)
        data["plus"] = _plus_state(g, m.id)
        return msg, data
    return wrapper


def _wn(d, k, lo=0, hi=ECO_MAX, label="数値"):
    return _num(d, k, lo, hi, label)


EP_WEB = {
    "eco_plus_state": lambda g, m, d: "読み込みました。",
    "eco_mk_create": lambda g, m, d: mk_create(g, m, str(d.get("item", "")), _wn(d, "n", 1, 1000, "個数"), _wn(d, "price", 1, label="価格"),
                                              str(d.get("kind", "")), _wn(d, "minutes", 5, 4320, "期間(分)"), _wn(d, "buyout", 0, label="即決価格") if d.get("buyout") not in (None, "") else 0),
    "eco_mk_buy": lambda g, m, d: mk_buy(g, m, _wn(d, "id", 1)),
    "eco_mk_bid": lambda g, m, d: mk_bid(g, m, _wn(d, "id", 1), _wn(d, "amount", 1, label="入札額")),
    "eco_mk_cancel": lambda g, m, d: mk_cancel(g, m, _wn(d, "id", 1)),
    "eco_loan_offer": lambda g, m, d: loan_offer(g, m, ep_find_member(g, d.get("user")), _wn(d, "amount", 1, label="金額"),
                                                 _wn(d, "rate", 0, EP_LOAN_MAX_RATE, "利息"), _wn(d, "days", 1, EP_LOAN_MAX_DAYS, "日数")),
    "eco_loan_accept": lambda g, m, d: loan_accept(g, m, _wn(d, "id", 1)),
    "eco_loan_decline": lambda g, m, d: loan_decline(g, m, _wn(d, "id", 1)),
    "eco_loan_pay": lambda g, m, d: loan_repay(g, m, _wn(d, "id", 1), "all" if str(d.get("amount", "all")) == "all" else _wn(d, "amount", 1, label="返済額")),
    "eco_co_create": lambda g, m, d: co_create(g, m, str(d.get("name", ""))),
    "eco_co_up": lambda g, m, d: co_upgrade(g, m, _wn(d, "id", 1)),
    "eco_co_collect": lambda g, m, d: co_collect(g, m),
    "eco_co_invest": lambda g, m, d: co_invest(g, m, _wn(d, "id", 1), _wn(d, "amount", 1, label="出資額")),
    "eco_co_withdraw": lambda g, m, d: co_withdraw(g, m, _wn(d, "id", 1), "all" if str(d.get("amount", "all")) == "all" else _wn(d, "amount", 1, label="金額")),
    "eco_co_close": lambda g, m, d: co_close(g, m, _wn(d, "id", 1)),
}


def _notify_set(g, m, d):
    user_prefs.rec(m.id)["rank_notify"] = bool(d.get("on"))
    user_prefs.save()
    return "✅ 設定しました。"


EP_WEB["eco_notify"] = _notify_set
for _k, _fn in EP_WEB.items():
    ECO_WEB_HANDLERS[_k] = DASH_ACTIONS[_k] = _ep_web(_fn)
WEB_ECO_ACTIONS = WEB_ECO_ACTIONS | frozenset(EP_WEB)


def economy_install() -> None:
    for cmd in (item_group, money_group, economy_group, loan_group, stock_group, market_group, lend_group, company_group):
        bot.tree.add_command(cmd)
    bot.add_listener(on_message_coin_drop, "on_message")
    for t in (ep_watch, ep_rank_watch, eco_market_tick):
        if not t.is_running():
            t.start()


# ───────────────────────── 固定メッセージ(sticky) ─────────────────────────
# 指定したチャンネルで誰かが発言するたびに、BOTが固定メッセージを投稿し直し、常に一番下に表示します。
# 短時間に発言が続いても、投稿し直すのは数秒に1回だけです(API制限の対策)。
# 設定は guilds.json の "sticky" に {チャンネルID: {"title", "text", "mid"(いま表示中のメッセージID)}} で保存します。

STICKY_MAX = 10
STICKY_DELAY = 3.0
_sticky_state: dict = {}


def sticky_embed(s: dict) -> discord.Embed:
    return discord.Embed(title=f"📌 {s.get('title') or '固定メッセージ'}", description=s["text"], color=YELLOW)


async def sticky_repost(ch: discord.TextChannel) -> bool:
    """固定メッセージを一番下に投稿し直す。先に新しい方を投稿してから古い方を消すので、一瞬でも無くなることはない"""
    s = store.get(ch.guild.id)["sticky"].get(str(ch.id))
    if not s or not can_post(ch, ch.guild.me):
        return False
    old = s.get("mid")
    try:
        msg = await ch.send(embed=sticky_embed(s), allowed_mentions=NONE)
    except discord.HTTPException:
        log.warning("固定メッセージを投稿できませんでした(ch=%s)", ch.id)
        return False
    s["mid"] = msg.id
    store.save()
    if old:
        try:
            await ch.get_partial_message(old).delete()
        except discord.HTTPException:
            pass
    return True


async def _sticky_worker(ch: discord.TextChannel) -> None:
    st = _sticky_state[ch.id]
    try:
        while st["dirty"]:
            await asyncio.sleep(STICKY_DELAY)
            st["dirty"] = False
            await sticky_repost(ch)
    except Exception:
        log.exception("固定メッセージの更新でエラー")


async def on_message_sticky(message: discord.Message) -> None:
    g = message.guild
    if g is None or (bot.user and message.author.id == bot.user.id):
        return
    cfg = store.data.get(str(g.id))
    if not cfg or str(message.channel.id) not in cfg.get("sticky", {}):
        return
    if not isinstance(message.channel, discord.TextChannel):
        return
    st = _sticky_state.setdefault(message.channel.id, {"task": None, "dirty": False})
    st["dirty"] = True
    if st["task"] is None or st["task"].done():
        st["task"] = asyncio.create_task(_sticky_worker(message.channel))


async def on_channel_delete_sticky(channel) -> None:
    cfg = store.data.get(str(channel.guild.id))
    if cfg and cfg.get("sticky", {}).pop(str(channel.id), None) is not None:
        _sticky_state.pop(channel.id, None)
        store.save()


sticky_group = app_commands.Group(
    name="sticky", description="固定メッセージ(チャンネルの一番下に常に表示)の管理",
    default_permissions=discord.Permissions(manage_messages=True), guild_only=True,
)


class StickyModal(discord.ui.Modal, title="固定メッセージの内容"):
    def __init__(self, channel: discord.TextChannel, cur: Optional[dict]):
        super().__init__()
        self.channel = channel
        cur = cur or {}
        self.t = discord.ui.TextInput(label="タイトル(省略すると「固定メッセージ」)", required=False,
                                      default=cur.get("title", "")[:100], max_length=100)
        self.d = discord.ui.TextInput(label="本文", style=discord.TextStyle.paragraph,
                                      default=cur.get("text", "")[:3500], max_length=3500)
        for item in (self.t, self.d):
            self.add_item(item)

    async def on_submit(self, interaction: discord.Interaction):
        g = interaction.guild
        text = self.d.value.strip()
        if not text:
            return await _eph(interaction, "❌ 本文が空です。")
        sticky = store.get(g.id)["sticky"]
        key = str(self.channel.id)
        old = sticky.get(key)
        if not old and len(sticky) >= STICKY_MAX:
            return await _eph(interaction, f"❌ 固定メッセージを設定できるチャンネルは、1サーバーにつき{STICKY_MAX}個までです。")
        sticky[key] = {"title": self.t.value.strip(), "text": text, "mid": (old or {}).get("mid")}
        store.save()
        await interaction.response.defer(ephemeral=True)
        if await sticky_repost(self.channel):
            await interaction.followup.send(f"✅ {self.channel.mention} に固定メッセージを設定しました。")
        else:
            await interaction.followup.send("⚠️ 設定は保存しましたが、投稿できませんでした。BOTの「メッセージを送信」「埋め込みリンク」権限を確認してください。")

    async def on_error(self, interaction: discord.Interaction, error: Exception):
        log.exception("固定メッセージの設定でエラー", exc_info=error)
        await _eph(interaction, "⚠️ 設定に失敗しました。もう一度お試しください。")


@sticky_group.command(name="set", description="チャンネルに固定メッセージを設定します(入力フォームが開きます。もう一度実行すると編集)")
@app_commands.describe(channel="固定するチャンネル(省略=このチャンネル)")
@app_commands.checks.has_permissions(manage_messages=True)
async def sticky_set(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    ch = channel or interaction.channel
    if not isinstance(ch, discord.TextChannel):
        return await interaction.response.send_message("❌ テキストチャンネルを指定してください。", ephemeral=True)
    if not can_post(ch, interaction.guild.me):
        return await interaction.response.send_message(
            f"❌ BOTが {ch.mention} に投稿できません。「チャンネルを見る」「メッセージを送信」「埋め込みリンク」権限を付けてください。", ephemeral=True)
    await interaction.response.send_modal(StickyModal(ch, store.get(interaction.guild.id)["sticky"].get(str(ch.id))))


@sticky_group.command(name="remove", description="チャンネルの固定メッセージを解除します")
@app_commands.describe(channel="解除するチャンネル(省略=このチャンネル)")
@app_commands.checks.has_permissions(manage_messages=True)
async def sticky_remove(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    ch = channel or interaction.channel
    s = store.get(interaction.guild.id)["sticky"].pop(str(ch.id), None)
    if not s:
        return await interaction.response.send_message("❌ このチャンネルには固定メッセージが設定されていません。", ephemeral=True)
    store.save()
    _sticky_state.pop(ch.id, None)
    await interaction.response.defer(ephemeral=True)
    if s.get("mid"):
        try:
            await ch.get_partial_message(s["mid"]).delete()
        except discord.HTTPException:
            pass
    await interaction.followup.send(f"✅ {ch.mention} の固定メッセージを解除しました。", allowed_mentions=NONE)


@sticky_group.command(name="list", description="固定メッセージを設定しているチャンネルの一覧")
@app_commands.checks.has_permissions(manage_messages=True)
async def sticky_list(interaction: discord.Interaction):
    sticky = store.get(interaction.guild.id)["sticky"]
    if not sticky:
        return await interaction.response.send_message("固定メッセージはまだ設定されていません。`/sticky set` で設定できます。", ephemeral=True)
    lines = []
    for cid, s in sticky.items():
        ch = interaction.guild.get_channel(int(cid))
        prev = (s.get("title") or s["text"]).replace("\n", " ")[:40]
        lines.append(f"{ch.mention if ch else '(見つからないチャンネル)'} — {prev}")
    await interaction.response.send_message(embed=make_embed("📌 固定メッセージ一覧", "\n".join(lines)), ephemeral=True, allowed_mentions=NONE)


def sticky_install() -> None:
    bot.tree.add_command(sticky_group)
    bot.add_listener(on_message_sticky, "on_message")
    bot.add_listener(on_channel_delete_sticky, "on_guild_channel_delete")


# ───────────────────────── 詳細ログ(Discordのログチャンネル用) ─────────────────────────

async def _audit_actor(g: discord.Guild, action: "discord.AuditLogAction", target_id: Optional[int] = None):
    """監査ログから実行者を探す(権限なし/失敗時はNone)。(実行者, 理由)を返す"""
    try:
        if not g.me.guild_permissions.view_audit_log:
            return None, ""
        await asyncio.sleep(1.0)
        async for en in g.audit_logs(limit=6, action=action):
            if (discord.utils.utcnow() - en.created_at).total_seconds() > 15:
                continue
            if target_id is None or (en.target and getattr(en.target, "id", None) == target_id):
                return en.user, (en.reason or "")
    except discord.HTTPException:
        pass
    return None, ""


def _audit_who(u) -> str:
    return f"{u.mention} (`{u.id}`)" if u else "不明"


async def dl_member_ban(guild: discord.Guild, user: discord.User) -> None:
    by, why = await _audit_actor(guild, discord.AuditLogAction.ban, user.id)
    e = make_embed("🔨 BAN", f"{user} (`{user.id}`)", RED)
    e.add_field(name="実行者", value=_audit_who(by)); e.add_field(name="理由", value=why[:300] or "(なし)")
    log.info("BAN: %s(%s) guild=%s by=%s", user, user.id, guild.id, by)
    await send_log(guild, e)


async def dl_member_unban(guild: discord.Guild, user: discord.User) -> None:
    by, why = await _audit_actor(guild, discord.AuditLogAction.unban, user.id)
    e = make_embed("♻️ BAN解除", f"{user} (`{user.id}`)", GREEN)
    e.add_field(name="実行者", value=_audit_who(by)); e.add_field(name="理由", value=why[:300] or "(なし)")
    await send_log(guild, e)


async def dl_member_update(before: discord.Member, after: discord.Member) -> None:
    g = after.guild
    if before.nick != after.nick:
        by, _ = await _audit_actor(g, discord.AuditLogAction.member_update, after.id)
        e = make_embed("🏷️ ニックネーム変更", f"{after} (`{after.id}`)", GRAY)
        e.add_field(name="変更前", value=before.nick or "(なし)"); e.add_field(name="変更後", value=after.nick or "(なし)")
        e.add_field(name="実行者", value=_audit_who(by))
        await send_log(g, e)
    if before.timed_out_until != after.timed_out_until:
        by, why = await _audit_actor(g, discord.AuditLogAction.member_update, after.id)
        if after.timed_out_until:
            e = make_embed("🔇 タイムアウト", f"{after} (`{after.id}`)", YELLOW)
            e.add_field(name="期限", value=discord.utils.format_dt(after.timed_out_until, "f") + " (" + discord.utils.format_dt(after.timed_out_until, "R") + ")")
        else:
            e = make_embed("🔊 タイムアウト解除", f"{after} (`{after.id}`)", GREEN)
        e.add_field(name="実行者", value=_audit_who(by)); e.add_field(name="理由", value=why[:300] or "(なし)")
        await send_log(g, e)
    b, a = {r.id for r in before.roles}, {r.id for r in after.roles}
    if b != a:
        by, why = await _audit_actor(g, discord.AuditLogAction.member_role_update, after.id)
        e = make_embed("🎭 ロール変更", f"{after} (`{after.id}`)", BLUE)
        if a - b:
            e.add_field(name="付与", value=" ".join(f"<@&{i}>" for i in a - b)[:500], inline=False)
        if b - a:
            e.add_field(name="剥奪", value=" ".join(f"<@&{i}>" for i in b - a)[:500], inline=False)
        e.add_field(name="実行者", value=_audit_who(by))
        await send_log(g, e)


async def dl_channel_create(ch) -> None:
    g = getattr(ch, "guild", None)
    if not g:
        return
    by, _ = await _audit_actor(g, discord.AuditLogAction.channel_create, ch.id)
    e = make_embed("📁 チャンネル作成", f"{ch.mention} (`{ch.id}`)", GREEN)
    e.add_field(name="種類", value=str(ch.type)); e.add_field(name="実行者", value=_audit_who(by))
    await send_log(g, e)


async def dl_channel_delete(ch) -> None:
    g = getattr(ch, "guild", None)
    if not g:
        return
    by, _ = await _audit_actor(g, discord.AuditLogAction.channel_delete, ch.id)
    e = make_embed("🗑️ チャンネル削除", f"#{ch.name} (`{ch.id}`)", RED)
    e.add_field(name="種類", value=str(ch.type)); e.add_field(name="実行者", value=_audit_who(by))
    await send_log(g, e)


async def dl_channel_update(before, after) -> None:
    g = getattr(after, "guild", None)
    if not g:
        return
    diffs = []
    if before.name != after.name:
        diffs.append(f"名前: `{before.name}` → `{after.name}`")
    if getattr(before, "topic", None) != getattr(after, "topic", None):
        diffs.append("トピックを変更")
    if getattr(before, "slowmode_delay", None) != getattr(after, "slowmode_delay", None):
        diffs.append(f"低速モード: {before.slowmode_delay}秒 → {after.slowmode_delay}秒")
    if before.overwrites != after.overwrites:
        diffs.append("権限の上書きを変更")
    if not diffs:
        return
    by, _ = await _audit_actor(g, discord.AuditLogAction.channel_update, after.id)
    e = make_embed("📝 チャンネル更新", f"{after.mention} (`{after.id}`)\n" + "\n".join(diffs), BLUE)
    e.add_field(name="実行者", value=_audit_who(by))
    await send_log(g, e)


async def dl_role_create(role: discord.Role) -> None:
    by, _ = await _audit_actor(role.guild, discord.AuditLogAction.role_create, role.id)
    e = make_embed("🆕 ロール作成", f"{role.mention} (`{role.id}`)", GREEN)
    e.add_field(name="実行者", value=_audit_who(by))
    await send_log(role.guild, e)


async def dl_role_delete(role: discord.Role) -> None:
    by, _ = await _audit_actor(role.guild, discord.AuditLogAction.role_delete, role.id)
    e = make_embed("🗑️ ロール削除", f"@{role.name} (`{role.id}`)", RED)
    e.add_field(name="実行者", value=_audit_who(by))
    await send_log(role.guild, e)


async def dl_role_update(before: discord.Role, after: discord.Role) -> None:
    diffs = []
    if before.name != after.name:
        diffs.append(f"名前: `{before.name}` → `{after.name}`")
    if before.permissions != after.permissions:
        added = [n for n, v in after.permissions if v and not getattr(before.permissions, n)]
        removed = [n for n, v in after.permissions if not v and getattr(before.permissions, n)]
        if added:
            diffs.append("権限追加: " + ", ".join(added)[:300])
        if removed:
            diffs.append("権限削除: " + ", ".join(removed)[:300])
    if before.color != after.color:
        diffs.append("色を変更")
    if not diffs:
        return
    by, _ = await _audit_actor(after.guild, discord.AuditLogAction.role_update, after.id)
    e = make_embed("🔧 ロール更新", f"{after.mention} (`{after.id}`)\n" + "\n".join(diffs), YELLOW if before.permissions != after.permissions else BLUE)
    e.add_field(name="実行者", value=_audit_who(by))
    await send_log(after.guild, e)


async def dl_voice_state(member: discord.Member, before: discord.VoiceState, after: discord.VoiceState) -> None:
    if member.bot or before.channel == after.channel:
        return
    if before.channel is None:
        desc, col = f"{member.mention} が {after.channel.mention} に参加", GREEN
    elif after.channel is None:
        desc, col = f"{member.mention} が {before.channel.mention} から退出", GRAY
    else:
        desc, col = f"{member.mention} が {before.channel.mention} → {after.channel.mention} に移動", BLUE
    await send_log(member.guild, make_embed("🎙️ ボイス", desc, col))


async def dl_bulk_delete(payload: discord.RawBulkMessageDeleteEvent) -> None:
    g = bot.get_guild(payload.guild_id) if payload.guild_id else None
    if not g:
        return
    e = make_embed("🧹 メッセージ一括削除", f"<#{payload.channel_id}> で **{len(payload.message_ids)}件** 削除されました。", YELLOW)
    await send_log(g, e)


def detail_log_install() -> None:
    for fn, ev in ((dl_member_ban, "on_member_ban"), (dl_member_unban, "on_member_unban"),
                   (dl_member_update, "on_member_update"), (dl_channel_create, "on_guild_channel_create"),
                   (dl_channel_delete, "on_guild_channel_delete"), (dl_channel_update, "on_guild_channel_update"),
                   (dl_role_create, "on_guild_role_create"), (dl_role_delete, "on_guild_role_delete"),
                   (dl_role_update, "on_guild_role_update"), (dl_voice_state, "on_voice_state_update"),
                   (dl_bulk_delete, "on_raw_bulk_message_delete")):
        bot.add_listener(fn, ev)


def levels_install() -> None:
    for cmd in (level_group, stats_group, xp_group):
        bot.tree.add_command(cmd)
    bot.add_listener(on_message_levels, "on_message")
    if not vc_xp_watch.is_running():
        vc_xp_watch.start()


# ══════════════ YouTube 音楽再生 ══════════════
music_players = {}
_media_jobs = set()
_lookup_slots = asyncio.Semaphore(3)
_media_pending = set()
_media_processes = set()

def _video_page(vid):
    if not isinstance(vid,str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}",vid):
        raise ValueError("invalid video")
    return "https://www.youtube.com/watch?v=" + vid

def _music_query(q):
    if not isinstance(q,str) or not 1<=len(q)<=200 or not q.isprintable() or not q.strip():
        raise ValueError
    q = q.strip()
    if re.match(r"^(?:(?:www|m|music)\.)?(?:youtube\.com|youtu\.be)/",q,re.I):
        q = "https://"+q
    u = urlsplit(q)
    if not u.scheme and not u.netloc:
        return "ytsearch1:"+q
    if u.scheme!="https":
        raise ValueError
    if u.netloc.lower()=="youtu.be":
        return _video_page(u.path[1:])
    if u.netloc.lower() in ("www.youtube.com","youtube.com","music.youtube.com","m.youtube.com"):
        if u.path=="/watch":
            ids=parse_qs(u.query,keep_blank_values=True,max_num_fields=32).get("v",[])
            if len(ids)==1:
                return _video_page(ids[0])
        if u.path.startswith(("/shorts/","/live/")):
            return _video_page(u.path.split("/",2)[-1])
    raise ValueError

def _media_environment():
    return {k:os.environ[k] for k in ("PATH","SYSTEMROOT","WINDIR","TEMP","TMP","LANG","LC_ALL",
            "SSL_CERT_FILE","SSL_CERT_DIR","HTTPS_PROXY","https_proxy") if k in os.environ}

def _media_cmd():
    args=[sys.executable,"-I","-m","yt_dlp","--ignore-config","--no-cache-dir","--quiet",
          "--no-warnings","--no-playlist","--socket-timeout","8","--retries","1",
          "--extractor-retries","1","--use-extractors","youtube,youtube:search,youtube:tab"]
    ck=os.getenv("YT_COOKIES")
    if ck and os.path.isfile(ck):
        args+=["--cookies",os.path.abspath(ck)]
    return args

async def _lookup(q,seen=None):
    query = _music_query(q) if seen is None else "ytsearch5:"+str(q)[:160]
    async with asyncio.timeout(30), _lookup_slots:
        task=asyncio.current_task()
        _media_jobs.add(task)
        proc=None
        try:
            proc=await asyncio.create_subprocess_exec(*_media_cmd(),"--flat-playlist","--print",
                "%(.{id,title,duration,extractor_key,ie_key})j","--",query,
                stdin=subprocess.DEVNULL,stdout=asyncio.subprocess.PIPE,stderr=subprocess.DEVNULL,
                env=_media_environment(),limit=32768)
            for _ in range(5):
                line=await proc.stdout.readline()
                if not line:
                    break
                entry=json.loads(line)
                if (entry.get("ie_key") or entry.get("extractor_key"))!="Youtube":
                    continue
                vid=entry.get("id")
                page=_video_page(vid)
                if seen is not None and vid in seen:
                    continue
                title=discord.utils.escape_markdown(str(entry.get("title") or "?")[:120])
                return dict(id=vid,page=page,dur=max(0,int(entry.get("duration") or 0)),
                            title=discord.utils.escape_mentions(title)[:245],thumb=None)
            raise ValueError
        finally:
            if proc:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except ProcessLookupError:
                        pass
                await proc.wait()
            _media_jobs.discard(task)

async def _reap(player,proc):
    if proc is None or proc not in _media_processes:
        return
    _media_processes.discard(proc)
    if getattr(player,"yp",None) is proc:
        player.yp=None
    if proc.poll() is None:
        proc.kill()
    await asyncio.to_thread(proc.wait)
    if proc.stdout:
        await asyncio.to_thread(proc.stdout.close)

def _mt(s: float) -> str:
    s = int(s)
    return f"{s // 60}:{s % 60:02d}"


class MusicPlayer:
    def __init__(self, vc, ch):
        self.vc, self.ch, self.msg = vc, ch, None
        self.q: deque = deque()
        self.cur = None
        self.loop = self.auto = self.paused = self.dead = self.skip = False
        self.started = 0.0
        self.pt = 0.0
        self.seen = deque(maxlen=100)
        self.lock = asyncio.Lock()

    def pos(self) -> float:
        if not self.cur:
            return 0
        t = self.pt if self.paused else time.time() - self.started
        return min(max(t, 0), self.cur["dur"] or t)

    def embed(self) -> discord.Embed:
        c = self.cur
        e = discord.Embed(title=c["title"], url=c["page"], color=0x2b2d31)
        if c["thumb"]:
            e.set_thumbnail(url=c["thumb"])
        e.description = f"リクエスト: {c['req']}"
        d = c["dur"]
        if d:
            n = int(self.pos() / d * 20)
            e.description += f"\n\n`{'▬' * n}●{'▬' * (20 - n)}` {_mt(self.pos())} / {_mt(d)}"
        e.add_field(name="次の曲", value=self.q[0]["title"] if self.q else "無し", inline=False)
        return e


class MusicView(discord.ui.View):
    def __init__(self, p: MusicPlayer):
        super().__init__(timeout=None)
        self.p = p
        self.add_item(discord.ui.Button(label="動画", url=p.cur["page"], row=0))
        for lab, st, fn, row in (
            ("一時停止" if not p.paused else "再開", discord.ButtonStyle.secondary, self.b_pause, 0),
            ("スキップ", discord.ButtonStyle.secondary, self.b_skip, 0),
            ("ストップ", discord.ButtonStyle.danger, self.b_stop, 0),
            ("ループ再生", discord.ButtonStyle.success if p.loop else discord.ButtonStyle.secondary, self.b_loop, 1),
            ("再生リスト", discord.ButtonStyle.secondary, self.b_list, 1),
            ("自動再生", discord.ButtonStyle.success if p.auto else discord.ButtonStyle.secondary, self.b_auto, 2),
        ):
            b = discord.ui.Button(label=lab, style=st, row=row)
            b.callback = fn
            self.add_item(b)

    async def interaction_check(self, it: discord.Interaction) -> bool:
        u = it.user
        if not self.p.dead and music_players.get(it.guild_id) is self.p and self.p.vc.is_connected() and getattr(getattr(u, "voice", None), "channel", None) == self.p.vc.channel:
            return True
        await it.response.send_message("同じボイスチャンネルに入ってから操作してください。", ephemeral=True)
        return False

    async def _ref(self, it):
        await it.response.edit_message(embed=self.p.embed(), view=MusicView(self.p))

    async def b_pause(self, it):
        p = self.p
        if p.paused:
            p.vc.resume(); p.started = time.time() - p.pt; p.paused = False
        else:
            p.vc.pause(); p.pt = time.time() - p.started; p.paused = True
        await self._ref(it)

    async def b_skip(self, it):
        self.p.skip = True
        if getattr(self.p,"yp",None) and self.p.yp.poll() is None:
            self.p.yp.kill()
        self.p.vc.stop()
        await it.response.defer()

    async def b_stop(self, it):
        await music_end(self.p)
        await it.response.edit_message(content="⏹ 停止しました。", embed=None, view=None)

    async def b_loop(self, it):
        self.p.loop = not self.p.loop
        await self._ref(it)

    async def b_auto(self, it):
        self.p.auto = not self.p.auto
        await self._ref(it)

    async def b_list(self, it):
        p = self.p
        t = "\n".join(f"{n}. {x['title']}" for n, x in enumerate(list(p.q)[:15], 1)) or "待機中の曲はありません。"
        await it.response.send_message(t[:1900], ephemeral=True)


class _MediaPCM(discord.FFmpegPCMAudio):
    def _spawn_process(self,args,**kw):
        kw.update(env=_media_environment(),stderr=subprocess.DEVNULL)
        return super()._spawn_process(args,**kw)

async def music_end(p):
    if p.dead:
        return
    p.dead=True
    p.q.clear()
    gid=p.vc.guild.id
    p.timer.cancel() if getattr(p,"timer",None) else None
    try:
        if music_players.get(gid) is p:
            p.vc.stop()
            await p.vc.disconnect(force=True)
    except Exception:
        log.warning("VC終了失敗 guild=%s",gid)
    finally:
        await _reap(p,getattr(p,"yp",None))
        if music_players.get(gid) is p:
            music_players.pop(gid,None)
        if p.msg:
            try:
                await p.msg.edit(view=None)
            except discord.HTTPException:
                pass

async def _after_song(p,proc,err):
    if getattr(p,"yp",None) is not proc:
        return
    await _reap(p,proc)
    if p.dead:
        return
    failed = err is not None or (time.time()-p.started < 2 and not p.skip)
    if failed:
        p.skip=True
        p.auto=False
        await _music_note(p,"再生できませんでした。次の曲を確認します。")
    await music_next(p)

async def _music_note(p,text):
    try:
        await p.ch.send(text,allowed_mentions=discord.AllowedMentions.none())
    except discord.HTTPException:
        pass

async def music_start(p,item,resend=True):
    # Single caller per guild under p.lock. The CLI always refreshes using the video ID.
    if p.dead or music_players.get(p.vc.guild.id) is not p:
        return
    proc=source=None
    loop=asyncio.get_running_loop()
    try:
        if len(_media_processes)>=12:
            raise RuntimeError
        proc=subprocess.Popen(_media_cmd()+["-f","bestaudio/best","-o","-","--",_video_page(item["id"])],
                stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,env=_media_environment())
        _media_processes.add(proc)
        p.yp=proc
        source=_MediaPCM(proc.stdout,pipe=True,before_options="-protocol_whitelist pipe",
                                     options="-vn")
        p.cur,p.paused,p.skip=item,False,False
        p.seen.append(item["id"])
        p.started=time.time()
        def done(err):
            if not loop.is_closed():
                loop.call_soon_threadsafe(lambda:asyncio.create_task(_after_song(p,proc,err)))
        p.vc.play(source,after=done)
        def limit():
            if getattr(p,"yp",None) is proc and not p.dead:
                p.skip=True
                p.vc.stop()
                if proc.poll() is None:
                    proc.kill()
        if getattr(p,"timer",None):
            p.timer.cancel()
        p.timer=loop.call_later(7200,limit)
    except Exception:
        await _reap(p,proc)
        if source:
            source.cleanup()
        await music_end(p)
        return await _music_note(p,"再生を開始できませんでした。音声環境を確認してください。")
    try:
        if p.msg and not resend:
            await p.msg.edit(embed=p.embed(),view=MusicView(p))
        else:
            if p.msg:
                try:
                    await p.msg.delete()
                except discord.HTTPException:
                    pass
            p.msg=await p.ch.send(embed=p.embed(),view=MusicView(p))
    except discord.HTTPException:
        log.warning("再生パネル更新失敗 guild=%s",p.vc.guild.id)

async def music_next(p):
    async with p.lock:
        if p.dead:
            return
        if p.cur and p.loop and not p.skip:
            return await music_start(p,p.cur,False)
        if p.q:
            return await music_start(p,p.q.popleft())
        if p.auto and p.cur:
            try:
                track=await _lookup(p.cur["title"],p.seen)
                track["req"]="自動再生"
            except Exception:
                track=None
            if track:
                return await music_start(p,track)
        p.cur=None
        await music_end(p)
@tasks.loop(seconds=10)
async def music_tick():
    for p in list(music_players.values()):
        if not p.vc.is_connected():
            await music_end(p)
            continue
        if p.cur and p.msg and not p.paused and not p.dead:
            try:
                await p.msg.edit(embed=p.embed())
            except Exception:
                pass
        if p.vc.is_connected() and not p.dead and not any(not m.bot for m in p.vc.channel.members):
            await music_end(p)


@bot.tree.command(name="play", description="YouTubeの音楽を再生します(URLまたは検索ワード)")
@app_commands.describe(query="YouTubeのURLまたは検索ワード")
@app_commands.guild_only()
async def music_play(it: discord.Interaction, query: str):
    if os.getenv("AZQ_ENABLE_PLAY")!="1":
        return await it.response.send_message("音楽再生は停止中です。",ephemeral=True)
    vs=getattr(it.user,"voice",None)
    ch=getattr(vs,"channel",None)
    if not ch:
        return await it.response.send_message("先にVCに参加してください。",ephemeral=True)
    gid=it.guild_id
    key=(gid,it.user.id)
    vc=it.guild.voice_client
    p=music_players.get(gid)
    if vc and vc.channel!=ch:
        return await it.response.send_message("再生中のVCに参加してください。",ephemeral=True)
    if (key in _media_pending or len(_media_pending)>=24 or sum(k[0]==gid for k in _media_pending)>=3
            or (p and len(p.q)>=25)):
        return await it.response.send_message("曲の受付が混み合っています。",ephemeral=True)
    _media_pending.add(key)
    try:
        await it.response.defer()
        try:
            item=await _lookup(query)
        except Exception:
            return await it.followup.send("動画を取得できません。YouTubeのURLまたは検索語を確認してください。",ephemeral=True)
        item["req"]=it.user.mention
        async with _lock_for("player",gid):
            p=music_players.get(gid)
            vc=it.guild.voice_client
            if getattr(it.user.voice,"channel",None)!=ch or (vc and vc.channel!=ch) or (p and p.dead):
                return await it.followup.send("VCの状態が変わりました。",ephemeral=True)
            if not p:
                try:
                    vc=vc or await ch.connect(timeout=15)
                except Exception:
                    return await it.followup.send("接続できませんでした。",ephemeral=True)
                p=music_players[gid]=MusicPlayer(vc,it.channel)
            if not music_tick.is_running():
                music_tick.start()
            async with p.lock:
                if (p.dead or len(p.q)>=25 or getattr(it.user.voice,"channel",None)!=p.vc.channel
                        or music_players.get(gid) is not p or not p.vc.is_connected()):
                    return await it.followup.send("現在は追加できません。",ephemeral=True)
                if p.cur:
                    p.q.append(item)
                    result="キューに追加"
                else:
                    await music_start(p,item)
                    result="再生できません" if p.dead else "再生開始"
        await it.followup.send(result+" · "+item["title"],allowed_mentions=discord.AllowedMentions.none())
    finally:
        _media_pending.discard(key)

def add_dashboard_routes(app: web.Application) -> None:
    for path in ("/", "/web", "/dashboard"):
        app.router.add_get(path, dash_index)
    app.router.add_get("/login", dash_login)
    app.router.add_get("/callback", dash_callback)
    app.router.add_get("/logout", dash_logout)
    app.router.add_get("/bye", dash_bye)
    app.router.add_post("/api/logout", dash_logout)
    app.router.add_get("/api/me", dash_me)
    app.router.add_get("/api/guild/{gid}", dash_get)
    app.router.add_post("/api/guild/{gid}", dash_save)
    app.router.add_post("/api/guild/{gid}/do", dash_do)
    app.router.add_post("/api/guild/{gid}/welcome_bg", dash_welcome_bg)
    app.router.add_get("/web/manage", srvadm_index)
    app.router.add_get("/api/manage/guilds", srvadm_guilds)
    app.router.add_get("/api/guild/{gid}/manage", srvadm_get)
    app.router.add_post("/api/guild/{gid}/manage", srvadm_do)
    app.router.add_get("/api/guild/{gid}/manage/members", srvadm_members)


@bot.tree.command(name="web", description="Webで設定・サーバー管理を操作します")
@app_commands.guild_only()
async def web_cmd(interaction: discord.Interaction):
    rk = rank_of(interaction.user)
    if not _is_dash_admin(interaction.user) and rk < 1:
        return await interaction.response.send_message("❌ サーバー管理者、または役職(一般スタッフ以上)を持つ人のみ使えます。", ephemeral=True)
    if not OAUTH_READY:
        return await interaction.response.send_message(
            "⚠️ Webダッシュボードは、このBOTでは有効になっていません。\n"
            "BOTの管理者が `DISCORD_CLIENT_SECRET` と `WEB_URL` を設定し、Developer Portal の OAuth2 > Redirects に "
            f"`{DASH_BASE or 'https://(公開URL)'}/callback` を登録すると使えます。設定は `/config` などのスラッシュコマンドでも変更できます。", ephemeral=True)
    v = discord.ui.View()
    if _is_dash_admin(interaction.user):
        v.add_item(discord.ui.Button(label="設定ダッシュボードを開く", emoji="🌐", style=discord.ButtonStyle.link, url=dash_url(interaction.guild.id)))
        v.add_item(discord.ui.Button(label="経済の設定を開く", emoji="💰", style=discord.ButtonStyle.link, url=dash_url(interaction.guild.id) + "&tab=eco"))
    if rk >= 1:
        v.add_item(discord.ui.Button(label="サーバー管理を開く", style=discord.ButtonStyle.link, url=f"{DASH_BASE}/web/manage?g={interaction.guild.id}"))
    await interaction.response.send_message(
        "🌐 下のボタンから、ブラウザで操作できます。\n"
        "Discordでログインし、権限(管理者・役職)を確認してから開きます。(一度ログインすると、ブラウザを閉じても30日間は保たれます)\n"
        "・設定ダッシュボード: サーバー管理者のみ\n・サーバー管理: 申請の審査・ロール・ポイントなど。操作できる範囲は役職ごとに決まります",
        view=v, ephemeral=True)


@bot.tree.command(name="economyweb", description="経済専用の画面(株の取引・ギャンブル・閲覧)をブラウザで開きます。メンバー専用。")
@app_commands.guild_only()
@lg_guard
async def economyweb_cmd(interaction: discord.Interaction):
    g = interaction.guild
    if not getattr(bot, "web_runner", None):
        return await interaction.response.send_message(
            "⚠️ このBOTではWebサーバーが動いていません。BOTの管理者が環境変数 `PORT` か `WEB_URL` を設定すると使えます。", ephemeral=True)
    url = _eco_url(g.id, interaction.user.id)
    if not url:
        return await interaction.response.send_message(
            "HTTPSの公開URLが未設定か、一時的に混雑しています。", ephemeral=True)
    v = discord.ui.View()
    v.add_item(discord.ui.Button(label="経済ターミナルを開く", emoji="📈", style=discord.ButtonStyle.link, url=url))
    extra = ""
    if OAUTH_READY and _is_dash_admin(interaction.user):
        v.add_item(discord.ui.Button(label="設定ダッシュボード(管理者)", emoji="⚙️", style=discord.ButtonStyle.link, url=dash_url(g.id) + "&tab=eco"))
        extra = "\n・⚙️ 設定ダッシュボード: サーバー管理者用(経済の設定・所持金の操作)"
    await interaction.response.send_message(
        "📈 経済専用の画面を開きます。開いた端末だけでご利用ください。\n"
        "・タブで切り替え: 市場 / 取引 / 資産 / ギャンブル / ショップ\n"
        "・株の売買・コインフリップ・ルーレット・ブラックジャック・借金の返済・ショップ購入が、ブラウザから自分のアカウントでできます\n"
        "・本人専用のリンクは5分以内に1回だけ利用できます。ログインは30分間有効です。"
        + extra, view=v, ephemeral=True)


def web_available() -> bool:
    """/web が使える状態か"""
    return OAUTH_READY


WEB_HINT_SKIP = {"web", "help", "about"}  # 案内そのものになるコマンドには出さない
_hint_tasks: set = set()


async def _wait_reply_done(interaction: discord.Interaction) -> bool:
    """コマンド本体の返信が出終わるまで待つ。defer中は「考え中」の表示が本物の返信に変わるまで待つ(先に案内を送ると、案内が返信の場所を奪うため)"""
    for _ in range(120):
        if interaction.response.is_done():
            if interaction.response.type != discord.InteractionResponseType.deferred_channel_message:
                return True
            try:
                if not (await interaction.original_response()).flags.loading:
                    return True
            except discord.HTTPException:
                pass
        await asyncio.sleep(0.5)
    return False


async def _send_web_hint(interaction: discord.Interaction) -> None:
    """コマンドの返信が終わるのを待ってから、「/web推奨 またはスラッシュコマンド」の案内を本人にだけ表示する"""
    if not await _wait_reply_done(interaction):
        return
    view = discord.ui.View()
    if web_available() and interaction.guild:
        view.add_item(discord.ui.Button(label="Webで操作する", emoji="🌐", style=discord.ButtonStyle.link, url=dash_url(interaction.guild.id)))
    text = "💡 **`/web` 推奨** です。設定はブラウザのほうが簡単です。(またはこのままスラッシュコマンドでもOK)"
    try:
        await interaction.followup.send(text, view=view, ephemeral=True)
    except discord.HTTPException:
        pass


async def _send_eco_web_hint(interaction: discord.Interaction, url: str) -> None:
    """経済コマンドを使った人に、/economyweb(経済専用のWeb画面)の案内を一度だけ表示する"""
    if not await _wait_reply_done(interaction):
        return
    view = discord.ui.View()
    view.add_item(discord.ui.Button(label="経済ターミナルを開く", emoji="📈", style=discord.ButtonStyle.link, url=url))
    try:
        await interaction.followup.send("📈 **`/economyweb`** で、株の売買・ギャンブル・ショップ購入をブラウザの専用画面からできます。(この案内は一度だけ表示されます)",
                                        view=view, ephemeral=True)
    except discord.HTTPException:
        pass


def _start_hint(coro) -> None:
    if len(_hint_tasks)>=100:
        coro.close()
        return
    t = asyncio.create_task(coro)
    _hint_tasks.add(t)
    t.add_done_callback(_hint_tasks.discard)


async def _web_hint_check(interaction: discord.Interaction) -> bool:
    """スラッシュコマンド・右クリックメニューの実行時に案内を出す(どちらも、同じ人には一度だけ。保存されるので再起動後も出ない)。
    1) /web推奨 … /web を使える人(サーバー管理者・役職あり)に最初の一回  2) /economyweb … 経済コマンドを使った人に一回(1)と同時には出さない)
    コマンド自体は通常どおり実行する"""
    try:
        if interaction.type is discord.InteractionType.autocomplete:
            return True
        cmd = interaction.command
        root = getattr(cmd, "root_parent", None) or cmd
        user = interaction.user
        if not (root and interaction.guild):
            return True
        rec = user_prefs.rec(user.id)
        if (root.name not in WEB_HINT_SKIP and not rec.get("web_hint") and web_available()
                and (_is_dash_admin(user) or rank_of(user) >= 1)):
            rec["web_hint"] = True
            user_prefs.save()
            _start_hint(_send_web_hint(interaction))
        elif root.name in ECO_PLAYER_CMDS and root.name not in ("economyinfo", "coindrop") and not rec.get("eco_web_hint") and getattr(bot, "web_runner", None):
            url = _eco_url(interaction.guild.id, user.id)
            if url:
                rec["eco_web_hint"] = True
                user_prefs.save()
                _start_hint(_send_eco_web_hint(interaction, url))
    except Exception:
        log.exception("Web案内の表示に失敗")
    return True


async def _global_check(interaction: discord.Interaction) -> bool:
    """全スラッシュコマンド・右クリックメニュー共通のチェック。
    1) 連投ガード(コマンド本体を実行する前に弾く) → 2) /web案内。"""
    try:
        _spam_guard_check(interaction)
    except AzqCheckError:
        raise
    except Exception:
        log.exception("連投ガードの判定でエラーが発生しました(コマンドは続行します)")
    cmd = interaction.command
    root = (getattr(cmd, "root_parent", None) or cmd) if cmd else None
    if interaction.guild and root is not None and root.name in ECO_PLAYER_CMDS and not eco.cfg(interaction.guild.id).get("eco_enabled", True):
        raise AzqCheckError("❌ このサーバーでは経済機能がオフになっています。")
    if interaction.guild and root is not None and root.name in ECO_PLAYER_CMDS and not eco_channel_ok(interaction.channel, interaction.guild.id):
        c = eco.cfg(interaction.guild.id)
        where = f"\n使えるチャンネル: {' '.join(f'<#{x}>' for x in c.get('eco_channels', [])[:10])}" if c.get("eco_channel_mode") == "allow" else ""
        raise AzqCheckError("❌ このチャンネルでは経済コマンドを使えません。" + where)
    return await _web_hint_check(interaction)


bot.tree.interaction_check = _global_check


@bot.tree.command(name="help", description="AZQ BOTのコマンド一覧")
async def help_cmd(interaction: discord.Interaction):
    e = make_embed("🤖 AZQ BOT コマンド一覧")
    e.add_field(name="🛡️ 荒らし対策", value="自動で動作 (連投/同一投稿/メンション爆撃/招待リンク/NGワード/レイド検知)\n設定: `/config automod_set` `/config ngword` `/config show`", inline=False)
    e.add_field(name="📊 過疎検出", value="`/kaso` 診断 / `/config kaso` 自動アラート設定", inline=False)
    e.add_field(name="🧠 脳内メーカー", value="`/nounai [name]` / ユーザーを右クリック→アプリ→脳内メーカー", inline=False)
    e.add_field(name="🖼️ 名言画像", value="`/meigen text:名言` / メッセージを右クリック→アプリ→名言画像にする\n他の人のアイコン・名前を使うには本人の許可が必要(未設定の人にはDMで確認)。`/meigenprivacy` で自分の許可設定を変更\n管理者は `/config meigen enabled:False` でサーバー内を無効化できます", inline=False)
    e.add_field(name="👑 王様ゲーム", value="`/ousama [max_players]` 参加者を募集 → 開始で王様と番号が自動で決まる\nチャンネルに王様と参加者を表示し、各自の番号はDMで届きます(命令は自由)", inline=False)
    e.add_field(name="📊 投票・⏰ リマインダー", value="`/poll question:質問 options:選択肢...` ボタン投票(期間指定・複数選択・経過非表示にも対応。作成者は🔒で締め切り)\n`/remind set` `/remind list` `/remind cancel` 指定時間にDMで通知(再起動後も保持)", inline=False)
    e.add_field(name="🏓 ping", value="`/ping` BOT速度 / `/ping target:example.com` Webサイト", inline=False)
    e.add_field(name="🔐 認証", value="`/verify setup` 設置 / `/verify set` 詳細設定 / `/verify text` パネルの文面を編集 / `/verify status` 状態\n`/verify approve` `/verify revoke` `/verify bulk_approve` `/verify raid` `/verify panel` `/verify disable`\n方式: ボタン・計算・画像CAPTCHA・Web認証(VPN/サブ垢の判定つき)、未認証ロール、アカウント年齢制限、未認証キック、レイド時の自動強化\nロボット確認の強化、疑わしいアカウント対策(デフォルトアイコン・再参加・集団参加 → 承認待ち/キック)は `/verify set` から", inline=False)
    e.add_field(name="🎫 チケット", value="`/ticketconfig setup` 設置 / `/ticketconfig set` `staff` `panel` `block` `unblock` `status` `disable`\nチケット内: `/ticket close` `/ticket add` `/ticket remove` `/ticket rename` `/ticket delete`\nクローズは作成者・スタッフ・管理者、**削除は管理者のみ**(クローズ後は閲覧のみ)\n機能: 非公開chの自動作成、担当者、記録(.txt)の保存/DM、無操作の自動クローズ、認証連携", inline=False)
    e.add_field(name="🌐 Webダッシュボード", value="`/web` でブラウザから設定を編集(設定不要・管理者のみ)", inline=False)
    e.add_field(name="🎭 ロールパネル", value="`/rolepanel create` 作成 / `/rolepanel text` 文面を編集 / `/rolepanel add` `remove` `delete` `list`\nボタンを押すとロールを付与・もう一度押すと解除。「1つだけ選択」モードあり\n(管理者のみ設定可)", inline=False)
    e.add_field(name="🔨 モデレーション", value="`/kick` `/ban` `/unban` `/timeout` `/untimeout` `/warn` `/warnings` `/unwarn` `/clearwarns` `/purge` `/slowmode` `/lock` `/unlock` `/role_add` `/role_remove`", inline=False)
    e.add_field(name="⚙️ 設定", value="`/config log_channel` `/config welcome` `/config leave`(退出メッセージ) `/config welcome_image`(Webで設定) `/config autorole` `/config warn_limit` `/config automod_ignore` `/config show`", inline=False)
    e.add_field(name="🎖️ 役職・権限", value="`/manage rank_set` 役職とロールを対応づけ / `/manage rank_show` / `/manage perm_list` `perm_set`\n管理者>副管理者>幹部>モデレーター>一般スタッフ。機能ごとの必要役職を変更できます(Discord管理者・オーナーは常に管理者扱い)", inline=False)
    e.add_field(name="📝 申請・応募", value="`/apply setup` 参加申請 / `/staffapp setup` スタッフ応募 / `/staffapp position` 役職ごとのロール\n承認・却下はボタン(却下は理由つき)。結果はDM、承認でロール自動付与。履歴は `/apply history` `/staffapp history`", inline=False)
    e.add_field(name="🏷️ ロール管理", value="`/manage role_set` 登録 / `role_grant`(日数で自動解除) / `role_revoke` / `role_list` / `role_history`(変更履歴)\n`/region create` `/region panel` 都道府県ロール", inline=False)
    e.add_field(name="💰 ポイント", value="`/points add` `remove` `undo` `show` `history` `config` `mvp` / `/ranking`(ポイントは週間・月間・累計)\n付与上限・二重/相互付与の防止・自動付与(情報共有chのみ)つき", inline=False)
    e.add_field(name="📈 レベル", value="`/rank [user]` ランクカード / `/ranking` ランキング(レベル・メッセージ数・VC滞在時間・ポイント)\n管理者: `/level` `/xp` `/stats` の `add` `remove` `set` `transfer` / `/level migrate`(移行ガイド) / `/level import`(MEE6・Amari自動取得・CSV/JSON、確認後に取り込み) / `/level undo_import` / `/level config`(獲得XP・VCのXP(`vc_*`)・通知文のほか、`copy_channel` でレベルアップ通知を別のチャンネルにもコピー送信、`copy_only` でコピー先のみに通知)", inline=False)
    e.add_field(name="📌 固定メッセージ", value="`/sticky set` 入力フォームで設定(常にチャンネルの一番下に表示) / `/sticky remove` 解除 / `/sticky list` 一覧\n管理者向け(「メッセージの管理」権限が必要)", inline=False)
    e.add_field(name="📜 ログ", value="`/manage log` 管理ログ(再起動後も保存) / `/manage ticket_history` チケット対応履歴\n`/web` からブラウザでも操作できます(サーバー管理ページ)", inline=False)
    e.add_field(name="💰 経済(コイン)", value="`/economyinfo` 経済機能のすべてを一覧 / `/balance` `/daily` `/work` `/moneytop` `/pay` `/profile` `/shop`\n🏷️ `/roles` ロールショップ(コインでロールを購入・期限つきにもできます)\n💰 発言でコインがドロップ(先着1人がゲット・確率は設定可)\n🏦 `/loan borrow|repay|status` 借金(初期所持金100・上限は設定で変更可)\n📈 `/stock` `/stock buy|sell|portfolio` 仮想株の売買(価格は1分ごとに変動)\n🎲 `/coinflip` `/blackjack`(1人・マルチ) `/roulette` `/rps`(ユーザー対戦)\n🎒 `/item buy|sell|use|inventory|give|cooldowns|duration|info`\n🏷️ `/market sell|auction|list|buy|bid|cancel` フリマ・オークション / 🤝 `/lend offer|accept|repay|list` ユーザー間の貸し借り / 🏢 `/company create|collect|upgrade|invest|list` 会社 / 🔔 `/ranknotify` 抜かれたらDM\n🌐 `/economyweb` 経済専用画面(タブ式・取引所風。設定不要・誰でも株の売買・ギャンブル・返済・ショップ購入。設定変更と所持金の操作はサーバー管理者)\n管理者: `/money plus|minus|set|history` / `/coindrop`(コインを手動でドロップ) / `/money migrate`(他BOTからの移行ガイド) `/money import` / `/economy config|item_set|item_remove|item_list|item_import|loot_add|loot_clear|role_add|stock_add|stock_remove`\n所持金ランキングは `/moneytop`(`/ranking` からも選べます)。既定で株込みの「総資産」で比較(`/economy config rank_include_stocks:` で切替)", inline=False)
    e.add_field(name="ℹ️ 情報", value="`/about` できることの説明 / `/userinfo` `/serverinfo` `/avatar`", inline=False)
    await interaction.response.send_message(embed=e, ephemeral=True)


config_group = app_commands.Group(
    name="config", description="AZQ BOTの設定",
    default_permissions=discord.Permissions(administrator=True), guild_only=True,
)

AUTOMOD_KEYS = [
    app_commands.Choice(name="enabled (1=ON/0=OFF)", value="enabled"),
    app_commands.Choice(name="spam_count (連投とみなす件数)", value="spam_count"),
    app_commands.Choice(name="spam_seconds (連投の判定秒数)", value="spam_seconds"),
    app_commands.Choice(name="dup_count (同一投稿の件数)", value="dup_count"),
    app_commands.Choice(name="mention_limit (メンション上限)", value="mention_limit"),
    app_commands.Choice(name="block_invites (招待リンク禁止 1/0)", value="block_invites"),
    app_commands.Choice(name="strikes_to_timeout (タイムアウトまでの違反数)", value="strikes_to_timeout"),
    app_commands.Choice(name="punish_minutes (タイムアウト分数)", value="punish_minutes"),
    app_commands.Choice(name="raid_joins (レイド判定の参加人数)", value="raid_joins"),
    app_commands.Choice(name="raid_seconds (レイド判定の秒数)", value="raid_seconds"),
    app_commands.Choice(name="block_links (全リンク禁止 1/0・回避表記も検知)", value="block_links"),
    app_commands.Choice(name="isolate_minutes (連投時の隔離分数)", value="isolate_minutes"),
    app_commands.Choice(name="slow_seconds (連投者の低速: 投稿間隔の秒数)", value="slow_seconds"),
    app_commands.Choice(name="slow_minutes (連投者の低速: 継続分数)", value="slow_minutes"),
]


@config_group.command(name="log_channel", description="ログの送信先チャンネルを設定(省略で解除)")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_log(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None):
    store.get(interaction.guild.id)["log_channel"] = channel.id if channel else None
    store.save()
    await interaction.response.send_message(f"✅ ログチャンネル: {channel.mention if channel else '解除'}", ephemeral=True)


@config_group.command(name="meigen", description="このサーバーで名言画像(/meigen・右クリック)を使えるか設定")
@app_commands.describe(enabled="OFFにすると、このサーバーでは名言画像を作れなくなります")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_meigen(interaction: discord.Interaction, enabled: bool):
    store.get(interaction.guild.id)["meigen"]["enabled"] = enabled
    store.save()
    await interaction.response.send_message(f"✅ このサーバーの名言画像: {'有効' if enabled else '無効'}", ephemeral=True)


@config_group.command(name="welcome", description="ウェルカムメッセージを設定(channel省略で無効化)")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(message="{user} {server} {count} が使えます(カスタム形式で使用)",
                       style="表示形式(既定: 参加通知カード / カスタム: messageの文章を埋め込みで表示)")
@app_commands.choices(style=[app_commands.Choice(name="参加通知カード(既定)", value="join"),
                             app_commands.Choice(name="カスタムメッセージ(埋め込み)", value="classic")])
async def cfg_welcome(interaction: discord.Interaction, channel: Optional[discord.TextChannel] = None, message: Optional[str] = None,
                      style: Optional[app_commands.Choice[str]] = None):
    wc = store.get(interaction.guild.id)["welcome"]
    wc["channel"] = channel.id if channel else None
    if message:
        wc["message"] = message[:500]
        if not style:
            wc["style"] = "classic"  # 文面を指定したら、その文面を使う形式にする
    if style:
        wc["style"] = style.value
    store.save()
    await interaction.response.send_message(
        f"✅ ウェルカム: {channel.mention if channel else '無効'} / 形式: {'参加通知カード' if wc.get('style', 'join') == 'join' else 'カスタムメッセージ'}\n{wc['message']}\n🖼️ 画像を付けるオプションは `/web` で設定できます。", ephemeral=True,
        allowed_mentions=discord.AllowedMentions.none())


@config_group.command(name="leave", description="退出メッセージを設定(既定で有効・送信先はようこそチャンネル)")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.describe(enabled="ON/OFF(既定はON)", channel="送信先(省略するとようこそチャンネル)",
                       message="カスタム文({user} {server} {count} が使えます)。省略すると標準の退出カード",
                       reset_message="カスタム文を消して標準カードに戻す", reset_channel="送信先をようこそチャンネルに戻す")
async def cfg_leave(interaction: discord.Interaction, enabled: Optional[bool] = None, channel: Optional[discord.TextChannel] = None,
                    message: Optional[app_commands.Range[str, 1, 500]] = None, reset_message: bool = False, reset_channel: bool = False):
    cfg = store.get(interaction.guild.id)
    lc = cfg["leave"]
    if enabled is not None:
        lc["enabled"] = enabled
    if channel:
        lc["channel"] = channel.id
    elif reset_channel:
        lc["channel"] = None
    if message:
        lc["message"] = message
    elif reset_message:
        lc["message"] = ""
    store.save()
    await interaction.response.send_message(
        f"✅ 退出メッセージ: {'ON' if lc['enabled'] else 'OFF'} / 送信先: " + (f"<#{lc['channel']}>" if lc["channel"] else (f"ようこそチャンネル(<#{cfg['welcome']['channel']}>)" if cfg["welcome"]["channel"] else "未設定(ようこそチャンネルを設定してください)")) + f" / 形式: {'カスタム: ' + lc['message'] if lc['message'] else '標準の退出カード'}",
        ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@config_group.command(name="welcome_image", description="ウェルカムメッセージの画像オプション(Webダッシュボード専用)")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_welcome_image(interaction: discord.Interaction):
    if not OAUTH_READY:
        return await interaction.response.send_message(
            "🖼️ ウェルカム画像の設定は **Webダッシュボード(`/web`)専用**です。\n"
            "このBOTではダッシュボードがまだ有効になっていません。BOTの管理者が `DISCORD_CLIENT_SECRET` と `WEB_URL` を設定してください。", ephemeral=True)
    v = discord.ui.View()
    v.add_item(discord.ui.Button(label="Webで設定する", emoji="🌐", style=discord.ButtonStyle.link, url=dash_url(interaction.guild.id)))
    await interaction.response.send_message(
        "🖼️ ウェルカム画像の設定は、スラッシュコマンドではできません。\n**`/web` にアクセスして**、「基本」タブの「ウェルカムメッセージ」にある画像のオプションから設定してください。",
        view=v, ephemeral=True)


@config_group.command(name="autorole", description="参加時に自動付与するロールを設定(省略で解除)")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_autorole(interaction: discord.Interaction, role: Optional[discord.Role] = None):
    if role and not _safe_auto(interaction.guild, role, interaction.user):
        return await interaction.response.send_message("❌ BOTがそのロールを付与できません(ロール順位を確認してください)。", ephemeral=True)
    store.get(interaction.guild.id)["autorole"] = role.id if role else None
    store.save()
    await interaction.response.send_message(f"✅ 自動ロール: {role.mention if role else '解除'}", ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())


@config_group.command(name="kaso", description="過疎アラートの設定(24時間のメッセージ数がしきい値未満で通知)")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_kaso(interaction: discord.Interaction, enabled: bool, channel: Optional[discord.TextChannel] = None,
                   threshold: Optional[app_commands.Range[int, 1, 10000]] = None):
    k = store.get(interaction.guild.id)["kaso"]
    if enabled and not (channel or k["channel"]):
        return await interaction.response.send_message("❌ 通知先の channel を指定してください。", ephemeral=True)
    k["enabled"] = enabled
    if channel:
        k["channel"] = channel.id
    if threshold:
        k["threshold"] = threshold
    store.save()
    await interaction.response.send_message(
        f"✅ 過疎アラート: {'ON' if enabled else 'OFF'} / しきい値 {k['threshold']}件 / 通知先 <#{k['channel']}>" if k["channel"]
        else "✅ 過疎アラート: OFF", ephemeral=True)


@config_group.command(name="automod_set", description="荒らし対策の数値設定")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.choices(setting=AUTOMOD_KEYS)
async def cfg_automod(interaction: discord.Interaction, setting: app_commands.Choice[str], value: app_commands.Range[int, 0, 100000]):
    am = store.get(interaction.guild.id)["automod"]
    key = setting.value
    am[key] = bool(value) if key in ("enabled", "block_invites", "block_links") else max(1, value)
    store.save()
    await interaction.response.send_message(f"✅ `{key}` = `{am[key]}`", ephemeral=True)


@config_group.command(name="spam_action", description="連投した人への処置(本人にだけ適用)")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.choices(action=[
    app_commands.Choice(name="auto (隔離ロールがあれば隔離、なければ低速)", value="auto"),
    app_commands.Choice(name="role (隔離ロール)", value="role"),
    app_commands.Choice(name="slow (本人だけ低速モード)", value="slow"),
    app_commands.Choice(name="timeout (従来のタイムアウト)", value="timeout"),
])
async def cfg_spam_action(interaction: discord.Interaction, action: app_commands.Choice[str]):
    store.get(interaction.guild.id)["automod"]["spam_action"] = action.value
    store.save()
    await interaction.response.send_message(f"✅ 連投時の処置: `{action.value}`", ephemeral=True)


@config_group.command(name="isolate_role", description="連投者に付ける隔離ロールを設定(create=Trueで自動作成)")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_isolate_role(interaction: discord.Interaction, role: Optional[discord.Role] = None, create: bool = False):
    g = interaction.guild
    am = store.get(g.id)["automod"]
    if create:
        await interaction.response.defer(ephemeral=True)
        try:
            role = await g.create_role(name="隔離", reason="AZQ BOT 隔離ロール")
        except discord.HTTPException as e:
            return await interaction.followup.send("ロール作成に失敗しました。",ephemeral=True)
        ow = discord.PermissionOverwrite(send_messages=False, add_reactions=False, speak=False, create_public_threads=False,
                                         create_private_threads=False, send_messages_in_threads=False)
        n = 0
        for ch in g.channels:
            try:
                await ch.set_permissions(role, overwrite=ow, reason="AZQ BOT 隔離ロール設定")
                n += 1
            except discord.HTTPException:
                pass
        am["isolate_role"] = role.id
        store.save()
        return await interaction.followup.send(f"✅ {role.mention} を作成し、{n}個のチャンネルで発言不可にしました。\n"
                                               "⚠️ BOTのロールを隔離ロールより上に置いてください。", ephemeral=True)
    if role and not _safe_auto(g, role, interaction.user):
        return await _eph(interaction, "隔離用に使えないロールです。")
    am["isolate_role"] = role.id if role else None
    store.save()
    await interaction.response.send_message(f"✅ 隔離ロール: {role.mention if role else '解除'}\n(BOTのロールがこれより上にある必要があります)",
                                            ephemeral=True, allowed_mentions=discord.AllowedMentions.none())


@config_group.command(name="ngword", description="NGワードの追加/削除/一覧")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.choices(action=[
    app_commands.Choice(name="add", value="add"),
    app_commands.Choice(name="remove", value="remove"),
    app_commands.Choice(name="list", value="list"),
])
async def cfg_ngword(interaction: discord.Interaction, action: app_commands.Choice[str], word: Optional[str] = None):
    words = store.get(interaction.guild.id)["automod"]["ng_words"]
    if action.value == "list":
        return await interaction.response.send_message("NGワード: " + (", ".join(f"||{w}||" for w in words) or "なし"), ephemeral=True)
    if not word:
        return await interaction.response.send_message("❌ word を指定してください。", ephemeral=True)
    if action.value == "add" and word not in words:
        words.append(word)
    elif action.value == "remove" and word in words:
        words.remove(word)
    store.save()
    await interaction.response.send_message(f"✅ {action.value}: ||{word}||", ephemeral=True)


@config_group.command(name="warn_limit", description="警告の上限回数と、到達時の自動タイムアウト時間を設定")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_warn_limit(interaction: discord.Interaction, limit: app_commands.Range[int, 1, 20],
                         timeout_minutes: Optional[app_commands.Range[int, 1, 40320]] = None):
    cfg = store.get(interaction.guild.id)
    cfg["warn_limit"] = limit
    if timeout_minutes:
        cfg["warn_timeout_minutes"] = timeout_minutes
    store.save()
    await interaction.response.send_message(f"✅ 警告 {limit}回 → {cfg['warn_timeout_minutes']}分タイムアウト", ephemeral=True)


@config_group.command(name="automod_ignore", description="荒らし対策の除外チャンネル/ロールを追加・削除・一覧")
@app_commands.checks.has_permissions(administrator=True)
@app_commands.choices(action=[
    app_commands.Choice(name="add", value="add"),
    app_commands.Choice(name="remove", value="remove"),
    app_commands.Choice(name="list", value="list"),
])
async def cfg_automod_ignore(interaction: discord.Interaction, action: app_commands.Choice[str],
                             channel: Optional[discord.TextChannel] = None, role: Optional[discord.Role] = None):
    am = store.get(interaction.guild.id)["automod"]
    if action.value == "list":
        chs = " ".join(f"<#{i}>" for i in am["ignore_channels"]) or "なし"
        rls = " ".join(f"<@&{i}>" for i in am["ignore_roles"]) or "なし"
        return await interaction.response.send_message(f"除外チャンネル: {chs}\n除外ロール: {rls}", ephemeral=True,
                                                       allowed_mentions=discord.AllowedMentions.none())
    if not channel and not role:
        return await interaction.response.send_message("❌ channel か role を指定してください。", ephemeral=True)
    for target, lst in ((channel, am["ignore_channels"]), (role, am["ignore_roles"])):
        if not target:
            continue
        if action.value == "add" and target.id not in lst:
            lst.append(target.id)
        elif action.value == "remove" and target.id in lst:
            lst.remove(target.id)
    store.save()
    await interaction.response.send_message(f"✅ {action.value}: {(channel or role).mention}", ephemeral=True,
                                            allowed_mentions=discord.AllowedMentions.none())


@config_group.command(name="show", description="現在の設定を表示します")
@app_commands.checks.has_permissions(administrator=True)
async def cfg_show(interaction: discord.Interaction):
    c = store.get(interaction.guild.id)
    am = c["automod"]
    ch = lambda i: f"<#{i}>" if i else "未設定"
    e = make_embed("⚙️ AZQ BOT 設定")
    e.add_field(name="ログ", value=ch(c["log_channel"]))
    e.add_field(name="ウェルカム", value=ch(c["welcome"]["channel"]))
    e.add_field(name="自動ロール", value=f"<@&{c['autorole']}>" if c["autorole"] else "未設定")
    e.add_field(name="過疎アラート", value=f"{'ON' if c['kaso']['enabled'] else 'OFF'} ({c['kaso']['threshold']}件未満) {ch(c['kaso']['channel'])}")
    e.add_field(name="警告上限", value=f"{c['warn_limit']}回 → {c['warn_timeout_minutes']}分タイムアウト")
    vf = c["verify"]
    e.add_field(name="認証", value=(f"ON ({VERIFY_MODES[vf['mode']]}) <@&{vf['role']}>" if verify_active(c) else "OFF") + "  詳細: `/verify status`")
    tk = c["ticket"]
    e.add_field(name="チケット", value=(f"ON (開いている: {len(tk['open'])}件)" if tk["enabled"] else "OFF") + "  詳細: `/ticketconfig status`")
    e.add_field(
        name="AutoMod",
        value="\n".join(f"`{k}`: {v}" for k, v in am.items() if k not in ("ng_words", "ignore_channels", "ignore_roles"))
        + f"\n`ng_words`: {len(am['ng_words'])}件 / 除外ch: {len(am['ignore_channels'])} / 除外ロール: {len(am['ignore_roles'])}",
        inline=False,
    )
    await interaction.response.send_message(embed=e, ephemeral=True)




if __name__ == "__main__":
    if not TOKEN or TOKEN == "YOUR-TOKEN":
        raise SystemExit("トークンが設定されていません。環境変数 DISCORD_TOKEN(または bot.py 上部の TOKEN)にBOTトークンを設定してください。")

    async def _serve():
        async with bot:
            loop = asyncio.get_running_loop()
            runner = asyncio.create_task(bot.start(TOKEN))
            try:
                loop.add_signal_handler(signal.SIGTERM, runner.cancel)
            except (NotImplementedError, RuntimeError):
                pass
            try:
                await runner
            except asyncio.CancelledError:
                pass
    try:
        asyncio.run(_serve())
    except KeyboardInterrupt:
        pass
