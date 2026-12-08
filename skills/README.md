# Skills

A skill is the procedure an agent follows for one job in Plenum: which
tools, in what order, what to show the operator at each step, what counts
as done. They are versioned with the code and are the contributor surface
for anyone who runs a different source product.

| skill | job |
|---|---|
| `onboard-spatial` | an export of sites, buildings, levels and rooms → a loaded, validated site |

Planned: `reload-source`, `enrich-from-documents`, `onboard-meters`,
`map-points`.

For a job with no skill yet (binding points, data quality, virtual points),
an assistant asks Plenum: the `help` tool returns the Help page of each
screen, which says how the job is done there.

## Using one with Claude Code

Skills are plain `SKILL.md` files in the layout Claude Code reads. Point
Claude Code at this repository's `skills/` directory, or copy a skill into
the project you work from:

```bash
mkdir -p .claude/skills
cp -r /path/to/plenum/skills/onboard-spatial .claude/skills/
```

with the Plenum MCP server connected (`README.md`, "Using it from an
agent"). Other agents read the same file; the frontmatter `description` is
what tells them when it applies.
