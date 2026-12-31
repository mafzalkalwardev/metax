# Security policy

Report security issues privately to the repository maintainer. Include the affected version, observed behavior, and a sanitized description. Keep source documents, personal data, and credentials out of messages and attachments.

Current review applies to the 0.2.x prerelease line. Scans store native metadata locally, including fields that may contain personal data. Keep access to SQLite databases restricted to intended reviewers. Parser workers have time and format limits. They run with the current user's filesystem permissions.
