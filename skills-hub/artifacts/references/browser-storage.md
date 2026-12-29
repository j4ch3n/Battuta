# Browser storage

Use browser storage for light, personal data: one reader keeping small values, such as
a personal checklist or preferences, in their own browser. Available to private and
public apps (`init --kind app`). For data several people share, use the
[database](database.md) with [sign-in](sign-in.md) instead.

## Pattern

Use the starter's pattern: `usehooks-ts` `useLocalStorage` with
`initializeWithValue: false`, and a key built from the base path. The starter's
`storageKey(import.meta.env.BASE_URL, name)` helper builds the key.

```tsx
const [items, setItems] = useLocalStorage(storageKey(import.meta.env.BASE_URL, "items"), []);
```

## Rules

- Data stays in one browser. Another browser or person starts empty. Say so to the
  reader. Do not promise shared or cross-device data; use the [database](database.md).
- Private apps share one origin with other apps. Keep the base-path prefix so keys
  do not collide.
- Keep stored data small. Cookies follow the same one-browser limit.
- Do not store files in the browser. Use [file storage](file-storage.md), or [gdrive](gdrive.md) when the owner wants them in Drive.
