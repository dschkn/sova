// SPDX-License-Identifier: MPL-2.0
window.addEventListener("DOMContentLoaded", () => {
  const { cal } = ChromeUtils.importESModule("resource:///modules/calendar/calUtils.sys.mjs");
  const byId = name => document.getElementById("sova-" + name);
  const make = (tag, text) => {
    const element = document.createElementNS("http://www.w3.org/1999/xhtml", tag);
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const stages = new Map([
    ["INBOX", "Входящие"], ["NEEDS-ACTION", "К выполнению"], ["IN-PROCESS", "В работе"],
    ["HOLD", "На паузе"], ["REVIEW", "На проверке"], ["COMPLETED", "Готово"], ["CANCELLED", "Отменено"],
  ]);
  const panel = document.getElementById("calendar-task-box");
  const active = () => !panel.collapsed && !panel.hidden;
  let selected;
  byId("search").value = Services.prefs.getStringPref("sova.board.query", "");
  let tasks = [], calendars = [], generation = 0, timer, dragging;
  const saving = new Set();
  const itemKey = task => JSON.stringify([task.calendar.id, task.id]);
  const stageOf = task => task.isCompleted ? "COMPLETED" :
    task.status !== "CANCELLED" && stages.has(task.getProperty("X-SOVA-STAGE")) ? task.getProperty("X-SOVA-STAGE") : stages.has(task.status) ? task.status : task.percentComplete > 0 ? "IN-PROCESS" : "NEEDS-ACTION";
  const writable = calendar => cal.acl.isCalendarWritable(calendar);
  const editable = task => writable(task.calendar) && cal.acl.userCanModifyItem(task) && !task.recurrenceInfo;
  const option = (label, value) => {
    const node = make("option", label);
    node.value = value;
    return node;
  };
  async function refresh() {
    if (!active()) return;
    const token = ++generation;
    calendars = cal.manager.getCalendars().filter(c =>
      !c.getProperty("disabled") && c.getProperty("capabilities.tasks.supported") !== false);
    const current = Services.prefs.getStringPref("sova.board.calendar", "");
    byId("calendar").replaceChildren(option("Все календари", ""), ...calendars.map(c => option(c.name, c.id)));
    if (calendars.some(c => c.id === current)) byId("calendar").value = current;
    updateNewButton();
    const flags = Ci.calICalendar.ITEM_FILTER_TYPE_TODO | Ci.calICalendar.ITEM_FILTER_COMPLETED_ALL;
    const results = await Promise.allSettled(calendars.map(c => c.getItemsAsArray(flags, 0, null, null)));
    if (generation !== token || !active()) return;
    tasks = results.flatMap(r => r.status === "fulfilled" ? r.value : []);
    const failed = calendars.filter((c,i) => results[i].status === "rejected");
    byId("message").textContent = failed.length ? "Не удалось загрузить: " + failed.map(c => c.name).join(", ") : "";
    render();
  }
  function creationCalendar() {
    return calendars.find(c => (!byId("calendar").value || c.id === byId("calendar").value) &&
      writable(c) && cal.acl.userCanAddItemsToCalendar(c));
  }
  function updateNewButton() {
    byId("new").disabled = false;
    byId("new").textContent = creationCalendar() ? "＋ Новая задача" : "＋ Личная задача";
  }
  async function move(task, stage, rank = null) {
    const key = itemKey(task);
    if (!editable(task) || saving.has(key) || (stageOf(task) === stage && rank === null)) return;
    saving.add(key);
    try {
      const fresh = await task.calendar.getItem(task.id);
      if (!fresh || !editable(fresh) || fresh.icalString !== task.icalString)
        throw new Error("Задача изменилась. Обнови доску и повтори перенос.");
      const next = fresh.clone();
      next.isCompleted = stage === "COMPLETED";
      next.status = ({INBOX:"NEEDS-ACTION", HOLD:"IN-PROCESS", REVIEW:"IN-PROCESS"})[stage] || stage;
      next.setProperty("X-SOVA-STAGE", stage);
      if (rank !== null) next.setProperty("X-SOVA-RANK", String(rank));
      if (stage === "IN-PROCESS") next.percentComplete = fresh.percentComplete > 0 && fresh.percentComplete < 100 ? fresh.percentComplete : 50;
      await fresh.calendar.modifyItem(next, fresh);
      await refresh();
    } catch (error) {
      await refresh();
      byId("message").textContent = "Изменение не сохранено. " + error.message;
    } finally { saving.delete(key); }
  }
  const rankOf = task => Number(task.getProperty("X-SOVA-RANK")) || 0;
  const sorted = items => items.sort((a,b) => rankOf(a)-rankOf(b) || itemKey(a).localeCompare(itemKey(b)));
  function reorder(task, delta) {
    const peers = sorted(tasks.filter(t => stageOf(t) === stageOf(task)));
    const i = peers.findIndex(t => itemKey(t) === itemKey(task));
    const target = i + delta;
    if (target < 0 || target >= peers.length) return;
    // Assign distinct ranks to the affected range, including previously unranked tasks.
    const ordered = peers.slice();
    ordered.splice(i,1); ordered.splice(target,0,task);
    return saveOrder(ordered);
  }
  async function saveOrder(ordered) {
    for (let i=0;i<ordered.length;i++) {
      const t=ordered[i];
      if (editable(t) && rankOf(t)!==(i+1)*1024) await move(t, stageOf(t), (i+1)*1024);
    }
  }
  function inspect(task) {
    const aside = byId("inspector");
    aside.hidden = !task;
    aside.replaceChildren();
    if (!task) return;
    function action(label, fn, disabled=false) {
      const b=make("button", label); b.onclick=fn; b.disabled=disabled; aside.append(b);
    }
    action("Закрыть",()=>{selected=null; inspect(null);});
    aside.append(make("h2",task.title),make("p",task.calendar.name),make("p",stages.get(stageOf(task))),
      make("p","Срок · " + (task.dueDate ? cal.dtz.formatter.formatDateShort(task.dueDate) : "не задан")),
      make("p","Приоритет · " + (task.priority || "не задан")), make("p","Теги · " + (task.getCategories().join(", ") || "нет")),
      make("p",task.getProperty("DESCRIPTION") || ""));
    action("Открыть редактор",()=>modifyEventWithDialog(task,true));
    action("Выше",()=>reorder(task,-1),!editable(task));
    action("Ниже",()=>reorder(task,1),!editable(task));
    action("Удалить",async()=>{
      if (!window.confirm("Удалить задачу «"+task.title+"»?")) return;
      try { await task.calendar.deleteItem(task); await refresh(); }
      catch(e) { byId("message").textContent=String(e); }
    },!editable(task) || !cal.acl.userCanDeleteItemsFromCalendar(task.calendar));
  }
  function card(task) {
    const node = make("article");
    const title = make("button", task.title || "Без названия");
    title.className = "card-title";
    title.onclick = () => { selected = itemKey(task); inspect(task); };
    node.append(make("small", task.calendar.name), title);
    if (task.dueDate) node.append(make("time", cal.dtz.formatter.formatDateShort(task.dueDate)));
    const select = make("select");
    select.setAttribute("aria-label", "Статус: " + task.title);
    for (const [id, label] of stages) select.append(option(label, id));
    select.value = stageOf(task);
    select.disabled = !editable(task);
    select.onchange = () => move(task, select.value);
    node.append(select);
    node.draggable = editable(task);
    node.ondragstart = event => {
      dragging = task;
      event.dataTransfer.setData("application/x-sova-task", itemKey(task));
      event.dataTransfer.effectAllowed = "move";
    };
    node.ondrop = async event => {
      if (!dragging || itemKey(dragging)===itemKey(task)) return;
      event.preventDefault(); event.stopPropagation();
      const source=dragging;
      const peers=sorted(tasks.filter(t=>stageOf(t)===stageOf(task) && itemKey(t)!==itemKey(source)));
      const index=peers.findIndex(t=>itemKey(t)===itemKey(task));
      if (stageOf(source)!==stageOf(task)) await move(source, stageOf(task));
      const current=tasks.find(t=>itemKey(t)===itemKey(source));
      if (current && stageOf(current)===stageOf(task)) { peers.splice(index,0,current); await saveOrder(peers); }
    };
    node.ondragend = () => { dragging = null; };
    return node;
  }
  function render() {
    const query = byId("search").value.trim().toLocaleLowerCase();
    const filter = byId("calendar").value;
    const visible = tasks.filter(t => (!filter || t.calendar.id === filter) &&
      [t.title,...t.getCategories()].join(" ").toLocaleLowerCase().includes(query));
    inspect(visible.find(t=>itemKey(t)===selected));
    byId("columns").replaceChildren();
    for (const [id,label] of stages) {
      const entries = sorted(visible.filter(t => stageOf(t) === id));
      if (id === "CANCELLED" && !entries.length) continue;
      const lane = make("section");
      lane.dataset.stage = id;
      const heading = make("h2", label);
      heading.append(make("span", entries.length));
      lane.append(heading, ...entries.map(card));
      if (!entries.length) lane.append(make("p", "Пока пусто"));
      lane.ondragover = event => { if (dragging) event.preventDefault(); };
      lane.ondrop = event => {
        event.preventDefault();
        if (dragging) move(dragging, id);
        dragging = null;
      };
      byId("columns").append(lane);
    }
  }
  function queueRefresh() {
    if (!active()) return;
    clearTimeout(timer);
    timer = setTimeout(refresh, 80);
  }
  const observer = {
    QueryInterface: ChromeUtils.generateQI(["calIObserver", "calICalendarManagerObserver"]),
    onStartBatch() {}, onEndBatch: queueRefresh, onLoad: queueRefresh,
    onAddItem: queueRefresh, onModifyItem: queueRefresh, onDeleteItem: queueRefresh,
    onPropertyChanged: queueRefresh, onPropertyDeleting: queueRefresh, onError: queueRefresh,
    onCalendarRegistered: queueRefresh, onCalendarUnregistering: queueRefresh, onCalendarDeleting: queueRefresh,
  };
  cal.manager.addCalendarObserver(observer);
  cal.manager.addObserver(observer);
  const visibility = new MutationObserver(queueRefresh);
  visibility.observe(panel, {attributes:true, attributeFilter:["collapsed","hidden"]});
  window.addEventListener("unload",()=>{
    visibility.disconnect(); clearTimeout(timer);
    cal.manager.removeCalendarObserver(observer); cal.manager.removeObserver(observer);
  }, {once:true});
  queueRefresh();
  byId("refresh").onclick = refresh;
  byId("search").oninput = () => { Services.prefs.setStringPref("sova.board.query",byId("search").value); render(); };
  byId("calendar").onchange = () => { Services.prefs.setStringPref("sova.board.calendar",byId("calendar").value); updateNewButton(); render(); };
  byId("new").onclick = () => {
    try {
      let calendar = creationCalendar();
      if (!calendar) {
        calendar = calendars.find(c => c.type==="storage" && writable(c) && cal.acl.userCanAddItemsToCalendar(c));
        if (!calendar) {
          calendar = cal.manager.createCalendar("storage", Services.io.newURI("moz-storage-calendar://"));
          calendar.id=cal.getUUID(); calendar.name="Личные задачи"; cal.manager.registerCalendar(calendar);
        }
        Services.prefs.setStringPref("sova.board.calendar",calendar.id);
      }
      createTodoWithDialog(calendar);
    } catch(e) { byId("message").textContent=String(e); }
  };
  window.addEventListener("keydown", event => {
    if (event.metaKey && event.shiftKey && event.code === "KeyK") { event.preventDefault(); document.getElementById("tasksButton").click(); }
  }, true);
}, { once: true });
