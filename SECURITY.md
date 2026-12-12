# Security policy

Derrick lets AI models change files and run commands, so its protections matter. Thank you for
helping to keep them strong.

## Reporting a vulnerability

Please report vulnerabilities privately, through GitHub:
[Report a vulnerability](https://github.com/Sriram-murugesan/forge-engine/security/advisories/new).
Don't open a public issue, pull request or discussion about it.

Please include:

- what an attacker can do, and what they need first (for example, a file in a project the user
  opens);
- the steps to reproduce it, with the Derrick version (`derrick --version`), your Linux
  distribution, and your bubblewrap version (`bwrap --version`);
- whether it needs the user to approve something, and if so, what Derrick showed them.

Never include real API keys, credentials or other people's data. Use made-up ones.

We will acknowledge your report as soon as we can, keep you informed while we work on a fix, and
credit you when it is published, unless you prefer not to be.

## Supported versions

Only the latest release gets security fixes.

## What counts

The [security guide](docs/security.md) says what Derrick protects and what it doesn't. We especially
want to hear about:

- running anything outside the sandbox, or reaching the network or the home directory from inside
  it, without the user's permission;
- reading or changing files outside the project, for example through links or `..`;
- a change or command that runs without the permission the guide says it needs, or a permission
  prompt that shows something other than what happens;
- a file that holds secrets, such as `.env`, reaching the model, a command or a saved conversation;
- an API key being written to a file, shown, logged, sent somewhere other than its provider, or
  sent over plain HTTP to another machine;
- undo changing anything other than what Derrick changed in the project, or anything outside it;
- a project changing Derrick's settings, or instructions taking effect without the user's approval.

These are known limitations, described in the guide, rather than vulnerabilities, unless you find a
way past the protection that is meant to contain them:

- a model following instructions in a file or command output;
- a secret Derrick doesn't recognize, such as one that looks like ordinary text;
- harm done by an action the user approved, when Derrick showed it accurately;
- a command damaging files in the project, or changing a file that runs later outside the sandbox;
- what a command does outside the project's files not being undone;
- bugs in bubblewrap or the Linux kernel, which should be reported to them.

## Research

Test only on systems and accounts that are yours. Don't access other people's data, and give us a
reasonable time to fix a problem before you publish it.
