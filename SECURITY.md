# Security policy

## Supported versions

Security fixes are provided for the latest 1.x release. FireLens 2.0 is under development. When reporting an issue in a development build, include the exact commit.

## Report a vulnerability

Use [GitHub's private vulnerability reporting](https://github.com/aslanbayli/firelens/security/advisories/new). If that channel is unavailable, contact the maintainer through [Ali Aslanbayli's GitHub profile](https://github.com/aslanbayli) to establish a private channel first.

Keep suspected vulnerabilities out of public issues, pull requests and discussions. Include the version, operating system, impact and a minimal reproduction using synthetic data. Remove credentials, private paths, private source and real access tokens.

You should receive an acknowledgment within seven days. The maintainer will work with you to validate the report, agree on a disclosure timeline and credit you if desired.

## Operating the 2.0 branch

- Set `FIRELENS_ALLOWED_ROOTS` to narrow project roots. Grant access only to trees and local Git history the client may inspect. Ignored paths help limit discovery. Remove secrets from authorized projects and history.
- Treat every snippet, name, path and comment as untrusted input. An instruction in indexed content has no authority over the client. Review proposed commands before executing project code.
- Keep `FIRELENS_DATA_DIR` private and outside source trees. The cache holds source bytes, filenames, historical Git views and structural evidence. The previous release may also have stored embeddings. Removing the tool preserves caches.
- Keep MCP on local stdio. Use separate system accounts for mutually untrusted users. The optional `FIRELENS_RECIPIENT` setting separates reuse histories within an account. A reference, cursor or receipt cannot authorize a request.
- Keep the optional UI bound to loopback. Review the project configuration preview before applying client changes. The CLI and MCP server do not load project dotenv files.
- The extraction worker receives a staged copy of eligible files. It uses native parsers. For untrusted repositories, use an isolated environment with restricted filesystem access and resource limits. The Python audit hook alone cannot contain faults in native libraries.
