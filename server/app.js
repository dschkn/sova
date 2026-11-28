const main=document.querySelector("main"), notice=document.querySelector("#notice");
let boardId=Number(localStorage.getItem("sova.board"))||1;
let data,room=1,reply=null,older=[],edit=null,mine=false,showArchived=false,query="",busy=false;
const node=(tag,text)=>{const n=document.createElement(tag);if(text!==undefined)n.textContent=text;return n;};
const button=(text,fn)=>{const b=node("button",text);b.type="button";b.onclick=()=>Promise.resolve(fn()).catch(e=>notice.textContent=e.message);return b;};
const input=(label,type="text")=>{const n=node("input");n.type=type;n.placeholder=label;n.setAttribute("aria-label",label);return n;};
const select=(pairs,value)=>{const n=node("select");for(const [id,label] of pairs)n.add(new Option(label,id));n.value=value;return n;};
async function api(path,payload){const r=await fetch(path,payload?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)}:{});const value=await r.json();if(!r.ok){const e=Error(value.error);e.status=r.status;throw e;}return value;}
const queueKey=()=> "sova.pending."+data.me.id;
function queue(){return JSON.parse(localStorage.getItem(queueKey())||"[]");}
async function flush(){
 if(busy||!data)return;
 busy=true;
 const owner=data.me.id,key=queueKey();
 try{
   await navigator.locks.request(key,async()=>{
     let items=JSON.parse(localStorage.getItem(key)||"[]");
     while(items.length && data?.me.id===owner){
       const item=items[0];
       await api("/op",{...item,expectedUser:owner});
       items.shift();
       localStorage.setItem(key,JSON.stringify(items));
     }
   });
   notice.textContent="";
 }catch(e){
   notice.textContent=e.message+" · Изменения ожидают отправки";
   if([400,403,409].includes(e.status))notice.append(button("Разобрать изменение",async()=>{
     await navigator.locks.request(key,()=>{
       const items=JSON.parse(localStorage.getItem(key)||"[]");
       if(items.length&&confirm("Отменить изменение «"+items[0].action+"»?"))localStorage.setItem(key,JSON.stringify(items.slice(1)));
     });
     await refresh(true);
   }));
 }finally{busy=false;}
}
async function op(fields){
 const key=queueKey();
 await navigator.locks.request(key,()=>{
   const items=JSON.parse(localStorage.getItem(key)||"[]");
   items.push({...fields,key:crypto.randomUUID()});
   localStorage.setItem(key,JSON.stringify(items));
 });
 await flush();await refresh(true);
}
function form(parent,fields,label,fn){const f=node("form"),submit=node("button",label);f.append(...fields,submit);f.onsubmit=async e=>{e.preventDefault();submit.disabled=true;try{await fn();}catch(err){notice.textContent=err.message;}finally{submit.disabled=false;}};parent.append(f);}
function login(){
 main.replaceChildren(node("h1","Вход по приглашению"));const name=input("Ваше имя"),token=input("Одноразовый код","password");
 const hash=new URLSearchParams(location.hash.slice(1));if(hash.has("invite")){token.value=hash.get("invite");history.replaceState(null,"",location.pathname);}
 form(main,[name,token],"Присоединиться",async()=>{await api("/join",{name:name.value,token:token.value});await refresh(true);});
}
function calendarControls(parent){
 parent.append(button("Подписка на сроки задач",async()=>{
   if(!confirm("Создать персональную ссылку для календаря? Прежняя ссылка перестанет работать."))return;
   const result=await api("/op",{action:"calendar-link",key:crypto.randomUUID()});
   const link=input("Скопируйте в Календарь → Новый календарь → В сети");link.readOnly=true;
   link.value=location.origin+"/calendar/"+result.calendar+".ics";parent.append(link);link.select();
 }),button("Отозвать ссылку календаря",()=>confirm("Отключить подписку?")&&op({action:"calendar-revoke"})));
}
function render(){
 if(!data)return;
 if(data.me.role==="task-guest"){
   const task=data.tasks[0];main.replaceChildren(node("h1",task?.title||"Задача недоступна"));
   if(task){calendarControls(main);main.append(node("p",[task.stage,task.due].filter(Boolean).join(" · ")));taskDetails(main,task);}
   return;
 }
 const page=location.hash.slice(1)||"chat",name=id=>data.members.find(m=>m.id===id)?.name||"Участник";
 main.replaceChildren(node("h1",({team:"Команда",board:"Командные задачи",alerts:"Уведомления",chat:"Чаты"})[page]||"Чаты"));
 if(page==="team"){
   for(const invite of data.invites||[]){const row=node("article","Приглашение · "+invite.role+" · до "+new Date(invite.expires*1000).toLocaleString());if(data.me.role==="owner"||invite.role!=="admin")row.append(button("Отозвать приглашение",()=>op({action:"revoke-invite",id:invite.id})));main.append(row);}
   for(const m of data.members){const row=node("article",m.name+" · "+m.role);if(data.me.role==="owner" && m.id!==data.me.id)row.append(button("Отозвать доступ",()=>confirm("Отозвать доступ?")&&op({action:"deactivate",user:m.id})));main.append(row);}
   if(["owner","admin"].includes(data.me.role)){const role=select([["member","Сотрудник"],["guest","Гость"],...(data.me.role==="owner"?[["admin","Администратор"]]:[])],"member");
   form(main,[role],"Создать приглашение",async()=>{const v=await api("/op",{action:"invite",role:role.value,key:crypto.randomUUID()});const link=input("Ссылка приглашения");link.readOnly=true;link.value=location.origin+"/#invite="+v.invite;main.append(link);link.select();});}
 }else if(page==="board"){
   calendarControls(main);
   const boards=data.boards||[{id:1,name:"Общая доска"}];
   if(edit?.board)boardId=edit.board;
   if(!boards.some(b=>b.id===boardId))boardId=1;
   const stages=data.columns?data.columns.filter(c=>c.board===boardId).map(c=>c.name):data.stages;
   const picker=select(boards.map(b=>[b.id,b.name]),boardId);
   picker.setAttribute("aria-label","Доска проекта");
   picker.onchange=()=>{edit=null;boardId=Number(picker.value);localStorage.setItem("sova.board",String(boardId));render();};main.append(picker);
   if(["owner","admin"].includes(data.me.role)){
     main.append(button("Новая доска",()=>{const name=prompt("Название доски проекта");if(name)return op({action:"board-create",name});}),
       button("Добавить статус",()=>{const name=prompt("Название статуса");if(name)return op({action:"status-create",board:boardId,name});}));
   }
   const t=edit||{},title=input("Название"),due=input("Срок","date"),who=select([["","Без исполнителя"],...data.members.map(m=>[m.id,m.name])],t.assignee||""),stage=select(stages.map(s=>[s,s]),t.stage||stages[0]);
   title.value=t.title||"";due.value=t.due||"";
   if(data.me.role!=="guest")form(main,[title,due,who,stage],edit?"Сохранить":"Добавить",async()=>{const fields={action:"task",board:boardId,id:t.id,revision:t.revision,title:title.value,due:due.value,assignee:Number(who.value),stage:stage.value};edit=null;await op(fields);});
   if(edit?.id)taskDetails(main,edit);
   main.append(button(mine?"Показать все":"Мои задачи",()=>{mine=!mine;render();}));
   const lanes=node("div");lanes.className="lanes";main.append(lanes);
   for(const status of stages){const lane=node("section");lane.append(node("h2",status));lanes.append(lane);
     if(["owner","admin"].includes(data.me.role)){
       const controls=node("details");controls.append(node("summary","Настроить статус"));lane.append(controls);
       for(const [delta,label] of [[-1,"Влево"],[1,"Вправо"]])controls.append(button(label,()=>op({action:"status-move",board:boardId,name:status,delta})));
       if(stages.length>1){const options=stages.filter(s=>s!==status);const target=select(options.map(s=>[s,s]),options[0]);target.setAttribute("aria-label","Куда переместить задачи");controls.append(target,button("Удалить статус",()=>confirm("Перенести задачи в «"+target.value+"» и удалить статус «"+status+"»?")&&op({action:"status-remove",board:boardId,name:status,target:target.value})));}
     }
     for(const task of data.tasks.filter(t=>(t.board||1)===boardId && t.stage===status && (!mine||t.assignee===data.me.id))){const row=node("article",task.title);row.append(node("time",[task.due,task.assignee&&name(task.assignee)].filter(Boolean).join(" · ")));row.append(button("Открыть",()=>{edit=task;render();}));lane.append(row);}}
 }else if(page==="alerts"){
   if("Notification" in window){
     const toggle=type=>"sova.notify."+data.me.id+"."+type;
     for(const [kind,label] of [["room","Чаты"],["task","Задачи"]]){
       const enabled=localStorage.getItem(toggle(kind))==="1";
       main.append(button(label+(enabled?" · отключить системные уведомления":" · включить системные уведомления"),async()=>{
         if(!enabled && await Notification.requestPermission()!=="granted"){notice.textContent="Разрешение на уведомления не получено";return;}
         localStorage.setItem(toggle(kind),enabled?"0":"1");render();
       }));
     }
   }
   for(const a of data.alerts){const row=node("article",a.body);row.append(button(a.seen?"Открыть":"Прочитать",async()=>{await op({action:"seen",id:a.id});if(a.kind==="room")room=a.target;else edit=data.tasks.find(t=>t.id===a.target);location.hash=a.kind==="room"?"chat":"board";}));main.append(row);}
 }else{
   const visibleRooms=data.rooms.filter(r=>showArchived||!data.archived.some(a=>a.room===r.id));
   if(!visibleRooms.some(r=>r.id===room))room=visibleRooms[0]?.id;
   main.append(button(showArchived?"Скрыть архив":"Показать архив",()=>{showArchived=!showArchived;render();}));
   const rooms=select(visibleRooms.map(r=>[r.id,r.name+(r.unread?" · "+r.unread+" непрочит.":"")]),room);rooms.onchange=()=>{room=Number(rooms.value);reply=null;older=[];render();};main.append(rooms);
   if(room){for(const [action,rows,on,off] of [["mute",data.muted,"Включить уведомления","Без звука"],["archive",data.archived,"Из архива","В архив"]]){
     const enabled=rows.some(r=>r.room===room);main.append(button(enabled?on:off,()=>op({action,room,enabled:!enabled})));}
     if(["admin","owner"].includes(data.me.role))main.append(button("Переименовать",()=>{const name=prompt("Название");if(name)return op({action:"rename",room,name});}));
   }
   const search=input("Поиск сообщений");search.value=query;main.append(search);
   const list=node("div");main.append(list);
   function historyList(){list.replaceChildren();for(const m of Array.from(new Map([...older,...data.messages].map(m=>[m.id,m])).values()).sort((a,b)=>a.id-b.id).filter(m=>m.room===room && m.body.toLowerCase().includes(query.toLowerCase()))){const row=node("article",name(m.user)+" · "+m.body);row.append(node("time",new Date(m.created*1000).toLocaleString()+(m.reply?" · Ответ #"+m.reply:"")),button("Ответить",()=>{reply=m.id;render();}));if(data.me.role!=="guest")row.append(button("В задачу",()=>{if(confirm("Опубликовать текст сообщения на общей доске команды?")){edit={title:m.body.slice(0,300)};location.hash="board";}}));if(m.user===data.me.id)row.append(button("Править",()=>{const body=prompt("Сообщение",m.body);if(body)return op({action:"edit-message",id:m.id,body});}),button("Удалить",()=>confirm("Удалить сообщение?")&&op({action:"delete-message",id:m.id})));list.append(row);}}
   main.append(button("Найти в истории",async()=>{older=await api("/history?"+new URLSearchParams({room,q:query}));historyList();}),button("Ранее",async()=>{const ids=[...older,...data.messages].filter(m=>m.room===room).map(m=>m.id);const params={room,q:query};if(ids.length)params.before=Math.min(...ids);older=[...await api("/history?"+new URLSearchParams(params)),...older];historyList();}));
   historyList();search.oninput=()=>{query=search.value;historyList();};
   const latest=data.messages.filter(m=>m.room===room).at(-1);
   if(latest&&data.rooms.find(r=>r.id===room)?.unread)main.append(button("Отметить прочитанным",()=>op({action:"read-room",room,last:latest.id})));
   if(room)files(main,{room});
   const body=input(reply?"Ответ #"+reply:"Сообщение");form(main,[body],"Отправить",async()=>{const message={action:"message",body:body.value,room,reply};reply=null;await op(message);});
   if(data.me.role!=="guest"){const title=input("Название диалога"),people=select(data.members.filter(m=>m.id!==data.me.id).map(m=>[m.id,m.name]),"");people.multiple=true;form(main,[title,people],"Приватный чат",()=>op({action:"room",name:title.value,people:Array.from(people.selectedOptions,o=>Number(o.value))}));}
 }
}
let stream=null,retryTimer,retryDelay=1000,paintPending=false;
function closeStream(){stream?.close();stream=null;}
function cache(){try{localStorage.setItem("sova.snapshot",JSON.stringify(data));}catch{}}
function present(force){
 if(!force && main.querySelector("input:focus,textarea:focus,select:focus")){paintPending=true;return;}
 paintPending=false;render();
}
main.addEventListener("focusout",()=>setTimeout(()=>{if(paintPending)present(false);},0));
async function desktopAlerts(alerts){
 if(!("Notification" in window)||Notification.permission!=="granted"||!data)return;
 const user=data.me.id;
 await navigator.locks.request("sova.notice."+user,async()=>{
   const key="sova.notice.last."+user,previous=Number(localStorage.getItem(key)||0);
   const latest=alerts.reduce((n,a)=>Math.max(n,a.id),previous);
   localStorage.setItem(key,String(latest));
   for(const a of alerts.filter(x=>x.id>previous&&!x.seen)){
     if(localStorage.getItem("sova.notify."+user+"."+a.kind)!=="1")continue;
     const notification=new Notification("Sova",{body:"Новое уведомление",tag:"sova-"+user+"-"+a.id});
     notification.onclick=()=>{window.focus();location.hash="alerts";notification.close();};
   }
 });
}
function connect(){
 if(stream||!data||!navigator.onLine)return;
 const source=new EventSource("/events");stream=source;
 source.onmessage=e=>{
   if(source!==stream||!data)return;
   const delta=JSON.parse(e.data);
   if(delta.me&&delta.me.id!==data.me.id){closeStream();refresh(true);return;}
   const changed=Object.entries(delta).some(([k,v])=>JSON.stringify(data[k])!==JSON.stringify(v));
   if(delta.alerts)desktopAlerts(delta.alerts).catch(()=>{});
   Object.assign(data,delta);cache();
   if(changed)present(false);
   retryDelay=1000;
   if(queue().length&&!busy)flush();
 };
 source.addEventListener("revoked",()=>{closeStream();refresh(true);});
 source.onerror=()=>{if(stream===source){closeStream();scheduleRetry();}};
}
function scheduleRetry(){
 clearTimeout(retryTimer);
 if(!navigator.onLine)return;
 retryTimer=setTimeout(()=>refresh(false),retryDelay);
 retryDelay=Math.min(retryDelay*2,60000);
}
async function refresh(force=false){
 try{
   const fresh=await api("/state");
   if(data && data.me.id!==fresh.me.id){closeStream();older=[];edit=null;localStorage.removeItem(queueKey());}
   const changed=JSON.stringify(data)!==JSON.stringify(fresh);
   if(!data)localStorage.setItem("sova.notice.last."+fresh.me.id,String(fresh.alerts[0]?.id||0));
   data=fresh;cache();if(force||changed)present(force);
   connect();
 }catch(e){
   if(e.status===401){
     closeStream();clearTimeout(retryTimer);if(data)localStorage.removeItem(queueKey());
     localStorage.removeItem("sova.snapshot");older=[];edit=null;data=null;main.replaceChildren();login();
   }else{
     if(!data){try{data=JSON.parse(localStorage.getItem("sova.snapshot"));}catch{}}
     if(data && force)present(true);
     notice.textContent="Офлайн · изменения останутся в очереди";scheduleRetry();
   }
 }
}
window.onhashchange=render;
window.onoffline=()=>{closeStream();clearTimeout(retryTimer);};
window.ononline=async()=>{await refresh(true);await flush();};
refresh(true).then(flush);
function files(parent,scope) {
 for(const file of data.files.filter(f=>Object.entries(scope).every(([k,v])=>f[k]===v))){
   const link=node("a",file.name);link.href="/download/"+file.id;link.download=file.name;parent.append(link,node("br"));
 }
 if(scope.task&&["guest","task-guest"].includes(data.me.role))return;
 const picker=input("Вложение до 1 МБ","file");
 picker.onchange=async()=>{const f=picker.files[0];if(!f)return;if(f.size>1048576||!f.size){notice.textContent="Выберите файл от 1 байта до 1 МБ";return;}
   try{const bytes=new Uint8Array(await f.arrayBuffer());let text="";for(const b of bytes)text+=String.fromCharCode(b);
     await op({action:"file",...scope,name:f.name,content:btoa(text)});}catch(e){notice.textContent=e.message;}};
 parent.append(picker);
}
function taskDetails(parent,t){
 if(["admin","owner"].includes(data.me.role))parent.append(button("Пригласить только к этой задаче",async()=>{
   const result=await api("/op",{action:"task-invite",task:t.id,key:crypto.randomUUID()});
   const link=input("Одноразовая ссылка к задаче");link.readOnly=true;link.value=location.origin+"/#invite="+result.invite;parent.append(link);link.select();
 }));
 const scope={task:t.id};const section=node("aside");parent.append(section);
 section.append(node("h2",t.title),button("Закрыть",()=>{edit=null;render();}));
 const watching=data.watching.some(w=>w.task===t.id);
 section.append(button(watching?"Перестать наблюдать":"Наблюдать",()=>op({action:"watch",...scope,enabled:!watching})));
 for(const entry of data.checks.filter(i=>i.task===t.id)){const b=input(entry.title,"checkbox");b.checked=Boolean(entry.done);b.disabled=["guest","task-guest"].includes(data.me.role);b.onchange=()=>op({action:"check-done",...scope,id:entry.id,done:b.checked});const label=node("label",entry.title);label.prepend(b);section.append(label,node("br"));}
 if(!["guest","task-guest"].includes(data.me.role)){const title=input("Пункт чек-листа");form(section,[title],"Добавить пункт",()=>op({action:"check",...scope,title:title.value}));}
 for(const c of data.comments.filter(i=>i.task===t.id))section.append(node("article",(data.members.find(u=>u.id===c.user)?.name||"Участник")+" · "+c.body));
 const body=input("Комментарий или @имя");form(section,[body],"Комментарий",()=>op({action:"comment",...scope,body:body.value}));
 files(section,scope);
 for(const h of data.activity.filter(i=>i.task===t.id))section.append(node("time",new Date(h.created*1000).toLocaleString()+" · "+h.stage));
}

if("serviceWorker" in navigator)navigator.serviceWorker.register("/sw.js").catch(()=>{});
