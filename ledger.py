"""YSQL is the authoritative store for finalist state and immutable evidence."""
import hashlib
import json
import os
from contextlib import contextmanager
from datetime import datetime, timezone

import psycopg

DEFAULT_DSN = "host=127.0.0.1 port=15433 dbname=yugabyte user=yugabyte connect_timeout=5"

class ExpiredReceipt(ValueError):
    pass

def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))

def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()

class Ledger:
    def __init__(self, namespace, *, read_only=False):
        self.namespace = namespace
        self.read_only = read_only
        self.dsn = os.getenv("RELAY_YSQL_DSN", DEFAULT_DSN)
        with self.tx() as c:
            self.version = c.execute("SELECT version()").fetchone()[0]
            if "-YB-" not in self.version:
                raise ValueError("Relay audit requires YugabyteDB YSQL")
            if self.read_only:
                return
            c.execute("""CREATE TABLE IF NOT EXISTS relay_final_state (
                space text, tenant text, room text, serial bigint NOT NULL, body text NOT NULL,
                PRIMARY KEY ((space,tenant,room)))""")
            c.execute("""CREATE TABLE IF NOT EXISTS relay_final_receipt (
                space text, tenant text, event text, body text NOT NULL, sha256 text NOT NULL,
                written_at timestamptz NOT NULL DEFAULT clock_timestamp(),
                PRIMARY KEY ((space,tenant,event)))""")
            c.execute("""CREATE TABLE IF NOT EXISTS relay_final_turn (
                space text, tenant text, room text, event text, args text NOT NULL,
                PRIMARY KEY ((space,tenant,room),event))""")

    @contextmanager
    def tx(self):
        # One connection per transaction. No ambient transaction is shared by worker threads.
        with psycopg.connect(self.dsn) as c:
            if self.read_only:
                c.execute("SET TRANSACTION READ ONLY")
            yield c

    def state(self, tenant, room):
        with self.tx() as c:
            row = c.execute("SELECT serial,body FROM relay_final_state WHERE space=%s AND tenant=%s AND room=%s",
                            (self.namespace,tenant,room)).fetchone()
        return (row[0], json.loads(row[1])) if row else (0,None)

    def commit(self,tenant,room,serial,state,events=(),turn=None):
        key = (self.namespace,tenant,room)
        with self.tx() as c:
            if serial:
                cur=c.execute("""UPDATE relay_final_state SET serial=serial+1,body=%s
                     WHERE space=%s AND tenant=%s AND room=%s AND serial=%s""",
                              (canonical(state),*key,serial))
            else:
                cur=c.execute("""INSERT INTO relay_final_state(space,tenant,room,serial,body)
                     VALUES (%s,%s,%s,1,%s) ON CONFLICT DO NOTHING""",(*key,canonical(state)))
            if cur.rowcount!=1:
                raise RuntimeError("Concurrent workspace update. Refresh and retry.")
            for event in events:
                body=canonical({**event,"tenant":tenant,"room":room,"datapack":state["pack"]})
                receipt_key=(self.namespace,tenant,event["event"])
                stamp=c.execute("""INSERT INTO relay_final_receipt(space,tenant,event,body,sha256)
                     VALUES (%s,%s,%s,%s,'') RETURNING written_at""",(*receipt_key,body)).fetchone()[0]
                if event.get("route")=="reuse" and stamp>=datetime.fromisoformat(event["expires_at"]):
                    raise ExpiredReceipt("Memory expired at the database write. Resolve again.")
                body=canonical({**json.loads(body),"written_at":stamp.astimezone(timezone.utc).isoformat()})
                c.execute("""UPDATE relay_final_receipt SET body=%s,sha256=%s
                     WHERE space=%s AND tenant=%s AND event=%s""",(body,digest(body),*receipt_key))
            if turn:
                c.execute("INSERT INTO relay_final_turn(space,tenant,room,event,args) VALUES (%s,%s,%s,%s,%s)",
                          (*key,turn["seed"],canonical(turn)))

    def pending(self,tenant,room):
        with self.tx() as c:
            rows=c.execute("SELECT args FROM relay_final_turn WHERE space=%s AND tenant=%s AND room=%s",
                           (self.namespace,tenant,room)).fetchall()
        return [json.loads(r[0]) for r in rows]

    def desk_view(self,tenant):
        # The queue can change without a new policy revision. Read both in one snapshot.
        with self.tx() as c:
            row=c.execute("""SELECT serial,body,ARRAY(
                SELECT event FROM relay_final_turn WHERE space=%s AND tenant=%s AND room='desk' ORDER BY event)
                FROM relay_final_state WHERE space=%s AND tenant=%s AND room='desk'""",
                (self.namespace,tenant,self.namespace,tenant)).fetchone()
        return (row[0],json.loads(row[1]),row[2]) if row else (0,None,[])

    def turn_for_retry(self,tenant,room,event):
        with self.tx() as c:
            row=c.execute("""SELECT t.args FROM relay_final_receipt r LEFT JOIN relay_final_turn t
                ON t.space=r.space AND t.tenant=r.tenant AND t.event=r.event AND t.room=%s
                WHERE r.space=%s AND r.tenant=%s AND r.event=%s
                AND r.body::jsonb->>'room'=%s AND r.body::jsonb->>'kind'='decision'""",
                (room,self.namespace,tenant,event,room)).fetchone()
        if row is None:
            raise KeyError("No decision in this workspace")
        return json.loads(row[0]) if row[0] is not None else None

    def pending_rooms(self,tenant):
        with self.tx() as c:
            return [r[0] for r in c.execute("SELECT DISTINCT room FROM relay_final_turn WHERE space=%s AND tenant=%s",
                                            (self.namespace,tenant)).fetchall()]

    def delivered(self,tenant,room,event):
        with self.tx() as c:
            c.execute("DELETE FROM relay_final_turn WHERE space=%s AND tenant=%s AND room=%s AND event=%s",
                      (self.namespace,tenant,room,event))

    def receipt(self,tenant,event):
        with self.tx() as c:
            r=c.execute("""SELECT written_at,body,sha256 FROM relay_final_receipt
                           WHERE space=%s AND tenant=%s AND event=%s""",
                        (self.namespace,tenant,event)).fetchone()
        if not r:
            raise KeyError("No receipt in this tenant")
        return {"written_at":r[0].astimezone(timezone.utc).isoformat(),"canonical_json":r[1],"payload":json.loads(r[1]),
                "sha256":r[2],"verified":digest(r[1])==r[2] and json.loads(r[1])["written_at"]==r[0].astimezone(timezone.utc).isoformat(),"engine":"YugabyteDB YSQL",
                "field":"relay_final_receipt.written_at","database_version":self.version}

