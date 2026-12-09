# ios/ — capture from the iPhone

Alfred is fed from the iPhone's share sheet by an iOS Shortcut, **Send to
Alfred**, that talks to the box directly over Tailscale (docs/plan.md, §8.1).
It arrives in phase A4; its `.shortcut` file and the notes to rebuild it will
be versioned here. A native companion app follows in A21, if daily use asks for it.

## Why a Shortcut, and not a messenger bot

Capture carries the most personal data Alfred receives: what you read, watch
and think. A Shortcut sends it straight to the box, end to end over WireGuard
(Tailscale), with nobody in between. A messenger bot would route it through a
third party; Telegram's bot chats, for one, are not end-to-end encrypted.

## What it does (A4)

- **Sends** what is shared to it, from any app: a URL, text, an image or a
  screenshot, or a file, with an optional dictated note ("check if he's right,
  and find other ways").
- **To** `https://alfred.<tailnet>.ts.net/api/capture`, with this device's own
  capture token. Tailscale runs as an on-demand VPN, so nothing listens on the
  public internet.
- **Is acknowledged** in under two seconds; the rest happens on the box, and a
  Web Push says when the item is understood.
- **Never loses a capture.** When the box cannot be reached, the item is saved to
  an *On My iPhone* folder, never iCloud, and a Shortcuts automation sends the
  waiting items once the box answers again.

## The limits it plans around

- iOS Safari has no Web Share Target, so the PWA cannot receive shares; the
  Shortcut does.
- A PWA cannot keep a voice session alive in the background or with the screen
  locked. Voice in the PWA works with the screen on; background voice is the
  companion app's (A21).
