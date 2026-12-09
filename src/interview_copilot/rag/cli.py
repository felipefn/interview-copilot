"""Inspect the local knowledge corpus from the command line."""

from __future__ import annotations

import argparse
from collections import Counter
from pathlib import Path

from .chunking import DEFAULT_CHUNK_SIZE, DEFAULT_OVERLAP
from .ingestion import ingest_knowledge


def run_rag(args: list[str]) -> int:
    parser = argparse.ArgumentParser(prog="interview-copilot rag", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("ingest", help="Read and chunk the Markdown knowledge corpus.")
    ingest.add_argument("--profile", metavar="ID", help="Use the mobile, ai, or hybrid profile (default: all profiles).")
    ingest.add_argument("--chunk-size", type=int, default=DEFAULT_CHUNK_SIZE, metavar="CHARS",
                        help=f"Target chunk size in characters (default: {DEFAULT_CHUNK_SIZE}).")
    ingest.add_argument("--overlap", type=int, default=DEFAULT_OVERLAP, metavar="CHARS",
                        help=f"Maximum overlap in characters (default: {DEFAULT_OVERLAP}).")
    options = parser.parse_args(args)

    try:
        result = ingest_knowledge(Path("knowledge"), profile=options.profile,
                                  chunk_size=options.chunk_size, overlap=options.overlap)
    except (OSError, ValueError) as error:
        ingest.exit(1, f"{ingest.prog}: {error}\n")

    documents = Counter(document.category for document in result.documents)
    chunks = Counter(chunk.category for chunk in result.chunks)
    print(f"Profile: {options.profile or 'all'}")
    print(f"{'Category':<16}{'Documents':>12}{'Chunks':>10}")
    for category in result.categories:
        print(f"{category:<16}{documents[category]:>12}{chunks[category]:>10}")
    print(f"{'Total':<16}{len(result.documents):>12}{len(result.chunks):>10}")
    return 0
