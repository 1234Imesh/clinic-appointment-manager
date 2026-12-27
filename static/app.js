const $ = (id) => document.getElementById(id);
const form = $("form");
let editing = null;      // the appointment being changed, or null for a new one
let loadCount = 0;       // used to ignore replies that arrive out of order
let slotCount = 0;

// Local date as YYYY-MM-DD. toISOString() would give the UTC date instead.
const isoDay = (d) =>
  [d.getFullYear(), d.getMonth() + 1, d.getDate()].map((n) => String(n).padStart(2, "0")).join("-");

async function api(path, method = "GET", body) {
  const res = await fetch("/api/" + path, {
    method,
    headers: body ? { "Content-Type": "application/json" } : {},
    body: body && JSON.stringify(body),
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || "Something went wrong. Please try again.");
  return data;
}

// Build elements with textContent, so patient text is never treated as HTML.
function el(tag, className, ...children) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  node.append(...children);
  return node;
}

function row(a) {
  const label = a.status[0].toUpperCase() + a.status.slice(1);
  const day = new Date(a.starts).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
  const buttons = el("div", "buttons");
  const add = (text, fn) => {
    const b = el("button", "", text);
    b.setAttribute("aria-label", `${text}: ${a.patient}, ${a.starts.slice(11)}`);
    b.onclick = fn;
    buttons.append(b);
  };
  if (a.status === "booked") {
    add("Edit", () => openForm(a));
    if (new Date(a.starts) <= new Date()) add("Complete", () => setStatus(a, "completed"));
    add("Cancel", () => setStatus(a, "cancelled"));
  } else {
    add("Undo", () => setStatus(a, "booked"));
  }
  return el("li", a.status,
    el("div", "when", `${a.starts.slice(11)}–${a.ends.slice(11)}`, el("small", "", day)),
    el("div", "",
      el("div", "name", el("span", "", a.patient), el("span", "tag", label)),
      el("div", "sub", `${a.doctor}, ${a.specialty} · ${a.phone}`),
      ...(a.reason ? [el("div", "sub", a.reason)] : [])),
    buttons);
}

async function load() {
  const mine = ++loadCount;
  const query = new URLSearchParams({
    date: $("f-date").value, doctor_id: $("f-doctor").value,
    status: $("f-status").value, q: $("f-q").value,
  });
  try {
    const items = await api("appointments?" + query);
    if (mine !== loadCount) return;
    $("list").replaceChildren(...items.map(row));
    $("summary").textContent = items.length
      ? `${items.length} appointment${items.length === 1 ? "" : "s"}`
      : "No appointments match. Change the filters or add a new one.";
  } catch (e) {
    if (mine === loadCount) $("summary").textContent = e.message;
  }
}

async function setStatus(a, status) {
  try {
    await api(`appointments/${a.id}/status`, "PATCH", { status });
    await load();
  } catch (e) {
    $("summary").textContent = e.message;
  }
}

async function loadSlots(keep) {
  const mine = ++slotCount;
  const { date, doctor_id, duration, time } = form.elements;
  const wanted = keep || time.value;
  time.replaceChildren();
  if (!date.value) return;
  try {
    const free = await api("slots?" + new URLSearchParams({
      date: date.value, doctor_id: doctor_id.value, duration: duration.value, ignore: editing?.id || 0,
    }));
    if (mine !== slotCount) return;
    time.replaceChildren(...(free.length ? free.map((t) => new Option(t)) : [new Option("No free times", "")]));
    if (free.includes(wanted)) time.value = wanted;
  } catch (e) {
    $("error").textContent = e.message;
  }
}

function openForm(a = null) {
  editing = a;
  form.reset();
  $("error").textContent = "";
  $("form-title").textContent = a ? "Change appointment" : "New appointment";
  const f = form.elements;
  f.date.min = isoDay(new Date());
  f.date.value = a ? a.starts.slice(0, 10) : $("f-date").value;
  if (f.date.value < f.date.min) f.date.value = f.date.min;
  if (a) {
    for (const key of ["patient", "phone", "reason", "doctor_id"]) f[key].value = a[key];
    f.duration.value = (new Date(a.ends) - new Date(a.starts)) / 60000;
  } else if ($("f-doctor").value) {
    f.doctor_id.value = $("f-doctor").value;
  }
  loadSlots(a?.starts.slice(11));
  $("dialog").showModal();
}

form.onsubmit = async (event) => {
  event.preventDefault();
  if (!form.elements.time.value) {
    $("error").textContent = "There are no free times that day. Choose another date.";
    return;
  }
  const save = form.querySelector(".primary");
  const { date, time, ...rest } = Object.fromEntries(new FormData(form));
  save.disabled = true;               // stops a double click booking twice
  try {
    const body = { ...rest, starts: `${date}T${time || ""}` };
    await api(editing ? `appointments/${editing.id}` : "appointments", editing ? "PUT" : "POST", body);
    if ($("f-date").value) $("f-date").value = date;
    $("dialog").close();
    await load();
  } catch (e) {
    $("error").textContent = e.message;
  } finally {
    save.disabled = false;
  }
};

for (const name of ["date", "doctor_id", "duration"]) form.elements[name].onchange = () => loadSlots();
for (const id of ["f-date", "f-doctor", "f-status", "f-q"]) $(id).oninput = load;
const shift = (days) => {
  const d = $("f-date").value ? new Date($("f-date").value + "T12:00") : new Date();
  d.setDate(d.getDate() + days);
  $("f-date").value = isoDay(d);
  load();
};
$("prev").onclick = () => shift(-1);
$("next").onclick = () => shift(1);
$("all").onclick = () => { $("f-date").value = ""; load(); };
$("new").onclick = () => openForm();
$("close").onclick = () => $("dialog").close();

(async () => {
  $("f-date").value = isoDay(new Date());
  const doctors = await api("doctors");
  $("f-doctor").append(new Option("All doctors", ""), ...doctors.map((d) => new Option(d.name, d.id)));
  form.elements.doctor_id.append(...doctors.map((d) => new Option(`${d.name} (${d.specialty})`, d.id)));
  load();
})();
