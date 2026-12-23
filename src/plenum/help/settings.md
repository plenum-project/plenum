# Settings

Everything that is set up once: who can sign in, the nodes that poll, where Plenum publishes, and the model the agent uses. An admin sets these. Anyone signed in sees **My account** and **Access tokens**.

## My account

**Change password** asks for your current password and the new one twice. A new password is at least 12 characters. Changing it signs you out everywhere else.

A session ends after 12 hours without activity, and after 7 days in any case. When that happens Plenum shows the sign-in page and says why.

## Access tokens

A token is the sign-in for an AI client that connects to Plenum. It is yours: the client can do what your role can, and what it changes is recorded under your name.

- **Create token**: name it for what will use it and choose how long it lasts. It is shown once, with a Copy button beside each value a client asks for.
- **Revoke** ends a token at once. An admin can tick **Show everyone's tokens** to see and revoke anyone's.
- **Check connection** reads the list again. A token's **last used** shows when a client last got in with it.
- **MCP address** is what a client connects to. **Light address** is the same Plenum with three tools that find and call all the others, in place of the whole list of about 200: use it when an assistant is slow to start, runs out of room in a long conversation, or its client says Plenum has too many tools. The same token works at both, and both hold the assistant to your role.

## Connect an AI client

These four steps connect Claude, ChatGPT, Codex, an editor's assistant or any other AI client that can add an MCP server by its address. The agent panel inside Plenum is already connected and needs none of this.

1. On the Access tokens card, type what the token is for and click **Create token**.
2. In your client, open the form that adds an MCP server. Choose the type "Streamable HTTP" (some clients say "HTTP" or "remote"). Then copy three values from Plenum into it. Each has a Copy button:
   - **URL** goes in the form's URL or address field.
   - **Header name** and **Header value** go in the form's headers row, as the key and the value.
3. Save. Quit the client and open it again.
4. Start a new chat and ask: "Using Plenum, list the buildings."

To confirm it, click **Check connection**. The token's **last used** now shows the time.

### If the form looks different

- It has a field for a token and no headers row: paste **Token only** there.
- It has a field that asks for an environment variable, such as "Bearer token env var": leave that field empty. It wants the name of a variable on your computer, not the token. Use the headers row.
- It has no URL field, only a command to run: see "A client that only runs a command" below.

### If it does not connect

Click **Check connection**, then find your case.

- **Refused in the last 15 minutes** appears: Plenum was reached and turned the client away. The line says why.
  - "no token was sent": the header is missing. Add **Header name** and **Header value** to the headers row.
  - "does not start with the word Bearer": the value must be the word Bearer, one space, then the token. Copy **Header value** again.
  - "not a Plenum token", or "not recognised, or is revoked or expired": the token was pasted wrong or no longer works. Create a new one and copy it again.
- Nothing is refused and **last used** says never: the client did not reach Plenum.
  - Most often the computer does not trust this host's certificate. Click **Download certificate**, install it with the command for your computer below, then quit the client and open it again.
  - Otherwise the computer is not on the network or the VPN.
- It connected, and the assistant answers without using Plenum: start a new chat, and name Plenum in the question. Some apps use an added server only in their coding or agent mode, not in ordinary chat.
- It can read, and every change is refused: an admin has to turn on **Allow builds over MCP**, under MCP below.
- The tools look out of date after an upgrade: quit the client and open it again.

To install the downloaded certificate:

| Computer | Command |
|---|---|
| Mac | `sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain ~/Downloads/plenum-ca.crt` |
| Windows, in a prompt run as administrator | `certutil -addstore -f Root %USERPROFILE%\Downloads\plenum-ca.crt` |

The Mac command asks for your Mac password. If there is no **Download certificate** button, ask whoever runs the Plenum host for the file. Do not turn certificate checking off in the client.

### A client that only runs a command

A few clients cannot connect to an address and can only start a program (they call it STDIO or a local server). Give them a bridge, `mcp-remote`. It needs Node.js on your computer.

| Field | Value |
|---|---|
| Command | `npx` |
| Arguments, in order | `-y`, `mcp-remote`, the **URL**, `--header`, `Authorization:${AUTH_HEADER}` |
| Environment variable | `AUTH_HEADER` set to the **Header value** |
| Environment variable, if the certificate is not trusted | `NODE_EXTRA_CA_CERTS` set to the path of the downloaded certificate file |

### Before you connect

- An assistant in a web browser cannot connect: it calls from its vendor's servers, which cannot reach a Plenum inside your network. Use the vendor's desktop or command-line app.
- What the assistant reads from Plenum is sent to the company that runs its model. Check your organization's rules for that vendor first.
- One token per person per client. Do not share one.

## MCP

**Allow builds over MCP** decides what an assistant connected over MCP may do.

- Off: it can read the model and show what it would build, and cannot change anything.
- On: it can build. The client's own approval prompt is then the only check.

## Data foundation

Where Plenum publishes the model: the ClickHouse server's host and port, the database, and the account Plenum signs in with. The password is written to Plenum's credential store and is never sent back to the screen. **Test connection** checks that Plenum can publish with the saved settings. Publishing itself is done on the **Publish** page.

