import json
from dataclasses import dataclass, field
from typing import Any

import httpx2

# A public internet address (example.com's), for webhook URLs and the fake DNS.
# The documentation ranges such as 203.0.113.0/24 can't be used: Python rightly
# says they are not global. Never contacted: no test opens a real socket.
PUBLIC_IP = "93.184.215.14"


def user_payload(**overrides: Any) -> dict[str, Any]:
    """A valid POST /users body; pass keyword arguments to change fields."""
    payload: dict[str, Any] = {
        "name": "Ali Raza",
        "email": "ali.raza@example.com",
        "phone": "0321-1234567",
        "city": "Lahore",
        "company": {"name": "Cloud Pacer"},
    }
    payload.update(overrides)
    return payload


# What the fake receiver answers: a status code, or a network error class to raise.
Reply = int | type[httpx2.HTTPError]


@dataclass
class FakeReceiver:
    """Stands in for the webhook receiver: records every request and answers
    with the next reply in `replies` (then 200). See the `receiver` fixture."""

    replies: list[Reply] = field(default_factory=list)  # used in order, then 200
    requests: list[httpx2.Request] = field(default_factory=list)

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        reply = self.replies.pop(0) if self.replies else 200
        if isinstance(reply, int):
            return httpx2.Response(reply)
        raise reply("simulated network failure", request=request)

    def events(self) -> list[str]:
        return [json.loads(request.content)["event"] for request in self.requests]

    def event_ids(self) -> list[str]:
        return [json.loads(request.content)["event_id"] for request in self.requests]
