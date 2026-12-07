---
name: studio
description: Use when the owner or an assignment asks for a generated image (illustration, mock-up, cover, diagram art), or when you need to synthesize speech or transcribe audio through the local studio service.
---

# Studio

## Image generation

Generate an image only when the request needs a new picture and no existing
asset serves. Do not generate to decorate a reply or to "check" the service.
Image generation is optional on a host; it can be not configured.

Call it through codemode with the `studio` server:

```js
const result = await studio.generate_image({
  prompt: "A flat-style lighthouse at dusk, warm light, no text",
  // optional: aspect_ratio "1:1" | "3:4" | "4:3" | "9:16" | "16:9"
  // optional: image_size "1K" | "2K", count 1 | 2
});
```

- Defaults are `image_size` `1K`, `aspect_ratio` `1:1` and `count` `1`. Ask the
  requester before using `2K` or a `count` above 1, because they cost more.
- Leave `model` unset unless told otherwise. Model availability and pricing are not
  confirmed here; do not quote either.
- Write a specific prompt: subject, style, composition, and any text that must
  appear. Never put secrets or private personal data in a prompt.

### Result

The result lists `images`, each with a local `path`, `mime_type`, `bytes` and
`sha256`, plus the `model` and an optional `text` caption. The file is on the
host; no image data is returned. The image type is PNG, JPEG or WebP as Gemini
returned it, and `mime_type` says which; do not assume PNG. Attach the file by its path; never paste base64
or the file contents into a reply. Check the image fits the request before sending
it, and say plainly if it does not.

### Errors

A failure returns `{code, message}`. Never retry in a loop, and never include
credentials in a report.

| Code | Meaning | What to do |
| --- | --- | --- |
| `not_configured` | No image key on this host | Report it; do not retry |
| `invalid_config` | The host's image settings are malformed | Report it for the administrator; do not retry |
| `invalid_request` | The arguments were rejected | Fix the prompt or options and retry once |
| `safety_blocked` | Safety filter, or no image came back | Rephrase the prompt; never resend the same one |
| `permission_denied` | Key or billing refused | Report it for the administrator; do not retry |
| `model_not_found` | The configured model is not available | Report it for the administrator; do not retry |
| `rate_limited` | Too many requests | Wait, then retry later |
| `quota_exceeded` | Quota used up | Stop for the day; tell the requester |
| `unavailable` | Provider outage | Retry later |
| `deadline_exceeded` | Provider timed out | Retry once later |
| `storage_failed` | The image could not be saved on the host | Report it for the administrator; do not retry |

Generated images may carry a provider watermark. Say so if the requester plans to
publish one.

## Speech

- `synthesize_speech({ text })` turns Chinese, English or mixed text into base64
  OGG/Opus audio. Write dates in ISO form (`2026-12-07`) so they are read correctly.
- `transcribe_audio({ audio })` takes base64 audio and returns a transcript.
- Neither tool sends anything to the owner; deliver audio through the channel's
  normal attachment path. Speech runs locally and needs no image key.
