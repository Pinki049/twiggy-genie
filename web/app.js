const $ = (id) => document.getElementById(id);
const ALLERGENS = ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"];
const STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"];
let mode = "login", profile = null, stream = null, statuses = new Map(), groupTimer = null;

// All server and model text goes through textContent, never innerHTML.
function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function rich(node, text) {
  node.replaceChildren(...String(text).split(/\*\*(.+?)\*\*/g).map((part, i) =>
    i % 2 ? el("strong", "", part) : document.createTextNode(part)));
}

async function api(path, options = {}) {
  if (options.body) options = { ...options, headers: { "Content-Type": "application/json" }, body: JSON.stringify(options.body) };
  const response = await fetch(path, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.message || response.statusText);
  return data;
}

for (const name of ALLERGENS) {
  const label = el("label");
  const box = el("input");
  box.type = "checkbox"; box.name = "allergens"; box.value = name;
  label.append(box, " " + name.replace("_", " "));
  $("allergen-checks").append(label);
}

function setMode(next) {
  mode = next;
  const editing = mode === "edit";
  $("auth-title").textContent = { login: "Log in", signup: "Create your account", edit: "Your profile" }[mode];
  $("auth-submit").textContent = { login: "Log in", signup: "Sign up", edit: "Save" }[mode];
  $("auth-switch").textContent = editing ? "Back to chat" : mode === "login" ? "New here? Sign up" : "Have an account? Log in";
  $("profile-fields").hidden = mode === "login";
  $("profile-fields").disabled = mode === "login";
  document.querySelectorAll(".account").forEach((label) => {
    label.hidden = editing;
    label.querySelector("input").disabled = editing;
  });
  $("auth-error").textContent = "";
}

function show(view) {
  $("auth").hidden = view !== "auth";
  $("app").hidden = view !== "app";
  $("who").hidden = !profile;
}

$("auth-switch").onclick = () => {
  if (mode === "edit") return show("app");
  setMode(mode === "login" ? "signup" : "login");
};

$("edit-profile").onclick = () => {
  setMode("edit");
  const form = $("auth-form");
  for (const key of ["city", "address", "diet", "budget"]) form.elements[key].value = profile[key];
  form.querySelectorAll("[name=allergens]").forEach((box) => (box.checked = profile.allergens.includes(box.value)));
  show("auth");
};

$("auth-form").onsubmit = async (event) => {
  event.preventDefault();
  const data = new FormData(event.target);
  const body = Object.fromEntries(data);
  if (mode !== "login") body.allergens = data.getAll("allergens");
  try {
    if (mode === "edit") await api("/api/me", { method: "PUT", body });
    else await api(mode === "login" ? "/api/login" : "/api/signup", { method: "POST", body });
    if (mode === "edit") $("log").replaceChildren();
    await start();
  } catch (error) {
    $("auth-error").textContent = error.message;
  }
};

$("logout").onclick = async () => {
  await api("/api/logout", { method: "POST" });
  stream?.close();
  location.reload();
};

async function start() {
  try {
    profile = await api("/api/me");
  } catch {
    profile = null;
    setMode("login");
    return show("auth");
  }
  $("who-text").textContent = `${profile.city} · ${profile.diet}${profile.allergens.length ? " · no " + profile.allergens.join(", ") : ""}`;
  show("app");
  if (!$("log").children.length) greet();
  refreshCart();
  watchOrders();
}

// Suggestions by time of day (India). Tapping one sends it like a typed message.
function greet() {
  const hour = Number(new Intl.DateTimeFormat("en-GB", { hour: "2-digit", hourCycle: "h23", timeZone: "Asia/Kolkata" }).format(new Date()));
  const [meal, ideas] =
    hour >= 5 && hour < 11 ? ["breakfast", ["South Indian breakfast under ₹300", "Something healthy and light"]]
    : hour >= 11 && hour < 16 ? ["lunch", ["A filling lunch under ₹350", "North Indian lunch in 40 minutes"]]
    : hour >= 16 && hour < 19 ? ["an evening snack", ["Street food under ₹200", "Something sweet"]]
    : hour >= 19 && hour < 23 ? ["dinner", ["Dinner under ₹400", "Something spicy in 40 minutes"]]
    : ["a late-night bite", ["What is open right now?", "A late-night dessert"]];
  say("bot", `Hi! It's time for ${meal}. Tell me what you feel like eating.`);
  const chips = el("div", "chips");
  for (const idea of ideas) {
    const chip = el("button", "ghost", idea);
    chip.onclick = () => { if (!$("send").disabled) { chips.remove(); send(idea); } };
    chips.append(chip);
  }
  add(chips);
}

function add(node) {
  $("log").append(node);
  $("log").scrollTop = $("log").scrollHeight;
  return node;
}

function say(role, text) {
  const node = el("div", "msg " + role);
  rich(node, text);
  return add(node);
}

function trace(event, open) {
  if (event.type === "tool_call") {
    const details = el("details", "trace");
    details.append(el("summary", "", `🔧 ${event.name}…`), el("pre", "", JSON.stringify(event.args, null, 2)));
    open.push({ name: event.name, details });
    add(details);
  } else {
    const item = open.shift();
    if (!item) return;
    item.details.firstChild.textContent = `${event.ok ? "✓" : "✗"} ${item.name}${event.ok ? "" : ": " + event.result.error}`;
    item.details.append(el("pre", "", JSON.stringify(event.result, null, 2)));
  }
}

