"""JudgeDesk, served by Rodeo Control.

JudgeDesk is a LAN judging app: judges score on their phones, six viewer
seats (secretary, production 1/2, announcer 1/2, timers) watch every
judge's marks live, and an admin seat (PIN) runs the event. Its browser
app lives in judgedesk/public/ and its per-event setups in
judgedesk/configs/; this module is its server, ported from the original
Node.js server (server/index.js, JudgeDesk 10.2) message for message, so
the browser app runs unchanged -- no Node.js needed at events.

Standalone mode ("Start JudgeDesk" on the start screen) behaves exactly
like the original: its own event setup wizard, rides numbered 1, 2, 3...,
its own ride history and past-events archive (judgedesk_data/
event-history.json), and nothing is written to Rodeo Control's data.

All state lives in memory behind one lock; every connection runs in its
own thread (flask-sock), and messages are sent to a connection under that
connection's own lock.
"""
import json
import os
import secrets
import threading
import time

from flask import abort, redirect, send_from_directory

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
JD_DIR = os.path.join(BASE_DIR, "judgedesk")
PUBLIC_DIR = os.path.join(JD_DIR, "public")
CONFIGS_DIR = os.path.join(JD_DIR, "configs")
DATA_DIR = os.path.join(BASE_DIR, "judgedesk_data")
HISTORY_FILE = os.path.join(DATA_DIR, "event-history.json")
MAX_PAST_EVENTS = 200

DEFAULT_ADMIN_PIN = "1234"

# Six viewer-only seats; all behave identically (same display screen, same
# permissions) -- each crew member just gets their own seat.
DISPLAY_ROLES = ["secretary", "production1", "production2", "announcer1", "announcer2", "timers"]
VALID_ROLES = ["judge1", "judge2", "judge3", "judge4", *DISPLAY_ROLES, "admin"]

DEFAULT_EVENT_ID = "bull-riding"


def now_ms():
    return int(time.time() * 1000)


def _load_configs():
    configs = {}
    for name in sorted(os.listdir(CONFIGS_DIR)):
        if name.endswith(".json"):
            with open(os.path.join(CONFIGS_DIR, name), encoding="utf-8") as f:
                cfg = json.load(f)
            configs[cfg["id"]] = cfg
    return configs


class Conn:
    """One browser connection (one device / tab)."""
    def __init__(self, ws):
        self.ws = ws
        self.role = None
        self.device_name = None
        self.last_pong = now_ms()
        self.admin_authed = False
        self.send_lock = threading.Lock()
        self.closed = False

    def send(self, msg):
        if self.closed:
            return
        try:
            with self.send_lock:
                self.ws.send(json.dumps(msg))
        except Exception:
            self.closed = True

    def close(self):
        self.closed = True
        try:
            self.ws.close()
        except Exception:
            pass


