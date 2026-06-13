---
description: Ingest a URL (or folder of Markdown) into an Open Knowledge Format bundle
argument-hint: <url-or-folder>
---
Use the okf-convert skill to handle this request. Treat $ARGUMENTS as the source
to ingest: if it is a URL, follow the skill's single-URL fast path (scrape →
convert → enrich the gap → finalize); if it is a local folder, use the folder
workflow.

$ARGUMENTS