async function send(text) {
  say("user", text);
  $("send").disabled = true;
  const open = [];
  let bubble = null, buffer = "", spoken = [];
  const handle = (event) => {
    if (event.type === "token") {
      bubble ??= say("bot", "");
      buffer += event.text;
      rich(bubble, buffer);
      $("log").scrollTop = $("log").scrollHeight;
      return;
    }
    if (event.type === "status") return say("note", event.text);
    if (buffer) spoken.push(buffer);
    bubble = null; buffer = "";
    if (event.type === "message" || event.type === "error") {
      say("bot", event.text);
      spoken.push(event.text);
    } else if (event.type.startsWith("tool_")) {
      trace(event, open);
      if (event.type === "tool_result") refreshCart();
    }
  };
  try {
    const response = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ message: text }) });
    if (!response.ok) throw new Error((await response.json()).message);
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let pending = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      pending += value;
      const parts = pending.split("\n\n");
      pending = parts.pop();
      parts.filter((p) => p.startsWith("data: ")).forEach((p) => handle(JSON.parse(p.slice(6))));
    }
  } catch (error) {
    say("bot", error.message);
  }
  $("send").disabled = false;
  refreshCart();
  if ($("speak").checked && spoken.length && window.speechSynthesis) {
    speechSynthesis.cancel();
    speechSynthesis.speak(new SpeechSynthesisUtterance(spoken.join(" ").replace(/[*⚠️]/g, "")));
  }
}

$("composer").onsubmit = (event) => {
  event.preventDefault();
  const text = $("message").value.trim();
  if (!text || $("send").disabled) return;
  $("message").value = "";
  send(text);
};

$("reset").onclick = async () => {
  await api("/api/chat", { method: "POST", body: { reset: true } });
  $("log").replaceChildren();
  say("bot", "Fresh start. What would you like?");
};

async function refreshCart() {
  const cart = await api("/api/cart").catch(() => null);
  if (!cart) return;
  if (!cart.items.length) return $("cart").replaceChildren(el("p", "muted", "Your cart is empty."));
  const friends = await api("/api/group").catch(() => []);
  const card = el("div", "card");
  card.append(el("strong", "", cart.restaurant_name));
  for (const item of cart.items) {
    const row = el("div", "row");
    row.append(el("span", "", `${item.quantity} × ${item.name}`), el("span", "", `₹${item.line_total}`));
    card.append(row);
  }
  const total = el("div", "row");
  total.append(el("strong", "", "Total"), el("strong", "", `₹${cart.total}`));
  card.append(total, el("div", "muted", `About ${cart.eta_minutes} min to ${cart.delivery_address}`));
  cart.warnings.forEach((w) => card.append(el("div", "muted", "⚠️ " + w)));
  friends.forEach((f) => card.append(el("div", "muted", `👥 ${f.name} added ${f.quantity} × ${f.dish_name}`)));
  const invite = el("button", "ghost", "Invite friends");
  invite.onclick = async () => {
    try {
      const { token } = await api("/api/group", { method: "POST", body: {} });
      const link = `${location.origin}/join.html#${token}`;
      await navigator.clipboard?.writeText(link).catch(() => {});
      say("note", `Group link (copied, valid 1 hour): ${link}`);
      clearInterval(groupTimer);
      groupTimer = setInterval(refreshCart, 4000);
    } catch (error) {
      say("note", error.message);
    }
  };
  card.append(invite);
  const clear = el("button", "ghost", "Clear cart");
  clear.onclick = async () => { await api("/api/cart", { method: "DELETE" }); refreshCart(); };
  card.append(clear);
  $("cart").replaceChildren(card);
}

function watchOrders() {
  stream?.close();
  statuses = new Map();
  let first = true;
  stream = new EventSource("/api/orders/stream");
  stream.onmessage = (event) => {
    const orders = JSON.parse(event.data);
    $("orders").replaceChildren(...(orders.length ? orders.map(orderCard) : [el("p", "muted", "No orders yet.")]));
    for (const order of orders) {
      const before = statuses.get(order.order_id);
      if (!first && before !== order.status) say("note", `${order.restaurant_name}: ${order.status.replaceAll("_", " ").toLowerCase()}`);
      statuses.set(order.order_id, order.status);
    }
    first = false;
  };
}

function orderCard(order) {
  const card = el("div", "card");
  const head = el("div", "row");
  head.append(el("strong", "", order.restaurant_name), el("span", "", `₹${order.total}`));
  const bar = el("div", "bar"), fill = el("i");
  fill.style.width = `${((STAGES.indexOf(order.status) + 1) / STAGES.length) * 100}%`;
  bar.append(fill);
  card.append(head, el("div", "muted", order.items.map((i) => `${i.quantity} × ${i.name}`).join(", ")), bar,
    el("div", "status", order.status.replaceAll("_", " ")));
  if (order.cancellable) {
    const button = el("button", "ghost", "Cancel");
    button.onclick = () => api(`/api/orders/${order.order_id}/cancel`, { method: "POST", body: {} }).catch((e) => say("note", e.message));
    card.append(button);
  }
  return card;
}

const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
if (Recognition) {
  $("mic").hidden = false;
  $("mic").onclick = () => {
    const recognition = new Recognition();
    recognition.lang = "en-IN";
    recognition.onresult = (e) => { $("message").value = e.results[0][0].transcript; $("composer").requestSubmit(); };
    recognition.onend = () => ($("mic").textContent = "🎙");
    $("mic").textContent = "…";
    recognition.start();
  };
}

start();