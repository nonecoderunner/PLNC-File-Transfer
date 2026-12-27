# Security Policy

## Supported versions

Security fixes are intended for the latest version on the default branch. Users should update to the latest available release before reporting a vulnerability.

## Important security limitations

PLNC File Transfer is intended for trusted local networks only. Its network traffic is not encrypted and peers are not authenticated. Do not expose the Receiver ports to the public internet or use PLNC on networks where untrusted devices can connect.

The Receiver includes archive path validation and rejects links and special files, but these checks do not provide network authentication, encryption, bandwidth limits, disk quotas, or protection against every denial-of-service condition.

## Reporting a vulnerability

Please do not publish exploitable security details in a public issue.

If GitHub Private Vulnerability Reporting is enabled for this repository, use the repository's **Security → Advisories → Report a vulnerability** flow. Otherwise, contact the repository maintainer privately through the contact method listed on the GitHub profile. If no private contact method is available, open a minimal public issue asking for a private reporting channel without including exploit details.

Reports are welcome for archive extraction vulnerabilities, path traversal, unsafe file replacement, denial-of-service weaknesses, or other security defects.
