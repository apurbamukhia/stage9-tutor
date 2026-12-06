"""Premium: the tutor inside the app, paid with credits (step 1, 30 Nov 2026).

Free (copy-paste) stays free for ever. Premium talks to the owner's credits server (server/ in this
repository, a Cloudflare Worker), which holds the OpenRouter key, keeps each computer's balance and
charges each message. The app never sees the key.

  device.py  the two computer IDs, hashed on this computer before they are sent
  client.py  the learner's side: connect, balance, send a message
  admin.py   CamJr Studio only: settings, accounts, adding credit (left out of CamJr)
"""
from __future__ import annotations

import re

# The owner's credits server. Not a secret. Release R (6 Dec 2026): the address is api.edtonic.com, a custom domain
# on the same Cloudflare Worker (same accounts, same balances). A Studio can point elsewhere in Settings > Premium
# credits, and its content packs then carry that address to the learners' computers.
DEFAULT_SERVER = "https://api.edtonic.com"

# Before release R the server was reached at https://stage9-credits.<account>.workers.dev. That address still works
# (the Worker keeps it), but apps treat it as the same server as DEFAULT_SERVER, so a learner who signed in under
# the old address stays signed in with the same balance, and old settings and content packs are moved over.
_LEGACY_SERVER = re.compile(r"^https://stage9-credits\.[a-z0-9-]+\.workers\.dev$", re.I)


def canonical_server(url: str | None) -> str:
    """The server address with no trailing slash; the old workers.dev address of this product becomes the new one."""
    u = str(url or "").strip().rstrip("/")
    return DEFAULT_SERVER if _LEGACY_SERVER.match(u) else u

# The three levels learners choose from (owner, 5 Dec 2026), cheapest first.
LEVELS = (("lite", "Lite"), ("standard", "Standard"), ("premium", "Premium"))


def rupees(paise: int | None) -> str:
    """84.6 rupees as '₹84.60'."""
    p = int(paise or 0)
    sign = "-" if p < 0 else ""
    p = abs(p)
    return f"{sign}₹{p // 100:,}.{p % 100:02d}"
