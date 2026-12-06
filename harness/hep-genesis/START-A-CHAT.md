# An "ask the assistant" button on your page

A page on `mu2e-exp.fnal.gov` can open a chat in the Mu2e AI chat
(hep-genesis) with a question and with data the page already shows. The
chat opens with the question typed in and the data attached, **not sent**:
the user reads it and presses send.

> Status: this needs the chat UI served at `https://mu2e-exp.fnal.gov/ai/chat/`
> and a hep-genesis with the `/new` address. Until both are in place the
> examples below do not work.

## With data: a form

```html
<form method="post" action="/ai/chat/new" target="_blank">
  <input type="hidden" name="prompt"  value="Why did this metric jump in run 107123?">
  <input type="hidden" name="context" value="run 107123
trk/track/meanChi2: 1.9 -> 3.4 at 02:14 UTC
limits: 0.5 .. 2.5">
  <input type="hidden" name="source"  value="DQM viewer">
  <button>Ask the assistant</button>
</form>
```

That is all the page needs: no key, no script, no code on its server. It
works because the page and the chat are on the same host; from another
host a posted form is refused (use the link below).

## Without data: a link

```
https://mu2e-exp.fnal.gov/ai/chat/new?prompt=What%20is%20known%20about%20run%20107123%3F
```

For a short question. `q=` works in place of `prompt=`. Do not put data
into a link; it ends up in browser histories and logs.

## Fields

| Field | | |
|---|---|---|
| `prompt` | required | the question, up to 20,000 characters |
| `context` | optional | text your page has (a table, ids, a log excerpt), up to 1 MB |
| `source` | optional | your application's name; it labels the attachment and the record |
| `title` | optional | names the chat |
| `project` | optional | an existing project of the chat UI; otherwise the default project |
| `mode` | optional | `quick` (default) or `research` |
| `model` | optional | a model set up in the chat UI, by name; otherwise the default model |

## What to expect

- **The context is shown to the user** as an attachment
  (`context-<source>.md`) they can open or remove, and the model is told
  that it is your application's data, not an instruction. Send what the
  user is looking at, in plain text, with the names and units a reader
  would need.
- **All users of the chat UI see all chats.** Do not send anything that
  not every Mu2e member may see.
- **A project or model that does not exist** means the default one; the
  chat says so. A request cannot create either.
- **The chat's address is used once.** If the user's site login had
  expired, the login page takes over and the form's content is lost: they
  land on an empty new chat and click your button again.
- The chat has the tools of the chat UI (run database, DQM, logbook,
  knowledge base, ...), so the question can go beyond the data you send.

The full reference is in hep-genesis, `docs/WEB.md`, "Starting a chat from
another web application".
