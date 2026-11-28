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
    ["NEEDS-ACTION", "Запланировано"], ["IN-PROCESS", "В работе"],
    ["COMPLETED", "Готово"], ["CANCELLED", "Отменено"],
  ]);
  const dialog = byId("board");
  let tasks = [], calendars = [], generation = 0, timer, dragging;
  const saving = new Set();
  const itemKey = task => JSON.stringify([task.calendar.id, task.id]);
  const stageOf = task => task.isCompleted ? "COMPLETED" :
    stages.has(task.status) ? task.status : task.percentComplete > 0 ? "IN-PROCESS" : "NEEDS-ACTION";
  const writable = calendar => cal.acl.isCalendarWritable(calendar);
  const editable = task => writable(task.calendar) && cal.acl.userCanModifyItem(task) && !task.recurrenceInfo;
  const option = (label, value) => {
    const node = make("option", label);
    node.value = value;
    return node;
  };
  async function refresh() {
    if (!dialog.open) return;
    const token = ++generation;
    calendars = cal.manager.getCalendars().filter(c =>
      !c.getProperty("disabled") && c.getProperty("capabilities.tasks.supported") !== false);
    const current = byId("calendar").value;
    byId("calendar").replaceChildren(option("Все календари", ""), ...calendars.map(c => option(c.name, c.id)));
    if (calendars.some(c => c.id === current)) byId("calendar").value = current;
    updateNewButton();
    const flags = Ci.calICalendar.ITEM_FILTER_TYPE_TODO | Ci.calICalendar.ITEM_FILTER_COMPLETED_ALL;
    const results = await Promise.allSettled(calendars.map(c => c.getItemsAsArray(flags, 0, null, null)));
    if (generation !== token || !dialog.open) return;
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
    byId("new").disabled = calendars.length > 0 && !creationCalendar();
    byId("new").textContent = calendars.length ? "＋ Новая задача" : "＋ Создать локальный календарь";
  }
  async function move(task, stage) {
    const key = itemKey(task);
    if (!editable(task) || saving.has(key) || stageOf(task) === stage) return;
    saving.add(key);
    try {
      const fresh = await task.calendar.getItem(task.id);
      if (!fresh || !editable(fresh) || fresh.icalString !== task.icalString)
        throw new Error("Задача изменилась. Обнови доску и повтори перенос.");
      const next = fresh.clone();
      next.isCompleted = stage === "COMPLETED";
      next.status = stage;
      if (stage === "IN-PROCESS") next.percentComplete = fresh.percentComplete > 0 && fresh.percentComplete < 100 ? fresh.percentComplete : 50;
      await fresh.calendar.modifyItem(next, fresh);
      await refresh();
    } catch (error) {
      await refresh();
      byId("message").textContent = "Изменение не сохранено. " + error.message;
    } finally { saving.delete(key); }
  }
  function card(task) {
    const node = make("article");
    const title = make("button", task.title || "Без названия");
    title.className = "card-title";
    title.onclick = () => { dialog.close(); modifyEventWithDialog(task, true); };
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
    node.ondragend = () => { dragging = null; };
    return node;
  }
  function render() {
    const query = byId("search").value.trim().toLocaleLowerCase();
    const filter = byId("calendar").value;
    const visible = tasks.filter(t => (!filter || t.calendar.id === filter) &&
      (t.title || "").toLocaleLowerCase().includes(query));
    byId("columns").replaceChildren();
    for (const [id,label] of stages) {
      const entries = visible.filter(t => stageOf(t) === id);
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
    if (!dialog.open) return;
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
  function open() {
    if (dialog.open) return;
    byId("date").textContent = new Intl.DateTimeFormat("ru", {weekday:"long", day:"numeric", month:"long"}).format(new Date());
    dialog.showModal();
    cal.manager.addCalendarObserver(observer);
    cal.manager.addObserver(observer);
    refresh();
  }
  dialog.onclose = () => {
    ++generation;
    clearTimeout(timer);
    cal.manager.removeCalendarObserver(observer);
    cal.manager.removeObserver(observer);
  };
  byId("launch").onclick = open;
  byId("close").onclick = () => dialog.close();
  byId("refresh").onclick = refresh;
  byId("search").oninput = render;
  byId("calendar").onchange = () => { updateNewButton(); render(); };
  byId("new").onclick = () => {
    if (!calendars.length) {
      try {
        const local = cal.manager.createCalendar("storage", Services.io.newURI("moz-storage-calendar://"));
        local.id = cal.getUUID();
        local.name = "Личные задачи";
        cal.manager.registerCalendar(local);
        refresh();
      } catch (error) { byId("message").textContent = "Не удалось создать календарь. " + error.message; }
      return;
    }
    const calendar = creationCalendar();
    if (calendar) { dialog.close(); createTodoWithDialog(calendar); }
  };
  window.addEventListener("keydown", event => {
    if (event.metaKey && event.shiftKey && event.code === "KeyK") { event.preventDefault(); open(); }
  }, true);
}, { once: true });
