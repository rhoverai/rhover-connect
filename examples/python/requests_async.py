"""Follow the requests your app created for a person, with asyncio: every page, newest first."""

import asyncio
import os
from collections import Counter

from rhover import AsyncRhoverForPerson


async def current_token() -> str:
    # Called for every request, so it can return a refreshed token.
    return os.environ["RHOVER_ACCESS_TOKEN"]


async def main() -> None:
    async with AsyncRhoverForPerson(current_token) as rhover:
        states: Counter[str] = Counter()
        async for request in rhover.paginate("request.own.list", {"limit": 10}):
            states[request["state"]] += 1
            lawyer = f" with {request['lawyerName']}" if request["lawyerName"] else ""
            print(
                f"{request['createdAt']}  {request['practiceArea']} in {request['jurisdiction']}: "
                f"{request['state']}{lawyer}"
            )
        print(dict(states))


asyncio.run(main())
