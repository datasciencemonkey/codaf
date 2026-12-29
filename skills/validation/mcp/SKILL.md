---
name: validation-mcp
description: What to listen for and what to have shown when a partner offers an MCP server for the Databricks Marketplace.
---

# MCP server

The partner has [an MCP server that customers add from the Databricks Marketplace](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation), so that AI in Databricks can call its tools. An [agent that uses Databricks for its users](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mcp-integration) is a Connected product, not this.

Each line has the checklist item and its page. Do not read them out. The app asks every partner type for a video and a diagram; this type's page does not list them.

## In the video

- `mcpm.demo` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation): connect the server in Databricks, then call its tools.
- `mcpm.server_auth` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#prerequisites): the server's address over HTTP, and the OAuth settings used to connect.
- `mcpm.connection` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#step-1-test-the-mcp-connection): the server added in Unity Gateway, under MCPs, as an existing MCP server.
- `mcpm.playground` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#step-1-test-the-mcp-connection): each tool called in AI Playground, with its result on screen.
- `mcpm.hosted_model` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#what-happens-during-the-review): a model hosted by Databricks chooses a tool by itself, calls it and uses the result.

## In the diagram

- `mcpm.diagram` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation): the server, Databricks, how they connect, how each side signs in, and what the server reaches.

## Written down, not visible in a video

- `mcpm.short_description` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#information-to-prepare): what the server does and which problem it solves, in at most 160 characters.
- `mcpm.tools_list` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#information-to-prepare): every tool with a description, and the planned ones. If none are planned, it says so.
- `mcpm.value` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#information-to-prepare): how shared customers use the server with Databricks, with the main use cases.
- `mcpm.listing.basics` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#mcp-listing-configuration-guidance): a name of under 100 characters in title case, a full description, and up to five categories.
- `mcpm.listing.documentation` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#mcp-listing-configuration-guidance): the documentation that the listing links to.

## The partner's own word

- `mcpm.partner` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#prerequisites): the company is registered as a Databricks Data Partner.
- `mcpm.listing.privacy` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#mcp-listing-configuration-guidance): a privacy policy that opens without signing in.
- `mcpm.listing.install` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#step-4-test-the-published-listing): after publishing, the listing installs and its tools work. This comes last.

## Later, by Databricks

- `mcpm.review` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#step-2-integration-review): the review. The page describes a live session; here the recorded demo comes first, and a live one only if the partner engineer asks.
- `mcpm.allowlist` [page](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#after-validation): Databricks allows the workspace to publish.

## Our own advice (not from a Databricks page)

There are no yes/no questions for this type. Two or three questions are enough for the whole talk.

**Words partners use:** "MCP server", "tools", "function calling", "remote server", "streamable HTTP", "Claude", "Cursor", "Marketplace listing". "stdio" or "it runs on the developer's laptop" is worth a question: "How is it reached?"

**Questions that settle several:**

- "What can somebody in Databricks do with your server that they could not do before? Give me one real example." This gives the short description, the use case and the flow worth showing.
- "Which tools does it have today, and what comes next?"
- "How does sign-in work?" If they mention an API key: "What other ways are there to sign in?"

**A good video** is short, about five minutes:

1. Add the server in Databricks and sign in.
2. Call each tool once in AI Playground.
3. Ask one real question from a customer's day, without naming the tool, and let the model find it.

**Easy to forget:** a tool that is on the list but never called in the video, the name of the model on screen, hiding client secrets, and the sentence that says no more tools are planned.

**The written part:** one short document can hold all of it. Offer to draft it from what the partner said.

**For questions about sign-in code:** load `u2m` or `rest-api` of the Partner AI Dev-Kit. They are about calling Databricks, not about writing an MCP server.
