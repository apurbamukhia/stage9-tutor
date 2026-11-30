"""Premium: the tutor inside the app, paid with credits (step 1, 30 Nov 2026).

Free (copy-paste) stays free for ever. Premium talks to the owner's credits server (server/ in this
repository, a Cloudflare Worker), which holds the OpenRouter key, keeps each computer's balance and
charges each message. The app never sees the key.

  device.py  the two computer IDs, hashed on this computer before they are sent
  client.py  the learner's side: connect, balance, send a message
  admin.py   Stage 9 Studio only: settings, accounts, adding credit (left out of Stage 9 Tutor)
"""
from __future__ import annotations


def rupees(paise: int | None) -> str:
    """84.6 rupees as '₹84.60'."""
    p = int(paise or 0)
    sign = "-" if p < 0 else ""
    p = abs(p)
    return f"{sign}₹{p // 100:,}.{p % 100:02d}"
