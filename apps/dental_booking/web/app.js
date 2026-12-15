const dayInput = document.getElementById("day");
const slotsEl = document.getElementById("slots");
const slotsStatus = document.getElementById("slots-status");
const form = document.getElementById("book-form");
const formStatus = document.getElementById("form-status");
const selectedLabel = document.getElementById("selected-label");
const submitBtn = document.getElementById("submit-btn");
const successEl = document.getElementById("success");
const successDetail = document.getElementById("success-detail");
const bookAnother = document.getElementById("book-another");
const clinicNameEl = document.getElementById("clinic-name");
const hoursMeta = document.getElementById("hours-meta");

let selectedSlot = null;
let clinic = null;

function todayISO() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

function formatTime(iso) {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) {
    const part = String(iso).split("T")[1] || iso;
    return part.slice(0, 5);
  }
  return d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

function formatRange(starts, ends) {
  return `${formatTime(starts)} – ${formatTime(ends)}`;
}

async function api(path, options) {
  const res = await fetch(path, {
    headers: { Accept: "application/json", ...(options?.body ? { "Content-Type": "application/json" } : {}) },
    ...options,
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    const msg = data?.error?.message || `Request failed (${res.status})`;
    const err = new Error(msg);
    err.code = data?.error?.code;
    throw err;
  }
  return data;
}

async function loadClinic() {
  clinic = await api("/api/clinic");
  clinicNameEl.textContent = clinic.clinic_name;
  document.title = `${clinic.clinic_name} — Book a visit`;
  hoursMeta.textContent = `Open ${clinic.open_hour}:00–${clinic.close_hour}:00 · ${clinic.slot_minutes}-minute visits · ${clinic.timezone_label}`;
}

function setSlotsMessage(text, isError = false) {
  slotsStatus.hidden = !text;
  slotsStatus.textContent = text || "";
  slotsStatus.classList.toggle("error", isError);
}

function renderSlots(slots) {
  slotsEl.innerHTML = "";
  selectedSlot = null;
  form.hidden = true;
  formStatus.textContent = "";

  const open = slots.filter((s) => s.available);
  if (!slots.length) {
    setSlotsMessage("No slots for this day.");
    return;
  }
  if (!open.length) {
    setSlotsMessage("All times are taken. Try another day.");
  } else {
    setSlotsMessage("");
  }

  for (const slot of slots) {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.role = "option";
    btn.textContent = formatTime(slot.starts_at);
    btn.disabled = !slot.available;
    btn.setAttribute("aria-selected", "false");
    btn.title = slot.available ? formatRange(slot.starts_at, slot.ends_at) : "Booked";
    btn.addEventListener("click", () => selectSlot(slot, btn));
    slotsEl.appendChild(btn);
  }
}

function selectSlot(slot, btn) {
  selectedSlot = slot;
  for (const el of slotsEl.querySelectorAll("button")) {
    el.setAttribute("aria-selected", "false");
  }
  btn.setAttribute("aria-selected", "true");
  selectedLabel.textContent = `Selected: ${formatRange(slot.starts_at, slot.ends_at)}`;
  form.hidden = false;
  successEl.hidden = true;
  formStatus.textContent = "";
  form.querySelector('[name="patient_name"]').focus();
}

async function loadSlots() {
  const day = dayInput.value;
  if (!day) return;
  setSlotsMessage("Loading times…");
  slotsEl.innerHTML = "";
  form.hidden = true;
  try {
    const slots = await api(`/api/slots?day=${encodeURIComponent(day)}`);
    renderSlots(slots);
  } catch (err) {
    setSlotsMessage(err.message || "Could not load slots.", true);
  }
}

form.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!selectedSlot) return;
  formStatus.textContent = "";
  formStatus.classList.remove("error");
  submitBtn.disabled = true;
  const fd = new FormData(form);
  const body = {
    slot_id: selectedSlot.id,
    patient_name: String(fd.get("patient_name") || "").trim(),
    patient_phone: String(fd.get("patient_phone") || "").trim(),
    notes: String(fd.get("notes") || "").trim() || null,
  };
  const email = String(fd.get("patient_email") || "").trim();
  if (email) body.patient_email = email;

  try {
    const booking = await api("/api/bookings", {
      method: "POST",
      body: JSON.stringify(body),
    });
    form.hidden = true;
    successEl.hidden = false;
    const queued = booking.confirmation_queued
      ? "A confirmation is on its way."
      : "Your visit is saved; confirmation will follow when the clinic queue is online.";
    successDetail.textContent = `${booking.patient_name}, you're set for ${formatRange(
      booking.starts_at,
      booking.ends_at
    )}. ${queued}`;
    await loadSlots();
  } catch (err) {
    formStatus.textContent = err.message || "Booking failed.";
    formStatus.classList.add("error");
    if (err.code === "slot_taken") {
      await loadSlots();
    }
  } finally {
    submitBtn.disabled = false;
  }
});

bookAnother.addEventListener("click", () => {
  successEl.hidden = true;
  form.reset();
  loadSlots();
});

dayInput.addEventListener("change", loadSlots);

dayInput.min = todayISO();
dayInput.value = todayISO();

loadClinic()
  .then(loadSlots)
  .catch((err) => {
    setSlotsMessage(err.message || "Could not reach the clinic API.", true);
  });
