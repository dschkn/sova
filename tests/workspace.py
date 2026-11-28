"""Integration test over HTTP with independent cookie jars and a disposable database."""
import http.cookiejar
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.request import build_opener, HTTPCookieProcessor, Request, ProxyHandler
from urllib.error import HTTPError
from uuid import uuid4
import socket

server=Path(__file__).resolve().parents[1]/"server/workspace.py"
def client():return build_opener(ProxyHandler({}), HTTPCookieProcessor(http.cookiejar.CookieJar()))
def call(agent,path,values=None):
    body=json.dumps(values).encode() if values is not None else None
    req=Request(base+path,body,{"Content-Type":"application/json"})
    with agent.open(req,timeout=15) as response:return json.load(response)
def op(agent,**data):return call(agent,"/op",dict(key=str(uuid4()),**data))
def denied(status,fn):
    try:fn()
    except HTTPError as error:assert error.code==status
    else:raise AssertionError("Access should have been rejected")

with tempfile.TemporaryDirectory() as folder:
    env={**os.environ,"SOVA_DB":folder+"/db"}
    token=subprocess.check_output([sys.executable,server,"--owner-invite"],env=env,text=True).strip()
    with socket.socket() as sock:sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    base=f"http://127.0.0.1:{port}"
    process=subprocess.Popen([sys.executable,server,"--local-http","--port",str(port)],env=env)
    try:
        for _ in range(60):
            try:
                with socket.create_connection(("127.0.0.1",port),.2):break
            except OSError:time.sleep(.1)
        a,b,c=client(),client(),client()
        call(a,"/join",dict(name="A",token=token));token=op(a,action="invite",role="member")["invite"]
        call(b,"/join",dict(name="B",token=token));denied(403,lambda:call(c,"/join",dict(name="C",token=token)))
        denied(401,lambda:call(c,"/state"))
        bid=call(b,"/state")["me"]["id"]
        task=dict(key=str(uuid4()),action="task",title="Sample",assignee=bid,stage="Review")
        call(a,"/op",task);call(a,"/op",task)
        state=call(b,"/state");assert len(state["alerts"])==len(state["tasks"])==1
        record=state["tasks"][0];record.update(action="task",stage="Done");op(b,**record)
        assert call(a,"/state")["tasks"][0]["stage"]=="Done"
        denied(409,lambda:op(b,**record))
        op(a,action="room",name="Private",people=[bid]);room=call(b,"/state")["rooms"][-1]["id"]
        op(b,action="message",room=room,body="Example")
        assert call(a,"/state")["messages"][0]["body"]=="Example"
        call(c,"/join",dict(name="C",token=op(a,action="invite",role="guest")["invite"]))
        assert not call(c,"/state")["messages"];denied(403,lambda:op(c,action="message",room=room,body="Example"))
        denied(403,lambda:call(c,f"/history?room={room}"))
        assert call(a,f"/history?room={room}&q=Example")[0]["body"]=="Example"
        op(a,action="comment",task=record["id"],body="@B example")
        op(b,action="check",task=record["id"],title="Check")
        check=call(a,"/state")["checks"][0]
        op(a,action="check-done",task=record["id"],id=check["id"],done=True)
        assert call(b,"/state")["checks"][0]["done"]==1
        op(b,action="file",room=room,name="example.txt",content="b2s=")
        attachment=call(a,"/state")["files"][0]["id"]
        assert a.open(base+f"/download/{attachment}").read()==b"ok"
        denied(403,lambda:call(c,f"/download/{attachment}"))
        op(b,action="mute",room=room,enabled=True)
        before=len(call(b,"/state")["alerts"]);op(a,action="message",room=room,body="Muted")
        assert len(call(b,"/state")["alerts"])==before
        denied(403,lambda:op(c,action="read-room",room=room,last=1))
        unread=next(r for r in call(a,"/state")["rooms"] if r["id"]==room)
        assert unread["unread"]==1
        last=call(a,f"/history?room={room}")[-1]["id"]
        op(a,action="read-room",room=room,last=last)
        assert next(r for r in call(a,"/state")["rooms"] if r["id"]==room)["unread"]==0
        unused=op(a,action="invite",role="guest")["invite"]
        invitation=call(a,"/state")["invites"][0]
        op(a,action="revoke-invite",id=invitation["id"])
        denied(403,lambda:call(client(),"/join",dict(name="D",token=unused)))
        op(a,action="board-create",name="Проект")
        board=call(a,"/state")["boards"][-1]["id"]
        denied(403,lambda:op(b,action="status-create",board=board,name="Проверка"))
        op(a,action="status-create",board=board,name="Проверка")
        op(a,action="task",board=board,stage="Проверка",title="Срок, один",due="2026-12-01")
        task=call(a,"/state")["tasks"][0]
        op(a,action="status-move",board=board,name="Проверка",delta=-1)
        denied(409,lambda:op(a,action="status-remove",board=board,name="Проверка"))
        op(a,action="status-remove",board=board,name="Проверка",target="Review")
        assert call(a,"/state")["tasks"][0]["stage"]=="Review"
        scoped=client()
        token=op(a,action="task-invite",task=task["id"])["invite"]
        call(scoped,"/join",dict(token=token,name="Scoped"))
        state=call(scoped,"/state")
        assert [t["id"] for t in state["tasks"]]==[task["id"]]
        assert not any(state[k] for k in ["rooms","messages","comments","checks","files"])
        denied(403,lambda:call(scoped,"/history?room=1"))
        denied(403,lambda:op(scoped,action="comment",task=record["id"],body="Example"))
        denied(403,lambda:call(scoped,f"/download/{attachment}"))
        with scoped.open(base+"/events",timeout=4) as events:
            initial=json.loads(events.readline().removeprefix(b"data: "))
            assert initial["tasks"]==state["tasks"] and not initial["rooms"]
            events.readline()
            op(a,action="comment",task=task["id"],body="Discussion")
            delta=json.loads(events.readline().removeprefix(b"data: "))
            assert delta["comments"][-1]["body"]=="Discussion" and "rooms" not in delta
        op(scoped,action="comment",task=task["id"],body="Example")
        feed=op(scoped,action="calendar-link")["calendar"]
        path=base+"/calendar/"+feed+".ics"
        exported=client().open(path).read().decode()
        assert exported.count("BEGIN:VTODO")==1 and "DUE;VALUE=DATE:20261201" in exported
        assert "Срок"+chr(92)+", один" in exported
        assert exported==client().open(path).read().decode()
        op(scoped,action="calendar-revoke");denied(403,lambda:client().open(path))
        op(a,action="deactivate",user=state["me"]["id"])
        denied(401,lambda:call(scoped,"/state"))
        op(a,action="deactivate",user=bid);denied(401,lambda:call(b,"/state"))
        print("PASS · invitations, assignments, notifications, revisions, retry, private room, revocation")
    finally:process.terminate();process.wait()
