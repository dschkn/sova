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
import threading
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
CREATE TABLE IF NOT EXISTS workspace_meta(name TEXT PRIMARY KEY,value TEXT);
CREATE TABLE IF NOT EXISTS calendar_feed(hash TEXT PRIMARY KEY,user INT NOT NULL UNIQUE);
CREATE TABLE IF NOT EXISTS invite_scope(hash TEXT PRIMARY KEY,task INT NOT NULL);
CREATE TABLE IF NOT EXISTS task_guest(user INT PRIMARY KEY,task INT NOT NULL);
CREATE TABLE IF NOT EXISTS board(id INTEGER PRIMARY KEY,name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS column_status(board INT,name TEXT,position INT NOT NULL,PRIMARY KEY(board,name));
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
        db.execute("begin immediate")
        db.execute("insert or ignore into workspace_meta values('id',?)",(secrets.token_hex(16)+".sova",))
        if "board" not in {row["name"] for row in db.execute("pragma table_info(task)")}:
            db.execute("alter table task add column board integer not null default 1")
        if not db.execute("select 1 from board where id=1").fetchone():
            db.execute("insert into board values(1,'Общая доска')")
            seed_columns(db,1)
        db.execute("insert or ignore into room values(1,'Общий канал')")

def seed_columns(db, board):
    db.executemany("insert into column_status values(?,?,?)",[(board,label,pos) for pos,label in enumerate(STAGES)])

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

def guest_task(db,uid):
    row=db.execute("select task from task_guest where user=?",(uid,)).fetchone()
    require(row)
    return row[0]

def state(db, me):
    uid=me["id"]
    def rows(sql,args=()):
        return [dict(row) for row in db.execute(sql,args)]
    if me["role"]=="task-guest":
        obj=guest_task(db,uid)
        tasks=rows("select * from task where id=?",(obj,))
        return dict(me=dict(me),tasks=tasks,members=[dict(me)],stages=sorted({t["stage"] for t in tasks}),
            comments=rows("select * from comment where task=? order by id",(obj,)),
            checks=rows("select * from checklist where task=?",(obj,)),activity=rows("select * from activity where task=? order by id desc",(obj,)),
            watching=rows("select task from watching where user=? and task=?",(uid,obj)),
            files=rows("select id,task,room,name from file where task=?",(obj,)),
            alerts=rows("select * from alert where user=? and kind='task' and target=? order by id desc",(uid,obj)),
            rooms=[],messages=[],archived=[],muted=[],invites=[])
    return dict(me=dict(me),members=rows("select id,name,role from member where active=1"),
        tasks=rows("select * from task order by id desc"),stages=STAGES,
        boards=rows("select * from board order by id"),
        columns=rows("select * from column_status order by board,position"),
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
    if action=="calendar-link":
        token=secrets.token_urlsafe(32)
        db.execute("insert or replace into calendar_feed values(?,?)",(digest(token),uid))
        return {"calendar":token}
    if action=="calendar-revoke":
        db.execute("delete from calendar_feed where user=?",(uid,))
        return {}
    if me["role"]=="task-guest":
        require(action=="seen" or (action in ("comment","watch") and data.get("task")==guest_task(db,uid)))
    if action=="task-invite":
        require(admin)
        task=data.get("task");existing_task(task)
        token=invite(db,"task-guest")
        db.execute("insert into invite_scope values(?,?)",(digest(token),task))
        return {"invite":token}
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
            member(other);require(not db.execute("select 1 from task_guest where user=?",(other,)).fetchone());db.execute("insert into participant values(?,?)",(room,other))
    elif action=="message":
        room=data.get("room"); require(db.execute("select 1 from participant where room=? and user=?",(room,uid)).fetchone())
        reply=data.get("reply")
        if reply: require(db.execute("select 1 from message where id=? and room=?",(reply,room)).fetchone())
        db.execute("insert into message(room,user,body,created,reply) values(?,?,?,?,?)",
                   (room,uid,field(data,"body",8000),int(time.time()),reply))
        for row in db.execute("select user from participant where room=? except select user from muted where room=?",(room,room)):
            notify(row[0],"Новое сообщение","room",room)
    elif action=="board-create":
        require(admin)
        board=db.execute("insert into board(name) values(?)",(field(data,"name",80),)).lastrowid
        seed_columns(db,board)
    elif action in ("status-create","status-move","status-remove"):
        require(admin)
        board=data["board"]
        require(db.execute("select 1 from board where id=?",(board,)).fetchone())
        names=[r[0] for r in db.execute("select name from column_status where board=? order by position",(board,))]
        name=field(data,"name",80)
        if action=="status-create":
            require(name not in names,409,"Статус уже существует")
            db.execute("insert into column_status values(?,?,?)",(board,name,len(names)))
        else:
            require(name in names,409,"Статус уже изменился")
            index=names.index(name)
            names.remove(name)
            if action=="status-move":
                delta=data.get("delta");require(delta in (-1,1),400,"Некорректное направление")
                names.insert(max(0,min(len(names),index+delta)),name)
            else:
                require(names,409,"Доске нужен хотя бы один статус")
                if db.execute("select 1 from task where board=? and stage=?",(board,name)).fetchone():
                    target=data.get("target")
                    require(target in names,409,"Выберите статус для переноса задач")
                    db.execute("update task set stage=?,revision=revision+1 where board=? and stage=?",(target,board,name))
                db.execute("delete from column_status where board=? and name=?",(board,name))
            db.executemany("update column_status set position=? where board=? and name=?",[(i,board,n) for i,n in enumerate(names)])
    elif action=="task":
        require(me["role"]!="guest")
        title=field(data,"title"); board=data.get("board",1)
        stage=data.get("stage","Inbox")
        require(db.execute("select 1 from column_status where board=? and name=?",(board,stage)).fetchone(),400,"Неизвестный статус")
        who=data.get("assignee") or None
        if who:
            member(who)
            require(not db.execute("select 1 from task_guest where user=? and task!=?",(who,data.get("id") or -1)).fetchone())
        due=data.get("due","")
        if due:
            import datetime
            datetime.date.fromisoformat(due)
        if data.get("id"):
            obj=data["id"]
            cursor=db.execute("update task set title=?,stage=?,assignee=?,due=?,revision=revision+1 where id=? and revision=? and board=?",
                              (title,stage,who,due,obj,data.get("revision"),board))
            require(cursor.rowcount==1,409,"Задача изменилась. Сверьте версию перед повтором.")
        else:
            obj=db.execute("insert into task(title,stage,assignee,due,board) values(?,?,?,?,?)",(title,stage,who,due,board)).lastrowid
        db.execute("insert into activity(task,user,stage,created) values(?,?,?,?)",(obj,uid,stage,int(time.time())))
        recipients={who}|{r[0] for r in db.execute("select user from watching where task=?",(obj,))}
        for recipient in recipients:notify(recipient,"Изменение задачи","task",obj)
    else: raise Problem(400,"Неизвестная операция")
    return {}

def calendar_export(db,member):
    rows=db.execute("select * from task where due!='' and (?!='task-guest' or id in (select task from task_guest where user=?))",(member["role"],member["id"]))
    lines=["BEGIN:VCALENDAR","VERSION:2.0","PRODID:-//Sova//Team Tasks//RU","CALSCALE:GREGORIAN"]
    for row in rows:
        title=row["title"].replace(chr(92),chr(92)*2).replace(chr(13),"").replace(chr(10),r"\n").replace(",",r"\,").replace(";",r"\;")
        stamp=db.execute("select max(created) from activity where task=?",(row["id"],)).fetchone()[0] or 0
        lines.extend(["BEGIN:VTODO","UID:task-"+str(row["id"])+"@"+db.execute("select value from workspace_meta where name='id'").fetchone()[0],
                      "DTSTAMP:"+time.strftime("%Y%m%dT%H%M%SZ",time.gmtime(stamp)),
                      "SEQUENCE:"+str(row["revision"]),"SUMMARY:"+title,"DUE;VALUE=DATE:"+row["due"].replace("-",""),
                      "STATUS:"+("COMPLETED" if row["stage"]=="Done" else "NEEDS-ACTION"),"END:VTODO"])
    lines.append("END:VCALENDAR")
    folded=[]
    for line in lines:
        part=bytearray()
        for char in line:
            encoded=char.encode()
            if len(part)+len(encoded)>75:
                folded.append(bytes(part));part=bytearray(b" ")
            part.extend(encoded)
        folded.append(bytes(part))
    return b"\r\n".join(folded)+b"\r\n"

# Wake connected sessions after committed mutations. Each stream reads only
# its own authorized state. A keepalive also rechecks session expiry.
changes=threading.Condition()
generation=0

def signal_change():
    global generation
    with changes:
        generation+=1
        changes.notify_all()

class Handler(BaseHTTPRequestHandler):
    def events(self,token):
        cached={}
        version=-1
        started=False
        try:
            while True:
                with changes:
                    changed=changes.wait_for(lambda:generation!=version,timeout=25)
                    version=generation
                with database() as db:
                    db.execute("begin")
                    me=db.execute("select m.* from member m join session s on s.user=m.id where s.hash=? and s.expires>? and m.active=1",(token,int(time.time()))).fetchone()
                    if me:
                        current=state(db,me) if changed else cached
                if not me:
                    if not started:self.send(401,b'{"error":"Session expired"}')
                    else:
                        self.wfile.write(b"event: revoked\ndata: {}\n\n");self.wfile.flush()
                    return
                if not started:
                    self.send_response(200)
                    self.send_header("Content-Type","text/event-stream")
                    self.send_header("Cache-Control","no-store")
                    self.send_header("X-Accel-Buffering","no")
                    self.end_headers()
                    started=True
                delta={key:value for key,value in current.items() if cached.get(key)!=value}
                cached=current
                if delta:
                    self.wfile.write(b"data: "+json.dumps(delta).encode()+b"\n\n")
                elif not changed:
                    self.wfile.write(b": keepalive\n\n")
                self.wfile.flush()
        except (BrokenPipeError,ConnectionResetError,TimeoutError):
            return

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
            if not post and route=="/events":
                value=SimpleCookie(self.headers.get("Cookie","")).get("sova")
                return self.events(digest(value.value if value else ""))
            with database() as db:
                if not post and route.startswith("/calendar/"):
                    token=route.removeprefix("/calendar/").removesuffix(".ics")
                    user=db.execute("select m.* from member m join calendar_feed f on m.id=f.user where f.hash=? and m.active=1",(digest(token),)).fetchone()
                    require(user)
                    return self.send(200,calendar_export(db,user),"text/calendar; charset=utf-8")
                if post: db.execute("begin immediate")
                if post and route=="/join":
                    token=digest(field(data,"token"))
                    row=db.execute("select role from invite where hash=? and expires>?",(token,now)).fetchone()
                    require(row,403,"Приглашение недействительно")
                    user=db.execute("insert into member(name,role) values(?,?)",(field(data,"name",100),row[0])).lastrowid
                    db.execute("delete from invite where hash=?",(token,))
                    if row[0]=="task-guest":
                        scope=db.execute("select task from invite_scope where hash=?",(token,)).fetchone()
                        require(scope)
                        db.execute("insert into task_guest values(?,?)",(user,scope[0]))
                        db.execute("delete from invite_scope where hash=?",(token,))
                    else:
                        db.execute("insert into participant values(1,?)",(user,))
                    key=secrets.token_urlsafe(32)
                    db.execute("insert into session values(?,?,?)",(digest(key),user,now+2592000))
                    cookie="sova="+key+"; Path=/; Max-Age=2592000; HttpOnly; SameSite=Strict"+("" if self.server.local_http else "; Secure")
                    result={}
                else:
                    cookies=SimpleCookie(self.headers.get("Cookie","")); val=cookies.get("sova")
                    me=db.execute("select m.* from member m join session s on m.id=s.user where s.hash=? and s.expires>? and active=1",(digest(val.value if val else ""),now)).fetchone()
                    require(me,401,"Требуется действующее приглашение или вход")
                    if me["role"]=="task-guest":
                        require(route in ("/state","/op") or (not post and route.startswith("/download/")))
                    if not post and route.startswith("/download/"):
                        file=db.execute("select * from file where id=?",(int(route.split("/")[-1]),)).fetchone()
                        require(file and (file["task"] or db.execute("select 1 from participant where room=? and user=?",(file["room"],me["id"])).fetchone()))
                        if me["role"]=="task-guest":require(file["task"]==guest_task(db,me["id"]))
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
                            if "invite" not in result and "calendar" not in result:db.execute("insert into operation values(?,?,?)",(me["id"],key,json.dumps(result)))
                    else: raise Problem(404,"Не найдено")
            if post:signal_change()
            self.send(200,json.dumps(result).encode(),cookie=cookie)
        except (BrokenPipeError,ConnectionResetError):return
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
