# Security policy

## Supported version

Only the latest release gets security fixes.

## Report a vulnerability

Use [GitHub private vulnerability reporting](https://github.com/profess/ask-piazza/security/advisories/new).
Do not open a public issue. Never include cookies, passwords, course IDs or post
content in a report.

## What is stored on your computer

`ask-piazza login` saves one Piazza cookie, `session_id`, in
`~/.config/ask-piazza/session.json`, or `%APPDATA%\ask-piazza\session.json` on
Windows. It never saves your password. On macOS and Linux only your user account can
read the file. On Windows it has the permissions of your user profile.

**Anyone who has this cookie can use your Piazza account.** Treat it like a password.

## If the cookie may have leaked

`ask-piazza logout` only deletes the copy on your computer. The session stays valid
until Piazza ends it. We have not confirmed that changing your password or logging out
on piazza.com ends it, so do both and contact Piazza.

## Text written by other people

Posts can contain text that tries to give instructions to your AI assistant. The server
labels all post text as untrusted and has no tool that writes to Piazza. Your assistant
may have other tools that can act, so review what it does with them.
