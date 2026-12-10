+++
title = "AI Agents, Tool Calling, and MCP"
source = "https://modelcontextprotocol.io/specification/2025-11-25"
version = "MCP protocol revision 2025-11-25; provider tool schemas vary by API"
verified = "2026-12-09"
+++

# AI Agents, Tool Calling, and MCP

## Tool-calling loop and execution ownership

A model can propose a tool name and structured arguments. The application validates the request, checks authorization, executes allowed operations, and sends a result linked to the call ID back to the model. For a known sequence, a deterministic workflow keeps state transitions tractable. When the model must choose actions, bound the number of steps, time, and tool scope. Run independent read-only work in parallel only when no call depends on another result. Treat writes as explicitly authorized operations with idempotent retry behavior.

## MCP integration boundaries

A host coordinates clients that connect to MCP servers. The protocol defines capability negotiation and standardized ways to expose tools, resources, and prompts. Tool definitions guide argument construction, while capability negotiation and server validation determine what can actually execute. Pin the revision and verify the transport and authorization requirements on both endpoints. Treat resource and tool content as untrusted input. Keep credentials and policy enforcement in the application and require approval for sensitive effects where appropriate.

## Failure handling and testing

Reject invalid arguments and unknown tools before dispatch. Put timeouts around execution, return actionable errors for safe retries, and avoid logging secrets or sensitive tool output. Test with fake servers for denied operations, malformed schemas, duplicate calls, delayed output, and server disconnects. Test data that looks like instructions to confirm that even convincing text cannot expand permissions or redirect tool execution. Measure task completion separately from tool-call validity and unintended action rate.

See the [OpenAI function-calling guide](https://developers.openai.com/api/docs/guides/function-calling) for one provider-specific API.
