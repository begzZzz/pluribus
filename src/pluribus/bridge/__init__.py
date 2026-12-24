"""0.7: local bridge between the Pluribus app and its Claude Desktop extension (local MCP).

The demand lives in the app; the extension is a separate process started by
Claude Desktop. They talk over a Windows named pipe that only the current user
can open. The bridge never exposes the memory: it only hands over the one
request the user approved and released for the IA, and takes back its answer.
"""

from pluribus.bridge.outbox import McpOutbox, OutboxError, OutboxItem
from pluribus.bridge.protocol import PROTOCOL_VERSION, pipe_name

__all__ = ["McpOutbox", "OutboxError", "OutboxItem", "PROTOCOL_VERSION", "pipe_name"]
