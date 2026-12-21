# Security

Asset Passport is a local inspection tool; it reads files in explicitly selected roots. It does not fetch remote resources or execute model scripts. It is not a sandbox or complete file-format validator. Inspect untrusted inputs in a restricted environment; file size and URI checks reduce, but cannot eliminate, resource exhaustion and parsing risk.

The MCP server provides read-only tools and accepts paths relative to its configured root. Do not expose it to untrusted remote clients or use a root containing private information. Reports contain asset names and metrics; review before sharing.

Privately report vulnerabilities using GitHub security reporting when enabled. Do not publish credentials or proprietary assets in an issue.
