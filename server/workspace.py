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
from urllib.parse import urlsplit, parse_qs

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
EXTRAS = """
CREATE TABLE IF NOT EXISTS comment(id INTEGER PRIMARY KEY,task INT,user INT,body TEXT,created INT);
CREATE TABLE IF NOT EXISTS checklist(id INTEGER PRIMARY KEY,task INT,title TEXT,done INT DEFAULT 0);
CREATE TABLE IF NOT EXISTS watching(task INT,user INT,PRIMARY KEY(task,user));
CREATE TABLE IF NOT EXISTS activity(id INTEGER PRIMARY KEY,task INT,user INT,stage TEXT,created INT);
CREATE TABLE IF NOT EXISTS read_marker(room INT,user INT,last INT,PRIMARY KEY(room,user));
CREATE TABLE IF NOT EXISTS muted(room INT,user INT,PRIMARY KEY(room,user));
CREATE TABLE IF NOT EXISTS archived(room INT,user INT,PRIMARY KEY(room,user));
CREATE TABLE IF NOT EXISTS file(id INTEGER PRIMARY KEY,room INT,task INT,user INT,name TEXT,content BLOB);
CREATE INDEX IF NOT EXISTS message_room_time ON message(room,id);
CREATE INDEX IF NOT EXISTS alert_user_time ON alert(user,id);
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
        db.executescript(SCHEMA+EXTRAS)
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
        comments=rows("select * from comment order by id"),checks=rows("select * from checklist order by id"),
        activity=rows("select * from activity order by id desc limit 500"),
        watching=rows("select task from watching where user=?",(uid,)),
        muted=rows("select room from muted where user=?",(uid,)),archived=rows("select room from archived where user=?",(uid,)),
        files=rows("select id,room,task,name from file where task is not null or room in (select room from participant where user=?)",(uid,)),
        rooms=rows("""select r.*,(select count(*) from message m where m.room=r.id and m.user<>p.user and m.id>coalesce(f.last,0)) as unread
            from room r join participant p on r.id=p.room left join read_marker f on f.room=r.id and f.user=p.user
            where p.user=? order by r.id""",(uid,)),
        invites=rows("select hash as id,role,expires from invite where expires>? and role!='owner'",(int(time.time()),)) if me["role"] in ("admin","owner") else [],
        messages=rows("select m.* from message m join participant p on m.room=p.room where p.user=? order by m.id desc limit 500",(uid,))[::-1],
        alerts=rows("select * from alert where user=? order by id desc limit 200",(uid,)))

def change(db,me,data):
    uid=me["id"]; action=data.get("action")
    admin=me["role"] in ("owner","admin")
    def member(value):
        require(db.execute("select 1 from member where id=? and active=1",(value,)).fetchone(),400,"Участник недоступен")
    def notify(target,body,kind,obj):
        if target and target!=uid: db.execute("insert into alert(user,body,kind,target) values(?,?,?,?)",(target,body,kind,obj))
    def can_chat(room):
        require(db.execute("select 1 from participant where room=? and user=?",(room,uid)).fetchone())
    def existing_task(obj):
        require(db.execute("select 1 from task where id=?",(obj,)).fetchone())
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
    elif action=="read-room":
        room=data["room"];can_chat(room)
        last=data["last"]
        require(db.execute("select 1 from message where room=? and id=?",(room,last)).fetchone())
        db.execute("insert into read_marker values(?,?,?) on conflict(room,user) do update set last=max(last,excluded.last)",(room,uid,last))
    elif action=="revoke-invite":
        require(admin)
        db.execute("delete from invite where hash=? and role!='owner' and (role!='admin' or ?='owner')",(field(data,"id"),me["role"]))
    elif action=="revoke-invites":
        require(admin)
        db.execute("delete from invite where role not in ('owner','admin')" if me["role"]=="admin" else "delete from invite where role!='owner'")
    elif action in ("mute","archive"):
        room=data["room"];can_chat(room);table="muted" if action=="mute" else "archived"
        db.execute(f"insert or ignore into {table} values(?,?)" if data.get("enabled") else f"delete from {table} where room=? and user=?",(room,uid))
    elif action=="rename":
        room=data["room"];can_chat(room);require(admin)
        db.execute("update room set name=? where id=?",(field(data,"name"),room))
    elif action in ("edit-message","delete-message"):
        message=db.execute("select room,user from message where id=?",(data["id"],)).fetchone()
        require(message and message["user"]==uid);can_chat(message["room"])
        db.execute("update message set body=? where id=?",(field(data,"body",8000) if action=="edit-message" else "Сообщение удалено",data["id"]))
    elif action in ("comment","check","check-done","watch"):
        obj=data["task"];existing_task(obj)
        if action=="watch":
            db.execute("insert or ignore into watching values(?,?)" if data.get("enabled") else "delete from watching where task=? and user=?",(obj,uid))
        elif action=="comment":
            body=field(data,"body",8000);db.execute("insert into comment(task,user,body,created) values(?,?,?,?)",(obj,uid,body,int(time.time())))
            recipients={r[0] for r in db.execute("select user from watching where task=?",(obj,))}
            recipients.update(r["id"] for r in db.execute("select id,name from member where active=1") if "@"+r["name"] in body)
            for recipient in recipients:notify(recipient,"Комментарий к задаче","task",obj)
        else:
            require(me["role"]!="guest")
            if action=="check":db.execute("insert into checklist(task,title) values(?,?)",(obj,field(data,"title")))
            else:db.execute("update checklist set done=? where id=? and task=?",(int(bool(data.get("done"))),data["id"],obj))
    elif action=="file":
        import base64
        room,obj=data.get("room"),data.get("task")
        require(bool(room)!=bool(obj),400,"Выберите адресат")
        if room:can_chat(room)
        else:existing_task(obj);require(me["role"]!="guest")
        name=field(data,"name",180);blob=base64.b64decode(field(data,"content",1400000),validate=True)
        require(len(blob)<=1048576,413,"Максимум 1 МБ")
        db.execute("insert into file(room,task,user,name,content) values(?,?,?,?,?)",(room,obj,uid,name,blob))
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
        for row in db.execute("select user from participant where room=? except select user from muted where room=?",(room,room)):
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
        db.execute("insert into activity(task,user,stage,created) values(?,?,?,?)",(obj,uid,stage,int(time.time())))
        recipients={who}|{r[0] for r in db.execute("select user from watching where task=?",(obj,))}
        for recipient in recipients:notify(recipient,"Изменение задачи","task",obj)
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
        static={"/":("index.html","text/html; charset=utf-8"),"/sw.js":("sw.js","text/javascript"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}
        if not post and route in static:
            file,mime=static[route];return self.send(200,(ROOT/file).read_bytes(),mime)
        cookie=None
        try:
            now=int(time.time())
            data={}
            if post:
                require(self.headers.get("Content-Type")=="application/json",415,"Требуется JSON")
                n=int(self.headers.get("Content-Length",0));require(0<n<=1450000,413,"Недопустимый размер")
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
                    if not post and route.startswith("/download/"):
                        file=db.execute("select * from file where id=?",(int(route.split("/")[-1]),)).fetchone()
                        require(file and (file["task"] or db.execute("select 1 from participant where room=? and user=?",(file["room"],me["id"])).fetchone()))
                        self.send_response(200);self.send_header("Content-Type","application/octet-stream")
                        from urllib.parse import quote
                        self.send_header("Content-Disposition","attachment; filename*=UTF-8''"+quote(file["name"],safe=""))
                        self.send_header("Cache-Control","no-store");self.send_header("X-Content-Type-Options","nosniff")
                        self.send_header("Content-Length",str(len(file["content"])));self.end_headers();self.wfile.write(file["content"]);return
                    if not post and route=="/history":
                        q=parse_qs(urlsplit(self.path).query)
                        room=int(q["room"][0]);before=int(q.get("before",["9223372036854775807"])[0])
                        require(db.execute("select 1 from participant where room=? and user=?",(room,me["id"])).fetchone())
                        result=[dict(r) for r in db.execute("select * from message where room=? and id<? and instr(lower(body),lower(?))>0 order by id desc limit 100",(room,before,q.get("q",[""])[0]))][::-1]
                    elif not post and route=="/state": result=state(db,me)
                    elif post and route=="/op":
                        require(data.get("expectedUser",me["id"])==me["id"],409,"Активная учётная запись изменилась")
                        key=field(data,"key",100)
                        cached=db.execute("select result from operation where user=? and key=?",(me["id"],key)).fetchone()
                        if cached:result=json.loads(cached[0])
                        else:
                            result=change(db,me,data)
                            if "invite" not in result:db.execute("insert into operation values(?,?,?)",(me["id"],key,json.dumps(result)))
                    else: raise Problem(404,"Не найдено")
            self.send(200,json.dumps(result).encode(),cookie=cookie)
        except Problem as e:self.send(e.status,json.dumps({"error":e.detail}).encode())
        except (ValueError,TypeError,KeyError,OverflowError,sqlite3.ProgrammingError,sqlite3.InterfaceError):self.send(400,b'{"error":"Invalid input"}')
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
