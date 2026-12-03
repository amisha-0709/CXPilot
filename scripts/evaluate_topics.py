#!/usr/bin/env python3
"""Measure complaint-topic taggers against labelled passages, and train the saved one.

Compares the seed-prototype scorer (no training) with per-topic logistic
regression on the stored passage embeddings. Passages are split by review into
a training part (thresholds and weights are fitted there) and a held-out test
part (the reported numbers). With --save, the linear tagger is refitted on all
labels with the cross-validated thresholds and written to
backend/intelligence/topic_model.json, together with the held-out metrics.

    python scripts/evaluate_topics.py --labels data/eval/topic_labels_silver.jsonl [--save]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from sqlalchemy import select, tuple_  # noqa: E402

from backend.database.models import ReviewChunk  # noqa: E402
from backend.database.session import session_scope  # noqa: E402
from backend.intelligence.aspects import TOPICS  # noqa: E402
from backend.intelligence.topic_tagger import LinearScorer, PrototypeScorer, TopicTagger  # noqa: E402

KEYS = [t.key for t in TOPICS]
MIN_POSITIVES = 8  # topics with fewer labelled positives in training are never tagged


def load(labels_path: Path, workspace_id: str):
    rows = [json.loads(line) for line in labels_path.open()]
    with session_scope() as s:
        emb = {
            (r, c): np.asarray(e, dtype=np.float32)
            for r, c, e in s.execute(
                select(ReviewChunk.review_id, ReviewChunk.chunk_index, ReviewChunk.embedding).where(
                    ReviewChunk.workspace_id == workspace_id,
                    tuple_(ReviewChunk.review_id, ReviewChunk.chunk_index).in_(
                        [(r["review_id"], r["chunk_index"]) for r in rows]
                    ),
                )
            )
        }
    rows = [r for r in rows if (r["review_id"], r["chunk_index"]) in emb]
    X = np.stack([emb[(r["review_id"], r["chunk_index"])] for r in rows])
    Y = np.array([[k in r["topics"] for k in KEYS] for r in rows], dtype=bool)
    test = np.array([int(hashlib.md5(r["review_id"].encode()).hexdigest(), 16) % 5 < 2 for r in rows])
    return rows, X, Y, test


def best_threshold(scores: np.ndarray, y: np.ndarray) -> float:
    """Threshold maximising F1 on (scores, y); +inf when there is nothing to find."""
    if y.sum() == 0:
        return float("inf")
    best, best_f1 = float("inf"), -1.0
    for t in np.unique(np.quantile(scores, np.linspace(0.5, 0.999, 400))):
        p = scores >= t
        tp = (p & y).sum()
        f1 = 2 * tp / (p.sum() + y.sum()) if tp else 0.0
        if f1 > best_f1:
            best, best_f1 = float(t), f1
    return best


def prf(pred: np.ndarray, y: np.ndarray) -> dict:
    tp, fp, fn = int((pred & y).sum()), int((pred & ~y).sum()), int((~pred & y).sum())
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return {"precision": round(p, 3), "recall": round(r, 3), "f1": round(2 * p * r / (p + r), 3) if p + r else 0.0, "support": tp + fn}


def report(name: str, P: np.ndarray, Y: np.ndarray) -> dict:
    per = {k: prf(P[:, j], Y[:, j]) for j, k in enumerate(KEYS)}
    micro = prf(P.ravel(), Y.ravel())
    eligible = [v for v in per.values() if v["support"] >= 5]
    macro = round(float(np.mean([v["f1"] for v in eligible])), 3) if eligible else 0.0
    any_pred, any_true = P.any(axis=1), Y.any(axis=1)
    print(f"\n{name}: micro P {micro['precision']} R {micro['recall']} F1 {micro['f1']} · macro F1 {macro} (topics with ≥5 test labels)")
    print(f"  'has any complaint topic': {prf(any_pred, any_true)}")
    for k, v in per.items():
        print(f"  {k:18s} P {v['precision']:.2f} R {v['recall']:.2f} F1 {v['f1']:.2f}  n={v['support']}")
    return {"micro": micro, "macro_f1": macro, "per_topic": per}


def fit_linear(X: np.ndarray, Y: np.ndarray, C: float) -> tuple[LinearScorer, np.ndarray]:
    """Logistic regression per topic; thresholds from 5-fold out-of-fold scores."""
    from sklearn.linear_model import LogisticRegression
    from sklearn.model_selection import StratifiedKFold, cross_val_predict

    Xu = X / np.linalg.norm(X, axis=1, keepdims=True)
    W = np.zeros((len(KEYS), X.shape[1]), dtype=np.float32)
    b = np.full(len(KEYS), -20.0, dtype=np.float32)
    thr = np.full(len(KEYS), np.inf, dtype=np.float32)
    for j in range(len(KEYS)):
        y = Y[:, j]
        if y.sum() < MIN_POSITIVES:
            continue
        clf = LogisticRegression(C=C, class_weight="balanced", max_iter=2000)
        folds = StratifiedKFold(n_splits=min(5, int(y.sum())), shuffle=True, random_state=0)
        oof = cross_val_predict(clf, Xu, y, cv=folds, method="predict_proba")[:, 1]
        thr[j] = best_threshold(oof, y)
        clf.fit(Xu, y)
        W[j], b[j] = clf.coef_[0], clf.intercept_[0]
    return LinearScorer(W, b), thr


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default="data/eval/topic_labels_silver.jsonl")
    ap.add_argument("--workspace", default="demo")
    ap.add_argument("--C", type=float, default=2.0)
    ap.add_argument("--save", action="store_true")
    args = ap.parse_args()

    rows, X, Y, test = load(ROOT / args.labels, args.workspace)
    tr = ~test
    print(f"{len(rows)} labelled passages ({tr.sum()} train / {test.sum()} test, split by review); "
          f"{Y.any(axis=1).mean():.1%} have at least one complaint topic")

    from backend.intelligence.embeddings import get_embedder

    proto = PrototypeScorer(get_embedder())
    S_tr, S_te = proto.scores(X[tr]), proto.scores(X[test])
    thr = np.array([best_threshold(S_tr[:, j], Y[tr, j]) for j in range(len(KEYS))])
    report("PROTOTYPE (seed similarity)", S_te >= thr, Y[test])

    lin, lthr = fit_linear(X[tr], Y[tr], args.C)
    linear_metrics = report("LINEAR (logistic regression on embeddings)", lin.scores(X[test]) >= lthr, Y[test])

    if args.save:
        final, fthr = fit_linear(X, Y, args.C)
        tagger = TopicTagger(final, fthr, version=f"linear-C{args.C}-n{len(rows)}")
        metrics = {
            "labels": "silver: Claude-labelled passages (scripts/label_topics.py)",
            "passages": len(rows),
            "held_out_test_passages": int(test.sum()),
            **linear_metrics,
        }
        tagger.save(metrics=metrics)
        print(f"\nsaved {tagger.version}; topics never tagged (too few labels): "
              f"{[k for k, t in zip(KEYS, fthr) if not np.isfinite(t)]}")


if __name__ == "__main__":
    main()
