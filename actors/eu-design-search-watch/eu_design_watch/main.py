"""Actor entry point."""

from __future__ import annotations

import logging
import os
from typing import Any

import httpx
from apify import Actor

from .client import DesignSearchClient
from .errors import ActorError
from .runner import Runner
from .selfcheck import run_checks
from .settings import load_environment, parse_input

SUMMARY_KEY = "SUMMARY"


def status_message(summary: dict[str, Any]) -> str:
    watch = summary.get("watch")
    if watch and watch["firstRun"] and not summary["delivered"]:
        text = f"Watch started. {watch['tracked']} designs saved as the starting point"
    elif watch:
        text = f"{watch['new']} new and {watch['changed']} changed designs"
    else:
        matches = sum(query["totalMatches"] for query in summary["queries"])
        text = f"{summary['delivered']} designs delivered, {matches} matches in the register"
    if summary["stoppedBySpendingLimit"]:
        text += ". Stopped at your spending limit"
    if summary["environment"] == "sandbox":
        text = f"[EUIPO sandbox data] {text}"
    return text


async def main(transport: httpx.AsyncBaseTransport | None = None) -> None:
    # httpx logs every request URL at INFO level, which only adds noise for users.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    async with Actor:
        runner: Runner | None = None
        try:
            environment = load_environment()
            if environment.is_sandbox and os.environ.get("EUIPO_SELF_CHECK") == "true":
                async with DesignSearchClient(environment, transport=transport) as client:
                    await Actor.set_value("SELF_CHECK", await run_checks(client))
                await Actor.set_status_message("Self-check finished, see SELF_CHECK")
                return
            params = parse_input(await Actor.get_input())
            async with DesignSearchClient(
                environment, language=params.language, transport=transport
            ) as client:
                runner = Runner(params, environment, client)
                summary = await runner.run()
                Actor.log.info("Requests sent to EUIPO: %d", client.request_count)
        except ActorError as error:
            if runner:
                await Actor.set_value(SUMMARY_KEY, runner.summary() | {"error": str(error)})
            Actor.log.error(str(error))
            await Actor.fail(status_message=str(error))
            return
        await Actor.set_value(SUMMARY_KEY, summary)
        await Actor.set_status_message(status_message(summary), is_terminal=True)
