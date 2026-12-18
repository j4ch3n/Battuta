import { createFileRoute } from "@tanstack/react-router";
import { useEffect, useState } from "react";
import { useLocalStorage } from "usehooks-ts";
import { type Item, addItem, removeItem, storageKey, toggleItem } from "../lib/checklist";
import { getServerTime } from "../server/time";

// ssr: false keeps this route out of the prerendered shell, so every deep link loads the same route-neutral index.html.
export const Route = createFileRoute("/")({ ssr: false, component: Checklist });

function Checklist() {
  // Saved in this browser only; the shell starts empty and fills in after hydration.
  const [items, setItems] = useLocalStorage<Item[]>(
    storageKey(import.meta.env.BASE_URL, "checklist"),
    [],
    {
      initializeWithValue: false,
    },
  );
  const [text, setText] = useState("");
  const [serverTime, setServerTime] = useState<string>("");

  useEffect(() => {
    getServerTime().then(setServerTime);
  }, []);

  return (
    <main className="page font-sans">
      <header className="article-head">
        <h1 className="headline">Checklist</h1>
        <p className="standfirst">Items are saved in this browser only.</p>
      </header>
      <section className="max-w-2xl pb-12">
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            setItems((current) => addItem(current, text, crypto.randomUUID()));
            setText("");
          }}
        >
          <input
            aria-label="New item"
            value={text}
            onChange={(e) => setText(e.target.value)}
            className="flex-1 border border-rule bg-surface px-2 py-1"
          />
          <button type="submit" className="bg-paint px-3 py-1 text-ink">
            Add
          </button>
        </form>
        <ul className="mt-4 space-y-2">
          {items.map((item) => (
            <li key={item.id} className="flex items-center gap-2">
              <label className="flex flex-1 items-center gap-2">
                <input
                  type="checkbox"
                  checked={item.done}
                  onChange={() => setItems((current) => toggleItem(current, item.id))}
                />
                <span className={item.done ? "line-through opacity-70" : ""}>{item.text}</span>
              </label>
              <button
                type="button"
                className="px-2 py-1 underline"
                onClick={() => setItems((current) => removeItem(current, item.id))}
              >
                Remove
              </button>
            </li>
          ))}
        </ul>
        <footer className="mt-8 text-sm opacity-70">Server time: {serverTime || "loading"}</footer>
      </section>
    </main>
  );
}
