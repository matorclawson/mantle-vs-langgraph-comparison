"""Native CrewAI conversation model binding and bounded SDK kickoff."""

import asyncio
from contextlib import asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
import json
import logging
from threading import Event
from urllib.parse import urlsplit

ACTIVE_KICKOFF = ContextVar("crewai_active_kickoff", default=None)


@dataclass
class Kickoff:
    stopped: Event
    sent: bool = False
    empty_reply: bool = False
    tool_call: dict | None = None
    tool_result: str | None = None
    tool_future: object = None


@asynccontextmanager
async def crewai_model(origin, capability, observe_request):
    """Own one CrewAI client pair for an admitted loopback agent route."""
    parsed = urlsplit(origin)
    if not parsed.port or origin != f"http://127.0.0.1:{parsed.port}/v1":
        raise ValueError("CrewAI requires a numeric Runtime loopback origin")
    if not isinstance(capability, str) or len(capability) < 24:
        raise ValueError("CrewAI requires the Runtime gateway capability")

    from crewai.llms.hooks.base import BaseInterceptor
    from crewai.llms.providers.openai.completion import OpenAICompletion

    class AgentWire(BaseInterceptor):
        def on_outbound(self, request):
            scope = ACTIVE_KICKOFF.get()
            if scope is None or scope.stopped.is_set() or scope.sent:
                raise ValueError("CrewAI cannot send outside the active native step")
            if request.method != "POST" or str(request.url) != f"{origin}/chat/completions":
                raise ValueError("CrewAI attempted an unregistered model route")
            body = json.loads(request.content)
            if (body.get("model"), body.get("reasoning_effort"),
                    body.get("parallel_tool_calls")) != ("gpt-5.2", "none", False):
                raise ValueError("CrewAI changed the registered model settings")
            if body.get("stream") or "max_tokens" in body or "max_completion_tokens" in body:
                raise ValueError("CrewAI changed the registered completion shape")
            scope.sent = True
            return request

        def record_response(self, response):
            record = {"http_status": response.status_code, "usage": None, "finish_reason": None}
            scope = ACTIVE_KICKOFF.get()
            if response.is_success:
                body = response.json()
                choice, = body["choices"]
                record.update(usage=body.get("usage"), finish_reason=choice["finish_reason"])
            observe_request(record)
            if scope.stopped.is_set():
                raise ValueError("CrewAI step stopped with a request in flight")
            if not response.is_success:
                scope.stopped.set()
                return response
            if record["finish_reason"] not in {"stop", "tool_calls"}:
                raise ValueError("CrewAI received an incomplete completion")
            calls = choice["message"].get("tool_calls") or []
            if len(calls) != int(record["finish_reason"] == "tool_calls"):
                raise ValueError("CrewAI received an invalid sequential tool completion")
            scope.tool_call = calls[0] if calls else None
            message = choice["message"]
            content = message.get("content")
            scope.empty_reply = (
                record["finish_reason"] == "stop" and not message.get("refusal")
                and (content is None or isinstance(content, str) and not content.strip())
            )
            return response

        def on_inbound(self, response):
            response.read()
            return self.record_response(response)

        async def aon_outbound(self, request):
            return self.on_outbound(request)

        async def aon_inbound(self, response):
            await response.aread()
            return self.record_response(response)

    model = OpenAICompletion(
        model="gpt-5.2", api="completions", reasoning_effort="none",
        api_key=capability, base_url=origin, timeout=30, max_retries=0,
        additional_params={"parallel_tool_calls": False}, interceptor=AgentWire(),
    )
    try:
        yield model
    finally:
        try:
            await model._get_async_client().close()
        finally:
            model._get_sync_client().close()


def native_agent(policy, model, tools):
    from crewai import Agent

    return Agent(
        role="Fictional bank and telecom assistant",
        goal="Handle the customer request according to the shared policy.",
        backstory=policy, tools=list(tools), llm=model,
        allow_delegation=False, verbose=False, cache=False, max_iter=16,
        respect_context_window=False, tool_failure_policy="raise",
    )


async def kickoff(agent, messages, scope, draining):
    """Run one SDK kickoff; on cancellation, seal it and leave its drain to `draining`.

    The pinned SDK can run synchronous model and tool work in threads that a
    cancellation cannot stop. A cancelled kickoff seals its scope, so those
    threads cannot start another send, and returns at once: a call already in
    flight finishes in the background. The owner awaits `draining` before it
    closes the model client.
    """
    token = ACTIVE_KICKOFF.set(scope)
    try:
        task = asyncio.create_task(agent.kickoff_async(messages))
        try:
            # Waiting does not own the task: a cancelled wait leaves it running.
            await asyncio.wait({task})
            return task.result()
        except asyncio.CancelledError:
            scope.stopped.set()
            if scope.tool_future is not None:
                scope.tool_future.cancel()
            draining.add(task)
            task.add_done_callback(lambda done: drained(draining, done))
            raise
    finally:
        scope.stopped.set()
        ACTIVE_KICKOFF.reset(token)


def drained(draining, task):
    """Retire a cancelled kickoff and report a late SDK failure in the worker log."""
    draining.discard(task)
    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        logging.getLogger(__name__).warning(
            "CrewAI call finished after its turn was cancelled and failed (%s)",
            type(error).__name__,
        )


async def drain(draining):
    """Wait for every cancelled kickoff to finish its call in flight."""
    while draining:
        with suppress(Exception):
            await asyncio.gather(*draining, return_exceptions=True)
