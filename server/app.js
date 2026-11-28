const main=document.querySelector("main"), notice=document.querySelector("#notice");
let data,room=1,reply=null,edit=null,query="",busy=false;
const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
const button=(text,fn)=>{const b=node("button",text);b.type="button";b.onclick=()=>Promise.resolve(fn()).catch(e=>notice.textContent=e.message);return b;};
const input=(label,type="text")=>{const n=node("input");n.type=type;n.placeholder=label;n.setAttribute("aria-label",label);return n;};
const select=(pairs,value)=>{const n=node("select");for(const [id,label] of pairs)n.add(new Option(label,id));n.value=value;return n;};
async function api(path,payload){const r=await fetch(path,payload?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)}:{});const value=await r.json();if(!r.ok){const e=Error(value.error);e.status=r.status;throw e;}return value;}
const queueKey=()=> "sova.pending."+data.me.id;
function queue(){return JSON.parse(localStorage.getItem(queueKey())||"[]");}
async function flush(){
 if(busy||!data)return;busy=true;
 try{let q=queue();while(q.length){await api("/op",q[0]);q=queue();q.shift();localStorage.setItem(queueKey(),JSON.stringify(q));}notice.textContent="";}
 catch(e){notice.textContent=e.message+" · В очереди: "+queue().length;if(e.status===409)notice.append(button("Снять конфликт с очереди",async()=>{if(confirm("Отменить локальную правку?")){localStorage.setItem(queueKey(),JSON.stringify(queue().slice(1)));await refresh(true);}}));}
 finally{busy=false;}
}
async function op(fields){localStorage.setItem(queueKey(),JSON.stringify([...queue(),{...fields,key:crypto.randomUUID()}]));await flush();await refresh(true);}
function form(parent,fields,label,fn){const f=node("form"),submit=node("button",label);f.append(...fields,submit);f.onsubmit=async e=>{e.preventDefault();submit.disabled=true;try{await fn();}catch(err){notice.textContent=err.message;}finally{submit.disabled=false;}};parent.append(f);}
function login(){
 main.replaceChildren(node("h1","Вход по приглашению"));const name=input("Ваше имя"),token=input("Одноразовый код","password");
 const hash=new URLSearchParams(location.hash.slice(1));if(hash.has("invite")){token.value=hash.get("invite");history.replaceState(null,"",location.pathname);}
 form(main,[name,token],"Присоединиться",async()=>{await api("/join",{name:name.value,token:token.value});await refresh(true);});
}
function render(){
 if(!data)return;
 const page=location.hash.slice(1)||"chat",name=id=>data.members.find(m=>m.id===id)?.name||"Участник";
 main.replaceChildren(node("h1",({team:"Команда",board:"Командные задачи",alerts:"Уведомления",chat:"Чаты"})[page]||"Чаты"));
 if(page==="team"){
   for(const m of data.members){const row=node("article",m.name+" · "+m.role);if(data.me.role==="owner" && m.id!==data.me.id)row.append(button("Отозвать доступ",()=>confirm("Отозвать доступ?")&&op({action:"deactivate",user:m.id})));main.append(row);}
   if(["owner","admin"].includes(data.me.role)){const role=select([["member","Сотрудник"],["guest","Гость"],...(data.me.role==="owner"?[["admin","Администратор"]]:[])],"member");
   form(main,[role],"Создать приглашение",async()=>{const v=await api("/op",{action:"invite",role:role.value,key:crypto.randomUUID()});const link=input("Ссылка приглашения");link.readOnly=true;link.value=location.origin+"/#invite="+v.invite;main.append(link);link.select();});}
 }else if(page==="board"){
   const t=edit||{},title=input("Название"),due=input("Срок","date"),who=select([["","Без исполнителя"],...data.members.map(m=>[m.id,m.name])],t.assignee||""),stage=select(data.stages.map(s=>[s,s]),t.stage||"Inbox");
   title.value=t.title||"";due.value=t.due||"";
   if(data.me.role!=="guest")form(main,[title,due,who,stage],edit?"Сохранить":"Добавить",async()=>{const fields={action:"task",id:t.id,revision:t.revision,title:title.value,due:due.value,assignee:Number(who.value),stage:stage.value};edit=null;await op(fields);});
   const lanes=node("div");lanes.className="lanes";main.append(lanes);
   for(const status of data.stages){const lane=node("section");lane.append(node("h2",status));lanes.append(lane);for(const task of data.tasks.filter(t=>t.stage===status)){const row=node("article",task.title);row.append(node("time",[task.due,task.assignee&&name(task.assignee)].filter(Boolean).join(" · ")));if(data.me.role!=="guest")row.append(button("Изменить",()=>{edit=task;render();}));lane.append(row);}}
 }else if(page==="alerts"){
   for(const a of data.alerts){const row=node("article",a.body);row.append(button(a.seen?"Открыть":"Прочитать",async()=>{await op({action:"seen",id:a.id});if(a.kind==="room")room=a.target;else edit=data.tasks.find(t=>t.id===a.target);location.hash=a.kind==="room"?"chat":"board";}));main.append(row);}
 }else{
   const rooms=select(data.rooms.map(r=>[r.id,r.name]),room);rooms.onchange=()=>{room=Number(rooms.value);reply=null;render();};main.append(rooms);
   const search=input("Поиск сообщений");search.value=query;main.append(search);
   const list=node("div");main.append(list);
   function historyList(){list.replaceChildren();for(const m of data.messages.filter(m=>m.room===room && m.body.toLowerCase().includes(query.toLowerCase()))){const row=node("article",name(m.user)+" · "+m.body);row.append(node("time",new Date(m.created*1000).toLocaleString()+(m.reply?" · Ответ #"+m.reply:"")),button("Ответить",()=>{reply=m.id;render();}));if(data.me.role!=="guest")row.append(button("В задачу",()=>{if(confirm("Опубликовать текст сообщения на общей доске команды?")){edit={title:m.body.slice(0,300)};location.hash="board";}}));list.append(row);}}
   historyList();search.oninput=()=>{query=search.value;historyList();};
   const body=input(reply?"Ответ #"+reply:"Сообщение");form(main,[body],"Отправить",async()=>{const message={action:"message",body:body.value,room,reply};reply=null;await op(message);});
   if(data.me.role!=="guest"){const title=input("Название диалога"),people=select(data.members.filter(m=>m.id!==data.me.id).map(m=>[m.id,m.name]),"");people.multiple=true;form(main,[title,people],"Приватный чат",()=>op({action:"room",name:title.value,people:Array.from(people.selectedOptions,o=>Number(o.value))}));}
 }
}
async function refresh(force=false){try{const fresh=await api("/state");const changed=JSON.stringify(data)!==JSON.stringify(fresh);if(!force && main.querySelector("form :focus"))return;data=fresh;if(force||changed)render();}catch(e){if(e.status===401){data=null;main.replaceChildren();login();}else notice.textContent="Сервер недоступен";}}
window.onhashchange=render;window.ononline=async()=>{await flush();await refresh(true);};
refresh(true).then(flush);setInterval(async()=>{if(!document.hidden && data){if(queue().length)await flush();await refresh();}},5000);