**Keep samples in Plenum (days)** is how long Plenum keeps a point's sample after it has been sent to the store: 90 days unless you change it. Past that, the store is where the sample is. A sample that was never sent (its building's point data is off, or its point is waiting to be published) is never deleted by age. A sample that a sampling rule did not keep counts as dealt with, and goes with the sent ones.

## Sampling rules

**Sampling rules** lists which of a point's samples are kept in the data foundation. Plenum reads every point at its device's rate and holds every sample itself; this list decides which of them go to the store.

- **Default** is what Plenum ships with, one line for each kind of value. Analog points (numbers) keep every sample, and the line says how often that is: the rate the devices are read at. Binary and multi-state points are kept on change, and at least every hour, because a row each minute saying a fan is still on tells a reader nothing. "Any other point" covers what is left.
- **Rules** are the lines you added, each for a Brick class with every class under it (Energy Sensor, Setpoint). With none, the defaults decide for every point.
- For one point the most specific line decides: a rule for its class before the default for its kind of value. **Decides for** says how many points each line decides for now.
- "On change" compares each reading with the last one kept. It is not the controller's change-of-value: a point read every minute that changes and changes back within the minute shows no change.

You do not edit the list here. Ask the agent: "keep energy sensors every 15 minutes", "keep binary points every sample", "remove the setpoint rule". A default can be changed the same way. It tells you how many points would be kept differently, and in which buildings, before anything is set.

A rule does nothing to the store when it is set. The buildings it touches read "streaming · changed" on the **Publish** page; the rule applies to a building when you publish its point data. Samples already in the store stay as they are. A rule never changes how often a device is read: that is the device's tuning, under **Data sources**.

## Owner

The organization this Plenum models. It is the top of the tree in **Spatial**. One Plenum is one owner: another owner is another Plenum.

## Nodes

A node is one VOLTTRON instance that polls devices. Its historian writes into Plenum's database. Devices are added on the **Data sources** page, and each says which node reads it.

- **New node** adds one: a short lowercase code, a label, and the host it runs on.
- Each node is its own block: its devices, bound points, last sample and how many samples arrived in the last 24 hours. Times read as *2 min ago*; hover for the exact time.
- **device configs** says whether the node holds what Plenum wants it to poll. A node fetches its device configs itself, about every half minute, so a point bound in Plenum reaches the node within two minutes and has its first sample a minute or two after that: *current*, *applying…*, *failed* (hover for the node's error) or *not syncing* (the node has never asked; runbook, section 8.9).
- A node fetches the logins its devices use, and its device configs, with its own token. That token is issued on the Plenum host, not on this screen: `plenum node token CODE --out FILE` (runbook, section 8.6). Issuing a new one revokes the old.

## Users

Who can sign in. A change of role, or a disable, signs that person out everywhere.

- **admin**: Settings (users, nodes, the model connection) and everything an operator does.
- **operator**: builds the model and the data sources, their credentials included; learns and binds; runs the agent.
- **viewer**: reads everything, changes nothing.

**New user** asks for a username, a role and a first password. **Reset password** sets a new one for someone and signs them out.

## Model connection

The model the agent in the panel at the bottom of the screen uses, and the Ask page too.

- **Provider**: who runs the model. The list names Anthropic, AWS Bedrock, Google Gemini, Mistral, OpenAI and xAI Grok. **Other or local** is anything else that answers the chat-completions API, which is most other providers and most programs that run an open model on your own machine. Nothing is chosen until you choose.
- **Model**: the model's name as the provider spells it. The agent works by calling Plenum's tools, so the model must be one that can use tools (providers also say "function calling").
- **Base URL**: for a named provider, optional: a gateway's address, blank for the provider's own (the grey text in the field). For **Other or local** it is asked for: the server's address up to and including `/v1`, for example `http://localhost:11434/v1`. It must be reachable from the machine Plenum runs on. Choosing another provider clears a saved address, so that one provider's address is never sent another's key.
- **API key**: the provider's key. AWS Bedrock asks for an access key and a secret instead. **Other or local** may be left without one, as a model on your own machine usually needs none. Keys are written to a file on the Plenum host and are never sent back to the screen.
- **Tools sent at once**: shown for every provider but the first two in the list. Plenum has more tools than some providers accept in one request (the best-known limit is 128). Past the number here the agent is sent the tools that read, the most used first, and finds the ones that change something as it needs them. Nothing is out of its reach, and a change still waits for your **go**. Blank is 128. A small model on your own machine does better with 20 to 40.

Only an admin can change these. A field marked **set by the server** comes from the host's environment and cannot be changed here. **Test connection** checks the saved settings against the provider, and says in plain words what the provider answered: a refused key, a model it does not have, a model that cannot use tools.

How well the agent works depends on the model. A small model may pick the wrong tool or stop early; a large one from any provider follows the same instructions. With a model on your own machine, give it a context of at least 32,000 tokens (the program that runs it has a setting for this; many start far lower and cut the request short without saying so).

In the environment of `plenum web` the same settings are `PLENUM_LLM_PROVIDER` (`anthropic`, `bedrock`, `gemini`, `mistral`, `openai`, `xai` or `compatible`), `PLENUM_LLM_MODEL`, `PLENUM_LLM_BASE_URL`, `PLENUM_LLM_API_KEY` (`ANTHROPIC_API_KEY` for the first, the `AWS_` names for the second) and `PLENUM_LLM_MAX_TOOLS`.
