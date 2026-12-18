// Private app front end: a checklist saved through the same-origin api/items endpoint.
const main = document.querySelector("main");
const panel = document.createElement("section");
panel.setAttribute("aria-labelledby", "checklist-title");
panel.innerHTML = `
  <h2 id="checklist-title">Checklist</h2>
  <form class="add">
    <input name="text" maxlength="200" required aria-label="New item" />
    <button type="submit">Add</button>
  </form>
  <ul class="checklist"></ul>
  <button type="button" class="save">Save</button>
  <p class="status" role="status"></p>`;
main.append(panel);

const list = panel.querySelector(".checklist");
const status = panel.querySelector(".status");
let items = [];

function setStatus(message) {
  status.textContent = message;
}

function render() {
  list.replaceChildren(
    ...items.map((item) => {
      const row = document.createElement("li");
      const label = document.createElement("label");
      const box = document.createElement("input");
      const text = document.createElement("span");
      box.type = "checkbox";
      box.checked = item.done;
      box.addEventListener("change", () => {
        item.done = box.checked;
      });
      text.textContent = item.text;
      label.append(box, " ", text);
      row.append(label);
      return row;
    }),
  );
}

async function load() {
  try {
    const response = await fetch("api/items");
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    items = (await response.json()).items;
    render();
  } catch {
    setStatus("Could not load the checklist. Reload to try again.");
  }
}

async function save() {
  try {
    const response = await fetch("api/items", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    setStatus("Saved.");
  } catch {
    setStatus("Could not save the checklist. Try again.");
  }
}

panel.querySelector(".add").addEventListener("submit", (event) => {
  event.preventDefault();
  const input = event.currentTarget.elements.text;
  const text = input.value.trim();
  if (!text) return;
  items.push({ text, done: false });
  input.value = "";
  render();
});
panel.querySelector(".save").addEventListener("click", save);

load();
