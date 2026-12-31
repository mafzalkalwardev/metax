# Scan workflow

```mermaid
flowchart LR
    CLI["metax scan"] --> Discover["Discover included files"]
    Discover --> Inspect["Hash and identify content"]
    Inspect -->|Supported| Worker["Bounded parser subprocess"]
    Inspect -->|Unsupported or unreadable| Store["SQLite observation"]
    Worker -->|Metadata or sanitized failure| Store
    Store --> Summary["CLI status counts"]
```
