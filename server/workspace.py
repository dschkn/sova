"""Sova single-team workspace. Run behind a TLS reverse proxy."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import secrets
import sqlite3
import time
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
DB = os.environ.get("SOVA_DB", "sova-workspace.sqlite")
SCHEMA = """
CREATE TABLE IF NOT EXISTS member(id INTEGER PRIMARY KEY,name TEXT NOT NULL,role TEXT NOT NULL,active INT DEFAULT 1);
CREATE TABLE IF NOT EXISTS invite(hash TEXT PRIMARY KEY,role TEXT,expires INT);
CREATE TABLE IF NOT EXISTS session(hash TEXT PRIMARY KEY,user INT,expires INT);
CREATE TABLE IF NOT EXISTS task(id INTEGER PRIMARY KEY,title TEXT,stage TEXT,assignee INT,due TEXT,revision INT DEFAULT 1);
CREATE TABLE IF NOT EXISTS room(id INTEGER PRIMARY KEY,name TEXT);
CREATE TABLE IF NOT EXISTS participant(room INT,user INT,PRIMARY KEY(room,user));
CREATE TABLE IF NOT EXISTS message(id INTEGER PRIMARY KEY,room INT,user INT,body TEXT,created INT,reply INT);
CREATE TABLE IF NOT EXISTS alert(id INTEGER PRIMARY KEY,user INT,body TEXT,kind TEXT,target INT,seen INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS operation(user INT,key TEXT,result TEXT,PRIMARY KEY(user,key));
"""
STAGES = ["Inbox","To Do","In Progress","On Hold","Review","Done"]
def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()

@contextlib.contextmanager
def database():
    with contextlib.closing(sqlite3.connect(DB, timeout=15)) as db:
        db.row_factory = sqlite3.Row
        with db:
            yield db

def setup():
    with database() as db:
        db.execute("pragma journal_mode=WAL")
        db.executescript(SCHEMA)
        db.execute("insert or ignore into room values(1,'Общий канал')")

def invite(db, role):
    token = secrets.token_urlsafe(32)
    db.execute("insert into invite values(?,?,?)",(digest(token),role,int(time.time())+86400))
    return token

class Problem(Exception):
    def __init__(self,status,detail):
        self.status,self.detail=status,detail

def require(test, status=403, detail="Доступ закрыт"):
    if not test: raise Problem(status,detail)

def field(data,key,limit=300):
    value=data.get(key)
    require(isinstance(value,str) and 0<len(value.strip())<=limit,400,"Проверьте поле "+key)
    return value.strip()

def state(db, me):
    uid=me["id"]
    def rows(sql,args=()):
        return [dict(row) for row in db.execute(sql,args)]
    return dict(me=dict(me),members=rows("select id,name,role from member where active=1"),
        tasks=rows("select * from task order by id desc"),stages=STAGES,
        rooms=rows("select r.* from room r join participant p on r.id=p.room where p.user=?",(uid,)),
        messages=rows("select m.* from message m join participant p on m.room=p.room where p.user=? order by m.id desc limit 500",(uid,))[::-1],
        alerts=rows("select * from alert where user=? order by id desc limit 200",(uid,)))

def change(db,me,data):
    uid=me["id"]; action=data.get("action")
    admin=me["role"] in ("owner","admin")
    def member(value):
        require(db.execute("select 1 from member where id=? and active=1",(value,)).fetchone(),400,"Участник недоступен")
    def notify(target,body,kind,obj):
        if target and target!=uid: db.execute("insert into alert(user,body,kind,target) values(?,?,?,?)",(target,body,kind,obj))
    if action=="invite":
        role=data.get("role","member")
        require(admin and (role in ("member","guest") or (me["role"]=="owner" and role=="admin")))
        return {"invite":invite(db,role)}
    if action=="deactivate":
        require(admin); target=data.get("user")
        row=db.execute("select role from member where id=?",(target,)).fetchone()
        require(row and row[0]!="owner" and target!=uid and (row[0]!="admin" or me["role"]=="owner"))
        db.execute("update member set active=0 where id=?",(target,))
        db.execute("delete from session where user=?",(target,))
    elif action=="seen":
        db.execute("update alert set seen=1 where user=? and id=?",(uid,data["id"]))
    elif action=="room":
        require(me["role"]!="guest")
        people=data.get("people",[])
        require(isinstance(people,list) and 0<len(people)<=100,400,"Выберите участников")
        room=db.execute("insert into room(name) values(?)",(field(data,"name"),)).lastrowid
        for other in set([uid]+people):
            member(other);db.execute("insert into participant values(?,?)",(room,other))
    elif action=="message":
        room=data.get("room"); require(db.execute("select 1 from participant where room=? and user=?",(room,uid)).fetchone())
        reply=data.get("reply")
        if reply: require(db.execute("select 1 from message where id=? and room=?",(reply,room)).fetchone())
        db.execute("insert into message(room,user,body,created,reply) values(?,?,?,?,?)",
                   (room,uid,field(data,"body",8000),int(time.time()),reply))
        for row in db.execute("select user from participant where room=?",(room,)):
            notify(row[0],"Новое сообщение","room",room)
    elif action=="task":
        require(me["role"]!="guest")
        title=field(data,"title"); stage=data.get("stage","Inbox");require(stage in STAGES,400,"Неизвестный статус")
        who=data.get("assignee") or None
        if who: member(who)
        due=data.get("due","")
        if due:
            import datetime
            datetime.date.fromisoformat(due)
        if data.get("id"):
            obj=data["id"]
            cursor=db.execute("update task set title=?,stage=?,assignee=?,due=?,revision=revision+1 where id=? and revision=?",
                              (title,stage,who,due,obj,data.get("revision")))
            require(cursor.rowcount==1,409,"Задача изменилась. Сверьте версию перед повтором.")
        else:
            obj=db.execute("insert into task(title,stage,assignee,due) values(?,?,?,?)",(title,stage,who,due)).lastrowid
        notify(who,"Изменение назначенной задачи","task",obj)
    else: raise Problem(400,"Неизвестная операция")
    return {}

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def send(self,status,body,mime="application/json",cookie=None):
        self.send_response(status);self.send_header("Content-Type",mime)
        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Referrer-Policy","no-referrer")
        if cookie: self.send_header("Set-Cookie",cookie)
        self.send_header("Content-Length",str(len(body)));self.end_headers();self.wfile.write(body)
    def handle_api(self,post):
        route=urlsplit(self.path).path
        static={"/":("index.html","text/html; charset=utf-8"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}
        if not post and route in static:
            file,mime=static[route];return self.send(200,(ROOT/file).read_bytes(),mime)
        cookie=None
        try:
            now=int(time.time())
            data={}
            if post:
                require(self.headers.get("Content-Type")=="application/json",415,"Требуется JSON")
                n=int(self.headers.get("Content-Length",0));require(0<n<=32768,413,"Недопустимый размер")
                data=json.loads(self.rfile.read(n));require(isinstance(data,dict),400,"Некорректный JSON")
            with database() as db:
                if post: db.execute("begin immediate")
                if post and route=="/join":
                    token=digest(field(data,"token"))
                    row=db.execute("select role from invite where hash=? and expires>?",(token,now)).fetchone()
                    require(row,403,"Приглашение недействительно")
                    user=db.execute("insert into member(name,role) values(?,?)",(field(data,"name",100),row[0])).lastrowid
                    db.execute("delete from invite where hash=?",(token,));db.execute("insert into participant values(1,?)",(user,))
                    key=secrets.token_urlsafe(32)
                    db.execute("insert into session values(?,?,?)",(digest(key),user,now+2592000))
                    cookie="sova="+key+"; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict"+("" if self.server.local_http else "; Secure")
                    result={}
                else:
                    cookies=SimpleCookie(self.headers.get("Cookie","")); val=cookies.get("sova")
                    me=db.execute("select m.* from member m join session s on m.id=s.user where s.hash=? and s.expires>? and active=1",(digest(val.value if val else ""),now)).fetchone()
                    require(me,401,"Требуется действующее приглашение или вход")
                    if not post and route=="/state": result=state(db,me)
                    elif post and route=="/op":
                        key=field(data,"key",100)
                        cached=db.execute("select result from operation where user=? and key=?",(me["id"],key)).fetchone()
                        if cached:result=json.loads(cached[0])
                        else:
                            result=change(db,me,data)
                            if "invite" not in result:db.execute("insert into operation values(?,?,?)",(me["id"],key,json.dumps(result)))
                    else: raise Problem(404,"Не найдено")
            self.send(200,json.dumps(result).encode(),cookie=cookie)
        except Problem as e:self.send(e.status,json.dumps({"error":e.detail}).encode())
        except (ValueError,TypeError,KeyError,sqlite3.InterfaceError):self.send(400,b'{"error":"Invalid input"}')
    def do_GET(self): self.handle_api(False)
    def do_POST(self): self.handle_api(True)

if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--owner-invite",action="store_true")
    parser.add_argument("--local-http",action="store_true")
    parser.add_argument("--port",type=int,default=8765)
    args=parser.parse_args();os.umask(0o077);setup()
    if args.owner_invite:
        with database() as db:
            db.execute("begin immediate")
            require(not db.execute("select 1 from member where role='owner'").fetchone(),403,"Владелец уже существует")
            db.execute("delete from invite where role='owner'")
            print(invite(db,"owner"))
    else:
        srv=ThreadingHTTPServer(("127.0.0.1",args.port),Handler);srv.local_http=args.local_http;srv.serve_forever()
