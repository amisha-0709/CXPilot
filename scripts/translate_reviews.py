#!/usr/bin/env python3
"""Translate the Hindi reviews a workspace already has, so their complaints are counted from now on.

    python scripts/translate_reviews.py --workspace-id my-brand

New imports do this by themselves when TRANSLATE_HINDI=true. The customers' own words are kept. It can be stopped and
started again. Alerts that were already checked do not change: run the alert check again afterwards.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def main() -> None:
    args = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    args.add_argument("--workspace-id", required=True)
    ws = args.parse_args().workspace_id

    from backend.database.models import Workspace
    from backend.database.session import get_engine, session_scope
    from backend.intelligence.embeddings import get_embedder
    from backend.intelligence.topic_tagger import load_tagger
    from backend.intelligence.translation import get_translator
    from backend.services.ingest import translate_stored

    with session_scope() as s:
        if s.get(Workspace, ws) is None:
            sys.exit(f"There is no workspace {ws!r}.")
    n = translate_stored(get_engine(), ws, embedder=get_embedder(), tagger=load_tagger(), translator=get_translator())
    print(f"{n} Hindi reviews translated in {ws}")


if __name__ == "__main__":
    main()