class JudgeDesk:
    def __init__(self, get_admin_pin=None):
        self.configs = _load_configs()
        self.get_admin_pin = get_admin_pin or (lambda: DEFAULT_ADMIN_PIN)
        self.lock = threading.RLock()
        self.state = {
            "mode": "2-judge",            # '2-judge' | '4-judge'
            "eventId": DEFAULT_EVENT_ID if DEFAULT_EVENT_ID in self.configs else next(iter(self.configs)),
            "eventStarted": False,        # has Admin picked an event this session
            "riderCount": None,
            "scoreMode": None,            # 'split' | 'total', set per event
            "currentRun": None,           # {runId, runNumber}
            "runSeq": 0,
            "submissions": {},            # runId -> {role: {submissionId, payload, timestamp}}
            "rideHistory": [],
            "pastEvents": [],
            "eventMeta": None,
        }
        self.seen_submission_ids = set()
        self.connections = {}             # role -> Conn
        self.clients = set()              # every open Conn
        self.admin_only = set()           # admin-overlay devices with no role
        self._load_history_file()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    # ---------------------------------------------------------------- helpers
    def active_judge_roles(self):
        return ["judge1", "judge2", "judge3", "judge4"] if self.state["mode"] == "4-judge" else ["judge1", "judge2"]

    def active_roles_for_mode(self):
        return [*self.active_judge_roles(), *DISPLAY_ROLES, "admin"]

    def build_roster(self):
        roster = {}
        active = self.active_roles_for_mode()
        for role in VALID_ROLES:
            c = self.connections.get(role)
            roster[role] = {
                "connected": bool(c and not c.closed),
                "deviceName": c.device_name if c else None,
                "lastSeenMs": (now_ms() - c.last_pong) if c else None,
                "active": role in active,
            }
        return roster

    def broadcast(self, msg, except_role=None):
        for role, c in list(self.connections.items()):
            if role == except_role:
                continue
            c.send(msg)
        for c in list(self.admin_only):
            c.send(msg)

    def roster_message(self):
        return {"type": "roster", "roster": self.build_roster(), "mode": self.state["mode"],
                "eventId": self.state["eventId"]}

    def broadcast_roster(self):
        # Every open connection, including devices still on the seat screen:
        # that screen uses the judge mode to hide JUDGE 3 / JUDGE 4 in
        # 2-judge mode.
        msg = self.roster_message()
        for c in list(self.clients):
            c.send(msg)

    def event_config_msg(self):
        s = self.state
        return {"type": "event:config", "config": self.configs.get(s["eventId"]), "eventStarted": s["eventStarted"],
                "riderCount": s["riderCount"], "scoreMode": s["scoreMode"]}

    def broadcast_event_config(self):
        self.broadcast(self.event_config_msg())

    def broadcast_current_run(self):
        self.broadcast({"type": "run:current", "run": self.state["currentRun"]})

    # Ride history carries every judge's full scores, so only viewer seats
    # and admin devices get it -- judging stays blind.
    def can_see_ride_history(self, c):
        return c.role in DISPLAY_ROLES or c.admin_authed or c in self.admin_only

    def broadcast_ride_history(self):
        msg = {"type": "ride:history", "history": self.state["rideHistory"]}
        for c in list(self.clients):
            if self.can_see_ride_history(c):
                c.send(msg)

    def finalize_current_run_into_history(self):
        run = self.state["currentRun"]
        if not run:
            return
        entry = self.build_history_entry(run)
        if not entry:
            return
        self.state["rideHistory"].append(entry)
        self._save_history_file()

    def build_history_entry(self, run):
        s = self.state
        cfg = self.configs.get(s["eventId"])
        if not cfg:
            return None
        subs = s["submissions"].get(run["runId"], {})
        event_mode = (s["eventMeta"] or {}).get("mode") or s["mode"]
        judge_roles = ["judge1", "judge2", "judge3", "judge4"] if event_mode == "4-judge" else ["judge1", "judge2"]
        judges = {r: subs[r]["payload"] for r in judge_roles if r in subs}

        # RE-RIDE (scoreVisibleOverrides) doesn't block the official score;
        # rerideBy records who flagged it. Other overrides replace the
        # number; on those, stockOfficial is the combined stock marks once
        # every judge has one.
        ov = cfg.get("overrides") or {}
        visible = cfg.get("scoreVisibleOverrides") or []

        def is_blocking(j):
            return bool(j.get("officialResult")) and any(f in ov and f not in visible for f in (j.get("flags") or []))

        official = official_result = stock_official = None
        reride_by = [r for r in judge_roles if r in judges and not is_blocking(judges[r])
                     and any(f in visible for f in (judges[r].get("flags") or []))]
        all_in = all(r in judges for r in judge_roles)
        disqualifying = next((j for j in judges.values() if is_blocking(j)), None)
        if disqualifying:
            official_result = disqualifying.get("officialResult")
            if cfg.get("category") == "roughstock" and all_in and all(judges[r].get("stockScore") is not None
                                                                      for r in judge_roles):
                stock_sum = sum(judges[r]["stockScore"] for r in judge_roles)
                stock_official = stock_sum / 2 if event_mode == "4-judge" else stock_sum
        elif cfg.get("category") == "roughstock" and all_in:
            total = sum((judges[r].get("total") or 0) for r in judge_roles)
            official = total / 2 if event_mode == "4-judge" else total
        # Timed events: no cross-judge aggregation here (per-judge calls are
        # all recorded).
        return {
            "runId": run["runId"], "runNumber": run["runNumber"], "eventId": s["eventId"],
            "eventLabel": cfg.get("label"), "category": cfg.get("category"), "mode": event_mode,
            "judges": judges, "official": official, "officialResult": official_result,
            "stockOfficial": stock_official, "rerideBy": reride_by,
            "scoreVisibleOverrides": visible, "stockOnlyOverrides": cfg.get("stockOnlyOverrides") or [],
        }

    # ---------------------------------------------------------------- past events archive
    def current_event_meta(self):
        s = self.state
        if s["eventMeta"]:
            return dict(s["eventMeta"])
        cfg = self.configs.get(s["eventId"], {})
        return {"id": secrets.token_hex(4), "eventId": s["eventId"], "eventLabel": cfg.get("label", s["eventId"]),
                "category": cfg.get("category"), "mode": s["mode"], "scoreMode": s["scoreMode"], "startedAt": None}

    def _save_history_file(self):
        s = self.state
        try:
            os.makedirs(DATA_DIR, exist_ok=True)
            data = {
                "version": 1,
                "pastEvents": s["pastEvents"],
                "current": ({**self.current_event_meta(), "rides": s["rideHistory"]}
                            if s["eventStarted"] and s["rideHistory"] else None),
            }
            tmp = HISTORY_FILE + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=1)
            os.replace(tmp, HISTORY_FILE)
        except Exception as e:
            print(f"[JudgeDesk] Could not save event history: {e}")

    def _load_history_file(self):
        try:
            if not os.path.exists(HISTORY_FILE):
                return
            with open(HISTORY_FILE, encoding="utf-8") as f:
                data = json.load(f)
            self.state["pastEvents"] = data.get("pastEvents") if isinstance(data.get("pastEvents"), list) else []
            cur = data.get("current")
            if cur and isinstance(cur.get("rides"), list) and cur["rides"]:
                # The server stopped mid-event -- that event can't be resumed, so file it.
                self.state["pastEvents"].append({**cur, "endedAt": cur.get("endedAt"), "interrupted": True})
            self._save_history_file()
        except Exception as e:
            print(f"[JudgeDesk] Could not load event history (starting fresh): {e}")

    def archive_current_event(self):
        s = self.state
        if not s["eventStarted"]:
            return
        if s["currentRun"]:
            subs = s["submissions"].get(s["currentRun"]["runId"], {})
            logged = any(e["runNumber"] == s["currentRun"]["runNumber"] for e in s["rideHistory"])
            if subs and not logged:
                self.finalize_current_run_into_history()
        if s["rideHistory"]:
            s["pastEvents"].append({**self.current_event_meta(), "endedAt": now_ms(), "rides": s["rideHistory"]})
            if len(s["pastEvents"]) > MAX_PAST_EVENTS:
                del s["pastEvents"][:len(s["pastEvents"]) - MAX_PAST_EVENTS]
        s["rideHistory"] = []
        self._save_history_file()

    def can_see_archive(self, c):
        return c.admin_authed or c in self.admin_only

    def archive_message(self):
        return {"type": "events:archive", "events": self.state["pastEvents"]}

    def broadcast_archive(self):
        msg = self.archive_message()
        for c in list(self.clients):
            if self.can_see_archive(c):
                c.send(msg)

    # ---------------------------------------------------------------- connections
    def _heartbeat(self):
        """Every 5s: drop connections silent for 15s (clients ping every few
        seconds), then send everyone the roster."""
        while True:
            time.sleep(5)
            with self.lock:
                for c in list(self.clients):
                    if now_ms() - c.last_pong > 15000:
                        c.close()
                self.broadcast_roster()

    def serve(self, ws):
        """Runs for the life of one WebSocket connection."""
        c = Conn(ws)
        with self.lock:
            self.clients.add(c)
            c.send(self.roster_message())
        try:
            while not c.closed:
                raw = ws.receive(timeout=20)
                if raw is None:
                    continue
                c.last_pong = now_ms()
                try:
                    msg = json.loads(raw)
                except (TypeError, ValueError):
                    c.send({"type": "error", "message": "Malformed message"})
                    continue
                with self.lock:
                    self.handle_message(c, msg)
        except Exception:
            pass
        finally:
            with self.lock:
                c.closed = True
                # Only unregister the role if THIS connection still holds it:
                # a phone that reconnected on a fresh socket must keep its seat.
                if c.role and self.connections.get(c.role) is c:
                    del self.connections[c.role]
                    self.broadcast_roster()
                self.admin_only.discard(c)
                self.clients.discard(c)

    # ---------------------------------------------------------------- messages
    def handle_message(self, c, msg):
        s = self.state
        kind = msg.get("type")

        if kind == "hello":
            role = msg.get("role")
            if role not in VALID_ROLES:
                c.send({"type": "error", "message": "Unknown role"})
                return
            # One device per seat: the one already there is told and
            # disconnected (it then offers "tap to use this screen" rather
            # than grabbing the seat straight back).
            existing = self.connections.get(role)
            if existing and existing is not c:
                existing.send({"type": "role:taken", "role": role})
                existing.close()
            self.connections[role] = c
            c.role = role
            c.device_name = msg.get("deviceName") or role
            c.last_pong = now_ms()
            self.admin_only.discard(c)

            c.send({"type": "welcome", "role": role, "mode": s["mode"], "eventId": s["eventId"]})
            c.send(self.event_config_msg())
            c.send({"type": "run:current", "run": s["currentRun"]})
            # Replay this ride's submissions to a viewer seat joining late.
            if role in DISPLAY_ROLES and s["currentRun"]:
                run_id = s["currentRun"]["runId"]
                for r, entry in s["submissions"].get(run_id, {}).items():
                    c.send({"type": "submission:update", "runId": run_id, "role": r,
                            "payload": entry["payload"], "timestamp": entry["timestamp"]})
            # ...and the masked "submitted" status to a judge reconnecting mid-ride.
            if role.startswith("judge") and s["currentRun"]:
                run_id = s["currentRun"]["runId"]
                for r in s["submissions"].get(run_id, {}):
                    if r != role:
                        c.send({"type": "submission:status", "runId": run_id, "role": r, "submitted": True})
            if self.can_see_ride_history(c):
                c.send({"type": "ride:history", "history": s["rideHistory"]})
            self.broadcast_roster()

        elif kind == "admin:auth":
            ok = str(msg.get("pin", "")) == str(self.get_admin_pin())
            if ok:
                c.admin_authed = True
            c.send({"type": "admin:auth:result", "ok": ok})

        elif kind == "admin:setMode":
            if msg.get("mode") in ("2-judge", "4-judge"):
                s["mode"] = msg["mode"]
                self.broadcast_roster()

        elif kind == "admin:setEvent":
            if msg.get("eventId") in self.configs:
                self.archive_current_event()
                cfg = self.configs[msg["eventId"]]
                s.update(eventId=msg["eventId"], eventStarted=True, riderCount=None, scoreMode=None,
                         currentRun=None, runSeq=0, rideHistory=[])
                s["eventMeta"] = {"id": secrets.token_hex(4), "eventId": s["eventId"], "eventLabel": cfg.get("label"),
                                  "category": cfg.get("category"), "mode": s["mode"], "scoreMode": None,
                                  "startedAt": now_ms()}
                self.broadcast_archive()
                self.broadcast_roster()
                self.broadcast_event_config()
                self.broadcast_current_run()
                self.broadcast_ride_history()

        elif kind == "admin:setRiderCount":
            try:
                n = float(msg.get("count"))
            except (TypeError, ValueError):
                return
            if n >= 1:
                s["riderCount"] = int(n)
                self.broadcast_event_config()

        elif kind == "admin:setScoreMode":
            if msg.get("mode") in ("split", "total"):
                s["scoreMode"] = msg["mode"]
                if s["eventMeta"]:
                    s["eventMeta"]["scoreMode"] = msg["mode"]
                self.broadcast_event_config()

        elif kind == "admin:endEvent":
            self.archive_current_event()
            self.broadcast_archive()
            s.update(eventStarted=False, riderCount=None, scoreMode=None, currentRun=None, runSeq=0, rideHistory=[])
            self.broadcast_event_config()
            self.broadcast_current_run()
            self.broadcast_ride_history()

        elif kind == "admin:testConnection":
            self.broadcast({"type": "admin:testPing", "ts": now_ms()})
            c.send({"type": "roster", "roster": self.build_roster(), "mode": s["mode"], "eventId": s["eventId"]})
            # Opening the Admin overlay always resyncs this device with the live event.
            c.send(self.event_config_msg())
            c.send({"type": "run:current", "run": s["currentRun"]})
            c.admin_authed = True
            c.send({"type": "ride:history", "history": s["rideHistory"]})
            c.send(self.archive_message())
            if s["currentRun"]:
                run_id = s["currentRun"]["runId"]
                for r in s["submissions"].get(run_id, {}):
                    c.send({"type": "submission:status", "runId": run_id, "role": r, "submitted": True})
            # A device with no seat gets live updates from now on.
            if not c.role:
                self.admin_only.add(c)

        elif kind == "admin:networkTest":
            self.start_network_test(c)

        elif kind == "net:test:reply":
            self.network_test_reply(c, msg.get("testId"))

        elif kind == "run:set":
            # Admin advanced: log the ride that's ending, then start the next.
            self.finalize_current_run_into_history()
            run_id = secrets.token_hex(4)
            s["runSeq"] += 1
            s["currentRun"] = {"runId": run_id, "runNumber": s["runSeq"]}
            s["submissions"][run_id] = {}
            self.broadcast_current_run()
            self.broadcast_ride_history()

        elif kind == "ping":
            c.last_pong = now_ms()
            c.send({"type": "pong", "ts": now_ms()})

        elif kind == "submit":
            self.handle_submit(msg, c)

        elif kind == "score:editing":
            # "Entering score..." indicator -- status only, never score data.
            self.broadcast({"type": "score:editing", "runId": msg.get("runId"), "role": msg.get("role")},
                           except_role=msg.get("role"))

        elif kind == "resync":
            for item in msg.get("items") or []:
                self.handle_submit(item, c)

        else:
            c.send({"type": "error", "message": f"Unknown message type: {kind}"})

    # ---------------------------------------------------------------- network test
    # Admin's TEST NETWORK: every device with a seat gets a test message and
    # answers straight away; each answer's round trip is reported to the
    # Admin device as it arrives (net:test:update), and after 3 seconds the
    # final list goes out (net:test:result) -- seats that never answered are
    # left out, which Admin shows as "no reply".
    NETWORK_TEST_SECONDS = 3

    def start_network_test(self, admin_conn):
        test_id = secrets.token_hex(4)
        sent = {}
        for role, conn in list(self.connections.items()):
            sent[conn] = (role, time.monotonic())
            conn.send({"type": "net:test", "testId": test_id})
        self.network_test = {"testId": test_id, "admin": admin_conn, "sent": sent, "results": {}}
        if not sent:
            admin_conn.send({"type": "net:test:result", "testId": test_id, "results": {}})
            return

        def finish():
            with self.lock:
                t = getattr(self, "network_test", None)
                if t and t["testId"] == test_id:
                    t["admin"].send({"type": "net:test:result", "testId": test_id, "results": t["results"]})
        threading.Timer(self.NETWORK_TEST_SECONDS, finish).start()

    def network_test_reply(self, conn, test_id):
        t = getattr(self, "network_test", None)
        if not t or t["testId"] != test_id or conn not in t["sent"]:
            return
        role, started = t["sent"][conn]
        ms = max(1, round((time.monotonic() - started) * 1000))
        t["results"][role] = ms
        t["admin"].send({"type": "net:test:update", "testId": test_id, "results": {role: ms}})

    def handle_submit(self, m, c):
        s = self.state
        run_id, role = m.get("runId"), m.get("role")
        submission_id, payload, timestamp = m.get("submissionId"), m.get("payload"), m.get("timestamp")

        def ack():
            # The ack goes back on the connection the submission arrived on.
            (c or self.connections.get(role)).send({"type": "submission:ack", "submissionId": submission_id,
                                                     "runId": run_id})

        if not submission_id or submission_id in self.seen_submission_ids:
            ack()  # duplicate: ack, don't rebroadcast
            return
        self.seen_submission_ids.add(submission_id)
        subs = s["submissions"].setdefault(run_id, {})
        # A retried older submission never overwrites a newer one from the same judge.
        existing = subs.get(role)
        if (existing and isinstance(existing.get("timestamp"), (int, float)) and isinstance(timestamp, (int, float))
                and existing["timestamp"] > timestamp):
            ack()
            return
        subs[role] = {"submissionId": submission_id, "payload": payload, "timestamp": timestamp}
        ack()

        # A retried submission for a ride that's already over lands in that
        # ride's history entry, not on the live screens.
        if not s["currentRun"] or s["currentRun"]["runId"] != run_id:
            for i, e in enumerate(s["rideHistory"]):
                if e["runId"] == run_id:
                    rebuilt = self.build_history_entry({"runId": run_id, "runNumber": e["runNumber"]})
                    if rebuilt:
                        s["rideHistory"][i] = rebuilt
                        self._save_history_file()
                        self.broadcast_ride_history()
                    break
            return

        # Full data to every viewer seat; masked status to everyone else.
        for display_role in DISPLAY_ROLES:
            dc = self.connections.get(display_role)
            if dc:
                dc.send({"type": "submission:update", "runId": run_id, "role": role, "payload": payload,
                         "timestamp": timestamp})
        self.broadcast({"type": "submission:status", "runId": run_id, "role": role, "submitted": True},
                       except_role=role)


def register(app, sock, get_admin_pin=None):
    """Adds JudgeDesk to a Flask app: the browser app at /judgedesk/ and its
    WebSocket at /ws (the path the browser app connects to). Returns the
    JudgeDesk instance."""
    desk = JudgeDesk(get_admin_pin)

    @app.route("/judgedesk")
    def judgedesk_root():
        return redirect("/judgedesk/")

    @app.route("/judgedesk/", defaults={"path": "index.html"})
    @app.route("/judgedesk/<path:path>")
    def judgedesk_static(path):
        full = os.path.realpath(os.path.join(PUBLIC_DIR, path))
        if not full.startswith(os.path.realpath(PUBLIC_DIR) + os.sep) or not os.path.isfile(full):
            abort(404)
        response = send_from_directory(PUBLIC_DIR, path)
        response.headers["Cache-Control"] = "no-cache"
        return response

    @sock.route("/ws")
    def judgedesk_ws(ws):
        desk.serve(ws)

    return desk
