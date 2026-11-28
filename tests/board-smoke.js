const {cal}=ChromeUtils.importESModule("resource:///modules/calendar/calUtils.sys.mjs");
const {CalTodo}=ChromeUtils.importESModule("resource:///modules/CalTodo.sys.mjs");
const calendar=cal.manager.createCalendar("storage",Services.io.newURI("moz-storage-calendar://"));
calendar.id=cal.getUUID();calendar.name="QA"; cal.manager.registerCalendar(calendar);
let todo=new CalTodo();todo.title="QA regression";todo.calendar=calendar;todo.dueDate=cal.createDateTime("20261205");
w.dump("QA: local calendar registered\n");
const stored=await calendar.addItem(todo);
const {setTimeout:delay}=ChromeUtils.importESModule("resource://gre/modules/Timer.sys.mjs");
const pause=()=>new Promise(r=>delay(r,100));
async function until(test){for(let n=0;n<50;n++){if(await test())return;await pause();}throw Error("Timeout: "+test);}
w.dump('QA: task stored; opening Tasks\n');
d.querySelector('#tasksButton').click();
w.dump('QA: Tasks activated\n');
const card=()=> Array.from(d.querySelectorAll('#sova-columns article')).find(a=>a.textContent.includes(todo.title));
await until(card);
w.dump("QA: card visible\n");
const stages=[];
for(const stage of ['IN-PROCESS','COMPLETED','NEEDS-ACTION']){
  w.dump("QA: transition "+stage+"\n");
  const sel=card().querySelector('select');sel.value=stage;sel.dispatchEvent(new w.Event('change'));
  await until(()=>card()?.closest('section').dataset.stage===stage);
  const result=await calendar.getItem(stored.id); stages.push([result.status,result.percentComplete,result.isCompleted]);
}
const search=d.querySelector('#sova-search');search.value='never matches';search.dispatchEvent(new w.Event('input'));
if(card())throw Error("Search did not filter the card");
return {stages, calendars:Array.from(d.querySelector('#sova-calendar').options).map(o=>o.label),nativeCreate:typeof w.createTodoWithDialog,newEnabled:!d.querySelector('#sova-new').disabled};
