"""Session-local host confirmation for the two MCP stdio protocols."""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from time import monotonic

import mcp.types as types
from mcp.server.context import ServerRequestContext

from .mcp_contract import MODERN_PROTOCOL
from .mcp_output import APPROVAL_SECONDS, check_expiry
from .mcp_workspace import AccessError


@dataclass(frozen=True)
class Challenge:
    state: str
    code: str
    report_id: str
    message: str
    deadline: float


class FormRequiredError(Exception):
    """Suspend a modern call without starting the export worker."""

    def __init__(self, result: types.InputRequiredResult):
        self.result = result


class HostApproval:
    def __init__(self) -> None:
        self.pending: Challenge | None = None

    async def confirm(
        self, context: ServerRequestContext, params: types.CallToolRequestParams, message: str
    ) -> bool:
        previous, self.pending = self.pending, None
        client = context.session.client_capabilities
        capability = client.elicitation if client else None
        if capability is None or capability.form is None:
            raise AccessError("Use a trusted host with form elicitation for approval.")
        report_id = (params.arguments or {})["report_id"]
        if params.request_state is not None or params.input_responses is not None:
            replies = params.input_responses or {}
            if (
                context.protocol_version != MODERN_PROTOCOL
                or previous is None
                or params.request_state != previous.state
                or report_id != previous.report_id
                or message != previous.message
                or set(replies) != {"export"}
            ):
                raise AccessError("Export confirmation changed or expired. Request a new form.")
            check_expiry(previous.deadline)
            answer = replies["export"]
            return (
                isinstance(answer, types.ElicitResult)
                and answer.action == "accept"
                and answer.content == {"confirmation": previous.code}
            )

        code = secrets.token_hex(3).upper()
        prompt = f"To approve this one export enter {code}. Otherwise cancel.\n{message}"
        schema = {
            "type": "object",
            "properties": {"confirmation": {"type": "string", "title": "Confirmation code"}},
            "required": ["confirmation"],
        }
        if context.protocol_version == MODERN_PROTOCOL:
            # Only an opaque identifier crosses the wire as request state. The host must
            # answer this particular form before the original publication deadline.
            self.pending = Challenge(
                secrets.token_hex(16), code, report_id, message, monotonic() + APPROVAL_SECONDS
            )
            form = types.ElicitRequestFormParams(message=prompt, requested_schema=schema)
            raise FormRequiredError(
                types.InputRequiredResult(
                    input_requests={"export": types.ElicitRequest(params=form)},
                    request_state=self.pending.state,
                )
            )
        response = await context.session.elicit_form(
            message=prompt, requested_schema=schema, related_request_id=context.request_id
        )
        return response.action == "accept" and response.content == {"confirmation": code}
