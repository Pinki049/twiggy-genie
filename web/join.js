const $ = (id) => document.getElementById(id);
const token = location.hash.slice(1);

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

for (const name of ["dairy", "gluten", "soy", "peanut", "tree_nut", "egg", "shellfish"]) {
  const label = el("label");
  const box = el("input");
  box.type = "checkbox"; box.value = name;
  label.append(box, " " + name.replace("_", " "));
  $("allergens").append(label);
}

const chosen = () => [...document.querySelectorAll("#allergens input:checked")].map((box) => box.value);

async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.message);
  return data;
}

function render(data) {
  $("cart").replaceChildren(el("strong", "", `${data.restaurant_name}: shared cart ₹${data.total}`),
    ...data.items.map((i) => el("div", "", `${i.quantity} × ${i.name}`)));
  $("menu").replaceChildren(...data.dishes.map((dish) => {
    const card = el("div", "card row");
    const button = el("button", "", "Add");
    button.onclick = () => addDish(dish);
    card.append(el("span", "", `${dish.name} · ₹${dish.price}`), button);
    return card;
  }));
}

async function load() {
  const query = new URLSearchParams({ diet: $("diet").value });
  chosen().forEach((a) => query.append("allergen", a));
  try {
    render(await request(`/api/group/${encodeURIComponent(token)}?${query}`));
    if ($("status").textContent === "Loading…") $("status").textContent = "Add what you'd like. The host places the order.";
  } catch (error) {
    $("status").textContent = error.message;
  }
}

async function addDish(dish) {
  if (!$("name").value.trim()) return $("name").focus();
  try {
    render(await request(`/api/group/${encodeURIComponent(token)}`, {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name: $("name").value, dish_id: dish.id, diet: $("diet").value, allergens: chosen() }),
    }));
    $("status").textContent = `Added ${dish.name}.`;
  } catch (error) {
    $("status").textContent = error.message;
  }
}

$("me").onchange = load;
$("me").onsubmit = (event) => event.preventDefault();
load();
