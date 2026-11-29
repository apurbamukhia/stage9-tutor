"""The knowledge layer (v0.9.0 onwards): document intelligence on top of the repository.

Everything here is additive. It reads sources, revisions and passages that the existing import
already stores, and writes only to the tables added by repository schema v2 (page_texts, chunks,
doc_fingerprints, pipeline_runs, ...). Nothing in this package uses AI: AI work arrives later as
tasks in the existing copy-paste queue.

Modules
  pages        page text and page images (no database work; safe on a background thread)
  ocr          Windows' built-in text recognition for pages with no text layer
  fingerprint  near-duplicate signatures for whole documents
  index        chunking and search
  pipeline     the stages, what still needs doing, and storing results
"""
