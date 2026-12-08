/* UWA India Campus ERP – front-end behaviour (vanilla JS + FullCalendar). */
(function () {
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
  const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const pad = (n) => String(n).padStart(2, '0');
  const localISO = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
  const user = (window.ERP && window.ERP.user) || {};

  async function api(url, opts = {}) {
    const res = await fetch(url, {
      method: opts.method || 'GET',
      headers: opts.body ? { 'Content-Type': 'application/json' } : {},
      body: opts.body ? JSON.stringify(opts.body) : undefined,
      credentials: 'same-origin',
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || `Request failed (${res.status})`);
    return data;
  }

  function toast(msg, kind = 'ok') {
    const t = $('#toast');
    t.textContent = msg;
    t.className = `toast ${kind}`;
    clearTimeout(t._h);
    t._h = setTimeout(() => t.classList.add('hidden'), 4000);
  }

  function formData(form) {
    return Object.fromEntries(new FormData(form).entries());
  }

  // ------------------------------------------------------------------ bell
  async function loadBell() {
    if (!user.id) return;
    try {
      const d = await api('/api/notifications');
      const badge = $('#bell-count');
      badge.textContent = d.unread;
      badge.classList.toggle('hidden', !d.unread);
      $('#bell-menu').innerHTML =
        (d.items.length ? d.items.slice(0, 8).map((n) =>
          `<a href="${esc(n.link || '/notifications')}" class="${n.is_read ? '' : 'unread'}"><b>${esc(n.title)}</b><br><span class="muted small">${esc(n.created_at.replace('T', ' '))}</span></a>`).join('')
          : '<p class="muted">No notifications</p>') +
        '<div class="row between"><a href="/notifications">See all / send reminder</a><a href="#" id="mark-all">Mark all read</a></div>';
      $('#mark-all').onclick = (e) => { e.preventDefault(); markAllRead().then(loadBell); };
    } catch (_) { /* ignore */ }
  }
  function markAllRead() { return api('/api/notifications/read', { method: 'POST', body: {} }); }
  if ($('#bell')) {
    $('#bell').addEventListener('click', (e) => {
      if (e.target.closest('#bell-menu')) return;
      $('#bell-menu').classList.toggle('hidden');
    });
    document.addEventListener('click', (e) => { if (!e.target.closest('#bell')) $('#bell-menu')?.classList.add('hidden'); });
    loadBell();
    setInterval(loadBell, 30000);
  }

  // -------------------------------------------------------------- calendar
  const ERPCal = { cal: null, lookups: null };

  ERPCal.mount = function (opts) {
    const el = document.getElementById(opts.el);
    const campuses = () => $$('.campus-filter').filter((c) => c.checked).map((c) => c.value);
    const includes = () => {
      const boxes = $$('.include-filter');
      return boxes.length ? boxes.filter((c) => c.checked).map((c) => c.value) : ['classes', 'academic', 'holidays'];
    };
    const canAct = ['faculty', 'hod', 'admin', 'coordinator'].includes(user.role) && opts.editable;

    const cal = new FullCalendar.Calendar(el, {
      initialView: opts.initialView,
      headerToolbar: { left: 'prev,next today', center: 'title', right: opts.views || 'timeGridDay,timeGridWeek,dayGridMonth,listWeek' },
      height: 'auto',
      nowIndicator: true,
      slotMinTime: '07:00:00',
      slotMaxTime: '21:00:00',
      slotDuration: '00:30:00',
      scrollTime: pad(Math.max(7, new Date().getHours() - 1)) + ':00:00',
      firstDay: 1,
      allDaySlot: true,
      eventTimeFormat: { hour: '2-digit', minute: '2-digit', hour12: false },
      slotLabelFormat: { hour: '2-digit', minute: '2-digit', hour12: false },
      selectable: canAct,
      selectMirror: true,
      eventStartEditable: false,
      eventDurationEditable: false,
      events: (info, ok, fail) => {
        const p = new URLSearchParams({ start: info.startStr, end: info.endStr, campuses: campuses().join(','), include: includes().join(',') });
        if ($('#mine-filter')?.checked) p.set('mine', '1');
        fetch(`${opts.feed}?${p}`, { credentials: 'same-origin' }).then((r) => r.json()).then(ok).catch(fail);
      },
      eventDidMount: (info) => {
        const p = info.event.extendedProps;
        if (p.kind === 'class') {
          info.el.title = `${p.code} – ${p.course}\nRoom: ${p.room}${p.building ? ', ' + p.building : ''} (${p.campus})\nFaculty: ${p.faculty}\nEnrolled students: ${p.enrolled}${p.status === 'rescheduled' ? '\n(rescheduled)' : ''}`;
        } else if (p.description) {
          info.el.title = p.description;
        }
      },
      eventClick: (info) => onEventClick(info.event),
      eventDrop: (info) => onMove(info),
      eventResize: (info) => onMove(info),
      select: (info) => {
        if (user.role === 'coordinator') openRequest(info.start, info.end);
        else if (['faculty', 'hod', 'admin'].includes(user.role)) ERPCal.openSchedule(info.start, info.end);
        cal.unselect();
      },
    });
    // per-event editability comes from the server ("editable" on each event)
    if (opts.editable) { cal.setOption('eventStartEditable', true); cal.setOption('eventDurationEditable', true); }
    cal.render();
    ERPCal.cal = cal;
    $$('.campus-filter, .include-filter, #mine-filter').forEach((c) => c.addEventListener('change', () => cal.refetchEvents()));
    if (opts.hoverFree) enableHoverFree(el);
  };

  async function onMove(info) {
    const ev = info.event;
    if (!ev.extendedProps.can_edit) { info.revert(); return; }
    const end = ev.end || new Date(ev.start.getTime() + 3600e3);
    try {
      await api(`/api/sessions/${ev.extendedProps.session_id}`, { method: 'PUT', body: { start: localISO(ev.start), end: localISO(end) } });
      toast(`${ev.extendedProps.code} rescheduled – notifications sent`);
      ERPCal.cal.refetchEvents();
    } catch (e) { info.revert(); toast(e.message, 'error'); }
  }

  function onEventClick(ev) {
    const p = ev.extendedProps;
    if (p.kind === 'class' && p.can_edit && $('#session-dlg')) { openEdit(ev); return; }
    const dlg = $('#detail-dlg');
    let html;
    if (p.kind === 'class') {
      html = `<h3 style="color:var(--${p.campus.toLowerCase()})">${esc(p.code)} – ${esc(p.course)}</h3>
        <p><b>Room:</b> ${esc(p.room)}${p.building ? ', ' + esc(p.building) : ''} (${esc(p.campus)} campus)<br>
        <b>Faculty:</b> ${esc(p.faculty)}<br><b>Enrolled students:</b> ${esc(p.enrolled)}<br><b>Time:</b> ${esc(localISO(ev.start).replace('T', ' '))} – ${esc(localISO(ev.end).slice(11))}
        ${p.status === 'rescheduled' ? '<br><span class="pill pending">rescheduled</span>' : ''}</p>`;
      if (user.role === 'coordinator') html += `<button class="btn small" id="req-this">Request time from ${esc(p.faculty)}</button>`;
    } else if (p.kind === 'request') {
      html = `<h3>${esc(ev.title)}</h3><p>${esc(p.purpose)}<br><span class="muted">Coordinator: ${esc(p.coordinator)}</span></p>`;
    } else {
      html = `<h3>${esc(ev.title)}</h3><p><span class="pill ${esc(p.kind)}">${esc(p.kind)}</span> ${esc(p.description || '')}</p>`;
    }
    if (!dlg) { alert(ev.title); return; }
    $('#detail-body').innerHTML = html;
    dlg.showModal();
    $('#req-this')?.addEventListener('click', () => { dlg.close(); openRequest(null, null, p.faculty_id); });
  }

  // ----------------------------------------------------------- scheduling
  async function lookups() {
    if (!ERPCal.lookups) ERPCal.lookups = await api('/api/lookups');
    return ERPCal.lookups;
  }

  function fillRooms(campus, selected) {
    const sel = $('#session-form [name=room_id]');
    sel.innerHTML = ERPCal.lookups.rooms.filter((r) => r.campus === campus)
      .map((r) => `<option value="${r.id}" ${r.id === selected ? 'selected' : ''}>${esc(r.name)}${r.capacity ? ` (${r.capacity})` : ''}${r.building ? ' – ' + esc(r.building) : ''}</option>`).join('');
  }

  function setTimes(form, start, end) {
    form.date.value = localISO(start).slice(0, 10);
    form.start_time.value = localISO(start).slice(11);
    form.end_time.value = localISO(end).slice(11);
  }

  ERPCal.openSchedule = async function (start, end) {
    const L = await lookups();
    const form = $('#session-form');
    form.reset();
    form.session_id.value = '';
    $('#session-dlg-title').textContent = 'Schedule a class';
    $('#session-dlg').classList.add('mode-new'); $('#session-dlg').classList.remove('mode-edit');
    $('#session-error').textContent = '';
    if (!L.courses.length) { toast('No courses are assigned to you yet – ask HoD to import courses.', 'error'); return; }
    form.course_id.innerHTML = L.courses.map((c) => `<option value="${c.id}" data-campus="${c.campus}">${esc(c.code)} – ${esc(c.name)} (${c.campus}${c.faculty_name ? ', ' + esc(c.faculty_name) : ''})</option>`).join('');
    const syncCampus = () => { const c = form.course_id.selectedOptions[0].dataset.campus; form.campus.value = c; fillRooms(c); };
    form.course_id.onchange = syncCampus;
    syncCampus();
    if (!start) { start = new Date(); start.setMinutes(0, 0, 0); start.setHours(start.getHours() + 1); }
    if (!end || end - start < 30 * 60e3 || start.getDate() !== end.getDate()) end = new Date(start.getTime() + 3600e3);
    setTimes(form, start, end);
    $('#session-dlg').showModal();
  };

  async function openEdit(ev) {
    await lookups();
    const p = ev.extendedProps;
    const form = $('#session-form');
    form.reset();
    form.session_id.value = p.session_id;
    $('#session-dlg-title').textContent = `Reschedule ${p.code} – ${p.course} (${p.faculty})`;
    $('#session-dlg').classList.add('mode-edit'); $('#session-dlg').classList.remove('mode-new');
    $('#session-error').textContent = '';
    form.campus.value = p.campus;
    fillRooms(p.campus, p.room_id);
    setTimes(form, ev.start, ev.end);
    $('#session-dlg').showModal();
  }

  if ($('#session-form')) {
    const form = $('#session-form');
    form.campus.addEventListener('change', () => fillRooms(form.campus.value));
    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = formData(form);
      const payload = { room_id: d.room_id, start: `${d.date}T${d.start_time}`, end: `${d.date}T${d.end_time}` };
      try {
        if (d.session_id) {
          await api(`/api/sessions/${d.session_id}`, { method: 'PUT', body: { ...payload, reason: d.reason } });
          toast('Class rescheduled – notifications sent');
        } else {
          const r = await api('/api/sessions', { method: 'POST', body: { ...payload, course_id: d.course_id, repeat_weeks: d.repeat_weeks, notes: d.notes } });
          toast(`${r.created.length} class(es) scheduled`);
        }
        $('#session-dlg').close();
        ERPCal.cal.refetchEvents();
      } catch (err) { $('#session-error').textContent = err.message; }
    });
    $('#cancel-class-btn').addEventListener('click', async () => {
      const id = form.session_id.value;
      if (!id || !confirm('Cancel this class? HoD Academic will be notified.')) return;
      try {
        await api(`/api/sessions/${id}`, { method: 'DELETE', body: { reason: form.reason.value } });
        $('#session-dlg').close(); toast('Class cancelled'); ERPCal.cal.refetchEvents();
      } catch (err) { $('#session-error').textContent = err.message; }
    });
  }

  // ------------------------------------------------------ club requests
  async function openRequest(start, end, facultyId) {
    const L = await lookups();
    const form = $('#request-form');
    form.reset();
    $('#request-error').textContent = '';
    form.faculty_id.innerHTML = L.faculty.map((f) => `<option value="${f.id}" ${f.id === facultyId ? 'selected' : ''}>${esc(f.name)} — ${f.campus}${f.department ? ', ' + esc(f.department) : ''}</option>`).join('');
    if (start) { form.start.value = localISO(start); form.end.value = localISO(end); }
    $('#request-dlg').showModal();
  }
  async function submitRequest(form, errEl) {
    try {
      await api('/api/requests', { method: 'POST', body: formData(form) });
      toast('Request sent – the faculty member has been notified');
      return true;
    } catch (err) { if (errEl) errEl.textContent = err.message; else toast(err.message, 'error'); return false; }
  }
  $('#request-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (await submitRequest(e.target, $('#request-error'))) { $('#request-dlg').close(); ERPCal.cal.refetchEvents(); }
  });
  $('#request-page-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    if (await submitRequest(e.target)) location.reload();
  });
  $('#check-free-btn')?.addEventListener('click', async () => {
    const f = $('#request-page-form');
    const out = $('#check-free-result');
    if (!f.start.value || !f.end.value) { out.textContent = 'Pick a time first.'; return; }
    try {
      const d = await api(`/api/faculty/free?start=${f.start.value}&end=${f.end.value}`);
      const busy = d.busy.find((b) => String(b.id) === f.faculty_id.value);
      out.innerHTML = busy ? `<span class="error">Busy: ${esc(busy.reasons.join('; '))}</span>` : '<span class="ok">✓ Free at that time</span>';
      if (d.holidays.length) out.innerHTML += `<br><span class="error">Holiday: ${esc(d.holidays.join(', '))}</span>`;
    } catch (err) { out.textContent = err.message; }
  });

  // ------------------------------------------- HoD: hover → free faculty
  function renderFree(d, compact) {
    const dot = (c) => `<i class="dot" style="background:var(--${String(c).toLowerCase()}, #888)"></i>`;
    let h = '';
    if (d.holidays.length) h += `<div class="error">Holiday: ${esc(d.holidays.join(', '))}</div>`;
    h += `<div><b>Free (${d.free.length})</b></div><ul>` +
      (d.free.map((f) => `<li>${dot(f.campus)}${esc(f.name)} <span class="muted">${esc(f.department || '')}</span></li>`).join('') || '<li class="muted">Nobody</li>') + '</ul>';
    if (d.busy.length) {
      h += `<div><b>Busy (${d.busy.length})</b></div><ul class="busy">` +
        d.busy.slice(0, compact ? 6 : 99).map((f) => `<li>${dot(f.campus)}${esc(f.name)}: <span class="muted">${esc(f.reasons.join('; '))}</span></li>`).join('') +
        (compact && d.busy.length > 6 ? `<li class="muted">+${d.busy.length - 6} more</li>` : '') + '</ul>';
    }
    return h;
  }

  function enableHoverFree(el) {
    const tip = $('#free-tip');
    const cache = new Map();
    let key = null, timer = null;
    el.addEventListener('mouseleave', () => { tip.classList.add('hidden'); key = null; });
    el.addEventListener('mousemove', (e) => {
      if (e.target.closest('.fc-header-toolbar, .fc-col-header')) { tip.classList.add('hidden'); key = null; return; }
      let date = null, time = null;
      for (const node of document.elementsFromPoint(e.clientX, e.clientY)) {
        if (!date) { const c = node.closest?.('td[data-date]'); if (c) date = c.dataset.date; }
        if (!time) { const s = node.closest?.('td.fc-timegrid-slot[data-time]'); if (s) time = s.dataset.time.slice(0, 5); }
      }
      if (!date) { tip.classList.add('hidden'); key = null; return; }
      const allDay = !time;
      let start, end, label;
      if (allDay) { start = `${date}T08:00`; end = `${date}T18:00`; label = `${date} (08:00–18:00)`; }
      else {
        const [h, m] = time.split(':').map(Number);
        const em = h * 60 + m + 30;
        start = `${date}T${time}`; end = `${date}T${pad(Math.floor(em / 60))}:${pad(em % 60)}`;
        label = `${date} ${time}–${end.slice(11)}`;
      }
      tip.style.left = Math.min(e.clientX + 16, window.innerWidth - 340) + 'px';
      tip.style.top = Math.min(e.clientY + 16, window.innerHeight - 260) + 'px';
      const campus = $$('.campus-filter').filter((c) => c.checked).map((c) => c.value);
      const cQ = campus.length === 1 ? campus[0] : '';
      const k = `${start}|${end}|${cQ}`;
      if (k === key) return;
      key = k;
      tip.classList.remove('hidden');
      const show = (d) => { if (key === k) tip.innerHTML = `<div class="tip-h">Faculty availability · ${esc(label)}</div>` + renderFree(d, true); };
      if (cache.has(k)) { show(cache.get(k)); return; }
      tip.innerHTML = `<div class="tip-h">${esc(label)}</div><span class="muted">Checking…</span>`;
      clearTimeout(timer);
      timer = setTimeout(async () => {
        try { const d = await api(`/api/faculty/free?start=${start}&end=${end}&campus=${cQ}`); cache.set(k, d); show(d); }
        catch (err) { tip.textContent = err.message; }
      }, 150);
    });
    // calendar changes invalidate the cache
    ERPCal.cal.on('eventsSet', () => cache.clear());
  }

  $('#free-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const d = formData(e.target);
    try {
      const r = await api(`/api/faculty/free?start=${d.start}&end=${d.end}&campus=${d.campus}`);
      $('#free-result').innerHTML = renderFree(r, false);
    } catch (err) { $('#free-result').textContent = err.message; }
  });

  // ---------------------------------------------------- "happening now"
  ERPCal.refreshNow = function (ms) {
    const clock = $('#now-clock');
    const tick = () => { if (clock) clock.textContent = new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' }); };
    tick();
    setInterval(async () => {
      tick();
      try {
        const items = await api('/api/now');
        $('#now-list').innerHTML = ['Mumbai', 'Chennai'].map((campus) => {
          const list = items.filter((i) => i.campus === campus);
          return `<h4 class="campus-h" style="color:var(--${campus.toLowerCase()})">${campus} campus</h4>` +
            (list.length ? '<ul>' + list.map((c) => `<li style="border-left-color:var(--${campus.toLowerCase()})"><b>${esc(c.code)}</b> ${esc(c.course_name)}<br><span class="muted">Room ${esc(c.room_name)}${c.building ? ', ' + esc(c.building) : ''} · ${c.start.slice(11)}–${c.end.slice(11)} · ${esc(c.faculty_name)}</span></li>`).join('') + '</ul>'
              : '<p class="muted">No classes in session.</p>');
        }).join('');
      } catch (_) { /* ignore */ }
    }, ms);
  };

  // ---------------------------------------------------- other pages
  const ERP = window.ERP;
  ERP.markAllRead = markAllRead;
  ERP.respond = async (id, decision) => {
    const note = prompt(decision === 'approve' ? 'Optional note to the coordinator:' : 'Reason for declining (optional):');
    if (note === null) return;
    try { await api(`/api/requests/${id}/respond`, { method: 'POST', body: { decision, note } }); location.reload(); }
    catch (err) { toast(err.message, 'error'); }
  };
  ERP.withdraw = async (id) => {
    if (!confirm('Withdraw this request?')) return;
    try { await api(`/api/requests/${id}/withdraw`, { method: 'POST', body: {} }); location.reload(); }
    catch (err) { toast(err.message, 'error'); }
  };
  ERP.deleteCalEvent = async (id) => {
    if (!confirm('Delete this calendar entry?')) return;
    try { await api(`/api/calendar-events/${id}`, { method: 'DELETE' }); location.reload(); }
    catch (err) { toast(err.message, 'error'); }
  };
  $('#cal-event-form')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try { await api('/api/calendar-events', { method: 'POST', body: formData(e.target) }); location.reload(); }
    catch (err) { toast(err.message, 'error'); }
  });

  const tt = $('#target-type');
  if (tt) {
    const sync = () => $$('.target').forEach((l) => l.classList.toggle('hidden', l.dataset.for !== tt.value));
    tt.addEventListener('change', sync); sync();
    $('#reminder-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      const d = formData(e.target);
      const body = { title: d.title, body: d.body, remind_at: d.remind_at, target_type: d.target_type,
        target_value: d[`target_value_${d.target_type}`] };
      try { await api('/api/reminders', { method: 'POST', body }); toast('Reminder scheduled'); setTimeout(() => location.reload(), 600); }
      catch (err) { toast(err.message, 'error'); }
    });
  }

  window.ERPCal = ERPCal;
})();
