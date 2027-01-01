"""The Telegram session stays in the monitor. The controller can only manage broadcast filters."""

import asyncio
import json
import os
import re
import secrets
import time
import unicodedata
from pathlib import Path

import dashboard
import journal
import tickets
from audit import Audit
from backtest import Study
from paper import OPTIONS, describe, policy, position_limit
from summary import PROFILES, publish


def clean(title):
    return " ".join(
        "".join(ch for ch in title if unicodedata.category(ch)[0] != "C").split()
    )[:72]


class Registry:
    def __init__(self, db, pipe, client, seed):
        self.db, self.pipe, self.client = db, pipe, client
        self.ticket = None
        self.audit = Audit()
        self.study = Study()
        db.execute(
            "CREATE TABLE IF NOT EXISTS consent(source TEXT PRIMARY KEY,enabled INTEGER NOT NULL)"
        )
        db.execute("""CREATE TABLE IF NOT EXISTS tracked(
          code INTEGER PRIMARY KEY, peer INTEGER UNIQUE NOT NULL, source TEXT UNIQUE NOT NULL,
          title TEXT NOT NULL, active INTEGER NOT NULL, since INTEGER NOT NULL)""")
        if not db.execute("SELECT 1 FROM tracked").fetchone():
            codes = list(PROFILES) + sorted(set(seed.values()) - set(PROFILES))
            db.execute("BEGIN")
            try:
                for peer, source in seed.items():
                    db.execute(
                        "INSERT INTO tracked VALUES(?,?,?,?,1,0)",
                        (codes.index(source) + 1, peer, source, source),
                    )
                db.commit()
            except Exception:
                db.rollback()
                raise
        self.reload()

    def reload(self):
        self.active = {
            peer: (source, since)
            for peer, source, since in self.db.execute(
                "SELECT peer,source,since FROM tracked WHERE active=1"
            )
        }

    async def joined(self):
        async for dialog in self.client.iter_dialogs():
            entity = dialog.entity
            if not getattr(entity, "broadcast", False) or getattr(
                entity, "left", False
            ):
                continue
            yield (
                dialog.id,
                clean(dialog.name or "Untitled"),
                getattr(entity, "username", None) or "",
            )

    async def handle(self, req):
        if req["owner"] != self.pipe.owner:
            return {"message": "Owner mismatch."}
        op = req["op"]
        arg = req.get("arg", "").strip()
        if op == "positions":
            current = position_limit(self.db)
            if not arg:
                return {"message": f"Open position limit · {current}", "limit": current}
            if not re.fullmatch(r"(?:[1-9]|10)", arg):
                return {"message": "Choose 1–10 simultaneous channel positions."}
            if current == int(arg):
                return {"message": f"Already set to {current}."}
            token = secrets.token_hex(16)
            self.ticket = (token, time.monotonic() + 180, None, "positions", int(arg))
            return {
                "message": f"Change the channel position limit from {current} to {arg}?\nEach new position uses up to 1/{arg} of paper equity. Existing allocations stay reserved until close. No forced exits.",
                "ticket": token,
            }
        if op in OPTIONS:
            cfg = policy(self.db)
            value = arg.lower()
            if not value:
                return {"message": describe(cfg), "settings": cfg}
            if value not in OPTIONS[op]:
                return {"message": f"Choose /{op} from " + ", ".join(OPTIONS[op])}
            if cfg[op] == value:
                return {"message": "Already selected · " + describe(cfg)}
            token = secrets.token_hex(16)
            self.ticket = (token, time.monotonic() + 180, None, op, value)
            cfg[op] = value
            warning = (
                "\n10× permits higher exposure. Risk sizing still applies. No liquidation model."
                if cfg["leverage"] == "10x"
                else ""
            )
            return {
                "message": "New channel paper trades only · " + describe(cfg) + warning,
                "ticket": token,
            }
        if op == "audit":
            return self.audit.take(**json.loads(arg))
        if op == "signal_blocked":
            return self.pipe.jobs.blocked(arg)
        if op == "signal":
            return self.pipe.jobs.claim(arg)
        if op == "confirm_signal":
            return self.pipe.jobs.confirm(arg)
        if op == "interpreted":
            return self.pipe.jobs.finish(**json.loads(arg))
        if op == "dashboard":
            return dashboard.panel(self.pipe, arg)
        if op == "signal_info":
            return {"message": tickets.trace(self.db, arg)}
        if op == "ack_notice" and arg.isdecimal():
            self.db.execute("UPDATE signal_events SET notify=0 WHERE id=?", (int(arg),))
            return {}
        if op == "signals":
            return tickets.page(self.db, arg)
        if op == "backtest":
            return {"message": self.study.start(self, arg)}
        if op == "notice":
            result = self.study.result
            self.study.result = None
            return {"notice": result} if result else journal.notice(self.db)
        if op in ("validate", "approve", "disable"):
            message, confirm = self.pipe.learning.command(op, arg)
            if not confirm:
                return {"message": message}
            token = secrets.token_hex(16)
            self.ticket = (token, time.monotonic() + 180, None, op, arg)
            return {"message": message, "ticket": token}
        if op == "apply":
            if not self.ticket or not secrets.compare_digest(self.ticket[0], arg):
                return {"message": "Channel change expired or already applied."}
            _, expiry, enable, peer, title = self.ticket
            self.ticket = None
            if time.monotonic() >= expiry:
                return {"message": "Preview expired."}
            if enable is None and peer == "positions":
                self.db.execute(
                    "UPDATE position_limit SET slots=? WHERE id=1", (title,)
                )
                publish(self.db, self.pipe.owner, list(self.pipe.leads.values()))
                return {"message": f"Saved · up to {title} channel paper positions."}
            if enable is None and peer in OPTIONS:
                cfg = policy(self.db)
                cfg[peer] = title
                self.db.execute(
                    "UPDATE paper_policy SET mode=?,leverage=?,protection=? WHERE id=1",
                    tuple(cfg.values()),
                )
                self.pipe.jobs.reviews.clear()
                for key in list(self.pipe.waiting):
                    self.pipe.stop_wait(key, "settings_changed")
                publish(self.db, self.pipe.owner, list(self.pipe.leads.values()))
                return {
                    "message": "Saved for new channel paper trades · " + describe(cfg)
                }
            if enable is None:
                message = self.pipe.learning.command(peer, title, True)[0]
                publish(self.db, self.pipe.owner, list(self.pipe.leads.values()))
                return {"message": message}
            return {"message": self.apply(enable, peer, title)}
        if op == "findchannel":
            matches = []
            needle = (
                re.sub(r"^(?:https?://)?t\.me/", "", arg, flags=re.I)
                .strip("/")
                .lstrip("@")
                .casefold()
            )
            codes = dict(
                self.db.execute("SELECT peer,code FROM tracked WHERE active=1")
            )
            async for peer, title, username in self.joined():
                if (
                    not needle
                    or needle in title.casefold()
                    or needle in username.casefold()
                    or needle == str(peer)
                ):
                    matches.append(
                        dict(
                            peer=str(peer),
                            title=title,
                            username=username,
                            code=codes.get(peer),
                        )
                    )
                    if len(matches) == 12:
                        break
            return {
                "matches": matches,
                "message": "Joined channels · choose one to review\n"
                + "\n".join(x["title"] for x in matches)
                if matches
                else "No joined channel matched. Join it in Telegram or try a shorter name.",
            }
        if op not in ("addchannel", "removechannel"):
            raise ValueError()
        enable = op == "addchannel"
        self.ticket = None
        ref = re.fullmatch(r"[cC]([1-9][0-9]{0,8})", arg)
        if ref:
            row = self.db.execute(
                "SELECT peer FROM tracked WHERE code=?", (int(ref[1]),)
            ).fetchone()
            if not row:
                return {"message": "Unknown code. See /channels."}
            arg = str(row[0])
        if enable:
            handle = re.fullmatch(
                r"(?:@|(?:https?://)?t\.me/)([A-Za-z0-9_]{4,32})/?", arg, re.I
            )
            if not (handle or re.fullmatch(r"-100[0-9]{5,14}", arg)):
                return {
                    "message": "Use /addchannel @username, a joined channel ID or a removed C code. Try /findchannel name."
                }
            async for peer, title, username in self.joined():
                if str(peer) == arg or (
                    handle and username.lower() == handle[1].lower()
                ):
                    break
            else:
                return {
                    "message": "No joined broadcast channel matched. Join in Telegram first, then use /findchannel name."
                }
            if peer in self.active:
                return {"message": "Already tracking this channel."}
        else:
            if not ref:
                return {"message": "Use /removechannel C1 with a code from /channels."}
            if int(arg) not in self.active:
                return {"message": "Already removed."}
            peer = int(arg)
        row = self.db.execute(
            "SELECT code,title,source FROM tracked WHERE peer=?", (peer,)
        ).fetchone()
        if not enable:
            title = row[1]
        code = f"C{row[0]}" if row else "new"
        mode = "Enable tracking and automatic PAPER entries for verified signals. No history scan"
        detail = (
            mode + ". Future posts only. Review and caption settings apply."
            if enable
            else "Stops monitoring including publisher exits. Price stops and targets continue. History stays."
        )
        token = secrets.token_hex(16)
        self.ticket = (token, time.monotonic() + 180, enable, peer, title)
        return {
            "message": f"{'Track' if enable else 'Remove'} {code} · {title} ({peer})?\n{detail}",
            "ticket": token,
        }

    def apply(self, enable, peer, title):
        row = self.db.execute(
            "SELECT code,source FROM tracked WHERE peer=?", (peer,)
        ).fetchone()
        since = int(time.time()) + 1
        if row:
            code, source = row
            self.db.execute(
                "UPDATE tracked SET active=?,since=?,title=? WHERE peer=?",
                (int(enable), since, title, peer),
            )
        else:
            code = self.db.execute("SELECT MAX(code) FROM tracked").fetchone()[0] + 1
            source = f"extra_{code}"
            self.db.execute(
                "INSERT INTO tracked VALUES(?,?,?,?,1,?)",
                (code, peer, source, title, since),
            )
        self.reload()
        self.study.cancel(source)
        self.pipe.jobs.expire(source)
        if self.pipe.learning:
            self.pipe.learning.reset(source, enable)
        if not enable:
            for key in list(self.pipe.waiting):
                if key[0] == source:
                    self.pipe.stop_wait(key, "channel_removed")
            self.pipe.leads = {
                key: v for key, v in self.pipe.leads.items() if key[0] != source
            }
        publish(self.db, self.pipe.owner, list(self.pipe.leads.values()))
        return f"C{code} · {title} {'tracked' if enable else 'removed'}. {len(self.active)} active. See /channels."

    async def serve(self, reader, writer):
        try:
            try:
                req = json.loads(await asyncio.wait_for(reader.readline(), 3))
                result = await asyncio.wait_for(self.handle(req), 25)
            except Exception as exc:
                print("Channel management error", type(exc).__name__, flush=True)
                result = {
                    "message": "Channel request unavailable. Check /channels before retrying."
                }
            writer.write(json.dumps(result, ensure_ascii=False).encode() + b"\n")
            await writer.drain()
        finally:
            writer.close()

    async def start(self):
        path = Path(os.environ["SPOTLAB_VIEW"]).with_name("channels.sock")
        if path.is_socket():
            path.unlink()
        server = await asyncio.start_unix_server(self.serve, path=path, limit=8192)
        path.chmod(0o660)
        return server
