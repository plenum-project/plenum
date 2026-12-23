# Connect an AI assistant

Any assistant that speaks MCP (the Model Context Protocol: the standard way
an AI client calls an outside program's tools) can work in Plenum: Claude,
ChatGPT, Codex, an editor's assistant, or an agent you wrote. The agent
panel inside Plenum is already connected and needs none of this.

The same steps are in the app, under Settings › Help, and Plenum's agent
answers from them.

## The four steps

You need an account in Plenum (an admin makes it: Settings › Users › **New
user**). Its role decides what your assistant can do: a viewer reads, an
operator also builds, an admin also sets Plenum up.

1. In Plenum, open Settings. On the **Access tokens** card, type what the
   token is for ("ChatGPT on my laptop") and click **Create token**.
2. In your client, open the form that adds an MCP server and choose the type
   "Streamable HTTP" (some clients say "HTTP" or "remote"). Copy three
   values from Plenum into it; each has a Copy button:

   | Plenum shows | It goes in the form's |
   |---|---|
   | **URL** (`https://<your-plenum-host>/mcp`) | URL or address field |
   | **Header name** (`Authorization`) | headers row, as the key |
   | **Header value** (`Bearer plm_…`) | headers row, as the value |

3. Save. Quit the client and open it again.
4. Start a new chat and ask: "Using Plenum, list the buildings."

To confirm it, click **Check connection** on the card: the token's **last
used** shows the time.

For a client set up on the command line, the same three values. Claude Code:

```bash
claude mcp add --transport http plenum https://<your-plenum-host>/mcp \
  --header "Authorization: Bearer plm_…"
```

## Which address

Plenum has two addresses for an assistant, with the same token:

| Address | What the assistant is given | Use it when |
|---|---|---|
| `https://<your-plenum-host>/mcp` | All of Plenum's tools by name, about 200 of them | Your client finds tools as it needs them (tool search), or you are not sure. Try this one first. |
| `https://<your-plenum-host>/mcp/lite` | Three tools that find and call all the others | The assistant is slow to start, runs out of room in long conversations, or the client says there are too many tools (some take no more than 128). |

Both reach every tool, and both hold a call to your role, to a dry run
unless told to commit, and to the switch for builds. On the light address
the assistant takes one more step, finding a tool before it calls it, and
your client's approval prompt names `use_tool` for every change, with the
tool's own name in the arguments: read what it is about to call.

## If the form looks different

- **A field for a token and no headers row:** paste **Token only** there.
- **A field that asks for an environment variable** (one client labels it
  "Bearer token env var"): leave it empty. It wants the name of a variable
  on your computer, not the token. Use the headers row.
- **No URL field, only a command to run:** see "A client that only runs a
  command" below.

## If it does not connect

Click **Check connection** on the Access tokens card, then find your case.

| What you see | What it means | What to do |
|---|---|---|
| **Refused in the last 15 minutes:** "no token was sent" | Plenum was reached; the header is missing. | Add **Header name** and **Header value** to the headers row. |
| … "does not start with the word Bearer" | The header's value is wrong. | Copy **Header value** again: the word Bearer, one space, the token. |
| … "not a Plenum token", or "not recognised, or is revoked or expired" | The token was pasted wrong or no longer works. | Create a new token and copy it again. |
| Nothing refused, and **last used** says never | The client did not reach Plenum. | Trust the host's certificate (below). If that is done, check the network or VPN. |
| It connected, but the assistant answers without Plenum | The chat does not have Plenum's tools. | Start a new chat and name Plenum in the question. Some apps use an added server only in their coding or agent mode. |
| It can read, and every change is refused | Builds over MCP are off. | An admin turns on Settings › MCP › **Allow builds over MCP** (`runbook.md`, section 6a). |
| The tools are out of date after an upgrade | The client read the list when it connected. | Quit the client and open it again. |

The same check from a terminal, on the computer the client runs on. `401`
means the computer reaches Plenum and trusts its certificate; an error that
mentions a certificate means it does not trust it yet:

```bash
curl -sS -o /dev/null -w '%{http_code}\n' -X POST https://<your-plenum-host>/mcp
```

### Trusting the host's certificate

A Plenum host set up with the runbook's default (`tls internal`) signs its
own certificate. A browser lets you click past the warning; an AI client
does not. Click **Download certificate** on the Access tokens card, then:

| Computer | Command |
|---|---|
| Mac | `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain ~/Downloads/plenum-ca.crt` |
| Windows, in a prompt run as administrator | `certutil -addstore -f Root %USERPROFILE%\Downloads\plenum-ca.crt` |
| Linux (Debian, Ubuntu) | `sudo cp ~/Downloads/plenum-ca.crt /usr/local/share/ca-certificates/ && sudo update-ca-certificates` |

Quit the client and open it again. If there is no **Download certificate**
button, whoever runs the host has one step to do (`runbook.md`, section 5).
Do not turn certificate checking off in the client. A host with a
certificate from your organization's authority needs none of this.

## A client that only runs a command

A few clients cannot connect to an address and can only start a program
(they call it STDIO or a local server). Give them a bridge,
[`mcp-remote`](https://www.npmjs.com/package/mcp-remote). It needs Node.js
on your computer.

| Field | Value |
|---|---|
| Command | `npx` |
| Arguments, in order | `-y` · `mcp-remote` · the **URL** · `--header` · `Authorization:${AUTH_HEADER}` |
| Environment variable | `AUTH_HEADER` set to the **Header value** |
| Environment variable, if the certificate is not trusted | `NODE_EXTRA_CA_CERTS` set to the path of the downloaded certificate file |

The token goes in the environment variable, not in the arguments: some
clients split an argument at its spaces, and the header value has one. If
the client cannot find `npx`, give it the full path (`which npx`).

## Before you connect

- **An assistant in a web browser cannot connect.** It calls from its
  vendor's servers, which cannot reach a Plenum inside an owner's network,
  and should not be able to. Use the vendor's desktop or command-line app.
- **What the assistant reads is sent to its vendor:** building names, room
  lists, controller addresses, point names. Check your organization's rules
  for that vendor first. An owner who needs the data to stay inside can
  point the client, or Plenum's own agent panel, at a model served through
  the organization's own gateway.
- **One token per person per client.** A token acts as its owner, changes
  are recorded under the owner's name, and revoking yours should not cut off
  anyone else.

## What it can do

- **What your role can do,** read from your account on every call.
- **Builds need a switch.** Until an admin turns on **Allow builds over
  MCP**, a connected assistant reads and shows what it would build, and
  changes nothing. With it on, your client's own approval prompt is the only
  check before a change: leave that prompt on for tools that write.
- **It is told which tools take something away.** A tool that removes,
  clears, unbinds, cancels, undoes or replaces something whole is marked
  destructive; a tool that only reads is marked read-only. A client that
  asks before destructive tools can be left to run the others.
- **Long lists come in pages.** A list that grows with the install
  (`points`, `learned_points`, `sync_points`, `past_data`, `find_equipment`)
  returns a part with `total` and `truncated`; the assistant reads on with
  `offset`.
- **What it changes or asks for is under your name,** with a note that it
  came by an assistant: in Activity, and on a request such as Bring in
  past data.
- **It asks Plenum how.** The `help` tool returns the same pages as the Help
  button.
- **It can query the data foundation.** `list_store_tables` lists the
  published tables and their columns; `query_store` runs one read-only
  query on them, with the same guard and limits as the Ask page
  ([`ask.md`](ask.md)). Every role may use them.
- **Files** it loads must already be in Plenum's uploads folder; a token
  cannot name a path on the host.

## Ending access

Revoke the token on the Access tokens card (an admin can revoke anyone's). A
token also stops when it expires, when its user is disabled, and when an
admin resets that user's password.

## Other ways in

- **On the Plenum host itself,** a client can start `plenum serve` directly
  (`docs/tour.md`, "Using it from an agent").
- **Over SSH,** with no token and nothing opened in the proxy
  (`runbook.md`, section 6b). Everyone who connects this way acts as the
  same database login, so prefer a token where people should be told apart.
